"""What the main screen needs to know before it draws: the tables, their status, and the plan for the next run.

build() reads both databases (the migration history, and the row counts of the data tables) and the run being
watched. It is the one place that decides what is left to do.
"""
from dataclasses import dataclass, field

import streamlit as st

from pipeline import connections
from pipeline import mapping_overrides as mo
from pipeline.mapping_config import load_mappings
from ui import services
from ui.run_watch import current_run


@st.cache_resource
def get_reviewed():
    return mo.load_reviewed()


@st.cache_resource
def get_mappings():
    return load_mappings()


@st.cache_data(ttl=300, show_spinner=False)
def source_range(signature):
    """First and last autodata day of the source. `signature` only makes the cache follow the connection."""
    return services.fetch_source_range(get_mappings().tables["autodata"])


# What is really there decides what is left to do, not the migration history: the history says what a run did,
# and after the target was cleared it still says "completed". Rows are counted in the data tables of BOTH
# databases. The source (large, and it does not change while we migrate) is cached for a few minutes; the target is
# recounted every few seconds, because somebody may have cleared it or a run may have loaded it. "Check again"
# counts both sides again. The history only tells a finished table from a half-finished one.
@st.cache_data(ttl=300, show_spinner=False)
def source_counts(signature, token):
    """signature / token only make the cache follow the connection and the button. A progress line shows
    which table has been counted; it is removed when the count is done (also when this answer comes from the cache)."""
    slot = st.empty()
    slot.progress(0.0, text="Checking the source tables ...")

    def show(done, total, name):
        slot.progress(done / total, text=f"Checking the source tables: {done} of {total} counted (last: {name})")

    try:
        return services.fetch_row_counts(get_mappings(), list(get_mappings().load_order), "source", on_progress=show)
    finally:
        slot.empty()


@st.cache_data(ttl=5, show_spinner=False)
def target_counts(signature, token, run_key):
    """signature / token / run_key make the cache follow the connection, the button and the last run."""
    return services.fetch_row_counts(get_mappings(), list(get_mappings().load_order), "target")


def row_counts(signature, token, run_key):
    """Both sides together: ({table: {"source", "target", "missing"}}, error)."""
    source, source_error = source_counts(signature, token)
    target, target_error = target_counts(signature, token, run_key)
    if source is None or target is None:
        return None, source_error or target_error
    return {n: {"source": source[n]["source"], "missing": source[n].get("missing", False), "target": target[n]["target"]}
            for n in source}, None


def count_again() -> None:
    st.session_state.counts_token = st.session_state.get("counts_token", 0) + 1


@dataclass
class Ctx:
    dev: bool
    ms: object
    names: list
    status: dict
    status_error: str | None
    counts: dict | None
    counts_error: str | None
    plan: dict
    completed: set                     # nothing to do for these (already in the target, or an empty source)
    remaining: list                    # what the next run will do, in dependency order
    attention: list                    # rows in the target but no completed run to continue from: a developer decides
    cleared: list                      # the history says done, but the target is empty
    skipped: dict                      # what the result check needs to know about the skipped tables
    info: dict
    snapshot: dict | None              # the run being watched, if any
    active: bool
    launch_error: str | None = None
    extra: dict = field(default_factory=dict)


def build(dev : bool) -> Ctx:
    ss = st.session_state
    connections.use_runtime_settings(ss.get("conn_settings"))
    ms = get_mappings()
    names = list(ms.load_order)
    status, status_error = services.fetch_status()
    snapshot, active, launch_error = current_run()
    run_key = ((snapshot or {}).get("run_id"), (snapshot or {}).get("finished_ts"))
    counts, counts_error = row_counts(ss.get("conn_sig"), ss.get("counts_token", 0), run_key)
    plan = services.plan_tables(names, status, counts, {n for n in names if "batching" in ms.tables[n].raw})
    completed = {n for n in names if plan[n]["action"] == services.SKIP}
    remaining = [n for n in names if plan[n]["action"] in (services.MIGRATE, services.CONTINUE)]
    attention = [n for n in names if plan[n]["action"] == services.ATTENTION]
    cleared = [n for n in remaining if (status.get(n) or {}).get("status") in services.DONE_STATUSES]
    skipped = {n: {"status": (status.get(n) or {}).get("status") or "completed",
                   "rows_read": (status.get(n) or {}).get("rows_read") or (counts or {}).get(n, {}).get("source") or 0,
                   "rows_loaded": (status.get(n) or {}).get("rows_loaded") or (counts or {}).get(n, {}).get("target") or 0,
                   "rows_excepted": (status.get(n) or {}).get("rows_excepted") or 0}
               for n in names if n in completed}
    return Ctx(dev=dev, ms=ms, names=names, status=status, status_error=status_error, counts=counts,
               counts_error=counts_error, plan=plan, completed=completed, remaining=remaining, attention=attention,
               cleared=cleared, skipped=skipped, info=services.connection_info(), snapshot=snapshot, active=active,
               launch_error=launch_error)
