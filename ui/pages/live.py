"""The Live progress page: the progress card while a run goes on, the tables, and the result check afterwards."""
import pandas as pd
import streamlit as st

from ui import components as view
from ui import services
from ui.pages import result
from ui.run_watch import current_run, draw_run


def render(ctx) -> None:
    @st.fragment(run_every=1.0 if ctx.active else None)
    def live():
        snap, active, launch_error = current_run()
        if snap is None:
            if launch_error:
                st.error("The run stopped before it started. Output:")
                st.code(launch_error, language="text")
            else:
                st.info("No run yet. Press Start on the Migrate page. The progress, the stages and the row counts "
                        "appear here live.")
        else:
            draw_run(snap, "banner", detail=True)
            process = st.session_state.get("proc")
            if process is not None and process.poll() is None:
                if st.button("Stop the run", key="stop"):
                    process.terminate()
                    problem = services.mark_running_as_stopped()
                    st.warning("Stopped. The open transaction was rolled back by the database."
                               + (f" {problem}" if problem else ""))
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
