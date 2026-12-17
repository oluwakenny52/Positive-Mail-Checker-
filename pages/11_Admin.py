import os
import streamlit as st
import auth

st.set_page_config(page_title="Admin - Page Control", layout="wide")

# v13.86 FIX ADMIN-STALE: THE ONLY PAGE WITHOUT THE GUARD. A module cached from
# before a redeploy keeps the OLD shape, and page_gate() is newer than that
# module - so a deploy with this page already open raised AttributeError on the
# next line and the page never rendered. hasattr() + reload, never a bare
# expression: the bare form is magic-written by Streamlit (st.help -> ast.parse)
# and can raise IndentationError on an enclosing try:.
if not hasattr(auth, "fit_panel"):
    auth = importlib.reload(auth) if "importlib" in dir() else auth
import importlib

if not hasattr(auth, "page_gate"):
    auth = importlib.reload(auth)

auth.require(st, "Admin Access")
# Admin can never be disabled, so this returns at once - it is here so the page
# follows the same contract as every other one.
auth.page_gate(st, os.path.basename(__file__), "Page Control")

auth.fit(st)                        # CSS only, before the first widget

st.title("🛠 Page Control")
st.caption("Open a page dropdown to enable or disable it, and to choose whether it "
           "is hidden from the slide-out sidebar. A disabled page is hidden "
           "automatically either way.")

# v13.86 FIX ADMIN-NAV: THIS PAGE NEVER CALLED auth.fit(), and the whole
# sidebar-hide mechanism lives inside it - so on the one page where the toggle
# is, nothing hid. Its own _hide_sidebar_pages() copy also matched
# href*="mailbox_reader" without the case-insensitive flag and matched nothing.
# fit() is called above now, apply_sidebar_visibility() is called after every
# save, and the private copy is gone: one implementation, in auth.py.
#
# v13.86 FIX ADMIN-SEED: THE SEED WAS GATED ON A MARKER KEY, and a marker key
# outlives the widget keys it guards. A session that had ever loaded the earlier
# version of this page kept `_pg_ctrl_initialized` while every `pg_en_*` key was
# gone, so the seed was skipped on every run, the boxes fell back to their own
# False default, and the two counters - which read
# session_state.get("pg_en_...", True) - reported every absent key as ENABLED
# (10 on / 0 off) while the nav, still reading the absent file, was correct.
# The seed is PER KEY now and runs every run: setdefault only, so a live widget
# value wins and a key Streamlit garbage-collected (a collapsed expander, a
# fresh session) comes back from the saved file instead of from nowhere.
_cfg = auth.page_settings()
_disabled = list(_cfg["disabled_pages"])
_hidden = list(_cfg["sidebar_hidden_pages"])

for _p in auth.PAGE_ORDER:
    if _p == auth.PAGE_ADMIN:
        st.session_state.setdefault("pg_en_" + _p, True)
        st.session_state.setdefault("pg_sb_" + _p, False)
    else:
        st.session_state.setdefault("pg_en_" + _p, _p not in _disabled)
        st.session_state.setdefault("pg_sb_" + _p, _p in _hidden)

if st.button("♻️ Reset to Defaults", width="stretch", key="reset_page_defaults_btn"):
    for _p in auth.PAGE_ORDER:
        if _p == auth.PAGE_ADMIN:
            st.session_state["pg_en_" + _p] = True
            st.session_state["pg_sb_" + _p] = False
        else:
            st.session_state["pg_en_" + _p] = _p not in auth.PAGE_DEFAULT_DISABLED
            st.session_state["pg_sb_" + _p] = _p in auth.PAGE_DEFAULT_DISABLED
    auth.write_page_settings(auth.PAGE_DEFAULT_DISABLED, auth.PAGE_DEFAULT_DISABLED)
    st.session_state["_pg_ctrl_msg"] = "Reset page settings to defaults."
    st.rerun()

if st.session_state.get("_pg_ctrl_msg"):
    st.success(st.session_state.pop("_pg_ctrl_msg"))

auth.fit_panel(st)                  # the controls; collapsed until tapped

with st.form("page_control_form"):
    st.markdown("### Pages")

    for _p in auth.PAGE_ORDER:
        with st.expander(_p, expanded=False):
            if _p == auth.PAGE_ADMIN:
                st.checkbox("Enabled (page active)", key="pg_en_" + _p,
                            disabled=True,
                            help="The Admin page cannot be disabled - it is the way back.")
                st.checkbox("Hide from sidebar", key="pg_sb_" + _p,
                            disabled=True,
                            help="The Admin page cannot be hidden.")
                st.caption("Always on and always in the nav.")
            else:
                st.checkbox("Enabled (page active)", key="pg_en_" + _p,
                            help="Off: the page opens on a notice and runs NOTHING - "
                                 "no imports, no stylesheet, no watchdog, no thread.")
                st.checkbox("Hide from sidebar", key="pg_sb_" + _p,
                            help="Also drops it from the slide-out bar. A disabled "
                                 "page is hidden automatically either way.")

    # Counted from the live widget keys, at the foot of the form, so the figures
    # describe what is on screen rather than what was saved last time. Nothing
    # here is an input, so a form is the right place for it.
    _on = [p for p in auth.PAGE_ORDER if p != auth.PAGE_ADMIN
           and st.session_state.get("pg_en_" + p, True)]
    _off = (len(auth.PAGE_ORDER) - 1) - len(_on)

    st.markdown("---")
    _s1, _s2 = st.columns(2)
    _s1.metric("Pages enabled", len(_on))
    _s2.metric("Pages disabled", _off)
    st.caption("Unsaved until you press Save. Disabled pages also leave the sidebar.")

    if st.form_submit_button("💾 Save Page Settings", type="primary",
                             width="stretch"):
        _new_disabled = []
        _new_hidden = []
        for _p in auth.PAGE_ORDER:
            if _p == auth.PAGE_ADMIN:
                continue
            if not st.session_state.get("pg_en_" + _p, True):
                _new_disabled.append(_p)
            # disabled implies hidden, so the nav can never offer a dead page
            if st.session_state.get("pg_sb_" + _p, False) or _p in _new_disabled:
                _new_hidden.append(_p)

        auth.write_page_settings(_new_disabled, _new_hidden)
        auth.apply_sidebar_visibility(st)
        st.session_state["_pg_ctrl_msg"] = "Page settings saved."
        st.rerun()

st.caption("Settings are stored per passkey, in that user's own "
           "`page_settings.json`. One account's choices never touch another's.")

st.markdown("---")
_c1, _c2 = st.columns(2)
with _c1:
    try:
        st.page_link("app.py", label="\u26a1 Back to the Checker", width="stretch")
    except Exception:
        st.caption("The checker lives at app.py")
with _c2:
    try:
        st.page_link("pages/2_Diagnostics.py", label="\U0001f50d Diagnostics",
                     width="stretch")
    except Exception:
        st.caption("Diagnostics lives at pages/2_Diagnostics.py")
