"""focas_core.focas_cycle_details and focas_core.focas_programwise_target mappings run through the real transform with the
real YAML files. No database needed."""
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

LOAD_TIME = datetime(2026, 12, 8)


class FakeLookups:
    def get(self, use):
        assert use == LookupUse("machine_information", ("machine_id",), "iot_id")
        return pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([4], dtype=pl.Int32)})


def col(name, pg_type, nullable=True, default=None, generated=False):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=generated)


def run(table, df, schema):
    return transform_batch(df, load_mappings().tables[table],
                           TransformContext(load_time=LOAD_TIME, target_schema=schema, lookups=FakeLookups(), references={}))


CYCLE_SCHEMA = {"id": col("id", "bigint", False, None, True), "machine_iot_id": col("machine_iot_id", "integer", False),
                "machine_id": col("machine_id", "text", False), "program_no": col("program_no", "text", False, "''::text"),
                "cycle_time_sec": col("cycle_time_sec", "numeric(12,2)", False, "0"),
                "cnc_timestamp": col("cnc_timestamp", "timestamp without time zone", False),
                "batch_ts": col("batch_ts", "timestamp without time zone"),
                "created_at": col("created_at", "timestamp without time zone", False, "now()")}

TARGET_SCHEMA = {"id": col("id", "bigint", False, None, True), "machine_iot_id": col("machine_iot_id", "integer", False),
                 "machine_id": col("machine_id", "text", False), "program_no": col("program_no", "text", False),
                 "target": col("target", "integer", False, "0"), "cycle_time_sec": col("cycle_time_sec", "numeric(12,2)", False, "0"),
                 "comment": col("comment", "text"), "updated_at": col("updated_at", "timestamp without time zone", False, "now()")}


def test_cycle_details_keeps_the_name_and_the_iot_id_and_lists_a_repeated_timestamp():
    t = datetime(2026, 12, 2, 10, 0, 0)
    df = pl.DataFrame({"ID": [1, 2, 3, 4], "MachineID": ["VMC-01", "VMC-01", "VMC-01", "MC-99"],
                       "ProgramNo": ["O1", "O1", "O1", "O1"], "CycleTime": [60, 61, 62, 63],
                       "CNCTimeStamp": [t, t, datetime(2026, 12, 2, 10, 5, 0), t], "BatchTS": [None, None, None, None]})
    r = run("focas_cycle_details", df, CYCLE_SCHEMA)
    assert r.rows.height == 2 and r.rows["machine_iot_id"].to_list() == [4, 4] and r.rows["machine_id"].to_list() == ["VMC-01"] * 2
    assert r.rows["cycle_time_sec"].to_list() == [Decimal("60.00"), Decimal("62.00")]     # the repeat of 10:00 (61 s) is not loaded
    assert {"dropped_no_parent", "duplicate_key"} <= set(r.exceptions["reason"].to_list())
    assert not {"id", "ID", "created_at"} & set(r.rows.columns)


def test_programwise_target_turns_a_null_target_and_cycle_time_into_zero_and_lists_a_repeat():
    df = pl.DataFrame({"MachineID": ["VMC-01", "VMC-01", "VMC-01", None],
                       "ProgramNo": ["O1", "O2", "O1", "O3"], "Target": [100, None, 5, 7],
                       "comment": ["a", None, "b", "c"], "Cycletime": [12.5, None, 1.0, 2.0]})
    r = run("focas_programwise_target", df, TARGET_SCHEMA)
    assert r.rows.height == 2 and r.rows["program_no"].to_list() == ["O1", "O2"]
    assert r.rows["target"].to_list() == [100, 0]
    assert r.rows["cycle_time_sec"].to_list() == [Decimal("12.50"), Decimal("0.00")]
    reasons = set(r.exceptions["reason"].to_list())
    assert {"duplicate_key", "null_in_not_null_column"} <= reasons
    assert not {"id", "updated_at"} & set(r.rows.columns)
