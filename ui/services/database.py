"""Read-only reads of the migration.* tracking tables (status, runs, windows, events) and the stop-marker."""
from ui.services.common import is_offline


# ----------------------------------------------------------------------------- database (read only)

def query(sql_text : str , params : tuple = ()) -> tuple[list[dict], str | None]:
    """Run a read-only query on the target database. Returns (rows, error message or None)."""
    if is_offline():
        return [], "offline mode: the database is not used"
    try:
        from pipeline.connections import target_connection
        import psycopg
        with target_connection() as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(sql_text, params)
                    names = [d.name for d in cur.description]
                    return [dict(zip(names, row)) for row in cur.fetchall()], None
            except psycopg.errors.UndefinedTable:
                conn.rollback()
                return [], "The 'migration' schema does not exist yet. Create it from sql/migration_schema.sql."
    except Exception as e:                      # noqa: BLE001 - the page must keep working without a database
        return [], f"Cannot read the target database ({type(e).__name__})."


def fetch_status() ->tuple[dict[str, dict], str | None]:
    rows, error = query("SELECT table_name, status, rows_read, rows_loaded, rows_excepted, finished_at, run_id "
                        "FROM migration.table_status")
    return {r["table_name"]: r for r in rows}, error


def fetch_runs(limit : int = 30) -> tuple[list[dict], str | None]:
    return query("SELECT run_id::text AS run_id, started_at, finished_at, mode, status, started_by, target_db "
                 "FROM migration.run ORDER BY started_at DESC LIMIT %s", (limit,))


def fetch_table_runs(run_id : str) -> tuple[list[dict], str | None]:
    return query("SELECT table_name, status, rows_read, rows_loaded, rows_excepted, lookup_misses, "
                 "started_at, finished_at, error, exceptions_file FROM migration.table_run "
                 "WHERE run_id = %s::uuid ORDER BY id", (run_id,))


def fetch_windows(run_id : str , table_name : str) -> tuple[list[dict], str | None]:
    return query("SELECT window_no, window_start, window_end, status, rows_source, rows_read, rows_loaded, "
                 "rows_excepted, started_at, finished_at, error FROM migration.window_run "
                 "WHERE run_id = %s::uuid AND table_name = %s ORDER BY window_no", (run_id, table_name))


def fetch_events(run_id : str , limit : int = 100) -> tuple[list[dict], str | None]:
    return query("SELECT at, level, table_name, message FROM migration.event "
                 "WHERE run_id = %s::uuid ORDER BY id DESC LIMIT %s", (run_id, limit))


def running_runs() -> list[dict]:
    rows, _ = query("SELECT run_id::text AS run_id, started_at, mode, started_by FROM migration.run "
                    "WHERE status = 'running' ORDER BY started_at DESC")
    return rows


def mark_running_as_stopped() -> str | None:
    """After a run process was stopped by hand: close the rows it left in 'running'. Returns an error or None."""
    if is_offline():
        return "offline mode"
    try:
        from pipeline.connections import target_connection
        with target_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE migration.window_run SET status='failed', error='stopped by the operator', "
                            "finished_at=now() WHERE status='running'")
                cur.execute("UPDATE migration.table_run SET status='failed', error='stopped by the operator', "
                            "finished_at=now() WHERE status='running'")
                cur.execute("UPDATE migration.run SET status='cancelled', finished_at=now() WHERE status='running'")
        return None
    except Exception as e:                      # noqa: BLE001
        return f"Could not update the tracking tables ({type(e).__name__})."
