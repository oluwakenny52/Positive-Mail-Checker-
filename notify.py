"""notify.py - per-user, bounded, file-backed notifications.  v13.74

WHY A FILE AND NOT session_state
--------------------------------
session_state is what was killing the container. A notification ring is
append-heavy and read rarely, so it lives on disk and nothing of it is held in
memory between reads. The bell and the Notifications page read the SAME source,
so they can never disagree.

WHERE IT LIVES
--------------
auth.user_dir() -> data/<unlocked hash>/notifications.jsonl. Per user, and
`data/` is already in .gitignore. Headless (a selftest, no Streamlit) falls back
to data/anonlocal, so nothing is ever written bare into the repo root.

BOUNDS
------
MAX_LINES rows, trimmed to that once TRIM_AT is passed, written to .tmp and
os.replace()d. A 300-row file is ~90 KB and cannot grow.

v13.71: THE DEDUPE MAP IS NOW PRUNED.  It held one pair per (scope, key) for the
life of the process and was never emptied, so every condition that had ever fired
for every user who had ever visited stayed resident. Past DEDUPE_MAX entries the
expired pairs are dropped; the same pass trims the per-scope throttle map.

v13.72: THE PRUNE RAN ONLY ON A KEYED CALL.  _prune() sat inside `if key:`, so a
keyless add() - a call that deliberately wants every occurrence - never pruned
anything and the map grew exactly as before. It runs at the top of the lock now,
before the branch, so both shapes prune.

v13.73: FIVE DEFECTS IN THE PRUNE, THE ID AND THE WRITE.
1. THE WINDOW WAS THE CALLER'S, NOT THE MODULE'S.  _prune(now, dedupe) cut off at
   `now - dedupe`, so a short-window caller (30 s) dropped pairs that a 600 s
   caller still needed and its dedupe silently stopped working. The cutoff is
   max(dedupe, SYS_REPEAT_SECONDS) - the longest window in the module - which is
   what v13.71's own comment already claimed.
2. THE PRUNE WAS PURELY SIZE-TRIGGERED.  Under DEDUPE_MAX pairs nothing was ever
   dropped, so a deployment with a handful of keys kept every expired pair for
   the life of the process. _prune now also runs every PRUNE_EVERY adds.
3. THE ID WAS TWO NUMBERS CONCATENATED - "%d%03d" - and counts() compares ids as
   STRINGS to find the unseen tail. That ordering survived only because the
   millisecond part is always 13 digits and happens to dominate; _seq wrapping to
   0 inside one millisecond would have inverted it. The id is one monotonic
   integer now, zero-padded to 16, so string order IS numeric order.
4. THE .tmp FILE WAS NEVER CLEANED.  A failed write left notifications.jsonl.tmp
   behind for good, one per failure, next to the log. Both writers remove it now.
5. THE DIRECTORY WAS NEVER CREATED.  Only the anon fallback in _dir() made it; if
   auth.user_dir() handed back a path that did not exist yet, every write failed
   silently and the bell stayed empty with no error anywhere. _write_rows and
   _write_seen makedirs first.
Also: the system_tick throttle was read and written OUTSIDE the lock, so two
threads both passed it and both raised the same alert; and mark_seen wrote "" when
the last row carried no id, which marked the whole ring unseen again.

v13.74: THE RAM ALARM WAS A PERMANENT FALSE ALARM, AND IT IS REBUILT HERE.
--------------------------------------------------------------------------------
The old test was:

    killer = cused or rss
    frac = killer / lim
    if frac >= 0.86: critical

Three things made that wrong on a healthy box:

1. IT COUNTED PAGE CACHE.  memory.current includes the page cache, and the
   kernel hands that back before it kills anything. A container can sit at 90%
   indefinitely on cache alone. Measured against it, 86% was not a warning
   level, it was the resting floor - so the alarm was on from the moment the app
   was warm and never went off. The figure used now is the WORKING SET, read from
   memory.stat: anon + max(0, file - inactive_file) + slab + sock. That is the
   memory that cannot be reclaimed, which is the memory that can actually kill.
2. IT RE-FIRED EVERY TEN MINUTES.  SYS_REPEAT_SECONDS was 600 and the dedupe key
   was constant, so the same unchanged reading raised a fresh critical four times
   an hour. The level is now LATCHED per user: a level change notifies at once, a
   sustained level re-notifies only after RAM_REPEAT_SECONDS (30 min), and a drop
   back below the warn line clears the latch so the next rise is news again.
3. THE ADVICE WAS WRONG WHEN THE PAYLOAD WAS SMALL.  "Press Free my RAM" is
   useless advice against a 2 KB payload. The suggestion is chosen from the
   payload size now: under 1 MB it names a restart first and says plainly that
   trimming cannot move the figure.

Both scales are kept. The raw fraction still raises a critical at 97%, because a
genuinely full container is an emergency even if most of it is cache - but the
working-set figure is what decides warn and critical in normal running. A reading
is only taken when a limit file exists, and every new field degrades to 0, so a
kernel without memory.stat falls back to the old behaviour rather than going
silent.

DEDUPE - AND WHY IT IS PER USER
-------------------------------
`key` plus a window, keyed on (scope, key). A condition that is still true bumps
a counter instead of adding a row, so a ten-minute RAM squeeze is one
notification. The SCOPE is in the key because the throttle and the dedupe are
process values: without it user A's low-RAM alert would mute user B's.

THREADS
-------
Every writer can run on the alive-pool daemon, the first-probe thread or the run
heartbeat, so there is one RLock and no session_state in this module.

FAILURE MODE
------------
Every public function swallows: a missing /proc, an unwritable directory or a
stale cached module degrades to "no notification", never to a raised exception on
the script thread.
"""

from __future__ import annotations

import json
import os
import threading
import time

MAX_LINES = 300
TRIM_AT = 450
LOG_NAME = "notifications.jsonl"
SEEN_NAME = "notify_seen.json"
# v13.71: prune the dedupe map once it passes this many pairs.
DEDUPE_MAX = 400
# v13.73: and also every this many adds, whatever the map size.
PRUNE_EVERY = 64

LEVELS = ("info", "warn", "critical")
LEVEL_COLOR = {"info": "#38bdf8", "warn": "#facc15", "critical": "#ef4444"}
LEVEL_ICON = {"info": "\u2139\ufe0f", "warn": "\u26a0\ufe0f", "critical": "\U0001f6a8"}

SYS_MIN_SECONDS = 30.0
SYS_REPEAT_SECONDS = 600.0
# v13.74: thresholds on the WORKING SET, not on the cache-inclusive figure.
# 0.80 of unreclaimable memory is genuinely tight; 0.90 is a real squeeze. The
# raw fraction keeps a 0.97 emergency line for a container that is full even
# after the cache is counted in.
RAM_WARN = 0.80
RAM_CRIT = 0.90
RAM_RAW_CRIT = 0.97
# v13.74: how often a SUSTAINED level may repeat itself. Ten minutes was four
# times an hour over a reading that had not changed.
RAM_REPEAT_SECONDS = 1800.0
# v13.74: below this payload, trimming cannot move the figure and the advice
# says so instead of pointing at the trim button.
RAM_SMALL_PAYLOAD = 1024 * 1024
DISK_WARN_B = 250 * 1024 * 1024
DISK_CRIT_B = 60 * 1024 * 1024
SESS_WARN_B = 25 * 1024 * 1024

_lock = threading.RLock()
_dedupe = {}
_last_sys = {}
# v13.74: scope -> [level, last_fired_ts]. The latch that stops the repeat.
_level_seen = {}
_seq = 0
_adds = 0


# ---------------------------------------------------------------------------
# identity and storage
# ---------------------------------------------------------------------------
def _scope():
    """The unlocked prefix, so dedupe and throttling are per user."""
    try:
        import auth
        return os.path.basename(auth.user_file("")) or "anon"
    except Exception:
        return "anon"


def _dir():
    """This user's own directory under data/. Created on demand."""
    try:
        import auth
        return auth.user_dir()
    except Exception:
        d = os.path.join("data", "anonlocal")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        return d


def _path(name):
    return os.path.join(_dir(), name)


def _log_path():
    return _path(LOG_NAME)


def _read_rows():
    rows = []
    try:
        p = _log_path()
        if not os.path.exists(p):
            return rows
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and rec.get("id"):
                    rows.append(rec)
    except Exception:
        pass
    return rows


def _write_rows(rows):
    p = _log_path()
    tmp = p + ".tmp"
    try:
        # v13.73: the directory is not guaranteed to exist - only the anon
        # fallback used to create it, so a real user's first write could fail
        # silently and leave the bell permanently empty.
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            for rec in rows:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        os.replace(tmp, p)
        return True
    except Exception:
        # v13.73: a failed write used to strand the .tmp file for good.
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


def _seen_id():
    try:
        p = _path(SEEN_NAME)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as fh:
            return str((json.load(fh) or {}).get("last") or "")
    except Exception:
        return ""


def _write_seen(last):
    p = _path(SEEN_NAME)
    tmp = p + ".tmp"
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"last": str(last or "")}, fh)
        os.replace(tmp, p)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass


def _prune(now, window=SYS_REPEAT_SECONDS, force=False):
    """Drop dedupe pairs whose window has expired. Called under _lock.

    v13.71: without this the map only ever grew. The longest window in the module
    is SYS_REPEAT_SECONDS, so a pair older than that can never suppress anything
    again and is safe to forget.

    v13.73: the cutoff uses max(window, SYS_REPEAT_SECONDS). It used to use the
    CALLER's window, so a 30 s caller expired pairs a 600 s caller still needed.
    `force` lets the add counter drive a sweep even while the map is small.

    v13.74: and the RAM level latch is swept on the same pass, so a user who has
    gone away leaves no entry behind.
    """
    try:
        try:
            span = max(float(window), SYS_REPEAT_SECONDS)
        except Exception:
            span = SYS_REPEAT_SECONDS
        if force or len(_dedupe) > DEDUPE_MAX:
            cutoff = float(now) - span
            for k in [k for k, v in _dedupe.items() if float(v[0]) < cutoff]:
                _dedupe.pop(k, None)
        if force or len(_last_sys) > DEDUPE_MAX:
            cutoff = float(now) - SYS_MIN_SECONDS
            for k in [k for k, v in _last_sys.items() if float(v) < cutoff]:
                _last_sys.pop(k, None)
        if force or len(_level_seen) > DEDUPE_MAX:
            cutoff = float(now) - max(RAM_REPEAT_SECONDS, span)
            for k in [k for k, v in _level_seen.items()
                      if float(v[1] or 0.0) < cutoff]:
                _level_seen.pop(k, None)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------
def add(level, kind, text, suggestion="", key="", dedupe=SYS_REPEAT_SECONDS):
    """Record one notification. Returns its id, or None when deduped."""
    global _seq, _adds
    level = level if level in LEVELS else "info"
    text = str(text or "").strip()
    if not text:
        return None
    now = time.time()
    try:
        with _lock:
            # v13.72: BEFORE the `if key:` branch, so a keyless call prunes too.
            # v13.73: and every PRUNE_EVERY adds, not only past DEDUPE_MAX.
            _adds = (_adds + 1) % PRUNE_EVERY
            _prune(now, dedupe, force=(_adds == 0))
            if key:
                dkey = (_scope(), key)
                prev = _dedupe.get(dkey)
                if prev is not None and (now - prev[0]) < float(dedupe):
                    prev[1] += 1
                    return None
                _dedupe[dkey] = [now, 1]
            rows = _read_rows()
            _seq = (_seq + 1) % 1000
            rec = {
                # v13.73: ONE monotonic integer, zero-padded. Two concatenated
                # fields were only accidentally ordered, and counts() compares
                # these as strings.
                "id": "%016d" % (int(now * 1000) * 1000 + _seq),
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "epoch": round(now, 1),
                "level": level,
                "kind": str(kind or "")[:40],
                "text": text[:1200],
                "suggestion": str(suggestion or "")[:600],
            }
            rows.append(rec)
            if len(rows) > TRIM_AT:
                rows = rows[-MAX_LINES:]
            _write_rows(rows)
            return rec["id"]
    except Exception:
        return None


def entries(limit=80, level=None):
    """Newest first. `level` filters to one level."""
    try:
        rows = _read_rows()
        if level:
            rows = [r for r in rows if r.get("level") == level]
        return list(reversed(rows[-int(limit or 80):]))
    except Exception:
        return []


def counts():
    """{total, unseen, crit, crit_unseen} - the badge reads this."""
    try:
        rows = _read_rows()
        last = _seen_id()
        unseen = [r for r in rows if str(r.get("id") or "") > last] if last else rows
        return {
            "total": len(rows),
            "unseen": len(unseen),
            "crit": sum(1 for r in rows if r.get("level") == "critical"),
            "crit_unseen": sum(1 for r in unseen if r.get("level") == "critical"),
        }
    except Exception:
        return {"total": 0, "unseen": 0, "crit": 0, "crit_unseen": 0}


def mark_seen():
    try:
        with _lock:
            rows = _read_rows()
            # v13.73: writing "" when the last row has no id marked the whole
            # ring unseen again on the next counts().
            if rows and rows[-1].get("id"):
                _write_seen(rows[-1]["id"])
    except Exception:
        pass


def clear():
    try:
        with _lock:
            _write_rows([])
            _write_seen("")
    except Exception:
        pass


def dismiss(nid):
    try:
        with _lock:
            rows = [r for r in _read_rows() if str(r.get("id")) != str(nid)]
            _write_rows(rows)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# system sampling
# ---------------------------------------------------------------------------
def _cgroup(paths):
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="ignore") as fh:
                raw = fh.read().strip()
            if not raw:
                continue
            if raw == "max":
                return 0
            n = int(raw)
            if 0 < n < (1 << 62):
                return n
        except Exception:
            continue
    return 0


def _cgroup_stat():
    """memory.stat as a dict, or {} where the kernel has no cgroup v2."""
    out = {}
    for p in ("/sys/fs/cgroup/memory.stat",
              "/sys/fs/cgroup/memory/memory.stat"):
        try:
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    bits = line.split()
                    if len(bits) == 2 and bits[1].isdigit():
                        out[bits[0]] = int(bits[1])
            if out:
                return out
        except Exception:
            continue
    return out


def _ram():
    """(rss, cgroup_used, cgroup_limit). Zeros off Linux."""
    rss = 0
    try:
        with open("/proc/self/status", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) * 1024
                    break
    except Exception:
        pass
    return (rss,
            _cgroup(("/sys/fs/cgroup/memory.current",
                     "/sys/fs/cgroup/memory/memory.usage_in_bytes")),
            _cgroup(("/sys/fs/cgroup/memory/memory.limit_in_bytes",)))


def _ram_detail():
    """Working-set detail. Every field degrades to 0, never raises.

    v13.74: THE FIGURE THE ALARM SHOULD HAVE USED. memory.current counts page
    cache, which the kernel reclaims before it kills anything - so a warm
    container reads "90% used" on cache alone and the old 86% threshold sat
    below the resting floor. The working set is what cannot be reclaimed:

        anon            the process's own heap
      + file - inactive_file   mapped and touched pages the kernel can drop
      + slab + sock     kernel structures for this container

    `reclaimable` is reported beside it so the message can say how much of the
    total is cache, which is the part that makes the raw percentage alarming
    and harmless at the same time.
    """
    rss, cused, lim = _ram()
    stat = _cgroup_stat()
    anon = int(stat.get("anon") or 0)
    fil = int(stat.get("file") or 0)
    inactive = int(stat.get("inactive_file") or 0)
    slab = int(stat.get("slab") or 0)
    sock = int(stat.get("sock") or 0)
    reclaimable = min(fil, inactive) if fil else 0
    if not (anon or fil or slab or sock):
        # No memory.stat: fall back to RSS as the working set.
        working = rss
        reclaimable = max(0, (cused or 0) - rss)
    else:
        working = anon + max(0, fil - inactive) + slab + sock
    return {"rss": rss, "used": cused, "lim": lim,
            "working": working, "reclaimable": reclaimable,
            "has_stat": bool(stat)}


def _disk_free():
    try:
        v = os.statvfs(os.getcwd())
        return int(v.f_bavail) * int(v.f_frsize)
    except Exception:
        return 0


def _mb(n):
    try:
        return "%.0f MB" % (float(n) / 1048576.0)
    except Exception:
        return "?"


def _ram_advice(sess):
    """What to actually do, chosen from the payload size.

    v13.74: "Press Free my RAM" against a 2 KB payload moves nothing and reads
    as broken advice. Under RAM_SMALL_PAYLOAD the restart comes first and the
    message says plainly that trimming cannot shift the figure.
    """
    try:
        small = int(sess or 0) < RAM_SMALL_PAYLOAD
    except Exception:
        small = True
    if small:
        return ("Restart the app - a fresh process drops the whole resident floor "
                "and is the only thing that resets it. Then keep Workers Start "
                "low. The payload is small, so trimming it will not move this.")
    return ("Press Free my RAM, set Workers Start to 10-20, shorten the paste, "
            "then reboot the app. Nothing on disk is lost by any of it.")


def _ram_level(frac, raw_frac):
    """(level, why) from the working-set fraction, with a raw emergency line."""
    if raw_frac >= RAM_RAW_CRIT:
        return "critical", "raw"
    if frac >= RAM_CRIT:
        return "critical", "working"
    if frac >= RAM_WARN:
        return "warn", "working"
    return "", ""


def system_tick(force=False, session_bytes=0):
    """Raise RAM / disk / payload notifications. Throttled per user, deduped.

    v13.74: THE RAM TEST IS THE WORKING SET NOW, AND THE LEVEL IS LATCHED.
    See the module docstring. In short: cache is subtracted before the
    percentage is taken, a level notifies on CHANGE only, and a level that is
    still true re-notifies after RAM_REPEAT_SECONDS rather than every ten
    minutes. A drop below the warn line clears the latch, so the next rise is
    news again.
    """
    now = time.time()
    scope = _scope()
    # v13.73: the throttle was read AND written outside the lock, so two threads
    # both passed it and both raised the same alert. Held only for the decision.
    try:
        with _lock:
            if not force and (now - float(_last_sys.get(scope, 0.0))) < SYS_MIN_SECONDS:
                return 0
            _last_sys[scope] = now
    except Exception:
        pass
    made = 0
    try:
        d = _ram_detail()
        rss = d["rss"]
        cused = d["used"]
        lim = d["lim"]
        working = d["working"] or rss
        if lim and working:
            frac = float(working) / float(lim)
            raw_frac = float(cused or rss) / float(lim)
            level, why = _ram_level(frac, raw_frac)
            fire = False
            if level:
                prev = _level_seen.get(scope)
                prev_level = str(prev[0]) if prev else ""
                prev_ts = float(prev[1] or 0.0) if prev else 0.0
                if level != prev_level:
                    fire = True
                elif (now - prev_ts) >= RAM_REPEAT_SECONDS:
                    fire = True
                if fire:
                    _level_seen[scope] = [level, now]
            else:
                _level_seen.pop(scope, None)
            if fire:
                _cache_note = ""
                if d["reclaimable"]:
                    _cache_note = (" %s of the %s total is reclaimable cache, "
                                   "which the kernel frees before it kills."
                                   % (_mb(d["reclaimable"]), _mb(cused)))
                if why == "raw":
                    _head = ("Container RAM is genuinely full: %s of %s (%.0f%% raw, "
                             "%s working)." % (_mb(cused), _mb(lim), raw_frac * 100,
                                               _mb(working)))
                else:
                    _head = ("Container RAM working set is %s of %s (%.0f%%), which "
                             "is memory that cannot be reclaimed."
                             % (_mb(working), _mb(lim), frac * 100))
                made += bool(add(
                    level, "ram", _head + _cache_note,
                    _ram_advice(session_bytes),
                    key="ram-" + level))
        free = _disk_free()
        if free:
            if free <= DISK_CRIT_B:
                made += bool(add(
                    "critical", "disk",
                    "Only %s of disk free - a result write can fail with ENOSPC."
                    % _mb(free),
                    "Export what you need, then Delete my cache files and Delete my "
                    "RESULT files, then reboot.", key="disk-crit"))
            elif free <= DISK_WARN_B:
                made += bool(add(
                    "warn", "disk",
                    "Low free disk space: %s left." % _mb(free),
                    "Clear cache and old result files before the next run.",
                    key="disk-warn"))
        try:
            sess = int(session_bytes or 0)
        except Exception:
            sess = 0
        if sess >= SESS_WARN_B:
            made += bool(add(
                "warn", "payload",
                "My session payload is %s - this is the part that causes the kills."
                % _mb(sess),
                "Press Free my RAM. Your files on disk are untouched by it.",
                key="payload"))
    except Exception:
        pass
    return made


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
_BELL_CSS = """
<style>
[data-testid="stPopover"] button {
    border-radius: 999px !important;
    border: 1px solid rgba(255,255,255,.18) !important;
    padding: .18rem .55rem !important;
    font-weight: 700 !important;
    min-height: 2.1rem;
}
[data-testid="stPopover"] button:hover { border-color: #8b5cf6 !important; }
.nt-row { display:flex; gap:8px; align-items:flex-start; padding:5px 0;
          border-bottom:1px solid rgba(255,255,255,.07); }
.nt-ico { font-size:.9rem; line-height:1.2; }
.nt-txt { font-size:.76rem; line-height:1.35; flex:1; }
.nt-when { font-size:.63rem; opacity:.55; }
.nt-sug { font-size:.71rem; opacity:.82; margin-top:2px; }
.nt-kind { font-size:.6rem; opacity:.6; text-transform:uppercase; letter-spacing:.04em; }
</style>
"""


def _esc(text):
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_bell(st):
    """The bell, the red count and the dropdown. Degrades to a caption."""
    try:
        c = counts()
    except Exception:
        c = {"unseen": 0, "crit_unseen": 0, "total": 0}
    n = int(c.get("unseen") or 0)
    label = "\U0001f514" if not n else "\U0001f514 :red[**%s**]" % ("99+" if n > 99 else n)
    try:
        st.markdown(_BELL_CSS, unsafe_allow_html=True)
        with st.popover(label, help="Notifications (%d unread)" % n):
            h1, h2 = st.columns([0.55, 0.45])
            with h1:
                st.markdown("**Notifications**")
            with h2:
                if n:
                    st.caption("%d unread" % n)
            if c.get("crit"):
                st.caption("%d critical in total" % c["crit"])

            rows = entries(limit=25)
            if not rows:
                st.caption("Nothing yet. Resource alerts and run events land here.")
            for rec in rows:
                lvl = rec.get("level") or "info"
                st.markdown(
                    '<div class="nt-row"><div class="nt-ico">%s</div>'
                    '<div class="nt-txt"><span style="color:%s">%s</span>'
                    ' <span class="nt-kind">%s</span>'
                    '<div class="nt-when">%s</div>%s</div></div>'
                    % (LEVEL_ICON.get(lvl, "\u2139\ufe0f"),
                       LEVEL_COLOR.get(lvl, "#e6ebff"),
                       _esc(rec.get("text")),
                       _esc(rec.get("kind")),
                       _esc(rec.get("ts")),
                       ('<div class="nt-sug">\u2192 %s</div>'
                        % _esc(rec.get("suggestion")))
                       if rec.get("suggestion") else ""),
                    unsafe_allow_html=True)

            st.markdown("---")
            b1, b2 = st.columns(2)
            with b1:
                st.button("Mark all read", key="nt_mark", on_click=mark_seen,
                          width="stretch")
            with b2:
                st.button("Clear all", key="nt_clear", on_click=clear,
                          width="stretch")
            try:
                st.page_link("pages/1_Notifications.py",
                             label="Open the notifications page", width="stretch")
            except Exception:
                st.caption("Full list: pages/1_Notifications.py")
    except Exception:
        try:
            st.caption("\U0001f514 %d" % n)
        except Exception:
            pass
