"""Offline tests: the one-run-at-a-time lock and the target session limits. No database is touched."""
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from pipeline import connections, run_lock


class FakeCursor:
    def __init__(self, conn): self.conn = conn
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, query, params=None):
        self.conn.executed.append((query, params))
        self.last = query
    def fetchone(self):
        if "pg_try_advisory_lock" in self.last:
            return (self.conn.grant,)
        return None


class FakeConn:
    def __init__(self, grant=True):
        self.grant, self.executed, self.autocommit = grant, [], False
    def cursor(self): return FakeCursor(self)


def fake_target(conn, names):
    @contextmanager
    def target_connection(application_name=connections.APPLICATION_NAME):
        names.append(application_name)
        yield conn
    return target_connection


def test_the_lock_is_taken_and_released_on_its_own_connection():
    conn, names = FakeConn(True), []
    with mock.patch.object(connections, "target_connection", fake_target(conn, names)):
        with run_lock.run_lock():
            assert any("pg_try_advisory_lock" in q for q, _ in conn.executed)
            assert not any("pg_advisory_unlock" in q for q, _ in conn.executed)
        assert any("pg_advisory_unlock" in q for q, _ in conn.executed)
    assert names == [run_lock.LOCK_APPLICATION_NAME] and conn.autocommit is True


def test_a_second_run_is_refused_and_does_not_unlock_the_first():
    conn = FakeConn(False)
    with mock.patch.object(connections, "target_connection", fake_target(conn, [])):
        with pytest.raises(run_lock.RunInProgressError, match="already using this target"):
            with run_lock.run_lock():
                raise AssertionError("the block must not run")
    assert not any("pg_advisory_unlock" in q for q, _ in conn.executed)


def test_the_lock_is_released_when_the_run_fails():
    conn = FakeConn(True)
    with mock.patch.object(connections, "target_connection", fake_target(conn, [])):
        with pytest.raises(ValueError):
            with run_lock.run_lock():
                raise ValueError("boom")
    assert any("pg_advisory_unlock" in q for q, _ in conn.executed)


def test_the_key_fits_a_signed_bigint():
    assert 0 < run_lock.LOCK_KEY < 2 ** 63


def test_session_limits_default_and_environment_override(monkeypatch):
    for n in ("MIGRATION_LOCK_TIMEOUT_S", "MIGRATION_STATEMENT_TIMEOUT_S", "MIGRATION_IDLE_TX_TIMEOUT_S"):
        monkeypatch.delenv(n, raising=False)
    assert connections.session_limits() == {"lock_timeout": 30, "statement_timeout": 7200,
                                            "idle_in_transaction_session_timeout": 1800}
    monkeypatch.setenv("MIGRATION_LOCK_TIMEOUT_S", "5")
    assert connections.session_limits()["lock_timeout"] == 5


@pytest.mark.parametrize("bad", ["abc", "-1", "1.5"])
def test_a_bad_limit_is_refused(monkeypatch, bad):
    monkeypatch.setenv("MIGRATION_LOCK_TIMEOUT_S", bad)
    with pytest.raises(ValueError, match="MIGRATION_LOCK_TIMEOUT_S"):
        connections.session_limits()


def test_limits_are_set_in_milliseconds_and_autocommit_is_restored():
    conn = FakeConn()
    connections.apply_session_limits(conn, {"lock_timeout": 30, "statement_timeout": 0})
    assert [q for q, _ in conn.executed] == ["SET lock_timeout = 30000", "SET statement_timeout = 0"]
    assert conn.autocommit is False


def test_the_command_line_stops_with_exit_4_when_another_run_holds_the_lock():
    import contextlib, io
    import main

    @contextmanager
    def taken():
        raise run_lock.RunInProgressError("another migration run is already using this target database")
        yield

    def settings():
        return {"source": {"database": "s"}, "target": {"database": "t"}}

    out = io.StringIO()
    with mock.patch.object(connections, "load_settings", settings), \
         mock.patch.object(run_lock, "run_lock", taken), \
         mock.patch.object(connections, "source_connection", side_effect=AssertionError("must not connect")), \
         contextlib.redirect_stdout(out):
        code = main.main(["run", "--tables", "customer_information"])
    assert code == main.EXIT_ALREADY_RUNNING == 4 and "already using this target" in out.getvalue()
