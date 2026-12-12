"""The Live progress page: the progress card while a run goes on, the tables, and the result check afterwards."""
import pandas as pd
import streamlit as st

from ui import components as view
from ui import services
from ui.pages import result
from ui.run_watch import current_run, draw_run, watched_path

ALREADY_RUNNING_TEXT = "another migration run is already using this target database"     # pipeline.run_lock


def stop_controls(snap, path) -> None:
    """Stop buttons for a run that is going. They depend on the run (its progress file and process id), not on
    which browser tab or PC started it, so they stay the same after a reload or from another page."""
    asked = services.stop_requested(path)
    if not asked and st.button("Stop after the current window", key="stop",
                               help="Finishes the window (or table) the run is in, then stops. Nothing is cut in half."):
        asked = services.request_stop(path)
        if not asked:
            st.error("The stop request could not be written. Use the immediate stop below.")
    if asked:
        st.info("**Stop requested.** The run finishes the window it is in (a large one can take a few minutes) and then "
                "stops. Everything finished so far stays. Press Start later to continue where it stopped.")
    with st.expander("Stop immediately (only if the run is stuck)"):
        st.caption("Ends the run at once. The window being loaded is rolled back by the database, so nothing half-loaded "
                   "stays, but the work of that window is lost.")
        sure = st.checkbox("I understand", key="stop_now_sure")
        if st.button("Stop immediately", key="stop_now", disabled=not sure):
            stopped, message = services.stop_run_now(snap, st.session_state.get("proc"))
            (st.warning if stopped else st.error)(message)


def render(ctx) -> None:
    @st.fragment(run_every=1.0 if ctx.active else None)
    def live():
        snap, active, launch_error = current_run()
        if snap is None:
            if launch_error:
                if ALREADY_RUNNING_TEXT in launch_error:
                    st.warning("**Another migration is already running on this target database** (started from another page, "
                               "another PC or the command line). This one did not start and changed nothing. Wait for the other "
                               "run to finish; do not start a second one.")
                else:
                    st.error("The run stopped before it started. Output:")
                st.code(launch_error, language="text")
            else:
                st.info("No run yet. Press Start on the Migrate page. The progress, the stages and the row counts "
                        "appear here live.")
        else:
            draw_run(snap, "banner", detail=True)
            if active and snap.get("status") == "running":      # not while it is still starting: nothing to stop yet
                stop_controls(snap, watched_path())
            st.markdown("#### Tables")
            st.markdown(view.table_rows(snap), unsafe_allow_html=True)

            run_id = snap.get("run_id")
            if ctx.dev and run_id and st.toggle("Show technical details (windows, events, log)", key="tech"):
                table_runs, _ = services.fetch_table_runs(run_id)
                if any(t["table_name"] == "autodata" for t in table_runs):
                    windows, _ = services.fetch_windows(run_id, "autodata")
                    if windows:
                        finished, total = services.window_progress(windows)
                        st.progress(finished / total if total else 0.0, text=f"autodata: {finished}/{total} windows")
                        st.dataframe(pd.DataFrame(windows), hide_index=True)
                events, _ = services.fetch_events(run_id, 50)
                if events:
                    st.markdown("**Events**")
                    st.dataframe(pd.DataFrame(events), hide_index=True)
                log_text = services.tail_log(run_id)
                if log_text:
                    st.markdown("**Log (last lines)**")
                    st.code(log_text, language="text")
            launch_out = st.session_state.get("launch_out")
            if ctx.dev and launch_out:
                with st.expander("Output of the last start from this page"):
                    st.code(services.tail_text(launch_out) or "(nothing yet)", language="text")
        if st.session_state.get("was_active") and not active:
            st.session_state["was_active"] = False
            st.toast("The run has finished.", icon="🏁")
            st.rerun()
        st.session_state["was_active"] = active

    live()
    if ctx.snapshot is not None and not ctx.active and ctx.snapshot.get("tables"):
        result.render(ctx)
