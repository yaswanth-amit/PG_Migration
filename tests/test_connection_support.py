"""ODBC driver choice and readable connection errors (pipeline/odbc_driver.py, pipeline/error_hints.py)."""
import pytest

from pipeline import error_hints, odbc_driver

BOTH = ["ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server", "SQL Server", "Microsoft Access Driver (*.mdb)"]


def test_drivers_are_listed_best_first_and_only_sql_server_ones():
    assert odbc_driver.sql_server_drivers(BOTH) == ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "SQL Server"]
    assert odbc_driver.sql_server_drivers(["Microsoft Access Driver (*.mdb)"]) == []


def test_the_configured_driver_is_used_when_it_is_installed():
    assert odbc_driver.choose_driver("ODBC Driver 17 for SQL Server", BOTH) == ("ODBC Driver 17 for SQL Server", None)


def test_a_driver_that_is_not_installed_is_replaced_by_the_best_installed_one_with_a_note():
    driver, note = odbc_driver.choose_driver("ODBC Driver 17 for SQL Server", ["ODBC Driver 18 for SQL Server", "SQL Server"])
    assert driver == "ODBC Driver 18 for SQL Server" and "17" in note and "18" in note


def test_the_old_windows_driver_is_only_the_last_resort():
    assert odbc_driver.choose_driver("ODBC Driver 17 for SQL Server", ["SQL Server"])[0] == "SQL Server"
    assert odbc_driver.choose_driver(None, ["SQL Server", "ODBC Driver 13 for SQL Server"]) == ("ODBC Driver 13 for SQL Server", None)


def test_no_driver_at_all_says_what_to_install():
    with pytest.raises(odbc_driver.NoSqlServerDriverError, match="ODBC Driver 18"):
        odbc_driver.choose_driver("ODBC Driver 17 for SQL Server", ["Microsoft Access Driver (*.mdb)"])


@pytest.mark.parametrize("message, expected", [
    ("Login failed for user 'x'", "user name and password"),
    ("[IM002] Data source name not found", "ODBC"),
    ("SSL certificate verify failed", "certificate"),
    ("connection refused", "port"),
    ("could not translate host name \"db\"", "host name is unknown"),
    ("There is insufficient memory available in the buffer pool. (802)", "short of memory"),
    ("deadlock detected", "Repeat"),
    ("permission denied for table t", "lacks a right"),
    ("could not extend file: No space left on device", "disk"),
    ("FATAL: remaining connection slots are reserved", "free connection"),
    ("database \"zz\" does not exist", "database name"),
])
def test_common_causes_get_a_hint(message, expected):
    assert expected.lower() in error_hints.hint_for(message).lower()


def test_an_unknown_error_gets_no_hint_and_a_relation_that_does_not_exist_is_not_called_a_database_problem():
    assert error_hints.hint_for("something odd") == ""
    assert error_hints.hint_for('relation "x" does not exist') == ""


def test_explain_removes_the_passwords_and_keeps_the_error_name():
    text = error_hints.explain(RuntimeError("Login failed, password hunter2 was refused"), ["hunter2", None, ""])
    assert "hunter2" not in text and "RuntimeError" in text and "***" in text and "user name" in text
