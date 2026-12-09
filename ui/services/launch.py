"""Connection info (no secrets) and starting a run as a separate process."""
import json
import os
import subprocess
import sys
import yaml
from datetime import datetime
from pathlib import Path
from pipeline import log_setup
from ui.services.common import BASE_DIR


# ----------------------------------------------------------------------------- connection info (no secrets)

def connection_info() -> dict:
    """Host and database names only: from the settings typed on the screen when there are any, else straight
    from connections.yaml. Passwords are never read here."""
    from pipeline import connections
    typed = connections._RUNTIME
    if typed:
        raw = {"source": {k: typed["source"].get(k) for k in ("server", "database")},
               "target": {k: typed["target"].get(k) for k in ("host", "port", "database")}}
    else:
        path = BASE_DIR / "config" / "connections.yaml"
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except OSError:
            return {}
    src, tgt = raw.get("source") or {}, raw.get("target") or {}
    return {"source": f"{src.get('server', '?')} / {src.get('database', '?')}",
            "target": f"{tgt.get('host', '?')}:{tgt.get('port', 5432)} / {tgt.get('database', '?')}",
            "target_database": tgt.get("database", "")}


# ----------------------------------------------------------------------------- starting a run

def build_run_command(tables : list[str] | None , mode : str , confirm_target : str | None = None ,
                      start : datetime | None = None , end : datetime | None = None , days : int | None = None ,
                      max_windows : int | None = None , resume : bool = True ,
                      progress_file : Path | str | None = None ,
                      experiment : Path | str | None = None ,
                      methods : dict[str, str] | None = None) -> list[str]:
    """The command that starts main.py. tables=None means all. Only values chosen on the page go in."""
    command = [sys.executable, "-u", str(BASE_DIR / "main.py"), "run",
               "--tables", "all" if not tables else ",".join(tables), "--mode", mode]
    if mode == "real" and confirm_target:
        command += ["--confirm-target", confirm_target]
    if start:
        command += ["--from", start.strftime("%Y-%m-%d")]
    if end:
        command += ["--to", end.strftime("%Y-%m-%d")]
    if days:
        command += ["--days", str(int(days))]
    if max_windows is not None:
        command += ["--max-windows", str(int(max_windows))]
    if not resume:
        command.append("--no-resume")
    if progress_file:
        command += ["--progress-file", str(progress_file)]
    if experiment:
        command += ["--experiment", str(experiment)]
    for table, method in sorted((methods or {}).items()):         # only a method that differs from the table's default
        command += ["--method", f"{table}={method}"]
    return command


def run_environment(settings : dict | None) -> dict[str, str]:
    """The environment of the migration process. Connection settings typed on the screen (passwords included)
    travel here, in memory, and not in the command line, so they show in no process list, log or file."""
    from pipeline.connections import ENV_SETTINGS
    env = dict(os.environ)
    env.pop(ENV_SETTINGS, None)
    if settings:
        env[ENV_SETTINGS] = json.dumps(settings)
    return env


def launch_run(command : list[str], settings : dict | None = None) -> tuple[subprocess.Popen, Path]:
    """Start the migration as its own process, so a browser refresh or a closed tab never interrupts it.
    Its console output goes to a file, which the Monitor tab shows (this is where an early error appears)."""
    log_setup.LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = log_setup.LOG_DIR / f"launch_{datetime.now():%Y%m%d_%H%M%S}.txt"
    handle = open(out_path, "w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(command, cwd=BASE_DIR, stdout=handle, stderr=subprocess.STDOUT, creationflags=flags,
                               env=run_environment(settings))
    return process, out_path
