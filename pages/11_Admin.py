import streamlit as st
import os
import json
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

_pcfg_path = auth.user_file("page_settings.json")
_cfg = {}
if os.path.exists(_pcfg_path):
    with open(_pcfg_path, "r", encoding="utf-8") as f:
        _cfg = json.load(f)

_disabled = _cfg.get("disabled_pages", [])

with st.form("page_control_form"):
    st.markdown("### Available Pages")
    new_disabled = []
    for p in ALL_PAGES:
        # Don't let admin disable themselves
        if p == "11_Admin.py":
            st.checkbox(p, value=True, disabled=True, help="Cannot disable the Admin page.")
            continue
        
        is_active = p not in _disabled
        if not st.checkbox(p, value=is_active):
            new_disabled.append(p)
            
    if st.form_submit_button("💾 Save Page Settings"):
        _cfg["disabled_pages"] = new_disabled
        with open(_pcfg_path, "w", encoding="utf-8") as f:
            json.dump(_cfg, f, indent=2)
        st.success("Page settings saved. Please refresh the page.")
