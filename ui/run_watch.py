"""The run being watched: the process this page started, or the newest progress file (after a page reload)."""
import streamlit as st

from ui import components as view
from ui import services


def current_run():
    """(snapshot or None, is_active, launch_error_text). The page may have started the run itself (then it
    holds the process) or may have been reloaded while a run goes on (then freshness of the file decides)."""
    ss = st.session_state
    process = ss.get("proc")
    own_path = ss.get("progress_path")
    path = own_path or services.latest_progress_path()
    snap = services.read_progress(path)
    alive = None
    if process is not None and path == own_path:
        alive = process.poll() is None
    if snap is None:
        if alive:                                                     # started, the first file is not there yet
            return {"status": "starting", "phase": "preparing", "mode": ss.get("run_mode", "real"),
                    "started_ts": ss.get("started_ts", 0), "tables": []}, True, None
        if process is not None and own_path and alive is False:       # it ended before it could report: show why
            return None, False, services.tail_text(ss["launch_out"]) if ss.get("launch_out") else None
        return None, False, None
    active = services.is_active(snap, alive)
    if snap.get("status") in ("running", "starting") and not active:
        snap = dict(snap, status="cancelled")                         # the process is gone without finishing
    return snap, active, None


def watched_path():
    """The progress file this page is showing (its own run's, or the newest after a reload)."""
    ss = st.session_state
    return ss.get("progress_path") or services.latest_progress_path()


def draw_run(snapshot, key, detail):
    """Draw the progress card with a smooth bar (it grows from where it was at the last refresh)."""
    summary = services.summarize_progress(snapshot)
    previous = st.session_state.get(f"prev_pct_{key}", 0.0)
    st.session_state[f"prev_pct_{key}"] = summary["pct"]
    st.markdown(view.live_card(snapshot, summary, previous, detail), unsafe_allow_html=True)
    return summary
