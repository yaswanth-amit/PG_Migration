"""Experiment mapping: the columns of one table changed on the Schema Mapping page, for a rehearsal only."""
import copy

import pytest

import main as cli
from pipeline.experiment import apply_experiment, load_experiment, save_experiment
from pipeline.mapping_config import load_mappings
from ui import draft_rules as dr, schema_view as sv
from ui.services import build_run_command

TABLE = "shift_down_time_details"        # has plain columns, lookups and an '@' lookup


def _entries(m):
    target = {"schema": "s", "name": m.tgt_table, "columns": [
        {"name": c.dst, "pg_type": "text", "nullable": True, "generated": False, "default": ""} for c in m.columns]}
    return target


def test_round_trip_of_an_untouched_table_keeps_every_column_and_parameter():
    ms = load_mappings()
    m = ms.tables[TABLE]
    rows = sv.reviewed_rows(m, _entries(m))
    cols = sv.experiment_columns(m, rows)
    assert {c["dst"]: c for c in cols} == {c.dst: {"dst": c.dst, **({"src": c.src} if c.src else {}), "rule": c.rule, **c.params}
                                           for c in m.columns}
    order = [c["dst"] for c in cols]
    for c in cols:                                              # a lookup on '@column' comes after the lookup it needs
        if "@machine_iot_id" in str(c.get("match", "")):
            assert order.index(c["dst"]) > order.index("machine_iot_id")


def test_apply_replaces_the_columns_of_one_table_and_checks_them(tmp_path):
    ms = load_mappings()
    m = ms.tables[TABLE]
    cols = [{"dst": c.dst, **({"src": c.src} if c.src else {}), "rule": c.rule, **c.params} for c in m.columns]
    first = next(c for c in cols if c["rule"] == "copy")
    first["rule"] = "set_null"
    first.pop("src", None)
    path = save_experiment(TABLE, cols, "tester", [{"target": first["dst"], "before": "x", "after": "y"}], folder=tmp_path)
    data = load_experiment(path)
    assert data["saved_by"] == "tester" and data["changes"][0]["after"] == "y"
    assert apply_experiment(ms, data) == []
    assert next(c for c in ms.tables[TABLE].columns if c.dst == first["dst"]).rule == "set_null"
    assert "experiment" in ms.tables[TABLE].raw


def test_a_bad_experiment_is_refused_and_leaves_the_mapping_alone():
    ms = load_mappings()
    before = copy.deepcopy([(c.dst, c.src, c.rule, c.params) for c in ms.tables[TABLE].columns])
    errors = apply_experiment(ms, {"table": TABLE, "columns": [{"dst": "x", "rule": "no_such_rule"}, {"dst": "y", "rule": "copy"}]})
    assert errors and any("unknown rule" in e or "needs a 'src'" in e for e in errors)
    assert [(c.dst, c.src, c.rule, c.params) for c in ms.tables[TABLE].columns] == before
    assert apply_experiment(ms, {"table": "no_such_table", "columns": []})


def test_an_experiment_can_only_be_rehearsed(capsys):
    code = cli.main(["run", "--tables", TABLE, "--mode", "real", "--experiment", "whatever.yaml"])
    assert code == cli.EXIT_BAD_REQUEST and "can only be rehearsed" in capsys.readouterr().out


def test_a_missing_experiment_file_is_a_clean_error(capsys, tmp_path):
    code = cli.main(["run", "--tables", TABLE, "--mode", "rehearsal", "--experiment", str(tmp_path / "nope.yaml")])
    assert code == cli.EXIT_BAD_REQUEST and "ERROR" in capsys.readouterr().out


def test_the_run_command_carries_the_experiment_file():
    cmd = build_run_command([TABLE], "rehearsal", experiment="logs/experiments/x.yaml")
    assert cmd[cmd.index("--experiment") + 1] == "logs/experiments/x.yaml"
    assert "--experiment" not in build_run_command([TABLE], "rehearsal")


def test_changing_a_row_is_recorded_as_a_change_and_validated():
    ms = load_mappings()
    m = ms.tables[TABLE]
    target = _entries(m)
    source = {"schema": "dbo", "name": m.src_table, "rows": 0, "columns": [
        {"name": c.src, "type": "varchar", "type_text": "varchar(20)", "nullable": True} for c in m.columns if c.src]}
    base = sv.reviewed_rows(m, target)
    book = dr.learn(ms)
    edits = [{"target": r["target"], "source": r["source"], "rule": r["rule"], "details": r["details"]} for r in base]
    edits[0].update(source="", rule=dr.UNMAPPED)
    rows = sv.edit_rows(source, target, base, edits, book)
    changes = sv.experiment_changes(base, rows)
    assert [c["target"] for c in changes] == [base[0]["target"]] and changes[0]["after"] == "(unmapped)"
    assert sv.experiment_columns(m, rows) and base[0]["target"] not in [c["dst"] for c in sv.experiment_columns(m, rows)]
