"""Pre-flight checks (pipeline/preflight.py). The target SQL was also run once against a real PostgreSQL 17; here the
connections are scripted, so these tests prove how the answers are turned into findings."""
from types import SimpleNamespace

import pytest

from pipeline import preflight as pf
from pipeline.mapping_config import load_mappings

MS = load_mappings()
NAMES = ["customer_information", "autodata"]


# ---------------------------------------------------------------- this PC
def test_python_version():
    assert pf.check_python((3, 13, 1)).level == pf.OK
    assert pf.check_python((3, 9, 0)).level == pf.FAIL


def test_a_missing_driver_fails_a_replaced_one_warns_and_the_configured_one_passes():
    assert pf.check_driver("ODBC Driver 17 for SQL Server", ["ODBC Driver 17 for SQL Server"]).level == pf.OK
    replaced = pf.check_driver("ODBC Driver 17 for SQL Server", ["ODBC Driver 18 for SQL Server"])
    assert replaced.level == pf.WARN and "18" in replaced.message
    none = pf.check_driver("ODBC Driver 17 for SQL Server", [])
    assert none.level == pf.FAIL and "Install" in none.message


def test_memory_levels_and_the_chunk_that_follows():
    ok = pf.check_memory((16000, 8000))[0]
    assert ok.level == pf.OK and "50,000 rows" in ok.message
    low = pf.check_memory((4000, 600))[0]
    assert low.level == pf.WARN and "5,000 rows" in low.message and "MIGRATION_PROFILE=low" in low.message
    assert pf.check_memory((None, None))[0].level == pf.WARN


def test_disk_levels(tmp_path):
    usage = lambda mb: (lambda path: SimpleNamespace(free=mb * 2**20))
    assert pf.check_disk(tmp_path, usage(5000)).level == pf.OK
    assert pf.check_disk(tmp_path, usage(500)).level == pf.WARN
    assert pf.check_disk(tmp_path, usage(50)).level == pf.FAIL

    def broken(path):
        raise OSError("gone")
    assert pf.check_disk(tmp_path, broken).level == pf.WARN


# ---------------------------------------------------------------- the report
def test_the_report_counts_problems_and_says_whether_a_real_run_may_start():
    r = pf.Report()
    r.add(pf.Check("a", pf.OK, "fine"), pf.Check("b", pf.WARN, "hmm"))
    assert r.ok and r.summary() == "Ready, with 1 warning(s)."
    r.add(pf.Check("c", pf.FAIL, "broken"))
    assert not r.ok and "1 problem(s) must be fixed" in r.summary()
    assert r.lines(only_problems=True) == ["[ WARN ] b: hmm", "[ FAIL ] c: broken"]
    assert pf.Report().summary() == "Ready: every check passed."


def test_a_check_that_crashes_is_a_finding_and_not_an_exception():
    found = pf._safely("X", lambda: 1 / 0)
    assert found[0].level == pf.FAIL and "the check itself failed" in found[0].message


# ---------------------------------------------------------------- the source
class Cursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *params):
        self.conn.sql.append(sql)
        if self.conn.fail_on and self.conn.fail_on in sql:
            raise RuntimeError("Login failed for user")
        self.current = sql
        return self

    def fetchone(self):
        if "SERVERPROPERTY" in self.current:
            return (self.conn.major, "SRV", "TPM")
        if "INFORMATION_SCHEMA.TABLES" in self.current:
            return (0 if self.conn.params_missing else 1,)
        return (1,)

    def fetchall(self):
        return [(1,)]


class SourceConn:
    def __init__(self, major=16, fail_on=None, params_missing=False):
        self.major, self.fail_on, self.params_missing, self.sql = major, fail_on, params_missing, []

    def cursor(self):
        return Cursor(self)


def test_the_source_is_checked_for_version_tables_and_the_right_to_read(monkeypatch):
    from pipeline import schema_adapt
    monkeypatch.setattr(schema_adapt, "source_table_exists", lambda conn, m: m.name != "autodata")
    checks = {c.name: c for c in pf.check_source(SourceConn(), MS, NAMES)}
    assert checks["Source database"].level == pf.OK and "version 16" in checks["Source database"].message
    assert checks["Source tables"].level == pf.OK and "1 are not and will be skipped (autodata)" in checks["Source tables"].message
    assert checks["Source read right"].level == pf.OK and "customer_information" in checks["Source read right"].message


def test_an_old_sql_server_warns_and_a_wrong_database_with_none_of_the_tables_fails(monkeypatch):
    from pipeline import schema_adapt
    monkeypatch.setattr(schema_adapt, "source_table_exists", lambda conn, m: False)
    checks = {c.name: c for c in pf.check_source(SourceConn(major=9), MS, NAMES)}
    assert checks["Source database"].level == pf.WARN and "2008" in checks["Source database"].message
    assert checks["Source tables"].level == pf.FAIL
    assert "Source read right" not in checks


def test_a_source_login_that_cannot_read_fails_with_a_hint(monkeypatch):
    from pipeline import schema_adapt
    monkeypatch.setattr(schema_adapt, "source_table_exists", lambda conn, m: True)
    checks = {c.name: c for c in pf.check_source(SourceConn(fail_on="SELECT TOP 1 1"), MS, NAMES)}
    assert checks["Source read right"].level == pf.FAIL and "user name and password" in checks["Source read right"].message
    gone = pf.check_source(SourceConn(fail_on="SERVERPROPERTY"), MS, NAMES)
    assert len(gone) == 1 and gone[0].level == pf.FAIL


# ---------------------------------------------------------------- the target
class TargetCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((sql, params))
        script = self.conn.script
        key = next(k for k in script if k in sql)
        self.rows = script[key]

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class TargetConn:
    def __init__(self, **over):
        self.calls, self.rolled_back = [], 0
        self.script = {
            "current_setting": [("tpm_migration", 170004, False, "tpm_migrator")],
            "pg_extension": [("timescaledb 2.17.2",)],
            "to_regclass('migration.run')": [(True,)],
            "pg_namespace": [],
            "IS NULL": [],
            "has_table_privilege": [],
        }
        self.script.update(over)

    def cursor(self):
        return TargetCursor(self)

    def rollback(self):
        self.rolled_back += 1


def by_name(checks):
    return {c.name: c for c in checks}


def test_a_ready_target_passes_every_check():
    conn = TargetConn()
    checks = by_name(pf.check_target(conn, MS, NAMES))
    assert all(c.level == pf.OK for c in checks.values())
    assert "PostgreSQL 17" in checks["Target database"].message and "timescaledb" in checks["Target extensions"].message
    assert conn.rolled_back == 1                                              # read-only: nothing is left open


def test_a_superuser_old_postgres_missing_schema_tables_tracking_and_rights_are_each_reported():
    conn = TargetConn(**{
        "current_setting": [("tpm_migration", 120009, True, "postgres")],
        "to_regclass('migration.run')": [(False,)],
        "pg_namespace": [("production_core",)],
        "IS NULL": [('"master_data"."customer_information"',)],
        "has_table_privilege": [('"production_core"."autodata"',)],
    })
    checks = by_name(pf.check_target(conn, MS, NAMES))
    assert checks["Target database"].level == pf.WARN and "pgcrypto" in checks["Target database"].message
    assert checks["Target login"].level == pf.WARN
    assert checks["Tracking schema"].level == pf.FAIL and "migration_schema.sql" in checks["Tracking schema"].message
    assert checks["Target schemas"].level == pf.FAIL and "production_core" in checks["Target schemas"].message
    assert checks["Target tables"].level == pf.FAIL and "customer_information" in checks["Target tables"].message
    assert checks["Target rights"].level == pf.FAIL and "autodata" in checks["Target rights"].message


def test_a_target_that_cannot_be_asked_is_one_failure_with_a_hint_and_the_connection_is_cleaned():
    class Broken(TargetConn):
        def cursor(self):
            raise RuntimeError("permission denied for schema migration")
    conn = Broken()
    found = pf.check_target(conn, MS, NAMES)
    assert len(found) == 1 and found[0].level == pf.FAIL and "lacks a right" in found[0].message and conn.rolled_back == 1


# ---------------------------------------------------------------- all together
def test_run_preflight_runs_every_group_and_a_missing_connection_just_leaves_its_group_out(monkeypatch, tmp_path):
    from pipeline import schema_adapt
    monkeypatch.setattr(schema_adapt, "source_table_exists", lambda conn, m: True)
    monkeypatch.delenv("MIGRATION_PROFILE", raising=False)
    full = pf.run_preflight(MS, NAMES, "real", SourceConn(), TargetConn(), report_dir=tmp_path, memory=(16000, 8000))
    names = {c.name for c in full.checks}
    assert {"Python", "Memory of this PC", "Disk space (logs and reports)", "Source database", "Target database"} <= names
    assert full.ok
    pc_only = pf.run_preflight(MS, NAMES, "real", None, None, report_dir=tmp_path, memory=(16000, 8000))
    assert "Source database" not in {c.name for c in pc_only.checks}


def test_standalone_reports_a_connection_that_fails_instead_of_raising(monkeypatch):
    from pipeline import connections
    monkeypatch.setattr(connections, "load_settings", lambda: {"source": {"driver": "x"}, "target": {}})

    def refuse(*a, **k):
        raise RuntimeError("could not connect to server: connection refused")
    monkeypatch.setattr(connections, "source_connection", refuse)
    monkeypatch.setattr(connections, "target_connection", refuse)
    report = pf.run_preflight_standalone(MS, NAMES)
    failed = {c.name: c for c in report.failures}
    assert "Source connection" in failed and "Target connection" in failed and "Nothing answered" in failed["Source connection"].message
    assert not report.ok
