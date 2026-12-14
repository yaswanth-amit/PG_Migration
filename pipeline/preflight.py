"""Pre-flight checks: can THIS PC and THESE two databases run the migration? Everything is read-only and quick.

Each check is a small function that takes what it needs and returns Check objects, so it can be tested on its own and a new check
is one function and one line in run_preflight. A check that itself fails is reported as a failure, never raised: the report is
the answer. FAIL = the run would stop (or break something); WARN = it can run, but read the note; OK = fine.

The result is also a one-page "can this customer's PC run it?" report: `python main.py preflight`."""
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pipeline import error_hints, odbc_driver, tuning

OK, WARN, FAIL = "ok", "warn", "fail"
MIN_PYTHON = (3, 11)                       # requirements.txt
LOW_FREE_MB_WARN = 1024                    # this PC: free memory below which a warning is shown
LOW_DISK_MB_WARN, LOW_DISK_MB_FAIL = 1024, 200
POSTGRES_MIN_FOR_UUID = 13                 # migration.* uses gen_random_uuid(), built in from PostgreSQL 13
LIST_LIMIT = 8                             # names shown in a message


@dataclass(frozen=True)
class Check:
    name : str
    level : str
    message : str


@dataclass
class Report:
    checks : list[Check] = field(default_factory=list)

    def add(self , *checks : Check) -> None:
        self.checks.extend(checks)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if c.level == FAIL]

    @property
    def warnings(self) -> list[Check]:
        return [c for c in self.checks if c.level == WARN]

    @property
    def ok(self) -> bool:
        return not self.failures

    def lines(self , only_problems : bool = False) -> list[str]:
        mark = {OK: "  ok  ", WARN: " WARN ", FAIL: " FAIL "}
        shown = [c for c in self.checks if not only_problems or c.level != OK]
        return [f"[{mark[c.level]}] {c.name}: {c.message}" for c in shown]

    def summary(self) -> str:
        if self.failures:
            return f"{len(self.failures)} problem(s) must be fixed before a real run, {len(self.warnings)} warning(s)."
        if self.warnings:
            return f"Ready, with {len(self.warnings)} warning(s)."
        return "Ready: every check passed."


def _names(items : list[str]) -> str:
    shown = ", ".join(items[:LIST_LIMIT])
    return shown + (f" and {len(items) - LIST_LIMIT} more" if len(items) > LIST_LIMIT else "")


# ----------------------------------------------------------------------------- this PC
def check_python(version : tuple = None) -> Check:
    version = version or sys.version_info[:2]
    text = ".".join(str(v) for v in version[:3])
    if tuple(version[:2]) < MIN_PYTHON:
        return Check("Python", FAIL, f"{text} is too old; Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer is needed.")
    return Check("Python", OK, text)


def check_driver(configured : str | None , installed : list[str] | None = None) -> Check:
    try:
        driver, note = odbc_driver.choose_driver(configured, installed)
    except odbc_driver.NoSqlServerDriverError as e:
        return Check("SQL Server ODBC driver", FAIL, str(e))
    if note:
        return Check("SQL Server ODBC driver", WARN, f"{note}.")
    return Check("SQL Server ODBC driver", OK, driver)


def check_memory(memory : tuple | None = None , profile : str = "auto") -> list[Check]:
    total, free = memory if memory is not None else tuning.read_memory()
    plan = tuning.recommend(profile, (total, free))
    chunk = f"Chunks of {plan.batch_size:,} rows ({plan.reason})."
    if free is None:
        return [Check("Memory of this PC", WARN, f"could not be read. {chunk}")]
    level = WARN if free < LOW_FREE_MB_WARN else OK
    advice = " Close other programs, or use MIGRATION_PROFILE=low." if level == WARN else ""
    return [Check("Memory of this PC", level, f"{free:,} MB free of {total:,} MB. {chunk}{advice}")]


def check_disk(path : Path , usage=shutil.disk_usage) -> Check:
    try:
        free_mb = usage(path).free // 2**20
    except OSError as e:
        return Check("Disk space (logs and reports)", WARN, f"could not be read ({type(e).__name__}).")
    text = f"{free_mb:,} MB free where the logs and reports are written"
    if free_mb < LOW_DISK_MB_FAIL:
        return Check("Disk space (logs and reports)", FAIL, f"{text}; a run writes logs and exception reports here.")
    if free_mb < LOW_DISK_MB_WARN:
        return Check("Disk space (logs and reports)", WARN, text + ".")
    return Check("Disk space (logs and reports)", OK, text)


# ----------------------------------------------------------------------------- the source (SQL Server)
def check_source(conn , ms , names : list[str]) -> list[Check]:
    from pipeline.schema_adapt import source_table_exists
    checks = []
    try:
        cur = conn.cursor()
        cur.execute("SELECT CAST(SERVERPROPERTY('ProductMajorVersion') AS int), @@SERVERNAME, DB_NAME()")
        major, server, database = cur.fetchone()
        text = f"{server} / {database}, SQL Server major version {major}"
        checks.append(Check("Source database", WARN if (major or 99) < 10 else OK,
                            text + ("; the tool uses CAST(... AS date), which needs SQL Server 2008 or newer." if (major or 99) < 10 else "")))
    except Exception as e:                                  # noqa: BLE001 - reported, never raised
        return [Check("Source database", FAIL, error_hints.explain(e))]
    missing = [n for n in names if source_table_exists(conn, ms.tables[n]) is False]
    if len(missing) == len(names):
        checks.append(Check("Source tables", FAIL, "none of the selected tables exists in this source database. Is it the right database?"))
    elif missing:
        checks.append(Check("Source tables", OK, f"{len(names) - len(missing)} of {len(names)} selected tables are in the source; "
                                                 f"{len(missing)} are not and will be skipped ({_names(missing)})."))
    else:
        checks.append(Check("Source tables", OK, f"all {len(names)} selected tables are in the source."))
    probe = next((n for n in names if n not in missing), None)
    if probe is not None:
        from pipeline import extract as ex
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT TOP 1 1 FROM {ex._source_table_sql(ms.tables[probe])}")
            cur.fetchall()
            checks.append(Check("Source read right", OK, f"{probe} can be read."))
        except Exception as e:                              # noqa: BLE001
            checks.append(Check("Source read right", FAIL, f"{probe} cannot be read: {error_hints.explain(e)}"))
    return checks


# ----------------------------------------------------------------------------- the target (PostgreSQL)
def _qualified(m) -> str:
    from pipeline.load import target_schema_name
    return f'"{target_schema_name(m)}"."{m.tgt_table}"'


def check_target(conn , ms , names : list[str] , mode : str = "real") -> list[Check]:
    from pipeline.load import target_schema_name
    checks = []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_setting('server_version_num')::int, "
                        "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user), current_user")
            database, version_num, superuser, user = cur.fetchone()
            major = version_num // 10000
            extensions = []
            cur.execute("SELECT extname || ' ' || extversion FROM pg_extension WHERE extname <> 'plpgsql' ORDER BY 1")
            extensions = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT to_regclass('migration.run') IS NOT NULL")
            tracking = bool(cur.fetchone()[0])
            wanted = {target_schema_name(ms.tables[n]) for n in names}
            cur.execute("SELECT s FROM unnest(%s::text[]) AS t(s) WHERE NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = t.s)",
                        (sorted(wanted),))
            no_schema = [r[0] for r in cur.fetchall()]
            tables = {n: _qualified(ms.tables[n]) for n in names}
            cur.execute("SELECT q FROM unnest(%s::text[]) AS t(q) WHERE to_regclass(t.q) IS NULL", (sorted(set(tables.values())),))
            no_table = {r[0] for r in cur.fetchall()}
            needs_delete = {_qualified(ms.tables[n]) for n in names if "batching" in ms.tables[n].raw}
            cur.execute(
                "SELECT q FROM unnest(%s::text[]) AS t(q) WHERE to_regclass(t.q) IS NOT NULL AND NOT ("
                "has_table_privilege(t.q, 'SELECT') AND has_table_privilege(t.q, 'INSERT') AND "
                "(CASE WHEN t.q = ANY(%s::text[]) THEN has_table_privilege(t.q, 'DELETE') "
                "ELSE has_table_privilege(t.q, 'UPDATE') OR has_table_privilege(t.q, 'DELETE') END))",
                (sorted(set(tables.values())), sorted(needs_delete)))
            no_right = [r[0] for r in cur.fetchall()]
        conn.rollback()
    except Exception as e:                                  # noqa: BLE001 - reported, never raised
        try:
            conn.rollback()
        except Exception:                                   # noqa: BLE001
            pass
        return [Check("Target database", FAIL, error_hints.explain(e))]

    checks.append(Check("Target database", WARN if major < POSTGRES_MIN_FOR_UUID else OK,
                        f"{database}, PostgreSQL {major}, logged in as {user}"
                        + (f". The migration schema uses gen_random_uuid(), built in from PostgreSQL {POSTGRES_MIN_FOR_UUID}; "
                           "this version needs the pgcrypto extension." if major < POSTGRES_MIN_FOR_UUID else "")))
    checks.append(Check("Target extensions", OK, _names(extensions) if extensions else "none besides plpgsql"))
    checks.append(Check("Target login", WARN if superuser else OK,
                        "is a superuser: a migration login should have only the rights it needs (see sql/create_target_role_postgres.sql)."
                        if superuser else "is not a superuser"))
    checks.append(Check("Tracking schema", OK if tracking else FAIL,
                        "migration.* is there" if tracking else "the 'migration' schema is missing. Create it from sql/migration_schema.sql "
                                                               "(reviewed by the DBA) first."))
    checks.append(Check("Target schemas", FAIL if no_schema else OK,
                        f"missing: {_names(sorted(no_schema))}" if no_schema else f"all {len({target_schema_name(ms.tables[n]) for n in names})} exist"))
    missing_names = sorted(n for n, q in tables.items() if q in no_table)
    checks.append(Check("Target tables", FAIL if missing_names else OK,
                        f"{len(missing_names)} of {len(names)} do not exist: {_names(missing_names)}" if missing_names
                        else f"all {len(names)} exist"))
    denied = sorted(n for n, q in tables.items() if q in set(no_right))
    checks.append(Check("Target rights", FAIL if denied else OK,
                        f"this login lacks SELECT, INSERT and DELETE/UPDATE on {len(denied)} table(s): {_names(denied)}" if denied
                        else "SELECT, INSERT and DELETE/UPDATE are allowed on every selected table"))
    return checks


# ----------------------------------------------------------------------------- everything
def _safely(name : str , work) -> list[Check]:
    try:
        result = work()
        return result if isinstance(result, list) else [result]
    except Exception as e:                                  # noqa: BLE001 - a check that breaks is a finding, not a crash
        return [Check(name, FAIL, f"the check itself failed: {error_hints.explain(e)}")]


def run_preflight(ms , names : list[str] , mode : str , src_conn , tgt_conn , *, configured_driver : str | None = None ,
                  report_dir : Path | None = None , memory : tuple | None = None) -> Report:
    """All checks, with the two connections already open. The PC checks come first, so a missing driver shows up
    even though nothing could connect."""
    from pipeline import log_setup
    report = Report()
    report.add(*_safely("Python", check_python))
    report.add(*_safely("SQL Server ODBC driver", lambda: check_driver(configured_driver)))
    report.add(*_safely("Memory of this PC", lambda: check_memory(memory, tuning.profile_from_env())))
    report.add(*_safely("Disk space", lambda: check_disk(report_dir or log_setup.LOG_DIR.parent)))
    if src_conn is not None:
        report.add(*_safely("Source database", lambda: check_source(src_conn, ms, names)))
    if tgt_conn is not None:
        report.add(*_safely("Target database", lambda: check_target(tgt_conn, ms, names, mode)))
    return report


def run_preflight_standalone(ms , names : list[str] , mode : str = "real") -> Report:
    """Open both connections itself (a failed connection is a finding) and run every check. For `main.py preflight` and the page."""
    from contextlib import ExitStack
    from pipeline import connections
    report = Report()
    with ExitStack() as stack:
        src = tgt = None
        driver = None
        try:
            driver = connections.load_settings()["source"].get("driver")
        except Exception as e:                              # noqa: BLE001
            report.add(Check("Connection settings", FAIL, error_hints.explain(e)))
        if not report.failures:
            try:
                src = stack.enter_context(connections.source_connection())
            except Exception as e:                          # noqa: BLE001
                report.add(Check("Source connection", FAIL, error_hints.explain(e)))
            try:
                tgt = stack.enter_context(connections.target_connection())
            except Exception as e:                          # noqa: BLE001
                report.add(Check("Target connection", FAIL, error_hints.explain(e)))
        found = run_preflight(ms, names, mode, src, tgt, configured_driver=driver)
        report.checks = report.checks + found.checks
    return report
