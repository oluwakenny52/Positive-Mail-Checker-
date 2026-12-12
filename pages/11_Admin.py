import json
import os
import re
import streamlit as st
import auth

st.set_page_config(page_title="Admin - Page Control", layout="wide")
auth.require(st, "Admin Access")

ALL_PAGES = [
    "1_Notifications.py", "2_Diagnostics.py", "3_Mailbox_Reader.py",
    "4_Downloads.py", "5_Blocks.py", "6_User_Guide.py", "7_Logs.py",
    "8_Breach.py", "9_AI.py", "10_Debug.py", "11_Admin.py"
]

DEFAULT_ON = {"3_Mailbox_Reader.py", "4_Downloads.py", "11_Admin.py"}
DEFAULT_DISABLED = [p for p in ALL_PAGES if p not in DEFAULT_ON]
DEFAULT_SIDEBAR_HIDDEN = list(DEFAULT_DISABLED)


def _page_slug(filename: str) -> str:
    stem = os.path.splitext(filename)[0]
    stem = re.sub(r"^\d+_", "", stem)
    return stem.replace("_", " ").strip().lower()


def _hide_sidebar_pages(hidden_pages: list[str]) -> None:
    slugs = [_page_slug(p) for p in hidden_pages if p != "11_Admin.py"]
    if not slugs:
        return
    # Hide matching links in Streamlit's sidebar navigation list
    selectors = []
    for slug in slugs:
        token = slug.replace(" ", "_")
        selectors.append(f'[data-testid="stSidebarNav"] li:has(a[href*="{token}"])')
        selectors.append(f'[data-testid="stSidebarNav"] a[href*="{token}"]')
    st.markdown(
        f"<style>{', '.join(selectors)} {{ display: none !important; }}</style>",
        unsafe_allow_html=True,
    )


def _load_page_cfg(cfg_path: str) -> dict:
    if cfg_path and os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_page_cfg(cfg_path: str, cfg: dict, disabled: list[str], hidden: list[str]) -> None:
    cfg["disabled_pages"] = [p for p in ALL_PAGES if p in disabled and p != "11_Admin.py"]
    cfg["sidebar_hidden_pages"] = [p for p in ALL_PAGES if p in hidden and p != "11_Admin.py"]
    if cfg_path:
        os.makedirs(os.path.dirname(cfg_path) or ".", exist_ok=True)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)


def _sync_widget_state(disabled: list[str], hidden: list[str]) -> None:
    for p in ALL_PAGES:
        if p == "11_Admin.py":
            st.session_state[f"pg_en_{p}"] = True
            st.session_state[f"pg_sb_{p}"] = False
        else:
            st.session_state[f"pg_en_{p}"] = p not in disabled
            st.session_state[f"pg_sb_{p}"] = p in hidden


st.title("🛠 Page Control")
st.caption("Open a page dropdown to enable or disable it and choose whether to hide it from the slide-out sidebar.")

_pcfg_path = auth.user_file("page_settings.json")
_cfg = _load_page_cfg(_pcfg_path)

if "disabled_pages" in _cfg and isinstance(_cfg["disabled_pages"], list):
    _disabled = [p for p in _cfg["disabled_pages"] if p in ALL_PAGES and p != "11_Admin.py"]
else:
    _disabled = list(DEFAULT_DISABLED)

if "sidebar_hidden_pages" in _cfg and isinstance(_cfg["sidebar_hidden_pages"], list):
    _sidebar_hidden = [p for p in _cfg["sidebar_hidden_pages"] if p in ALL_PAGES and p != "11_Admin.py"]
else:
    _sidebar_hidden = list(DEFAULT_SIDEBAR_HIDDEN)

# Initialize widget keys once if not already present
if "_pg_ctrl_initialized" not in st.session_state:
    _sync_widget_state(_disabled, _sidebar_hidden)
    st.session_state["_pg_ctrl_initialized"] = True

# Apply sidebar hiding for currently saved sidebar_hidden_pages
_hide_sidebar_pages(_sidebar_hidden)

top_c1, top_c2 = st.columns([1, 1])
with top_c1:
    if st.button("♻️ Reset to Defaults", use_container_width=True, key="reset_page_defaults_btn"):
        _sync_widget_state(DEFAULT_DISABLED, DEFAULT_SIDEBAR_HIDDEN)
        _save_page_cfg(_pcfg_path, _cfg, DEFAULT_DISABLED, DEFAULT_SIDEBAR_HIDDEN)
        st.session_state["_pg_ctrl_msg"] = "Reset page settings to defaults."
        st.rerun()

if st.session_state.get("_pg_ctrl_msg"):
    st.success(st.session_state.pop("_pg_ctrl_msg"))

with st.form("page_control_form"):
    st.markdown("### Pages")

    for p in ALL_PAGES:
        with st.expander(p, expanded=False):
            if p == "11_Admin.py":
                st.checkbox(
                    "Enabled (Page active)",
                    value=True,
                    disabled=True,
                    key=f"pg_en_{p}",
                    help="Admin page cannot be disabled.",
                )
                st.checkbox(
                    "Hide from sidebar",
                    value=False,
                    disabled=True,
                    key=f"pg_sb_{p}",
                    help="Admin page cannot be hidden from the sidebar.",
                )
            else:
                st.checkbox("Enabled (Page active)", key=f"pg_en_{p}")
                st.checkbox("Hide from sidebar", key=f"pg_sb_{p}")

    if st.form_submit_button("💾 Save Page Settings", type="primary", use_container_width=True):
        new_disabled = []
        new_hidden = []
        for p in ALL_PAGES:
            if p == "11_Admin.py":
                continue
            if not st.session_state.get(f"pg_en_{p}", True):
                new_disabled.append(p)
            if st.session_state.get(f"pg_sb_{p}", False):
                new_hidden.append(p)

        _save_page_cfg(_pcfg_path, _cfg, new_disabled, new_hidden)
        _hide_sidebar_pages(new_hidden)
        st.session_state["_pg_ctrl_msg"] = "Page settings saved."
        st.rerun()
