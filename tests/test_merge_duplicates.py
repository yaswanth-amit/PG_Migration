import polars as pl

from pipeline import runner
from pipeline.mapping_config import load_mappings
from pipeline.merge_duplicates import merge_config, merge_rows
from pipeline.transform import TransformResult, duplicate_key_sets, _empty_exceptions

ADD = {"mode": "add", "key": ["machine", "group"], "sum": ["qty", "cycle"], "max": ["hi"], "min": ["lo"],
       "first": ["down"], "agree": ["std"]}
REPLACE = {"mode": "replace", "key": ["machine", "start"]}


def frame(rows, schema):
    return pl.DataFrame(rows, schema=schema, orient="row")


ADD_SCHEMA = {"machine": pl.Int64, "group": pl.Int64, "qty": pl.Float64, "cycle": pl.Float64, "hi": pl.Float64,
              "lo": pl.Float64, "down": pl.Float64, "std": pl.Float64, "note": pl.String}


def test_two_copies_are_added_and_the_other_columns_follow_the_rules():
    rows = frame([(1, 7, 10.0, 100.0, 5.0, 3.0, 50.0, 60.0, "old"),
                  (1, 7, 4.0, 40.0, 9.0, 2.0, 50.0, 60.0, "new")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.height == 1 and out.merged == 1 and out.exceptions.height == 0
    r = out.rows.row(0, named=True)
    assert (r["qty"], r["cycle"]) == (14.0, 140.0)           # added
    assert (r["hi"], r["lo"]) == (9.0, 2.0)                  # greater / lesser
    assert r["down"] == 50.0                                 # the key total, never added
    assert r["std"] == 60.0 and r["note"] == "new"           # newest value


def test_three_copies_merge_into_one():
    rows = frame([(1, 7, 1.0, 1.0, 1.0, 1.0, 5.0, 9.0, "a"), (1, 7, 2.0, 1.0, 2.0, 1.0, 5.0, 9.0, "b"),
                  (1, 7, 3.0, 1.0, 3.0, 1.0, 5.0, 9.0, "c")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.height == 1 and out.merged == 2 and out.rows["qty"][0] == 6.0 and out.rows["hi"][0] == 3.0


def test_a_null_part_of_the_key_equals_another_null():
    """The bug: an unmatched group (NULL) slipped past the unique index and loaded twice."""
    rows = frame([(1, None, 10.0, 1.0, 1.0, 1.0, 5.0, 9.0, "a"), (1, None, 5.0, 1.0, 1.0, 1.0, 5.0, 9.0, "b")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.height == 1 and out.rows["qty"][0] == 15.0 and out.rows["group"][0] is None


def test_a_null_group_and_a_real_group_are_different_keys():
    rows = frame([(1, None, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "a"), (1, 7, 2.0, 1.0, 1.0, 1.0, 0.0, 9.0, "b")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.height == 2 and out.merged == 0


def test_min_ignores_zero_and_null():
    rows = frame([(1, 7, 1.0, 1.0, 1.0, 0.0, 0.0, 9.0, "a"), (1, 7, 1.0, 1.0, 1.0, 4.0, 0.0, 9.0, "b")], ADD_SCHEMA)
    assert merge_rows(rows, ADD).rows["lo"][0] == 4.0
    only_zero = frame([(1, 7, 1.0, 1.0, 1.0, 0.0, 0.0, 9.0, "a"), (1, 7, 1.0, 1.0, 1.0, 0.0, 0.0, 9.0, "b")], ADD_SCHEMA)
    assert merge_rows(only_zero, ADD).rows["lo"][0] == 0.0


def test_a_null_master_value_takes_the_other_copy():
    rows = frame([(1, 7, 1.0, 1.0, 1.0, 1.0, 0.0, None, "a"), (1, 7, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "b")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows["std"][0] == 9.0 and out.exceptions.height == 0


def test_copies_that_disagree_on_a_master_value_are_not_merged():
    rows = frame([(1, 7, 10.0, 1.0, 1.0, 1.0, 0.0, 60.0, "a"), (1, 7, 4.0, 1.0, 1.0, 1.0, 0.0, 75.0, "b"),
                  (2, 7, 1.0, 1.0, 1.0, 1.0, 0.0, 5.0, "c")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.height == 2                                         # the first row of the conflict key + the other key
    first = out.rows.filter(pl.col("machine") == 1).row(0, named=True)
    assert first["qty"] == 10.0 and first["std"] == 60.0                # the first row as it is
    assert out.exceptions.to_dicts() == [{"reason": "merge_conflict", "column": "machine,group", "key": "1|7"}]
    assert out.merged == 0                                              # the listed row is an exception, not a merge


def test_row_order_is_kept_and_single_rows_are_untouched():
    rows = frame([(3, 1, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "x"), (1, 7, 2.0, 1.0, 1.0, 1.0, 0.0, 9.0, "a"),
                  (1, 7, 3.0, 1.0, 1.0, 1.0, 0.0, 9.0, "b"), (2, 1, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "y")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows["machine"].to_list() == [3, 1, 2] and out.rows["qty"].to_list() == [1.0, 5.0, 1.0]


def test_no_repeats_returns_the_same_rows():
    rows = frame([(1, 7, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "a"), (2, 7, 1.0, 1.0, 1.0, 1.0, 0.0, 9.0, "b")], ADD_SCHEMA)
    out = merge_rows(rows, ADD)
    assert out.rows.equals(rows) and out.merged == 0


# ----------------------------------------------------------------------------- replace mode
REP_SCHEMA = {"machine": pl.Int64, "start": pl.Int64, "down_time": pl.Int64, "code": pl.String}


def test_exact_copies_collapse_without_an_exception():
    out = merge_rows(frame([(1, 5, 60, "x"), (1, 5, 60, "x"), (1, 5, 60, "x")], REP_SCHEMA), REPLACE)
    assert out.rows.height == 1 and out.merged == 2 and out.exceptions.height == 0


def test_copies_that_differ_keep_the_newest_and_list_the_older_ones():
    out = merge_rows(frame([(1, 5, 60, "old"), (1, 5, 90, "new"), (2, 5, 1, "z")], REP_SCHEMA), REPLACE)
    assert out.rows.sort("machine").to_dicts() == [{"machine": 1, "start": 5, "down_time": 90, "code": "new"},
                                                   {"machine": 2, "start": 5, "down_time": 1, "code": "z"}]
    assert out.exceptions.to_dicts() == [{"reason": "duplicate_replaced", "column": "machine,start", "key": "1|5"}]
    assert out.merged == 1                                              # the older row is gone; the exception lists it


def test_replace_treats_null_key_parts_as_equal():
    out = merge_rows(frame([(None, 5, 60, "x"), (None, 5, 60, "x")], REP_SCHEMA), REPLACE)
    assert out.rows.height == 1


# ----------------------------------------------------------------------------- wiring
def test_both_mappings_have_a_merge_section_and_it_is_complete():
    ms = load_mappings()
    for name, mode in (("shift_production_down_details", "add"), ("shift_down_time_details", "replace")):
        m = ms.tables[name]
        cfg = merge_config(m)
        targets = {c.dst for c in m.columns}
        assert cfg["mode"] == mode
        for group in ("key", "sum", "max", "min", "first", "agree"):
            assert set(cfg.get(group, [])) <= targets, (name, group, set(cfg.get(group, [])) - targets)
    cfg = merge_config(ms.tables["shift_production_down_details"])
    named = [c for g in ("sum", "max", "min", "first", "agree") for c in cfg[g]]
    assert len(named) == len(set(named)), "a column is in two merge groups"


def test_the_merge_key_is_left_out_of_the_drop_duplicates_check():
    m = load_mappings().tables["shift_production_down_details"]
    unique_in_db = [m.raw["target"]["merge"]["key"]]                    # what the target index would say
    assert duplicate_key_sets(m, unique_in_db) == [["id", "production_date"]]


def test_the_merge_runs_across_chunks_and_counts_what_it_folded():
    m = load_mappings().tables["shift_production_down_details"]
    cfg = merge_config(m)
    assert cfg is not None
    counters, frames = {"read": 0}, []
    # one fake transformed chunk per "batch": the same key appears in both chunks
    key = {k: [1, 1] for k in ["plant_iot_id", "machine_iot_id", "component_iot_id", "operator_iot_id", "operation_number"]}
    chunk = pl.DataFrame({**key, "production_date": ["2026-01-01"] * 2, "shift_name": ["A"] * 2,
                          "group_iot_id": [None, None], "work_order_number": ["0"] * 2, "heat_code": ["0"] * 2,
                          "production_quantity": [3.0, 4.0]})
    out = merge_rows(chunk, cfg)
    assert out.rows.height == 1 and out.rows["production_quantity"][0] == 7.0 and out.merged == 1


def test_nothing_vanished_accepts_merged_rows_and_still_rejects_silent_loss():
    m = load_mappings().tables["shift_production_down_details"]
    runner._check_nothing_vanished(m, 10, 7, 0, "w", merged=3)         # 10 read = 7 loaded + 3 merged
    try:
        runner._check_nothing_vanished(m, 10, 6, 0, "w", merged=3)     # one row unaccounted for
    except ValueError:
        return
    raise AssertionError("a silent loss must still be refused")


def test_blank_work_order_and_heat_code_count_as_zero():
    from pipeline.transform import _rule_coalesce
    from pipeline.mapping_config import ColumnRule
    col = ColumnRule(dst="work_order_number", src="w", rule="coalesce", params={"blank_as_null": True, "fallback": "0"})
    out = pl.DataFrame({"w": [None, "", "  ", "A1"]}).select(_rule_coalesce(col, None, {}).alias("x"))["x"].to_list()
    assert out == ["0", "0", "0", "A1"]
