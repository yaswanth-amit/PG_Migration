"""The page of the migration.   Start it with:   streamlit run ui_app.py

Three screens, one after the other (the code of each is in ui/pages/):

  1. Sign in     choose a role (Developer or Field Engineer) and enter its password.
  2. Connect     SQL Server on the left, PostgreSQL on the right, Test connection. A passing test goes on.
  3. Main        Migrate (what will run, and Start), Live progress (progress, then the result check), Help, and for a
                 Developer also Mapping and History.

The page only READS the migration.* tables and the run's progress file, and STARTS main.py as a separate
process, so closing the browser never interrupts a run. Nothing here shows row values, only names, counts
and times. Passwords typed here stay in memory: they go to the run through its environment, never into a
file, a log or the command line.
"""
import streamlit as st

from ui import components as view
from ui import context, session
from ui.pages import PAGE_HELP, PAGE_HISTORY, PAGE_LIVE, PAGE_MAPPING, PAGE_MIGRATE
from ui.pages import connect, header, history, live, login, mapping, migrate
from ui.pages import help as help_page

st.set_page_config(page_title="TPM Data Migration", page_icon="🚀", layout="wide", initial_sidebar_state="collapsed")
st.markdown(view.CSS + view.CSS_SCREENS, unsafe_allow_html=True)
session.init()
ss = st.session_state

# ----------------------------------------------------------------------------- 1. sign in
if ss.stage == session.STAGE_LOGIN or not ss.role:
    login.render()
    st.stop()

# ----------------------------------------------------------------------------- 2. connect
if ss.stage == session.STAGE_CONNECT or ss.conn_settings is None:
    connect.render()
    st.stop()

# ----------------------------------------------------------------------------- 3. main
dev = session.is_dev()
ctx = context.build(dev)
header.render(ctx)

pages = [PAGE_MIGRATE, PAGE_LIVE] + ([PAGE_MAPPING, PAGE_HISTORY] if dev else []) + [PAGE_HELP]
if "_goto_main" in ss:                                  # a page change asked for by an action (Start -> progress)
    ss.main_page = ss.pop("_goto_main")
if ss.get("main_page") not in pages:
    ss.main_page = PAGE_MIGRATE
st.radio("Page", pages, key="main_page", horizontal=True, label_visibility="collapsed")

page = ss.main_page
if page == PAGE_MIGRATE:
    migrate.render(ctx)
elif page == PAGE_LIVE:
    live.render(ctx)
elif page == PAGE_MAPPING:
    mapping.render(ctx)
elif page == PAGE_HELP:
    help_page.render(ctx)
else:
    history.render(ctx)
