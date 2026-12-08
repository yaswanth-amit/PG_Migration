"""One migration at a time.

assert_target_empty and the window delete-then-insert are check-then-act: two runs at once (a double click in the
page plus the command line, two people) could load duplicates or interleave a window. So every run first takes a
PostgreSQL session-level advisory lock on its own connection and refuses to start when it cannot get it.

* The lock lives in the target database (the key space is per database), so it protects exactly that target.
* It is held for the whole run and released by the server when the connection ends, also when the process is
  killed or the machine loses power. Nothing can be left locked.
* It blocks nothing else: only another migration run asks for this key.
* It must reach PostgreSQL on a session that stays the same: do not put a transaction-pooling PgBouncer in between.
"""
from contextlib import contextmanager

from pipeline import connections

LOCK_KEY = 0x54504D4D49475231                       # fixed 63-bit number ("TPMMIGR1"); never change it
LOCK_APPLICATION_NAME = connections.APPLICATION_NAME + "-run-lock"


class RunInProgressError(RuntimeError):
    """Another migration run holds the lock for this target database."""


def _holder_description(cur) -> str:
    """Who holds the lock, as far as this login may see. Best effort: never raises."""
    try:
        cur.execute(
            """SELECT a.application_name, a.backend_start, a.client_addr::text
                 FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
                WHERE l.locktype = 'advisory' AND l.granted AND l.pid <> pg_backend_pid()
                  AND l.classid = %s AND l.objid = %s AND l.objsubid = 1
                LIMIT 1""",
            ((LOCK_KEY >> 32) & 0xFFFFFFFF, LOCK_KEY & 0xFFFFFFFF))
        row = cur.fetchone()
    except Exception:
        return ""
    if not row:
        return ""
    name, started, address = row
    parts = [p for p in (name, f"connected since {started:%Y-%m-%d %H:%M:%S}" if started else "",
                         f"from {address}" if address else "") if p]
    return " (" + ", ".join(parts) + ")" if parts else ""


@contextmanager
def run_lock():
    """Hold the one-run-at-a-time lock for the length of the block. Raises RunInProgressError when it is taken."""
    with connections.target_connection(application_name=LOCK_APPLICATION_NAME) as conn:
        conn.autocommit = True                       # no transaction: nothing here can sit idle in one
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))
            if not cur.fetchone()[0]:
                raise RunInProgressError(
                    "another migration run is already using this target database" + _holder_description(cur) +
                    ". Wait for it to finish; do not start a second one.")
        try:
            yield
        finally:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            except Exception:
                pass                                 # the connection is closing anyway, which releases it
