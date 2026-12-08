"""The two predictive maintenance mappings (focas_core.focas_predictive_maintenance_master / _history) run through the real
transform with their real YAML files. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime
from decimal import Decimal

import polars as pl

from pipeline.mapping_config import load_mappings
from pipeline.lookups import LookupUse
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext

LOAD_TIME = datetime(2026, 12, 8, 9, 0, 0)
MACHINES = {LookupUse("machine_information", ("machine_id",), "iot_id"):
            pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([7], dtype=pl.Int32)})}


class FakeLookups:
    def get(self, use):
        return MACHINES[use]


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


def run(table, df, schema):
    m = load_mappings().tables[table]
    c = TransformContext(load_time=LOAD_TIME, target_schema=schema, lookups=FakeLookups(), references={})
    return transform_batch(df, m, c)


def test_master_copies_every_column_and_stamps_created_at():
    schema = {"machine_mtb": col("machine_mtb", "text", False), "alarm_no": col("alarm_no", "integer", False),
              "alarm_description": col("alarm_description", "text"), "duration_type": col("duration_type", "text"),
              "duration_in": col("duration_in", "text"), "target_d_location": col("target_d_location", "integer"),
              "current_value_d_location": col("current_value_d_location", "integer"),
              "is_enabled": col("is_enabled", "boolean"), "updated_at": col("updated_at", "timestamp without time zone"),
              "created_at": col("created_at", "timestamp without time zone")}
    df = pl.DataFrame({"MTB": ["AMS", "AMS"], "AlarmNo": [1150, 1155], "AlarmDesc": ["Lube", "Filter"],
                       "DurationType": ["Hours", None], "DurationIn": ["D", None],
                       "TargetDLocation": [100, 102], "CurrentValueDLocation": [101, 103], "IsEnabled": [True, False]})
    r = run("focas_predictive_maintenance_master", df, schema)
    assert r.exceptions.height == 0 and r.rows.height == 2
    row = r.rows.row(0, named=True)
    assert row["machine_mtb"] == "AMS" and row["alarm_no"] == 1150 and row["is_enabled"] is True
    assert row["target_d_location"] == 100 and row["current_value_d_location"] == 101
    assert row["created_at"] == LOAD_TIME and "updated_at" not in r.rows.columns


def test_history_resolves_the_machine_and_drops_an_unknown_one():
    schema = {"id": col("id", "bigint", False, "nextval('x')"), "machine_iot_id": col("machine_iot_id", "integer", False),
              "alarm_no": col("alarm_no", "integer", False), "target_value": col("target_value", "numeric(18,2)"),
              "actual_value": col("actual_value", "numeric(18,2)"),
              "cnc_timestamp": col("cnc_timestamp", "timestamp without time zone", False),
              "created_at": col("created_at", "timestamp without time zone", False, "now()")}
    t = datetime(2026, 12, 7, 10, 3, 22)
    df = pl.DataFrame({"MachineId": ["VMC-01", "VMC-01", "MC-99"], "AlarmNo": [1150, 1155, 1],
                       "TargetValue": [Decimal("27.00"), Decimal("500.00"), Decimal("1.00")],
                       "ActualValue": [Decimal("0.00"), Decimal("0.00"), Decimal("0.00")], "TimeStamp": [t, t, t]})
    r = run("focas_predictive_maintenance_history", df, schema)
    assert r.rows.height == 2
    assert r.rows["machine_iot_id"].to_list() == [7, 7] and r.rows["alarm_no"].to_list() == [1150, 1155]
    assert r.rows["target_value"].to_list() == [Decimal("27.00"), Decimal("500.00")]
    assert r.rows["cnc_timestamp"].to_list() == [t, t]
    assert "id" not in r.rows.columns and "created_at" not in r.rows.columns      # written by the database
    assert "dropped_no_parent" in r.exceptions["reason"].to_list()
