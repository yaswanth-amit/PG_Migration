"""Developer page, tab "Map columns": the simple way to map. One row per target column; pick where its value comes from, or skip it.

Start: the reviewed mapping (a table that is already mapped) or the suggested draft (a new table). The rule is chosen for you
(copy, convert, yes/no, lookup ...). Every row shows at once whether it is fine, to check, or wrong. "Show rule and details" opens the
rule and its details for people who want them.

  already mapped table  ->  rehearse with my mapping (rolled back; a real run always uses the reviewed mapping), download my columns
  new table             ->  the starter YAML, downloaded for review (the migration does not read it)
"""
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from pipeline.experiment import save_experiment
from ui import context, draft_rules as dr, schema_view as sv, services

SKIP = "— skip this column (not mapped) —"
MODE_OLD, MODE_NEW = "Change a table that is already mapped", "Map a new table"


def _label(c : dict) -> str:
    return f"{c['name']} ({c['type_text']})"


def _level(row : dict, findings : list[dict]) -> str:
    if any(f["level"] == "bad" for f in findings) or (row["verdict"] == sv.BAD and row["rule"] != dr.UNMAPPED):
        return "bad"
    if row["rule"] == dr.UNMAPPED:
        return "skip"
    return "warn" if findings else "ok"


def grid(prefix : str, source_entry : dict, target_entry : dict, base : list[dict], book, *, only_changed : bool,
         known : set[str], keys : dict | None, advanced : bool, filter_text : str) -> dict:
    """Draw the rows. Returns {rows, changes, findings, errors, counts}."""
    ss = st.session_state
    store : dict = ss.setdefault(f"store_{prefix}", {})          # what the person chose, kept even when a row is filtered out
    src_by_name = {c["name"]: c for c in source_entry["columns"]}
    tgt_by_name = {c["name"]: c for c in target_entry["columns"]}
    labels = {n: _label(c) for n, c in src_by_name.items()}
    by_label = {v: k for k, v in labels.items()}
    summary = st.empty()

    widths = [0.5, 2.4, 3.4, 1.7, 2.1, 3.4] if advanced else [0.5, 3, 4, 4.4]
    head = st.columns(widths)
    for c, text in zip(head, (["", "Target column", "Takes its value from", "Rule", "Details", "Check"] if advanced
                              else ["", "Target column", "Takes its value from", "Check"])):
        c.markdown(f"<small style='color:var(--mut);font-weight:700;text-transform:uppercase'>{text}</small>", unsafe_allow_html=True)

    edits, holders = [], {}
    for i, r in enumerate(base):
        t = r["target"]
        cur = store.setdefault(t, {"source": r["source"], "rule": r["rule"], "details": r["details"]})
        if filter_text and filter_text.lower() not in f"{t} {cur['source']}".lower():
            edits.append({"target": t, **cur})
            continue
        cols = st.columns(widths, vertical_alignment="center")
        icon_ph = cols[0].empty()
        cols[1].markdown(f"<span class='sm-name'>{escape(t)}</span><br><small style='color:var(--mut)'>{r['target_type']}{' · required' if not r['nullable'] else ''}</small>",
                         unsafe_allow_html=True)
        keep = not r["source"] and r["rule"] != dr.UNMAPPED
        keep_label = f"◆ {dr.RULE_WORDS.get(r['rule'], r['rule'])}"
        options = ([keep_label] if keep else []) + [SKIP] + list(labels.values())
        if cur["rule"] == dr.UNMAPPED:
            now = SKIP
        elif cur["source"] in labels:
            now = labels[cur["source"]]
        else:
            now = keep_label if keep else SKIP
        picked = cols[2].selectbox(t, options, index=options.index(now), key=f"{prefix}_s_{i}", label_visibility="collapsed")
        if picked != now:
            if picked == SKIP:
                cur.update(source="", rule=dr.UNMAPPED, details="")
            elif keep and picked == keep_label:
                cur.update(source=r["source"], rule=r["rule"], details=r["details"])
            else:
                name = by_label[picked]
                rule, details = dr.auto_rule(book, src_by_name[name], tgt_by_name[t], r["rule"] if r["source"] else None, r["details"])
                cur.update(source=name, rule=rule, details=details)
            if advanced:                                            # the rule and details follow the new source
                ss[f"{prefix}_r_{i}"], ss[f"{prefix}_d_{i}"] = cur["rule"], cur["details"]
        if advanced:
            rule_key, det_key = f"{prefix}_r_{i}", f"{prefix}_d_{i}"
            rules = list(dict.fromkeys(dr.RULE_CHOICES + [r["rule"], cur["rule"]]))
            rule_args = {} if rule_key in ss else {"index": rules.index(cur["rule"])}
            det_args = {} if det_key in ss else {"value": cur["details"]}
            cur["rule"] = cols[3].selectbox("rule", rules, key=rule_key, label_visibility="collapsed", **rule_args)
            cur["details"] = cols[4].text_input("details", key=det_key, label_visibility="collapsed", help=dr.DETAILS_HELP, **det_args)
            if cur["rule"] == dr.UNMAPPED:
                cur["source"] = ""
        holders[t] = (icon_ph, cols[-1].empty())
        edits.append({"target": t, **cur})

    rows = sv.edit_rows(source_entry, target_entry, base, edits, book)
    changes = sv.experiment_changes(base, rows)
    changed = {c["target"] for c in changes}
    findings = sv.validate_rows(source_entry, target_entry, rows, keys, known)
    if only_changed:
        findings = [f for f in findings if f["target"] in changed]
    per_target : dict[str, list[dict]] = {}
    for f in findings:
        per_target.setdefault(f["target"], []).append(f)
    counts = {"ok": 0, "warn": 0, "bad": 0, "skip": 0}
    for r in rows:
        level = _level(r, per_target.get(r["target"], []))
        counts[level] += 1
        if r["target"] in holders:
            icon_ph, msg_ph = holders[r["target"]]
            icon_ph.markdown(f"<span class='sm-ico'>{sv.ICON.get(level, '⏭️') if level != 'skip' else '⏭️'}</span>", unsafe_allow_html=True)
            fs = per_target.get(r["target"], [])
            text = fs[0]["message"] if fs else (r["message"] if (r["target"] in changed or not only_changed) else "as reviewed")
            if level == "skip" and not fs:
                text = "skipped: the migration will not fill this column"
            msg_ph.markdown(f"<span class='sm-msg {level}'>{escape(text)}</span>", unsafe_allow_html=True)
    summary.markdown(sv.tiles([
        ("Ready", counts["ok"], "ok", "fits"), ("Check", counts["warn"], "warn" if counts["warn"] else "ok", "works, look at it"),
        ("Fix", counts["bad"], "bad" if counts["bad"] else "ok", "does not fit or no value"),
        ("Skipped", counts["skip"], "", "not mapped: skipped"), ("Changed by you", len(changes), "warn" if changes else "", "")]),
        unsafe_allow_html=True)
    return {"rows": rows, "changes": changes, "findings": findings, "errors": [f for f in findings if f["level"] == "bad"], "counts": counts}


def _columns_of(m, choice : str, src_cat, tgt_schemas):
    schema = (m.raw.get("source") or {}).get("schema", "dbo")
    entry = (src_cat or {}).get(f"{schema}.{m.src_table}".lower())
    if entry is not None and tgt_schemas and tgt_schemas.get(choice):
        return entry["columns"], None, tgt_schemas[choice], None
    reviewed = context.get_reviewed().tables[choice]
    src_cols, src_err = services.fetch_source_columns(reviewed)
    tgt_cols, tgt_err = services.fetch_target_columns(reviewed)
    return src_cols, src_err, tgt_cols, tgt_err


def render(ctx, src_cat, tgt_cat, tgt_schemas, errors, helpers : dict) -> None:
    ss = st.session_state
    st.markdown("### Map columns")
    st.caption("Each row is a column of the target table. Pick the source column it takes its value from, or skip it. The suggested "
               "mapping comes first and every row is checked as soon as you change it. If you map something wrong, the check tells you.")
    top = st.columns([4, 2, 2], vertical_alignment="center")
    mode = top[0].radio("What do you want to do?", [MODE_OLD, MODE_NEW], horizontal=True, key="mc_mode", label_visibility="collapsed")
    advanced = top[1].toggle("Show rule and details", key="mc_advanced", help="Rules (copy, convert, lookup ...) are chosen for you; open them to change.")
    reset = ss.get("mc_reset", 0)
    book = helpers["playbook"](ctx.ms)
    known = set(ctx.ms.tables) | set(ctx.names)

    if mode == MODE_OLD:
        choice = st.selectbox("Table", ctx.names, key="mc_table")
        m = ctx.ms.tables[choice]
        src_cols, src_err, tgt_cols, tgt_err = _columns_of(m, choice, src_cat, tgt_schemas)
        if src_err or tgt_err or not tgt_cols:
            st.info(" ".join(x for x in (src_err, tgt_err) if x) or "The target table has no columns.")
            st.caption("This needs both databases. Connect, or use the 🔄 button above.")
            return
        src_schema = (m.raw.get("source") or {}).get("schema", "dbo")
        tgt_schema = (m.raw.get("target") or {}).get("schema", "")
        source_entry = sv.source_entry_from(src_cols, src_schema, m.src_table)
        target_entry = sv.target_entry_from(tgt_cols, tgt_schema, m.tgt_table)
        base = sv.reviewed_rows(m, target_entry)
        keys = helpers["pair_keys"](src_schema, m.src_table, tgt_schema, m.tgt_table)
        prefix, title = f"old_{choice}_{reset}", f"{src_schema}.{m.src_table}  →  {tgt_schema}.{m.tgt_table}"
        only_changed = True
    else:
        if src_cat is None or tgt_cat is None:
            st.markdown(sv.note("The schemas could not be pulled: " + " ".join(dict.fromkeys(errors)), "bad"), unsafe_allow_html=True)
            return
        free = sv.unmapped_source_tables(ctx.ms, src_cat, tgt_cat)
        if not free:
            st.caption("Every source table is already read by a mapping.")
            return
        a, b = st.columns(2)
        pick_src = a.selectbox("Source table", [r["source"] for r in free], key="mc_new_src")
        source_entry = next(e for e in src_cat.values() if f"{e['schema']}.{e['name']}" == pick_src)
        targets = sorted(tgt_cat)
        guess, why = sv.suggest_target(source_entry["name"], targets)
        pick_tgt = b.selectbox("Target table", targets, index=targets.index(guess) if guess else 0, key=f"mc_new_tgt_{pick_src}",
                               help=(f"Suggested: {guess} ({why})") if guess else "No table with a similar name.")
        target_entry = tgt_cat[pick_tgt]
        keys = helpers["pair_keys"](source_entry["schema"], source_entry["name"], target_entry["schema"], target_entry["name"])
        out = sv.starter(source_entry, target_entry, (ctx.info or {}).get("source_database", ""), playbook=book, keys=keys)
        base = out["rows"]
        prefix, title = f"new_{pick_src}_{pick_tgt}_{reset}", f"{pick_src}  →  {pick_tgt}"
        only_changed = False

    bar = st.columns([5, 3, 2], vertical_alignment="center")
    bar[0].markdown(f"`{title}`")
    text = bar[1].text_input("Filter", key=f"mc_filter_{prefix}", placeholder="filter by column name", label_visibility="collapsed")
    result = grid(prefix, source_entry, target_entry, base, book, only_changed=only_changed, known=known, keys=keys,
                  advanced=advanced, filter_text=text)
    if bar[2].button("↩️ Start again", key=f"mc_reset_{prefix}", disabled=not result["changes"], width="stretch",
                     help="Go back to the " + ("reviewed mapping." if mode == MODE_OLD else "suggested draft.")):
        ss.mc_reset = reset + 1
        st.rerun()

    errors_found = result["errors"]
    if errors_found:
        st.markdown(sv.note(f"{len(errors_found)} problem(s) to fix: " + "; ".join(f"{f['target']}: {f['message']}" for f in errors_found[:3])
                            + (" …" if len(errors_found) > 3 else ""), "bad"), unsafe_allow_html=True)
    elif result["findings"]:
        st.markdown(sv.note("No problems. A few points to look at (⚠️).", ""), unsafe_allow_html=True)
    else:
        st.markdown(sv.note("Every row is valid.", "ok"), unsafe_allow_html=True)

    if result["changes"]:
        with st.expander(f"What you changed ({len(result['changes'])})"):
            st.dataframe(pd.DataFrame(result["changes"]), hide_index=True, width="stretch")
    if result["findings"]:
        with st.expander(f"All checks ({len(result['findings'])})"):
            st.dataframe(pd.DataFrame([{"": "⛔" if f["level"] == "bad" else "⚠️", "target": f["target"], "source": f["source"], "check": f["check"],
                                        "what is wrong": f["message"]} for f in result["findings"]]), hide_index=True, width="stretch",
                         column_config={"what is wrong": st.column_config.TextColumn(width="large")})

    if mode == MODE_OLD:
        columns = sv.experiment_columns(m, result["rows"])
        st.download_button("⬇️ Download my columns (YAML, for review)", yaml.safe_dump({"columns": columns}, sort_keys=False, allow_unicode=True).encode("utf-8"),
                           file_name=f"{choice}_my_columns.yaml", mime="text/yaml", key=f"mc_dl_{choice}", disabled=not result["changes"])
        if result["changes"]:
            def save() -> Path:
                return save_experiment(choice, columns, str(ss.get("role") or "developer"), result["changes"])
            helpers["rehearse"](ctx, choice, make_experiment=save, extra_blockers=["Fix the ⛔ problems first."] if errors_found else (),
                                label="Rehearse with my mapping", key=f"rehearse_mine_{choice}")
        else:
            st.caption("Change a row to rehearse your own mapping. A rehearsal is rolled back, and a real run always uses the reviewed mapping.")
    else:
        yaml_text = sv.yaml_from_rows(source_entry, target_entry, result["rows"], (ctx.info or {}).get("source_database", ""), keys, out["type_mismatch"])
        with st.expander("Starter YAML (draft for review)", expanded=True):
            st.code(yaml_text, language="yaml")
        st.download_button("⬇️ Download the starter YAML", yaml_text.encode("utf-8"), disabled=bool(errors_found),
                           file_name=f"starter_{source_entry['name']}.yaml", mime="text/yaml", key="mc_new_dl",
                           help="Fix the ⛔ problems first." if errors_found else None)
        st.caption("The migration does not read this file. A new table becomes a mapping through review, keys, decisions and tests.")
