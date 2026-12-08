"""focas_core.focas_tool_life_history mapping run through the real transform with the real YAML file. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime

import polars as pl

from pipeline.mapping_config import load_mappings
from pipeline.lookups import LookupUse
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext

I32 = pl.Int32
FRAMES = {
    LookupUse("machine_information", ("machine_id",), "iot_id"):
        pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([4], dtype=I32)}),
    LookupUse("component_information", ("interface_id",), "iot_id"):
        pl.DataFrame({"interface_id": ["5002"], "iot_id": pl.Series([9], dtype=I32)}),
    LookupUse("component_operation_pricing", ("machine_iot_id", "component_iot_id", "interface_id"), "iot_id"):
        pl.DataFrame({"machine_iot_id": pl.Series([4], dtype=I32), "component_iot_id": pl.Series([9], dtype=I32),
                      "interface_id": ["90"], "iot_id": pl.Series([77], dtype=I32)}),
}


class FakeLookups:
    def get(self, use):
        return FRAMES[use]


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


SCHEMA = {"id": col("id", "bigint", False, "nextval('x')"),
          "machine_iot_id": col("machine_iot_id", "integer", False),
          "component_interface_id": col("component_interface_id", "text", False),
          "component_iot_id": col("component_iot_id", "integer"),
          "operation_interface_id": col("operation_interface_id", "text", False),
          "operation_iot_id": col("operation_iot_id", "integer"),
          "tool_no": col("tool_no", "text", False), "tool_actual": col("tool_actual", "integer", False),
          "tool_target": col("tool_target", "integer", False), "spindle_type": col("spindle_type", "integer", False),
          "program_no": col("program_no", "integer", False),
          "cnc_timestamp": col("cnc_timestamp", "timestamp without time zone", False),
          "tool_use_order_number": col("tool_use_order_number", "integer"), "tool_info": col("tool_info", "integer"),
          "parts_count": col("parts_count", "integer"), "change_reason": col("change_reason", "integer")}


def test_ids_are_resolved_and_a_missing_component_keeps_its_interface_id():
    t = datetime(2026, 12, 2, 10, 0, 0)
    df = pl.DataFrame({
        "ID": [1, 2, 3], "MachineID": ["VMC-01", "VMC-01", "MC-99"],
        "ComponentID": ["5002", "1000", "5002"], "OperationID": ["90", "10", "90"], "ToolNo": ["T1", "T2", "T3"],
        "ToolActual": [5, 6, 7], "ToolTarget": [100, 100, 100], "SpindleType": [1, 1, 1], "ProgramNo": [9, 9, 9],
        "CNCTimeStamp": [t, t, t], "ToolUseOrderNumber": [1, None, 3], "ToolInfo": [0, 0, 0],
        "PartsCount": [10, 11, 12], "ChangeReason": [None, None, None]})
    m = load_mappings().tables["focas_tool_life_history"]
    r = transform_batch(df, m, TransformContext(load_time=datetime(2026, 12, 8), target_schema=SCHEMA,
                                                lookups=FakeLookups(), references={}))
    assert r.rows.height == 2 and "dropped_no_parent" in r.exceptions["reason"].to_list()
    assert r.rows["machine_iot_id"].to_list() == [4, 4]
    assert r.rows["component_iot_id"].to_list() == [9, None]          # component 1000 is not in the master: NULL, row kept
    assert r.rows["operation_iot_id"].to_list() == [77, None]
    assert r.rows["component_interface_id"].to_list() == ["5002", "1000"]   # the interface ids stay as stored
    assert r.rows["operation_interface_id"].to_list() == ["90", "10"]
    assert r.rows["tool_use_order_number"].to_list() == [1, None]
    assert "id" not in r.rows.columns and "ID" not in r.rows.columns
