"""focas_core.alarm_master mapping run through the real transform with the real YAML file. No database needed."""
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


SCHEMA = {"id": col("id", "bigint", False, "nextval('x')"), "alarm_no": col("alarm_no", "bigint"),
          "flag": col("flag", "smallint"), "file_path": col("file_path", "text"), "description": col("description", "text"),
          "cause": col("cause", "text"), "solution": col("solution", "text"), "mtb": col("mtb", "text"),
          "address_tag": col("address_tag", "text"), "alarm_address": col("alarm_address", "text"),
          "updated_by": col("updated_by", "text"),
          "updated_at": col("updated_at", "timestamp without time zone", True, "CURRENT_TIMESTAMP")}


def test_every_column_is_copied_and_the_row_number_is_not():
    df = pl.DataFrame({"Slno": [1, 2], "AlarmNo": [1000, 1000], "Flag": pl.Series([1, 0], dtype=pl.Int16),
                       "FilePath": ["a.pdf", None], "Description": ["Spindle", "Spindle"], "Cause": ["c", None],
                       "Solution": ["s", None], "MTB": ["FANUC", "SIEMENS"], "AddressTag": ["A1", None],
                       "AlarmAddress": ["R100", None]})
    m = load_mappings().tables["alarm_master"]
    r = transform_batch(df, m, TransformContext(load_time=datetime(2026, 12, 8), target_schema=SCHEMA, references={}))
    assert r.exceptions.height == 0 and r.rows.height == 2          # no key: a repeated alarm_no with another MTB is fine
    assert r.rows["mtb"].to_list() == ["FANUC", "SIEMENS"] and r.rows["flag"].to_list() == [1, 0]
    assert r.rows["alarm_address"].to_list() == ["R100", None]
    assert r.rows["updated_by"].to_list() == ["pct", "pct"]                        # no source column: constant 'pct'
    assert not {"id", "Slno", "updated_at"} & set(r.rows.columns)                  # the database defaults apply
