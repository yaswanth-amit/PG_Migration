"""Repeat a unit of work that failed for a reason that passes by itself.

A window (or a whole table that is loaded in one piece) is safe to repeat: it runs in ONE target transaction, so a failure
leaves nothing behind, and it deletes its own dates before loading them. That makes a short wait and a second try the right
answer to a deadlock, a lock held by someone else for a moment, or a source server that is briefly out of memory.

What is NOT repeated: a wrong mapping, a data error, a missing table, a permission error, and a lost connection (the
connections are not re-opened here; a run that stops this way continues from its first unfinished window when started again)."""
import os
import random
import time
from dataclasses import dataclass

DEFAULT_ATTEMPTS = 3            # tries in all, so two repeats
DEFAULT_WAIT_S = 5              # before the second try; doubled before each next one
MAX_WAIT_S = 120
ATTEMPTS_LIMIT = 10

# SQL Server error numbers that pass by themselves
SQLSERVER_TRANSIENT = {
    1205: "the source chose this work as a deadlock victim",
    1222: "a lock request on the source timed out",
    701: "the source server is short of memory",
    802: "the source server is short of memory (buffer pool)",
    8645: "the source server waited too long for memory",
    8651: "the source server is short of memory for the query",
}
POSTGRES_TRANSIENT = ("DeadlockDetected", "SerializationFailure", "LockNotAvailable", "TooManyConnections")


@dataclass(frozen=True)
class RetryPolicy:
    attempts : int = DEFAULT_ATTEMPTS
    wait_s : float = DEFAULT_WAIT_S
    max_wait_s : float = MAX_WAIT_S

    def wait_for(self , attempt : int) -> float:
        """Seconds to wait after the given failed attempt (1 = the first): 5, 10, 20 ... up to the maximum."""
        return min(self.wait_s * (2 ** (attempt - 1)), self.max_wait_s)


def policy_from_env() -> RetryPolicy:
    """MIGRATION_RETRY_ATTEMPTS (tries in all, 1 = never repeat) and MIGRATION_RETRY_WAIT_S (seconds before the first repeat)."""
    def number(name : str , default : float , low : float , high : float) -> float:
        text = (os.environ.get(name) or "").strip()
        if not text:
            return default
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"{name} must be a number, not '{text}'") from None
        if not low <= value <= high:
            raise ValueError(f"{name} must be between {low:g} and {high:g}, not {value:g}")
        return value
    return RetryPolicy(attempts=int(number("MIGRATION_RETRY_ATTEMPTS", DEFAULT_ATTEMPTS, 1, ATTEMPTS_LIMIT)),
                       wait_s=number("MIGRATION_RETRY_WAIT_S", DEFAULT_WAIT_S, 0, MAX_WAIT_S))


def _sqlserver_number(error : BaseException) -> int | None:
    """The SQL Server error number inside a pyodbc error text ('... (802) (SQLExecDirectW)'), else None."""
    import re
    match = re.search(r"\((\d{3,5})\)(?:\s*\(SQL|\s*$)", str(error)) or re.search(r"Msg (\d{3,5})", str(error))
    return int(match.group(1)) if match else None


def classify(error : BaseException) -> str | None:
    """Why this error is worth a second try, or None when it is not."""
    import pyodbc
    import psycopg
    from pipeline.load import TargetBusyError
    if isinstance(error, TargetBusyError):
        return "the target table is busy (another session holds it)"
    if isinstance(error, psycopg.Error):
        name = type(error).__name__
        if name in POSTGRES_TRANSIENT:
            return {"DeadlockDetected": "the target chose this work as a deadlock victim",
                    "SerializationFailure": "the target could not serialize this work",
                    "LockNotAvailable": "the target table is locked by another session",
                    "TooManyConnections": "the target has no free connection"}[name]
        return None
    if isinstance(error, pyodbc.Error):
        number = _sqlserver_number(error)
        if number in SQLSERVER_TRANSIENT:
            return SQLSERVER_TRANSIENT[number]
        if "timeout expired" in str(error).lower() and (getattr(error, "args", [""])[0] or "") == "HYT00":
            return "a source query timed out"
    return None


_sleep = time.sleep         # replaced in tests


def call(work , policy : RetryPolicy , describe : str , log=None , before_retry=None , should_stop=None):
    """Run work() and return its result; repeat it after a transient error, up to policy.attempts tries in all.

    before_retry(error) cleans up first (roll back a connection). should_stop() may raise to end the waiting (the Stop button).
    The last error is raised unchanged, so callers handle it as before."""
    attempt = 1
    while True:
        try:
            return work()
        except Exception as error:                          # noqa: BLE001 - classified below; anything else is raised
            reason = classify(error)
            if reason is None or attempt >= policy.attempts:
                if reason is not None and log is not None:
                    log.error("%s: giving up after %d attempts (%s)", describe, attempt, reason)
                raise
            wait = policy.wait_for(attempt)
            if log is not None:
                log.warning("%s: %s; trying again in %.0f s (attempt %d of %d)", describe, reason, wait, attempt + 1, policy.attempts)
            if should_stop is not None:
                should_stop()
            if before_retry is not None:
                before_retry(error)
            remaining = wait + random.uniform(0, min(wait, 1.0)) if wait else 0     # a little jitter: two workers do not retry together
            while remaining > 0:
                chunk = min(remaining, 1.0)
                _sleep(chunk)
                remaining -= chunk
                if should_stop is not None:
                    should_stop()
            attempt += 1
