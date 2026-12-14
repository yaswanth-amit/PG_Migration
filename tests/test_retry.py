"""Repeating work after a transient error (pipeline/retry.py) and stopping a table that holds back too much (pipeline/error_rate.py)."""
import logging

import psycopg
import pyodbc
import pytest

from pipeline import error_rate, retry
from pipeline.load import TargetBusyError


def odbc_error(number, text="x"):
    return pyodbc.Error("42000", f"[42000] [Microsoft][ODBC Driver 17 for SQL Server][SQL Server]{text} ({number}) (SQLExecDirectW)")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(retry, "_sleep", slept.append)
    return slept


# ---------------------------------------------------------------- what counts as transient
@pytest.mark.parametrize("error, word", [
    (odbc_error(802, "There is insufficient memory available in the buffer pool."), "memory"),
    (odbc_error(1205, "Transaction was deadlocked"), "deadlock"),
    (odbc_error(1222, "Lock request time out period exceeded."), "lock"),
    (TargetBusyError("x is in use by another session"), "busy"),
    (psycopg.errors.DeadlockDetected("deadlock detected"), "deadlock"),
    (psycopg.errors.SerializationFailure("x"), "serialize"),
    (psycopg.errors.LockNotAvailable("x"), "locked"),
    (pyodbc.Error("HYT00", "[HYT00] [Microsoft][ODBC Driver 17 for SQL Server]Query timeout expired (0) (SQLExecDirectW)"), "timed out"),
])
def test_errors_that_pass_by_themselves_are_transient(error, word):
    assert word in retry.classify(error)


@pytest.mark.parametrize("error", [
    odbc_error(208, "Invalid object name 'x'."),
    pyodbc.Error("08S01", "[08S01] Communication link failure (0) (SQLExecDirectW)"),     # lost connection: not re-opened here
    psycopg.errors.UndefinedTable("relation does not exist"),
    psycopg.errors.InsufficientPrivilege("permission denied"),
    psycopg.OperationalError("connection is lost"),
    ValueError("window 3: read 5 rows but the source counts 6."),
    RuntimeError("boom"),
])
def test_data_mapping_permission_and_connection_errors_are_not_repeated(error):
    assert retry.classify(error) is None


# ---------------------------------------------------------------- the repeat itself
def flaky(failures, error):
    state = {"calls": 0}

    def work():
        state["calls"] += 1
        if state["calls"] <= failures:
            raise error
        return "done"
    return work, state


def test_a_window_that_fails_twice_and_then_works_is_returned_after_three_tries(no_sleep):
    work, state = flaky(2, odbc_error(802))
    cleaned = []
    assert retry.call(work, retry.RetryPolicy(attempts=3, wait_s=5), "window 1", before_retry=cleaned.append) == "done"
    assert state["calls"] == 3 and len(cleaned) == 2
    assert 5 <= sum(no_sleep[:6]) and sum(no_sleep) < 5 + 10 + 2 + 1                       # waits grow: 5 s then 10 s (+ jitter)


def test_after_the_last_try_the_original_error_is_raised_and_the_giving_up_is_logged(caplog):
    work, state = flaky(99, odbc_error(1205))
    with caplog.at_level(logging.INFO), pytest.raises(pyodbc.Error):
        retry.call(work, retry.RetryPolicy(attempts=3, wait_s=0), "window 1", log=logging.getLogger("t"))
    assert state["calls"] == 3
    assert "giving up after 3 attempts" in caplog.text and "trying again" in caplog.text


def test_an_error_that_is_not_transient_is_raised_at_once():
    work, state = flaky(99, ValueError("bad row"))
    with pytest.raises(ValueError):
        retry.call(work, retry.RetryPolicy(attempts=5, wait_s=0), "window 1")
    assert state["calls"] == 1


def test_one_attempt_means_never_repeat():
    work, state = flaky(1, odbc_error(802))
    with pytest.raises(pyodbc.Error):
        retry.call(work, retry.RetryPolicy(attempts=1, wait_s=0), "window 1")
    assert state["calls"] == 1


def test_a_stop_request_ends_the_waiting_between_tries():
    class Stop(Exception):
        pass

    def stop():
        raise Stop
    work, state = flaky(99, odbc_error(802))
    with pytest.raises(Stop):
        retry.call(work, retry.RetryPolicy(attempts=5, wait_s=5), "window 1", should_stop=stop)
    assert state["calls"] == 1


def test_the_wait_doubles_up_to_the_maximum():
    p = retry.RetryPolicy(attempts=9, wait_s=5, max_wait_s=30)
    assert [p.wait_for(n) for n in (1, 2, 3, 4, 5)] == [5, 10, 20, 30, 30]


def test_the_policy_comes_from_the_environment_and_bad_values_are_refused(monkeypatch):
    monkeypatch.delenv("MIGRATION_RETRY_ATTEMPTS", raising=False)
    monkeypatch.delenv("MIGRATION_RETRY_WAIT_S", raising=False)
    assert retry.policy_from_env() == retry.RetryPolicy(3, 5)
    monkeypatch.setenv("MIGRATION_RETRY_ATTEMPTS", "1")
    monkeypatch.setenv("MIGRATION_RETRY_WAIT_S", "0")
    assert retry.policy_from_env() == retry.RetryPolicy(1, 0)
    for name, value in (("MIGRATION_RETRY_ATTEMPTS", "0"), ("MIGRATION_RETRY_ATTEMPTS", "99"), ("MIGRATION_RETRY_WAIT_S", "-1"),
                        ("MIGRATION_RETRY_WAIT_S", "soon")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=name):
            retry.policy_from_env()
        monkeypatch.setenv(name, "1")


# ---------------------------------------------------------------- the held-back limit
def test_the_held_back_limit_is_off_by_default_and_read_from_the_environment(monkeypatch):
    monkeypatch.delenv("MIGRATION_MAX_HELD_BACK_PERCENT", raising=False)
    assert error_rate.limit_from_env() is None
    monkeypatch.setenv("MIGRATION_MAX_HELD_BACK_PERCENT", "0")
    assert error_rate.limit_from_env() is None
    monkeypatch.setenv("MIGRATION_MAX_HELD_BACK_PERCENT", "25")
    assert error_rate.limit_from_env() == 25
    for bad in ("0.5", "101", "many"):
        monkeypatch.setenv("MIGRATION_MAX_HELD_BACK_PERCENT", bad)
        with pytest.raises(ValueError, match="MIGRATION_MAX_HELD_BACK_PERCENT"):
            error_rate.limit_from_env()


def test_a_table_above_the_limit_stops_and_one_below_it_or_too_small_to_judge_does_not():
    error_rate.check("t", 10_000, 2_000, 25)                    # 20%: fine
    error_rate.check("t", 10_000, 9_000, None)                  # no limit set
    error_rate.check("t", 100, 90, 25)                          # 100 rows: too few to judge
    with pytest.raises(error_rate.HeldBackTooHighError, match=r"2,600 of 10,000 rows \(26\.0%\)"):
        error_rate.check("t", 10_000, 2_600, 25)
    error_rate.check("t", 10_000, 2_500, 25)                    # exactly at the limit is allowed
