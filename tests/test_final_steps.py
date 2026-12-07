"""Final steps: SQL files that run on the target after every table has loaded."""
import logging
from contextlib import contextmanager

import pytest

from pipeline.final_steps import FinalStep, load_final_steps, run_final_steps
from pipeline.mapping_config import load_mappings

LOG = logging.getLogger("test")


class Cursor:
    rowcount = 3


class FakeConn:
    def __init__(self, fail_on=None):
        self.executed, self.commits, self.rollbacks, self.savepoints, self.fail_on = [], 0, 0, 0, fail_on

    def execute(self, sql):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("boom")
        self.executed.append(sql)
        return Cursor()

    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1

    @contextmanager
    def transaction(self):
        self.savepoints += 1
        yield


def steps():
    return [FinalStep("10_a", ["t1"], "UPDATE a"), FinalStep("20_b", ["t1", "t2"], "UPDATE b")]


def test_the_shipped_steps_name_mapped_tables_and_run_in_order():
    found = load_final_steps()
    assert [s.name for s in found] == sorted(s.name for s in found) and len(found) == 3
    tables = load_mappings().tables
    for s in found:
        assert all(t in tables for t in s.requires), s.name
    assert found[-1].name.endswith("daywise_summary")        # the day rows are built from the shift rows, so they come last


def test_a_step_without_a_requires_line_is_refused(tmp_path):
    (tmp_path / "x.sql").write_text("UPDATE t SET a = 1;", encoding="utf-8")
    with pytest.raises(ValueError, match="requires"):
        load_final_steps(tmp_path)


def test_a_real_run_commits_each_step_and_skips_a_step_whose_table_is_missing():
    conn = FakeConn()
    out = run_final_steps(conn, steps(), {"t1"}, True, LOG, str)
    assert [(o.name, o.status) for o in out] == [("10_a", "completed"), ("20_b", "skipped")]
    assert "t2" in out[1].error and conn.executed == ["UPDATE a"] and conn.commits == 2 and out[0].rows == 3


def test_a_rehearsal_runs_inside_a_savepoint_and_commits_nothing():
    conn = FakeConn()
    out = run_final_steps(conn, steps(), {"t1", "t2"}, False, LOG, str)
    assert [o.status for o in out] == ["completed", "completed"]
    assert conn.savepoints == 2 and conn.commits == 0


def test_a_failing_step_is_reported_rolled_back_and_the_next_one_still_runs():
    conn = FakeConn(fail_on="UPDATE a")
    out = run_final_steps(conn, steps(), {"t1", "t2"}, True, LOG, str)
    assert [o.status for o in out] == ["failed", "completed"]
    assert conn.rollbacks == 1 and "boom" in out[0].error
