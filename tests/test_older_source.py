"""An older source database (no HeatCode / ShiftStart / ShiftEnd). No database is used."""
from datetime import datetime

import polars as pl

from pipeline import runner
from pipeline.down_aggregate import DownAggregate
from pipeline.mapping_config import load_mappings
from pipeline.transform import TransformContext, TransformResult, duplicate_key_sets

MS = load_mappings()


def test_a_key_column_missing_from_the_down_table_leaves_the_key_and_the_extra_row_columns_are_cut():
    config = MS.tables["shift_production_down_details"].raw["down_aggregate"]
    down = {c.lower() for c in config["key"].values() if c != "HeatCode"} | {"downid"}
    fitted = DownAggregate.fit_to_source(config, down, None)
    assert "HeatCode" not in fitted["key"] and "WorkOrderNumber" in fitted["key"]
    assert fitted["extra_row_columns"] == {}                       # ShiftStart / ShiftEnd are not in this down table
    assert "HeatCode" in config["key"] and config["extra_row_columns"]   # the mapping itself is not changed
    sql = DownAggregate.build_select_sql(fitted, down | {"prodeffy", "thresholdfromco"})
    assert "HeatCode" not in sql and "ShiftStart" not in sql


def test_a_key_column_missing_from_the_production_table_leaves_the_key_too():
    config = MS.tables["shift_production_down_details"].raw["down_aggregate"]
    everything = {c.lower() for c in DownAggregate.read_columns(config)}
    production = {p.lower() for p in config["key"] if p != "HeatCode"}
    assert "HeatCode" not in DownAggregate.fit_to_source(config, everything, production)["key"]
    assert DownAggregate.fit_to_source(config, everything, None) is config          # a complete source changes nothing


def test_a_column_the_target_fills_with_a_constant_default_does_not_count_in_the_duplicate_check():
    m = MS.tables["shift_down_time_details"]
    full = duplicate_key_sets(m)
    cut = duplicate_key_sets(m, None, frozenset({"heat_code"}))
    assert any("heat_code" in k for k in full) and not any("heat_code" in k for k in cut)
    assert [k for k in cut if "start_time" in k]                                    # the rest of the key stays


def test_two_rows_that_differ_only_in_a_defaulted_column_are_a_duplicate_not_a_database_error():
    m = MS.tables["shift_down_time_details"]
    ctx = TransformContext(load_time=datetime(2026, 1, 1), target_schema={}, default_filled=frozenset({"heat_code"}))
    seen = runner.SeenKeys(m, ctx)
    keys = [k for k in duplicate_key_sets(m, None, ctx.default_filled) if "start_time" in k][0]
    rows = pl.DataFrame({k: [1, 1] for k in keys})                                  # the same key twice
    empty = pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})
    out = seen.filter(TransformResult(rows=rows.head(1), exceptions=empty))
    again = seen.filter(TransformResult(rows=rows.tail(1), exceptions=empty))
    assert out.rows.height == 1 and again.rows.height == 0 and again.exceptions.height >= 1


def test_a_row_that_starts_after_it_ends_is_an_exception_and_the_others_load():
    """One autodata row with msttime after ndtime made Postgres reject its whole window (SQLSTATE 22000)."""
    from pipeline.target_schema import TargetColumn
    from pipeline.transform import transform_batch
    m = MS.tables["autodata"]
    assert m.raw["target"]["not_after"] == [["mst_time", "nd_time"]]
    schema = {c.dst: TargetColumn(c.dst, "timestamp without time zone" if c.dst in ("mst_time", "nd_time", "st_time") else "text", True)
              for c in m.columns}
    small = type(m)(**{**m.__dict__, "columns": [c for c in m.columns if c.dst in ("st_time", "nd_time", "mst_time")]})
    batch = pl.DataFrame({"sttime": [datetime(2025, 11, 1, 2, 9, 45), datetime(2025, 11, 1, 3, 0, 0)],
                          "ndtime": [datetime(2025, 11, 1, 2, 10, 21), datetime(2025, 11, 1, 3, 1, 0)],
                          "msttime": [datetime(2025, 11, 1, 2, 39, 18), datetime(2025, 11, 1, 3, 0, 0)]})
    r = transform_batch(batch, small, TransformContext(load_time=datetime(2026, 1, 1), target_schema=schema))
    assert r.rows.height == 1 and r.exceptions["reason"].to_list() == ["start_after_end"]


def test_a_reference_table_missing_from_the_source_is_an_empty_stand_in_and_the_run_goes_on():
    from types import SimpleNamespace
    from unittest import mock
    import logging
    from pipeline import extract as ex
    from pipeline import runner
    names = ["autodata", "down_code_information"]
    assert "PredefinedDownCodeInfo" in runner._reference_tables(MS, names)
    assert "DownId" in runner._reference_columns(MS, "PredefinedDownCodeInfo")
    with mock.patch.object(runner, "table_exists", lambda conn, name, schema="dbo": False), \
         mock.patch.object(ex, "extract_reference_table", side_effect=AssertionError("must not be read")):
        refs = runner._read_references(MS, names, object(), logging.getLogger("t"))
    assert refs["PredefinedDownCodeInfo"].height == 0 and "DownId" in refs["PredefinedDownCodeInfo"].columns
    with mock.patch.object(runner, "table_exists", lambda conn, name, schema="dbo": True), \
         mock.patch.object(ex, "extract_reference_table", lambda conn, name: pl.DataFrame({"DownId": ["a"]})):
        assert runner._read_references(MS, names, object(), logging.getLogger("t"))["PredefinedDownCodeInfo"].height == 1


def test_prod_effy_uses_the_row_column_when_the_source_has_it_else_the_down_code_lookup():
    from pipeline.schema_adapt import adapt_to_source
    m = MS.tables["shift_down_time_details"]
    base = {c.src.lower() for c in m.columns if c.src and c.rule != "lookup"} | {"downid"}

    def rules(source_columns):
        adapted, adaptation = adapt_to_source(m, source_columns, None)
        return {c.dst: (c.rule, c.src) for c in adapted.columns if c.dst in ("prod_effy", "threshold_from_co")}, adaptation

    with_row, note = rules(base | {"prodeffy", "thresholdfromco"})
    assert with_row == {"prod_effy": ("bool", "prodeffy"), "threshold_from_co": ("bool", "ThresholdfromCO")}
    assert any("prodeffy" in n for n in note.notes)
    without_row, _ = rules(base)
    assert without_row == {"prod_effy": ("lookup", "DownID"), "threshold_from_co": ("lookup", "DownID")}
    only_one, _ = rules(base | {"prodeffy"})                              # decided per column
    assert only_one["prod_effy"] == ("bool", "prodeffy") and only_one["threshold_from_co"][0] == "lookup"
    assert "direct_if_present" not in [c for c in adapt_to_source(m, base, None)[0].columns if c.dst == "prod_effy"][0].params
    assert not any(c.dst in ("prod_effy", "threshold_from_co") for c in adapt_to_source(m, None, None)[0].columns if c.rule != "lookup")
