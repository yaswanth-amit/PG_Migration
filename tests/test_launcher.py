"""The first-start helper (launcher.py), start_migration.bat and the release files. No database, no network."""
import re
from pathlib import Path

import launcher
from access import roles

ROOT = Path(__file__).resolve().parents[1]


# ----------------------------------------------------------------------------- .env lines
def test_write_env_line_adds_replaces_and_keeps_the_other_lines(tmp_path):
    env = tmp_path / ".env"
    launcher.write_env_line("A=1", env)                         # creates the file
    launcher.write_env_line("B=2", env)
    launcher.write_env_line("A=9", env)                         # replaces, does not repeat
    assert env.read_text(encoding="utf-8").splitlines() == ["B=2", "A=9"]


def test_an_empty_example_line_is_replaced_not_duplicated(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# note\nMIGRATION_DEV_PASSWORD_SHA256=\nTGT_DB_USER=x\n", encoding="utf-8")
    launcher.write_env_line("MIGRATION_DEV_PASSWORD_SHA256=abc", env)
    assert env.read_text(encoding="utf-8").splitlines() == ["# note", "TGT_DB_USER=x", "MIGRATION_DEV_PASSWORD_SHA256=abc"]


# ----------------------------------------------------------------------------- asking for a password
def feed(*answers):
    items = iter(answers)
    return lambda prompt="": next(items)


def test_a_good_password_is_returned_after_two_equal_entries():
    assert launcher.ask_password("Developer", feed("longenough1", "longenough1")) == "longenough1"


def test_a_short_password_or_two_different_entries_are_asked_again():
    assert launcher.ask_password("Developer", feed("short", "longenough1", "longenough1")) == "longenough1"
    assert launcher.ask_password("Developer", feed("longenough1", "different11", "longenough1", "longenough1")) == "longenough1"


def test_enter_skips_and_three_bad_tries_give_up():
    assert launcher.ask_password("Developer", feed("")) is None
    assert launcher.ask_password("Developer", feed("a", "b", "c")) is None


def test_passwords_stores_only_the_hash_for_a_role_that_has_none(tmp_path, monkeypatch):
    configured = {roles.ROLE_DEV: False, roles.ROLE_FIELD: True}
    monkeypatch.setattr(roles, "is_configured", lambda role: configured[role])
    env = tmp_path / ".env"
    code = launcher.passwords(env_file=env, input_password=feed("longenough1", "longenough1"), ask=lambda prompt="": "y")
    text = env.read_text(encoding="utf-8")
    assert code == 0
    assert "longenough1" not in text and re.fullmatch(r"MIGRATION_DEV_PASSWORD_SHA256=scrypt\$\d+\$\d+\$\d+\$[0-9a-f]+\$[0-9a-f]{64}", text.strip())
    assert roles._matches("longenough1", text.strip().split("=", 1)[1])


def test_passwords_asks_nothing_when_every_role_has_one(tmp_path, monkeypatch):
    monkeypatch.setattr(roles, "is_configured", lambda role: True)
    code = launcher.passwords(env_file=tmp_path / ".env", ask=lambda prompt="": (_ for _ in ()).throw(AssertionError("asked")))
    assert code == 0 and not (tmp_path / ".env").exists()


def test_a_role_can_be_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(roles, "is_configured", lambda role: False)
    code = launcher.passwords(env_file=tmp_path / ".env", ask=lambda prompt="": "n")
    assert code == 0 and not (tmp_path / ".env").exists()


# ----------------------------------------------------------------------------- the release files
def test_the_version_is_a_plain_semantic_version():
    assert re.fullmatch(r"\d+\.\d+\.\d+", (ROOT / "VERSION").read_text(encoding="utf-8").strip())
    assert launcher.version() == (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_requirements_list_every_package_the_page_imports():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for package in ("polars", "pandas", "pyodbc", "psycopg", "pyyaml", "streamlit"):
        assert package in text, package
    assert "pytest" not in text                                   # tests are for developers: requirements-dev.txt


def test_the_batch_file_does_the_steps_in_order():
    bat = (ROOT / "start_migration.bat").read_bytes()
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b"")          # CRLF: labels and goto need it
    assert all(b < 128 for b in bat), "the batch file must be plain ASCII"
    text = bat.decode("ascii")
    steps = ["call :find_python", "call :install_python", "-m venv", "requirements.txt", "pip install", "launcher.py odbc", "launcher.py passwords",
             "streamlit run ui_app.py"]
    positions = [text.index(s) for s in steps]
    assert positions == sorted(positions), "venv, packages, ODBC check, passwords and the page must run in this order"
    assert "venv\\Scripts\\python.exe" in text
    assert "py -3" in text and "PrependPath=1" in text and "InstallAllUsers=0" in text   # per-user install, on the PATH
    assert "Get-AuthenticodeSignature" in text and "Python Software Foundation" in text   # a download is run only when signed


def test_the_env_example_holds_no_secret():
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("MIGRATION_") and "=" in line:
            assert line.split("=", 1)[1] == "", line
    assert "!.env.example" in (ROOT / ".gitignore").read_text(encoding="utf-8")       # the example is tracked, .env is not


# ----------------------------------------------------------------------------- the ODBC driver choice
DRIVERS = ["SQL Server", "ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server", "Microsoft Access Driver (*.mdb)"]


def test_the_newest_odbc_driver_is_chosen_and_the_old_windows_driver_comes_last():
    assert launcher.best_driver(DRIVERS) == "ODBC Driver 18 for SQL Server"
    assert launcher.best_driver(["SQL Server", "ODBC Driver 17 for SQL Server"]) == "ODBC Driver 17 for SQL Server"
    assert launcher.best_driver(["SQL Server"]) == "SQL Server"                    # only then, and odbc() warns
    assert launcher.best_driver(["Microsoft Access Driver (*.mdb)"]) is None


def test_the_page_orders_the_drivers_the_same_way(monkeypatch):
    import pyodbc
    from ui import conn_form
    monkeypatch.setattr(pyodbc, "drivers", lambda: DRIVERS)
    assert conn_form.sql_drivers() == ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "SQL Server"]
    assert conn_form.sql_drivers()[0] == launcher.best_driver(DRIVERS)
