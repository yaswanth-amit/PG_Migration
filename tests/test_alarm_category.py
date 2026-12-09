"""focas_core.alarm_category mapping run through the real transform with the real YAML file. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime

import polars as pl

from pipeline.mapping_config import load_mappings
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


SCHEMA = {"id": col("id", "integer", False, "nextval('x')"), "alarm_group_no": col("alarm_group_no", "integer", False),
          "name": col("name", "text", False), "updated_by": col("updated_by", "text"),
          "updated_at": col("updated_at", "timestamp without time zone", True, "CURRENT_TIMESTAMP")}


def test_alarm_no_becomes_alarm_group_no_and_equal_names_are_both_loaded():
    df = pl.DataFrame({"AlarmNo": pl.Series([0, 16, 19], dtype=pl.Int16),
                       "Name": ["Parameter switch on (SW)", "PMC Error(PC)", "PMC Error(PC)"]})
    m = load_mappings().tables["alarm_category"]
    r = transform_batch(df, m, TransformContext(load_time=datetime(2026, 12, 8), target_schema=SCHEMA, references={}))
    assert r.exceptions.height == 0 and r.rows.height == 3
    assert r.rows["alarm_group_no"].to_list() == [0, 16, 19] and r.rows["alarm_group_no"].dtype == pl.Int32
    assert r.rows["name"].to_list()[0] == "Parameter switch on (SW)"
    assert r.rows["updated_by"].to_list() == ["pct"] * 3
    assert not {"id", "updated_at"} & set(r.rows.columns)
