# @@FILE verify_blocks.py blocks=1 version=v13.86
# @@BLOCK 000 VERIFIER deps=-
"""verify_blocks.py - block-integrity gate for the block-edition app.

Audits every file in BLOCKED_FILES for:
  * a valid `# @@FILE <name> blocks=<n> version=<v>` header, count matching
  * contiguous, zero-padded block ids starting at 000
  * every block closed by a *named* `# @@END <id> <NAME>` matching its block
  * no duplicate ids, no unmatched END
  * no non-ASCII characters outside strings/comments (f-string aware, so
    f-string bodies do NOT produce false positives)

A bare `# @@END` with no id costs 2 faults: one for the missing id and one for
the unnamed end. Exit status is 1 when any fault is found.

This file audits ITSELF: verify_blocks.py is in BLOCKED_FILES, so the gate can
catch its own corruption - the failure that once swapped it with status.py and
silently disarmed everything.

API used elsewhere:
  BLOCKED_FILES            list of audited paths
  TARGET_FILES/TARGET_BLOCKS  the frame size this list is expected to produce
  audit_source(target, name=None) -> Report     (path, or source text + label)
  audit_all(paths=None)    -> {path: Report}
  block_ids(path)          -> [int, ...]
  totals(reports=None)     -> (files, blocks, faults)
  main(argv)               -> exit code
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import sys
import tokenize

__version__ = "v13.86"

BLOCKED_FILES = [
    "app.py",
    "auth.py",
    "engine.py",
    "hosts.py",
    "ms_oauth.py",
    "status.py",
    "verify_blocks.py",
    "pages/1_Notifications.py",
    "pages/2_Diagnostics.py",
    "pages/3_Mailbox_Reader.py",
    "pages/4_Downloads.py",
    "pages/5_Blocks.py",
    "pages/6_User_Guide.py",
    "pages/7_Logs.py",
    "pages/8_Breach.py",
    "pages/9_AI.py",
    "pages/10_Debug.py",
    "pages/12_MS_Web.py",
]

# The frame target lives HERE, beside the list it describes, so a frame move is
# one edit in one file.  audit_frame.py imports these instead of keeping its own
# copy, and its api_conformance() asserts both names exist.
#
# tier2_split.py REWRITES app.py and OVERWRITES engine.py - it deletes no file -
# so TARGET_FILES only moves when a FILE is added or removed, and blocks move by
# the added file's own block count, never by hand.  Both numbers move together:
# a file that is gated but not counted, or counted but not gated, is a hole
# either way.  tier2_split.py prints the new line for you and records it in
# TIER2_MANIFEST.txt; paste it here.
#
# History, deltas only - never a running total, which is what kept going stale:
#   v13.70  +pages/1_Notifications.py   files +1, blocks +24
#   v13.76  +pages/8_Breach.py          files +1, blocks +12  (its own frame is 12)
#   v13.81  pages/2_Diagnostics.py +1 block (AI_PROBE)  files 0, blocks +1
#   v13.85  +pages/9_AI.py              files +1, blocks +14
#   v13.85  +pages/10_Debug.py          files +1, blocks +15
#   v13.86  pages/9_AI.py +2 blocks (DESCRIPTION, CHAT)  files 0, blocks +2
#   v13.86  +pages/12_MS_Web.py         files +1, blocks +16  (its own frame is 16)
#   v13.86  pages/12_MS_Web.py +2 blocks (TRACE, PROXY)  files 0, blocks +2
#   v13.86  pages/12_MS_Web.py +1 block  (POOL_GATE)     files 0, blocks +1
#   v13.86  pages/12_MS_Web.py +1 block  (INSPECTOR)     files 0, blocks +1
# v13.86 is the version in the header above.  This comment used to carry the
# breach page TWICE - once as v13.76 and once as v13.77, a version no file in the
# tree has ever carried - so one event was recorded twice and half of it wrong.
#
# pages/11_Admin.py is deliberately NOT here: it is the page that edits the
# frame, and it carries no frame of its own.
TARGET_FILES = 18
TARGET_BLOCKS = 358

FILE_RX = re.compile(r"^#\s*@@FILE\s+(\S+)\s+blocks=(\d+)\s+version=(\S+)\s*$")
BLOCK_RX = re.compile(r"^#\s*@@BLOCK\s+(\d{3})\s+([A-Za-z0-9_]+)(?:\s+deps=(\S+))?\s*$")
END_RX = re.compile(r"^#\s*@@END(?:\s+(\d{3}))?(?:\s+([A-Za-z0-9_]+))?\s*$")
EOF_RX = re.compile(r"^#\s*@@EOF\b")

_ALLOWED_TOKENS = frozenset(
    {
        "STRING",
        "COMMENT",
        "FSTRING_START",
        "FSTRING_MIDDLE",
        "FSTRING_END",
        "NL",
        "NEWLINE",
        "INDENT",
        "DEDENT",
    }
)


class Report(dict):
    """dict that also allows attribute access, so both `r['faults']` and
    `r.faults` work for callers."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    @property
    def ok(self):
        return not self.get("faults")


def _mask(lines, tok):
    sr, sc = tok.start
    er, ec = tok.end
    if sr == er:
        row = lines[sr - 1]
        lines[sr - 1] = row[:sc] + " " * max(0, ec - sc) + row[ec:]
        return
    for r in range(sr, er + 1):
        idx = r - 1
        if idx >= len(lines):
            break
        row = lines[idx]
        if r == sr:
            lines[idx] = row[:sc] + " " * max(0, len(row) - sc)
        elif r == er:
            lines[idx] = " " * ec + row[ec:]
        else:
            lines[idx] = " " * len(row)


def non_ascii_offenders(src):
    """Line numbers carrying non-ASCII outside strings/comments."""
    lines = src.splitlines()
    masked = list(lines)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:
        toks = []
    if not toks:
        return []
    for tok in toks:
        if tokenize.tok_name.get(tok.type) in _ALLOWED_TOKENS:
            try:
                _mask(masked, tok)
            except Exception:
                pass
    out = []
    for i, row in enumerate(masked, start=1):
        if any(ord(ch) > 127 for ch in row):
            out.append(i)
    return out


def _scan(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _finalise(rep):
    """Derive faults/fails/table/ok from details+blocks. Called before EVERY return.

    v13.75: `ok` WAS ASSIGNED TWICE. The old first line was
    `rep["faults"] = len(...); rep["ok"] = not rep["faults"]` and the same
    assignment was repeated after the comment that explains why a real key is
    needed. Two writes of the same value, one of them dead. The documented one
    stays; the other is gone.
    """
    rep["faults"] = len(rep["details"])
    rep["fails"] = ["L%d %s: %s" % (d["line"], d["kind"], d["text"])
                    for d in rep["details"]]
    rep["table"] = [{"id": b[0], "name": b[1], "line": b[2]} for b in rep["blocks"]]
    # `ok` must be a REAL KEY as well as the property: pages/5_Blocks.py does
    # res["ok"] (subscript) and audit_frame.api_conformance does
    # r.get("ok") is True.  A property alone satisfies NEITHER - r["ok"] raises
    # KeyError('ok') and r.get("ok") returns None.
    rep["ok"] = not rep["faults"]
    return rep


def audit_source(target, name=None):
    """Audit one file, or a pasted block of source.

    target = a filesystem path, OR the full source text when `name` is given.
    Never raises; problems come back as faults.
    """
    is_text = name is not None
    path = name if is_text else target

    rep = Report(
        path=path,
        exists=False,
        declared=None,
        version=None,
        blocks=[],
        faults=0,
        details=[],
        fails=[],
        table=[],
    )

    if not is_text and not os.path.isfile(path):
        rep["details"].append({"line": 0, "kind": "missing_file", "text": "%s is MISSING" % path})
        return _finalise(rep)

    try:
        src = target if is_text else _scan(path)
    except Exception as exc:
        rep["exists"] = True
        rep["details"].append({"line": 0, "kind": "unreadable", "text": str(exc)})
        return _finalise(rep)

    rep["exists"] = True
    lines = src.splitlines()

    def fault(line, kind, text):
        rep["details"].append({"line": line, "kind": kind, "text": text})
        rep["faults"] += 1

    # v13.42: the file must actually COMPILE.  app.py block 000 and
    # pages/5_Blocks both advertise this and nothing ever did it - only
    # tokenize() ran, and its exceptions were swallowed.  engine.py, pages/4
    # and pages/5 were compiled by NO gate at all.
    # ValueError too, not just SyntaxError: a stray NUL byte makes compile()
    # raise ValueError, which has no .lineno and would otherwise escape and
    # break this function's "never raises" contract.
    try:
        compile(src, path, "exec")
    except SyntaxError as exc:
        fault(exc.lineno or 0, "syntax", "does not compile: %s" % exc.msg)
    except ValueError as exc:
        fault(0, "syntax", "does not compile: %s" % exc)
    else:
        try:
            ast.parse(src, filename=path)
        except SyntaxError as exc:
            fault(exc.lineno or 0, "syntax", "AST parse failed: %s" % exc.msg)
        except ValueError as exc:
            fault(0, "syntax", "AST parse failed: %s" % exc)

    # v13.42: the README's "nothing but blanks and comments between an @@END and
    # the next @@BLOCK" rule was never implemented either.
    for _ei, _raw in enumerate(lines):
        if not END_RX.match(_raw.rstrip()):
            continue
        _nxt = next((_bi for _bi in range(_ei + 1, len(lines))
                     if BLOCK_RX.match(lines[_bi].rstrip())), None)
        if _nxt is None:
            continue
        for _j in range(_ei + 1, _nxt):
            _s = lines[_j]
            if _s.strip() and not _s.lstrip().startswith("#"):
                fault(_j + 1, "text_between",
                      "text between @@END and the next @@BLOCK: %r" % _s.strip()[:60])

    # header
    if lines:
        m = FILE_RX.match(lines[0].strip())
        if m:
            rep["declared"] = int(m.group(2))
            rep["version"] = m.group(3)
            if path.replace("\\", "/") != m.group(1).replace("\\", "/"):
                fault(1, "header_name", "header says '%s', file is '%s'" % (m.group(1), path))
        else:
            fault(1, "header", "first line is not a valid '# @@FILE name blocks=N version=V' header")

    blocks = {}       # id -> (line, name)
    ends = {}         # id -> (line, name)

    for i, raw in enumerate(lines, start=1):
        s = raw.rstrip()

        mb = BLOCK_RX.match(s)
        if mb:
            bid = int(mb.group(1))
            bname = mb.group(2)
            deps = mb.group(3)
            if deps is not None and deps != "-":
                for d in deps.split(","):
                    d = d.strip()
                    if d.isdigit() and int(d) >= bid:
                        fault(i, "bad_deps", "block %03d declares deps=%s (>= its own id)" % (bid, deps))
            if bid in blocks:
                fault(i, "duplicate_id", "block id %03d already opened at line %d" % (bid, blocks[bid][0]))
            else:
                blocks[bid] = (i, bname)
            continue

        me = END_RX.match(s)
        if me:
            gid, gname = me.group(1), me.group(2)
            if gid is None:
                fault(i, "bare_end", "bare '# @@END' with no block id")
                fault(i, "bare_end", "bare '# @@END' with no block name")
            else:
                bid = int(gid)
                if bid in ends:
                    fault(i, "duplicate_end", "END %03d already closed at line %d" % (bid, ends[bid][0]))
                ends[bid] = (i, gname or "")
            continue

    rep["blocks"] = [(bid, blocks[bid][1], blocks[bid][0]) for bid in sorted(blocks)]

    # every open block needs a matching named end
    for bid, bname, bline in rep["blocks"]:
        if bid not in ends:
            fault(bline, "unclosed", "block %03d %s has no matching '# @@END'" % (bid, bname))
            continue
        eline, ename = ends[bid]
        if not ename:
            fault(eline, "unnamed_end", "END %03d carries no block name" % bid)
        elif ename != bname:
            fault(eline, "end_name_mismatch", "END %03d name '%s' != block name '%s'" % (eline, ename, bname))

    for bid in sorted(ends):
        if not any(b[0] == bid for b in rep["blocks"]):
            fault(ends[bid][0], "orphan_end", "END %03d has no matching block" % bid)

    if rep["blocks"]:
        expected = list(range(len(rep["blocks"])))
        actual = sorted(b[0] for b in rep["blocks"])
        if actual != expected:
            missing = [i for i in expected if i not in actual]
            fault(0, "noncontiguous", "block ids are not 000..%03d (missing %s)" % (len(rep["blocks"]) - 1, missing or "none"))

    if rep["declared"] is not None and rep["declared"] != len(rep["blocks"]):
        fault(0, "count_mismatch", "header declares %d blocks, found %d" % (rep["declared"], len(rep["blocks"])))

    if rep["declared"] is not None and not any(EOF_RX.match(l.strip()) for l in lines):
        fault(len(lines), "eof_marker", "no '# @@EOF' marker")

    for lineno in non_ascii_offenders(src):
        fault(lineno, "non_ascii", "non-ASCII character outside a string or comment")

    return _finalise(rep)


audit_file = audit_source


def block_ids(path):
    if not os.path.isfile(path):
        return []
    ids = []
    for raw in _scan(path).splitlines():
        m = BLOCK_RX.match(raw.rstrip())
        if m:
            ids.append(int(m.group(1)))
    return ids


def audit_all(paths=None):
    targets = list(paths) if paths else list(BLOCKED_FILES)
    return {p: audit_source(p) for p in targets}


def totals(reports=None):
    reps = reports if reports is not None else audit_all()
    if isinstance(reps, dict):
        reps = list(reps.values())
    files = len(reps)
    blocks = sum(len(r.get("blocks") or []) for r in reps)
    faults = sum(len(r.get("fails") or []) for r in reps)
    return files, blocks, faults


audit = audit_source


def main(argv=None):
    ap = argparse.ArgumentParser(description="block-integrity gate")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--quiet", action="store_true", help="summary only")
    ap.add_argument("paths", nargs="*", help="override BLOCKED_FILES")
    args = ap.parse_args(argv)

    reports = audit_all(args.paths or None)
    files, blocks, faults = totals(reports)

    if args.json:
        print(json.dumps({"files": files, "blocks": blocks, "faults": faults,
                          "reports": reports}, indent=2, default=str))
    else:
        for path, rep in reports.items():
            if rep.get("faults"):
                status = "FAULT %d" % rep["faults"]
            elif not rep.get("exists"):
                status = "MISSING"
            else:
                status = "OK"
            print("%-34s blocks=%-4d %s" % (path, len(rep.get("blocks") or []), status))
            if not args.quiet:
                for d in rep.get("details", []):
                    print("    L%-5d %-20s %s" % (d["line"], d["kind"], d["text"]))
        print("-" * 62)
        print("files=%d blocks=%d faults=%d" % (files, blocks, faults))

    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
# @@END 000 VERIFIER
# @@EOF
