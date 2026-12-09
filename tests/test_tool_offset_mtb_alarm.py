"""focas_core.tool_offset_history and focas_core.mtb_alarm_master mappings run through the real transform with the real YAML
files, and the 'not_in' form of a rule's when-condition. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime
from decimal import Decimal

import polars as pl

from pipeline.mapping_config import load_mappings, ColumnRule
from pipeline.lookups import LookupUse
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext, _apply_when


class FakeLookups:
    def get(self, use):
        assert use == LookupUse("machine_information", ("machine_id",), "iot_id")
        return pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([4], dtype=pl.Int32)})


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


def run(table, df, schema, lookups=None):
    return transform_batch(df, load_mappings().tables[table],
                           TransformContext(load_time=datetime(2026, 12, 8), target_schema=schema, lookups=lookups, references={}))


def test_when_not_in_applies_to_every_other_row_a_null_included():
    df = pl.DataFrame({"t": ["Wear", "Geom", None, ""], "v": [1, 2, 3, 4]})
    rule = ColumnRule(dst="x", src="v", rule="copy", params={"when": {"column": "t", "not_in": ["Geom"]}})
    assert df.select(_apply_when(pl.col("v"), rule))["v"].to_list() == [1, None, 3, 4]
    rule = ColumnRule(dst="x", src="v", rule="copy", params={"when": {"column": "t", "in": ["Geom"]}})
    assert df.select(_apply_when(pl.col("v"), rule))["v"].to_list() == [None, 2, None, None]


OFFSET_SCHEMA = {"id": col("id", "bigint", False, "nextval('x')"), "machine_iot_id": col("machine_iot_id", "integer", False),
                 "machine_timestamp": col("machine_timestamp", "timestamp without time zone"),
                 "program_number": col("program_number", "text"), "tool_no": col("tool_no", "integer"),
                 "tool_sequence_num": col("tool_sequence_num", "integer"),
                 "cutting_time": col("cutting_time", "double precision"), "tool_usage_time": col("tool_usage_time", "double precision"),
                 "offset_no": col("offset_no", "integer"), "machine_mode": col("machine_mode", "text"),
                 "offset_type": col("offset_type", "text"),
                 "created_at": col("created_at", "timestamp without time zone", False, "now()"),
                 **{f"{k}_offset_{i}": col(f"{k}_offset_{i}", "numeric(10,3)") for k in ("wear", "geometry") for i in range(1, 5)}}


def test_a_geometry_row_moves_its_values_from_the_wear_columns_to_the_geometry_columns():
    t = datetime(2026, 12, 7, 10, 24, 53)
    n = None
    df = pl.DataFrame({
        "ID": [1, 2, 3, 4, 5], "MachineID": ["VMC-01"] * 4 + ["MC-99"],
        "MachineTimeStamp": [t] * 5, "ProgramNumber": ["O5588"] * 5, "ToolNo": [0] * 5, "ToolSequenceNum": [n] * 5,
        "CuttingTime": [n] * 5, "ToolUsageTime": [n] * 5, "OffsetNo": [1, 1, 2, 3, 1],
        "WearOffsetX": [-0.001, 1.0, 5.0, 6.0, 7.0], "WearOffsetZ": [0.022, 1.5, 5.5, 6.5, 7.5],
        "WearOffsetR": [0.035, 0.063, 0.5, 0.6, 0.7], "WearOffsetT": [3.0, 3.0, 0.0, 1.0, 2.0],
        "GeometryOffsetX": [n] * 5, "GeometryOffsetZ": [n] * 5, "GeometryOffsetR": [n] * 5, "GeometryOffsetT": [n] * 5,
        "MachineMode": ["MEM"] * 5, "OffsetType": ["Wear", "Geom", "", None, "Wear"]})
    r = run("tool_offset_history", df, OFFSET_SCHEMA, FakeLookups())
    rows = r.rows.to_dicts()                                  # the rows keep the source order
    assert len(rows) == 4 and "dropped_no_parent" in r.exceptions["reason"].to_list()
    wear, geom, blank, none = rows
    assert (wear["wear_offset_1"], wear["wear_offset_2"], wear["wear_offset_4"]) == (Decimal("-0.001"), Decimal("0.022"), Decimal("3.000"))
    assert wear["geometry_offset_1"] is None and wear["offset_type"] == "Wear"
    assert geom["geometry_offset_1"] == Decimal("1.000") and geom["geometry_offset_3"] == Decimal("0.063")
    assert geom["wear_offset_1"] is None and geom["wear_offset_4"] is None and geom["offset_type"] == "Geom"
    assert blank["offset_type"] == none["offset_type"] == "UNKNOWN"                    # like the live COALESCE(NULLIF(x, ''), 'UNKNOWN')
    assert blank["wear_offset_1"] == Decimal("5.000") and none["geometry_offset_1"] is None      # an unknown type keeps its values in the wear columns
    assert not {"id", "ID", "created_at"} & set(r.rows.columns)


def test_mtb_alarm_master_copies_the_columns_and_a_null_flag_is_false():
    schema = {"id": col("id", "bigint", False, "nextval('x')"), "mtb": col("mtb", "text"), "alarm_no": col("alarm_no", "bigint"),
              "is_critical": col("is_critical", "boolean", True, "false"), "updated_by": col("updated_by", "text"),
              "updated_at": col("updated_at", "timestamp without time zone", True, "CURRENT_TIMESTAMP")}
    df = pl.DataFrame({"MTB": ["FANUC", "FANUC"], "AlarmNo": [100, 200], "IsCritical": [True, None]})
    r = run("mtb_alarm_master", df, schema)
    assert r.exceptions.height == 0 and r.rows["is_critical"].to_list() == [True, False]
    assert r.rows["mtb"].to_list() == ["FANUC", "FANUC"] and r.rows["alarm_no"].to_list() == [100, 200]
    assert r.rows["updated_by"].to_list() == ["pct", "pct"]
