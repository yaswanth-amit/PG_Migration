"""Focas_AlarmHistory is split over alarm_history (AlarmGroupNo <> 9999) and operator_message_info (AlarmGroupNo = 9999)
by the fixed row condition source.filter. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime

import polars as pl

from pipeline import extract
from pipeline.mapping_config import load_mappings
from pipeline.lookups import LookupUse
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext

T = load_mappings().tables


class Cursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, *params):
        self.log.append((sql, params))

    def fetchone(self):
        return (3,) if "COUNT" in self.log[-1][0] else (None, None)

    def close(self):
        pass


class Conn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return Cursor(self.log)


def test_the_two_targets_read_opposite_rows_of_the_same_source():
    a, o = extract.build_select_sql(T["alarm_history"]), extract.build_select_sql(T["operator_message_info"])
    assert "FROM [dbo].[Focas_AlarmHistory] AS a WHERE (a.[AlarmGroupNo] IS NULL OR a.[AlarmGroupNo] <> 9999)" in a
    assert "FROM [dbo].[Focas_AlarmHistory] AS a WHERE (a.[AlarmGroupNo] = 9999)" in o


def test_the_filter_is_in_the_row_count_and_the_date_range_and_joins_a_window_with_and():
    conn = Conn()
    assert extract.count_source_rows(conn, T["operator_message_info"]) == 3
    extract.source_time_range(conn, T["alarm_history"], "AlarmTime")
    extract.count_source_rows(conn, T["alarm_history"], "[AlarmTime] >= ?", (1,))
    sqls = [s for s, _ in conn.log]
    assert sqls[0].endswith("WHERE (a.[AlarmGroupNo] = 9999)")
    assert sqls[1].endswith("WHERE (a.[AlarmGroupNo] IS NULL OR a.[AlarmGroupNo] <> 9999)")
    assert sqls[2].endswith("WHERE (a.[AlarmGroupNo] IS NULL OR a.[AlarmGroupNo] <> 9999) AND ([AlarmTime] >= ?)")


def test_a_mapping_without_a_filter_is_unchanged():
    assert " WHERE " not in extract.build_select_sql(T["customer_information"])


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


class FakeLookups:
    def get(self, use):
        assert use == LookupUse("machine_information", ("machine_id",), "iot_id")
        return pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([4], dtype=pl.Int32)})


def run(table, df, schema):
    return transform_batch(df, T[table], TransformContext(load_time=datetime(2026, 12, 8), target_schema=schema,
                                                         lookups=FakeLookups(), references={}))


def source_rows():
    t = datetime(2026, 12, 4, 15, 15, 25)
    return pl.DataFrame({"ID": [1, 2, 3], "MachineID": ["VMC-01", "VMC-01", "MC-99"], "AlarmNo": [2200, 2200, 5],
                         "AlarmGroupNo": [9999, 9999, 9999], "AlarmMSG": ["CHECK CNC", "CHECK CNC", "x"],
                         "AlarmTime": [t, t, t]})


def test_alarm_history_copies_the_alarm_and_drops_an_unknown_machine():
    schema = {"id": col("id", "bigint", False, "nextval('x')"), "alarm_no": col("alarm_no", "bigint"),
              "alarm_group_no": col("alarm_group_no", "bigint"), "machine_iot_id": col("machine_iot_id", "integer"),
              "alarm_msg": col("alarm_msg", "text"), "alarm_time": col("alarm_time", "timestamp without time zone")}
    df = source_rows().with_columns(pl.Series("AlarmGroupNo", [1, 1, 1]))
    df = df.with_columns(pl.Series("AlarmMSG", ["OT0", "OT1", "x"]))
    r = run("alarm_history", df, schema)
    assert r.rows["machine_iot_id"].to_list() == [4, 4] and r.rows["alarm_no"].to_list() == [2200, 2200]
    assert r.rows["alarm_group_no"].to_list() == [1, 1] and r.rows["alarm_msg"].to_list() == ["OT0", "OT1"]
    assert "dropped_no_parent" in r.exceptions["reason"].to_list()


def test_operator_message_info_gets_the_numbers_as_text_and_repeats_are_listed():
    schema = {"id": col("id", "bigint", False, "nextval('x')"), "machine_iot_id": col("machine_iot_id", "integer"),
              "alarm_no": col("alarm_no", "text"), "alarm_group_no": col("alarm_group_no", "text"),
              "alarm_message": col("alarm_message", "text"), "alarm_time": col("alarm_time", "timestamp without time zone")}
    r = run("operator_message_info", source_rows(), schema)
    assert r.rows.height == 1                                   # the repeat and the unknown machine are not loaded
    row = r.rows.row(0, named=True)
    assert row["alarm_no"] == "2200" and row["alarm_group_no"] == "9999" and row["alarm_message"] == "CHECK CNC"
    assert {"dropped_no_parent", "duplicate_key"} <= set(r.exceptions["reason"].to_list())
