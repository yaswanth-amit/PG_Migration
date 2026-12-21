"""Screen 1: choose a role and enter its password. Nothing else is shown until that works."""
import time

import streamlit as st

from access import roles
from ui import components as view
from ui import session


def _problem(role : str | None , password : str) -> str | None:
    """Why this sign-in is refused, in plain words, or None when it is good."""
    ss = st.session_state
    if not role:
        return "Choose your role."
    if not roles.is_configured(role):
        return f"The {role} password is not set up on this PC. Ask the developers."
    wait = roles.retry_after()
    if wait:
        return f"Too many wrong passwords. Wait {wait} seconds and try again."
    if not roles.check_password(role, password or ""):
        ss.failed_logins = ss.get("failed_logins", 0) + 1
        roles.register_failure()                                    # counted for the whole page, not per browser tab
        time.sleep(1)
        return "Wrong password."
    roles.reset_failures()
    return None


def render() -> None:
    ss = st.session_state
    _, middle, _ = st.columns([1, 1.3, 1])
    with middle:
        st.markdown(view.brand(), unsafe_allow_html=True)
        with st.form("login", clear_on_submit=True):                                   # the form draws its own frame
            last = roles.remembered_role()                       # the role used last time, so only the password is typed
            role = st.selectbox("Role", roles.ROLES, index=roles.ROLES.index(last) if last else None,
                                placeholder="Choose your role", key="login_role")
            password = st.text_input("Password", type="password", key="login_password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            problem = _problem(role, password)
            if problem:
                st.error(problem)
            else:
                ss.role, ss.failed_logins = role, 0
                roles.remember_role(role)
                session.go(session.STAGE_CONNECT)
                st.rerun()
