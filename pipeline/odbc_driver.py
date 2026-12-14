"""Which SQL Server ODBC driver to use. Customers have different ones installed (17, 18, sometimes only 13 or the old
Windows driver), so a driver named in a file that is not installed must not stop the run when a good one is available."""
import logging

log = logging.getLogger("connections")

OLD_WINDOWS_DRIVER = "SQL Server"      # no modern TLS and it ignores TrustServerCertificate: only when nothing else is there


class NoSqlServerDriverError(RuntimeError):
    """No usable SQL Server ODBC driver is installed on this PC."""


def driver_rank(name : str) -> tuple[bool, int]:
    """Sort key, best first with reverse=True: 'ODBC Driver 18 for SQL Server' before 17, the old Windows driver last."""
    digits = "".join(ch if ch.isdigit() else " " for ch in name).split()
    return (name.startswith("ODBC Driver"), int(digits[0]) if digits else 0)


def sql_server_drivers(names : list[str] | None = None) -> list[str]:
    """The SQL Server ODBC drivers among these names (default: the ones installed), best first."""
    if names is None:
        try:
            import pyodbc
            names = list(pyodbc.drivers())
        except Exception:                                  # noqa: BLE001 - pyodbc missing or unusable: none known
            names = []
    return sorted((n for n in names if "SQL Server" in n), key=driver_rank, reverse=True)


def choose_driver(configured : str | None , installed : list[str] | None = None) -> tuple[str, str | None]:
    """(driver to use, note or None). The configured driver when it is installed; otherwise the best installed one, with a
    note saying so. The old Windows driver is used only when it is the only one. Raises NoSqlServerDriverError when none is
    installed, with what to do about it."""
    available = sql_server_drivers(installed)
    if configured and configured in available:
        return configured, None
    modern = [n for n in available if n != OLD_WINDOWS_DRIVER]
    pick = (modern or available or [None])[0]
    if pick is None:
        raise NoSqlServerDriverError(
            "No SQL Server ODBC driver is installed on this PC. Install 'ODBC Driver 18 for SQL Server' "
            "(or 17) from Microsoft, then start again.")
    if not configured:
        return pick, None
    return pick, f"the driver '{configured}' is not installed on this PC; using '{pick}' instead"


def use_driver(configured : str | None) -> str:
    """choose_driver for a connection about to open: logs the note, returns the driver name."""
    driver, note = choose_driver(configured)
    if note:
        log.warning("%s", note)
    return driver
