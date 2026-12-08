"""Pure logic of the developer Schema Mapping page (no database)."""
from pipeline.mapping_config import load_mappings
from ui import schema_view as sv

MS = load_mappings()


def col(name, type_, type_text=None, nullable=True, **kw):
    return {"name": name, "type": type_, "type_text": type_text or type_, "nullable": nullable, **kw}


def tcol(name, pg_type, nullable=True, default="", generated=False):
    return {"name": name, "pg_type": pg_type, "nullable": nullable, "default": default, "generated": generated}


def test_names_are_compared_without_case_spaces_or_underscores():
    assert sv.normalize("Machine_ID") == sv.normalize("machine id") == "machineid"


def test_suggest_target_prefers_same_name_then_similar():
    keys = ["public.machine_information", "public.shifts", "etl.other"]
    assert sv.suggest_target("MachineInformation", keys) == ("public.machine_information", "same name")
    assert sv.suggest_target("Shift", ["public.shifts"])[1] in ("similar name", "")
    assert sv.suggest_target("Zzzzzz", keys) == (None, "")


def test_starter_pairs_by_name_and_flags_type_misfit():
    src = {"schema": "dbo", "name": "Thing", "rows": 3, "columns": [
        col("Id", "int", "int", False), col("Label", "varchar", "varchar(20)"), col("Extra", "varchar", "varchar(5)")]}
    tgt = {"schema": "public", "name": "thing", "columns": [
        tcol("id", "integer", False), tcol("label", "text"), tcol("made_at", "timestamp without time zone")]}
    out = sv.starter(src, tgt, "DB1")
    assert {p["source"] for p in out["pairs"]} == {"Id", "Label"}
    assert [c["name"] for c in out["source_left"]] == ["Extra"]
    assert [c["name"] for c in out["target_left"]] == ["made_at"]
    assert "STARTER DRAFT" in out["yaml"] and "table: Thing" in out["yaml"]
    assert "dst: id, src: Id" in out["yaml"]


def test_starter_flags_not_null_target_with_nullable_source():
    src = {"schema": "dbo", "name": "T", "rows": 0, "columns": [col("A", "int", "int", True)]}
    tgt = {"schema": "public", "name": "t", "columns": [tcol("a", "integer", False)]}
    out = sv.starter(src, tgt)
    assert "null_as: \"zero\"" in out["yaml"] or "null_as: zero" in out["yaml"]      # the team's habit for NOT NULL numbers


def test_unmapped_source_tables_excludes_the_ones_mappings_read():
    used = sv.used_source_tables(MS)
    assert used, "the reviewed mappings read some source tables"
    any_key = next(iter(used))
    schema, name = any_key.split(".", 1)
    catalog = {any_key: {"schema": schema, "name": name, "rows": 1, "columns": []},
               "dbo.brand_new": {"schema": "dbo", "name": "brand_new", "rows": 5, "columns": [col("X", "int")]}}
    rows = sv.unmapped_source_tables(MS, catalog, {})
    assert [r["source"] for r in rows] == ["dbo.brand_new"]


def test_unmapped_target_tables_lists_required_columns_and_filters_schema():
    used = sv.used_target_tables(MS)
    key = next(iter(used))
    schema, name = key.split(".", 1)
    catalog = {key: {"schema": schema, "name": name, "columns": []},
               "zz.free": {"schema": "zz", "name": "free", "columns": [tcol("id", "integer", False), tcol("n", "text")]}}
    rows = sv.unmapped_target_tables(MS, catalog)
    assert [r["target"] for r in rows] == ["zz.free"]
    assert rows[0]["required (NOT NULL, no default)"] == "id"
    assert sv.unmapped_target_tables(MS, catalog, {"other"}) == []


def test_coverage_rows_flags_missing_source_and_target_tables():
    name = next(iter(MS.tables))
    rows = sv.coverage_rows({name: MS.tables[name]}, {}, {}, {})
    assert rows[0]["health"] == sv.HEALTH_WARN and "no such table" in rows[0]["note"]
    m = MS.tables[name]
    schema = (m.raw.get("source") or {}).get("schema", "dbo")
    catalog = {f"{schema}.{m.src_table}".lower(): {"schema": schema, "name": m.src_table, "rows": 0, "columns": []}}
    rows = sv.coverage_rows({name: m}, catalog, {}, {})
    assert rows[0]["health"] == sv.HEALTH_BAD and "does not exist" in rows[0]["note"]


def test_html_helpers_escape_text():
    assert "&lt;b&gt;" in sv.note("<b>", "bad") or "<b>" not in sv.note("<b>", "bad")
    assert "tile" in sv.tiles([("A", 1, "ok", "x")]).lower()


# ----------------------------------------------------------------------------- drafts that follow the reviewed mappings

from ui import draft_rules as dr                    # noqa: E402

BOOK = dr.learn(MS)


def test_playbook_learns_the_machine_and_shift_lookups():
    assert BOOK.lookup_for("MachineID")[0] == "machine_information"
    assert BOOK.lookup_for("Shift")[0] == "shift_details"


def test_draft_uses_a_lookup_for_ids_the_team_resolves():
    src = {"schema": "dbo", "name": "Evt", "rows": 10, "columns": [col("MachineID", "varchar", "varchar(50)", False),
                                                                    col("Shift", "varchar", "varchar(20)", False)]}
    tgt = {"schema": "public", "name": "evt", "columns": [tcol("machine_iot_id", "integer", False), tcol("shift_id", "integer", False)]}
    out = sv.starter(src, tgt, playbook=BOOK)
    assert "rule: lookup" in out["yaml"] and "table: machine_information" in out["yaml"]
    assert "depends_on: [machine_information, shift_details]" in out["yaml"]
    assert out["source_left"] == [] and out["target_left"] == []


def test_draft_casts_floats_flags_and_dates_like_the_team():
    src = {"schema": "dbo", "name": "Q", "rows": 1, "columns": [
        col("Kwh", "float", "float"), col("Flag", "bit", "bit", True), col("Day", "datetime", "datetime", False)]}
    tgt = {"schema": "public", "name": "q", "columns": [
        tcol("kwh", "numeric(18,5)"), tcol("flag", "boolean"), tcol("day", "date", False)]}
    yaml_text = sv.starter(src, tgt, playbook=BOOK)["yaml"]
    assert 'rule: cast, to: "numeric(18,5)"' in yaml_text
    assert "rule: bool, null_as: false" in yaml_text
    assert 'rule: cast, to: date' in yaml_text


def test_audit_and_database_filled_columns_follow_the_conventions():
    src = {"schema": "dbo", "name": "A", "rows": 1, "columns": [col("Name", "varchar", "varchar(20)", False)]}
    tgt = {"schema": "public", "name": "a", "columns": [
        tcol("name", "text", False), tcol("iot_id", "integer", False, "nextval('a_seq'::regclass)"),
        tcol("is_active", "boolean", False, "true"), tcol("updated_by", "text"), tcol("created_at", "timestamp without time zone")]}
    out = sv.starter(src, tgt, playbook=BOOK)
    y = out["yaml"]
    assert "dst: iot_id, rule: omit" in y and "dst: is_active, rule: omit" in y
    assert 'dst: updated_by, rule: constant, value: pct' in y and "dst: created_at, rule: load_time" in y
    assert out["target_left"] == []


def test_draft_takes_keys_and_suggests_windows_for_big_tables():
    src = {"schema": "dbo", "name": "Big", "rows": 5_000_000, "columns": [col("Id", "int", "int", False), col("Dt", "datetime", "datetime", False)]}
    tgt = {"schema": "public", "name": "big", "columns": [tcol("id", "integer", False), tcol("dt", "timestamp without time zone", False)]}
    y = sv.starter(src, tgt, playbook=BOOK, keys={"source_pk": ["Id"], "target_unique": [["id"], ["dt", "id"]]})["yaml"]
    assert "natural_key: [Id]" in y and "primary_key: [id]" in y and "unique: [[dt, id]]" in y
    assert "# batching:" in y and "column: Dt" in y


def test_columns_no_rule_fits_are_left_unmapped_without_guesses():
    src = {"schema": "dbo", "name": "C", "rows": 1, "columns": [col("UserID", "varchar", "varchar(50)", False),
                                                                col("Email1", "varchar", "varchar(200)")]}
    tgt = {"schema": "public", "name": "c", "columns": [tcol("employee_iot_id", "integer", False), tcol("email", "text")]}
    out = sv.starter(src, tgt, playbook=BOOK)
    assert out["pairs"] == [] and [c["name"] for c in out["source_left"]] == ["UserID", "Email1"]
    assert "TODO_SOURCE" not in out["yaml"] and "dst: employee_iot_id" not in out["yaml"]
    assert [c["name"] for c in out["target_left"]] == ["employee_iot_id", "email"]


def test_the_draft_is_valid_yaml_with_known_rules():
    import yaml
    src = {"schema": "dbo", "name": "Evt", "rows": 5_000_000, "columns": [
        col("MachineID", "varchar", "varchar(50)", False), col("Kwh", "float", "float"), col("Flag", "bit", "bit"),
        col("Dt", "datetime", "datetime", False)]}
    tgt = {"schema": "public", "name": "evt", "columns": [
        tcol("machine_iot_id", "integer", False), tcol("kwh", "numeric(18,5)"), tcol("flag", "boolean", False),
        tcol("dt", "timestamp without time zone", False), tcol("updated_by", "text")]}
    doc = yaml.safe_load(sv.starter(src, tgt, "DB", BOOK)["yaml"])
    assert doc["source"]["table"] == "Evt" and doc["depends_on"] == ["machine_information"]
    from pipeline import mapping_overrides as mo
    for c in doc["columns"]:
        assert c["rule"] in mo.ALLOWED_RULES | {"lookup"}, c


def test_an_id_copied_to_its_plain_column_also_feeds_the_iot_id_lookup():
    src = {"schema": "dbo", "name": "S", "rows": 1, "columns": [col("MachineID", "varchar", "varchar(50)", False)]}
    tgt = {"schema": "public", "name": "s", "columns": [tcol("machine_id", "text", False), tcol("machine_iot_id", "integer", False)]}
    y = sv.starter(src, tgt, playbook=BOOK)["yaml"]
    assert "dst: machine_id, src: MachineID, rule: copy" in y
    assert "dst: machine_iot_id, src: MachineID, rule: lookup, table: machine_information" in y and "TODO_SOURCE" not in y


def test_draft_writes_the_lookups_of_the_reviewed_autodata_mapping():
    """mc / comp / opn / opr / dcode resolve through interface_id, and opn also matches the machine and component just found."""
    import yaml
    cols = [col(n, "varchar", "nvarchar(50)", False) for n in ("mc", "comp", "opn", "opr", "dcode")]
    tgt = {"schema": "production_core", "name": "autodata_icd", "columns": [
        tcol(n, "integer") for n in ("machine_iot_id", "component_iot_id", "operation_iot_id", "operator_iot_id", "down_iot_id")]}
    out = sv.starter({"schema": "dbo", "name": "autodata_ICD", "rows": 1, "columns": cols}, tgt, "DB", BOOK)
    doc = yaml.safe_load(out["yaml"])
    by_dst = {c["dst"]: c for c in doc["columns"]}
    assert by_dst["machine_iot_id"]["table"] == "machine_information" and by_dst["machine_iot_id"]["match"] == {"interface_id": "mc"}
    assert by_dst["component_iot_id"]["match"] == {"interface_id": "comp"}
    assert by_dst["operation_iot_id"]["table"] == "component_operation_pricing"
    assert by_dst["operation_iot_id"]["match"] == {"machine_iot_id": "@machine_iot_id", "component_iot_id": "@component_iot_id", "interface_id": "opn"}
    assert by_dst["down_iot_id"]["predefined_names_from"] == "PredefinedDownCodeInfo.DownId"
    assert doc["extra_source_tables"] == [{"table": "PredefinedDownCodeInfo"}] and out["source_left"] == []
    order = [c["dst"] for c in doc["columns"]]
    assert order.index("operation_iot_id") > order.index("machine_iot_id")        # the lookup that needs the others comes last


def test_the_code_is_also_kept_as_text_beside_its_iot_id():
    cols = [col(n, "varchar", "nvarchar(50)", False) for n in ("mc", "comp", "opn", "opr")]
    tgt = {"schema": "p", "name": "t", "columns": [tcol(n, "integer") for n in ("machine_iot_id", "component_iot_id", "operation_iot_id", "operator_iot_id")]
           + [tcol(n, "text") for n in ("machine_interface_id", "component_interface_id", "operation_interface_id", "operator_interface_id")]}
    out = sv.starter({"schema": "dbo", "name": "t", "rows": 1, "columns": cols}, tgt, "DB", BOOK)
    copies = {p["target"]: p["source"] for p in out["pairs"] if p["rule"] == "copy"}
    assert copies == {"machine_interface_id": "mc", "component_interface_id": "comp",
                      "operation_interface_id": "opn", "operator_interface_id": "opr"}
    assert out["source_left"] == [] and out["target_left"] == []


def test_help_lists_every_habit_and_the_learned_lookups():
    assert {"lookup", "cast", "bool", "omit", "Left unmapped"} <= {r[0] for r in dr.DRAFT_RULES}
    assert all(len(r) == 3 and all(r) for r in dr.DRAFT_RULES)
    rows = BOOK.learned_lookups()
    assert any(r["source column"] == "mc" and r["target column"] == "machine_iot_id" and r["table"] == "machine_information" for r in rows)


def _edit_fixture():
    src = {"schema": "dbo", "name": "T", "rows": 1, "columns": [col("Name", "varchar", "varchar(20)", False), col("Qty", "float", "float"),
                                                               col("MachineID", "varchar", "varchar(50)", False), col("Extra", "int", "int")]}
    tgt = {"schema": "public", "name": "t", "columns": [tcol("name", "text", False), tcol("quantity", "numeric(18,5)"),
                                                         tcol("machine_iot_id", "integer"), tcol("flag", "boolean")]}
    return src, tgt, sv.starter(src, tgt, "DB", BOOK)


def _edits(base, **changes):
    rows = [{"target": r["target"], "source": r["source"], "rule": r["rule"], "details": r["details"]} for r in base]
    for r in rows:
        if r["target"] in changes:
            r.update(changes[r["target"]])
    return rows


def test_choosing_a_source_and_rule_rewrites_the_yaml():
    src, tgt, out = _edit_fixture()
    rows = out["rows"]
    assert {r["target"]: r["rule"] for r in rows}["quantity"] == dr.UNMAPPED                     # no rule fits: left unmapped
    new = sv.edit_rows(src, tgt, rows, _edits(rows, quantity={"source": "Qty", "rule": "cast"}, flag={"source": "Extra", "rule": "bool"}), BOOK)
    y = sv.yaml_from_rows(src, tgt, new, "DB", None)
    assert 'dst: quantity, src: Qty, rule: cast, to: "numeric(18,5)"' in y
    assert "dst: flag, src: Extra, rule: bool" in y and "- Qty" not in y and "- Extra" not in y


def test_unmapping_a_row_and_untouched_rows_behave():
    src, tgt, out = _edit_fixture()
    rows = out["rows"]
    same = sv.edit_rows(src, tgt, rows, _edits(rows), BOOK)
    assert all(a is b for a, b in zip(rows, same))                                              # nothing touched: the same lines
    new = sv.edit_rows(src, tgt, rows, _edits(rows, machine_iot_id={"source": "", "rule": dr.UNMAPPED}), BOOK)
    y = sv.yaml_from_rows(src, tgt, new, "DB", None)
    assert "dst: machine_iot_id" not in y and "  - MachineID" in y.split("unmapped_source:")[1]


def test_edit_problems_are_reported_not_raised():
    src, tgt, out = _edit_fixture()
    rows = out["rows"]
    new = sv.edit_rows(src, tgt, rows, _edits(rows, flag={"source": "", "rule": "copy"}, quantity={"source": "Name", "rule": "cast"}), BOOK)
    by = {r["target"]: r for r in new}
    assert by["flag"]["verdict"] == sv.BAD and "source" in by["flag"]["message"] and by["flag"]["text"] is None
    lookup = sv.edit_rows(src, tgt, rows, _edits(rows, quantity={"source": "Name", "rule": "lookup", "details": "machine_information.interface_id"}), BOOK)
    assert "table: machine_information" in sv.yaml_from_rows(src, tgt, lookup, "DB", None)
    const = sv.edit_rows(src, tgt, rows, _edits(rows, quantity={"source": "", "rule": "constant", "details": "0"}), BOOK)
    assert "rule: constant, value: 0" in sv.yaml_from_rows(src, tgt, const, "DB", None)


def _levels(findings):
    return {(f["target"], f["check"]): f["level"] for f in findings}


def test_validation_catches_wrong_choices():
    src = {"schema": "dbo", "name": "T", "rows": 1, "columns": [
        col("Name", "varchar", "varchar(200)", True), col("Day", "datetime", "datetime"), col("Qty", "decimal", "decimal(18,5)", False),
        col("Flagtext", "varchar", "varchar(5)")]}
    tgt = {"schema": "public", "name": "t", "columns": [
        tcol("title", "character varying(50)", False), tcol("amount", "numeric(10,2)"), tcol("id", "integer", False),
        tcol("is_big", "boolean"), tcol("machine_iot_id", "integer"), tcol("note", "text")]}
    out = sv.starter(src, tgt, "DB", BOOK)
    rows = out["rows"]
    new = sv.edit_rows(src, tgt, rows, _edits(rows, title={"source": "Name", "rule": "copy"}, amount={"source": "Qty", "rule": "copy"},
                                              is_big={"source": "Day", "rule": "bool"}, note={"source": "Qty", "rule": "copy"}), BOOK)
    got = _levels(sv.validate_rows(src, tgt, new, {"target_unique": [["id"]]}, {"machine_information"}))
    assert got[("title", "length")] == "warn" and got[("title", "NULL")] == "warn"       # 200 > 50, and a NULL into NOT NULL
    assert got[("amount", "precision")] == "warn"                                        # decimal(18,5) into numeric(10,2)
    assert got[("is_big", "rule")] == "bad"                                              # a date is not a flag
    assert got[("id", "required column")] == "bad" and got[("id", "key column")] == "bad"
    assert got[("note", "used twice")] == "warn" and got[("amount", "used twice")] == "warn"


def test_validation_is_quiet_for_a_correct_draft_and_flags_a_wrong_lookup():
    src, tgt, out = _edit_fixture()
    clean = sv.validate_rows(src, tgt, sv.edit_rows(src, tgt, out["rows"], _edits(out["rows"]), BOOK), None, {"machine_information"})
    assert not [f for f in clean if f["level"] == "bad"]
    rows = out["rows"]
    new = sv.edit_rows(src, tgt, rows, _edits(rows, flag={"source": "Name", "rule": "lookup", "details": "nowhere_table.code"}), BOOK)
    got = _levels(sv.validate_rows(src, tgt, new, None, {"machine_information"}))
    assert got[("flag", "lookup")] in ("bad", "warn")                                    # boolean target for an iot id / unknown table
