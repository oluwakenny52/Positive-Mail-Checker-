# @@FILE auth.py blocks=6 version=v13.86
# @@BLOCK 000 HEADER deps=-
"""auth.py - per-user passkey gate and display-fit controls.

Import-clean: stdlib only, no Streamlit at module level.

Every page calls, in this order:

    import auth
    auth.require(st)      # unlock or stop
    auth.fit(st)          # CSS ONLY - must be early, before the first widget

...and then, AFTER the page header:

    auth.fit_panel(st)    # the controls, where a display control belongs

fit() and fit_panel() are deliberately separate. The CSS has to land as early as
possible so the first paint is already scaled; the panel has to land after the
title or it pushes the header down. One function cannot do both.

v13.47: the deployed copy had drifted - the panel was back inside fit() and
fit_panel() did not exist at all, so every caller of fit_panel() died with
AttributeError and the Reset button still wrote the slider keys after the
sliders were built. fit() is CSS-only again and the reset travels through an
on_click handler, which Streamlit runs BEFORE the script body.

Because Streamlit re-runs a page in the SAME process, a module imported before a
redeploy stays in sys.modules and keeps answering with the old shape. Callers
guard with importlib.reload() - see the note in block 004.

The passphrase is salted-sha256 hashed into passkey.json. It is a LOCK, not
encryption: per-user files are separated by the hash PREFIX, they are not
encrypted at rest.

passkey.json holds a LIST of keys, so several people can share one deployment.
"Forget this passkey" removes only yours. "Forget all" removes every key.
"""

import hashlib
import json
import os
import secrets
import time

PASSKEY_FILE = "passkey.json"
SALT_BYTES = 16
# Hex chars kept from the sha256 = 64 bits. Do NOT raise this casually:
# match_key re-derives with the CURRENT value, so every stored hash orphans.
HASH_LEN = 16
MIN_LEN = 8
# @@END 000 HEADER


# @@BLOCK 001 KEYS deps=000
import threading

# One lock for every read-modify-write on passkey.json. _save() is atomic for the
# WRITE, but add_key() and the two forget_* calls read the list first, so two
# people creating a passkey at the same moment both built from the same snapshot
# and the second os.replace() dropped the first's key. Reentrant because
# forget_current() is called from inside require() while a caller may already
# hold it.
_key_lock = threading.RLock()


def _digest(phrase, salt):
    return hashlib.sha256((salt + "\x00" + phrase).encode("utf-8")).hexdigest()[:HASH_LEN]


def _norm(phrase):
    """Comparison form: trimmed, single-spaced, casefolded.

    v13.75: THIS IS THE "Wrong passphrase" FIX. The comparison was exact-only, so
    a phone keyboard that capitalises the first letter, or a paste that carries a
    trailing space, rejected a correct phrase. The exact hash is still tried
    FIRST, so case still distinguishes two keys that would otherwise collide; the
    normalised form is only a fallback.
    """
    return " ".join((phrase or "").split()).casefold()


def _load():
    try:
        with open(PASSKEY_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("keys"), list):
            # A hand-edited or half-written record used to crash compare_digest
            # (str vs None) and surface as a bare exception, not "wrong phrase".
            data["keys"] = [k for k in data["keys"]
                            if isinstance(k, dict) and isinstance(k.get("hash"), str)]
            return data
    except Exception:
        pass
    return {"keys": []}


def _save(data):
    try:
        tmp = PASSKEY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, PASSKEY_FILE)
    except Exception:
        pass


def add_key(phrase, label="", admin=False):
    """Create a passkey, persist it, return its hash.

    v13.75: THE FIRST KEY IS THE ADMIN, and every key now stores its phrase. The
    phrase is stored in clear beside the salted hash because there is no way to
    recover it from a hash, and the admin has to be able to read it back.
    passkey.json is therefore a keyring, not a secret: whoever holds the file
    holds every phrase.
    """
    phrase = (phrase or "").strip()
    with _key_lock:
        data = _load()
        salt = secrets.token_hex(SALT_BYTES)
        h = _digest(phrase, salt)
        data["keys"].append({"salt": salt, "hash": h,
                             "hash_n": _digest(_norm(phrase), salt),
                             "phrase": phrase[:120],
                             "label": (label or "").strip()[:40],
                             "admin": bool(admin) or not data["keys"],
                             "created": int(time.time())})
        _save(data)
    return h


def match_key_full(phrase):
    """The stored key `phrase` opens, or {}. Exact pass first, then normalised."""
    phrase = (phrase or "").strip()
    if not phrase:
        return {}
    with _key_lock:
        keys = [k for k in (_load().get("keys") or []) if isinstance(k, dict)]
    for k in reversed(keys):
        if secrets.compare_digest(_digest(phrase, k.get("salt", "")), k.get("hash", "")):
            return k
    n = _norm(phrase)
    for k in reversed(keys):
        if k.get("hash_n") and secrets.compare_digest(
                _digest(n, k.get("salt", "")), k["hash_n"]):
            return k
    return {}


def match_key(phrase):
    """Return the stored hash `phrase` opens, or ''."""
    return match_key_full(phrase).get("hash", "")


def forget_current(h):
    """Drop ONE key. Every other user keeps working. Empty list -> delete file."""
    if not h:
        return
    with _key_lock:
        data = _load()
        data["keys"] = [k for k in (data.get("keys") or []) if k.get("hash") != h]
        if data["keys"]:
            _save(data)
        else:
            for p in (PASSKEY_FILE, PASSKEY_FILE + ".tmp"):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except Exception:
                    pass


def forget_all():
    with _key_lock:
        for p in (PASSKEY_FILE, PASSKEY_FILE + ".tmp"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


def user_key_hash():
    import streamlit as st
    return str(st.session_state.get("user_key_hash", ""))


def _anon_id():
    """Identity for a session that has not unlocked yet.

    user_file() returned the BARE name when there was no hash, so every file
    written before require() - and every path built at import time before the
    key exists - landed unprefixed in the shared working directory.  Two users
    on one deployment therefore shared one results dir, one clean-valid list and
    one session cache, and each saw the other's runs.

    A per-session anonymous id is used until the passphrase arrives, so a path
    is never bare.  "anonlocal" covers the headless case (no Streamlit, e.g.
    --selftest), where there is no session to collide with.
    """
    try:
        import streamlit as st
        ss = st.session_state
    except Exception:
        return "anonlocal"
    h = ss.get("user_key_hash")
    if h:
        return h
    if not ss.get("_anon_hash"):
        ss["_anon_hash"] = "anon" + secrets.token_hex(8)
    return ss["_anon_hash"]


def user_file(name):
    """Per-user filename. NEVER bare - see _anon_id()."""
    h = _anon_id()
    return "%s_%s" % (h, name) if name else h


def user_dir(name=""):
    """Per-user directory under data/, created on demand."""
    d = os.path.join("data", _anon_id())
    if name:
        d = os.path.join(d, name)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d
# @@END 001 KEYS


# @@BLOCK 002 GATE deps=001
# v13.86 FIX PAGE-GATE: THE DISABLED SET LIVED IN NINE COPIES.
# Every page carried its own _DEFAULT_DISABLED_PAGES literal and its own nine-line
# reader, pages/3_Mailbox_Reader.py wrapped its copy in `except Exception: pass`
# with NO default set at all, and pages/11_Admin.py had no check at all. A corrupt
# or half-written page_settings.json therefore ran every page, and nine literals
# could drift apart with nothing to notice.
#
# One owner now: PAGE_ORDER, PAGE_DEFAULT_ON, page_settings(), page_enabled(),
# page_gate() and write_page_settings(). A page calls
#
#     auth.page_gate(st, os.path.basename(__file__), "<Title>")
#
# once, immediately after require() and BEFORE fit()/fit_panel() and before any
# import of a heavy module - so a disabled page renders a notice, starts no
# thread, ticks no watchdog and paints no stylesheet. It is also the only place
# that knows an unknown page name must stay ENABLED, so a page added later works
# before anyone edits a list.
PAGE_ADMIN = "11_Admin.py"
PAGE_ORDER = ("1_Notifications.py", "2_Diagnostics.py", "3_Mailbox_Reader.py",
              "4_Downloads.py", "5_Blocks.py", "6_User_Guide.py", "7_Logs.py",
              "8_Breach.py", "9_AI.py", "10_Debug.py", "12_MS_Web.py", PAGE_ADMIN)
# The four that ship enabled. Everything else ships disabled, and the Admin page
# can never be disabled - it is the only way back to this panel.
#
# v13.86: 12_MS_Web.py joins this set. The pair must move TOGETHER or the
# arithmetic in block 005 breaks: PAGE_DEFAULT_DISABLED is derived as
# PAGE_ORDER minus PAGE_DEFAULT_ON, so a page added to the order alone grows the
# disabled set by one and both "eight pages" and "every page but the four" go
# red. 12 entries - 4 on = 8 off, unchanged.
PAGE_DEFAULT_ON = frozenset({"3_Mailbox_Reader.py", "4_Downloads.py",
                             "12_MS_Web.py", PAGE_ADMIN})
PAGE_DEFAULT_DISABLED = tuple(p for p in PAGE_ORDER if p not in PAGE_DEFAULT_ON)


def _flash(st, outcome, text):
    """Report a press through the ledger when it is present, else directly."""
    try:
        import audit_log
        if hasattr(audit_log, "flash"):
            audit_log.flash(st, outcome, text)
            return
    except Exception:
        pass
    try:
        {"OK": st.success, "WARN": st.warning,
         "FAILED": st.error}.get(outcome, st.info)(text)
    except Exception:
        pass


def _enter(st, key, why="Unlocked"):
    """Bind this session to `key` and mirror its admin bit."""
    st.session_state["user_key_hash"] = key.get("hash", "")
    st.session_state["is_admin"] = bool(key.get("admin"))
    _flash(st, "OK", why + ". Every file below is yours alone.")


def _key_rows():
    """(label, hash, created, phrase, admin) for every stored key, oldest first."""
    rows = []
    for k in (_load().get("keys") or []):
        if not isinstance(k, dict):
            continue
        rows.append((((k.get("label") or "").strip() or "unlabelled"),
                      str(k.get("hash", "")),
                      int(k.get("created") or 0),
                      str(k.get("phrase") or ""),
                      bool(k.get("admin"))))
    return rows


def _when(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "?"
    except Exception:
        return "?"


def is_admin():
    """True when the UNLOCKED key carries the admin bit.

    v13.76 FIX ADMIN-1: the bit was only ever read from session_state and only
    ever written by _enter() on unlock - so it survived exactly the one session
    in which require() short-circuits and the panel could not be drawn. It is
    DERIVED from the stored record for the current hash now, so it survives a
    refresh, and a second unlock can never inherit it.
    """
    try:
        import streamlit as st
        cur = str(st.session_state.get("user_key_hash") or "")
    except Exception:
        return False
    if not cur:
        return False
    with _key_lock:
        for k in (_load().get("keys") or []):
            if isinstance(k, dict) and str(k.get("hash", "")) == cur:
                return bool(k.get("admin"))
    return False


# The unlock mark. Braille cells, so the SHAPE is the indentation: never reflow
# these lines, never strip a leading space, never let an editor re-indent them.
# Every glyph sits inside a string, so the non-ASCII gate stays quiet. Keep the
# rows byte-for-byte - the art does not survive being retyped by eye.
_GATE_ART = r"""             ⣠⣤⣤⣤⡤⢤⣤⣤⣤⣤⣤⣄⣀⣀⡀
     ⣠⣿⡿⣟⠯⡒⢯⣽⣓⣒⢾⣯⣭⣿⣿⠿⠭⠭⣯⣷⣦⡀
    ⣰⣿⣯⣞⣕⣽⠾⠿⠿⠿⢿⣏⣿⣿⣿⡗⣽⣿⣿⣷⡝⣿⣿⡆
   ⣀⣛⠛⢿⣛⢝⢁⣀⣀⣀⠓⠶⠈⣿⣿⡿⠗⠉⠁⢀⣀⣹⣛⣛⣳⢄
⡔⡾⢁⣴⡆⢦⣬⣙⣛⣋⣤⣿⣿⣷⣾⣿⣿⣿⡆⢿⣿⡟⠻⠛⡉⣍⣲⢱
⣇⣇⢸⣉⡀⢦⣌⡙⠻⠿⣯⣭⣥⠡⡤⠿⢿⣿⣿⡆⠉⡻⢿⣿⠇⢻⣟⠼
 ⠈⠪⣴⣿⣧⡀⢉⠛⠘⢶⣦⣬⠉⣀⠓⠿⠿⠯⢉⣴⠿⠿⠓⡁⡄ ⣿⠃
   ⠙⣿⣿⣷⣌⠻⢠⣤⣀⠉⠐⠛⠿⠿⠰⠶⠦⠰⠶⠇⠘⠃⠁ ⣿
    ⠘⢿⣿⣿⣷⣌⠻⢿⠇⣼⣶⣦⡄⣄⣀⡀⢀⡀⢀⡀⡀ ⢠⣿
      ⠙⠯⣛⠭⣻⠶⣬⣉⣛⠛⠃⠿⠿⠃⠿⠃⠚⣀⣁⣤⣾⣿⡀
         ⠙⠒⠯⣶⣋⡽⢛⣿⣯⣿⣭⣭⡿⢿⣿⣻⣾⢟⣿⡇
             ⠉⠛⠿⠿⣶⣾⣿⣿⣿⣭⣭⣭⣶⣿⡿⠁
                   ⠉⠙⠛⠛⠛⠛⠋⠁"""

# Seconds the mark is held. One constant, so the hold and its gate agree, and so
# app.py block 007 has a name to test the cached module against.
GATE_ART_HOLD = 3.0


def _gate_art_html():
    """The mark, wrapped in the styles that keep it ONE unbroken block.

    `white-space:pre` plus `width:max-content` is what stops a narrow phone from
    wrapping the art and destroying the shape - the wrapper scrolls sideways
    instead. `margin:0 auto` centres it while it fits and lets it scroll once it
    does not, which `justify-content:center` alone gets wrong by clipping the
    left edge. `line-height:.95` is tight on purpose: a braille cell is two dots
    tall, and any looser spacing pulls the picture apart vertically. The font
    size is viewport-clamped so the whole width fits a phone, and the fade starts
    at opacity 0 but lands back on 1, so a browser with animations off still ends
    up showing it.
    """
    return (
        '<div style="overflow-x:auto;margin:1.05rem 0 .15rem;">'
        '<pre aria-label="Unlocking" style="width:max-content;margin:0 auto;'
        'padding:.5rem .6rem;white-space:pre;text-align:left;'
        "font-family:'DejaVu Sans Mono',Menlo,Consolas,'Courier New',monospace;"
        "font-size:clamp(6px,2.35vw,11px);line-height:.95;letter-spacing:0;"
        'color:inherit;animation:pmcGateMark .5s ease-out;">'
        + _GATE_ART +
        "</pre></div>"
        "<style>@keyframes pmcGateMark{from{opacity:0}to{opacity:1}}</style>"
    )


def _gate_art(st, hold=GATE_ART_HOLD):
    """Show the mark, hold it `hold` seconds, then return.

    Streamlit flushes each element as it is produced, so the mark is on screen
    for the whole sleep and the caller can carry on afterwards - either into the
    session, or into the failure text that renders underneath it. The next run
    replaces the mark, so nothing has to be cleared by hand.

    Neither the element nor the sleep may raise: a decorative mark must never be
    the reason an unlock fails. st.html first, the older markdown route second,
    and the call is skipped outright if both are missing.

    The plain caption under the mark is the safety net. A sanitizer can drop the
    whole <pre>; it cannot drop a caption, so the hold is never a silent freeze
    and there is always something on screen that says the app is working.
    """
    html = _gate_art_html()
    try:
        st.html(html)
    except Exception:
        try:
            st.markdown(html, unsafe_allow_html=True)
        except Exception:
            pass
    try:
        st.caption("Unlocking…")
    except Exception:
        pass
    try:
        time.sleep(hold)
    except Exception:
        pass


def require(st, title="Unlock Positive Mail-Checker"):
    """Unlock, or create the first passkey. Sets session_state['user_key_hash']."""
    if st.session_state.get("user_key_hash"):
        return st.session_state["user_key_hash"]

    # v13.86 FIX LOCKED-NAV: HIDE THE DISABLED LINKS WHILE STILL LOCKED.
    # Hiding was reachable only from fit(), page_gate() and app.py block 031, and
    # every one of those sits DOWNSTREAM of the early return above - so the lock
    # screen showed Streamlit's raw pages/ list with every default-disabled page
    # still sitting in the slide-out bar. Called here, the bar is filtered before
    # the gate paints a single element.
    #
    # There is no user file to read yet, so page_settings() falls back to
    # PAGE_DEFAULT_DISABLED and only the shipped defaults are hidden - never a
    # per-user choice that is not known yet. _nav_tokens() skips PAGE_ADMIN, so
    # the way back stays visible. Once the unlock lands, fit() re-applies this
    # with the real lists for this key on every run.
    try:
        apply_sidebar_visibility(st)
    except Exception:
        pass

    known = bool((_load().get("keys") or []))
    st.markdown("### %s" % title)
    st.caption("Your passphrase never leaves this device. Every account list, "
               "result file and cache is stored under its own prefix, so two "
               "people on the same deployment never see each other's data.")

    if known:
        # v13.86 GATE-MARK: the outcome of a press is COLLECTED here and acted
        # on at the FOOT of the gate, not in the branch that saw it. The mark
        # belongs in the empty space under the caption, and st.rerun() ends the
        # run, so neither could happen from inside the submit branch.
        pending = None          # the key dict to enter with
        why = "Unlocked"
        problem = None          # rendered as st.error, under the mark
        hint = None             # rendered as st.caption, under the error

        with st.form("auth_unlock"):
            phrase = st.text_input("Passphrase", type="password", key="au_p1")
            ok = st.form_submit_button("Unlock", type="primary")
        if ok:
            hit = match_key_full(phrase)
            if hit:
                st.session_state.pop("au_fails", None)
                pending = hit
            else:
                fails = int(st.session_state.get("au_fails", 0)) + 1
                st.session_state["au_fails"] = fails
                problem = "Wrong passphrase."
                # v13.75: after a second miss, name the keys that exist. The
                # "wrong passphrase" box used to be a dead end - the user could
                # not tell a typo from having no key here at all, which is what a
                # passphrase created with "remember" unticked used to leave.
                if fails >= 2:
                    _labels = [r[0] for r in _key_rows()]
                    if _labels:
                        hint = ("Keys on this device: %s. Case and spacing are "
                                "forgiven; a different word is not."
                                % ", ".join("`%s`" % x for x in _labels))
        with st.expander("Start fresh as a different user on this device"):
            st.caption("Adds a SECOND passkey. The existing ones keep working.")
            with st.form("auth_new"):
                p2 = st.text_input("New passphrase", type="password", key="au_p2")
                p3 = st.text_input("Repeat it", type="password", key="au_p3")
                lbl = st.text_input("Label (optional)", key="au_lbl")
                mk = st.form_submit_button("Create and enter")
            if mk:
                p2 = (p2 or "").strip()
                if len(p2) < MIN_LEN:
                    problem = "Use at least %d characters." % MIN_LEN
                elif p2 != p3:
                    problem = "The two passphrases differ."
                else:
                    h = add_key(p2, lbl)
                    st.session_state.pop("au_fails", None)
                    pending = {"hash": h, "admin": False}
                    why = "Passkey created"

        # v13.76 FIX ADMIN-1: the manager is NOT here any more. It lived below
        # this point, inside `if known:`, gated on session_state["is_admin"] -
        # and require() returns before any of it once the session is unlocked,
        # while is_admin is only set by the unlock that is followed by a rerun.
        # It is admin_panel() now and the caller draws it AFTER the gate.
        st.caption("Passkey management (including Forget) is on the page once you "
                   "are unlocked - the first passphrase created on a device is its "
                   "admin.")

        # The mark, in the space under the caption, on EVERY press - correct or
        # not - and it is held before anything is decided on screen.
        if pending or problem:
            _gate_art(st)
        if problem:
            st.error(problem)
        if hint:
            st.caption(hint)
        if pending:
            _enter(st, pending, why)
            st.rerun()
        st.stop()

    st.caption("No passkey yet - create one. It is asked once per session. This one "
               "becomes the admin key.")
    pending = None
    problem = None
    with st.form("auth_create"):
        p1 = st.text_input("Choose a passphrase", type="password", key="au_c1")
        p2 = st.text_input("Repeat it", type="password", key="au_c2")
        go = st.form_submit_button("Create and enter", type="primary")
    if go:
        p1 = (p1 or "").strip()
        if len(p1) < MIN_LEN:
            problem = "Use at least %d characters." % MIN_LEN
        elif p1 != p2:
            problem = "The two passphrases differ."
        else:
            # v13.75: THIS ALWAYS PERSISTS NOW. With "Remember on this device"
            # unticked the old path hashed the phrase with a fresh random salt and
            # wrote nothing, so that passphrase could never match again - it worked
            # for the session and was "wrong" forever after.
            h = add_key(p1)
            pending = {"hash": h, "admin": True}
    if pending or problem:
        _gate_art(st)
    if problem:
        st.error(problem)
    if pending:
        _enter(st, pending, "Passkey created as admin")
        st.rerun()
    st.stop()


def admin_panel(st):
    """The admin keyring: every passphrase, and both Forget buttons.

    Draw it AFTER the gate, from a page that has already called require() and
    fit(). Returns immediately for a non-admin, so a normal user sees nothing.

    v13.76 FIX ADMIN-1: reachable for the first time. The gate is is_admin(),
    which reads the stored record for the CURRENT hash - not a session flag that
    the next rerun outlives.

    v13.76 FIX ADMIN-2: THE CAPTION WAS WRONG. It promised that files reopen if a
    key is re-created with the same phrase. add_key() mints a fresh random salt
    every time, so the same phrase yields a DIFFERENT hash and therefore a
    different user_file() prefix - the old <hash>_* files stay on disk and the
    new key cannot see a single one. The caption says so now, and the Forget
    action reports the prefix it is about to orphan.
    """
    if not is_admin():
        return
    with st.expander("🔑 Manage passkeys (admin)", expanded=False):
        st.caption("Every key on this device, with its phrase in clear - passkey.json "
                   "is a keyring, not a secret, so whoever holds that file holds every "
                   "phrase. Removing a key removes that person's ACCESS. Their files "
                   "stay on disk but are ORPHANED: re-creating the same phrase mints a "
                   "new random salt, so it gets a different hash and a different file "
                   "prefix and cannot reach the old files.")
        rows = _key_rows()
        pick = {}
        for label, h, created, phrase, is_admin_ in rows:
            pick["%s%s · %s · %s" % (label, " (admin)" if is_admin_ else "",
                                     h[:8], _when(created))] = h
        st.dataframe(
            [{"Label": lb, "Admin": "yes" if ad else "",
              "Hash": h[:12], "Prefix": "%s_" % h, "Created": _when(cr),
              "Passphrase": ph or "(not stored - re-create this key)"}
             for lb, h, cr, ph, ad in rows],
            width="stretch", hide_index=True,
        )
        if pick:
            choice = st.selectbox("Which passkey", list(pick))
            if st.button("Forget selected passkey", key="au_forget_one"):
                gone = pick.get(choice, "")
                forget_current(gone)
                st.session_state.pop("user_key_hash", None)
                st.session_state.pop("is_admin", None)
                # v13.64: the forgotten key's per-user tables live in app.py's
                # process STATE and used to survive for the life of the process -
                # pool, quarantine, scores and its alive-pool thread. app.py block
                # 039 drops them; this is the only place that knows WHICH key.
                st.session_state["_forgotten_hash"] = gone
                _flash(st, "OK", "Passkey forgotten. Its files stay on disk under the "
                                 "prefix %s_ and are orphaned until a key with that "
                                 "exact hash exists again." % gone)
                st.rerun()
            st.caption("Or remove every key, for everyone.")
            if st.button("Forget all passkeys", key="au_forget_all"):
                # v13.51: user_key_hash is ALWAYS "" on this branch, so the old
                # read handed app.py block 039 an empty hash and it dropped no
                # tables at all. Keep the selected key instead.
                gone = pick.get(choice, "")
                forget_all()
                st.session_state["_forgotten_hash"] = gone
                st.session_state.pop("user_key_hash", None)
                st.session_state.pop("is_admin", None)
                _flash(st, "WARN", "Every passkey was removed. Nothing unlocks now "
                                   "until a new one is created - and the new key gets "
                                   "a new prefix, so every existing file is orphaned.")
                st.rerun()


# ---------------------------------------------------------------------------
# PAGE GATE - the disabled set, and the one call every page makes
# ---------------------------------------------------------------------------
def _page_key(fname):
    """A bare page filename from a path, or '' for anything unusable."""
    try:
        return os.path.basename(str(fname or "")).strip()
    except Exception:
        return ""


def _page_list(raw, default):
    """Sanitise a stored list into PAGE_ORDER order, Admin removed, deduped.

    v13.86 FIX PAGE-LIST: THE DOCSTRING PROMISED PAGE_ORDER ORDER AND THE CODE
    APPENDED IN INPUT ORDER. auth.py --selftest caught it on the first push
    ("page list keeps order, drops duplicates"), and the gate went red with
    everything else green. The ordering is not cosmetic: write_page_settings()
    goes through here, so PAGE_ORDER order makes the file deterministic and a
    save that moves one box rewrites one line instead of reshuffling the JSON.
    A set does the dedupe, then PAGE_ORDER supplies the order.
    """
    if not isinstance(raw, (list, tuple)):
        return list(default)
    keep = set()
    for p in raw:
        p = _page_key(p)
        if p in PAGE_ORDER and p != PAGE_ADMIN:
            keep.add(p)
    return [p for p in PAGE_ORDER if p in keep]


def page_settings_path():
    """This user's page_settings.json. Never bare - see _anon_id()."""
    try:
        return user_file("page_settings.json")
    except Exception:
        return ""


def page_settings():
    """{'disabled_pages': [...], 'sidebar_hidden_pages': [...]} for THIS user.

    Never raises, and always returns both keys. An absent file, a half-written
    one or a non-dict all fall back to the shipped defaults rather than to "on",
    which is what the nine inline copies got wrong.
    """
    disabled = list(PAGE_DEFAULT_DISABLED)
    hidden = list(PAGE_DEFAULT_DISABLED)
    path = page_settings_path()
    data = {}
    if path:
        try:
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data = loaded
        except Exception:
            data = {}
    if "disabled_pages" in data:
        disabled = _page_list(data.get("disabled_pages"), PAGE_DEFAULT_DISABLED)
    if "sidebar_hidden_pages" in data:
        hidden = _page_list(data.get("sidebar_hidden_pages"), PAGE_DEFAULT_DISABLED)
    else:
        # A file written before the split carried only disabled_pages; a disabled
        # page was also hidden, so that is what the absence means.
        hidden = list(disabled)
    return {"disabled_pages": disabled, "sidebar_hidden_pages": hidden}


def write_page_settings(disabled, hidden):
    """Persist both lists atomically. Returns the path, or ''.

    Atomic because the gate reads this file on every single page load, including
    while a save is in flight.
    """
    path = page_settings_path()
    if not path:
        return ""
    payload = {"disabled_pages": _page_list(disabled, ()),
               "sidebar_hidden_pages": _page_list(hidden, ())}
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass
    return path


def page_enabled(fname=None):
    """True when `fname` may run for this user.

    Admin is always on. A name outside PAGE_ORDER is on, so a page added later
    works before anyone edits a list.
    """
    name = _page_key(fname)
    if not name or name == PAGE_ADMIN or name not in PAGE_ORDER:
        return True
    return name not in page_settings()["disabled_pages"]


def page_gate(st, fname=None, title=None):
    """Stop a disabled page dead. Call once, right after require().

    Returns True when the page may continue. When it may not, it hides the nav
    links, paints the notice, offers the Admin page and calls st.stop() - so no
    fit(), no fit_panel(), no module import, no thread and no watchdog tick of
    that page runs at all. This is a gate, not a decoration: it is placed before
    everything the page would otherwise do.
    """
    name = _page_key(fname)
    if page_enabled(name):
        return True

    try:
        apply_sidebar_visibility(st)
    except Exception:
        pass

    label = str(title or name).replace(".py", "").replace("_", " ").strip()
    html = (
        '<div style="border:1px solid rgba(255,255,255,.14);'
        'border-left:5px solid #f59e0b;border-radius:12px;'
        'padding:16px 18px;margin:2px 0 12px;">'
        '<div style="font-size:1.15rem;font-weight:800;">'
        '\U0001f6ab This page is disabled</div>'
        '<div style="font-size:.86rem;opacity:.9;margin-top:6px;">'
        + label.replace("<", "&lt;") +
        ' is turned off for this account. Nothing on it is running - no imports, '
        'no stylesheet, no watchdog, no background thread - because it is not '
        'meant to run.</div></div>'
    )
    try:
        st.markdown(html, unsafe_allow_html=True)
    except Exception:
        pass
    try:
        st.page_link("pages/" + PAGE_ADMIN, label="\U0001f6e0 Open Page Control",
                     width="stretch")
    except Exception:
        st.caption("Page Control lives at pages/%s" % PAGE_ADMIN)
    st.caption("Enable it again on the Page Control page, then reopen this one.")
    st.stop()
# @@END 002 GATE


# @@BLOCK 003 FIT_CSS deps=002
FIT_FONT_DEFAULT = 12
FIT_SCALE_DEFAULT = 80
# v13.86 FIX FIT-LOCK: BOTH FLOORS SIT BELOW BOTH DEFAULTS. 12 px / 80 % is the
# starting pair; 9 px / 70 % is as far down as the sliders go, so "the default"
# is never also "the smallest thing allowed" and a user who wants smaller than
# the pair the app starts on can still get there. A default sitting ON its own
# floor is the bug this replaces: 12/80 were the minimums, so nothing could go
# under them.
FIT_FONT_MIN, FIT_FONT_MAX = 9, 22
FIT_SCALE_MIN, FIT_SCALE_MAX = 70, 140
FIT_SCALE_FACTOR_BELOW = 3
FIT_FONT_PERCENT_ABOVE = 40
# A value at or above this is a percent where pixels were expected. It is not
# `percent_above` itself: 99px is an out-of-range PIXEL and must clamp to the
# maximum, while 100 is a PERCENT and must fall back to the default. Using
# percent_above as the threshold made 99 fall back and the clamp never ran.
FIT_PERCENT_THRESHOLD = 100


def _fit_from(value, default, lo, hi, cast, percent_above=None, factor_below=None):
    """Clamp one raw setting into [lo, hi] and cast it. Never raises.

    Order matters and is the whole point of this helper:

      1. unparseable -> `default`
      2. at or below `factor_below` -> a 0.8-1.6 factor, multiplied by 100
      3. at or above FIT_PERCENT_THRESHOLD -> a percent where pixels were
         expected, so `default`
      4. otherwise -> clamped into [lo, hi]

    Steps 3 and 4 are distinct. A value in (hi, 100) is an out-of-range pixel
    and clamps to hi; only a value that is genuinely a percent falls back.
    """
    try:
        n = float(value)
    except (TypeError, ValueError):
        return cast(default)
    if factor_below is not None and n <= factor_below:
        n *= 100.0
    if percent_above is not None:
        floor = max(float(FIT_PERCENT_THRESHOLD), float(percent_above) + 1.0)
        if n >= floor:
            n = float(default)
    return cast(max(lo, min(hi, round(n))))


def _fit_clamp_font(value):
    return _fit_from(value, FIT_FONT_DEFAULT, FIT_FONT_MIN, FIT_FONT_MAX,
                     int, FIT_FONT_PERCENT_ABOVE)


def _fit_clamp_scale(value):
    return _fit_from(value, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                     int, None, FIT_SCALE_FACTOR_BELOW)


def _fit_read(key, default, lo, hi, cast, percent_above=None, factor_below=None):
    """Clamped session value for `key`. Safe with no script run (headless)."""
    try:
        import streamlit as st
        raw = st.session_state.get(key, default)
    except Exception:
        raw = default
    return _fit_from(raw, default, lo, hi, cast, percent_above, factor_below)


def _fit_raw():
    import streamlit as st
    ss = st.session_state
    return ss.get("ui_font_size"), ss.get("ui_content_scale")


def _fit_values():
    font, scale = _fit_raw()
    f = _fit_clamp_font(font)
    s = _fit_clamp_scale(scale)
    return f, s, s / 100.0


def fit_css(font=None, scale=None):
    f = _fit_clamp_font(font)
    s = _fit_clamp_scale(scale)
    z = s / 100.0
    return (
        "<style>\n"
        "/* Display Fit. zoom sits on the main container only, never on stApp, */\n"
        "/* because stApp also holds the sidebar and would scale it twice.      */\n"
        '.block-container,\n[data-testid="stMainBlockContainer"] {\n'
        f"  zoom: {z:.4f} !important;\n"
        "  max-width: 100% !important;\n"
        "}\n"
        '[data-testid="stMarkdownContainer"] :is(p, li, td, th, h1, h2, h3, h4, h5, h6) {\n'
        f"  font-size: {f}px !important;\n"
        "}\n"
        '[data-testid="stMarkdownContainer"] [data-testid="stCaptionContainer"] p {\n'
        # v13.86 FIX FIT-LOCK: the caption offset used to be a flat -3 with an
        # 11 px floor, so at a 9-12 px body size the caption came out BIGGER than
        # the text it captions. -2 with an 8 px floor keeps it smaller all the
        # way down to the new floor.
        f"  font-size: {max(8, f - 2)}px !important;\n"
        "}\n"
        "</style>\n"
    )


def _nav_tokens(fnames):
    """href tokens for a list of page filenames.

    v13.86 FIX NAV-HIDE: the tokens are built from the page NAME, not the
    filename, because Streamlit's href is the name with the numeric prefix
    stripped ("/Notifications"). The old admin copy matched
    href*="1_Notifications.py" and app.py block 031 matched the same shape, so
    not one rule ever applied. Underscore and hyphen forms are both emitted, and
    every rule matches with the case-insensitive `i` flag.
    """
    import re
    tokens = []
    for fname in fnames:
        if not isinstance(fname, str):
            continue
        name = _page_key(fname)
        if not name or name == PAGE_ADMIN:
            continue
        stem = os.path.splitext(name)[0]
        clean = re.sub(r"^\d+_", "", stem).replace("_", " ").strip()
        for raw in (clean.replace(" ", "_"), clean.replace(" ", "-")):
            val = raw.strip().lower().replace('"', "")
            if val and val not in tokens:
                tokens.append(val)
    return tokens


# Container selectors for the nav, most specific first. THREE of them because the
# testid has moved between Streamlit releases: `stSidebarNav` is the wrapper,
# `stSidebarNavItems` the list inside it, and the bare sidebar section is the
# fallback that survives a rename of both. v13.86 FIX NAV-LOCKED.
_NAV_SCOPES = ('[data-testid="stSidebarNav"]',
               '[data-testid="stSidebarNavItems"]',
               'section[data-testid="stSidebar"]')


def apply_sidebar_visibility(st_mod):
    """Hide DISABLED and sidebar-hidden pages from the slide-out nav.

    v13.86 FIX NAV-HIDE: this read only 'sidebar_hidden_pages', so a page that
    was disabled but not ticked hidden stayed in the slide-out bar - the exact
    report this fixes. The union of both lists is hidden now, and a disabled page
    is hidden whether or not anyone ticked the box.

    v13.86 FIX NAV-LOCKED: also called from require() while the app is LOCKED, so
    the gate screen stops listing every page before anyone has unlocked.

    `href$=` and not `href*=` for the short tokens: page 9's href is "/AI" and
    "ai" is a substring of "/Mailbox_Reader", so a bare `*=` hid the Reader as
    well whenever the AI page was hidden. `$=` anchors on the end; the substring
    form is kept only for tokens long enough not to collide.

    TWO rules per token, never one. `:has()` is what collapses the whole row
    rather than just the link, but an unsupported `:has()` invalidates its ENTIRE
    comma-separated group - so a browser without it dropped the plain anchor
    rules too and nothing hid at all. Anchors and rows are separate rules now and
    fail independently.

    `?navdebug=1` on the URL prints the token list, so a build where this cannot
    work says so instead of failing silently.
    """
    try:
        cfg = page_settings()
        tokens = _nav_tokens(list(cfg.get("disabled_pages") or [])
                             + list(cfg.get("sidebar_hidden_pages") or []))
        if not tokens:
            return
        rules = []
        for tok in tokens:
            plain, collapse = [], []
            for scope in _NAV_SCOPES:
                plain += ['%s a[href$="%s" i]' % (scope, tok),
                          '%s a[href$="%s/" i]' % (scope, tok)]
                collapse += ['%s li:has(a[href$="%s" i])' % (scope, tok),
                             '%s li:has(a[href$="%s/" i])' % (scope, tok)]
                if len(tok) >= 6:
                    plain.append('%s a[href*="%s" i]' % (scope, tok))
                    collapse.append('%s li:has(a[href*="%s" i])' % (scope, tok))
            rules.append(", ".join(plain) + " { display: none !important; }")
            rules.append(", ".join(collapse) + " { display: none !important; }")
        css = "<style>\n" + "\n".join(rules) + "\n</style>"
        try:
            st_mod.markdown(css, unsafe_allow_html=True)
        except Exception:
            pass
        try:
            if str(st_mod.query_params.get("navdebug") or ""):
                st_mod.caption("nav-hide: %d token(s): %s"
                               % (len(tokens), ", ".join(tokens)))
        except Exception:
            pass
    except Exception:
        pass
# @@END 003 FIT_CSS


# @@BLOCK 004 FIT_UI deps=003
# NOTE FOR CALLERS: Streamlit re-runs a page in the same process, so an `auth`
# module imported before a redeploy stays in sys.modules and keeps the OLD
# shape - which is how fit_panel() answered AttributeError for hours after it
# existed on disk. Every caller guards like this:

#     import auth
#     try:
#         auth.fit_panel
#     except AttributeError:
#         import importlib
#         auth = importlib.reload(auth)

# v13.86 FIX FIT-MEM-1: THE DISPLAY FIT PAIR HAD NO MEMORY OF ITS OWN.
# fit() runs at block 007 on EVERY load and _fit_seed() only seeds when the key
# is absent, so a fresh session started from the defaults, painted the defaults,
# and then block 045 seeded whatever settings.json happened to hold from the
# last Apply. A slider dragged without pressing Apply was therefore gone on the
# next load, and the page visibly changed scale by itself. The pair now has its
# own per-user file, written the moment a value is normalised or moved, read
# before the first paint, and cleared by the Reset button. settings.json no
# longer carries these two keys, so there is one source of truth.

# v13.86 FIX FIT-LOCK: ONE STORE, AND THE FILE ALWAYS WINS.
# The pair is per-user display state, not a run setting, so nothing may reach
# over a value the user set. Three things used to:
#
#   1. block 045's Reset Defaults raised the reset flag, and fit() consumed it
#      on the very next run and forced the old pair back over the sliders. That
#      flag is SOFT now: it only lands when this user has no fit.json yet. The
#      panel's own button raises a FORCE flag as well, which always lands.
#   2. fit() clamped the pair and then saved unconditionally, so a value the
#      clamp had nudged overwrote the stored one even when the user never
#      touched anything. The stored pair is re-asserted from the file on every
#      run BEFORE the clamp, and _fit_save() skips a payload it already holds,
#      so an untouched value is never rewritten.
#   3. a foreign write to the session keys anywhere else in the page is undone
#      in the same run by that re-assert, before a single pixel is painted.
#
# The only two things that move a locked pair are the sliders (their on_change
# stores it) and Reset Display Fit. Persistence is per user_file(), i.e.
# "<user_hash>_fit.json", so it survives a reload and never crosses users.
#
# The counted name below appears exactly twice - the setter and the pop. Do not
# spell it in prose without re-checking the fix-check count.
FIT_STATE_NAME = "fit.json"


def _fit_path():
    try:
        return user_file(FIT_STATE_NAME)
    except Exception:
        return FIT_STATE_NAME


def _fit_save(font=None, scale=None, locked=None):
    """Write this user's Display Fit pair. Never raises, never a bare write.

    Called from the sliders' on_change and from fit() when it has just
    normalised a value, so the file always holds the value that reached the CSS.
    Written only when it actually differs, because fit() runs on every rerun -
    and that equality check is what stops an untouched pair being rewritten on
    every single rerun.
    """
    import json
    import os
    if font is None or scale is None:
        f, s, _z = _fit_values()
    else:
        f, s = font, scale
    if locked is None:
        try:
            import streamlit as st
            locked = bool(st.session_state.get("_fit_locked"))
        except Exception:
            locked = True
    payload = {"font": int(f), "scale": int(s), "locked": bool(locked)}
    path = _fit_path()
    if not path:
        return
    try:
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    if json.load(fh) == payload:
                        return
            except Exception:
                pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
    except Exception:
        pass


def _fit_load():
    """The stored pair as (font, scale, locked), or (None, None, None).

    Never raises. A file that predates the lock has no "locked" key, which reads
    as False - the pair is still adopted, it is just not yet marked as set.
    """
    import json
    import os
    path = _fit_path()
    if not path:
        return (None, None, None)
    try:
        if not os.path.exists(path):
            return (None, None, None)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return (None, None, None)
        return (data.get("font"), data.get("scale"), bool(data.get("locked")))
    except Exception:
        return (None, None, None)


def _fit_seed():
    import streamlit as st
    ss = st.session_state
    if ss.get("_fit_seeded"):
        return
    if "ui_font_size" not in ss:
        ss["ui_font_size"] = FIT_FONT_DEFAULT
    if "ui_content_scale" not in ss:
        ss["ui_content_scale"] = FIT_SCALE_DEFAULT
    ss["_fit_seeded"] = True


def _fit_apply(html):
    import streamlit as st
    try:
        st.html(html)
        return "st.html"
    except Exception:
        pass
    try:
        st.markdown(html, unsafe_allow_html=True)
        return "st.markdown"
    except Exception:
        return "none"


def _on_reset_click():
    """on_click handler - runs BEFORE the script body, so raising a flag here is
    legal even though the sliders existed last run.

    The button used to write the two keys inside its own `if` branch, by which
    time the slider holding that key was already instantiated this run ->
    StreamlitWidgetAlreadyInstantiatedError, and st.rerun() was never reached.

    v13.86 FIX FIT-LOCK: this is the HARD reset, so it raises the FORCE flag as
    well as the plain one. Pressing this always returns the pair to 12 px /
    80 %, while block 045's page-wide Reset Defaults leaves whatever the user
    chose alone.
    """
    import streamlit as st
    st.session_state["_fit_reset"] = True
    st.session_state["_fit_force"] = True


def _on_fit_change():
    """on_change handler for both sliders: store what the user just set.

    Runs before the script body, so the file is already correct when fit()
    paints this run - which is what stops the scale snapping back mid-session.
    `_fit_just` is the one-run exemption that stops fit()'s file re-assert from
    undoing the very move that fired this handler.
    """
    import streamlit as st
    ss = st.session_state
    ss["_fit_just"] = True
    ss["_fit_locked"] = True
    _fit_save(_fit_read("ui_font_size", FIT_FONT_DEFAULT, FIT_FONT_MIN,
                        FIT_FONT_MAX, int, FIT_FONT_PERCENT_ABOVE),
              _fit_read("ui_content_scale", FIT_SCALE_DEFAULT, FIT_SCALE_MIN,
                        FIT_SCALE_MAX, int, None, FIT_SCALE_FACTOR_BELOW),
              True)


def fit(scope=None):
    """Inject the Display Fit CSS. Call EARLY - before the first widget."""
    import streamlit as st
    ss = st.session_state
    force = bool(ss.pop("_fit_force", False))
    reset = bool(ss.pop("_fit_reset", False))
    just = bool(ss.pop("_fit_just", False))
    _fit_seed()
    if force:
        # The panel button: always lands, locked or not.
        ss["ui_font_size"] = FIT_FONT_DEFAULT
        ss["ui_content_scale"] = FIT_SCALE_DEFAULT
        ss["_fit_locked"] = False
        ss["_fit_loaded"] = True
        just = True
        _fit_save(FIT_FONT_DEFAULT, FIT_SCALE_DEFAULT, False)
    elif not ss.get("_fit_loaded"):
        # v13.86 FIX FIT-MEM-1: a fresh session starts from the STORED pair,
        # before the first paint - otherwise the first paint is always the
        # default size and the page visibly jumps when anything later re-fits.
        ss["_fit_loaded"] = True
        _sf, _ss, _sl = _fit_load()
        if _sf is not None and _ss is not None:
            ss["ui_font_size"] = _sf
            ss["ui_content_scale"] = _ss
            ss["_fit_locked"] = bool(_sl)
            just = True
        elif reset:
            # Block 045's Reset Defaults, and this user has never set the pair.
            ss["ui_font_size"] = FIT_FONT_DEFAULT
            ss["ui_content_scale"] = FIT_SCALE_DEFAULT
            just = True
    elif not just:
        # v13.86 FIX FIT-LOCK: every later run puts the FILE back on the keys
        # before anything is drawn, so a write from anywhere else in the page is
        # gone before it can paint. A slider move is the only exemption.
        _sf, _ss, _sl = _fit_load()
        if _sf is not None and _ss is not None:
            ss["ui_font_size"] = _sf
            ss["ui_content_scale"] = _ss
            ss["_fit_locked"] = bool(_sl)
    # Normalise BEFORE the widgets exist this run. An old factor (1.00) or an
    # old percent font (100) would otherwise sit outside the slider's range and
    # Streamlit would refuse to draw it. Only a genuinely out-of-range value is
    # moved here, and it is saved below - that is a repair, not an override.
    ss["ui_font_size"] = _fit_read("ui_font_size", FIT_FONT_DEFAULT,
                                   FIT_FONT_MIN, FIT_FONT_MAX, int,
                                   FIT_FONT_PERCENT_ABOVE)
    ss["ui_content_scale"] = _fit_read("ui_content_scale", FIT_SCALE_DEFAULT,
                                       FIT_SCALE_MIN, FIT_SCALE_MAX, int,
                                       None, FIT_SCALE_FACTOR_BELOW)

    font, scale, _zoom = _fit_values()
    # _fit_save() is a no-op when the file already holds this exact pair.
    _fit_save(font, scale)
    apply_sidebar_visibility(st)
    ss["_fit_injected_via"] = _fit_apply(fit_css(font, scale))


def fit_panel(scope=None):
    """The Display Fit controls. Call LATE - after the page header."""
    import streamlit as st
    ss = st.session_state
    _fit_seed()

    with st.expander("🔎 Display Fit", expanded=False):
        st.slider("Font size (px)", FIT_FONT_MIN, FIT_FONT_MAX, key="ui_font_size",
                  on_change=_on_fit_change)
        st.slider("Content scale (%)", FIT_SCALE_MIN, FIT_SCALE_MAX,
                  key="ui_content_scale", on_change=_on_fit_change)
        st.caption(
            f"Live: font {ss.get('ui_font_size')}px, scale {ss.get('ui_content_scale')}%. "
            "Scale zooms the page content only, never the sidebar. Both are "
            "remembered for this passkey and restored on every reload; nothing "
            "else on the page moves them. Default is 12 px / 80 %, and both "
            "sliders still go below it."
        )
        st.button("Reset Display Fit", key="ui_fit_rst_btn", width="stretch",
                  on_click=_on_reset_click)

    font, scale, zoom = _fit_values()

    with st.expander("🔧 Display Fit debug", expanded=False):
        st.write(
            {
                "font": font,
                "scale": scale,
                "zoom": round(zoom, 4),
                "locked": bool(ss.get("_fit_locked")),
                "file": _fit_path(),
                "stored": _fit_load(),
                "injected_via": ss.get("_fit_injected_via", "unknown"),
                "session_state": {
                    "ui_font_size": ss.get("ui_font_size"),
                    "ui_content_scale": ss.get("ui_content_scale"),
                },
            }
        )
        st.code(fit_css(font, scale), language="html")
# @@END 004 FIT_UI


# @@BLOCK 005 SELFTEST deps=001,003,004
class _NoSt:
    """Absorbs any st.* call, so the gate mark can be driven with no runtime."""

    def __getattr__(self, name):
        return lambda *a, **k: None


def _selftest() -> None:
    bad = []

    def check(name, fn):
        try:
            if fn() is False:
                bad.append(name)
        except Exception as exc:
            bad.append(f"{name} ({type(exc).__name__}: {exc})")

    # ---- the API every caller binds to must exist -------------------------
    check("fit is callable", lambda: callable(fit))
    check("fit_panel is callable", lambda: callable(fit_panel))
    check("fit_panel is not fit", lambda: fit_panel is not fit)
    check("require is callable", lambda: callable(require))
    check("user_file is callable", lambda: callable(user_file))

    # ---- isolation: a path is never bare, even before unlock -------------
    check("anon id is non-empty headless", lambda: bool(_anon_id()))
    check("user_file prefixes headless", lambda: user_file("x.txt").endswith("_x.txt"))
    check("user_file('') is not empty", lambda: bool(user_file("")))
    check("user_file('') has no separator", lambda: "_" not in user_file(""))
    check("user_dir is under data/", lambda: user_dir().startswith("data/"))

    # ---- the page gate: one owner, Admin exempt, unknown names on --------
    # v13.86 FIX PAGE-GATE. Nine inline copies existed before this, one of them
    # with no default set and one page with no check at all.
    check("page_gate is callable", lambda: callable(page_gate))
    check("page_enabled is callable", lambda: callable(page_enabled))
    check("write_page_settings is callable", lambda: callable(write_page_settings))
    check("admin is never disabled", lambda: page_enabled(PAGE_ADMIN) is True)
    check("admin is exempt from the default set",
          lambda: PAGE_ADMIN not in PAGE_DEFAULT_DISABLED)
    check("the default set covers eight pages",
          lambda: len(PAGE_DEFAULT_DISABLED) == 8)
    check("the default set is every page but the four",
          lambda: set(PAGE_DEFAULT_DISABLED)
          == set(PAGE_ORDER) - set(PAGE_DEFAULT_ON))
    check("on and disabled never overlap",
          lambda: not (set(PAGE_DEFAULT_ON) & set(PAGE_DEFAULT_DISABLED)))
    check("an unknown page stays enabled", lambda: page_enabled("99_New.py") is True)
    check("page key strips a path", lambda: _page_key("pages/9_AI.py") == "9_AI.py")
    check("page key tolerates None", lambda: _page_key(None) == "")
    check("settings always returns both lists",
          lambda: set(page_settings()) == {"disabled_pages", "sidebar_hidden_pages"})
    check("settings lists are lists",
          lambda: isinstance(page_settings()["disabled_pages"], list)
          and isinstance(page_settings()["sidebar_hidden_pages"], list))
    check("admin is not in a settings list",
          lambda: PAGE_ADMIN not in page_settings()["disabled_pages"])
    check("page list drops admin and junk",
          lambda: _page_list(["11_Admin.py", "nope.py", "9_AI.py"], ())
          == ["9_AI.py"])
    check("page list keeps order, drops duplicates",
          lambda: _page_list(["7_Logs.py", "2_Diagnostics.py", "7_Logs.py"], ())
          == ["2_Diagnostics.py", "7_Logs.py"])
    check("page list falls back on junk",
          lambda: _page_list("nope", ["9_AI.py"]) == ["9_AI.py"])
    # The nav token must be the page NAME, not the filename - the whole fault.
    check("nav token strips the number", lambda: _nav_tokens(["9_AI.py"]) == ["ai"])
    check("nav token uses the underscore form",
          lambda: "mailbox_reader" in _nav_tokens(["3_Mailbox_Reader.py"]))
    check("nav token skips admin", lambda: _nav_tokens([PAGE_ADMIN]) == [])
    check("nav token skips junk", lambda: _nav_tokens([None, 7]) == [])
    # v13.86: the new page must be ON by default and must never hide itself.
    check("the ms web page ships enabled",
          lambda: "12_MS_Web.py" in PAGE_DEFAULT_ON)
    check("the ms web page is not in the disabled set",
          lambda: "12_MS_Web.py" not in PAGE_DEFAULT_DISABLED)
    check("the ms web page sits before admin",
          lambda: PAGE_ORDER.index("12_MS_Web.py") < PAGE_ORDER.index(PAGE_ADMIN))
    # v13.86 FIX NAV-TOKEN-COUNT: A NAME WITH A SPACE YIELDS TWO TOKENS, not one.
    # _nav_tokens emits the underscore form AND the hyphen form for every name,
    # and only a name with no space (9_AI -> "ai") collapses to a single token
    # because the second form dedupes against the first. Asserting == ["ms_web"]
    # therefore failed on "MS Web", which is exactly right. Both forms are
    # wanted: the two rules per token are what let the nav hide the row.
    check("nav token for the ms web page is both forms",
          lambda: _nav_tokens(["12_MS_Web.py"]) == ["ms_web", "ms-web"])
    check("nav token for a spaced name is both forms",
          lambda: _nav_tokens(["3_Mailbox_Reader.py"])
          == ["mailbox_reader", "mailbox-reader"])

    # ---- the unlock mark ------------------------------------------------
    # Art, wrapper, hold and the render path are four separate facts, so a
    # reflowed art or a lost wrapper is caught, not just a missing name.
    check("gate art is a str", lambda: isinstance(_GATE_ART, str))
    check("gate art starts on a braille cell",
          lambda: "\u2800" <= _GATE_ART.strip()[0] <= "\u28ff")
    check("gate art keeps its thirteen rows",
          lambda: len(_GATE_ART.split("\n")) == 13)
    check("gate art html is a pre", lambda: "<pre" in _gate_art_html())
    check("gate art html carries row one",
          lambda: _GATE_ART.split("\n")[0].strip() in _gate_art_html())
    check("gate art html scrolls instead of wrapping",
          lambda: "white-space:pre" in _gate_art_html())
    check("gate hold is seconds", lambda: 1 <= GATE_ART_HOLD <= 10)
    check("gate art renders headless", lambda: _gate_art(_NoSt(), hold=0) is None)

    # ---- Display Fit must work with no Streamlit and no script run ---------
    check("fit_css returns str", lambda: isinstance(fit_css(), str))
    check("fit_css has font-size",
          lambda: f"font-size: {FIT_FONT_DEFAULT}px" in fit_css())
    check("fit_css has zoom", lambda: "zoom: 0.80" in fit_css())
    check("fit_css honours font override", lambda: "font-size: 20px" in fit_css(20, 1.25))
    check("fit_css honours scale override", lambda: "zoom: 1.25" in fit_css(20, 1.25))
    check("fit_css clamps high", lambda: f"font-size: {FIT_FONT_MAX}px" in fit_css(99, 9))
    check("fit_css clamps low", lambda: f"font-size: {FIT_FONT_MIN}px" in fit_css(1, 0))
    check("fit_css accepts a percent directly", lambda: "zoom: 1.30" in fit_css(16, 130))
    check("fit_css not empty", lambda: len(fit_css()) > 40)
    check("fit_css closes style", lambda: fit_css().rstrip().endswith("</style>"))
    check("fit_css is important", lambda: fit_css().count("!important") >= 2)
    # v13.86 FIX FIT-LOCK: the caption must stay SMALLER than the body all the
    # way to the floor, or a 9 px page captions itself in a bigger font.
    check("caption stays under the body size",
          lambda: f"font-size: {FIT_FONT_MIN - 2}px" not in fit_css(FIT_FONT_MIN, 80))
    check("caption has a floor of its own",
          lambda: "font-size: 8px" in fit_css(FIT_FONT_MIN, 80))
    check("_fit_read defaults headless",
          lambda: _fit_read("no_such_key", 7, 0, 10, int) == 7)

    # ---- the DEFAULT must sit above the FLOOR, or "lower" is unreachable --
    check("font default is above the font floor", lambda: FIT_FONT_MIN < FIT_FONT_DEFAULT)
    check("scale default is above the scale floor", lambda: FIT_SCALE_MIN < FIT_SCALE_DEFAULT)
    check("font default is the screenshot pair", lambda: FIT_FONT_DEFAULT == 12)
    check("scale default is the screenshot pair", lambda: FIT_SCALE_DEFAULT == 80)
    check("font floor allows going lower", lambda: FIT_FONT_MIN <= 9)
    check("scale floor allows going lower", lambda: FIT_SCALE_MIN <= 70)

    # ---- the store ------------------------------------------------------
    check("fit load is a triple", lambda: len(_fit_load()) == 3)
    check("fit load is safe with no file",
          lambda: _fit_load()[0] is None or isinstance(_fit_load()[0], (int, float)))

    # ---- a percent OR a factor must land in range, from either direction ----
    check("percent scale is untouched",
          lambda: _fit_from(100, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == 100)
    check("factor scale converts to a percent",
          lambda: _fit_from(1.25, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == 125)
    check("bare factor 1.0 converts",
          lambda: _fit_from(1.0, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == 100)
    check("percent font converts",
          lambda: _fit_from(100, FIT_FONT_DEFAULT, FIT_FONT_MIN, FIT_FONT_MAX, int, 40)
          == FIT_FONT_DEFAULT)
    check("px font is untouched",
          lambda: _fit_from(20, FIT_FONT_DEFAULT, FIT_FONT_MIN, FIT_FONT_MAX, int, 40) == 20)
    check("junk falls back",
          lambda: _fit_from("abc", FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == FIT_SCALE_DEFAULT)
    check("above-range percent clamps high",
          lambda: _fit_from(250, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == FIT_SCALE_MAX)
    check("below-range percent clamps low",
          lambda: _fit_from(9, FIT_SCALE_DEFAULT, FIT_SCALE_MIN, FIT_SCALE_MAX,
                            float, None, FIT_SCALE_FACTOR_BELOW) == FIT_SCALE_MIN)
    check("out-of-range px clamps instead of falling back",
          lambda: _fit_from(99, FIT_FONT_DEFAULT, FIT_FONT_MIN, FIT_FONT_MAX, int, 40)
          == FIT_FONT_MAX)

    # ---- the constants must stay inside the ranges fit_css clamps to -------
    check("scale constants are percents",
          lambda: FIT_SCALE_MIN < FIT_SCALE_DEFAULT <= FIT_SCALE_MAX <= 200)
    check("font constants are px",
          lambda: FIT_FONT_MIN <= FIT_FONT_DEFAULT <= FIT_FONT_MAX <= 40)
    check("factor threshold sits below the scale range",
          lambda: FIT_SCALE_FACTOR_BELOW < FIT_SCALE_MIN)
    check("font percent threshold sits above the range",
          lambda: FIT_FONT_PERCENT_ABOVE > FIT_FONT_MAX)
    check("percent threshold is a real percent",
          lambda: FIT_PERCENT_THRESHOLD >= 100)

    # ---- passkey digest ----------------------------------------------------
    check("digest is stable", lambda: _digest("abc", "s") == _digest("abc", "s"))
    check("digest is salted", lambda: _digest("abc", "s") != _digest("abc", "t"))
    check("digest is hex of HASH_LEN",
          lambda: len(_digest("abc", "s")) == HASH_LEN
          and all(c in "0123456789abcdef" for c in _digest("abc", "s")))
    check("HASH_LEN is sane", lambda: 8 <= HASH_LEN <= 64)

    if bad:
        raise AssertionError("auth selftest failed: " + ", ".join(bad))


if __name__ == "__main__":
    _selftest()
    print("auth selftest OK")
# @@END 005 SELFTEST
# @@EOF
