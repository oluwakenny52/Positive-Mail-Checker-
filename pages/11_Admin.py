import json
import os
import streamlit as st
import auth

st.set_page_config(page_title="Admin - Page Control", layout="wide")
auth.require(st, "Admin Access")

st.title("🛠 Page Control")
st.caption("Turn pages on or off. Disabled pages are hidden from the sidebar and blocked from loading.")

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
    _disabled = _cfg["disabled_pages"]
else:
    _disabled = list(DEFAULT_DISABLED)

with st.form("page_control_form"):
    st.markdown("### Available Pages")
    new_disabled = []
    for p in ALL_PAGES:
        # Don't let admin disable themselves
        if p == "11_Admin.py":
            st.checkbox(p, value=True, disabled=True, key=f"pg_{p}",
                        help="Cannot disable the Admin page.")
            continue

        is_active = p not in _disabled
        if not st.checkbox(p, value=is_active, key=f"pg_{p}"):
            new_disabled.append(p)

    if st.form_submit_button("💾 Save Page Settings"):
        _cfg["disabled_pages"] = new_disabled
        if _pcfg_path:
            os.makedirs(os.path.dirname(_pcfg_path) or ".", exist_ok=True)
            with open(_pcfg_path, "w", encoding="utf-8") as f:
                json.dump(_cfg, f, indent=2)
        st.success("Page settings saved. Please refresh the page.")
