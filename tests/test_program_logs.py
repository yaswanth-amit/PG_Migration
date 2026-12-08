"""The two program log mappings (focas_core.program_change_logs, focas_core.program_upload_logs) run through the real
transform with their real YAML files: known / unknown / NULL machine and exact repeats. No database needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

from datetime import datetime

import polars as pl

from pipeline.mapping_config import load_mappings
from pipeline.lookups import LookupUse
from pipeline.target_schema import TargetColumn
from pipeline.transform import transform_batch, TransformContext

MACHINES = {LookupUse("machine_information", ("machine_id",), "iot_id"):
            pl.DataFrame({"machine_id": ["VMC-01"], "iot_id": pl.Series([7], dtype=pl.Int32)})}


class FakeLookups:
    def get(self, use):
        return MACHINES[use]


def col(name, pg_type, nullable=True, default=None):
    return TargetColumn(name=name, pg_type=pg_type, nullable=nullable, default_expr=default, generated=False)


def run(table, df, schema):
    m = load_mappings().tables[table]
    c = TransformContext(load_time=datetime(2026, 12, 8), target_schema=schema, lookups=FakeLookups(), references={})
    return transform_batch(df, m, c)


CHANGE_SCHEMA = {"id": col("id", "bigint", False, "nextval('focas_core.program_change_logs_id_seq'::regclass)"),
                 "machine_iot_id": col("machine_iot_id", "integer", False), "program_no": col("program_no", "text"),
                 "previous_data": col("previous_data", "text"), "changed_data": col("changed_data", "text"),
                 "changed_at": col("changed_at", "timestamp without time zone"), "changed_by": col("changed_by", "text")}

UPLOAD_SCHEMA = {"id": col("id", "bigint", False, "nextval('focas_core.program_upload_logs_id_seq'::regclass)"),
                 "machine_iot_id": col("machine_iot_id", "integer"), "program_no": col("program_no", "text"),
                 "updated_by": col("updated_by", "text"), "updated_ts": col("updated_ts", "timestamp without time zone"),
                 "event_type": col("event_type", "text")}


def test_program_change_logs_machine_lookup_and_repeats():
    t = datetime(2026, 12, 4, 18, 46, 58)
    df = pl.DataFrame({
        "IDD": [10, 11, 12, 13],
        "MachineID": ["VMC-01", "VMC-01", "MC-99", None],
        "ParameterID": ["O5588()", "O5588()", "O1()", "O2()"],
        "PreviousData": ["&$", "&$", "a", "b"],
        "ChangedData": ["12. G01 X99.5;&$", "12. G01 X99.5;&$", "c", "d"],
        "ChangedAt": [t, t, t, t],
        "ChangedBy": ["", "", "x", "y"],
    })
    r = run("program_change_logs", df, CHANGE_SCHEMA)
    assert r.rows.height == 1
    row = r.rows.row(0, named=True)
    assert row["machine_iot_id"] == 7 and row["program_no"] == "O5588()" and row["changed_by"] == ""
    assert "id" not in r.rows.columns and "IDD" not in r.rows.columns          # source row numbers are never migrated
    # every reason of a row is listed: the unknown machine is both dropped_no_parent and NULL in a NOT NULL column
    reasons = {k: sorted(g["reason"].to_list()) for (k,), g in r.exceptions.group_by("key")}
    assert sorted(reasons.values()) == [["dropped_no_parent", "null_in_not_null_column"],   # MC-99
                                        ["duplicate_key"],                                  # the repeat of IDD 10
                                        ["null_in_not_null_column"]]                        # NULL MachineID


def test_program_upload_logs_keeps_repeats_and_discards_an_unknown_or_null_machine():
    t = datetime(2026, 11, 30, 12, 5, 14)
    df = pl.DataFrame({
        "IDD": [1, 2, 3, 4],
        "MachineID": ["VMC-01", "VMC-01", "MC-99", None],
        "ProgramNo": ["O36()", "O36()", "O1()", "O2()"],
        "UpdatedBy": ["op", "op", "op", None],
        "UpdatedTS": [t, t, t, t],
        "Event": ["Upload", "Upload", "Upload", "Upload"],
    })
    r = run("program_upload_logs", df, UPLOAD_SCHEMA)
    assert r.rows.height == 2                                                 # the repeat loads, like the live function
    assert r.rows["machine_iot_id"].to_list() == [7, 7]
    assert r.rows["updated_by"].to_list() == ["op", "op"]                     # no 'pct' fallback
    assert r.rows["event_type"].to_list() == ["Upload"] * 2
    assert r.exceptions["reason"].to_list() == ["dropped_no_parent"] * 2      # the unknown machine and the NULL machine
