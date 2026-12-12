import json
import os
import streamlit as st
import auth

st.set_page_config(page_title="Admin - Page Control", layout="wide")
auth.require(st, "Admin Access")

st.title("🛠 Page Control")
st.caption("Control whether each page is enabled and whether it is hidden from the slide-out sidebar.")

ALL_PAGES = [
    "1_Notifications.py", "2_Diagnostics.py", "3_Mailbox_Reader.py",
    "4_Downloads.py", "5_Blocks.py", "6_User_Guide.py", "7_Logs.py",
    "8_Breach.py", "9_AI.py", "10_Debug.py", "11_Admin.py"
]

DEFAULT_ON = {"3_Mailbox_Reader.py", "4_Downloads.py", "11_Admin.py"}
DEFAULT_DISABLED = [p for p in ALL_PAGES if p not in DEFAULT_ON]

_pcfg_path = auth.user_file("page_settings.json")
_cfg = {}
if _pcfg_path and os.path.exists(_pcfg_path):
    try:
        with open(_pcfg_path, "r", encoding="utf-8") as f:
            _loaded = json.load(f)
        if isinstance(_loaded, dict):
            _cfg = _loaded
    except Exception:
        _cfg = {}

if "disabled_pages" in _cfg and isinstance(_cfg["disabled_pages"], list):
    _disabled = [p for p in _cfg["disabled_pages"] if p in ALL_PAGES]
else:
    _disabled = list(DEFAULT_DISABLED)

if "sidebar_hidden_pages" in _cfg and isinstance(_cfg["sidebar_hidden_pages"], list):
    _sidebar_hidden = [p for p in _cfg["sidebar_hidden_pages"] if p in ALL_PAGES]
else:
    _sidebar_hidden = list(_disabled)

with st.form("page_control_form"):
    st.markdown("### Page Access & Sidebar Visibility")

    new_disabled = []
    new_sidebar_hidden = []

    for p in ALL_PAGES:
        col_pg, col_sb = st.columns([3, 2])

        if p == "11_Admin.py":
            with col_pg:
                st.checkbox(
                    f"Enabled · {p}",
                    value=True,
                    disabled=True,
                    key=f"pg_en_{p}",
                    help="Cannot disable the Admin page.",
                )
            with col_sb:
                st.checkbox(
                    "Hide from sidebar",
                    value=False,
                    disabled=True,
                    key=f"pg_sb_{p}",
                    help="Cannot hide the Admin page from the sidebar.",
                )
            continue

        is_enabled = p not in _disabled
        is_hidden = p in _sidebar_hidden

        with col_pg:
            page_enabled = st.checkbox(f"Enabled · {p}", value=is_enabled, key=f"pg_en_{p}")
        with col_sb:
            hide_from_bar = st.checkbox("Hide from sidebar", value=is_hidden, key=f"pg_sb_{p}")

        if not page_enabled:
            new_disabled.append(p)
        if hide_from_bar:
            new_sidebar_hidden.append(p)

    if st.form_submit_button("💾 Save Page Settings"):
        _cfg["disabled_pages"] = new_disabled
        _cfg["sidebar_hidden_pages"] = new_sidebar_hidden
        if _pcfg_path:
            os.makedirs(os.path.dirname(_pcfg_path) or ".", exist_ok=True)
            with open(_pcfg_path, "w", encoding="utf-8") as f:
                json.dump(_cfg, f, indent=2)
        st.success("Page settings saved.")
        st.rerun()
