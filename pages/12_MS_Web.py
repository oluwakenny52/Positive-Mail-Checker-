# @@FILE pages/12_MS_Web.py blocks=16 version=v13.86
# @@BLOCK 000 FILE_HEADER deps=-
"""
pages/12_MS_Web.py - Microsoft account check by real web sign-in, plus the
session it leaves behind.
===========================================================================
WHY A WEB PAGE AND NOT IMAP
---------------------------
Basic auth for personal Microsoft mail is dead, so an IMAP attempt answers
"Basic authentication is disabled" for any account without an app password.
ms_oauth.py covers XOAUTH2. This page covers the other route: it drives the
real login page and reads the verdict off the page, then exports the cookies
that route produces.

THE PASSKEY, AND WHY IT IS THE HARD PART
----------------------------------------
login.live.com now offers a passkey FIRST when the browser claims a platform
authenticator, and paints "Signing in with your passkey... / Verifying ..."
while it waits for a sheet a headless browser can never show. ms_web.py takes
the page's own escape hatch - the "Use your password" span - before Next, and
keeps taking it on the passkey screen if it appears anyway. The switch on this
page decides whether a CDP virtual authenticator is registered as well, so a
WebAuthn call answers or fails fast instead of hanging.

PROOF, NOT OPTIMISM
-------------------
A password submit is not a verdict. After it, ms_web.py opens the mailbox and
reads the result there. Only a mailbox that loads without a login form is
allowed to return valid.

WHAT IS WRITTEN, AND WHERE
--------------------------
Nothing, unless the run produces a valid session - and then only under this
passkey's own prefix, in <hash>_ms_cookies/. Four shapes per account:
Cookie-Editor JSON, Netscape cookies.txt, a key-cookie subset, and a
storage_state.json for re-injection. Two people on one deployment never share
a directory or a cookie.

WHAT IT COSTS
-------------
One browser launch per worker, one context per account. No proxy credit of its
own - it uses whatever proxy you paste here, or your own IP.
"""

import importlib
import json
import os
import sys
import threading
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
    """The owner's theme when it parses, else the defaults. Never raises."""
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
    '<p>Signs in the way you do - the real login page - reads the verdict off '
    'the page, and exports the session it leaves. The passkey prompt is taken '
    'out of the way before it can stall the run.</p></div>', unsafe_allow_html=True)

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

# INSTALL BEFORE require(), exactly as app.py block 007 and every other page do.
if hasattr(audit_log, "install"):
    audit_log.install(st, "pages/12_MS_Web.py")

auth.require(st, "Unlock MS Web Checker")

# One owner for the disabled set - no local literal, no local reader.
auth.page_gate(st, os.path.basename(__file__), "MS Web Checker")

auth.fit(st)                        # CSS only, before the first widget

auth.fit_panel(st)                  # the controls; collapsed until tapped

auth.admin_panel(st)                # the keyring, after the gate

# The first theme read ran before the gate, on the anonymous prefix.
_TH = _theme()
st.markdown(_css(), unsafe_allow_html=True)
# @@END 005 HERO_GATE

# @@BLOCK 006 MODULE_STATE deps=005
import ms_web

# ---- stale-module guard -------------------------------------------------------
# Streamlit Cloud keeps this process alive across 'Updated app!', so sys.modules
# keeps serving the copy imported first. Test a name only the CURRENT module
# has, never one the old copy also had - run_batch is that name.
if not (hasattr(ms_web, "run_batch") and hasattr(ms_web, "test_session")
        and hasattr(ms_web, "chromium_ready")):
    ms_web = importlib.reload(ms_web)

_OWNER_KEY = "_mw_owner"
_RESULTS_KEY = "_mw_results"
_STOP_KEY = "_mw_stop"
_LAST_DIR_KEY = "_mw_last_dir"


def _owner():
    try:
        return os.path.basename(auth.user_file("")) or ""
    except Exception:
        return ""


# A different passkey in this tab must not inherit the last one's rows.
_owner = _owner()
if st.session_state.get(_OWNER_KEY) != _owner:
    st.session_state[_OWNER_KEY] = _owner
    for _k in (_RESULTS_KEY, _STOP_KEY, _LAST_DIR_KEY):
        st.session_state.pop(_k, None)


@st.cache_resource(show_spinner=False)
def _ensure_chromium():
    """Install Chromium once per deployment, not once per run."""
    return ms_web.chromium_ready(install=True)


def _out_dir():
    """This passkey's cookie directory, resolved on THIS thread.

    Resolved here and passed down, never built inside a worker: user_file()
    reads st.session_state, and a worker thread has no session of its own.
    """
    try:
        return os.path.dirname(auth.user_file(os.path.join("ms_cookies", "x")))
    except Exception:
        return "ms_cookies"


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
with st.expander("\U0001f4d6 What this page does, what the passkey does, and what "
                 "the files are for", expanded=False):
    st.markdown(
        "**Why not IMAP.** Microsoft switched off basic auth for personal mail. "
        "An IMAP attempt answers *Basic authentication is disabled* even when the "
        "password is right - a false negative on every account. This page drives "
        "`login.live.com` instead and reads the verdict off the page.\n\n"
        "**The passkey.** Microsoft now offers a passkey as the *first* factor. "
        "In a headless browser that screen shows *Signing in with your passkey... "
        "/ Verifying ...* and waits for a sheet that never appears. This page "
        "takes the page's own escape hatch - the **Use your password** link - "
        "right after the address is typed and **before** Next, so the passkey "
        "screen is not reached at all. If it appears anyway, **Use your "
        "password** and **Sign in another way** are clicked on it, repeatedly, "
        "inside a bounded budget.\n\n"
        "**Virtual authenticator.** The switch in section 2 registers a CDP "
        "virtual authenticator. With it on, a WebAuthn call answers or fails "
        "immediately instead of hanging. It cannot *complete* a real passkey - "
        "no credential is registered on it - but it removes the stall. Off is "
        "the cleaner block; on is the fallback if a screen ever ignores the "
        "link.\n\n"
        "**The proof.** A password submit is not a verdict. After it the mailbox "
        "is opened, and only a mailbox that loads without a login form returns "
        "**valid**. A submit that bounces is reported as 2FA, not as valid.\n\n"
        "**The files.** Written only for a valid account, only under your own "
        "prefix: `_cookie_editor.json` (Cookie-Editor import), `_cookies.txt` "
        "(Netscape, for curl), `_key_cookies.json` (session-carrying cookies "
        "only) and `_storage_state.json` (re-injectable here). Import the JSON "
        "in Cookie-Editor, paste, Save, reload. Cookies expire - the "
        "`expirationDate` in the file says when.\n\n"
        "**Costs and limits.** No proxy credit of its own; it uses the proxies "
        "you paste or your own IP. Keep workers at 2-3 - a burst from one IP "
        "eventually raises Microsoft's risk engine and returns captchas. 2FA "
        "accounts correctly return **2FA**: the password is proven, the second "
        "factor cannot be answered headlessly."
    )
# @@END 007 DESCRIPTION

# @@BLOCK 008 INPUT deps=007
st.markdown("### 2. Accounts")
st.caption("One `email:password` per line. Duplicates and blank lines are dropped. "
           "Nothing is written until an account comes back valid.")

_paste = st.text_area("Combos", height=200, key="_mw_paste",
                      placeholder="someone@outlook.com:Password1\nother@hotmail.com:Password2")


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
        key = email.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append((email, password))
    return out


_accounts = _parse(_paste)
st.caption("**%d** usable combo(s)." % len(_accounts))
# @@END 008 INPUT

# @@BLOCK 009 SETTINGS deps=008
st.markdown("### 3. Run settings")

_ready, _ready_note = _ensure_chromium()
if not _ready:
    st.warning("Chromium is not ready: %s. Press the button below, then reload."
               % _ready_note)
    if st.button("Install Chromium now", width="stretch"):
        _ensure_chromium.clear()
        _ok, _note = ms_web.chromium_ready(install=True)
        st.success(_note) if _ok else st.error(_note)

_s1, _s2 = st.columns(2)
with _s1:
    _workers = st.slider("Workers", 1, 4, 2, 1, key="_mw_workers",
                         help="One browser per worker, one fresh context per "
                              "account. 2-3 is the sweet spot; more invites "
                              "captchas from one IP.")
with _s2:
    _vault = st.toggle("Virtual authenticator", key="_mw_vault", value=False,
                       help="Off: the passkey link is simply clicked and the "
                            "password is used. On: a CDP virtual authenticator is "
                            "registered too, so a WebAuthn call fails fast "
                            "instead of hanging.")

_proxy_blob = st.text_area("Proxies (optional, one per line, rotated)", height=100,
                           key="_mw_proxies",
                           placeholder="host:port\nuser:pass@host:port\nsocks5://host:port")
_proxies = [p.strip() for p in (_proxy_blob or "").splitlines() if p.strip()]
_bad_proxies = [p for p in _proxies if ms_web.parse_proxy(p) is None]
if _bad_proxies:
    st.caption("\u26a0 %d line(s) do not parse and will be ignored: %s"
               % (len(_bad_proxies), ", ".join(_bad_proxies[:3])))
st.caption("No proxies means your own IP. Each account takes the next line in "
           "turn. `parse_proxy` accepts host:port, user:pass@host:port and the "
           "socks5:// form.")

st.caption("Cookies land in your own folder: `%s/`" % _out_dir())
# @@END 009 SETTINGS

# @@BLOCK 010 RUN deps=009
st.markdown("### 4. Run")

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
    st.info("Stop asked. Accounts already in flight finish their current step.")

if _go:
    _stop = threading.Event()
    st.session_state[_STOP_KEY] = _stop
    _dir = _out_dir()
    st.session_state[_LAST_DIR_KEY] = _dir

    _bar = st.progress(0.0, text="starting")
    _live = st.empty()
    _guard = threading.Lock()

    def _progress(done, total, email, status):
        with _guard:
            try:
                _bar.progress(min(1.0, done / float(total)),
                              text="%d / %d - %s" % (done, total, status))
                _live.caption("last: `%s` -> **%s**" % (email, status))
            except Exception:
                pass

    try:
        _rows = ms_web.run_batch(_accounts, workers=_workers, proxies=_proxies,
                                 virtual_auth=_vault, out_dir=_dir,
                                 progress=_progress, stop=_stop)
    except Exception as _exc:
        _rows = []
        st.error("The run itself raised: %s: %s" % (type(_exc).__name__, _exc))

    st.session_state[_RESULTS_KEY] = _rows
    _bar.progress(1.0, text="finished")
    _counts = {}
    for _r in _rows:
        _counts[_r.get("status")] = _counts.get(_r.get("status"), 0) + 1
    _ledger("ms-web", "ran %d, valid %d" % (len(_rows), _counts.get("valid", 0)),
            n=len(_rows))
    st.success("Finished. %d account(s): %s"
               % (len(_rows), ", ".join("%s %d" % (k, v)
                                        for k, v in sorted(_counts.items()))))
# @@END 010 RUN

# @@BLOCK 011 RESULTS deps=010
_rows = st.session_state.get(_RESULTS_KEY) or []

if _rows:
    st.markdown("### 5. Results")
    _n = {}
    for _r in _rows:
        _n[_r.get("status")] = _n.get(_r.get("status"), 0) + 1
    _m = st.columns(5)
    _m[0].metric("Valid", _n.get("valid", 0))
    _m[1].metric("2FA", _n.get("twofa", 0))
    _m[2].metric("Invalid", _n.get("invalid", 0))
    _m[3].metric("Locked", _n.get("locked", 0))
    _m[4].metric("Error", _n.get("error", 0) + _n.get("unknown", 0))

    st.dataframe(
        [{"email": r.get("email"), "status": r.get("status"),
          "detail": r.get("detail"), "cookies": len(r.get("cookies") or []),
          "key": len(ms_web.key_cookies(r.get("cookies")))}
         for r in _rows],
        width="stretch", height=280, hide_index=True)

    _v = [r for r in _rows if r.get("status") == "valid"]
    if _v:
        st.success("%d valid session(s). Download them in section 6." % len(_v))
    _e = [r for r in _rows if r.get("status") in ("error", "unknown")]
    if _e:
        with st.expander("\u26a0 %d account(s) did not resolve" % len(_e)):
            st.caption("An `error` is a transport, timeout, browser or proxy "
                       "problem - not a fact about the account. Re-run those "
                       "before believing them.")
            for r in _e[:40]:
                st.caption("`%s` - %s" % (r.get("email"), r.get("detail")))

    st.download_button("\u2b07 Download the whole run as JSON",
                       data=json.dumps(
                           [{k: v for k, v in r.items() if k != "storage_state"}
                            for r in _rows], indent=2).encode("utf-8"),
                       file_name="ms_web_%s.json" % datetime.now().strftime("%Y%m%d_%H%M%S"),
                       mime="application/json", width="stretch")
else:
    st.markdown("### 5. Results")
    st.caption("Nothing yet. Paste combos and press Check accounts.")
# @@END 011 RESULTS

# @@BLOCK 012 DOWNLOADS deps=011
_v = [r for r in _rows if r.get("status") == "valid"]

if _v:
    st.markdown("### 6. Session downloads")
    st.caption("Cookie-Editor: Import -> paste the JSON -> Save -> reload the "
               "site. The Netscape file is for curl/wget. `storage_state.json` is "
               "for re-injecting here - it is the same session, not a new one.")

    for _i, _r in enumerate(_v):
        _email = _r.get("email") or "acct"
        with st.expander(_email, expanded=_i == 0):
            _c1, _c2, _c3 = st.columns(3)
            with _c1:
                st.download_button(
                    "Cookie-Editor JSON",
                    data=json.dumps(ms_web.to_cookie_editor(_r.get("cookies")),
                                    indent=2).encode("utf-8"),
                    file_name="%s_cookie_editor.json" % ms_web._slug(_email),
                    mime="application/json", key="ce_%d" % _i, width="stretch")
            with _c2:
                st.download_button(
                    "Netscape cookies.txt",
                    data=ms_web.to_netscape(_r.get("cookies")).encode("utf-8"),
                    file_name="%s_cookies.txt" % ms_web._slug(_email),
                    mime="text/plain", key="ns_%d" % _i, width="stretch")
            with _c3:
                _state = _r.get("storage_state")
                st.download_button(
                    "storage_state.json",
                    data=json.dumps(_state or {}, indent=2).encode("utf-8"),
                    file_name="%s_storage_state.json" % ms_web._slug(_email),
                    mime="application/json", key="ss_%d" % _i,
                    disabled=not _state, width="stretch")

            _key = ms_web.key_cookies(_r.get("cookies"))
            st.caption("Key cookies carried: %s"
                       % (", ".join(sorted(c.get("name") or "" for c in _key)) or "none"))
            _exp = [c for c in _r.get("cookies") or []
                    if isinstance(c.get("expires"), (int, float)) and c["expires"] > 0]
            if _exp:
                _soon = min(_exp, key=lambda c: c["expires"])
                st.caption("Earliest expiry: `%s` at %s"
                           % (_soon.get("name"),
                              datetime.fromtimestamp(_soon["expires"])
                              .strftime("%Y-%m-%d %H:%M")))

            with st.expander("Preview (names and values are sensitive)"):
                st.json(ms_web.to_cookie_editor(_key or _r.get("cookies")[:20]))

    _dir = st.session_state.get(_LAST_DIR_KEY)
    if _dir and os.path.isdir(_dir):
        st.caption("Also on disk under your prefix: `%s/`" % _dir)
# @@END 012 DOWNLOADS

# @@BLOCK 013 SESSION_REUSE deps=012
st.markdown("---")
st.markdown("### 7. Prove a saved session still works")
st.caption("Re-injects one `storage_state.json` into a fresh context and opens the "
           "mailbox. This is the honest test of an export - it spends no proxy "
           "credit of its own.")

_uploads = st.file_uploader("storage_state.json", type=["json"],
                            key="_mw_state_upload", accept_multiple_files=False)
if _uploads is not None and st.button("Test this session", width="stretch"):
    try:
        _loaded = json.loads(_uploads.getvalue().decode("utf-8"))
    except Exception as _exc:
        _loaded = {}
        st.error("That file is not JSON: %s" % _exc)
    if _loaded:
        with st.spinner("opening the mailbox"):
            _ok, _why = ms_web.test_session(_loaded, virtual_auth=_vault)
        if _ok:
            st.success("Session is alive - %s." % _why)
        else:
            st.error("Session did not work - %s." % _why)
            st.caption("Cookies expire. Re-check the account on this page to mint "
                       "a fresh set rather than re-importing the old one.")
        _ledger("ms-web test", _why)
# @@END 013 SESSION_REUSE

# @@BLOCK 014 NOTES deps=013
st.markdown("---")
with st.expander("\u2139 What each verdict means"):
    st.markdown(
        "| verdict | meaning |\n| --- | --- |\n"
        "| **valid** | password accepted **and** the mailbox opened without a "
        "login form. Cookies exported. |\n"
        "| **2FA** | password accepted, a second factor is demanded. The "
        "password is proven; MFA cannot be answered headlessly. |\n"
        "| **invalid** | Microsoft rejected the password, or no such account. |\n"
        "| **locked** | locked, suspended, blocked, or an unusual-activity "
        "interstitial. |\n"
        "| **error** | transport, timeout, browser or proxy. Not an account "
        "fact - re-run it. |\n\n"
        "A 2FA result is not a failure. It is the correct answer for an account "
        "that has a second factor, and the password behind it is confirmed."
    )
# @@END 014 NOTES

# @@BLOCK 015 FOOTER deps=014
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
# @@END 015 FOOTER
# @@EOF
