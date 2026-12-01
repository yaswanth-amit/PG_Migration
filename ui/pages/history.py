"""Developer page: past runs, their tables, and the exception files to download."""
import pandas as pd
import streamlit as st

from ui import services


def render(ctx) -> None:
    st.subheader("Past runs")
    runs, error = services.fetch_runs(100)
    if error and not runs:
        st.info(error)
    if runs:
        st.dataframe(pd.DataFrame(runs), hide_index=True)
        run_id = st.selectbox("Run", [r["run_id"] for r in runs], key="history_run")
        table_runs, _ = services.fetch_table_runs(run_id)
        if table_runs:
            st.dataframe(pd.DataFrame(table_runs).drop(columns=["exceptions_file"]), hide_index=True)
            for t in table_runs:
                data = services.read_exceptions_file(t.get("exceptions_file"))
                if data:
                    st.download_button(f"Download exceptions of {t['table_name']}", data,
                                       file_name=f"{t['table_name']}_exceptions.csv", key=f"dl_{run_id}_{t['table_name']}")
