import streamlit as st
from modules import access


def require_admin():
    if access.local_skip_auth():
        st.session_state["_admin"] = "local-dev"
        return
    if hasattr(access, "local_request") and access.local_request(st.context.ip_address, st.context.headers):
        st.session_state["_admin"] = "local-dev"
        return
    token = st.session_state.get("_admin")
    if access.allowed(token):
        if st.sidebar.button("Sign out", key="admin_logout"):
            access.revoke(token)
            st.session_state.clear()
            st.rerun()
        return
    if token:
        st.session_state.clear()
    with st.container(key="login_card"):
        st.html('<div class="edge-brand"><i class="edge-mark"></i>Edge Assistant Pro</div>')
        _login_form()


def _login_form():
    st.subheader("Admin sign in")
    if not access.configured():
        st.info("প্রথমবার লগইনের আগে সার্ভারের টার্মিনালে অ্যাডমিন তৈরি করুন।")
        st.code(".venv/bin/python -m modules.access setup", language="bash")
        st.button("Check setup")
        st.stop()
    needs_2fa = access.totp_enabled()
    with st.form("admin_login", clear_on_submit=True):
        password = st.text_input("Admin password", type="password", max_chars=256)
        code = st.text_input("Authenticator code", type="password", max_chars=6) if needs_2fa else ""
        if st.form_submit_button("Sign in", type="primary"):
            session = access.login(password, code)
            if session:
                st.session_state["_admin"] = session
                st.rerun()
            msg = "Sign-in failed. Use a fresh code." if needs_2fa else "Sign-in failed. Check your password."
            st.error(f"{msg} Five failed attempts lock sign-in for five minutes.")
    st.stop()
