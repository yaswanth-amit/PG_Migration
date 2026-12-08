"""The live progress file written by a run, and how to read and summarise it."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from pipeline import log_setup
from ui.services.common import DONE_STATUSES, FINISHED, NOT_IN_SOURCE


# ----------------------------------------------------------------------------- live progress (file written by the run)

STALE_SECONDS = 900          # a "running" file nobody has touched for this long belongs to a dead process
RUN_PHASES = [("preparing", "Prepare"), ("counting", "Count rows"), ("migrating", "Migrate"),
              ("finalizing", "Finalize")]
TABLE_STAGES = [("extract", "Extract"), ("transform", "Transform"), ("load", "Load"), ("record", "Record")]


def new_progress_path() -> Path:
    log_setup.LOG_DIR.mkdir(parents=True, exist_ok=True)
    return log_setup.LOG_DIR / f"progress_{datetime.now():%Y%m%d_%H%M%S}.json"


def read_progress(path : Path | str | None) -> dict | None:
    """The progress snapshot, or None when the file is missing or half-written."""
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_progress_path() -> Path | None:
    """The newest progress file, so a reloaded page can pick up a run that is still going."""
    try:
        files = sorted(log_setup.LOG_DIR.glob("progress_*.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    return files[-1] if files else None


def pid_is_running(pid : int | None) -> bool | None:
    """Is a process with this id running? None when it cannot be told."""
    if not pid:
        return None
    try:
        if os.name == "nt":
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return bool(ok) and code.value == 259                                      # STILL_ACTIVE
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:                                    # noqa: BLE001
        return None


def is_active(snapshot : dict | None , process_alive : bool | None = None , now : float | None = None) -> bool:
    """Is this run still going? A process handle is the truth when we have one, then the process id written in
    the progress file; only when neither can be used, how recently the file was updated."""
    if not snapshot or snapshot.get("status") not in ("running", "starting"):
        return False
    if process_alive is None:
        process_alive = pid_is_running(snapshot.get("pid"))
    if process_alive is not None:
        return process_alive
    return (now or time.time()) - snapshot.get("updated_ts", 0) < STALE_SECONDS


def summarize_progress(snapshot : dict , now : float | None = None) -> dict:
    """Totals, percentage, speed and ETA for the progress cards."""
    now = now or time.time()
    tables = snapshot.get("tables", [])
    running = snapshot.get("status") in ("running", "starting")
    end = now if running else (snapshot.get("finished_ts") or snapshot.get("updated_ts") or now)
    elapsed = max(end - snapshot.get("started_ts", end), 0.0)

    rows_read = sum(t.get("rows_read", 0) for t in tables)
    rows_loaded = sum(t.get("rows_loaded", 0) for t in tables)
    rows_excepted = sum(t.get("rows_excepted", 0) for t in tables)
    known = [t for t in tables if t.get("rows_total") is not None]
    rows_total = sum(t["rows_total"] for t in known) if len(known) == len(tables) and tables else None

    pct = None
    if rows_total:
        pct = min(rows_read / rows_total, 1.0)
    elif tables:                                    # no counts: fall back to finished tables
        pct = sum(1 for t in tables if t.get("status") in FINISHED) / len(tables)
    if not running and snapshot.get("status") in DONE_STATUSES:
        pct = 1.0

    rate = rows_read / elapsed if elapsed > 1 and rows_read else 0.0
    eta = (rows_total - rows_read) / rate if running and rate and rows_total and rows_total > rows_read else None
    active = next((t for t in tables if t.get("status") == "running"), None)
    return {"rows_read": rows_read, "rows_loaded": rows_loaded, "rows_excepted": rows_excepted,
            "rows_total": rows_total, "pct": pct or 0.0, "elapsed": elapsed, "rate": rate, "eta": eta,
            "tables_total": len(tables), "tables_done": sum(1 for t in tables if t.get("status") in DONE_STATUSES + (NOT_IN_SOURCE,)),
            "tables_failed": sum(1 for t in tables if t.get("status") in ("failed", "blocked")),
            "active_table": active["name"] if active else None,
            "active_stage": active.get("stage") if active else None,
            "phase": snapshot.get("phase")}


def fmt_int(value : int | None) -> str:
    return "—" if value is None else f"{int(value):,}"


def fmt_duration(seconds : float | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
