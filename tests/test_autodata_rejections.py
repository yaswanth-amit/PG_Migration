"""production_core.autodata_rejections mapping run through the real transform with the real YAML file. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime

import polars as pl

from pipeline.lookups import LookupUse
from pipeline.mapping_config import load_mappings, validate_mapping
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


INT = {n: "integer" for n in ("machine_iot_id", "component_iot_id", "operation_iot_id", "operator_iot_id", "rejection_code",
                              "rejection_quantity", "rejection_shift", "record_id")}
TEXT = ("flag", "workorder_number", "rejection_type", "serial_number", "heat_code", "supervisor_code",
        "component_interface_id", "operation_interface_id")
SCHEMA = {"id": col("id", "bigint", False, "nextval('x')"), **{n: col(n, t) for n, t in INT.items()},
          "created_at": col("created_at", "timestamp without time zone"),
          "rejection_date": col("rejection_date", "timestamp without time zone"), **{n: col(n, "text") for n in TEXT}}


class Lookups:
    def __init__(self, frames): self.frames = frames
    def get(self, use): return self.frames[use]


def i32(v): return pl.Series(v, dtype=pl.Int32)


def lookups(with_pct=True):
    emp_ids = ["10116", "pct"] if with_pct else ["10116"]
    return Lookups({
        LookupUse("machine_information", ("interface_id",), "iot_id"): pl.DataFrame({"interface_id": ["159"], "iot_id": i32([7])}),
        LookupUse("component_information", ("interface_id",), "iot_id"): pl.DataFrame({"interface_id": ["41010015"], "iot_id": i32([8])}),
        LookupUse("component_operation_pricing", ("machine_iot_id", "component_iot_id", "interface_id"), "iot_id"):
            pl.DataFrame({"machine_iot_id": i32([7]), "component_iot_id": i32([8]), "interface_id": ["60"], "iot_id": i32([9])}),
        LookupUse("employee_information", ("interface_id",), "iot_id"):
            pl.DataFrame({"interface_id": ["2111936", "1234"], "iot_id": i32([40, 80])}),
        LookupUse("employee_information", ("employee_id",), "iot_id"):
            pl.DataFrame({"employee_id": ["x", "pct"], "iot_id": i32([40, 80])}),
        LookupUse("rejection_code_information", ("interface_id",), "rejection_number"):
            pl.DataFrame({"interface_id": ["18", "037"], "rejection_number": i32([846, 876])}),
    })


def source():
    return pl.DataFrame({
        "mc": ["159", "159", "999"], "comp": ["41010015"] * 3, "opn": ["60"] * 3,
        "opr": ["2111936", "NOBODY", "2111936"],
        "Rejection_Code": ["18", "1456 <4SP_90_106 Dia stap mark>", "037"],
        "Rejection_Qty": [2, 1, 3],
        "CreatedTS": [datetime(2024, 7, 3, 7, 54)] * 3, "RejDate": [datetime(2024, 7, 2)] * 3,
        "RejShift": ["3", "2", "1"], "id": [1, 2, 3], "recordid": [9, 10, 11],
        "Flag": ["Rejection"] * 3, "WorkOrderNumber": ["0", None, "0"], "RejectionType": [None, "MachiningRejection", None],
        "SlNo": [None] * 3, "HeatCode": [None, "", "H1"], "SupervisorCode": [None] * 3,
    })


def run(frame, lk):
    m = load_mappings().tables["autodata_rejections"]
    return transform_batch(frame, m, TransformContext(load_time=datetime(2026, 12, 15), target_schema=SCHEMA, references={}, lookups=lk))


def test_the_mapping_is_valid_and_targets_the_right_table():
    m = load_mappings().tables["autodata_rejections"]
    assert (m.src_table, m.tgt_table) == ("AutodataRejections", "autodata_rejections")
    assert validate_mapping(m, set(load_mappings().tables)) == []


def test_codes_shift_flag_and_defaults_follow_the_live_code():
    r = run(source(), lookups())
    rows = r.rows.to_dicts()
    assert len(rows) == 2                                           # the row of machine 999 is dropped
    assert [x["rejection_shift"] for x in rows] == [3, 2]            # shift id, an integer
    assert [x["flag"] for x in rows] == ["rejection"] * 2            # lower case, as the live functions filter
    assert rows[0]["rejection_code"] == 846                          # interface id '18' -> the master's number
    assert rows[1]["rejection_code"] is None                         # free text instead of a code
    assert [x["workorder_number"] for x in rows] == ["0", "0"]
    assert [x["heat_code"] for x in rows] == ["0", "0"]              # NULL and '' become '0'
    assert [x["record_id"] for x in rows] == [9, 10]
    assert not {"id"} & set(r.rows.columns)


def test_an_unknown_operator_becomes_pct_and_an_unknown_machine_is_dropped_with_a_reason():
    r = run(source(), lookups())
    assert r.rows["operator_iot_id"].to_list() == [40, 80]           # 'NOBODY' -> pct
    assert r.exceptions.to_dicts() == [{"reason": "dropped_no_parent", "column": "machine_iot_id", "key": "3"}]   # the key is the source id of the dropped row
