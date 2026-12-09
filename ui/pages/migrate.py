"""The Migrate page: what the next run will do (left) and the Start card (right), side by side so that Start is
on screen without scrolling.

Field Engineer: all tables, decided from the rows really there in both databases; always a real migration.
Developer: the same, plus the table choice and the window options (and the rehearsal, when REHEARSAL_ENABLED is True).
"""
from datetime import date, datetime

import pandas as pd
import streamlit as st

from pipeline import load_methods as lm
from pipeline.planner import plan_run, validate_selection, with_dependencies
from ui import components as view
from ui import context, services
from ui.pages import PAGE_LIVE

# The rehearsal (run everything, then roll it back) is switched off on the page for now, by decision of 2026-12-03: the page always
# starts a REAL migration, for the Developer too. Set this to True to bring the Mode choice back. The command line is unchanged:
# `python main.py run` is still a rehearsal unless --mode real is given.
REHEARSAL_ENABLED = False


# ----------------------------------------------------------------------------- the table choice (developer)
def selected_tables(ctx) -> set[str]:
    if not ctx.dev:
        return set(ctx.remaining)          # field: whatever is not in the target yet, in dependency order
    ss = st.session_state
    hidden, picked = ss.get("_hidden", set()), ss.get("_picked", {})
    # a table that the schema filter hides has no checkbox this run, so its choice is kept in `_picked`
    return {n for n in ctx.names if (picked.get(n) if n in hidden else ss.get(f"sel_{n}"))}


def _mark(name : str , value : bool) -> None:
    """Tick or untick a table (its checkbox and the copy that survives the schema filter)."""
    st.session_state[f"sel_{name}"] = value
    st.session_state.setdefault("_picked", {})[name] = value


def _select_all(names):
    for n in names:
        _mark(n, True)


def _clear_all(names):
    for n in names:
        _mark(n, False)


def _select_masters(ms, names):
    for n in names:
        _mark(n, "batching" not in ms.tables[n].raw)


def _add_required(ctx):
    for n in with_dependencies(selected_tables(ctx), ctx.ms.tables, ctx.completed):
        _mark(n, True)


def _show_schema(schema : str):
    st.session_state["schema_view"] = schema


def _schemas(ctx) -> dict[str, list[str]]:
    """The target schemas of the mapped tables, each with its tables (the schema a table is loaded into)."""
    out : dict[str, list[str]] = {}
    for n in ctx.names:
        schema = (ctx.ms.tables[n].raw.get("target") or {}).get("schema") or "public"
        out.setdefault(schema, []).append(n)
    return dict(sorted(out.items()))


ALL = "All"
SHORT = {lm.FIRST_LOAD: "Once", lm.WINDOW: "By date window", lm.UPSERT: "Update + add"}


def chosen_methods(ctx) -> dict[str, str]:
    """Developer: the tables ticked with a method other than their default (table -> method). A table that is not ticked
    keeps no choice: unticking puts it back to its default, so an old choice can never ride along by accident."""
    out = {}
    for name in selected_tables(ctx):
        method = st.session_state.get(f"method_{name}")
        if method and method != lm.default_method(ctx.ms.tables[name]):
            out[name] = method
    return out


def _row_counts(ctx, row : dict) -> tuple[str, str]:
    """What the grid shows for one table: the rows in the source and in the target, counted in the databases themselves
    (not the migration history, which is empty before the first run). When the databases could not be counted, the target
    column falls back to the rows loaded according to the history and the source column says it is unknown."""
    counts = (ctx.counts or {}).get(row["name"])
    if counts is None:
        loaded = row["rows_loaded"]
        return "?", ("" if loaded is None else f"{loaded:,}")
    source = "not in source" if counts.get("missing") else ("?" if counts.get("source") is None else f"{counts['source']:,}")
    return source, f"{int(counts.get('target') or 0):,}"


def _dev_chooser(ctx) -> list[str]:
    """Developer: tick the tables. Returns the selection errors."""
    st.markdown("#### Choose the tables")
    schemas = _schemas(ctx)
    ss = st.session_state
    shown = ss.get("schema_view", ALL)
    if shown != ALL and shown not in schemas:
        shown = ss["schema_view"] = ALL
    visible = [n for n in ctx.names if shown == ALL or n in schemas[shown]]

    st.caption("Show the tables of one schema:")
    tabs = st.columns(len(schemas) + 1)
    tabs[0].button(f"All ({len(ctx.names)})", on_click=_show_schema, args=(ALL,), key="schema_all",
                   type="primary" if shown == ALL else "secondary")
    for cell, (schema, names) in zip(tabs[1:], schemas.items()):
        cell.button(f"{schema} ({len(names)})", on_click=_show_schema, args=(schema,), key=f"schema_{schema}",
                    type="primary" if shown == schema else "secondary", help=f"Show only the {len(names)} table(s) of {schema}.")

    scope = "" if shown == ALL else f" in {shown}"
    b1, b2, b3, b4 = st.columns(4)
    b1.button(f"Select all{scope}", on_click=_select_all, args=(visible,), key="select_all")
    b2.button(f"Clear{scope}", on_click=_clear_all, args=(visible,), key="clear_all")
    b3.button("Masters only", on_click=_select_masters, args=(ctx.ms, ctx.names),
              help="Every table except the large history tables (all schemas).")
    b4.button("Add required tables", on_click=_add_required, args=(ctx,),
              help="Also select the tables that your selection depends on and that are not migrated yet.")
    hidden = [n for n in ctx.names if n not in visible]
    for n in visible:                                       # a table that was hidden comes back with the choice it had
        if n in ss.get("_hidden", set()):
            ss[f"sel_{n}"] = ss.get("_picked", {}).get(n, False)
    st.caption(f"Showing {len(visible)} of {len(ctx.names)} tables." + (f" {len([n for n in hidden if ss.get('_picked', {}).get(n, ss.get(f'sel_{n}'))])} ticked table(s) are hidden by this filter." if hidden else ""))

    widths = [0.45, 0.45, 2.7, 1.9, 1.9, 1.2, 1.2, 2.5]            # the mapping page shows source -> target
    with st.container(height=480):                                  # scrolls inside, so the page does not grow
        header = st.columns(widths)
        for cell, label in zip(header, ["", "#", "Table", "Needs", "Status", "In source", "In target", "How it loads"]):
            cell.markdown(f"<span style='font-size:.72rem;letter-spacing:.07em;text-transform:uppercase;"
                          f"font-weight:700;color:#64748b'>{label}</span>", unsafe_allow_html=True)
        for row in (r for r in services.mapping_table_rows(ctx.ms, ctx.status) if r["name"] in visible):
            cells = st.columns(widths)
            cells[0].checkbox(f"select {row['name']}", key=f"sel_{row['name']}", label_visibility="collapsed")
            cells[1].write(row["order"])
            cells[2].markdown(f"**{row['name']}**" + ("  ⏱" if row["windowed"] else ""))      # ⏱ = loaded in windows
            cells[3].caption(", ".join(row["needs"]) or "—")
            cells[4].markdown(view.pill((ctx.status.get(row["name"]) or {}).get("status") or "not_migrated"),
                              unsafe_allow_html=True)
            source_rows, target_rows = _row_counts(ctx, row)
            cells[5].write(source_rows)
            cells[6].write(target_rows)
            allowed = lm.allowed_methods(ctx.ms.tables[row["name"]])
            if len(allowed) > 1 and st.session_state.get(f"sel_{row['name']}"):
                cells[7].selectbox("How it loads", allowed, key=f"method_{row['name']}", label_visibility="collapsed",
                                   format_func=lambda x: SHORT[x], help="\n\n".join(f"{SHORT[m]}: {lm.METHOD_TEXT[m]}" for m in allowed))
            else:
                why = lm.upsert_problem(ctx.ms.tables[row["name"]]) if len(allowed) == 1 and allowed[0] == lm.FIRST_LOAD else None
                cells[7].caption(SHORT[allowed[0]] + ("  ·  tick to choose" if len(allowed) > 1 else ""),
                                 help=f"No update option for this table: {why}." if why else None)

    picked = ss.setdefault("_picked", {})
    for n in visible:                                      # remember what is ticked, for when a filter hides the table
        picked[n] = bool(ss.get(f"sel_{n}"))
    ss["_hidden"] = set(hidden)
    st.caption("In source / In target: the rows in the two databases right now (counted again every few minutes; "
               "\"Check again\" below recounts). A table can load a different number than the source holds: repeated keys are "
               "merged, rows without a master are held back, and some tables are grouped or add rows.")
    selected = selected_tables(ctx)
    errors = validate_selection(selected, ctx.ms.tables, ctx.completed) if selected else []
    errors += lm.validate_choices(ctx.ms, chosen_methods(ctx), selected)
    if not selected:
        st.info("Select at least one table.")
    elif errors:
        st.error("\n\n".join(f"• {e}" for e in errors))
    else:
        st.success(f"{len(selected)} table(s) selected.")
        st.caption("Order: " + " → ".join(plan_run(selected, ctx.ms.load_order)))
    return errors


# ----------------------------------------------------------------------------- what the next run will do
def _plan_panel(ctx) -> None:
    st.markdown(view.tiles(len(ctx.remaining), len(ctx.completed), len(ctx.attention)), unsafe_allow_html=True)
    if ctx.attention:
        st.error("**These tables already hold rows in the target, but there is no completed run to continue "
                 "from, so the migration would refuse them:** " + ", ".join(ctx.attention) +
                 ". Send the support package to the developers: they decide whether to clear a table or "
                 "restore its history.")
    if ctx.cleared:
        st.warning(f"**{len(ctx.cleared)} table(s) are marked as migrated in the history but are empty in the target** "
                   f"(the data was cleared). They will be migrated again.")
    if not ctx.dev:
        if not ctx.remaining:
            st.success("Everything is already migrated. There is nothing to run.")
        elif ctx.skipped:
            st.info(f"**{len(ctx.skipped)} of {len(ctx.names)} tables need nothing and will be skipped** (already in the "
                    f"target, or an empty source): they are never loaded twice. **{len(ctx.remaining)} table(s) will "
                    f"run now**, in order. A large table that stopped part-way continues from its first unfinished window.")
        else:
            st.caption("All tables are migrated, in the right order. The data is kept in the target database.")

    if ctx.counts is None:
        if ctx.counts_error and "offline" not in ctx.counts_error:
            st.caption(f"{ctx.counts_error} Using the migration history instead.")
    else:
        with st.expander(f"Check of both databases ({len(ctx.names)} tables): {len(ctx.remaining)} to run, "
                         f"{len(ctx.completed)} skipped" + (f", {len(ctx.attention)} need a developer" if ctx.attention else "")):
            st.dataframe(pd.DataFrame([{
                "Table": n, "Source rows": ctx.counts[n].get("source"), "Target rows": ctx.counts[n].get("target"),
                "History": (ctx.status.get(n) or {}).get("status") or "—", "Next run": ctx.plan[n]["action"],
                "Why": ctx.plan[n]["reason"]} for n in ctx.names]), hide_index=True, height=300)
            st.button("Check again", on_click=context.count_again, key="check_again",
                      help="Count the rows in both databases again.")
    if not ctx.dev and ctx.skipped:
        with st.expander(f"Skipped ({len(ctx.skipped)})"):
            st.dataframe(pd.DataFrame([{"Table": n, "Why": ctx.plan[n]["reason"],
                                        "Rows in the target": ctx.skipped[n]["rows_loaded"]} for n in ctx.skipped]),
                         hide_index=True)
    if not ctx.dev and ctx.remaining and ctx.skipped:
        with st.expander(f"Will run now ({len(ctx.remaining)})"):
            st.dataframe(pd.DataFrame([{"Table": n, "Last status": services.status_label(ctx.status.get(n))}
                                       for n in ctx.remaining]), hide_index=True)


# ----------------------------------------------------------------------------- the Start card
def _start_card(ctx, selected: set[str], errors: list[str]) -> None:
    ss = st.session_state
    ms, names, info = ctx.ms, ctx.names, ctx.info
    methods = chosen_methods(ctx) if ctx.dev else {}
    with st.container(border=True):
        st.markdown('<span id="start-card"></span>', unsafe_allow_html=True)        # lets the page keep this card in view
        st.markdown("#### Start")
        acknowledged = True
        if methods:                                                                 # a table is changed in place: say so, and ask
            st.markdown("**This run changes tables that are already loaded**")
            for name, method in sorted(methods.items()):
                st.markdown(f"- **{name}**: {lm.METHOD_TEXT[method].lower()}  \n  <small>{lm.METHOD_WARNING[method]}</small>",
                            unsafe_allow_html=True)
            sig = "|".join(f"{n}={m}" for n, m in sorted(methods.items()))        # a new choice asks again
            acknowledged = st.checkbox("I have checked this and want it", key=f"ack_{abs(hash(sig))}")
        if ctx.dev and REHEARSAL_ENABLED:
            mode_label = st.radio("Mode", ["Rehearsal (keeps nothing)", "Real migration"], key="mode", horizontal=True)
            real = mode_label.startswith("Real")
        else:
            real = True                    # no rehearsal on the page for now: it is always the real migration

        start_dt = end_dt = None
        range_problem = None
        days = max_windows = None
        resume = True
        history_tables = [n for n in names if n in selected and "batching" in ms.tables[n].raw]
        if history_tables:
            low_day, high_day = (context.source_range(ss.get("conn_sig")) if "autodata" in selected else (None, None))
            limit = st.checkbox("Limit the date range", key="limit_range",
                                help="Off = every day that has data in the source. It applies to every table "
                                     f"with history: {', '.join(history_tables)}.")
            if limit:
                start_day = st.date_input("From", value=low_day or date.today(), key="from_day")
                end_day = st.date_input("To", value=high_day or date.today(), key="to_day")
                if low_day and high_day:
                    st.caption(f"The source holds autodata from **{low_day}** to **{high_day}**. From and To are "
                               "logical days: From starts at the first shift, To ends with the last shift of that day.")
                start_dt = datetime.combine(start_day, datetime.min.time())
                end_dt = datetime.combine(end_day, datetime.min.time())
                if end_day < start_day:
                    range_problem = "The 'To' day is before the 'From' day."
                elif not services.range_has_data(start_day, end_day, low_day, high_day):
                    range_problem = f"The source has no autodata between {start_day} and {end_day}."
            if ctx.dev:
                with st.expander("Window options (developer)"):
                    days = int(st.number_input("Days per window (0 = logical months)", min_value=0, max_value=365,
                                               value=0, key="days",
                                               help="0: one batch per logical month, cut at the logical-day start "
                                                    "(recommended). A number: fixed windows of that many days."))
                    # One key per mode: a widget keeps its value under its key, so a single key made a real migration
                    # inherit the rehearsal's 2 after the Mode switch, and it loaded only the first 2 windows.
                    max_windows = int(st.number_input("Only the first N windows (0 = all)", min_value=0, max_value=5000,
                                                      value=0 if real else 2,
                                                      key="max_windows_real" if real else "max_windows"))
                    if real and max_windows:
                        st.warning(f"This real migration will load only the first {max_windows} window(s) of the large "
                                   "tables. Set it to 0 to migrate everything.")
                    resume = st.checkbox("Resume (skip finished windows)", value=True, key="resume", disabled=not real)
            else:
                max_windows = 0            # every window

        typed = ""
        if real:
            st.warning(f"A real migration changes the database **{info.get('target_database', '?')}**.")
            typed = st.text_input("Type the target database name to confirm", key="confirm_target")

        blockers = []
        if ctx.attention and not ctx.dev:
            blockers.append(f"{len(ctx.attention)} table(s) need a developer first (see the left).")
        if not selected:
            blockers.append("Select at least one table." if ctx.dev else "Everything is already migrated: nothing to run.")
        elif errors:
            blockers.append("Fix the selection errors on the left.")
        if range_problem:
            blockers.append(range_problem)
        if methods and not acknowledged:
            blockers.append("Tick 'I have checked this and want it' for the tables above.")
        if real and typed != info.get("target_database", None):
            blockers.append("Type the exact target database name.")
        if real and ctx.status_error:
            blockers.append("A real run needs the migration tracking schema.")
        if services.running_runs():
            blockers.append("A migration is already running.")
        process = ss.get("proc")
        if (process is not None and process.poll() is None) or ctx.active:
            blockers.append("A run started from this page is still going.")

        st.markdown(f"{view.mode_badge('real' if real else 'rehearsal')} &nbsp; **{len(selected)}** table(s)",
                    unsafe_allow_html=True)
        label = "Start migration" if real else "Start rehearsal"
        if st.button(label, type="primary", disabled=bool(blockers), key="start", width="stretch"):
            tables = None if selected == set(names) else plan_run(selected, ms.load_order)
            progress_path = services.new_progress_path()
            command = services.build_run_command(tables, "real" if real else "rehearsal", typed if real else None,
                                                 start_dt, end_dt, days, max_windows, resume,
                                                 progress_file=progress_path, methods=methods)
            process, out_path = services.launch_run(command, ss.conn_settings)
            ss.update(run_options={"mode": "real" if real else "rehearsal", "tables": tables,
                                   "start": start_dt, "end": end_dt, "days": days, "max_windows": max_windows,
                                   "resume": resume, "methods": methods, "continue": not ctx.dev, "skipped": {} if ctx.dev else ctx.skipped},
                      package=None, package_key=None, proc=process, launch_out=out_path,
                      progress_path=str(progress_path), run_mode="real" if real else "rehearsal", was_active=True,
                      started_ts=datetime.now().timestamp())
            ss._goto_main = PAGE_LIVE                      # the next screen: the progress
            st.toast("Started.", icon="🚀")
            st.rerun()
        for reason in blockers:
            st.caption("• " + reason)
        if not ctx.dev:
            st.caption("A real migration keeps the data, so it needs testing and your normal change-control "
                       "approval first.")


# ----------------------------------------------------------------------------- the page
def render(ctx) -> None:
    ss = st.session_state
    if (ss.get("conn_result") or {}).get("tracking") is False:
        st.warning("The target has no 'migration' schema yet. Ask your DBA to create it from "
                   "sql/migration_schema.sql before a real run.")
    if ctx.active:
        st.info("A migration is running. Watch it in **📡 Live progress**.")
    left, right = st.columns([7, 3] if ctx.dev else [3, 2], gap="large")
    errors: list[str] = []
    with left:
        if ctx.dev:
            errors = _dev_chooser(ctx)
        _plan_panel(ctx)
    with right:
        _start_card(ctx, selected_tables(ctx), errors)
