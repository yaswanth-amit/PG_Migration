"""The result check after a run: 100% or not, which tables fell short and why, and one file to send."""
import os

import pandas as pd
import streamlit as st

from ui import completion, services


def run_options_for(snapshot):
    """The choices made when this page started the run, if this snapshot is that run (else None)."""
    ss = st.session_state
    started = ss.get("started_ts")
    if ss.get("run_options") and started and abs((snapshot.get("started_ts") or 0) - started) < 600:
        return ss.run_options
    return None


def render(ctx) -> None:
    """One clear verdict. If it is not 100%: which tables, how many rows, why, and the support package."""
    ss = st.session_state
    snapshot = ctx.snapshot
    options = run_options_for(snapshot)
    report = completion.check(snapshot, options)
    verdict = report["verdict"]
    st.markdown("### Result check")
    (st.success if verdict in ("complete", "limited") else st.error if verdict in ("failed", "cancelled")
     else st.warning)(report["headline"])
    if not report["options_known"] and report["mode"] == "real" and verdict == "complete":
        st.caption("This page was reloaded after the start, so the date range and options of the run are not known. "
                   "Check them before you call this 100%.")
    if report["problems"]:
        st.dataframe(pd.DataFrame([{"Table": p["table"], "Source rows": p["source_rows"], "Read": p["rows_read"],
                                    "Loaded": p["rows_loaded"], "Held back": p["rows_held_back"],
                                    "Problem": p["problem"]} for p in report["problems"]]), hide_index=True)
        reasons = completion.reason_counts(completion.exception_files(snapshot))
        if not reasons and report["totals"]["rows_held_back"]:
            st.caption("The exception files of this run were not found (a later run replaced them), so the reasons "
                       "cannot be shown. Download the package straight after a run.")
        if reasons:
            st.markdown("**Why rows were held back**")
            st.dataframe(pd.DataFrame([{"Table": r["table"], "Reason": r["reason"], "Column": r["column"],
                                        "Rows": r["rows"], "What it means": r["meaning"]} for r in reasons]),
                         hide_index=True)
        contact = os.getenv("MIGRATION_SUPPORT_CONTACT")
        st.markdown("**What to do now**\n\n"
                    "1. Do not change anything in the databases and do not start another real migration.\n"
                    "2. Download the support package below.\n"
                    f"3. Send it to the migration team{f' ({contact})' if contact else ''}. "
                    "The team will decide the mapping or master changes and tell you when to run again.")
    key = (snapshot.get("run_id"), snapshot.get("finished_ts"))
    if verdict in ("none", "running"):
        return
    if ss.get("package_key") != key:
        ss.package_key, ss.package = key, None
    label = "Download the support package (.zip)" if report["problems"] else "Prepare the report (.zip)"
    if ss.get("package") is None and st.button(label, type="primary" if report["problems"] else "secondary",
                                                  key="make_package"):
        table_runs, _ = services.fetch_table_runs(snapshot["run_id"]) if snapshot.get("run_id") else ([], None)
        ss.package = completion.build_package(snapshot, options, ctx.info, table_runs)
        st.rerun()
    if ss.get("package") is not None:
        name, data = ss.package
        st.download_button(f"⬇ Save {name}", data, file_name=name, mime="application/zip", type="primary",
                           key="dl_package")
        st.caption("Table names, counts, reasons, record ids and the run log. No passwords. Internal use only.")
