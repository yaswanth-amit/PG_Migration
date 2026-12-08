"""Log tails and exception files."""
from pathlib import Path
from pipeline import log_setup
from pipeline.load import REPORT_DIR


# ----------------------------------------------------------------------------- files

def tail_text(path : Path , lines : int = 200) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def tail_log(run_id : str , lines : int = 200) -> str:
    return tail_text(log_setup.log_file_for(run_id), lines)


def read_exceptions_file(path_text : str | None) -> bytes | None:
    """Exceptions CSV for download. Only files inside the reports folder can be read."""
    if not path_text:
        return None
    path = Path(path_text)
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(REPORT_DIR.resolve()) or not resolved.is_file():
            return None
        return resolved.read_bytes()
    except OSError:
        return None
