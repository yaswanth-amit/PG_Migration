"""Offline tests for runner.py. Extract, transform, load and the databases are replaced by recording fakes,
so these tests check the runner's own logic. No database is touched.
Run with:  python test_runner.py     (or: pytest test_runner.py)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

import tempfile
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import polars as pl

from pipeline import maxtime as mt
from pipeline import down_aggregate as da
from pipeline import batching
from pipeline import extract as ex
from pipeline import load as ld
from pipeline import log_setup
from pipeline import runner
from pipeline import tracking
from pipeline.mapping_config import load_mappings
from pipeline.transform import TransformResult

MS = load_mappings()
COP = "component_operation_pricing"
AUTODATA_PARENTS = {"machine_information", "component_information", COP, "employee_information",
                    "down_code_information", "shift_details"}
JAN1, JAN16, JAN31 = datetime(2026, 1, 1), datetime(2026, 1, 16), datetime(2026, 1, 31)


class FakeTgt:
    def __init__(self):
        self.events = []

    def commit(self):
        self.events.append("commit")

    def rollback(self):
        self.events.append("rollback")

    def execute(self, query):
        self.events.append("execute")

    @contextmanager
    def transaction(self):
        self.events.append("savepoint")
        try:
            yield
        except Exception:
            self.events.append("savepoint_rollback")
            raise
        self.events.append("release")


class RecordingTracker:
    def __init__(self, completed=(), windows=()):
        self.calls = []
        self._completed = set(completed)
        self._windows = set(windows)

    def completed_tables(self):
        return set(self._completed)

    def completed_windows(self, table):
        return set(self._windows)

    def start_run(self, mode, tables, source_db, target_db, note=None):
        self.calls.append(("start_run", mode, list(tables)))
        return "RUN1"

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name,) + args)
        return record

    def names(self):
        return [c[0] for c in self.calls]

    def of(self, name):
        return [c for c in self.calls if c[0] == name]


class Harness:
    """Patches everything the runner talks to and records what happened."""

    def __init__(self, fail_table=None, fail_window=None, rows_loaded=None, combined_count=6,
                 fail_references=False):
        self.loaded = []            # (table, kwargs)
        self.windows_loaded = []    # (window_no, start, end, rehearse)
        self.checked_target = []            # tables whose target was looked at before a fresh start
        self.target_rows = False            # does the target already hold rows?
        self.outside = (0, None, None)      # rows no window of a full reload would delete: (count, earliest, latest)
        self.range_checks = []
        self.hook_calls = []
        self.fail_table, self.fail_window = fail_table, fail_window
        self.rows_loaded = rows_loaded
        self.combined_count = combined_count
        self.fail_references = fail_references
        self.icd_cycle_calls, self.logical_calls = [], []
        self.maxtime_frames = []
        self.down_loads = []
        self.source_spans = [(JAN1, JAN31)]  # (earliest, latest) per day that has rows in the source; None = cannot be read
        self.target_spans = []
        self.target_has_window = True       # does the target still hold rows of a window the history calls completed?
        self.tgt = FakeTgt()
        self.cache = mock.MagicMock()

    # ---- fakes
    def extract_batches(self, conn, m, where=None, params=(), batch_size=0, icd_lookback_seconds=None, prod_icd_cycles=None, down=None):
        def gen():
            yield pl.DataFrame({"x": [1, 2]})
        return gen()

    def transform_batch(self, batch, m, ctx):
        empty = pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})
        return TransformResult(rows=batch, exceptions=empty)

    def load_table(self, conn, m, ctx, results, **kwargs):
        if m.name == self.fail_table:
            raise RuntimeError("boom")
        rows = sum(r.rows.height for r in results)
        summary = ld.LoadSummary(table=m.name, rows_loaded=rows if self.rows_loaded is None else self.rows_loaded)
        self.loaded.append((m.name, kwargs))
        if kwargs.get("before_commit") and not kwargs.get("rehearse"):
            kwargs["before_commit"](conn, summary)
        return summary

    def load_window(self, conn, m, ctx, results, window_no, start, end, **kwargs):
        if window_no == self.fail_window:
            raise RuntimeError("window boom")
        rows = sum(r.rows.height for r in results)
        summary = ld.LoadSummary(table=m.name, rows_loaded=rows, rows_deleted=0)
        self.windows_loaded.append((window_no, start, end, kwargs.get("rehearse", False)))
        if kwargs.get("before_commit") and not kwargs.get("rehearse"):
            kwargs["before_commit"](conn, summary)
        return summary

    def count_source_rows(self, conn, m, where=None, params=()):
        if where is None:                                   # the whole table: only the windowed table is counted in windows
            return self.combined_count if m.name == "autodata" else 2
        return self.combined_count if " OR " in where else 2

    def write_table_result(self, conn, run_id, name, rows_read, rows_loaded, rows_excepted, misses=None, file=None):
        self.hook_calls.append(("table", name, rows_read, rows_loaded))

    def write_window_result(self, conn, run_id, name, number, rows_read, rows_loaded, rows_excepted):
        self.hook_calls.append(("window", number, rows_read, rows_loaded))

    def references(self, conn, name, *a, **k):
        if self.fail_references:
            raise RuntimeError("source offline")
        return pl.DataFrame({"DownId": ["NO_DATA"]})

    def window_has_rows(self, conn, m, start, end):
        return self.target_has_window

    def batch_prod_icd_cycles(self, conn, m, machines, start, end, lookback):
        self.icd_cycle_calls.append((list(machines), start, end, lookback))
        return pl.DataFrame()

    def logical_windows(self, conn, low, high, start=None, end=None, months=1, include_null_window=True):
        self.logical_calls.append((low, high, start, end, months))
        return ex.generate_windows(JAN1, datetime(2026, 1, 20), 15, include_null_window=include_null_window)

    def down_load(self, conn, config, start, end, production_columns=None):
        self.down_loads.append((config["source_table"], start, end))
        return da.DownAggregate.empty(config)

    def maxtime_write(self, tracker_self, conn):
        self.maxtime_frames.append(tracker_self.frame.clone() if tracker_self.frame is not None else None)
        return 0 if tracker_self.frame is None else tracker_self.frame.height

    def assert_target_empty(self, conn, schema, table):
        self.checked_target.append(table)

    def table_has_rows(self, conn, schema, table):
        self.checked_target.append(table)
        return self.target_rows

    def rows_outside_range(self, conn, schema, table, column, low, high, null_window):
        self.range_checks.append((table, column, low, high, null_window))
        return self.outside

    def occupied_source(self, conn, m, column):
        if self.source_spans is None:
            raise RuntimeError("cannot read")
        return self.source_spans

    # ---- run
    def run(self, tables, mode="rehearsal", tracker=None, **option_kwargs):
        tracker = tracker if tracker is not None else RecordingTracker()
        options = runner.RunOptions(tables=tables, mode=mode, report_dir=Path(tempfile.mkdtemp()), **option_kwargs)
        cache = self.cache
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(ex, "extract_batches", self.extract_batches))
            stack.enter_context(mock.patch.object(ex, "extract_reference_table", self.references))
            stack.enter_context(mock.patch.object(ex, "source_time_range", lambda *a: (JAN1, JAN31 - (JAN31 - datetime(2026, 1, 20)))))
            stack.enter_context(mock.patch.object(ex, "count_source_rows", self.count_source_rows))
            stack.enter_context(mock.patch.object(ex, "compute_icd_lookback", lambda *a: 100))
            stack.enter_context(mock.patch.object(ex, "list_machines", lambda *a: ["M1", "M2"]))
            stack.enter_context(mock.patch.object(ex, "extract_batch_prod_icd_cycles", self.batch_prod_icd_cycles))
            stack.enter_context(mock.patch.object(batching, "logical_month_windows", self.logical_windows))
            stack.enter_context(mock.patch.object(ld, "load_table", self.load_table))
            stack.enter_context(mock.patch.object(ld, "load_window", self.load_window))
            stack.enter_context(mock.patch.object(ld, "assert_target_empty", self.assert_target_empty))
            stack.enter_context(mock.patch.object(ld, "table_has_rows", self.table_has_rows))
            stack.enter_context(mock.patch.object(ld, "rows_outside_range", self.rows_outside_range))
            stack.enter_context(mock.patch.object(ld, "window_has_rows", self.window_has_rows))
            stack.enter_context(mock.patch.object(ex, "occupied_spans", self.occupied_source))
            stack.enter_context(mock.patch.object(ld, "occupied_spans", lambda conn, m: self.target_spans))
            stack.enter_context(mock.patch.object(da.DownAggregate, "load", self.down_load))
            stack.enter_context(mock.patch.object(mt.MaxTimeTracker, "seed_from_target", lambda *a, **k: 0))
            stack.enter_context(mock.patch.object(mt.MaxTimeTracker, "write", lambda tr, conn: self.maxtime_write(tr, conn)))
            stack.enter_context(mock.patch.object(tracking, "write_table_result", self.write_table_result))
            stack.enter_context(mock.patch.object(tracking, "write_window_result", self.write_window_result))
            stack.enter_context(mock.patch.object(runner, "transform_batch", self.transform_batch))
            stack.enter_context(mock.patch.object(runner, "read_target_schema", lambda *a: {}))
            stack.enter_context(mock.patch.object(runner, "LookupCache", lambda *a: cache))
            stack.enter_context(mock.patch.object(log_setup, "LOG_DIR", Path(tempfile.mkdtemp())))
            stack.enter_context(mock.patch.object(runner, "setup_logging", lambda run_id: log_setup.setup_logging(run_id, Path(tempfile.mkdtemp()))))
            self.result = runner.run_migration(MS, options, src_conn=object(), tgt_conn=self.tgt, tracker=tracker)
        self.tracker = tracker
        return self.result


def status_of(result):
    return {o.name: o.status for o in result.outcomes}


# ---------------------------------------------------------------- selection and modes
def test_an_invalid_selection_is_refused_before_anything_runs():
    h = Harness()
    tracker = RecordingTracker()
    try:
        h.run([COP], tracker=tracker)
    except runner.SelectionError as e:
        assert "machine_information" in str(e) and "component_information" in str(e)
        assert tracker.calls == [] and h.loaded == [] and h.tgt.events == []
    else:
        raise AssertionError("cop without its parents must be refused")


def test_a_selection_is_allowed_when_the_parents_were_migrated_earlier():
    h = Harness()
    r = h.run([COP], tracker=RecordingTracker(completed={"machine_information", "component_information"}))
    assert status_of(r) == {COP: "completed"}


def test_an_unknown_mode_is_refused():
    try:
        Harness().run(["customer_information"], mode="production")
    except ValueError:
        return
    raise AssertionError("an unknown mode must be refused")


def test_the_default_mode_is_a_rehearsal():
    assert runner.RunOptions().mode == "rehearsal"


# ---------------------------------------------------------------- rehearsal
def test_rehearsal_runs_parent_before_child_in_one_transaction_and_rolls_back():
    h = Harness()
    r = h.run(["component_information", "customer_information"])
    assert [name for name, _ in h.loaded] == ["customer_information", "component_information"]
    assert all(k["rehearse"] and k["manage_transaction"] is False for _, k in h.loaded)
    assert h.tgt.events == ["commit", "execute", "savepoint", "release", "savepoint", "release", "rollback"]
    assert r.status == "completed" and r.mode == "rehearsal"
    assert h.tracker.of("finish_run") == [("finish_run", "RUN1", "completed")]
    assert not h.hook_calls                              # nothing is recorded inside a transaction that is rolled back


def test_a_rehearsal_rolls_back_even_when_a_table_fails():
    h = Harness(fail_table="customer_information")
    h.run(["customer_information"])
    assert h.tgt.events[-1] == "rollback"


# ---------------------------------------------------------------- real run
def test_real_run_commits_per_table_and_records_inside_the_transaction():
    h = Harness()
    r = h.run(["customer_information", "down_category"], mode="real")
    assert [name for name, _ in h.loaded] == ["customer_information", "down_category"]
    assert all(k.get("before_commit") and not k.get("rehearse") for _, k in h.loaded)
    assert "rollback" not in h.tgt.events and "savepoint" not in h.tgt.events
    assert h.hook_calls == [("table", "customer_information", 2, 2), ("table", "down_category", 2, 2)]
    assert r.status == "completed" and h.tracker.of("start_run")[0][1] == "real"


def test_lookup_cache_is_refreshed_after_each_table_so_children_see_the_parent_rows():
    h = Harness()
    h.run(["customer_information", "component_information"])
    assert [c.args[0] for c in h.cache.forget.call_args_list] == ["customer_information", "component_information"]


# ---------------------------------------------------------------- failures
def test_a_failed_parent_blocks_its_children_but_not_independent_tables():
    h = Harness(fail_table="customer_information")
    r = h.run(["customer_information", "component_information", "down_category"])
    assert status_of(r) == {"customer_information": "failed", "component_information": "blocked",
                            "down_category": "completed"}
    assert r.status == "failed"
    assert h.tracker.of("fail_table")[0][1:] == ("RUN1", "customer_information", "RuntimeError: boom")
    assert "customer_information did not complete" in h.tracker.of("block_table")[0][3]
    assert [n for n, _ in h.loaded] == ["down_category"]


def test_a_table_missing_from_the_source_is_skipped_not_failed():
    h = Harness()
    exists = lambda conn, m: m.name != "customer_information"          # True = the source has the table
    with mock.patch.object(runner, "source_table_exists", exists):
        r = h.run(["customer_information", "component_information", "down_category"])
    assert status_of(r) == {"customer_information": "not_in_source", "component_information": "completed",
                            "down_category": "completed"}                   # its child is NOT blocked
    assert r.status == "completed"
    assert "customer_information" not in [n for n, _ in h.loaded]
    assert h.tracker.of("skip_table")[0][1:3] == ("RUN1", "customer_information")
    assert not h.tracker.of("fail_table") and not h.tracker.of("block_table")
    assert "no table dbo." in r.outcomes[0].error


def test_an_unreadable_source_check_does_not_skip_the_table():
    h = Harness()
    with mock.patch.object(runner, "source_table_exists", lambda conn, m: None):
        r = h.run(["customer_information"])
    assert status_of(r) == {"customer_information": "completed"}


def test_rows_that_vanish_without_an_exception_are_an_error():
    h = Harness(rows_loaded=1)                          # 2 rows read, 1 loaded, no exception listed
    r = h.run(["customer_information"])
    assert r.outcomes[0].status == "failed" and "none is listed as an exception" in r.outcomes[0].error


def test_a_database_error_is_logged_without_the_database_message():
    class DbError(Exception):
        sqlstate = "22P02"
        diag = SimpleNamespace(table_name="employee_information", column_name="upassword", constraint_name=None)

    text = runner.safe_error(DbError("invalid input syntax: 'hunter2'"))
    assert "hunter2" not in text and "22P02" in text and "upassword" in text


def test_a_failure_outside_any_table_closes_the_run_as_failed_and_rolls_back():
    h = Harness(fail_references=True)
    tracker = RecordingTracker(completed={"down_category"})
    try:
        h.run(["down_code_information"], tracker=tracker)          # needs PredefinedDownCodeInfo
    except RuntimeError:
        assert tracker.of("finish_run") == [("finish_run", "RUN1", "failed")]
        assert h.tgt.events[-1] == "rollback"
    else:
        raise AssertionError("the failure must propagate")


# ---------------------------------------------------------------- autodata windows
def autodata_tracker(windows=()):
    return RecordingTracker(completed=AUTODATA_PARENTS, windows=windows)


def test_autodata_rehearsal_plans_windows_with_a_null_window_and_loads_each_in_a_savepoint():
    h = Harness()
    r = h.run(["autodata"], tracker=autodata_tracker())
    planned = h.tracker.of("plan_windows")[0][3]
    assert planned == [(JAN1, JAN16), (JAN16, datetime(2026, 1, 31)), (None, None)]
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3] and all(w[3] for w in h.windows_loaded)
    assert h.tgt.events.count("savepoint") == 3 and h.tgt.events[-1] == "rollback"
    assert len(h.tracker.of("finish_window")) == 3
    o = r.outcomes[0]
    assert o.status == "completed" and o.rows_read == 6 and o.windows_done == 3 and o.windows_total == 3


def test_max_windows_limits_a_rehearsal_of_a_big_table():
    h = Harness()
    r = h.run(["autodata"], tracker=autodata_tracker(), max_windows=1)
    assert [w[0] for w in h.windows_loaded] == [1] and r.outcomes[0].windows_total == 1


def test_a_custom_window_size_is_used():
    h = Harness()
    h.run(["autodata"], tracker=autodata_tracker(), days=30, max_windows=5)
    planned = h.tracker.of("plan_windows")[0][3]
    assert planned[0] == (JAN1, datetime(2026, 1, 31))


def test_a_fresh_real_run_looks_at_the_target_first_and_loads_an_empty_one():
    h = Harness()
    h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert h.checked_target == ["autodata"]
    assert all(not w[3] for w in h.windows_loaded)                       # not rehearsals
    assert [c[:3] for c in h.hook_calls] == [("window", 1, 2), ("window", 2, 2), ("window", 3, 2)]


def test_a_resumed_run_skips_completed_windows_and_does_not_check_the_target():
    h = Harness()
    tracker = autodata_tracker(windows={(JAN1, JAN16)})
    r = h.run(["autodata"], mode="real", tracker=tracker)
    assert [w[0] for w in h.windows_loaded] == [2, 3]
    assert h.checked_target == [] and h.range_checks == []
    assert r.outcomes[0].windows_done == 3


def test_history_is_not_trusted_when_the_target_no_longer_holds_the_window():
    h = Harness()
    h.target_has_window = False                  # the target was emptied after the earlier run
    h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}))
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3]
    assert h.checked_target == ["autodata"]


def test_autodata_batches_are_logical_months_by_default_and_fixed_days_when_asked():
    h = Harness()
    h.run(["autodata"], tracker=autodata_tracker())
    assert len(h.logical_calls) == 1 and h.logical_calls[0][4] == 1            # one logical month per batch
    d = Harness()
    d.run(["autodata"], tracker=autodata_tracker(), days=7)
    assert d.logical_calls == []                                               # --days: fixed windows, the earlier way
    assert d.tracker.of("plan_windows")[0][3][0] == (JAN1, datetime(2026, 1, 8))


def test_the_candidate_cycles_are_read_for_each_batch_with_its_own_start_and_end():
    h = Harness()
    h.run(["autodata"], tracker=autodata_tracker())
    assert [(c[1], c[2]) for c in h.icd_cycle_calls] == [(JAN1, JAN16), (JAN16, JAN31), (None, None)]
    assert all(c[0] == ["M1", "M2"] and c[3] == 100 for c in h.icd_cycle_calls)


def test_progress_totals_still_known_when_the_logical_windows_cannot_be_planned_yet():
    """The windows need shift_details, which the same run loads later: the total is estimated from the table
    instead of becoming unknown (which made the page fall back to counting tables)."""
    def cannot_plan(*a, **k):
        raise ValueError("no running shift")
    counted = []
    def count(conn, m, where=None, params=()):
        counted.append(where)
        return 1234
    opts = runner.RunOptions(tables=["autodata"])
    with mock.patch.object(batching, "logical_month_windows", cannot_plan),          mock.patch.object(ex, "source_time_range", lambda *a: (JAN1, JAN31)),          mock.patch.object(ex, "count_source_rows", count):
        totals = runner._plan_totals(MS, ["autodata"], opts, object(), object(), None, False)
    assert totals == {"autodata": 1234}


def test_resume_can_be_switched_off():
    h = Harness()
    h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}), resume=False)
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3] and h.checked_target == ["autodata"]


# ---- a full reload or a retry of a windowed table whose target already holds rows
def test_rows_of_an_earlier_run_are_reloaded_window_by_window_without_a_truncate():
    h = Harness()
    h.target_rows = True                                                    # an earlier run left its rows
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}), resume=False)
    assert r.outcomes[0].status == "completed" and [w[0] for w in h.windows_loaded] == [1, 2, 3]     # every window, none skipped
    assert h.range_checks == [("autodata", "st_time", JAN1, datetime(2026, 1, 31), True)]            # the whole planned range, and the NULL window


def test_rows_nobody_knows_are_not_deleted_or_mixed():
    h = Harness()
    h.target_rows = True                                                    # rows, but no completed window in the history
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert r.outcomes[0].status == "failed" and h.windows_loaded == [] and h.range_checks == []
    assert "no earlier real run of this tool has completed a window" in r.outcomes[0].error
    assert "autodata" in r.outcomes[0].error


def test_rows_outside_every_window_stop_the_reload_and_say_where_they_are():
    h = Harness()
    h.target_rows = True
    h.outside = (1234, datetime(2019, 5, 1), datetime(2026, 3, 9))
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}), resume=False)
    assert r.outcomes[0].status == "failed" and h.windows_loaded == []
    error = r.outcomes[0].error
    assert "1,234 row(s) dated 2019-05-01 00:00:00 to 2026-03-09 00:00:00" in error and "would not reload" in error


def test_the_range_checked_is_the_whole_source_whatever_range_or_window_limit_this_run_has():
    h = Harness()
    h.target_rows = True
    h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}), resume=False,
          start=datetime(2026, 1, 10), end=datetime(2026, 1, 12), max_windows=1)
    assert h.range_checks[0][2:4] == (JAN1, datetime(2026, 1, 31))          # not narrowed to the 10th..12th


def test_a_rehearsal_does_not_touch_the_target_check():
    h = Harness()
    h.target_rows = True
    h.run(["autodata"], tracker=autodata_tracker())
    assert h.checked_target == [] and h.range_checks == []


def test_a_failing_window_stops_the_table_and_is_recorded():
    h = Harness(fail_window=2)
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert [w[0] for w in h.windows_loaded] == [1]                       # window 3 is never attempted
    assert h.tracker.of("fail_window")[0][2:4] == ("autodata", 2)
    assert r.outcomes[0].status == "failed"


def test_windows_that_do_not_cover_the_planned_range_fail_the_table():
    h = Harness(combined_count=7)                                        # the range holds 7 rows, windows counted 6
    r = h.run(["autodata"], tracker=autodata_tracker())
    assert r.outcomes[0].status == "failed" and "counted 6 rows but the planned range holds 7" in r.outcomes[0].error


def test_a_window_whose_read_count_differs_from_the_source_count_fails():
    h = Harness()
    original = h.count_source_rows
    h.count_source_rows = lambda conn, m, where=None, params=(): 3 if where and " OR " not in where else original(conn, m, where, params)
    r = h.run(["autodata"], tracker=autodata_tracker())
    assert r.outcomes[0].status == "failed" and "read 2 rows but the source counts 3" in r.outcomes[0].error


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except Exception as e:                    # noqa: BLE001 - a test runner reports every kind of failure
            failed += 1
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)


def test_autodata_maxtime_is_written_once_at_the_end_with_the_latest_row_of_each_machine():
    h = Harness()
    t = lambda hour: datetime(2026, 1, 2, hour)
    chunks = iter([
        pl.DataFrame({"machine_iot_id": [1, 2], "datatype": [1, 1], "st_time": [t(1), t(1)], "nd_time": [t(2), t(9)]}),
        pl.DataFrame({"machine_iot_id": [1, 2], "datatype": [1, 1], "st_time": [t(5), t(2)], "nd_time": [t(6), t(3)]}),
    ])
    h.extract_batches = lambda *a, **k: (c for c in [next(chunks)])
    h.run(["autodata"], tracker=RecordingTracker(completed=AUTODATA_PARENTS), max_windows=2)
    assert len(h.maxtime_frames) == 1                                  # one write, after all windows
    got = {r["machine_iot_id"]: r["nd_time"] for r in h.maxtime_frames[0].iter_rows(named=True)}
    assert got == {1: t(6), 2: t(9)}


def test_the_down_rows_of_each_window_are_read_for_the_production_summary():
    h = Harness()
    h.run(["shift_production_down_details"],
          tracker=RecordingTracker(completed={"plant_information", "plant_machine_groups", "machine_information", "component_information",
                                              COP, "employee_information", "shift_details"}),
          max_windows=2)
    assert len(h.down_loads) == len(h.windows_loaded) >= 1
    assert {name for name, _, _ in h.down_loads} == {"ShiftDownTimeDetails"}


# ---------------------------------------------------------------- clean stop (the Stop button)
def _stoppable(tmp_path, stop_after_window=None):
    """A real progress reporter and a harness whose load_window asks for a stop after the given window."""
    from pipeline.progress import ProgressReporter, request_stop
    progress = ProgressReporter(tmp_path / "progress_x.json")
    h = Harness()
    original = h.load_window

    def load_window(conn, m, ctx, results, window_no, start, end, **kwargs):
        summary = original(conn, m, ctx, results, window_no, start, end, **kwargs)
        if window_no == stop_after_window:
            request_stop(progress.path)
        return summary
    h.load_window = load_window
    return h, progress


def test_a_stop_request_finishes_the_current_window_and_goes_no_further(tmp_path):
    h, progress = _stoppable(tmp_path, stop_after_window=1)
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), progress=progress)
    assert [w[0] for w in h.windows_loaded] == [1]                  # window 1 was finished, 2 and 3 never started
    assert r.status == "cancelled" and r.outcomes[0].status == "cancelled"
    assert r.outcomes[0].windows_done == 1 and "after 1 of 3 windows" in r.outcomes[0].error
    assert ("finish_run", "RUN1", "cancelled") in h.tracker.calls
    assert h.tracker.of("skip_table") and not h.tracker.of("finish_table") and not h.tracker.of("fail_table")
    assert progress.state["status"] == "cancelled"


def test_a_stop_request_before_the_next_table_starts_no_more_tables(tmp_path):
    from pipeline.progress import ProgressReporter, request_stop
    progress = ProgressReporter(tmp_path / "progress_x.json")
    h = Harness()
    original = h.load_table

    def load_table(conn, m, ctx, results, **kwargs):
        summary = original(conn, m, ctx, results, **kwargs)
        request_stop(progress.path)                                  # asked while the first table is loading
        return summary
    h.load_table = load_table
    r = h.run(["customer_information", "component_information"], mode="real", progress=progress)
    assert len(h.loaded) == 1                                        # the table in flight finished, the next never began
    assert r.status == "cancelled" and r.outcomes[0].status in ("completed", "completed_with_exceptions")


def test_a_stop_request_left_from_an_earlier_run_does_not_stop_the_next_run(tmp_path):
    from pipeline.progress import ProgressReporter, request_stop
    progress = ProgressReporter(tmp_path / "progress_x.json")
    request_stop(progress.path)                                      # a stale file, written before this run began
    h = Harness()
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), progress=progress)
    assert r.status != "cancelled" and [w[0] for w in h.windows_loaded] == [1, 2, 3]


def test_a_run_without_a_progress_file_cannot_be_stopped_and_is_unaffected():
    h = Harness()
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert r.status != "cancelled" and len(h.windows_loaded) == 3

# ---------------------------------------------------------------- windows without rows are left out
D = datetime


def test_windows_with_no_rows_in_the_source_or_the_target_are_left_out_and_the_rest_renumbered():
    h = Harness()
    h.source_spans = [(D(2026, 1, 20, 8), D(2026, 1, 20, 9))]          # rows only in the second window
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert [(w[0], w[1]) for w in h.windows_loaded] == [(1, JAN16), (2, None)]     # window 2 of 2 is the NULL window
    assert r.outcomes[0].windows_total == 2 and r.outcomes[0].windows_done == 2
    assert h.tracker.of("plan_windows")[0][3] == [(JAN16, datetime(2026, 1, 31)), (None, None)]


def test_a_day_that_straddles_two_windows_keeps_both():
    h = Harness()
    h.source_spans = [(D(2026, 1, 15, 23), D(2026, 1, 16, 1))]
    h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3]


def test_an_empty_source_window_that_still_has_target_rows_is_kept_so_its_delete_clears_them():
    h = Harness()
    h.source_spans = [(D(2026, 1, 20, 8), D(2026, 1, 20, 9))]
    h.target_rows = True                                                  # the target holds rows of window 1 from an earlier load
    h.target_spans = [(D(2026, 1, 5), D(2026, 1, 5, 12))]
    h.target_has_window = False
    h.run(["autodata"], mode="real", tracker=autodata_tracker(windows={(JAN1, JAN16)}))
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3]                  # window 1 is empty in the source but not in the target


def test_when_the_spans_cannot_be_read_every_window_is_visited():
    h = Harness()
    h.source_spans = None
    h.run(["autodata"], mode="real", tracker=autodata_tracker())
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3]


def test_max_windows_counts_windows_that_hold_rows():
    h = Harness()
    h.source_spans = [(D(2026, 1, 20, 8), D(2026, 1, 20, 9))]
    h.run(["autodata"], mode="real", tracker=autodata_tracker(), max_windows=1)
    assert [(w[0], w[1]) for w in h.windows_loaded] == [(1, JAN16)]          # the first window WITH rows (the empty one is gone)


def test_span_hits_is_half_open_on_the_window_and_inclusive_on_the_latest_time():
    spans = [(D(2026, 1, 1, 5), D(2026, 1, 1, 6)), (D(2026, 1, 10, 0), D(2026, 1, 10, 0))]
    assert runner._span_hits(spans, D(2026, 1, 1), D(2026, 1, 2))
    assert not runner._span_hits(spans, D(2026, 1, 2), D(2026, 1, 10))          # window ends exactly where the row starts
    assert runner._span_hits(spans, D(2026, 1, 10), D(2026, 1, 11))
    assert not runner._span_hits(spans, D(2026, 1, 10, 0, 0, 1), D(2026, 2, 1))
    assert not runner._span_hits([], D(2026, 1, 1), D(2026, 2, 1))

# ---------------------------------------------------------------- repeating after a transient error, and the held-back limit
def _transient(number=802):
    import pyodbc
    return pyodbc.Error("42000", f"[42000] [ODBC Driver 17 for SQL Server][SQL Server]insufficient memory ({number}) (SQLExecDirectW)")


def _flaky_windows(h, failures, error):
    original = h.load_window
    state = {"failed": 0}

    def load_window(conn, m, ctx, results, window_no, start, end, **kwargs):
        if window_no == 2 and state["failed"] < failures:
            state["failed"] += 1
            raise error
        return original(conn, m, ctx, results, window_no, start, end, **kwargs)
    h.load_window = load_window
    return state


def _no_wait(monkeypatch):
    from pipeline import retry
    monkeypatch.setattr(retry, "_sleep", lambda seconds: None)
    return retry.RetryPolicy(attempts=3, wait_s=0)


def test_a_window_that_hits_a_transient_error_is_tried_again_and_the_run_goes_on(monkeypatch):
    policy = _no_wait(monkeypatch)
    h = Harness()
    state = _flaky_windows(h, 2, _transient())
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), retry_policy=policy)
    assert state["failed"] == 2 and r.status != "failed" and r.outcomes[0].windows_done == 3
    assert [w[0] for w in h.windows_loaded] == [1, 2, 3]
    assert not h.tracker.of("fail_window") and not h.tracker.of("fail_table")      # a repeat that works leaves no failure behind
    assert h.tgt.events.count("rollback") >= 2                                     # the connection was cleaned before each repeat


def test_a_window_that_keeps_failing_fails_the_table_after_the_last_try_and_is_recorded_once(monkeypatch):
    policy = _no_wait(monkeypatch)
    h = Harness()
    state = _flaky_windows(h, 99, _transient(1205))
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), retry_policy=policy)
    assert state["failed"] == 3 and r.outcomes[0].status == "failed"
    assert len(h.tracker.of("fail_window")) == 1 and [w[0] for w in h.windows_loaded] == [1]


def test_an_error_that_is_not_transient_is_not_repeated(monkeypatch):
    policy = _no_wait(monkeypatch)
    h = Harness()
    state = _flaky_windows(h, 99, RuntimeError("bad mapping"))
    h.run(["autodata"], mode="real", tracker=autodata_tracker(), retry_policy=policy)
    assert state["failed"] == 1


def test_a_rehearsal_repeat_does_not_roll_back_the_whole_rehearsal(monkeypatch):
    policy = _no_wait(monkeypatch)
    h = Harness()
    _flaky_windows(h, 1, _transient())
    h.run(["autodata"], tracker=autodata_tracker(), retry_policy=policy)
    assert h.tgt.events.count("rollback") == 1                                     # only the rehearsal's own final rollback


def test_a_table_loaded_in_one_piece_is_also_tried_again(monkeypatch):
    policy = _no_wait(monkeypatch)
    h = Harness()
    original, state = h.load_table, {"failed": 0}

    def load_table(conn, m, ctx, results, **kwargs):
        if state["failed"] < 1:
            state["failed"] += 1
            raise _transient()
        return original(conn, m, ctx, results, **kwargs)
    h.load_table = load_table
    r = h.run(["customer_information"], mode="real", retry_policy=policy)
    assert state["failed"] == 1 and r.outcomes[0].status in ("completed", "completed_with_exceptions")


def test_a_stop_request_while_waiting_to_repeat_stops_the_run_without_marking_the_window_failed(monkeypatch, tmp_path):
    from pipeline import retry
    from pipeline.progress import ProgressReporter, request_stop
    progress = ProgressReporter(tmp_path / "progress_x.json")
    monkeypatch.setattr(retry, "_sleep", lambda seconds: None)
    h = Harness()
    original = h.load_window

    def load_window(conn, m, ctx, results, window_no, start, end, **kwargs):
        if window_no == 2:
            request_stop(progress.path)                                              # asked while this window is failing
            raise _transient()
        return original(conn, m, ctx, results, window_no, start, end, **kwargs)
    h.load_window = load_window
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), progress=progress,
              retry_policy=retry.RetryPolicy(attempts=3, wait_s=5))
    assert r.status == "cancelled" and not h.tracker.of("fail_window")


def test_a_table_that_holds_back_more_than_the_limit_stops_after_that_window_and_keeps_the_finished_ones(monkeypatch):
    from pipeline import error_rate
    monkeypatch.setattr(error_rate, "MIN_ROWS", 1)
    h = Harness()
    original = h.load_window

    def load_window(conn, m, ctx, results, window_no, start, end, **kwargs):
        summary = original(conn, m, ctx, results, window_no, start, end, **kwargs)
        if window_no == 1:
            summary.rows_loaded, summary.rows_with_exceptions = 1, 1                    # half of the window held back
        return summary
    h.load_window = load_window
    r = h.run(["autodata"], mode="real", tracker=autodata_tracker(), max_held_back_percent=25)
    assert r.outcomes[0].status == "failed" and "held back" in r.outcomes[0].error
    assert [w[0] for w in h.windows_loaded] == [1]                                      # window 2 and 3 never started
    assert h.tracker.of("fail_table")
