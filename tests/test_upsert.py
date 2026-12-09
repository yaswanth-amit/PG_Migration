"""The upsert, run against a real (throwaway) PostgreSQL: no duplicates on a repeat, only real changes are written,
nothing is overwritten that must not be, and unsafe data is refused. Also the rules about which method a table may use."""
import polars as pl
import pytest

from pipeline import load_methods as lm
from pipeline import upsert as up
from pipeline.load import TargetNotEmptyError
from pipeline.mapping_config import ColumnRule, TableMapping, load_mappings, validate_mapping
from pipeline.target_schema import read_target_schema
from pipeline.transform import TransformContext, TransformResult

DDL = """
CREATE SCHEMA master_data;
CREATE TABLE master_data.item (
  iot_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  interface_id text NOT NULL,
  name text,
  qty integer NOT NULL DEFAULT 0,
  created_at timestamp NOT NULL DEFAULT now(),
  updated_at timestamp NOT NULL DEFAULT now(),
  created_by text);
"""


def mapping(match=("interface_id",), extra_raw=None, rules=None):
    cols = rules or [ColumnRule("interface_id", "Code", "copy", {}), ColumnRule("name", "Name", "copy", {}),
                     ColumnRule("qty", "Qty", "copy", {}), ColumnRule("updated_at", None, "load_time", {})]
    raw = {"source": {"table": "Item"}, "target": {"schema": "master_data", "table": "item"}, "load": {"match": list(match)}}
    raw.update(extra_raw or {})
    return TableMapping(name="item", src_table="Item", tgt_table="item", depends_on=[], columns=cols, default={},
                        unmapped_src=[], raw=raw)


def frame(rows, with_time=True):
    data = {"interface_id": [r[0] for r in rows], "name": [r[1] for r in rows], "qty": [r[2] for r in rows]}
    if with_time:
        import datetime
        data["updated_at"] = [datetime.datetime(2030, 1, 1)] * len(rows)
    return pl.DataFrame(data)


def run(pg, m, *frames, rehearse=False):
    ctx = TransformContext(load_time=None, target_schema=read_target_schema(pg, "master_data", "item"))
    results = [TransformResult(rows=f, exceptions=pl.DataFrame()) for f in frames]
    return up.load_table_upsert(pg, m, ctx, results, rehearse=rehearse)


def rows(pg):
    with pg.cursor() as cur:
        cur.execute("SELECT interface_id, name, qty FROM master_data.item ORDER BY interface_id, name")
        return cur.fetchall()


@pytest.fixture()
def db(pg):
    pg.execute(DDL)
    pg.commit()
    return pg


def test_first_run_inserts_everything(db):
    s = run(db, mapping(), frame([("A", "a", 1), ("B", "b", 2)]))
    assert (s.rows_inserted, s.rows_updated, s.rows_unchanged, s.rows_loaded) == (2, 0, 0, 2)
    assert rows(db) == [("A", "a", 1), ("B", "b", 2)]


def test_a_repeat_creates_no_duplicates_and_writes_nothing(db):
    run(db, mapping(), frame([("A", "a", 1), ("B", "b", 2)]))
    with db.cursor() as cur:
        cur.execute("SELECT xmin::text FROM master_data.item ORDER BY interface_id")
        before = cur.fetchall()
    s = run(db, mapping(), frame([("A", "a", 1), ("B", "b", 2)]))
    assert (s.rows_inserted, s.rows_updated, s.rows_unchanged) == (0, 0, 2)
    assert len(rows(db)) == 2
    with db.cursor() as cur:
        cur.execute("SELECT xmin::text FROM master_data.item ORDER BY interface_id")
        assert cur.fetchall() == before                      # not even rewritten: no dead rows


def test_a_changed_row_is_updated_a_new_key_added_and_a_row_only_in_the_target_kept(db):
    run(db, mapping(), frame([("A", "a", 1), ("B", "b", 2), ("Z", "only here", 9)]))
    s = run(db, mapping(), frame([("A", "a2", 1), ("B", "b", 2), ("C", "c", 3)]))
    assert (s.rows_inserted, s.rows_updated, s.rows_unchanged) == (1, 1, 1)
    assert rows(db) == [("A", "a2", 1), ("B", "b", 2), ("C", "c", 3), ("Z", "only here", 9)]


def test_ids_creation_columns_are_kept_and_updated_at_moves_only_for_a_changed_row(db):
    run(db, mapping(), frame([("A", "a", 1), ("B", "b", 2)], with_time=True))
    with db.cursor() as cur:
        cur.execute("UPDATE master_data.item SET created_by='someone', updated_at='2000-01-01' ")
    db.commit()
    with db.cursor() as cur:
        cur.execute("SELECT interface_id, iot_id, created_at FROM master_data.item ORDER BY 1")
        before = cur.fetchall()
    run(db, mapping(), frame([("A", "changed", 1), ("B", "b", 2)]))
    with db.cursor() as cur:
        cur.execute("SELECT interface_id, iot_id, created_at, created_by, updated_at FROM master_data.item ORDER BY 1")
        a, b = cur.fetchall()
    assert [(a[0], a[1], a[2]), (b[0], b[1], b[2])] == before          # same ids, same created_at
    assert a[3] == b[3] == "someone"                                   # created_by never overwritten
    assert a[4].year == 2030 and b[4].year == 2000                     # updated_at: only the changed row


def test_a_rehearsal_changes_nothing_but_reports_the_counts(db):
    run(db, mapping(), frame([("A", "a", 1)]))
    s = run(db, mapping(), frame([("A", "new", 1), ("B", "b", 2)]), rehearse=True)
    assert (s.rows_inserted, s.rows_updated) == (1, 1)
    assert rows(db) == [("A", "a", 1)]


def test_batches_are_merged_together(db):
    s = run(db, mapping(), frame([("A", "a", 1)]), frame([("B", "b", 2)]), frame([("C", "c", 3)]))
    assert s.rows_inserted == 3 and len(rows(db)) == 3


def test_the_same_key_twice_in_the_data_is_refused_and_nothing_changes(db):
    with pytest.raises(up.UpsertError, match="more than once"):
        run(db, mapping(), frame([("A", "a", 1)]), frame([("A", "other", 2)]))
    assert rows(db) == []


def test_a_null_key_is_refused(db):
    with pytest.raises(up.UpsertError, match="no value in the match key"):
        run(db, mapping(), frame([(None, "a", 1)]))
    assert rows(db) == []


def test_a_key_already_repeated_in_the_target_is_refused_and_nothing_changes(db):
    db.execute("INSERT INTO master_data.item (interface_id, name) VALUES ('A','x'), ('A','y')")
    db.commit()
    with pytest.raises(up.UpsertError, match="already repeated in the target"):
        run(db, mapping(), frame([("A", "new", 1)]))
    assert rows(db) == [("A", "x", 0), ("A", "y", 0)]


def test_an_error_midway_rolls_everything_back(db):
    bad = frame([("B", "b", 2)]).with_columns(pl.lit(None, dtype=pl.Int64).alias("qty"))    # qty is NOT NULL in the target
    with pytest.raises(Exception):
        run(db, mapping(), frame([("A", "a", 1)]), bad)
    assert rows(db) == []


def test_two_column_keys_work(db):
    m = mapping(match=("interface_id", "name"))
    run(db, m, frame([("A", "x", 1), ("A", "y", 2)]))
    s = run(db, m, frame([("A", "x", 5), ("A", "y", 2)]))
    assert (s.rows_updated, s.rows_unchanged) == (1, 1) and rows(db) == [("A", "x", 5), ("A", "y", 2)]


def test_the_load_once_method_still_refuses_a_table_that_has_rows(db):
    from pipeline.load import assert_target_empty
    run(db, mapping(), frame([("A", "a", 1)]))
    with pytest.raises(TargetNotEmptyError):
        assert_target_empty(db, "master_data", "item")


# ----------------------------------------------------------------------------- which method a table may use (no database)
def test_a_table_without_a_key_has_no_upsert():
    m = mapping(match=())
    m.raw["load"] = {}
    assert lm.allowed_methods(m) == [lm.FIRST_LOAD] and "no match key" in lm.upsert_problem(m)


def test_a_declared_key_or_the_targets_unique_key_allows_the_upsert():
    assert lm.allowed_methods(mapping()) == [lm.FIRST_LOAD, lm.UPSERT]
    m = mapping(match=())
    m.raw["load"] = {}
    m.raw["target"]["unique"] = [["interface_id"]]
    assert lm.match_columns(m) == ["interface_id"] and lm.UPSERT in lm.allowed_methods(m)


def test_the_mapping_can_forbid_the_upsert_and_a_windowed_table_only_has_windows():
    m = mapping(extra_raw={"load": {"match": ["interface_id"], "upsert": False}})
    assert lm.allowed_methods(m) == [lm.FIRST_LOAD]
    w = mapping(match=())
    w.raw["load"] = {}
    w.raw["batching"] = {"column": "T"}
    assert lm.allowed_methods(w) == [lm.WINDOW] and lm.default_method(w) == lm.WINDOW


def test_a_key_that_is_not_written_or_a_bad_load_block_is_a_mapping_error():
    assert any("not columns this mapping writes" in e for e in lm.validate_load_block(mapping(match=("nope",))))
    assert any("unknown setting" in e for e in lm.validate_load_block(mapping(extra_raw={"load": {"mach": ["x"]}})))
    assert any("remove the load block" in e for e in lm.validate_load_block(mapping(extra_raw={"batching": {"column": "T"}})))
    assert not lm.validate_load_block(mapping())


def test_wrong_choices_are_refused_by_the_shared_check():
    ms = load_mappings()
    names = set(ms.tables)
    assert lm.validate_choices(ms, {"autodata": lm.UPSERT}, names)                     # windowed: only windows
    assert lm.validate_choices(ms, {"alarm_master": lm.UPSERT}, names)                 # no key
    assert lm.validate_choices(ms, {"alarm_master": "replace_all"}, names)             # unknown method
    assert lm.validate_choices(ms, {"nope": lm.UPSERT}, names)
    assert lm.validate_choices(ms, {"component_information": lm.UPSERT}, {"alarm_master"})   # not in the run
    assert not lm.validate_choices(ms, {"component_information": lm.UPSERT}, names)    # has a unique key: allowed


# ----------------------------------------------------------------------------- every door checks the choice
def test_the_runner_refuses_a_wrong_method_before_it_touches_a_database():
    from pipeline.runner import RunOptions, SelectionError, run_migration
    ms = load_mappings()
    with pytest.raises(SelectionError, match="not allowed"):
        run_migration(ms, RunOptions(tables=["alarm_master"], methods={"alarm_master": "upsert"}), None, None)
    with pytest.raises(SelectionError, match="unknown load method"):
        run_migration(ms, RunOptions(tables=["alarm_master"], methods={"alarm_master": "truncate"}), None, None)


def test_the_command_line_parses_methods_and_the_page_builds_them_into_the_command():
    import main
    from ui import services
    assert main.parse_methods(["a=upsert", "b=window"]) == {"a": "upsert", "b": "window"}
    for bad in (["a"], ["=upsert"], ["a="], ["a=upsert", "a=window"]):
        with pytest.raises(ValueError):
            main.parse_methods(bad)
    command = services.build_run_command(["component_information"], "real", "db", methods={"component_information": "upsert"})
    assert command[command.index("--method") + 1] == "component_information=upsert"
    assert "--method" not in services.build_run_command(["x"], "rehearsal")


def test_the_event_logs_are_windowed_and_only_the_masters_with_a_key_can_be_upserted():
    ms = load_mappings()
    for name in ("alarm_history", "focas_cycle_details", "focas_predictive_maintenance_history", "focas_spindle_info",
                 "focas_tool_life_history", "tool_offset_history", "operator_message_info", "program_upload_logs"):
        assert lm.allowed_methods(ms.tables[name]) == [lm.WINDOW], name
    assert lm.UPSERT not in lm.allowed_methods(ms.tables["autodata"])
    upsertable = {n for n, m in ms.tables.items() if lm.UPSERT in lm.allowed_methods(m)}
    assert {"component_information", "customer_information", "down_code_information"} <= upsertable
    assert not {n for n in upsertable if "batching" in ms.tables[n].raw}


def test_every_master_with_a_reviewed_key_can_be_upserted_and_the_others_say_why_not():
    ms = load_mappings()
    no_key = {"alarm_master", "planned_down_times", "plant_machine", "scheduled_reports", "shift_details", "program_change_logs"}
    for name, m in ms.tables.items():
        if "batching" in m.raw:
            continue
        if name in no_key:
            assert lm.UPSERT not in lm.allowed_methods(m), name
            assert "no match key" in lm.upsert_problem(m), name
        else:
            assert lm.UPSERT in lm.allowed_methods(m), name
            assert lm.match_columns(m), name
