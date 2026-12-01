"""Screen 2: the two databases side by side, and Test connection. A passing test goes straight to the main screen."""
import streamlit as st

from ui import components as view
from ui import conn_form as cf
from ui import session


def _bar() -> None:
    ss = st.session_state
    left, right = st.columns([7, 1.2], vertical_alignment="center")
    left.markdown(view.topbar(ss.role), unsafe_allow_html=True)
    right.button("Log out", on_click=session.logout, key="logout", width="stretch")


def render() -> None:
    ss = st.session_state
    dev = session.is_dev()
    _bar()
    st.subheader("Connect to the databases")
    st.caption("Source on the left, target on the right. If both tests pass you go straight to the migration. "
               "Passwords are never saved.")

    left, right = st.columns(2, gap="large")
    with left, st.container(border=True):
        st.markdown("**SQL Server (source)**")
        st.text_input("Server (host\\instance)", key="cf_src_server")
        st.text_input("Database", key="cf_src_database")
        windows_login = st.checkbox("Use my Windows login", key="cf_src_windows")
        st.text_input("User", key="cf_src_user", disabled=windows_login)
        st.text_input("Password", type="password", key="cf_src_password", disabled=windows_login)
    with right, st.container(border=True):
        st.markdown("**PostgreSQL (target)**")
        st.text_input("Host", key="cf_tgt_host")
        st.text_input("Port", key="cf_tgt_port")
        st.text_input("Database ", key="cf_tgt_database")
        st.text_input("User ", key="cf_tgt_user")
        st.text_input("Password ", type="password", key="cf_tgt_password")
    if dev:
        with st.expander("Advanced (developer)"):
            installed = cf.sql_drivers()
            st.text_input("SQL Server ODBC driver", key="cf_src_driver",
                          help=f"Empty = the newest installed ({', '.join(installed) or 'none found'}).")
            st.checkbox("Trust the server certificate", key="cf_src_trust")

    if st.button("Test connection", type="primary", width="stretch", key="test_conn"):
        values = session.typed_values()
        problems = cf.validate(values)
        if problems:
            ss.conn_settings = ss.conn_sig = ss.conn_result = None
            st.error("\n\n".join(f"• {p}" for p in problems))
        else:
            settings = cf.build_settings(values)
            with st.spinner("Connecting to both databases ..."):
                result = cf.test_connection(settings, values)
            ss.conn_result = result
            if result["ok"]:
                ss.conn_settings, ss.conn_sig = settings, cf.signature(values)
                cf.save_last(values)                                      # the non-secret fields only
                session.go(session.STAGE_MAIN)
                st.rerun()
            ss.conn_settings = ss.conn_sig = None

    result = ss.conn_result
    if result:
        left, right = st.columns(2, gap="large")
        for column, label, key in ((left, "SQL Server", "source"), (right, "PostgreSQL", "target")):
            ok, text = result[key]
            with column:
                (st.success if ok else st.error)(f"**{label}:** {text}" if ok else f"**{label} failed.** {text}")
