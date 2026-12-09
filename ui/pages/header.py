"""The bar at the top of the main screen: who is signed in, the two databases, and two buttons."""
import streamlit as st

from ui import components as view
from ui import session


def render(ctx) -> None:
    ss = st.session_state
    bar, change, out = st.columns([7, 1.6, 1.2], vertical_alignment="center")
    bar.markdown(view.topbar(ss.role, ctx.info), unsafe_allow_html=True)
    change.button("Change connection", on_click=session.go, args=(session.STAGE_CONNECT,), key="change_conn",
                  width="stretch")
    out.button("Log out", on_click=session.logout, key="logout", width="stretch")
