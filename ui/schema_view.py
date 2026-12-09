"""The logic behind the developer's Schema Mapping page, as plain functions (no Streamlit, no database), so it is
tested without a browser.

It answers four questions about the reviewed mappings, from the two schemas the page has pulled:
  * pair_rows      for one table: which source column fills which target column, and does the data type fit?
  * summarize      how complete is that table (columns mapped / left out / open, blockers, type warnings)?
  * coverage_rows  the same for every mapped table at once (the overview)
  * unmapped tables, a suggested partner for each, and a starter YAML draft for a pair a developer picks

Nothing here changes a mapping. A starter YAML is text for a developer to review and commit; the migration never reads it.
"""
import difflib
import re
from html import escape

from pipeline import mapping_overrides as mo

OK, CAST, BAD, INFO = "ok", "cast", "bad", "info"
ICON = {OK: "✅", CAST: "⚠️", BAD: "⛔", INFO: "➖"}
LABEL = {OK: "fits", CAST: "check", BAD: "does not fit", INFO: "by rule"}
HEALTH_OK, HEALTH_WARN, HEALTH_BAD = "ready", "check", "fix"
HEALTH_TEXT = {HEALTH_OK: "🟢 Ready", HEALTH_WARN: "🟠 Check", HEALTH_BAD: "🔴 Fix"}

# rules whose value is not simply "the source column": the type check does not apply to them
RULES_BY_VALUE = {"constant", "load_time", "set_null", "omit", "derived", "lookup", "exists_in", "shift_time",
                  "bool_from_text"}
_LENGTH = re.compile(r"\((\d+)\)")


def normalize(name : str) -> str:
    """MachineID, machine_id and Machine Id all become 'machineid': names are compared without case, spaces and underscores."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


# ----------------------------------------------------------------------------- one table

def _length(type_text : str) -> int | None:
    found = _LENGTH.search(type_text or "")
    return int(found.group(1)) if found else None


def _check_pair(rule : str , params : dict , src : dict , tgt) -> tuple[str, str]:
    """(verdict, message) for one source column filling one target column."""
    verdict, _, msg = mo.compatibility(src["type"], tgt.pg_type)
    if rule in ("cast", "bool", "bool_from_text"):
        if verdict == "blocked":
            return BAD, msg or f"{src['type_text']} cannot be loaded into {tgt.pg_type}"
        return OK, f"converted by the mapping ({src['type_text']} → {tgt.pg_type})"
    if verdict == "blocked":
        return BAD, msg or f"{src['type_text']} cannot be loaded into {tgt.pg_type}"
    if verdict == "cast":
        return CAST, (msg or f"{src['type_text']} is converted to {tgt.pg_type}") + "; values that do not fit are listed as exceptions"
    src_len, tgt_len = _length(src["type_text"]), _length(tgt.pg_type)
    if src_len and tgt_len and src_len > tgt_len:
        return CAST, f"the source allows {src_len} characters, the target {tgt_len}; longer values are listed as exceptions"
    return OK, msg or "same kind of value"


def pair_rows(m , src_cols : list[dict] , tgt_cols : dict , saved : dict | None = None) -> list[dict]:
    """One row per mapped TARGET column of a table: where its value comes from and whether the data type fits.
    Reviewed rules first, then the developer's saved choices (marked 'chosen')."""
    by_name = {c["name"].lower(): c for c in src_cols}
    rows = []

    def add(dst : str , src : str | None , rule : str , params : dict , chosen : bool) -> None:
        tgt = tgt_cols.get(dst)
        if tgt is None:
            rows.append({"target": dst, "target_type": "", "source": src or "", "source_type": "", "rule": rule,
                         "how": mo.describe_rule({"dst": dst, "src": src, "rule": rule, **params}), "verdict": BAD,
                         "message": "this column does not exist in the target table", "chosen": chosen})
            return
        how = mo.describe_rule({"dst": dst, "src": src, "rule": rule, **params})
        verdict, message, src_type = INFO, "", ""
        if src:
            s = by_name.get(str(src).lower())
            if s is None:
                no_default = not tgt.nullable and tgt.default_kind == "none"
                verdict = BAD if no_default else CAST
                message = ("not in this source database; the target column is then " +
                           ("NOT NULL with no default, so every row would fail" if no_default else "left to its default"))
            else:
                src_type = s["type_text"]
                if rule in RULES_BY_VALUE:
                    verdict, message = INFO, how
                else:
                    verdict, message = _check_pair(rule, params, s, tgt)
                    covers_null = "null_as" in params or "fallback" in params or "fallback_col" in params or rule == "coalesce"
                    if (verdict == OK and not tgt.nullable and s["nullable"] and not covers_null
                            and tgt.default_kind == "none"):
                        verdict, message = CAST, "the source can be NULL but the target is NOT NULL; such rows are listed as exceptions"
        else:
            message = how
        rows.append({"target": dst, "target_type": tgt.pg_type, "source": src or "", "source_type": src_type,
                     "rule": rule, "how": how, "verdict": verdict, "message": message, "chosen": chosen})

    for c in m.columns:
        if c.rule == "omit":
            continue
        add(c.dst, c.src, c.rule, c.params, False)
    for c in (saved or {}).get("columns", []):
        params = {k: v for k, v in c.items() if k not in ("dst", "src", "rule")}
        add(c["dst"], c.get("src"), c.get("rule", "copy"), params, True)
    return rows


def blockers(tgt_rows : list[dict]) -> list[str]:
    """Target columns that are NOT NULL, have no default, and no value from any rule: every row would be listed as an exception."""
    return [r["name"] for r in tgt_rows if r["status"] == "no value yet" and not r["nullable"] and not r["default"]]


def summarize(m , src_cols : list[dict] , tgt_cols : dict , saved : dict | None = None) -> dict:
    """Counts and a health mark for one table."""
    src_rows = mo.classify_source(m, src_cols, saved)
    tgt_rows = mo.classify_target(m, tgt_cols, saved)
    pairs = pair_rows(m, src_cols, tgt_cols, saved)
    count = lambda rows, status: sum(1 for r in rows if r["status"] == status)        # noqa: E731
    out = {
        "src_total": len(src_rows),
        "src_mapped": count(src_rows, mo.MAPPED) + count(src_rows, mo.MAPPED_BY_USER),
        "src_left": count(src_rows, mo.NOT_MIGRATED) + count(src_rows, mo.LEFT_BY_USER),
        "src_open": count(src_rows, mo.UNDECIDED),
        "tgt_total": len(tgt_rows),
        "tgt_open": sum(1 for r in tgt_rows if r["status"] == "no value yet"),
        "blockers": blockers(tgt_rows),
        "ok": sum(1 for r in pairs if r["verdict"] == OK),
        "cast": sum(1 for r in pairs if r["verdict"] == CAST),
        "bad": sum(1 for r in pairs if r["verdict"] == BAD),
        "by_rule": sum(1 for r in pairs if r["verdict"] == INFO),
        "src_rows": src_rows, "tgt_rows": tgt_rows, "pairs": pairs,
    }
    if not tgt_cols:
        out["health"] = HEALTH_BAD
    elif out["bad"] or out["blockers"]:
        out["health"] = HEALTH_BAD
    elif out["cast"] or out["src_open"] or out["tgt_open"]:
        out["health"] = HEALTH_WARN
    else:
        out["health"] = HEALTH_OK
    return out


def coverage_rows(reviewed_tables : dict , src_catalog : dict , tgt_schemas : dict , overrides : dict) -> list[dict]:
    """One row per mapped table for the overview. src_catalog is fetch_source_catalog(), tgt_schemas is fetch_target_schemas()."""
    rows = []
    for name, m in reviewed_tables.items():
        schema = (m.raw.get("source") or {}).get("schema", "dbo")
        entry = src_catalog.get(f"{schema}.{m.src_table}".lower())
        tgt_cols = (tgt_schemas or {}).get(name) or {}
        src_cols = entry["columns"] if entry else []
        row = {"table": name, "source": f"{schema}.{m.src_table}",
               "target": f"{(m.raw.get('target') or {}).get('schema', '')}.{m.tgt_table}"}
        if entry is None:
            row.update(health=HEALTH_WARN, note="the source database has no such table (it will be skipped)",
                       src_total=0, src_mapped=0, src_left=0, src_open=0, tgt_total=len(tgt_cols), tgt_open=0,
                       blockers=[], ok=0, cast=0, bad=0, by_rule=0)
        elif not tgt_cols:
            row.update(health=HEALTH_BAD, note="the target table does not exist", src_total=len(src_cols),
                       src_mapped=0, src_left=0, src_open=0, tgt_total=0, tgt_open=0, blockers=[], ok=0, cast=0,
                       bad=0, by_rule=0)
        else:
            s = summarize(m, src_cols, tgt_cols, overrides.get(name))
            note = []
            if s["bad"]:
                note.append(f"{s['bad']} column(s) do not fit")
            if s["blockers"]:
                note.append("no value for: " + ", ".join(s["blockers"]))
            if s["cast"]:
                note.append(f"{s['cast']} to check")
            if s["src_open"]:
                note.append(f"{s['src_open']} source column(s) not decided")
            row.update({k: s[k] for k in ("health", "src_total", "src_mapped", "src_left", "src_open", "tgt_total",
                                          "tgt_open", "blockers", "ok", "cast", "bad", "by_rule")}, note="; ".join(note))
        rows.append(row)
    return rows


# ----------------------------------------------------------------------------- tables nobody maps

def used_source_tables(ms) -> set[str]:
    """Every source table the reviewed mappings read (main table, joined parent, extra and reference tables), 'schema.table' lower case."""
    found : set[str] = set()
    for m in ms.tables.values():
        src = m.raw.get("source") or {}
        schema = src.get("schema", "dbo")
        found.add(f"{schema}.{m.src_table}".lower())
        join = src.get("join")
        if join:
            found.add(f"{join.get('schema', schema)}.{join['table']}".lower())
        for extra in m.raw.get("extra_source_tables") or []:
            found.add(f"{extra.get('schema', schema)}.{extra['table']}".lower())
        for col in m.columns:
            if col.rule == "exists_in":
                found.add(f"{schema}.{col.params['table']}".lower())
            if "predefined_names_from" in col.params:
                found.add(f"{schema}.{col.params['predefined_names_from'].split('.')[0]}".lower())
    return found


def used_target_tables(ms) -> set[str]:
    """Every target table a reviewed mapping writes, 'schema.table' lower case."""
    found : set[str] = set()
    for m in ms.tables.values():
        schema = (m.raw.get("target") or {}).get("schema", "")
        found.add(f"{schema}.{m.tgt_table}".lower())
        extra = m.raw.get("maxtime_target")
        if extra:
            found.add(f"{extra.get('schema', schema)}.{extra['table']}".lower())
    return found


def suggest_target(source_name : str , target_keys : list[str]) -> tuple[str | None, str]:
    """The target table that looks like this source table, with the reason ('same name' / 'similar name'), or (None, '')."""
    want = normalize(source_name)
    by_norm : dict[str, list[str]] = {}
    for key in target_keys:
        by_norm.setdefault(normalize(key.split(".", 1)[1]), []).append(key)
    if want in by_norm:
        return by_norm[want][0], "same name"
    close = difflib.get_close_matches(want, list(by_norm), n=1, cutoff=0.8)
    if close:
        return by_norm[close[0]][0], "similar name"
    return None, ""


def unmapped_source_tables(ms , src_catalog : dict , tgt_catalog : dict | None) -> list[dict]:
    """Source tables that no mapping reads, with a suggested target among the target tables no mapping writes."""
    used = used_source_tables(ms)
    free_targets = sorted(k for k in (tgt_catalog or {}) if k not in used_target_tables(ms))
    rows = []
    for key, entry in sorted(src_catalog.items()):
        if key in used:
            continue
        guess, why = suggest_target(entry["name"], free_targets) if tgt_catalog else (None, "")
        rows.append({"source": f"{entry['schema']}.{entry['name']}", "rows": entry["rows"], "columns": len(entry["columns"]),
                     "suggested target": guess or "", "why": why})
    return rows


def unmapped_target_tables(ms , tgt_catalog : dict , schemas : set[str] | None = None) -> list[dict]:
    """Target tables that no mapping fills. `schemas` limits the list (None = all)."""
    used = used_target_tables(ms)
    rows = []
    for key, entry in sorted(tgt_catalog.items()):
        if key in used or (schemas is not None and entry["schema"].lower() not in schemas):
            continue
        required = [c["name"] for c in entry["columns"] if not c["nullable"] and not c["default"] and not c["generated"]]
        rows.append({"target": f"{entry['schema']}.{entry['name']}", "columns": len(entry["columns"]),
                     "required (NOT NULL, no default)": ", ".join(required)})
    return rows


# ----------------------------------------------------------------------------- a starter mapping for a pair

def starter(source_entry : dict , target_entry : dict , database : str = "" , playbook=None , keys : dict | None = None) -> dict:
    """Match the columns of a source table to the columns of a target table and draft a mapping the way the reviewed mappings
    are written. Columns are paired by name (case, spaces, underscores ignored), then by a rename the reviewed mappings use
    (UpdatedTS -> updated_at); ids the team resolves through a lookup become lookups; conversions, NULL habits and audit
    columns follow the reviewed conventions (ui/draft_rules.py). `keys` = {"source_pk": [...], "target_unique": [[...]]}.
    Returns the pairs, what is left on both sides and the YAML draft."""
    from ui import draft_rules as dr
    book = playbook or dr.Playbook()
    tgt_by_norm = {}
    for c in target_entry["columns"]:
        tgt_by_norm.setdefault(normalize(c["name"]), c)
    tgt_by_name = {c["name"]: c for c in target_entry["columns"]}
    pairs, bad, left_src, taken = [], [], [], set()

    def accept(s : dict , t : dict , how : str) -> bool:
        out = dr.draft_column(book, s, t)
        taken.add(t["name"])
        if out is None:
            _, _, msg = mo.compatibility(s["type"], t["pg_type"])
            bad.append({"source": s["name"], "source_type": s["type_text"], "target": t["name"], "target_type": t["pg_type"],
                        "rule": "", "verdict": BAD, "message": msg or "", "how": how})
            return False
        pairs.append({"source": s["name"], "source_type": s["type_text"], "target": t["name"], "target_type": t["pg_type"],
                      "rule": out["rule"], "verdict": {"ok": OK, "cast": CAST, "info": INFO}.get(out["verdict"], OK),
                      "message": out["message"], "how": how, "text": out["text"], "depends_on": out.get("depends_on", ""),
                      "params": out["params"]})
        return True

    def accept_lookup(s : dict , t : dict , params : dict) -> None:
        taken.add(t["name"])
        note = f"{s['name']} is resolved through {params['table']}, written like the reviewed mappings"
        text = dr.line(t["name"], s["name"], "lookup", params, note)["text"]
        pairs.append({"source": s["name"], "source_type": s["type_text"], "target": t["name"], "target_type": t["pg_type"],
                      "rule": "lookup", "verdict": INFO, "message": f"lookup in {params['table']}", "how": "lookup used by the reviewed mappings",
                      "text": text, "depends_on": params["table"], "params": params})

    # pass 1: lookups the reviewed mappings write for this source column (mc -> machine_iot_id, opn -> operation_iot_id, ...), then
    # the same name, a rename the reviewed mappings use, an id the reviewed mappings resolve through a lookup
    leftover = []
    looked_up = set()
    for s in source_entry["columns"]:
        for dst, params in book.lookups_for(s["name"]):
            t = tgt_by_name.get(dst)
            if t is not None and t["name"] not in taken and mo.pg_family(t["pg_type"]) == "int":
                accept_lookup(s, t, params)
                looked_up.add(s["name"])
                # the code itself is kept as text beside the iot id (comp -> component_iot_id AND component_interface_id)
                twin = tgt_by_name.get(dst[:-len("_iot_id")] + "_interface_id") if dst.lower().endswith("_iot_id") else None
                if twin is not None and twin["name"] not in taken:
                    accept(s, twin, "kept as text beside the iot id, like the reviewed mappings")
        fixed = tgt_by_name.get(book.copy_for(s["name"]) or "")
        if fixed is not None and fixed["name"] not in taken:
            accept(s, fixed, "direct copy the team always uses")
            continue
        t = tgt_by_norm.get(normalize(s["name"]))
        how = "same name"
        if t is None or t["name"] in taken:
            alias = book.alias_for(s["name"])
            t = tgt_by_name.get(alias) if alias and alias not in taken else None
            how = "rename used by the reviewed mappings"
        if t is None or t["name"] in taken:
            if s["name"] not in looked_up:
                leftover.append(s)
        else:
            accept(s, t, how)
    left_src = leftover                                  # no rule of the team fits: left as it is, unmapped columns are skipped
    extras = []
    left_tgt = []
    for c in target_entry["columns"]:
        if c["name"] in taken:
            continue
        out = dr.draft_target_only(book, c, [x["name"] for x in left_src], [p["source"] for p in pairs])
        if out is not None:
            extras.append(out)
            taken.add(c["name"])
        elif not c["generated"]:
            left_tgt.append(c)
    rows = draft_rows(target_entry, pairs, extras, left_tgt, bad)
    return {"pairs": pairs, "type_mismatch": bad, "source_left": left_src, "target_left": left_tgt, "extras": extras, "rows": rows,
            "yaml": yaml_from_rows(source_entry, target_entry, rows, database, keys, bad)}


def draft_rows(target_entry : dict , pairs : list[dict] , extras : list[dict] , left_tgt : list[dict] , bad : list[dict]) -> list[dict]:
    """One editable row per target column of the draft: the source column, the rule and its details, and the line it writes."""
    by_name = {c["name"]: c for c in target_entry["columns"]}
    rows = []

    def row(t, source, rule, params, text, depends, verdict, message, how=""):
        return {"target": t["name"], "target_type": t["pg_type"], "nullable": t["nullable"], "source": source or "", "rule": rule,
                "details": dr_details(rule, params), "params": params, "text": text, "depends_on": depends or "",
                "verdict": verdict, "message": message, "how": how}

    from ui import draft_rules as dr
    dr_details = dr.details_of
    for p in pairs:
        rows.append(row(by_name[p["target"]], p["source"], p["rule"] or "copy", p.get("params") or {}, p.get("text"), p.get("depends_on"),
                        p["verdict"], p["message"], p.get("how", "")))
    for e in extras:
        rows.append(row(by_name[e["dst"]], e["src"] if e["rule"] in dr.NEEDS_SOURCE else "", e["rule"], e["params"], e["text"], "",
                        INFO, "", "convention"))
    hint = {b["target"]: b for b in bad}
    for c in left_tgt:
        b = hint.get(c["name"])
        rows.append(row(c, "", dr.UNMAPPED, {}, None, "", BAD if b else INFO,
                        (f"{b['source']} ({b['source_type']}) has the same name but the type does not fit" if b else
                         "no rule fits: left unmapped (the migration skips it)")))
    return rows


def edit_rows(source_entry : dict , target_entry : dict , base : list[dict] , edited : list[dict] , playbook) -> list[dict]:
    """Apply the developer's edits (a list of {target, source, rule, details}) to the draft rows. A row that was not touched keeps
    its original line; a changed row is written again from the new source / rule / details."""
    from ui import draft_rules as dr
    src_by_name = {c["name"]: c for c in source_entry["columns"]}
    tgt_by_name = {c["name"]: c for c in target_entry["columns"]}
    original = {r["target"]: r for r in base}
    out = []
    for e in edited:
        r = original[e["target"]]
        source, rule, details = (e.get("source") or ""), (e.get("rule") or dr.UNMAPPED), (e.get("details") or "").strip()
        if (source, rule, details) == (r["source"], r["rule"], r["details"]):
            out.append(r)
            continue
        built = dr.build_column(playbook, src_by_name.get(source), tgt_by_name[e["target"]], rule, details)
        out.append({**r, "source": source if rule in dr.NEEDS_SOURCE else "", "rule": rule, "details": details,
                    "params": built["params"], "text": built["text"], "depends_on": built.get("depends_on", ""),
                    "verdict": built["verdict"], "message": built["message"], "how": "your choice"})
    return out


_PRECISION = re.compile(r"(?:decimal|numeric)\((\d+),\s*(\d+)\)", re.I)


def validate_rows(source_entry : dict , target_entry : dict , rows : list[dict] , keys : dict | None = None ,
                  known_tables : set[str] | None = None) -> list[dict]:
    """Checks the WHOLE draft the way a reviewer would, after the developer has changed it. Returns findings
    [{level: 'bad'|'warn', target, source, check, message}], errors first. 'bad' = the draft would fail or lose rows;
    'warn' = it works but a person should look. `known_tables` = tables a lookup may read (mapped masters, target tables)."""
    src_by_name = {c["name"]: c for c in source_entry["columns"]}
    tgt_by_name = {c["name"]: c for c in target_entry["columns"]}
    found : list[dict] = []

    def add(level, row, check, message):
        found.append({"level": level, "target": row["target"], "source": row["source"], "check": check, "message": message})

    for r in rows:
        t, s = tgt_by_name[r["target"]], src_by_name.get(r["source"])
        written = bool(r["text"])
        if r["verdict"] == BAD and r["rule"] != "(unmapped)":
            add("bad", r, "rule", r["message"])
            continue
        if r["rule"] == "(unmapped)":
            no_default = not t["nullable"] and not t["default"] and not t["generated"]
            if no_default:
                add("bad", r, "required column", "NOT NULL, no default and no value: every row would go to the exceptions report")
            continue
        if not written:
            continue
        params = r.get("params") or {}
        has_null_rule = any(k in params for k in ("null_as", "fallback", "fallback_col")) or r["rule"] == "coalesce"
        if s is not None and r["rule"] in ("copy", "trim", "cast"):
            verdict, _, msg = mo.compatibility(s["type"], t["pg_type"])
            if verdict == "blocked":
                add("bad", r, "data type", msg or f"{s['type_text']} cannot be loaded into {t['pg_type']}")
            elif verdict == "cast" and r["rule"] == "copy":
                add("warn", r, "data type", (msg or f"{s['type_text']} is converted to {t['pg_type']}") + "; use rule cast, values that do not fit are listed")
            if r["rule"] == "cast" and "to" in params and mo.pg_family(params["to"]) != mo.pg_family(t["pg_type"]):
                add("bad", r, "cast type", f"cast to {params['to']} but the target column is {t['pg_type']}")
            src_len, tgt_len = _length(s["type_text"]), _length(t["pg_type"])
            if src_len and tgt_len and src_len > tgt_len:
                add("warn", r, "length", f"the source allows {src_len} characters, the target {tgt_len}: longer values are listed as exceptions")
            a, b = _PRECISION.search(s["type_text"]), _PRECISION.search(t["pg_type"])
            if a and b and (int(b.group(1)) - int(b.group(2)) < int(a.group(1)) - int(a.group(2)) or int(b.group(2)) < int(a.group(2))):
                add("warn", r, "precision", f"{s['type_text']} does not fit {t['pg_type']}: large or very precise values are listed as exceptions")
            if r["how"] == "your choice":
                close = difflib.SequenceMatcher(None, normalize(s["name"]), normalize(t["name"])).ratio()
                if close < 0.45 and normalize(s["name"]) not in normalize(t["name"]) and normalize(t["name"]) not in normalize(s["name"]):
                    add("warn", r, "names", f"{s['name']} and {t['name']} look unrelated: check it is the right source column")
        if s is not None and r["rule"] != "lookup" and s["nullable"] and not t["nullable"] and not t["default"] and not has_null_rule:
            add("warn", r, "NULL", "the source can be NULL but the target is NOT NULL: add null_as / a fallback, or such rows are listed as exceptions")
        if r["rule"] == "lookup":
            if mo.pg_family(t["pg_type"]) != "int":
                add("bad", r, "lookup", f"a lookup returns an iot id (integer) but the target is {t['pg_type']}")
            if s is not None and mo.sql_family(s["type"]) not in ("text", "int"):
                add("warn", r, "lookup", f"{s['type_text']} is an unusual type for a code that is looked up")
            table = params.get("table", "")
            if known_tables is not None and table and table not in known_tables:
                add("warn", r, "lookup", f"{table} is neither a mapped master table nor a table of the target: check the name")
    # one source column feeding several targets with plain rules (a lookup plus a copy of the code is normal)
    users : dict[str, list[dict]] = {}
    for r in rows:
        if r["text"] and r["source"] and r["rule"] != "lookup":
            users.setdefault(r["source"], []).append(r)
    for source, group in users.items():
        if len(group) > 1:
            for r in group:
                add("warn", r, "used twice", f"{source} also fills " + ", ".join(g["target"] for g in group if g is not r))
    # the key of the target must have values
    key_cols = (keys or {}).get("target_unique") or []
    for key in key_cols[:1]:
        for name in key:
            r = next((x for x in rows if x["target"] == name), None)
            if r is not None and not r["text"] and not tgt_by_name[name]["generated"] and "nextval" not in (tgt_by_name[name]["default"] or "").lower():
                add("bad", r, "key column", f"{name} is part of the target's key but has no value")
    seen, unique = set(), []
    for f in found:
        sig = (f["level"], f["target"], f["check"], f["message"])
        if sig not in seen:
            seen.add(sig)
            unique.append(f)
    return sorted(unique, key=lambda f: (f["level"] != "bad", f["target"]))


# ----------------------------------------------------------------------------- change a REVIEWED mapping (rehearsal only)

def source_entry_from(src_cols : list[dict] , schema : str , name : str) -> dict:
    return {"schema": schema, "name": name, "rows": 0, "columns": src_cols}


def target_entry_from(tgt_cols : dict , schema : str , name : str) -> dict:
    """The catalog shape of a target table, from the TargetColumn objects the page already reads."""
    return {"schema": schema, "name": name, "columns": [
        {"name": c.name, "pg_type": c.pg_type, "nullable": c.nullable, "generated": bool(c.generated or c.is_identity),
         "default": c.default_expr or ""} for c in tgt_cols.values()]}


def reviewed_rows(m , target_entry : dict) -> list[dict]:
    """One editable row per target column, starting from the REVIEWED mapping exactly as it is (every parameter kept)."""
    from ui import draft_rules as dr
    by_dst = {c.dst: c for c in m.columns}
    rows = []
    for t in target_entry["columns"]:
        c = by_dst.get(t["name"])
        if c is None:
            rows.append({"target": t["name"], "target_type": t["pg_type"], "nullable": t["nullable"], "source": "", "rule": dr.UNMAPPED,
                         "details": "", "params": {}, "text": None, "depends_on": "", "verdict": INFO,
                         "message": "not mapped in the reviewed mapping", "how": "reviewed"})
            continue
        line = dr.line(c.dst, c.src, c.rule, c.params)
        rows.append({"target": t["name"], "target_type": t["pg_type"], "nullable": t["nullable"], "source": c.src or "", "rule": c.rule,
                     "details": dr.details_of(c.rule, c.params), "params": dict(c.params), "text": line["text"],
                     "depends_on": c.params.get("table", "") if c.rule == "lookup" else "", "verdict": INFO,
                     "message": "", "how": "reviewed"})
    return rows


def experiment_columns(m , rows : list[dict]) -> list[dict]:
    """The columns of the table as the experiment file stores them: reviewed order first, new ones after, and a lookup that matches
    on '@column' (a column resolved earlier) always after the lookups it needs."""
    order = {c.dst: i for i, c in enumerate(m.columns)}
    written = [r for r in rows if r["text"]]
    written.sort(key=lambda r: (order.get(r["target"], len(order)),))
    written.sort(key=lambda r: "@" in str((r.get("params") or {}).get("match", "")))
    out = []
    for r in written:
        col = {"dst": r["target"]}
        if r["source"]:
            col["src"] = r["source"]
        col["rule"] = r["rule"]
        col.update(r.get("params") or {})
        out.append(col)
    return out


def experiment_changes(base : list[dict] , rows : list[dict]) -> list[dict]:
    """What differs from the reviewed mapping: [{target, before, after}] (the record of who changed what)."""
    out = []
    for a, b in zip(base, rows):
        if a is b:
            continue
        out.append({"target": a["target"], "before": a["text"] or "(not mapped)", "after": b["text"] or "(unmapped)"})
    return out


def yaml_from_rows(source_entry , target_entry , rows , database : str = "" , keys=None , bad=None) -> str:
    keys = keys or {}
    pk = keys.get("source_pk") or []
    tgt_keys = keys.get("target_unique") or []
    primary = tgt_keys[0] if tgt_keys else []
    unique = tgt_keys[1:] if len(tgt_keys) > 1 else []
    written = [r for r in rows if r["text"]]
    open_rows = [r for r in rows if not r["text"]]
    depends = sorted({r["depends_on"] for r in written if r["depends_on"]})
    big = source_entry.get("rows", 0) >= 100_000
    date_cols = [c["name"] for c in source_entry["columns"] if mo.sql_family(c["type"]) == "datetime"]
    lines = [f"# Mapping: {source_entry['schema']}.{source_entry['name']} (SQL Server) -> {target_entry['schema']}.{target_entry['name']} (PostgreSQL)",
             "# Status: STARTER DRAFT, generated by the Schema Mapping page from the DDL of both databases and the habits of the reviewed",
             "#         mappings (lookups, conversions, NULL handling). The migration does not read it.",
             "# Review every line, add decisions and checks, then place it in config/mappings/<group>/ (tests and review first).",
             "# Conventions: see config/mappings/master_data/_conventions.yaml", "",
             "source:", f"  database: {database or '<source database>'}", f"  schema: {source_entry['schema']}",
             f"  table: {source_entry['name']}",
             f"  natural_key: [{', '.join(pk)}]" + ("" if pk else "            # TODO: the columns that identify a row"), "",
             "target:", f"  schema: {target_entry['schema']}", f"  table: {target_entry['name']}",
             f"  primary_key: [{', '.join(primary)}]" + ("" if primary else "            # TODO"),
             ("  unique: " + "[" + ", ".join("[" + ", ".join(u) + "]" for u in unique) + "]") if unique
             else "  unique: []                 # TODO: the target's unique indexes", ""]
    if depends:
        lines += [f"depends_on: [{', '.join(depends)}]       # tables the lookups below read; they must be migrated first", ""]
    if big and date_cols:
        lines += [f"# {source_entry['rows']:,} rows: load in date windows like the other large tables, for example", "# batching:",
                  "#   strategy: date_window", "#   mode: days", "#   days: 30", f"#   column: {date_cols[0]}      # one of: {', '.join(date_cols)}",
                  "#   boundaries: half_open", ""]
    predefined = sorted({str(r["params"]["predefined_names_from"]).split(".")[0] for r in written
                         if r.get("params") and r["params"].get("predefined_names_from")})
    if predefined:
        lines += ["extra_source_tables:"] + [f"  - table: {t}      # read once, to recognise predefined codes" for t in predefined] + [""]
    lines.append("columns:")
    for r in sorted(written, key=lambda r: "@" in str((r.get("params") or {}).get("match", ""))):
        lines.append(f"  - {r['text']}")
    if bad:
        lines += ["", "# Same name on both sides but the types do not fit (needs a rule or a decision):"]
        lines += [f"#   {b['source']} ({b['source_type']}) -> {b['target']} ({b['target_type']})" for b in bad]
    tgt_by_name = {c["name"]: c for c in target_entry["columns"]}
    if open_rows:
        lines += ["", "# Target columns with no source (unmapped: default, constant, lookup or another source column):"]
        for r in open_rows:
            c = tgt_by_name[r["target"]]
            lines.append(f"#   {c['name']} ({c['pg_type']}{', NOT NULL' if not c['nullable'] else ''}"
                         f"{', default ' + c['default'] if c['default'] else ''})")
    used = {r["source"] for r in written if r["source"]}
    left_src = [c for c in source_entry["columns"] if c["name"] not in used]
    lines += ["", "unmapped_source:"]
    lines += [f"  - {c['name']}      # {c['type_text']}: no target column" for c in left_src] or ["  []"]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------- small HTML for the page

CSS = """
<style>
.sm-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:6px 0 18px}
.sm-tile{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;position:relative;overflow:hidden}
.sm-tile:before{content:"";position:absolute;left:0;top:0;bottom:0;width:5px;background:var(--ac)}
.sm-tile.ok:before{background:var(--ok)}.sm-tile.warn:before{background:var(--warn)}.sm-tile.bad:before{background:var(--bad)}
.sm-tile span{display:block;color:var(--mut);font-size:.7rem;text-transform:uppercase;letter-spacing:.07em;font-weight:700}
.sm-tile b{font-size:1.7rem;letter-spacing:-.02em}
.sm-tile small{display:block;color:var(--mut);font-size:.75rem;margin-top:2px}
.sm-flow{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:4px 0 14px}
.sm-box{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 16px;font-weight:700}
.sm-box small{display:block;color:var(--mut);font-weight:600;font-size:.7rem;text-transform:uppercase;letter-spacing:.07em}
.sm-arrow{font-size:1.5rem;color:var(--ac)}
/* the column picker: big, clear drop-downs that look clickable */
div[data-baseweb="select"]>div{min-height:46px;border:2px solid var(--line);border-radius:10px;font-size:1rem;font-weight:600;cursor:pointer;
  background:var(--card);transition:border-color .12s,box-shadow .12s}
div[data-baseweb="select"]>div:hover{border-color:var(--ac);box-shadow:0 0 0 3px rgba(79,70,229,.18)}
div[data-baseweb="select"] svg{width:22px;height:22px;color:var(--ac)}
ul[role="listbox"] li{font-size:1rem;padding:10px 14px;cursor:pointer}
ul[role="listbox"] li:hover{background:rgba(79,70,229,.16)}
.sm-name{font-size:1.02rem;font-weight:700}
.sm-ico{font-size:1.5rem;line-height:1}
.sm-msg{font-size:.9rem;font-weight:600}
.sm-msg.ok{color:var(--ok)}.sm-msg.warn{color:var(--warn)}.sm-msg.bad{color:var(--bad)}.sm-msg.skip{color:var(--mut)}
.sm-note{border-left:5px solid var(--warn);background:rgba(217,119,6,.08);border-radius:10px;padding:10px 14px;margin:8px 0;font-size:.9rem}
.sm-note.bad{border-left-color:var(--bad);background:rgba(220,38,38,.07)}
.sm-note.ok{border-left-color:var(--ok);background:rgba(22,163,74,.07)}
</style>
"""


def tiles(items : list[tuple[str, str, str, str]]) -> str:
    """items: (label, value, tone 'ok'|'warn'|'bad'|'', small text)."""
    cards = "".join(f'<div class="sm-tile {escape(tone)}"><span>{escape(label)}</span><b>{escape(str(value))}</b>'
                    f'<small>{escape(small)}</small></div>' for label, value, tone, small in items)
    return f'<div class="sm-tiles">{cards}</div>'


def flow(source : str , target : str) -> str:
    return (f'<div class="sm-flow"><div class="sm-box"><small>SQL Server</small>{escape(source)}</div>'
            f'<div class="sm-arrow">➜</div><div class="sm-box"><small>PostgreSQL</small>{escape(target)}</div></div>')


def note(text : str , tone : str = "") -> str:
    return f'<div class="sm-note {escape(tone)}">{escape(text)}</div>'
