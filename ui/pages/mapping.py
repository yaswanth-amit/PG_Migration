"""Developer page: Schema Mapping.

It pulls the tables and columns of BOTH databases and shows, against the reviewed mappings:
  Overview            how complete every mapped table is (columns mapped / left out / open, type problems, blockers)
  Table columns       one table: where every target column gets its value, whether the data type fits, the
                      columns nobody maps, and the developer's choices that fill the gaps; a rehearsal of that table
  Tables not mapped   source tables nobody reads, target tables nobody fills, a suggested partner for each, and a
                      starter YAML draft for a pair

A cross-database mapping cannot be inferred from the DDL (names, types and meaning differ), so nothing here maps by itself:
the page shows the gaps and checks, and a developer decides. A reviewed mapping is never changed; choices go to
config/overrides and only fill gaps.
"""
import json
from datetime import datetime

import pandas as pd
import streamlit as st

from pipeline import mapping_overrides as mo
from pipeline.planner import plan_run, with_dependencies
from ui import context, draft_rules, schema_view as sv, services
from ui.pages import PAGE_LIVE

TONE = {sv.HEALTH_OK: "ok", sv.HEALTH_WARN: "warn", sv.HEALTH_BAD: "bad"}


# ----------------------------------------------------------------------------- pulling the schemas (cached)

@st.cache_data(ttl=600, show_spinner="Reading the tables and columns of the source ...")
def _source_catalog(signature, token):
    """signature / token only make the cache follow the connection and the Pull button."""
    return services.fetch_source_catalog()


@st.cache_data(ttl=600, show_spinner="Reading the tables and columns of the target ...")
def _target_catalog(signature, token):
    return services.fetch_target_catalog()


def _playbook(ms, signature=None):
    """What the reviewed mappings teach (lookups, renames). Cheap, so it is built each time and never cached: a cached copy
    would go stale when the code or a mapping changes while the page is open."""
    return draft_rules.learn(ms)


@st.cache_data(ttl=600, show_spinner=False)
def _pair_keys(source_schema, source_table, target_schema, target_table, token):
    return services.fetch_pair_keys(source_schema, source_table, target_schema, target_table)


@st.cache_data(ttl=600, show_spinner="Reading the columns of the mapped target tables ...")
def _target_schemas(signature, token):
    return services.fetch_target_schemas(context.get_mappings())


def _pull_bar(ctx) -> tuple[dict | None, dict | None, dict | None, list[str]]:
    ss = st.session_state
    left, right = st.columns([5, 2], vertical_alignment="center")
    with left:
        info = ctx.info
        st.markdown(sv.flow(info.get("source", "unknown"), info.get("target", "unknown")), unsafe_allow_html=True)
    with right:
        if st.button("🔄 Pull both schemas again", key="schema_pull", width="stretch",
                     help="Reads the tables and columns of the source and the target again (read-only)."):
            ss.schema_token = ss.get("schema_token", 0) + 1
    sig, token = ss.get("conn_sig"), ss.get("schema_token", 0)
    src, src_error = _source_catalog(sig, token)
    tgt, tgt_error = _target_catalog(sig, token)
    schemas, schema_error = _target_schemas(sig, token)
    return src, tgt, schemas, [e for e in (src_error, tgt_error, schema_error) if e]


# ----------------------------------------------------------------------------- tab 1: overview

def _overview(ctx, src_cat, tgt_cat, tgt_schemas, errors) -> None:
    reviewed = context.get_reviewed().tables
    if src_cat is None or tgt_schemas is None:
        st.markdown(sv.note("The schemas could not be pulled: " + " ".join(dict.fromkeys(errors)), "bad"), unsafe_allow_html=True)
        st.caption("This page needs both databases. Connect again, or use 🔄 above once they answer.")
        return

    overrides = {n: mo.load_override(n) for n in reviewed}
    rows = sv.coverage_rows(reviewed, src_cat, tgt_schemas, overrides)
    unmapped_src = sv.unmapped_source_tables(ctx.ms, src_cat, tgt_cat)
    health = {h: sum(1 for r in rows if r["health"] == h) for h in (sv.HEALTH_OK, sv.HEALTH_WARN, sv.HEALTH_BAD)}
    pair_issues = sum(r["cast"] + r["bad"] for r in rows)
    st.markdown(sv.tiles([
        ("Mapped tables", len(rows), "", f"of {len(src_cat)} tables in the source"),
        ("Ready", health[sv.HEALTH_OK], "ok", "every column decided, every type fits"),
        ("Check", health[sv.HEALTH_WARN], "warn" if health[sv.HEALTH_WARN] else "", "conversions or undecided columns"),
        ("Fix", health[sv.HEALTH_BAD], "bad" if health[sv.HEALTH_BAD] else "ok", "a type does not fit, or a value is missing"),
        ("Column pairs to look at", pair_issues, "warn" if pair_issues else "ok", "conversions and misfits"),
        ("Source tables not mapped", len(unmapped_src), "", "see the third tab"),
    ]), unsafe_allow_html=True)

    c1, c2 = st.columns([3, 2])
    with c1:
        text = st.text_input("Find a table", key="ov_filter", placeholder="type part of a table name")
    with c2:
        shown = st.multiselect("Show", [sv.HEALTH_TEXT[h] for h in (sv.HEALTH_BAD, sv.HEALTH_WARN, sv.HEALTH_OK)],
                               default=[sv.HEALTH_TEXT[h] for h in (sv.HEALTH_BAD, sv.HEALTH_WARN, sv.HEALTH_OK)], key="ov_show")
    frame = pd.DataFrame([{
        "health": sv.HEALTH_TEXT[r["health"]], "table": r["table"], "source": r["source"], "target": r["target"],
        "decided": 1.0 if not r["src_total"] else (r["src_total"] - r["src_open"]) / r["src_total"],
        "source columns": r["src_total"], "mapped": r["src_mapped"], "left out": r["src_left"], "not decided": r["src_open"],
        "target columns": r["tgt_total"], "no value yet": r["tgt_open"],
        "✅": r["ok"] + r["by_rule"], "⚠️": r["cast"], "⛔": r["bad"], "notes": r["note"]} for r in rows])
    frame = frame[frame["health"].isin(shown)]
    if text:
        frame = frame[frame["table"].str.contains(text.strip(), case=False, regex=False)]
    st.dataframe(frame, hide_index=True, width="stretch", height=min(720, 60 + 36 * max(len(frame), 1)), column_config={
        "decided": st.column_config.ProgressColumn("decided", help="Source columns that are mapped or confirmed as not migrated",
                                                   min_value=0, max_value=1, format="percent"),
        "notes": st.column_config.TextColumn("notes", width="large")})
    st.download_button("⬇️ Download this overview (CSV)", frame.to_csv(index=False).encode("utf-8"),
                       file_name=f"schema_overview_{datetime.now():%Y%m%d_%H%M}.csv", mime="text/csv")
    st.caption("✅ fits or comes from a rule   ⚠️ converted on load (values that do not fit are listed as exceptions)   "
               "⛔ does not fit or has no value. Names and types only: no row values are read.")


# ----------------------------------------------------------------------------- tab 2: one table

def _pairs_frame(pairs : list[dict], only_attention : bool) -> pd.DataFrame:
    rows = [r for r in pairs if not only_attention or r["verdict"] in (sv.CAST, sv.BAD)]
    return pd.DataFrame([{"": sv.ICON[r["verdict"]], "target column": r["target"], "target type": r["target_type"],
                          "←": "←", "source column": r["source"], "source type": r["source_type"],
                          "value comes from": ("★ " if r["chosen"] else "") + r["how"], "check": r["message"]}
                         for r in rows])


def _rehearse(ctx, choice : str) -> None:
    """Start a rehearsal of this one table (and the tables it needs that are not migrated yet). Nothing is kept."""
    ss = st.session_state
    ms = ctx.ms
    windowed = "batching" in ms.tables[choice].raw
    selected = with_dependencies({choice}, ms.tables, ctx.completed)
    tables = plan_run(selected, ms.load_order)
    blockers = []
    if services.running_runs() or ctx.active:
        blockers.append("A migration is running.")
    if choice in ctx.completed and not windowed:
        blockers.append("This table is already migrated. A rehearsal of a table that holds rows is refused (the target must be empty).")
    st.markdown("##### 🧪 Try this table")
    st.caption("A rehearsal loads the table in a transaction that is rolled back, with your saved choices applied. "
               "It shows how many rows would load and how many would be listed as exceptions. Nothing is kept."
               + (" Only the first window is read." if windowed else ""))
    if len(tables) > 1:
        st.caption("It also rehearses the tables it needs that are not migrated yet: " + ", ".join(t for t in tables if t != choice))
    if st.button("Rehearse this table", key=f"rehearse_{choice}", disabled=bool(blockers), type="primary"):
        progress_path = services.new_progress_path()
        command = services.build_run_command(tables, "rehearsal", None, None, None, None, 1 if windowed else None, True,
                                             progress_file=progress_path)
        process, out_path = services.launch_run(command, ss.conn_settings)
        ss.update(run_options={"mode": "rehearsal", "tables": tables, "start": None, "end": None, "days": None,
                               "max_windows": 1 if windowed else None, "resume": True, "continue": False, "skipped": {}},
                  package=None, package_key=None, proc=process, launch_out=out_path, progress_path=str(progress_path),
                  run_mode="rehearsal", was_active=True, started_ts=datetime.now().timestamp())
        ss._goto_main = PAGE_LIVE
        st.toast("Rehearsal started.", icon="🧪")
        st.rerun()
    for reason in blockers:
        st.caption("• " + reason)


def _choices(choice, reviewed, src_cols, tgt_cols, saved, src_rows, tgt_rows) -> None:
    get_mappings, get_reviewed = context.get_mappings, context.get_reviewed
    open_src = [r for r in src_rows if r["status"] == mo.UNDECIDED]
    open_tgt = [r for r in tgt_rows if r["status"] in ("no value yet", "database default")]
    src_by_name = {r["name"]: r for r in src_cols}
    draft = {"columns": list(saved.get("columns", [])), "leave_unmapped": list(saved.get("leave_unmapped", []))}
    tgt_names = [r["name"] for r in open_tgt]

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**A source column with no target**")
        if not open_src:
            st.caption("No undecided source columns.")
        else:
            pick = st.selectbox("Source column", [r["name"] for r in open_src], key=f"s_{choice}")
            what = st.radio("What to do", ["Map to a target column", "Leave it unmapped"], key=f"sw_{choice}")
            if what.startswith("Map"):
                target = st.selectbox("Target column", tgt_names, key=f"st_{choice}")
                if target:
                    verdict, rule, msg = mo.compatibility(src_by_name[pick]["type"], tgt_cols[target].pg_type)
                    st.caption(f"{sv.ICON[{'ok': sv.OK, 'cast': sv.CAST}.get(verdict, sv.BAD)]} "
                               f"{src_by_name[pick]['type_text']} → {tgt_cols[target].pg_type}" + (f": {msg}" if msg else ""))
                if target and st.button("Add this mapping", key=f"sa_{choice}"):
                    verdict, rule, msg = mo.compatibility(src_by_name[pick]["type"], tgt_cols[target].pg_type)
                    choice_row = {"dst": target, "src": pick, "rule": rule or "copy"}
                    if rule == "cast":
                        choice_row["to"] = tgt_cols[target].pg_type
                    draft["columns"].append(choice_row)
                    problems = mo.validate_override(reviewed, draft, src_cols, tgt_cols)
                    if problems:
                        st.error("\n\n".join(problems))
                    else:
                        mo.save_override(choice, draft, "ui"); get_mappings.clear(); get_reviewed.clear()
                        st.success(msg or "Saved."); st.rerun()
            elif st.button("Leave it unmapped", key=f"sl_{choice}"):
                draft["leave_unmapped"].append(pick)
                mo.save_override(choice, draft, "ui"); get_mappings.clear(); get_reviewed.clear(); st.rerun()
    with c2:
        st.markdown("**A target column with no value**")
        if not tgt_names:
            st.caption("No open target columns.")
        else:
            target = st.selectbox("Target column", tgt_names, key=f"t_{choice}")
            kind = st.selectbox("Fill it with", ["Load time", "Constant", "NULL", "Database default",
                                                 "A source column"], key=f"tk_{choice}")
            new = {"dst": target}
            if kind == "Load time":
                new["rule"] = "load_time"
            elif kind == "NULL":
                new["rule"] = "set_null"
            elif kind == "Database default":
                new["rule"] = "omit"
            elif kind == "Constant":
                new["rule"] = "constant"
                new["value"] = st.text_input("Value", key=f"tv_{choice}")
            else:
                options = [r["name"] for r in open_src]
                source = st.selectbox("Source column", options, key=f"ts_{choice}") if options else None
                if source:
                    verdict, rule, _ = mo.compatibility(src_by_name[source]["type"], tgt_cols[target].pg_type)
                    new.update({"rule": rule or "copy", "src": source})
                    if rule == "cast":
                        new["to"] = tgt_cols[target].pg_type
            if st.button("Add this value", key=f"ta_{choice}") and "rule" in new:
                draft["columns"].append(new)
                problems = mo.validate_override(reviewed, draft, src_cols, tgt_cols)
                if problems:
                    st.error("\n\n".join(problems))
                else:
                    mo.save_override(choice, draft, "ui"); get_mappings.clear(); get_reviewed.clear(); st.rerun()

    if saved.get("columns") or saved.get("leave_unmapped"):
        st.markdown("**Saved choices for this table**")
        items = [f"{c['dst']} ← {mo.describe_rule(c)}" for c in saved.get("columns", [])]
        items += [f"{n}: left unmapped" for n in saved.get("leave_unmapped", [])]
        for item in items:
            st.markdown(f"- {item}")
        snippet = "\n".join("  - " + json.dumps({k: v for k, v in c.items()}, default=str).replace('"', "")
                            for c in saved.get("columns", []))
        override_file = mo.override_path(choice)
        if override_file.exists():
            st.download_button("⬇️ Download these choices (YAML)", override_file.read_bytes(),
                               file_name=f"{choice}_choices.yaml", mime="text/yaml", key=f"dl_{choice}")
        if snippet:
            with st.expander("Rows to add to the reviewed mapping file (after review)"):
                st.code(f"columns:\n{snippet}", language="yaml")
        if st.button("Reset my choices for this table", key=f"reset_{choice}"):
            mo.save_override(choice, {}, "ui"); get_mappings.clear(); get_reviewed.clear(); st.rerun()


def _table(ctx, src_cat, tgt_schemas) -> None:
    ms, names = ctx.ms, ctx.names
    choice = st.selectbox("Table", names, key="mapping_choice")
    m = ms.tables[choice]
    st.markdown(f"`{(m.raw.get('source') or {}).get('schema', 'dbo')}.{m.src_table}`  →  "
                f"`{(m.raw.get('target') or {}).get('schema', '')}.{m.tgt_table}`")
    st.caption("Needs: " + (", ".join(sorted(set(m.depends_on))) or "nothing"))

    reviewed = context.get_reviewed().tables[choice]            # the reviewed mapping, without user choices
    saved = mo.load_override(choice)
    entry = (src_cat or {}).get(f"{(m.raw.get('source') or {}).get('schema', 'dbo')}.{m.src_table}".lower())
    if entry is not None and tgt_schemas and tgt_schemas.get(choice):
        src_cols, src_err, tgt_cols, tgt_err = entry["columns"], None, tgt_schemas[choice], None
    else:
        src_cols, src_err = services.fetch_source_columns(reviewed)
        tgt_cols, tgt_err = services.fetch_target_columns(reviewed)

    st.markdown("##### Reviewed mapping (cannot be changed here)")
    st.dataframe(pd.DataFrame([{"target column": c.dst, "source column": c.src or "", "rule": c.rule,
                                "details": json.dumps(c.params, default=str) if c.params else ""} for c in reviewed.columns]),
                 hide_index=True, width="stretch")

    if src_err or tgt_err:
        st.info((src_err or "") + " " + (tgt_err or "") + " Column types and your choices need both databases.")
    else:
        s = sv.summarize(reviewed, src_cols, tgt_cols, saved)
        st.markdown(sv.tiles([
            ("Health", sv.HEALTH_TEXT[s["health"]].split(" ", 1)[1], TONE[s["health"]], ""),
            ("Source columns", s["src_total"], "", f"{s['src_mapped']} mapped · {s['src_left']} left out"),
            ("Not decided", s["src_open"], "warn" if s["src_open"] else "ok", "source columns nobody maps"),
            ("Target columns", s["tgt_total"], "", f"{s['tgt_open']} with no value yet"),
            ("Types", f"{s['ok'] + s['by_rule']} ✅  {s['cast']} ⚠️  {s['bad']} ⛔", "bad" if s["bad"] else ("warn" if s["cast"] else "ok"), ""),
        ]), unsafe_allow_html=True)
        if s["blockers"]:
            st.markdown(sv.note("NOT NULL target columns with no value (every row would go to the exceptions report): "
                                + ", ".join(s["blockers"]), "bad"), unsafe_allow_html=True)
        elif s["health"] == sv.HEALTH_OK:
            st.markdown(sv.note("Every column is decided and every data type fits.", "ok"), unsafe_allow_html=True)

        st.markdown("##### Column map and data-type check")
        only = st.toggle("Show only columns that need attention (⚠️ ⛔)", key=f"only_{choice}")
        st.dataframe(_pairs_frame(s["pairs"], only), hide_index=True, width="stretch",
                     height=min(640, 60 + 36 * max(len(s["pairs"]), 1)))
        st.caption("★ = your saved choice.  ✅ fits  ➖ comes from a rule (lookup, constant, ...)  "
                   "⚠️ converted on load, values that do not fit are listed  ⛔ does not fit or the column is missing.")

        with st.expander("Both column lists: what is mapped, left out or still open", expanded=bool(s["src_open"] or s["tgt_open"])):
            a, b = st.columns(2)
            with a:
                st.markdown("**SQL Server columns**")
                st.dataframe(pd.DataFrame([{"column": r["name"], "type": r["type_text"],
                                            "null": "NULL" if r["nullable"] else "NOT NULL",
                                            "status": r["status"], "note": r["note"]} for r in s["src_rows"]]),
                             hide_index=True, width="stretch")
            with b:
                st.markdown("**PostgreSQL columns**")
                st.dataframe(pd.DataFrame([{"column": r["name"], "type": r["pg_type"],
                                            "null": "NULL" if r["nullable"] else "NOT NULL", "default": r["default"],
                                            "status": r["status"], "value comes from": r["how"]} for r in s["tgt_rows"]]),
                             hide_index=True, width="stretch")

        with st.expander("Fill the gaps (your choices only fill gaps; a reviewed mapping never changes)",
                         expanded=bool(s["src_open"] or s["tgt_open"] or saved)):
            _choices(choice, reviewed, src_cols, tgt_cols, saved, s["src_rows"], s["tgt_rows"])
        _rehearse(ctx, choice)

    if m.default:
        st.markdown("**Filled by the database (not written by the migration)**")
        st.json({k: str(v) for k, v in m.default.items()})
    if m.unmapped_src:
        st.markdown("**Source columns that are not migrated**")
        st.write(", ".join(str(c) for c in m.unmapped_src))
    decisions = m.raw.get("decisions") or []
    if decisions:
        st.markdown("**Decisions recorded for this table**")
        for item in decisions:
            st.markdown(f"- {item}")


# ----------------------------------------------------------------------------- tab 3: tables nobody maps

def _not_mapped(ctx, src_cat, tgt_cat, errors) -> None:
    if src_cat is None or tgt_cat is None:
        st.markdown(sv.note("The schemas could not be pulled: " + " ".join(dict.fromkeys(errors)), "bad"), unsafe_allow_html=True)
        return
    st.markdown("A table that no reviewed mapping reads or fills is **not migrated**. Mapping a new table is a reviewed change "
                "(keys, lookups, decisions, tests), so this tab does not do it for you: it shows the candidates and gives a "
                "starter YAML for a developer to complete.")
    unmapped_src = sv.unmapped_source_tables(ctx.ms, src_cat, tgt_cat)
    mapped_schemas = {(m.raw.get("target") or {}).get("schema", "").lower() for m in ctx.ms.tables.values()}
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown(f"##### Source tables nobody reads ({len(unmapped_src)})")
        hide_empty = st.checkbox("Hide empty tables", value=True, key="nm_hide_empty")
        frame = pd.DataFrame([r for r in unmapped_src if r["rows"] or not hide_empty])
        if frame.empty:
            st.caption("None.")
        else:
            st.dataframe(frame, hide_index=True, width="stretch", height=380,
                         column_config={"rows": st.column_config.NumberColumn("rows (approx.)", format="%d")})
    with right:
        all_schemas = st.checkbox("Include every schema", value=False, key="nm_all_schemas",
                                  help="Off: only the schemas the mappings write to.")
        unmapped_tgt = sv.unmapped_target_tables(ctx.ms, tgt_cat, None if all_schemas else mapped_schemas)
        st.markdown(f"##### Target tables nobody fills ({len(unmapped_tgt)})")
        if unmapped_tgt:
            st.dataframe(pd.DataFrame(unmapped_tgt), hide_index=True, width="stretch", height=380)
        else:
            st.caption("None.")
        st.caption("Many of these are filled by the live system (calculations, logs, staging) and are not meant to be migrated.")

    st.markdown("##### Starter mapping for a pair")
    st.caption("The draft follows how the reviewed mappings are written: columns are paired by name or by a rename those mappings use, "
               "ids they resolve through a lookup become lookups (with depends_on), conversions use the target type, NULL in a NOT NULL "
               "column gets the team's fallback, audit columns follow the conventions, and the keys come from both databases. "
               "It is a draft for review: the migration does not read it.")
    sources = [r["source"] for r in unmapped_src]
    targets = sorted(tgt_cat)
    if not sources:
        st.caption("Every source table is already read by a mapping.")
        return
    a, b = st.columns(2)
    with a:
        pick_src = st.selectbox("Source table", sources, key="starter_src")
    src_entry = next(e for k, e in src_cat.items() if f"{e['schema']}.{e['name']}" == pick_src)
    guess, why = sv.suggest_target(src_entry["name"], targets)
    with b:
        pick_tgt = st.selectbox("Target table", targets, index=targets.index(guess) if guess else 0, key=f"starter_tgt_{pick_src}",
                                help=("Suggested: " + guess + f" ({why})") if guess else "No table with a similar name.")
    tgt_entry = tgt_cat[pick_tgt]
    book = _playbook(ctx.ms, tuple(sorted(ctx.ms.tables)))
    keys = _pair_keys(src_entry["schema"], src_entry["name"], tgt_entry["schema"], tgt_entry["name"], st.session_state.get("schema_token", 0))
    out = sv.starter(src_entry, tgt_entry, (ctx.info or {}).get("source_database", ""), playbook=book, keys=keys)
    base = out["rows"]
    source_names = [c["name"] for c in src_entry["columns"]]

    st.markdown("##### Change a column or its rule")
    st.caption("Every target column is a row. Pick a different **source column** or **rule**, or set a row to (unmapped); the YAML below "
               "is written again from your choices. " + draft_rules.DETAILS_HELP + ".")
    ss = st.session_state
    key = f"starter_edit_{pick_src}_{pick_tgt}_{ss.get('starter_reset', 0)}"
    frame = pd.DataFrame([{"target column": r["target"], "target type": r["target_type"], "source column": r["source"],
                           "rule": r["rule"], "details": r["details"]} for r in base])
    edited = st.data_editor(frame, key=key, hide_index=True, width="stretch", num_rows="fixed",
                            disabled=["target column", "target type"], height=min(560, 60 + 36 * max(len(frame), 1)),
                            column_config={
                                "source column": st.column_config.SelectboxColumn("source column", options=[""] + source_names,
                                                                                  help="Which source column fills this target column."),
                                "rule": st.column_config.SelectboxColumn("rule", options=draft_rules.RULE_CHOICES, required=True,
                                                                         help="What to do with the value. See the Help tab."),
                                "details": st.column_config.TextColumn("details", help=draft_rules.DETAILS_HELP)})
    rows = sv.edit_rows(src_entry, tgt_entry, base, [
        {"target": r["target column"], "source": r["source column"], "rule": r["rule"], "details": r["details"]}
        for r in edited.fillna("").to_dict("records")], book)
    changed = sum(1 for a, b in zip(base, rows) if a is not b)
    if st.button("↩️ Back to the suggested draft", key="starter_reset_btn", disabled=not changed):
        ss.starter_reset = ss.get("starter_reset", 0) + 1
        st.rerun()

    written = [r for r in rows if r["text"]]
    used = {r["source"] for r in written if r["source"]}
    problems = [r for r in rows if r["verdict"] == sv.BAD and r["rule"] != draft_rules.UNMAPPED]
    st.markdown(sv.tiles([
        ("Mapped columns", len(written), "ok" if written else "warn", f"{changed} changed by you" if changed else "as suggested"),
        ("Does not fit", len(problems), "bad" if problems else "ok", "pick another source or rule"),
        ("Source columns left", len(source_names) - len(used), "warn" if len(used) < len(source_names) else "ok", "unmapped: skipped"),
        ("Target columns left", len(rows) - len(written), "warn" if len(written) < len(rows) else "ok", "unmapped: skipped"),
    ]), unsafe_allow_html=True)
    for r in problems:
        st.markdown(sv.note(f"{r['target']}: {r['message']}", "bad"), unsafe_allow_html=True)
    known = set(ctx.ms.tables) | {e["name"] for e in tgt_cat.values()}
    findings = sv.validate_rows(src_entry, tgt_entry, rows, keys, known)
    errors = [f for f in findings if f["level"] == "bad"]
    warns = [f for f in findings if f["level"] == "warn"]
    st.markdown("##### Validation of this draft")
    if errors:
        st.markdown(sv.note(f"{len(errors)} problem(s) to fix before this draft is usable.", "bad"), unsafe_allow_html=True)
    elif warns:
        st.markdown(sv.note(f"No errors. {len(warns)} point(s) to look at.", ""), unsafe_allow_html=True)
    else:
        st.markdown(sv.note("Every mapped column is valid: types fit, required columns have a value, keys are filled.", "ok"), unsafe_allow_html=True)
    if findings:
        st.dataframe(pd.DataFrame([{"": "⛔" if f["level"] == "bad" else "⚠️", "target": f["target"], "source": f["source"],
                                    "check": f["check"], "what is wrong": f["message"]} for f in findings]),
                     hide_index=True, width="stretch", height=min(420, 60 + 36 * len(findings)),
                     column_config={"what is wrong": st.column_config.TextColumn(width="large")})
    checks = [r for r in rows if r["rule"] != draft_rules.UNMAPPED]
    if checks:
        with st.expander("Check of every mapped column", expanded=False):
            st.dataframe(pd.DataFrame([{"": sv.ICON.get(r["verdict"], "➖"), "target": r["target"], "source": r["source"], "rule": r["rule"],
                                        "paired by": r.get("how", ""), "check": r["message"]} for r in checks]),
                         hide_index=True, width="stretch")
    yaml_text = sv.yaml_from_rows(src_entry, tgt_entry, rows, (ctx.info or {}).get("source_database", ""), keys, out["type_mismatch"])
    with st.expander("Starter YAML (draft)", expanded=True):
        st.code(yaml_text, language="yaml")
    st.download_button("⬇️ Download the starter YAML", yaml_text.encode("utf-8"), disabled=bool(errors),
                       file_name=f"starter_{src_entry['name']}.yaml", mime="text/yaml", key="starter_dl",
                       help="Fix the ⛔ problems first." if errors else None)
    if errors:
        st.caption("The download is switched off while the validation shows ⛔ problems.")


# ----------------------------------------------------------------------------- tab 4: help

def _help(ctx) -> None:
    st.markdown("### How to read this page")
    st.markdown(
        "- **Overview** shows every mapped table: how many columns are mapped, left out or still open, and whether the data types fit.\n"
        "- **Table columns** shows one table: where each target column gets its value, the data-type check, your saved choices and a rehearsal.\n"
        "- **Tables not mapped** lists tables nobody reads or fills and drafts a starter YAML for a pair you pick.\n\n"
        "Nothing here changes a database or a reviewed mapping. It only reads names and types.")
    st.markdown("##### Marks in the type check")
    st.markdown("✅ the type fits &nbsp;·&nbsp; ➖ the value comes from a rule (lookup, constant ...) &nbsp;·&nbsp; "
                "⚠️ converted on load, values that do not fit are listed as exceptions &nbsp;·&nbsp; ⛔ does not fit, or the column is missing &nbsp;·&nbsp; "
                "★ your saved choice", unsafe_allow_html=True)
    st.markdown("### The starter YAML draft: what each rule does")
    st.caption("The draft is built from your reviewed mappings, so it looks like a file written by the team. It is a draft for review: "
               "the migration does not read it. When no rule fits, the column is left unmapped and the migration skips it.")
    st.dataframe(pd.DataFrame([{"rule": r, "when it is used": w, "example": e} for r, w, e in draft_rules.DRAFT_RULES]),
                 hide_index=True, width="stretch", column_config={
                     "rule": st.column_config.TextColumn(width="small"), "when it is used": st.column_config.TextColumn(width="large"),
                     "example": st.column_config.TextColumn(width="large")})
    st.markdown("##### Changing the draft")
    st.markdown("In **Tables not mapped**, every target column of the draft is a row of an editor. Choose another **source column** or **rule**, "
                "fill **details** where the rule needs one (cast type, coalesce fallback, constant value, lookup as `table.match_column`), or set the "
                "rule to `(unmapped)`. The YAML is written again from your choices, and each change is checked (⛔ when the type does not fit "
                "or a source column is missing). *Back to the suggested draft* undoes all your changes.")
    st.markdown("##### Validation of the draft")
    st.markdown("After every change the whole draft is checked. ⛔ **problems** (the download is switched off until fixed): a data type that cannot be "
                "loaded, a cast to a type that does not match the target, a lookup into a non-integer column, a NOT NULL column with no value, "
                "a key column with no value, a rule that needs a source column and has none. ⚠️ **points to look at**: a conversion, "
                "a source longer or more precise than the target, a NULL going into a NOT NULL column, a source column used twice, "
                "a lookup table that is not a mapped master, and source and target names that look unrelated when you chose the pair.")
    st.markdown("##### Also in the draft")
    st.markdown("- **Keys:** natural_key is the source primary key, primary_key and unique come from the target's unique indexes (read from both databases). "
                "When none can be read the line says TODO.\n"
                "- **depends_on:** the master tables the lookups read, so they are migrated first.\n"
                "- **batching:** a table with 100,000 rows or more gets a commented date-window suggestion.")
    st.markdown("### Lookups learned from your reviewed mappings")
    st.caption("A source column with one of these names gets this lookup in a draft, as long as the target has the target column.")
    book = _playbook(ctx.ms, tuple(sorted(ctx.ms.tables)))
    learned = pd.DataFrame(book.learned_lookups())
    text = st.text_input("Find", key="help_find", placeholder="a column or table name")
    if text and not learned.empty:
        learned = learned[learned.apply(lambda r: text.lower() in " ".join(str(v) for v in r.values).lower(), axis=1)]
    st.dataframe(learned, hide_index=True, width="stretch", height=min(520, 60 + 36 * max(len(learned), 1)))


# ----------------------------------------------------------------------------- the page

def render(ctx) -> None:
    st.markdown(sv.CSS, unsafe_allow_html=True)
    st.subheader("Schema mapping")
    st.caption("Pull the tables and columns of both databases, see what each mapping covers, check the data types, and decide what "
               "is left. Read-only: it never changes a database or a reviewed mapping.")
    src_cat, tgt_cat, tgt_schemas, errors = _pull_bar(ctx)
    overview, columns, others, help_tab = st.tabs(["📊 Overview", "🔎 Table columns", "🧩 Tables not mapped", "❓ Help"])
    with overview:
        _overview(ctx, src_cat, tgt_cat, tgt_schemas, errors)
    with columns:
        _table(ctx, src_cat, tgt_schemas)
    with others:
        _not_mapped(ctx, src_cat, tgt_cat, errors)
    with help_tab:
        _help(ctx)
