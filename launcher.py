"""First-start helper of start_migration.bat.   Uses the standard library only, except for `passwords` and `odbc`,
which run after the packages are installed.

    python launcher.py version      print the version
    python launcher.py pathcheck    warn when this folder is so deep that Windows may refuse some package files
    python launcher.py odbc         warn when no SQL Server ODBC driver is installed (never stops the start)
    python launcher.py passwords    ask for the sign-in passwords that are not set yet (add --reset to change them)

The sign-in passwords of the page (Developer, Field Engineer) are stored in .env as a SHA-256 hash, never as the
password itself. Database logins are NOT asked here: they are typed on the page and stay in memory.
"""
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
MIN_LENGTH = 8
ATTEMPTS = 3


def version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "?"
    except OSError:
        return "?"


def write_env_line(line : str , env_file : Path = ENV_FILE) -> None:
    """Put `KEY=value` in the .env file: replace the line of that key if there is one, else add it. Other lines stay."""
    key = line.split("=", 1)[0].strip()
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    kept = [l for l in lines if l.split("=", 1)[0].strip() != key]
    env_file.write_text("\n".join(kept + [line]) + "\n", encoding="utf-8")


def ask_password(role : str , input_password=getpass.getpass) -> str | None:
    """Ask twice, without showing it. None when the person gives up."""
    for attempt in range(ATTEMPTS):
        first = input_password(f"  New password for {role} (at least {MIN_LENGTH} characters, Enter to skip): ")
        if not first:
            return None
        if len(first) < MIN_LENGTH:
            print(f"  Too short: use at least {MIN_LENGTH} characters.")
            continue
        if input_password("  Type it again: ") != first:
            print("  The two entries differ. Try again.")
            continue
        return first
    print("  No password set this time.")
    return None


def passwords(reset : bool = False , env_file : Path = ENV_FILE , input_password=getpass.getpass , ask=input) -> int:
    sys.path.insert(0, str(ROOT))
    from access import roles

    todo = [r for r in roles.ROLES if reset or not roles.is_configured(r)]
    if not todo:
        return 0
    print()
    print("  Sign-in passwords")
    print("  -----------------")
    print("  These passwords open the page. They are saved on this PC as a hash, never as text.")
    print("  The database logins are typed later, on the page, and are not saved.")
    print()
    for role in todo:
        word = "change" if reset else "set"
        if ask(f"  Do you want to {word} the password for {role}? [Y/n] ").strip().lower() in ("n", "no"):
            continue
        password = ask_password(role, input_password)
        if password:
            write_env_line(roles.env_line(role, password), env_file)
            print(f"  Saved: {role}.")
    missing = [r for r in roles.ROLES if not roles.is_configured(r)]
    if missing:
        print()
        print("  Not set: " + ", ".join(missing) + ". Nobody can sign in with that role until it is set.")
        print("  Run start_migration.bat passwords to set it later.")
    return 0


MAX_FOLDER_PATH = 100        # the deepest package file is about 145 characters below venv; Windows stops at 260


def pathcheck(folder : Path = ROOT) -> int:
    if len(str(folder)) > MAX_FOLDER_PATH:
        print(f"  WARNING: the folder path is long ({len(str(folder))} characters). Windows may refuse some package files")
        print(r"  and the install can fail. If it does, move this folder to a short path such as C:\PG_migration.")
        print()
    return 0


def best_driver(names : list[str]) -> str | None:
    """The newest 'ODBC Driver N for SQL Server'; the old Windows driver called 'SQL Server' only if nothing else is there.
    (Same order as ui/conn_form.py driver_rank.)"""
    def rank(name : str) -> tuple[bool, int]:
        digits = "".join(ch if ch.isdigit() else " " for ch in name).split()
        return (name.startswith("ODBC Driver"), int(digits[0]) if digits else 0)
    found = [n for n in names if "SQL Server" in n]
    return max(found, key=rank) if found else None


def odbc() -> int:
    try:
        import pyodbc
        driver = best_driver(list(pyodbc.drivers()))
    except Exception:                                    # noqa: BLE001 - only a hint, never stops the start
        driver = None
    if driver and driver.startswith("ODBC Driver"):
        print("  SQL Server ODBC driver found: " + driver)
    elif driver:
        print()
        print(f'  WARNING: only the old Windows driver "{driver}" is installed. It may fail to connect to a')
        print("  modern SQL Server. Ask IT to install Microsoft ODBC Driver 17 or 18 for SQL Server.")
        print()
    else:
        print()
        print("  WARNING: no SQL Server ODBC driver is installed on this PC.")
        print("  The page opens, but it cannot connect to SQL Server. Ask IT to install")
        print("  Microsoft ODBC Driver 17 or 18 for SQL Server, then start again.")
        print()
    return 0


def main(argv : list[str]) -> int:
    command = argv[0] if argv else ""
    if command == "version":
        print(version())
        return 0
    if command == "pathcheck":
        return pathcheck()
    if command == "odbc":
        return odbc()
    if command == "passwords":
        return passwords(reset="--reset" in argv)
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
