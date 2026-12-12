# @@FILE pages/5_Blocks.py blocks=12 version=v13.86
# @@BLOCK 000 FILE_HEADER deps=-
"""
pages/5_Blocks.py - Block Inspector  (v13.47)
=============================================
Validates the @@BLOCK frame of every big file IN THE BROWSER, so you never
need a terminal, and lets you VALIDATE A PASTE before you commit it.

Uses verify_blocks.py from the repo root as the single source of truth.

Headless mode for CI (gate 11) - no Streamlit server and no streamlit import:

    python3 pages/5_Blocks.py --fix-check

v13.47: block 004 calls auth.fit_panel() in browser mode only. auth.fit() injects
the CSS, so without the panel call the Display Fit control was missing here. The
call stays inside the `if not _CLI_FIX_CHECK:` branch so `--fix-check` still runs
without importing Streamlit. The expander stays collapsed until it is tapped.

The reload guard is INSIDE that branch too. Left at module level, `--fix-check`
reached `auth.fit_panel` with `auth` never imported - a NameError, which
`except AttributeError` does not catch - so gate 11 died with a traceback. The
require/fit/fit_panel calls are also OUTSIDE the except: nested inside it, they
only ran when the module was stale, so a healthy module rendered the page with
no passkey gate and no Display Fit panel.

The guard itself is hasattr() + importlib.reload(), NOT a bare `auth.fit_panel`
expression inside a try. The bare form is magic-written by Streamlit, which
routes it through st.help -> ast.parse and can raise IndentationError on the
enclosing `try:` - and it dumps a help panel onto the page.
"""

import os
import sys
from datetime import datetime

_CLI_FIX_CHECK = "--fix-check" in sys.argv


class _BareNoop:
    """Absorbs any st.* call made outside a Streamlit runtime."""

    def __call__(self, *a, **k):
        if len(a) == 1 and not k and callable(a[0]):
            return a[0]                      # used as a bare decorator
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):
        return _BareNoop()


class _BareSt:
    """Minimal st.* surface, so blocks 001-010 run unchanged under plain python3."""

    def __init__(self):
        # per-instance, not a class attribute: two _BareSt()s must not share state
        self.session_state = {}

    def __getattr__(self, name):
        return _BareNoop()

    def tabs(self, labels):
        return [_BareNoop() for _ in labels]

    def columns(self, spec):
        return [_BareNoop() for _ in range(spec)]

    def button(self, *a, **k):
        return False

    def selectbox(self, label, options, **k):
        return list(options)[0]

    def text_area(self, *a, **k):
        return ""

    def stop(self):
        raise SystemExit(2)


if _CLI_FIX_CHECK:
    st = _BareSt()          # bare mode: nothing here needs a real runtime
else:
    import streamlit as st
# @@END 000 FILE_HEADER


# @@BLOCK 001 PAGE_CONFIG deps=000
st.set_page_config(page_title="Blocks - Mail Checker", page_icon="🧱",
                   layout="wide", initial_sidebar_state="collapsed")
# @@END 001 PAGE_CONFIG


# @@BLOCK 002 IMPORT_VERIFY_BLOCKS deps=000
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    import verify_blocks as VB
except Exception as _e:
    if _CLI_FIX_CHECK:
        sys.stderr.write("FIX-CHECK: verify_blocks.py not importable from %s: %s\n"
                         % (ROOT, _e))
        raise SystemExit(2)
    st.error(f"verify_blocks.py could not be imported from {ROOT}: {_e}")
    st.caption("It must sit in the repo ROOT, next to app.py - not inside pages/.")
    st.stop()
# @@END 002 IMPORT_VERIFY_BLOCKS


# @@BLOCK 003 CSS deps=000
st.markdown(
    """
<style>
    .bl-hero {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 18px 24px; border-radius: 14px; margin-bottom: 14px;
        border: 1px solid rgba(255,255,255,.12);
    }
    .bl-hero h1 { color: #fff !important; margin: 0; font-size: 1.45rem; font-weight: 800; }
    .bl-hero p { color: rgba(255,255,255,.92) !important; margin: 6px 0 0 0; font-size: .84rem; }
    .block-container { padding-top: 1.2rem !important; padding-bottom: 2rem !important; }
    @media (max-width: 820px) {
        .block-container { padding: .55rem .7rem 1.3rem .7rem !important; }
        .bl-hero h1 { font-size: 1.1rem; }
        pre, code { font-size: .68rem !important; }
    }
</style>
""",
    unsafe_allow_html=True,
)
# @@END 003 CSS


# @@BLOCK 004 HERO deps=000,003
st.markdown(
    '<div class="bl-hero"><h1>🧱 Block Inspector</h1>'
    '<p>Frame integrity for every block file, plus paste validation before you commit.</p></div>',
    unsafe_allow_html=True,
)

# auth is imported ONLY in browser mode.  Imported unconditionally it drags
# Streamlit in through auth.py and breaks block 000's promise that
# `--fix-check` needs no streamlit import at all.
#
# The whole guard lives inside that branch for the same reason: at module level
# `auth.fit_panel` is reached with `auth` never bound, and the resulting
# NameError is not an AttributeError, so --fix-check died here.
if not _CLI_FIX_CHECK:
    import importlib
    import json

    import auth

    # hasattr(), not a bare `auth.fit_panel` expression: the bare form is
    # magic-written by Streamlit (st.help -> ast.parse) and can raise
    # IndentationError on the enclosing `try:`.
    if not hasattr(auth, "fit_panel"):
        auth = importlib.reload(auth)

    # v13.48: ledger, all inside the branch - audit_log needs the real st, and
    # the branch is what keeps --fix-check free of Streamlit. page() before the
    # gate, install() before require() and before the first widget.
    #
    # FIX AU-1 (v13.49): a module imported before a redeploy stays in sys.modules
    # and keeps answering with the OLD shape. audit_log gained page() at 02:25,
    # two hours after this process had already imported it at 00:42, so this page
    # died on the next line with AttributeError - and install() below never ran,
    # which is why the ledger only ever held button presses and never a slider.
    # Same hasattr + reload guard auth and runstate already use; both calls are
    # optional, so a reload that also fails degrades to "no ledger" instead of a
    # dead page. `import importlib` is already above and is reused.
    import audit_log as _audit

    if not (hasattr(_audit, "page") and hasattr(_audit, "install")):
        try:
            _audit = importlib.reload(_audit)
        except Exception:
            pass
    audit_log = _audit

    if hasattr(audit_log, "page"):
        audit_log.page("pages/5_Blocks.py")

    # FIX 5a (v13.53): INSTALL BEFORE require(), exactly as app.py block 007
    # does. require() calls st.stop() while the page is locked, so an install()
    # placed after it never runs on a locked page at all - and the Unlock box is
    # then built by an unwrapped function and is invisible to the ledger.
    if hasattr(audit_log, "install"):
        audit_log.install(st, "pages/5_Blocks.py")

    auth.require(st, "Unlock Block Inspector")

    _DEFAULT_DISABLED_PAGES = {
        "1_Notifications.py",
        "2_Diagnostics.py",
        "5_Blocks.py",
        "6_User_Guide.py",
        "7_Logs.py",
        "8_Breach.py",
        "9_AI.py",
        "10_Debug.py",
    }

    try:
        _page_cfg_path = auth.user_file("page_settings.json")
        _disabled_pages = set(_DEFAULT_DISABLED_PAGES)
        if _page_cfg_path and os.path.exists(_page_cfg_path):
            with open(_page_cfg_path, "r", encoding="utf-8") as _pf:
                _page_cfg = json.load(_pf)
            if isinstance(_page_cfg, dict) and isinstance(_page_cfg.get("disabled_pages"), list):
                _disabled_pages = set(_page_cfg["disabled_pages"])
        if os.path.basename(__file__) in _disabled_pages:
            st.error("🚫 This page has been disabled by the administrator.")
            st.stop()
    except Exception:
        if os.path.basename(__file__) in _DEFAULT_DISABLED_PAGES:
            st.error("🚫 This page has been disabled by the administrator.")
            st.stop()

    auth.fit(st)                        # CSS only, before the first widget

    auth.fit_panel(st)                  # the controls; collapsed until tapped
# @@END 004 HERO


# @@BLOCK 005 TABS deps=004
tab_scan, tab_paste, tab_how = st.tabs(["📋 Scan the repo", "🧪 Validate a paste", "📖 How to replace a block"])
# @@END 005 TABS


# @@BLOCK 006 TAB_SCAN deps=005
with tab_scan:
    if st.button("🔁 Re-scan now", type="primary"):
        st.rerun()

    # CLI mode does not need the scan: block 011 prints only run_fix_check() rows
    # and everything here is a st.* noop under _BareSt.  Skipping it keeps the gate
    # off a full parse+compile of all twelve files it would then throw away.
    results = {} if _CLI_FIX_CHECK else VB.audit_all()
    total_blocks = sum(len(r["blocks"]) for r in results.values())
    total_fails = sum(len(r["fails"]) for r in results.values())

    # The frame size is READ, never quoted: verify_blocks.py owns the target and
    # audit_frame.py imports the same two names. A stale number cannot hide in a
    # doc or in this page.
    _tgt_files = getattr(VB, "TARGET_FILES", 0)
    _tgt_blocks = getattr(VB, "TARGET_BLOCKS", 0)

    c1, c2, c3 = st.columns(3)
    c1.metric("Files / target %d" % _tgt_files, len(results))
    c2.metric("Blocks / target %d" % _tgt_blocks, total_blocks)
    c3.metric("Failures", total_fails)

    if total_fails == 0 and total_blocks:
        st.success("Frame is intact on every block file.")
    elif total_fails:
        st.error(f"{total_fails} structural fault(s) - details under each file below.")

    if (len(results) != _tgt_files) or (total_blocks != _tgt_blocks):
        st.warning(
            "Frame size has DRIFTED: target %d file(s) / %d block(s), found %d / %d. "
            "If the move is real, edit TARGET_FILES/TARGET_BLOCKS in verify_blocks.py "
            "- that is the only place, and tier2_split.py prints the new line."
            % (_tgt_files, _tgt_blocks, len(results), total_blocks))

    st.caption(f"Scanned at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # v13.41: a phone cannot multi-select inside st.code(), so the fault list is
    # JOINED into one box per file (one copy icon) instead of one box per fault.
    # Nothing is truncated now - the old [:40] slice also hid the tail.
    def _file_report(path, res):
        L = [f"FILE={path}",
             f"exists={res.get('exists')} blocks={len(res['blocks'])} "
             f"faults={len(res['fails'])}"]
        if res["fails"]:
            L.append("-- faults --")
            L.extend(res["fails"])
        if res["table"]:
            L.append("-- blocks --")
            L.extend("%03d %s (line %d)" % (b["id"], b["name"], b["line"])
                     for b in res["table"])
        return "\n".join(L)

    _everything = "\n\n".join(_file_report(p, r) for p, r in results.items())

    with st.expander(f"📋 Copy the WHOLE scan ({total_fails} fault(s))",
                     expanded=bool(total_fails)):
        st.caption("Tap the copy icon at the top-right of the box, then paste it back.")
        st.code(_everything, language="text")
        st.download_button("⬇️ Download the scan as .txt",
                           data=_everything.encode("utf-8"),
                           file_name="blocks_scan_%s.txt"
                                     % datetime.now().strftime("%Y%m%d_%H%M%S"),
                           mime="text/plain",
                           width="stretch")

    for path, res in results.items():
        label = f"{path}  -  {len(res['blocks'])} block(s), {len(res['fails'])} fault(s)"
        with st.expander(label, expanded=bool(res["fails"])):
            if not res.get("exists"):
                st.caption("File absent - skipped.")
                continue
            st.code(_file_report(path, res), language="text")
            if res["table"]:
                st.markdown("**Manifest**")
                st.dataframe(res["table"], width="stretch", hide_index=True)
# @@END 006 TAB_SCAN


# @@BLOCK 007 TAB_PASTE deps=005
with tab_paste:
    st.caption(
        "Paste a WHOLE file here and check it before committing. This is the same "
        "engine the CLI runs, so if it is green here it is green there."
    )
    target = st.selectbox("Which file is this paste meant to be?",
                          list(VB.BLOCKED_FILES) + ["(something else)"])
    src = st.text_area("Paste the full file contents", height=260, key="bl_paste")

    if st.button("✅ Validate paste", type="primary"):
        if not src.strip():
            st.warning("Nothing pasted.")
        else:
            res = VB.audit_source(src, target)
            if res["ok"]:
                st.success(f"Frame OK - {len(res['blocks'])} block(s), ids contiguous, "
                           f"all closed, file compiles.")
            else:
                # v13.43: no [:40] slice - the count above already states the total,
                # so a slice only made the list and the number disagree.
                st.error(f"{len(res['fails'])} fault(s) found:")
                for f in res["fails"]:
                    st.code(f, language="text")
            if res["table"]:
                st.markdown("**Blocks found in the paste**")
                st.dataframe(res["table"], width="stretch", hide_index=True)

            if target in VB.BLOCKED_FILES and os.path.exists(os.path.join(ROOT, target)):
                # v13.40: block_ids() returns a LIST. `list - set` has no
                # list.__sub__, so CPython answers with the reflected set
                # subtraction and computes pasted - disk - i.e. `missing` came
                # out identical to `extra`. set() both sides.
                disk = set(VB.block_ids(os.path.join(ROOT, target)))
                pasted = {b[0] for b in res["blocks"]}
                missing = sorted(disk - pasted)
                extra = sorted(pasted - disk)
                if missing:
                    st.warning("Missing block id(s) that exist on disk: "
                               + ", ".join("%03d" % m for m in missing))
                if extra:
                    st.info("Extra block id(s) not on disk: "
                            + ", ".join("%03d" % x for x in extra))
                if not missing and not extra and res["ok"]:
                    st.success("Paste matches the on-disk block set exactly.")
# @@END 007 TAB_PASTE


# @@BLOCK 008 TAB_HOW deps=005
with tab_how:
    st.markdown(
        """
**Replacing a block - the only safe edit**

1. Open the file in the GitHub editor.
2. `Ctrl+F` and search `@@BLOCK 016 ` (include the space).
3. Search again for `@@END 016 `.
4. Select from the `# @@BLOCK 016` line **through** the `# @@END 016` line, inclusive.
5. Paste the replacement over the selection. Nothing outside those two lines changes.

**Rules**

* Never edit inside a block - replace the whole thing.
* Keep the id and the NAME byte-for-byte. `verify_blocks.py` matches on both.
* Blocks must stay in ascending id order, contiguous from `000`.
* Nothing but blanks and comments is allowed between an `@@END` and the next `@@BLOCK`.
* If a block's published names change, its dependent blocks must be replaced too -
  check the `deps=` line.

**Gate before every commit**
"""
    )
# @@END 008 TAB_HOW


# @@BLOCK 009 CANON_END deps=002
# In-browser stand-in for `python fix_end_names.py --apply`, so the frame can be
# repaired from a phone with no terminal.  Rewrites MARKER LINES ONLY.
def canon_end_names(src):
    """Return (fixed_text, changed_count).  Names every bare @@END from its @@BLOCK."""
    names, out, open_id, changed = {}, [], None, 0
    for ln in src.splitlines():
        mb = VB.BLOCK_RX.match(ln)
        if mb:
            if open_id is not None and names.get(open_id):
                _end = "# @@END %03d %s" % (open_id, names[open_id])
                if out and out[-1].strip().startswith("# @@EOF"):
                    out.insert(len(out) - 1, _end)
                else:
                    out.append(_end)
                changed += 1
            out.append(ln)
            open_id = int(mb.group(1))
            names[open_id] = mb.group(2)
            continue
        me = VB.END_RX.match(ln)
        if me and me.group(1):
            bid = int(me.group(1))
            if bid == open_id:
                open_id = None
            if names.get(bid):
                want = "# @@END %03d %s" % (bid, names[bid])
                if ln != want:
                    changed += 1
                out.append(want)
            else:
                out.append(ln)
            continue
        out.append(ln)
    if open_id is not None and names.get(open_id):
        _end = "# @@END %03d %s" % (open_id, names[open_id])
        if out and out[-1].strip().startswith("# @@EOF"):
            out.insert(len(out) - 1, _end)
        else:
            out.append(_end)
        changed += 1
    return "\n".join(out) + "\n", changed


st.divider()
with st.expander("🛠 Canonicalise @@END names (no terminal needed)", expanded=False):
    st.caption("Names every bare '# @@END NNN' from its matching '# @@BLOCK NNN NAME'. "
               "Download the result, then replace the file in GitHub with it.")
    _cn_file = st.selectbox("File to canonicalise", list(VB.BLOCKED_FILES), key="cn_file")
    if st.button("🛠 Canonicalise", type="primary", key="cn_go"):
        try:
            with open(os.path.join(ROOT, _cn_file), encoding="utf-8") as _cn_fh:
                _cn_src = _cn_fh.read()
            _cn_out, _cn_n = canon_end_names(_cn_src)
            _cn_res = VB.audit_source(_cn_out, _cn_file)
            if _cn_res["faults"]:
                st.session_state["cn_msg"] = (
                    f"WARNING: {_cn_res['faults']} fault(s) still present - check the Scan tab.")
            else:
                st.session_state["cn_msg"] = (
                    f"Frame OK. {_cn_n} marker line(s) rewritten, "
                    f"{len(_cn_res['blocks'])} block(s) intact.")
            st.session_state["cn_out"] = _cn_out
            st.session_state["cn_name"] = os.path.basename(_cn_file)
        except Exception as _cn_e:
            st.session_state["cn_msg"] = f"canonicalise failed: {_cn_e}"
            st.session_state["cn_out"] = ""
    if st.session_state.get("cn_msg"):
        if not st.session_state.get("cn_out"):
            st.error(st.session_state["cn_msg"])
        else:
            st.success(st.session_state["cn_msg"])
            st.download_button("⬇️ Download the fixed file",
                               data=st.session_state["cn_out"].encode("utf-8"),
                               file_name=st.session_state.get("cn_name", "fixed.py"),
                               mime="text/plain")
            st.code(st.session_state["cn_out"], language="python")
# @@END 009 CANON_END


# @@BLOCK 010 FIX_CHECK deps=002
# Behavioural companion to the frame scan. verify_blocks proves the @@BLOCK
# frame; it cannot see whether a FIX is still in the code. These are the exact
# strings the fix plan introduced, with the count each must appear at.
#
# v13.52 SELF-REFERENCE IS COMPUTED, NOT BAKED IN.  Three needles below point at
# THIS file, so each one also matches its own literal in this table. The want
# used to carry that +1 by hand, so editing this table silently moved the
# expected count and the gate went red on a pure rename. They now sit in
# _SELF_CHECKS with the CODE-only count, and run_fix_check() adds the 1 for the
# literal at run time.
#
# v13.52 A FAIL NAMES ITS LINE.  "got 1 want 2" alone never said WHERE, so a
# red gate could only be chased by eye. Every row now carries @line N of the
# first hit. @line 0 = the string is gone entirely; @line with a number = it is
# there but a second site was lost, or it is duplicated.
#
# v13.52 THE DNS/SMTP NEEDLE IS A STEM.  It used to be "DNS_FAILED, SMTP_FAILED):"
# and block 100's retention gate gained `and st_val != CONNECTION_FAILED` in
# v13.51, which dropped the colon and took the check red on a correct edit.
# Both real sites still carry the stem, so the stem is what is counted.
#
# The order check is flattened on BOTH sides and uses index(), not rindex():
# rindex() took the LAST occurrence of the first needle, so a second copy in a
# comment decided the comparison and the real call site was never looked at.
#
# v13.75: THE FLASH DRAIN, THE COMBO RENDER, THE RUNG FLOOR, THE TIMEOUT BREAKER,
# THE APP LOCAL-ONLY GATE AND THE PASTE NORMALISER GET ROWS. Every one of them is
# a behaviour a later reflow could quietly undo, and each is anchored on a shape
# only the real code carries - never on prose. Two of them (the flash drain and
# the drain guard) are ORDER pairs, because the bug was the drain's POSITION, not
# its existence: a needle for the call alone would pass with it back inside
# install().
#
# v13.76: FIX LOAD-1 GETS THREE ROWS. The paste prefilter is now driven by a
# progress callback, and the value of it is entirely in the WIRING - a bar that
# is drawn but never fed, or a callback the parse ignores, looks identical on
# screen for the first second and is useless on a 160,000-line paste. The
# signature, the builder and the call site are gated separately for that reason.
#
# v13.76: THE success_read ROW IS UNQUOTED. It was written as a quoted literal,
# but count() runs against app.py, where that statement carries no quote marks
# around it - so the quoted needle could only ever read 0. The literal lives in
# THIS file, so an unquoted needle cannot inflate its own count.
#
# v13.76 COMBO-2: the word-break row wants ONE now, not two. The renderer no
# longer draws the dimmed detail line under the combo, so the second
# `word-break:break-all;` went with it. The row is re-worded to match, and the
# combo-only contract is gated on the three shapes that actually hold it: the
# helper, the checkbox callback and the stripped return.
#
# v13.77: THE INSPECTOR CALLBACK GETS A ROW FOR THE DEFINITION. The row below the
# checkbox counted the CALL SITE only, and nothing anywhere counted the
# DEFINITION - so the whole fix-check stayed green while the app died with
#     NameError: name '_on_inspect_change' is not defined
# on the selectbox line itself (app.py:11111), before the panel could open. A
# gate satisfied by half a fix is not a gate. The two rows are deliberately
# adjacent and both want 1, so a call without a definition now reads FAIL on the
# second one instead of passing. _self is False, so the literal in this table
# does not inflate the count.
#
# v13.81: THE AI PROBE GETS FIVE ROWS, split three ways over two files. Three
# hold the classifier down: a closed output space, a scrub before anything
# leaves the box, and a probe that is its own tier rather than a free-text
# round trip. Two hold the page: the tab must have a BODY (`with tab_ai:`), not
# just a label in st.tabs(), and it must call the probe - a report-only tab that
# renders a paragraph and never dials is the exact shape this row set exists to
# catch. All five are _self False, so the literals in this table cannot inflate
# them - not even `with tab_ai:`, which this comment itself contains.
#
# v13.91 THE BODY CAP ROW MOVED WITH THE VALUE. It pinned
# `_BODY_SHOW_CHARS = 120000` and block 098 now defines 40000, so the row read
# got 0 want 1 on correct code - the same class of break as the DNS/SMTP colon.
# The cap's own label is "not 20000 any more", which 40000 still satisfies; the
# needle is only the carrier, so it tracks the value.
#
# v13.91 AND THE SCAN POOL GETS AN OWNER ROW. The keyword scan runs on three
# process-wide worker threads, and the whole isolation contract is that a worker
# PINS the scope it was handed before it touches the pool, the quarantine or
# proxy_meta. Without that pin every _rebind_scope() inside a scan resolves to
# whichever session reran last, so one user's scan samples another user's nodes
# and writes their scores. A row on the definition alone is not enough - the
# CALL is what does the work - so both are gated, adjacent, and both want 1.
_FIX_CHECKS = (
    ("status.py", "_PROXY_BLOCKED", 2, "proxy-blocked classifies as CONNECTION_FAILED"),
    ("status.py", "best = None", 1, "worse_of no longer seeds with UNKNOWN"),
    ("status.py", "backend|upstream|downstream", 1, "_RETRY owns the transient words"),
    ("app.py", "{len(_untried_local)} local", 2, "_untried_local is reported"),
    ("app.py", "# A 407 is a proxy answer", 1, "a 407 breaks the username loop"),
    ("app.py", "[status.py 006, 007]", 1, "P0-3 ledger pointer"),
    ("pages/3_Mailbox_Reader.py", "login_drop_count += 1", 1, "drop not double counted"),
    ("pages/4_Downloads.py", "template.format(**d)", 1, "delimiter honours spaced templates"),
    ("pages/4_Downloads.py", '_cut = raw.find("|", _colon + 1)', 1, "no pipe truncation"),
    ("engine.py", '_conf = getattr(_hosts, "conf", None)', 1, "engine reads hosts.conf"),
    ("engine.py", "state.cooldown_host(rung.host, 30.0)", 1, "cooldown table is armed"),
    ("engine.py", "def _local_to(domain, host):", 1, "pick_verdict checks locality"),
    ("fix_end_names.py", "(\\d{3})", 2, "marker id width matches verify_blocks (RE_BLOCK & RE_END)"),
    ("fix_end_names.py", "gate_faults", 3, "re-gate drives the exit code"),
    ("audit_frame.py", "TARGET_FILES as EXPECT_FILES", 1, "frame target is imported, not duplicated"),
    ("auth.py", "def require(", 1, "passkey gate exists"),
    ("auth.py", "def fit_css(", 1, "display fit exists"),
    ("app.py", "DNS_FAILED, SMTP_FAILED)", 2, "DNS/SMTP verdicts retained"),
    ("auth.py", "_fit_reset", 2, "Display Fit reset flag survives"),
    ("app.py", 'str_lit.session_state["_fit_reset"] = True', 1,
     "Reset Defaults reaches Display Fit"),
    ("pages/3_Mailbox_Reader.py", "auth.fit(st)", 1, "fit() called exactly once per page"),
    ("pages/4_Downloads.py", "from auth import user_file", 1,
     "Export Studio resolves user paths"),
    ("auth.py", "def fit_panel(", 1, "panel is its own function, not part of fit"),
    ("auth.py", "def fit(", 1, "fit() is CSS-only and defined once"),
    ("pages/3_Mailbox_Reader.py", "from auth import user_file", 1,
     "reader resolves per-user paths"),
    ("app.py", "importlib.reload(auth)", 1, "app survives a stale cached auth module"),
    ("auth.py", "def _anon_id(", 1, "pre-unlock identity is never a bare name"),
    ("auth.py", 'return "%s_%s" % (h, name) if name else h', 1, "user_file always prefixes"),
    ("pages/3_Mailbox_Reader.py", "_readable_text(th)", 1,
     "text colour is contrast-checked"),
    ("runstate.py", "def begin(", 1, "unfinished run lifecycle exists"),
    # ---- v13.48 resume / 407 / lag fixes ----
    ("app.py", "sorted(glob.glob(os.path.join(_res, \"unfinished_*.json\")), reverse=True)",
     1, "resume glob uses sorted(), not glob(reverse=)"),
    ("app.py", "def unfinished_remaining_count(", 1, "resume counts accounts, not files"),
    ("app.py", "unfinished_count = unfinished_remaining_count()", 1,
     "the Resume metric uses the helper"),
    ("app.py", "if _is_proxy_auth_fail(s):", 1, "raw 407 text is recognised, not normalised"),
    # 16 spaces of indent on the needle. The real call in app.py block 106 is the
    # only site carrying them, so an 8-space comment that NAMES the call can no
    # longer satisfy this row - which is exactly what happened: the comment in
    # block 105 spelled the call out and the row read got 2 want 1 on correct
    # code. Same class as P0-6, a gate must not be satisfiable by prose. Do not
    # shorten this needle back, and do not raise want to 2 - a second REAL
    # teardown would then pass unnoticed.
    ("app.py", "                executor.shutdown(wait=False)", 1,
     "a teardown does not drain the queue"),
    ("app.py", "_metric_phs", 2, "metric cells are built once, not per tick"),
    ("app.py", "for _ph, _ml, _mv in zip(_metric_phs, _metric_labels, _vals):", 1,
     "metric cells unpack label AND value, not a bare int"),
    # ---- v13.48 per-user isolation ----
    ("app.py", "own = str_lit.session_state.startup_entries", 1,
     "startup ledger dedupes per session, not per process"),
    ("pages/7_Logs.py", "_RES_IS_MINE", 4, "the log page proves whose directory it reads"),
    ("pages/7_Logs.py", "Strict: only my own directory", 1, "strict mode refuses a shared dir"),
    # ---- v13.75 flash position, combo render, transport breaker, paste parser ----
    # 4 spaces of indent: the drain is a statement of the page body, not of a
    # nested branch, so a copy pushed back inside a def would lose the indent.
    ("app.py", "    audit_log._render_flashes(str_lit)", 1,
     "the flash is drained under the header, not inside install()"),
    ("audit_log.py", 'if page_ not in _DEFER_PAGES:', 1,
     "install() skips the drain for a deferred page"),
    ("audit_log.py", '_DEFER_PAGES = frozenset({"app.py"})', 1,
     "app.py is the registered deferred page"),
    ("app.py", 'combo, _sep, detail = str(line).partition(" | ")', 1,
     "the bucket combo is split from the detail at the writer's separator"),
    ("app.py", "def _bucket_combo_html(line, col):", 1,
     "one bucket-line renderer, used by live and summary"),
    ("app.py", "word-break:break-all;", 1,
     "the combo wraps instead of scrolling"),
    ("app.py", "left / max(1, len(rungs))))", 1,
     "the per-rung share is capped, not floored at 3s"),
    ("app.py", "RUNG_COST_MIN, min(configured_to, RUNG_COST_MAX,", 1,
     "the rung floor is RUNG_COST_MIN"),
    ("app.py", "consecutive timeouts - the", 1,
     "two timeouts abandon the pass for DIRECT"),
    ("app.py", '"saw_port_block": False, "ran_direct": False', 1,
     "both tail flags are declared in the literal"),
    ("app.py", "_local_app = [h for h in app_hosts if _is_local_host(h)]", 1,
     "APP confirmation is local-only, like WRONG"),
    ("app.py", "def _normalise_combo_line(line):", 1, "the paste normaliser exists"),
    ("app.py", '_MAILTO_RE = re.compile(r"^mailto:\\s*", re.IGNORECASE)', 1,
     "mailto: prefixes are stripped"),
    ("app.py", 'if "|" in s:', 1, "a re-pasted bucket line is cut at the pipe"),
    # ---- v13.76 FIX LOAD-1: the parse must be reachable, fed and wired ----
    ("app.py", "def process_accounts(text, previous_valid, progress=None):", 1,
     "the parse accepts a progress callback"),
    ("app.py", "def _pf_progress(", 1,
     "the paste prefilter draws a live 0-100% bar"),
    ("app.py", "progress=_pf_progress)", 1,
     "the bar is wired into the parse, not merely drawn"),
    ("app.py", "fetched_msgs, success_read = msgs, True", 1,
     "the mailbox fetch binds success_read with the list"),
    ("app.py", "if success_read and fetched_msgs:", 1,
     "the fetch branch tests success_read, not the stale ok_read"),
    # ---- v13.76 COMBO-2 / INSPECT-1: combo only, and a checkbox row ----
    ("app.py", "def _combo_only(line):", 1, "the combo helper exists"),
    ("app.py", '{"line": f"{email}:{password}", "email": email,', 2,
     "both result returns carry the combo with no verdict tail"),
    ("app.py", 'if str_lit.checkbox("🔍 Inspect the contents of one category",', 1,
     "the inspector opens from a checkbox, not a collapsing expander"),
    ("app.py", 'key="bb_inspect_cat", on_change=_on_inspect_change)', 1,
     "the category inside the inspector is still a selectbox"),
    ("app.py", "def _on_inspect_change():", 1,
     "the inspector callback is DEFINED, not only called"),
    ("app.py", "_clean_items = [_combo_only(i) for i in selected_list_items]", 1,
     "the inspector display and download are combo-only"),
    ("app.py", "limit=limit, page=page, info=_info)", 1, "the reader passes a page"),
    ("app.py", 'key="bb_reader_next"', 1, "the reader has forward paging"),
    ("app.py", 'key="bb_reader_prev"', 1, "the reader has back paging"),
    ("app.py", "_BODY_SHOW_CHARS = 40000", 1, "the body cap is 40000, not 20000"),
    # ---- v13.91 the scan pool's owner pin: definition AND call ----
    ("app.py", "def _kw_scope() -> str:", 1,
     "the scan pool resolves an explicit owner scope"),
    ("app.py", "_pin_gate_scope(scope)", 1,
     "the scan worker PINS its owner before touching the pool"),
    ("pages/3_Mailbox_Reader.py", "return [THEME_FILE]", 1,
     "the reader theme has one source"),
    ("pages/6_User_Guide.py", "return [_a.user_file(\"theme.json\")]", 1,
     "the Guide theme has one source"),
    ("pages/6_User_Guide.py", "403 client_connect_forbidden_port` on every attempt", 1,
     "the troubleshooting table splits the three proxy tails"),
    # ---- v13.81: the AI probe tab, and the classifier it drives ----
    ("aiassist.py", "ALLOWED = frozenset({", 1,
     "the classifier's output space is a closed set"),
    ("aiassist.py", "def _scrub(", 1, "only scrubbed text leaves the box"),
    ("aiassist.py", "def probe()", 1, "the probe is the one tier that proves the key"),
    ("pages/2_Diagnostics.py", "with tab_ai:", 1, "the seventh tab has a body"),
    ("pages/2_Diagnostics.py", "aiassist.probe()", 1,
     "the tab is wired to a live call, not just a report"),
    # ---- v13.86: the crash, the header order, and the chat tier ----
    ("breach.py", "global _pw_thread, _pw_state", 1,
     "ensure_browser declares BOTH globals, not just the thread"),
    ("app.py", "render_proxy_audit", 2,
     "the audit is a function and is called under the header"),
    ("app.py", "with _nb_r:", 1, "the bell row's dead column carries the build tag"),
    ("app.py", "auth.admin_panel(str_lit)", 1,
     "the passkey manager is reachable and off the header stack"),
    ("pages/8_Breach.py", "auth.fit_panel(st)", 1,
     "the Display Fit panel is still on the page"),
    ("aiassist.py", "def _chat_payload(", 1,
     "the chat request body is built in one place"),
    ("aiassist.py", "def chat_stream(", 1, "the chat tier exists"),
    ("aiassist.py", "?alt=sse", 1, "chat streams, it does not block for the whole reply"),
    ("aiassist.py", 'add("chat_roles"', 1,
     "the payload shape is covered by the offline selftest"),
    ("pages/9_AI.py", "def _light_scrub(", 1,
     "the context scrub keeps whitespace instead of folding it"),
    ("pages/9_AI.py", "_ai_desc_done", 2,
     "the description opens once, then stays shut"),
    ("pages/9_AI.py", "with st.chat_message(", 3,
     "history, the question and the answer all render as chat turns"),
    ("pages/9_AI.py", 'aiassist.chat_stream(', 1, "the page dials the chat tier"),
    ("app.py", "_left_n = len(_left)", 1,
     "the remainder is counted once and the checked figure is derived from it"),
    ("app.py", "_checked, _total),", 1,
     "the notification reports the DERIVED pair, not the record's own count"),
)

# Needles that point at THIS file. want is the CODE-only count; the literal in
# this table is added at run time, so the number never has to be hand-edited.
_SELF_CHECKS = (
    ("pages/5_Blocks.py", "out.insert(len(out) - 1, _end)", 2, "@@EOF stays last"),
    ("pages/5_Blocks.py", "def run_fix_check():", 1, "one implementation, button and CLI"),
    ("pages/5_Blocks.py", "if _CLI_FIX_CHECK:", 3, "CLI dispatch stays wired (000, 002, 011)"),
)

# order matters in the verdict tail: a server answer must outrank retryable
_ORDER_CHECKS = (
    ("app.py", 'if flags.get("saw_login_drop"):',
     '    if retryable:\n        return None, RETRY', "LOGIN_DROPPED before retryable"),
    # v13.75: the drain must be AFTER the bell row and BEFORE notify.system_tick,
    # or it is back above the header or lost behind the tick's own work.
    ("app.py", "    notify.render_bell(str_lit)",
     "    audit_log._render_flashes(str_lit)", "the flash drains after the bell"),
    ("app.py", "    audit_log._render_flashes(str_lit)",
     "    notify.system_tick()", "the flash drains before the threshold tick"),
)


def _flat(s):
    """Whitespace-free projection, so a wrapped or re-indented needle still matches."""
    return "".join(str(s).split())


def _read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as _fh:
        return _fh.read()


def _hit_line(path, needle):
    """1-based line of the first hit, 0 when the string is gone entirely."""
    try:
        for _i, _ln in enumerate(_read(path).splitlines(), 1):
            if needle in _ln:
                return _i
    except Exception:
        pass
    return 0


def run_fix_check():
    """Run every fix check. Returns (rows, bad_count). No Streamlit calls, so the
    button and the CLI share one implementation."""
    _rows, _bad = [], 0

    def _one(_f, _needle, _want, _why, _self=False):
        nonlocal _bad
        if _self:
            _want += 1                      # the literal in the table above
        try:
            _n = _read(_f).count(_needle)
        except Exception as _e:
            _rows.append("ERROR %-26s %r  (%s)" % (_f, _needle, _e))
            _bad += 1
            return
        _ok = (_n == _want)
        if not _ok:
            _bad += 1
        _rows.append("%s %-26s got %d want %d @line %d  %s  [%s]"
                     % ("OK  " if _ok else "FAIL", _f, _n, _want,
                        _hit_line(_f, _needle), _needle, _why))

    for _f, _needle, _want, _why in _FIX_CHECKS:
        _one(_f, _needle, _want, _why)
    for _f, _needle, _want, _why in _SELF_CHECKS:
        _one(_f, _needle, _want, _why, _self=True)

    for _f, _a, _b, _why in _ORDER_CHECKS:
        try:
            _fs = _flat(_read(_f))
            _fa, _fb = _flat(_a), _flat(_b)
            _ok = ((_fa in _fs) and (_fb in _fs)
                   and (_fs.index(_fa) < _fs.index(_fb)))
        except Exception as _e:
            _rows.append("ERROR %-26s order check (%s)" % (_f, _e))
            _bad += 1
            continue
        if not _ok:
            _bad += 1
        _rows.append("%s %-26s order  [%s]" % ("OK  " if _ok else "FAIL", _f, _why))
    return _rows, _bad


st.divider()
with st.expander("🧪 Fix self-check (are the behavioural fixes still in?)", expanded=False):
    st.caption("Textual, like the gates: it proves the fix is still THERE, not that it "
               "behaves. A FAIL names the line it came from - @line 0 means the "
               "string is gone, a line number means a second site was lost.")
    if st.button("🧪 Run fix self-check", type="primary", key="fx_go"):
        _rows, _bad = run_fix_check()
        st.session_state["fx_out"] = "\n".join(_rows)
        st.session_state["fx_bad"] = _bad
    if st.session_state.get("fx_out"):
        if st.session_state.get("fx_bad"):
            st.error("%d check(s) FAILED - a fix is missing." % st.session_state["fx_bad"])
        else:
            st.success("All checks OK.")
        st.code(st.session_state["fx_out"], language="text")
# @@END 010 FIX_CHECK


# @@BLOCK 011 CLI_FIX_CHECK deps=000,010
# Headless entry so CI can exercise the self-check with no Streamlit server:
#
#     python3 pages/5_Blocks.py --fix-check
#
# Calls the same run_fix_check() the button calls.
# Exit 0 = every check OK, 1 = at least one check FAILED, 2 = could not run.
if _CLI_FIX_CHECK:
    _rows, _bad = run_fix_check()
    _okn = sum(1 for _r in _rows if _r.startswith("OK"))
    print("FIX-CHECK  pages/5_Blocks.py  (%d check(s): %d OK, %d FAIL/ERROR)"
          % (len(_rows), _okn, _bad))
    for _r in _rows:
        print("  " + _r)
    if _bad:
        print("FIX-CHECK: %d check(s) FAILED" % _bad)
        raise SystemExit(1)
    print("FIX-CHECK: OK")
    raise SystemExit(0)
# @@END 011 CLI_FIX_CHECK
# @@EOF
