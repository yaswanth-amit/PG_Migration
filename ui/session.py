"""The state of one browser session: which screen it is on, who is signed in, and the typed connection.

Three screens, in order: login -> connect -> main. Nothing here touches a database.
The role password is checked and dropped; the database passwords are kept in memory only and are wiped by
logout().
"""
import streamlit as st

from access.roles import ROLE_DEV
from pipeline import connections
from ui import conn_form as cf

STAGE_LOGIN, STAGE_CONNECT, STAGE_MAIN = "login", "connect", "main"


def session_settings() -> dict | None:
    """The typed database settings of the CALLING browser session (None when it has none).
    Registered with pipeline.connections, so every database call made for a page reads its own session's settings,
    never another session's (the page serves all sessions from one process)."""
    return st.session_state.get("conn_settings")


def init() -> None:
    """Defaults for a new session. Safe to call on every run."""
    connections.use_runtime_provider(session_settings)
    ss = st.session_state
    ss.setdefault("stage", STAGE_LOGIN)
    ss.setdefault("role", None)                 # "Developer" or "Field Engineer", set by a successful sign-in
    ss.setdefault("conn_settings", None)        # settings of the last successful test (holds passwords: memory only)
    ss.setdefault("conn_sig", None)             # which typed values that test used
    ss.setdefault("conn_result", None)          # what the last test found, per database
    ss.setdefault("failed_logins", 0)
    if "cf_src_server" not in ss:               # the form is filled once; the user's edits then live in the widgets
        for key, value in cf.default_values().items():
            ss.setdefault(f"cf_{key}", value)


def is_dev() -> bool:
    return st.session_state.get("role") == ROLE_DEV


def typed_values() -> dict:
    return {key: st.session_state.get(f"cf_{key}") for key in cf.FIELDS}


def go(stage : str) -> None:
    st.session_state.stage = stage


def logout() -> None:
    """Back to the sign-in screen with nothing left behind: no role, no database passwords, no results.
    A migration that is already running is a separate process and carries on."""
    connections.use_runtime_settings(None)
    st.session_state.clear()
