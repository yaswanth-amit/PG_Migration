"""The side bar of the main screen: the name, who is signed in, the two databases, the pages to go to (large, one under the
other), a note while a run is going on, and the two buttons Change connection and Log out."""
from html import escape

import streamlit as st

from ui import session
from ui.pages import PAGE_LIVE


def render(ctx, pages : list[str]) -> None:
    """Draw the side bar. The page choice is the radio `main_page` (its value is read by ui_app.py)."""
    ss = st.session_state
    info = ctx.info or {}
    with st.sidebar:
        st.markdown(f'<div class="nav-name">🚀 TPM Data Migration</div><span class="nav-who">{escape(ss.role)}</span>',
                    unsafe_allow_html=True)
        st.markdown('<div class="nav-label">Databases</div>'
                    f'<div class="nav-db"><b>SQL Server</b>{escape(info.get("source", "?"))}</div>'
                    f'<div class="nav-db"><b>PostgreSQL</b>{escape(info.get("target", "?"))}</div>', unsafe_allow_html=True)
        st.markdown('<div class="nav-label">Pages</div>', unsafe_allow_html=True)
        st.radio("Page", pages, key="main_page", label_visibility="collapsed")
        if ctx.active:
            st.markdown('<div class="nav-run">● A migration is running</div>', unsafe_allow_html=True)
            if ss.get("main_page") != PAGE_LIVE:
                st.button("Watch the progress", on_click=_watch, key="watch_run", width="stretch")
        st.divider()
        st.button("Change connection", on_click=session.go, args=(session.STAGE_CONNECT,), key="change_conn", width="stretch")
        st.button("Log out", on_click=session.logout, key="logout", width="stretch")


def _watch() -> None:
    st.session_state.main_page = PAGE_LIVE
