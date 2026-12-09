"""focas_core.focas_spindle_info mapping run through the real transform with the real YAML file. No database needed."""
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


class FakeLookups:
    def get(self, use):
        assert use == LookupUse("machine_information", ("machine_id",), "iot_id")
        return pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([4], dtype=pl.Int32)})


def col(name, pg_type, nullable=True, generated=False):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=None, generated=generated)


SCHEMA = {"id": col("id", "bigint", False, True), "machine_iot_id": col("machine_iot_id", "integer"),
          "cnc_timestamp": col("cnc_timestamp", "timestamp without time zone", False),
          "spindle_speed": col("spindle_speed", "numeric(18,4)"), "spindle_load": col("spindle_load", "numeric(18,4)"),
          "temperature": col("temperature", "numeric(18,4)"), "feed_rate": col("feed_rate", "numeric(18,4)"),
          "program_no": col("program_no", "text"), "tool_no": col("tool_no", "text"),
          "spindle_tarque": col("spindle_tarque", "numeric(18,4)"), "axis_no": col("axis_no", "text")}


def test_the_three_axis_rows_of_one_timestamp_all_load_and_an_unknown_machine_is_dropped():
    t = datetime(2026, 12, 4, 13, 0, 28)
    dec = lambda *v: pl.Series([None if x is None else Decimal(str(x)) for x in v], dtype=pl.Decimal(18, 3))   # pyodbc returns Decimal
    df = pl.DataFrame({"Id": [1, 2, 3, 4], "MachineId": ["VMC-01", "VMC-01", "VMC-01", "MC-99"],
                       "CNCTimeStamp": [t, t, t, t], "SpindleSpeed": pl.Series([5995, 0, 1, 2], dtype=pl.Decimal(18, 0)),
                       "SpindleLoad": dec(1.5, 2.25, None, 0), "Temperature": dec(30, 31, 32, 33),
                       "FeedRate": dec(100, 0, 0, 0), "ProgramNo": ["O1", "O1", None, "O1"], "ToolNo": ["T1", "T1", None, "T1"],
                       "SpindleTarque": dec(0.5, 0, 0, 0), "AxisNo": ["Spindle", "X", "Z", "X"]})
    m = load_mappings().tables["focas_spindle_info"]
    r = transform_batch(df, m, TransformContext(load_time=datetime(2026, 12, 8), target_schema=SCHEMA,
                                                lookups=FakeLookups(), references={}))
    assert r.rows.height == 3 and r.rows["axis_no"].to_list() == ["Spindle", "X", "Z"]      # same timestamp, three axes
    assert r.rows["machine_iot_id"].to_list() == [4, 4, 4]
    assert r.rows["spindle_speed"].to_list() == [Decimal("5995.0000"), Decimal("0.0000"), Decimal("1.0000")]
    assert r.rows["spindle_load"].to_list() == [Decimal("1.5000"), Decimal("2.2500"), None]
    assert r.rows["spindle_tarque"].to_list()[0] == Decimal("0.5000")
    assert r.exceptions["reason"].to_list().count("dropped_no_parent") >= 1
    assert not {"id", "Id"} & set(r.rows.columns)
