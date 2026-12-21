"""The three screens (sign in, connect, main), the two roles, and the typed connection settings.
No database, no browser, no real run: the page runs headless in offline mode and the process launch is replaced.
Run with:  python -m pytest tests/test_screens.py -q
"""
import hashlib
import json
import os
from pathlib import Path

os.environ["PG_MIGRATION_UI_OFFLINE"] = "1"                 # before anything reads it

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from access import roles
from access.roles import ROLE_DEV, ROLE_FIELD
from pipeline import connections
from ui import conn_form as cf
from ui import services
from ui.pages import PAGE_HELP, PAGE_HISTORY, PAGE_LIVE, PAGE_MAPPING, PAGE_MIGRATE

APP = str(Path(__file__).resolve().parents[1] / "ui_app.py")
TYPED = {"cf_src_server": "SITE-PC\\SQLEXPRESS", "cf_src_database": "TPM", "cf_src_user": "reader",
         "cf_src_password": "s3cr}et", "cf_tgt_host": "10.0.0.5", "cf_tgt_port": "5433",
         "cf_tgt_database": "tpm_target", "cf_tgt_user": "loader", "cf_tgt_password": "pg-secret"}
REAL_SAVE_LAST = cf.save_last                              # the autouse fixture replaces it for the page tests
GOOD = {"source": (True, "SITE-PC / TPM"), "target": (True, "10.0.0.5:5433 / tpm_target"), "tracking": True, "ok": True}
FIELD_PW, DEV_PW = "field-pw", "dev-pw"
PASSWORD = {ROLE_FIELD: FIELD_PW, ROLE_DEV: DEV_PW}
SETTINGS = {"source": {"server": "S", "database": "D", "user": "u", "password": "p"},
            "target": {"host": "h", "port": 5433, "database": "tpm_target", "user": "t", "password": "q"}}


class FakeProcess:
    def poll(self):
        return None

    def terminate(self):
        pass


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No real config, .env or remembered file; both role passwords are set only here."""
    monkeypatch.setattr(connections, "_load_dotenv", lambda *a, **k: None)
    for name in ("MIGRATION_DEV_PASSWORD", "MIGRATION_FIELD_PASSWORD", connections.ENV_SETTINGS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MIGRATION_DEV_PASSWORD_SHA256", hashlib.sha256(DEV_PW.encode()).hexdigest())
    monkeypatch.setenv("MIGRATION_FIELD_PASSWORD_SHA256", hashlib.sha256(FIELD_PW.encode()).hexdigest())
    monkeypatch.setattr(cf, "default_values", lambda *a, **k: {
        "src_server": "", "src_database": "", "src_windows": False, "src_user": "", "src_password": "",
        "src_driver": "", "src_trust": True, "tgt_host": "", "tgt_port": "5432", "tgt_database": "",
        "tgt_user": "", "tgt_password": ""})
    monkeypatch.setattr(cf, "save_last", lambda values, *a, **k: None)
    monkeypatch.setattr(services, "latest_progress_path", lambda: None)       # never read the real logs folder
    st.cache_data.clear()                                                      # the page caches the table counts
    yield
    connections.use_runtime_settings(None)


# ---------------------------------------------------------------- helpers
def button(at, label):
    return next(b for b in at.button if b.label == label)


def login_app():
    return AppTest.from_file(APP, default_timeout=60).run()


def sign_in(at, role=ROLE_FIELD, password=None):
    if role:
        at.selectbox(key="login_role").select(role)
    at.text_input(key="login_password").set_value(PASSWORD.get(role, "") if password is None else password)
    button(at, "Sign in").click().run()
    return at


def fill(at, **overrides):
    for key, value in {**TYPED, **overrides}.items():
        at.text_input(key=key).set_value(value)
    at.run()


def connect(at, monkeypatch, result=GOOD):
    fill(at)
    monkeypatch.setattr(cf, "test_connection", lambda settings, values=None: result)
    button(at, "Test connection").click().run()
    return at


def main_app(monkeypatch, role=ROLE_FIELD, result=GOOD):
    """Through the real flow: sign in, then a passing connection test, which lands on the main screen."""
    return connect(sign_in(login_app(), role), monkeypatch, result)


def preset(role=ROLE_FIELD, page=None):
    """The main screen directly, for tests that are not about the flow."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["stage"] = "main"
    at.session_state["role"] = role
    at.session_state["conn_settings"] = SETTINGS
    at.session_state["conn_sig"] = "sig"
    if page:
        at.session_state["main_page"] = page
    return at.run()


def open_page(at, page):
    at.session_state["main_page"] = page
    return at.run()


# ---------------------------------------------------------------- screen 1: sign in
def test_the_first_screen_is_only_the_sign_in():
    at = login_app()
    assert not at.exception
    role = at.selectbox(key="login_role")
    assert role.options == ["Developer", "Field Engineer"] and role.value is None
    assert [b.label for b in at.button] == ["Sign in"]
    assert [t.key for t in at.text_input] == ["login_password"]               # no database form yet


def test_a_sign_in_without_a_role_is_refused():
    at = login_app()
    at.text_input(key="login_password").set_value("anything")
    button(at, "Sign in").click().run()
    assert any("Choose your role." in e.value for e in at.error)
    assert at.session_state["stage"] == "login"


def test_a_wrong_password_is_refused_and_stays_on_the_sign_in():
    at = sign_in(login_app(), ROLE_FIELD, "nope")
    assert any("Wrong password." in e.value for e in at.error)
    assert at.session_state["role"] is None and at.session_state["stage"] == "login"


def test_each_role_has_its_own_password():
    assert any("Wrong password." in e.value for e in sign_in(login_app(), ROLE_FIELD, DEV_PW).error)
    assert any("Wrong password." in e.value for e in sign_in(login_app(), ROLE_DEV, FIELD_PW).error)


def test_a_role_with_no_password_set_on_this_pc_cannot_sign_in(monkeypatch):
    monkeypatch.delenv("MIGRATION_FIELD_PASSWORD_SHA256")
    at = sign_in(login_app(), ROLE_FIELD, FIELD_PW)
    assert any("Field Engineer password is not set up on this PC" in e.value for e in at.error)
    assert sign_in(login_app(), ROLE_DEV).session_state["role"] == ROLE_DEV    # the other role is unaffected


def test_a_good_sign_in_opens_the_connect_screen_for_both_roles():
    for role in (ROLE_FIELD, ROLE_DEV):
        at = sign_in(login_app(), role)
        assert not at.exception
        assert at.session_state["role"] == role and at.session_state["stage"] == "connect"
        assert {"Test connection", "Log out"} <= {b.label for b in at.button}
        keys = {t.key for t in at.text_input}
        assert {"cf_src_server", "cf_tgt_host"} <= keys and "login_password" not in keys


# ---------------------------------------------------------------- screen 2: connect
def test_only_the_developer_sees_the_advanced_connection_options():
    assert any(e.label == "Advanced (developer)" for e in sign_in(login_app(), ROLE_DEV).expander)
    assert not any(e.label == "Advanced (developer)" for e in sign_in(login_app(), ROLE_FIELD).expander)


def test_an_empty_connection_form_is_refused_with_plain_messages():
    at = sign_in(login_app())
    button(at, "Test connection").click().run()
    text = " ".join(e.value for e in at.error)
    assert "SQL Server: server is empty" in text and "PostgreSQL: password is empty" in text
    assert at.session_state["conn_settings"] is None and at.session_state["stage"] == "connect"


def test_a_passing_test_goes_straight_to_the_main_screen_with_the_settings_that_were_typed(monkeypatch):
    at = main_app(monkeypatch)
    assert not at.exception and at.session_state["stage"] == "main"
    s = at.session_state["conn_settings"]
    assert s["source"]["server"] == "SITE-PC\\SQLEXPRESS" and s["source"]["password"] == "s3cr}et"
    assert s["target"]["port"] == 5433 and s["target"]["database"] == "tpm_target"
    assert not any(b.label == "Test connection" for b in at.button)           # the connect screen is gone


def test_a_failing_test_stays_on_the_connect_screen_names_the_side_and_never_shows_the_password(monkeypatch):
    bad = {"source": (False, "Login failed. Check the user name and password."),
           "target": (True, "10.0.0.5:5433 / tpm_target"), "tracking": True, "ok": False}
    at = connect(sign_in(login_app()), monkeypatch, bad)
    text = " ".join(e.value for e in at.error)
    assert "SQL Server failed" in text and "Check the user name and password" in text and "s3cr}et" not in text
    assert any("PostgreSQL" in s.value for s in at.success)                    # the side that worked says so
    assert at.session_state["stage"] == "connect" and at.session_state["conn_settings"] is None


def test_a_windows_login_needs_no_user_or_password():
    at = sign_in(login_app())
    at.checkbox(key="cf_src_windows").check().run()
    assert at.text_input(key="cf_src_user").disabled and at.text_input(key="cf_src_password").disabled


def test_change_connection_goes_back_to_the_connect_screen_and_keeps_the_role(monkeypatch):
    at = main_app(monkeypatch)
    button(at, "Change connection").click().run()
    assert at.session_state["stage"] == "connect" and at.session_state["role"] == ROLE_FIELD
    assert any(b.label == "Test connection" for b in at.button)


def test_log_out_forgets_the_role_and_the_database_passwords(monkeypatch):
    at = main_app(monkeypatch)
    button(at, "Log out").click().run()
    assert at.session_state["stage"] == "login" and at.session_state["role"] is None
    assert at.session_state["conn_settings"] is None and at.session_state["cf_src_password"] == ""
    assert [b.label for b in at.button] == ["Sign in"]


# ---------------------------------------------------------------- screen 3: main, Field Engineer
def test_the_field_main_screen_has_three_pages_and_no_developer_tools(monkeypatch):
    at = main_app(monkeypatch)
    assert at.radio(key="main_page").options == [PAGE_MIGRATE, PAGE_LIVE, PAGE_HELP]
    assert not [c for c in at.checkbox if c.key and c.key.startswith("sel_")]       # no table choice
    assert not [s for s in at.selectbox if s.key == "mapping_choice"]               # no mapping
    assert not any(b.label in ("Select all", "Masters only", "Add required tables") for b in at.button)


def test_the_header_names_the_role_and_the_databases(monkeypatch):
    at = main_app(monkeypatch)
    text = " ".join(m.value for m in at.markdown)
    assert "Field Engineer" in text and "tpm_target" in text
    assert {"Change connection", "Log out"} <= {b.label for b in at.button}


def test_the_field_screen_has_no_rehearsal_only_the_real_migration(monkeypatch):
    at = main_app(monkeypatch)
    assert not [r for r in at.radio if r.key == "mode"]                              # no mode choice
    assert any(b.label == "Start migration" for b in at.button)
    assert not any("ehearsal" in b.label for b in at.button)
    assert any("changes the database" in w.value for w in at.warning)                # the real-run warning is always there


def test_start_is_on_the_first_screen_and_waits_for_the_database_name(monkeypatch):
    monkeypatch.setattr(services, "fetch_status", lambda: ({}, None))              # pretend the tracking schema exists
    at = main_app(monkeypatch)
    assert at.radio(key="main_page").value == PAGE_MIGRATE and button(at, "Start migration").disabled
    assert any("Type the exact target database name" in c.value for c in at.caption)
    at.text_input(key="confirm_target").set_value("wrong_name").run()
    assert button(at, "Start migration").disabled
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    assert not button(at, "Start migration").disabled


def test_a_missing_tracking_schema_is_explained_and_blocks_the_run(monkeypatch):
    at = main_app(monkeypatch, result=dict(GOOD, tracking=False))
    assert any("no 'migration' schema" in w.value for w in at.warning)
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    assert button(at, "Start migration").disabled                      # offline: no tracking schema
    assert any("needs the migration tracking schema" in c.value for c in at.caption)


def test_start_launches_a_real_run_of_all_tables_hands_the_passwords_over_outside_the_command_and_opens_the_progress(
        monkeypatch, tmp_path):
    monkeypatch.setattr(services, "fetch_status", lambda: ({}, None))
    at = main_app(monkeypatch)
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    seen = {}

    def fake_launch(command, settings=None):
        seen.update(command=command, settings=settings)
        return FakeProcess(), tmp_path / "launch.txt"

    monkeypatch.setattr(services, "launch_run", fake_launch)
    button(at, "Start migration").click().run()
    assert not at.exception
    cmd = seen["command"]
    assert cmd[cmd.index("--tables") + 1] == "all" and cmd[cmd.index("--mode") + 1] == "real"
    assert cmd[cmd.index("--confirm-target") + 1] == "tpm_target"
    assert cmd[cmd.index("--max-windows") + 1] == "0"                    # every window
    assert "--days" not in cmd and "--no-resume" not in cmd              # the other window options stay at their defaults
    assert "s3cr}et" not in " ".join(cmd) and "pg-secret" not in " ".join(cmd)
    assert seen["settings"]["target"]["password"] == "pg-secret"
    assert at.session_state["run_options"]["mode"] == "real"
    assert at.radio(key="main_page").value == PAGE_LIVE                  # the engineer lands on the progress


def test_field_autodata_has_only_the_date_range_and_no_window_options(monkeypatch):
    at = main_app(monkeypatch)
    assert any(c.key == "limit_range" for c in at.checkbox)
    at.checkbox(key="limit_range").check().run()
    assert any(d.key == "from_day" for d in at.date_input)
    assert not any(n.key in ("days", "max_windows") for n in at.number_input)
    assert not any(c.key == "resume" for c in at.checkbox)
    assert not any(e.label.startswith("Window options") for e in at.expander)


def test_a_run_refused_by_the_run_lock_is_explained_in_plain_words(monkeypatch):
    from ui.pages import live
    from pipeline import run_lock
    text = "ERROR: another migration run is already using this target database (tpm-migration-run-lock). Wait for it to finish."
    monkeypatch.setattr(live, "current_run", lambda: (None, False, text))
    at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_LIVE)
    assert any("Another migration is already running on this target database" in w.value for w in at.warning)
    assert not any("stopped before it started" in e.value for e in at.error)
    assert live.ALREADY_RUNNING_TEXT in str(run_lock.RunInProgressError("another migration run is already using this target database"))
    monkeypatch.setattr(live, "current_run", lambda: (None, False, "Traceback: boom"))
    at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_LIVE)
    assert any("stopped before it started" in e.value for e in at.error)                  # any other early exit stays an error


def test_the_live_page_before_any_run(monkeypatch):
    at = open_page(main_app(monkeypatch), PAGE_LIVE)
    assert any("No run yet" in i.value for i in at.info)


# ---------------------------------------------------------------- screen 3: main, Developer
def test_the_developer_main_screen_has_five_pages_the_table_choice_and_window_options(monkeypatch):
    at = main_app(monkeypatch, ROLE_DEV)
    assert at.radio(key="main_page").options == [PAGE_MIGRATE, PAGE_LIVE, PAGE_MAPPING, PAGE_HISTORY, PAGE_HELP]
    assert len([c for c in at.checkbox if c.key and c.key.startswith("sel_")]) == len(load_mappings().tables)
    assert not any(r.key == "mode" for r in at.radio)                         # the rehearsal choice is off for now
    assert any(b.label == "Start migration" for b in at.button)
    assert not any(n.key == "days" for n in at.number_input)                  # autodata not selected yet
    at.checkbox(key="sel_autodata").check().run()
    assert any(n.key == "days" for n in at.number_input) and any(n.key == "max_windows_real" for n in at.number_input)


def test_the_schema_dropdown_only_shows_that_schemas_tables_and_keeps_what_is_ticked(monkeypatch):
    ms = load_mappings()
    at = main_app(monkeypatch, ROLE_DEV)
    schemas = {(m.raw.get("target") or {}).get("schema") for m in ms.tables.values()}
    box = at.selectbox(key="schema_view")
    assert box.options[0] == "All schemas (%d tables)" % len(ms.tables)
    assert len(box.options) == len(schemas) + 1                                # every schema, plus "All schemas"
    own = {n for n, m in ms.tables.items() if m.raw["target"]["schema"] == "focas_core"}
    at.checkbox(key="sel_customer_information").check().run()                 # ticked while everything is shown
    at.selectbox(key="schema_view").select("focas_core").run()
    shown = {c.key[4:] for c in at.checkbox if c.key and c.key.startswith("sel_")}
    assert shown == own                                                        # only that schema is listed
    assert not any(c.value for c in at.checkbox if c.key and c.key.startswith("sel_"))        # and nothing got ticked by choosing it
    at.button(key="select_all").click().run()                                  # "Select all in focas_core": the shown ones only
    assert {c.key[4:] for c in at.checkbox if c.key and c.key.startswith("sel_") and c.value} == own
    at.selectbox(key="schema_view").select("All schemas").run()
    ticked = {c.key[4:] for c in at.checkbox if c.key and c.key.startswith("sel_") and c.value}
    assert ticked == own | {"customer_information"}                            # the hidden choice came back


def test_the_developer_can_open_mapping_and_history(monkeypatch):
    at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_MAPPING)
    assert not at.exception and any(s.key == "mapping_choice" for s in at.selectbox)
    at = open_page(at, PAGE_HISTORY)
    assert not at.exception and any("Past runs" in s.value for s in at.subheader)


def test_the_run_environment_carries_the_settings_only_when_given():
    settings = {"source": {"server": "s", "database": "d"}, "target": {"host": "h", "database": "t"}}
    env = services.run_environment(settings)
    assert json.loads(env[connections.ENV_SETTINGS]) == settings
    os.environ[connections.ENV_SETTINGS] = "stale"
    try:
        assert connections.ENV_SETTINGS not in services.run_environment(None)
    finally:
        del os.environ[connections.ENV_SETTINGS]



# ---------------------------------------------------------------- the connection helpers
VALUES = {"src_server": "S", "src_database": "D", "src_windows": False, "src_user": "u", "src_password": "p}w",
          "src_driver": "ODBC Driver 17 for SQL Server", "src_trust": True,
          "tgt_host": "h", "tgt_port": "5432", "tgt_database": "t", "tgt_user": "tu", "tgt_password": "tp"}


def test_validate_and_build():
    assert cf.validate(VALUES) == []
    assert "PostgreSQL: port must be a number between 1 and 65535." in cf.validate(dict(VALUES, tgt_port="70000"))
    assert "SQL Server: user is empty." in cf.validate(dict(VALUES, src_user=" "))
    s = cf.build_settings(VALUES)
    assert s["source"]["password"] == "p}w" and s["target"]["port"] == 5432
    assert s["source"]["trust_server_certificate"] == "yes"


def test_a_windows_login_needs_no_user_or_password_and_builds_a_trusted_connection():
    v = dict(VALUES, src_windows=True, src_user="", src_password="")
    assert cf.validate(v) == []
    settings = cf.build_settings(v)
    assert settings["source"]["user"] is None and settings["source"]["password"] is None
    connections.use_runtime_settings(settings)
    assert connections.load_settings()["source"]["user"] is None


def test_runtime_settings_win_over_the_yaml_and_the_environment_hands_them_to_the_run(monkeypatch):
    typed = cf.build_settings(VALUES)
    connections.use_runtime_settings(typed)
    loaded = connections.load_settings()
    assert loaded["source"]["server"] == "S" and loaded["target"]["database"] == "t"
    connections.use_runtime_settings(None)
    monkeypatch.setenv(connections.ENV_SETTINGS, json.dumps(typed))
    assert connections.load_settings()["target"]["password"] == "tp"            # what the started process sees
    monkeypatch.setenv(connections.ENV_SETTINGS, "{not json")
    with pytest.raises(ValueError):
        connections.runtime_settings()
    monkeypatch.setenv(connections.ENV_SETTINGS, json.dumps({"source": {}}))
    with pytest.raises(ValueError):
        connections.runtime_settings()


def test_connection_info_describes_typed_settings_without_secrets():
    connections.use_runtime_settings(cf.build_settings(VALUES))
    info = services.connection_info()
    assert info["target_database"] == "t" and "S / D" == info["source"]
    assert "tp" not in str(info) and "p}w" not in str(info)


def test_only_non_secret_fields_are_remembered(tmp_path):
    path = tmp_path / "last.json"
    REAL_SAVE_LAST(VALUES, path)
    text = path.read_text()
    assert "p}w" not in text and "tgt_password" not in text and "src_password" not in text
    assert "tp" not in json.loads(text).values()
    assert cf.load_last(path)["tgt_host"] == "h"
    path.write_text(json.dumps({"src_password": "x", "evil": 1, "tgt_host": "h2"}))
    assert cf.load_last(path) == {"tgt_host": "h2"}                  # a hand-edited file cannot inject a password


def test_scrub_and_friendly_error_never_show_a_password():
    msg = cf.friendly_error(RuntimeError("Login failed for user 'u' with p}w"), VALUES)
    assert "p}w" not in msg and "Check the user name and password" in msg
    assert "ODBC" in cf.friendly_error(RuntimeError("[IM002] Data source name not found"), VALUES)


def test_the_test_restores_the_settings_that_were_in_force(monkeypatch):
    before = {"source": {"server": "before"}, "target": {"host": "before"}}
    connections.use_runtime_settings(before)
    bad = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom p}w"))     # noqa: E731
    monkeypatch.setattr(connections, "source_connection", bad)
    monkeypatch.setattr(connections, "target_connection", bad)
    result = cf.test_connection(cf.build_settings(VALUES), VALUES)
    assert result["ok"] is False and "p}w" not in result["source"][1] + result["target"][1]
    assert connections.current_override() is before


def test_role_passwords_hash_plain_and_none(monkeypatch):
    assert roles.is_configured(ROLE_DEV) and roles.is_configured(ROLE_FIELD)
    assert roles.check_password(ROLE_DEV, DEV_PW) and not roles.check_password(ROLE_DEV, FIELD_PW)
    assert roles.check_password(ROLE_FIELD, FIELD_PW) and not roles.check_password(ROLE_FIELD, "")
    assert not roles.check_password("Somebody Else", DEV_PW) and not roles.is_configured("Somebody Else")
    monkeypatch.delenv("MIGRATION_DEV_PASSWORD_SHA256")
    assert not roles.is_configured(ROLE_DEV) and not roles.check_password(ROLE_DEV, DEV_PW)
    monkeypatch.setenv("MIGRATION_DEV_PASSWORD", "plain")
    assert roles.check_password(ROLE_DEV, "plain") and not roles.check_password(ROLE_DEV, "other")


def test_the_env_line_holds_the_hash_never_the_password():
    line = roles.env_line(ROLE_FIELD, "s3cret")
    assert line.startswith("MIGRATION_FIELD_PASSWORD_SHA256=") and "s3cret" not in line
    assert roles._matches("s3cret", line.split("=", 1)[1])


# ---------------------------------------------------------------- the result check on the page
def finished_progress(tmp_path, monkeypatch, tables, status):
    snap = {"run_id": "abcdef12-0000-0000-0000-000000000000", "mode": "real", "status": status, "phase": "done",
            "pid": None, "started_ts": 1_000_000_000.0, "updated_ts": 1_000_000_060.0, "finished_ts": 1_000_000_060.0,
            "tables": tables}
    path = tmp_path / "progress.json"
    path.write_text(json.dumps(snap), encoding="utf-8")
    monkeypatch.setattr(services, "latest_progress_path", lambda: path)
    return snap


def t(name, status="completed", total=10, read=10, loaded=10, held=0):
    return {"name": name, "status": status, "rows_total": total, "rows_read": read, "rows_loaded": loaded,
            "rows_excepted": held, "stage": None, "windows_done": 0, "windows_total": 0, "error": None,
            "started_ts": None, "finished_ts": None}


def test_a_finished_clean_run_shows_the_100_percent_verdict(monkeypatch, tmp_path):
    finished_progress(tmp_path, monkeypatch, [t("a"), t("b")], "completed")
    at = preset(page=PAGE_LIVE)
    assert any("Result check" in m.value for m in at.markdown)
    assert any("Rehearsal passed" in s.value or "100% migrated" in s.value for s in at.success)
    assert not any("What to do now" in m.value for m in at.markdown)             # nothing to send


def test_an_incomplete_run_shows_the_tables_and_offers_the_support_package(monkeypatch, tmp_path):
    finished_progress(tmp_path, monkeypatch, [t("a"), t("b", "completed_with_exceptions", 10, 10, 7, 3)],
                      "completed_with_exceptions")
    at = preset(page=PAGE_LIVE)
    assert any("Not 100%" in w.value for w in at.warning)
    frames = [d.value for d in at.dataframe]
    assert any("Problem" in f.columns and "3 row(s) held back" in f["Problem"].tolist() for f in frames)
    assert any("What to do now" in m.value and "support package" in m.value for m in at.markdown)
    assert not at.get("download_button")                                         # built only when asked
    button(at, "Download the support package (.zip)").click().run()
    assert not at.exception, at.exception
    labels = [d.label for d in at.get("download_button")]
    assert len(labels) == 1 and labels[0].startswith("⬇ Save migration_support_abcdef12_")


def test_a_failed_run_is_shown_as_an_error_with_the_package(monkeypatch, tmp_path):
    finished_progress(tmp_path, monkeypatch, [t("a"), t("b", "failed", 10, 3, 0)], "failed")
    at = preset(page=PAGE_LIVE)
    assert any("The run failed at b" in e.value for e in at.error)
    assert any(b.label == "Download the support package (.zip)" for b in at.button)


# ---------------------------------------------------------------- continue where the last real run stopped
from pipeline.mapping_config import load_mappings            # noqa: E402

NAMES = list(load_mappings().load_order)


def earlier_status(done=(), held=(), failed=()):
    """What migration.table_status holds after an earlier run: done tables, some with rows held back, some failed."""
    rows = {}
    for n in done:
        rows[n] = {"table_name": n, "status": "completed", "rows_read": 10, "rows_loaded": 10, "rows_excepted": 0}
    for n in held:
        rows[n] = {"table_name": n, "status": "completed_with_exceptions", "rows_read": 10, "rows_loaded": 7,
                   "rows_excepted": 3}
    for n in failed:
        rows[n] = {"table_name": n, "status": "failed", "rows_read": 4, "rows_loaded": 0, "rows_excepted": 0}
    return rows


def start_run(at, monkeypatch, tmp_path):
    seen = {}

    def fake_launch(command, settings=None):
        seen["command"] = command
        return FakeProcess(), tmp_path / "launch.txt"

    monkeypatch.setattr(services, "launch_run", fake_launch)
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    button(at, "Start migration").click().run()
    assert not at.exception, at.exception
    return seen["command"], at.session_state["run_options"]


def tables_in(command):
    return command[command.index("--tables") + 1].split(",")


def test_a_second_click_skips_what_an_earlier_run_completed_and_runs_only_the_rest(monkeypatch, tmp_path):
    """The field engineer's retry: masters and autodata were migrated, the aggregation failed."""
    done, rest = NAMES[:-4], NAMES[-4:]
    monkeypatch.setattr(services, "fetch_status", lambda: (earlier_status(done=done, failed=rest[:1]), None))
    at = main_app(monkeypatch)
    assert any(f"{len(done)} of {len(NAMES)} tables need nothing and will be skipped" in i.value for i in at.info)
    assert any(f"{len(rest)} table(s) will run now" in i.value for i in at.info)
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert tables_in(command) == rest                                        # dependency order, nothing finished is repeated
    assert not set(tables_in(command)) & set(done)                           # a master is never loaded twice
    assert options["continue"] is True and set(options["skipped"]) == set(done)


def test_when_nothing_is_known_about_earlier_runs_all_tables_run(monkeypatch, tmp_path):
    monkeypatch.setattr(services, "fetch_status", lambda: ({}, None))       # a first run
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert tables_in(command) == ["all"] and options["skipped"] == {}


def test_when_everything_is_migrated_there_is_nothing_to_run(monkeypatch):
    monkeypatch.setattr(services, "fetch_status", lambda: (earlier_status(done=NAMES), None))
    at = main_app(monkeypatch)
    assert any("Everything is already migrated. There is nothing to run." in s.value for s in at.success)
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    assert button(at, "Start migration").disabled
    assert any("Everything is already migrated: nothing to run." in c.value for c in at.caption)


def test_tables_with_rows_held_back_count_as_done_and_are_carried_into_the_result_check(monkeypatch, tmp_path):
    held = [NAMES[-2]]
    done = NAMES[:-3]
    monkeypatch.setattr(services, "fetch_status", lambda: (earlier_status(done=done, held=held), None))
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert not set(tables_in(command)) & set(held)                           # not retried by the field screen
    assert options["skipped"][held[0]]["rows_excepted"] == 3                 # but remembered, so it is never called 100%


def test_the_date_range_is_offered_when_only_history_tables_are_left(monkeypatch):
    windowed = [n for n in NAMES if "batching" in load_mappings().tables[n].raw]
    done = [n for n in NAMES if n not in windowed]                           # every plain table is done
    monkeypatch.setattr(services, "fetch_status", lambda: (earlier_status(done=done), None))
    at = main_app(monkeypatch)
    assert any(c.key == "limit_range" for c in at.checkbox)
    help_text = at.checkbox(key="limit_range").help                           # names every table the range applies to
    assert all(n in help_text for n in windowed)


# ---------------------------------------------------------------- decided from the rows really there, not the history
WINDOWED = {n for n in NAMES if "batching" in load_mappings().tables[n].raw}


def counts_for(present=(), source=10, empty_source=()):
    """What counting the data tables of both databases returns: `present` tables hold rows in the target."""
    return {n: {"source": 0 if n in empty_source else source, "target": 10 if n in present else 0} for n in NAMES}


def with_counts(monkeypatch, counts, status):
    monkeypatch.setattr(services, "fetch_status", lambda: (status, None))
    monkeypatch.setattr(services, "fetch_row_counts", lambda ms, names, side="both", **kw: (counts, None))


def test_the_plan_is_decided_from_the_rows_in_both_databases():
    done = earlier_status(done=["a", "b", "c", "d", "e"])
    counts = {"a": {"source": 5, "target": 5},      # in the target, history done        -> skip
              "b": {"source": 5, "target": 0},      # history done but target cleared    -> migrate
              "c": {"source": 0, "target": 0},      # nothing to migrate                 -> skip
              "d": {"source": 5, "target": 3},      # windowed, history failed           -> continue
              "e": {"source": 5, "target": 3},      # plain, rows but history not done   -> a developer
              "f": {"source": 5, "target": 3}}      # windowed, rows but NO history      -> a developer
    history = {k: v for k, v in done.items() if k in ("a", "b", "c")}
    history["d"] = {"table_name": "d", "status": "failed"}
    plan = services.plan_tables(list("abcdef"), history, counts, windowed={"d", "f"})
    assert {n: p["action"] for n, p in plan.items()} == {
        "a": services.SKIP, "b": services.MIGRATE, "c": services.SKIP, "d": services.CONTINUE,
        "e": services.ATTENTION, "f": services.ATTENTION}
    assert "cleared" in plan["b"]["reason"] and "empty" in plan["c"]["reason"]


def test_without_counts_the_history_alone_decides():
    plan = services.plan_tables(["a", "b"], earlier_status(done=["a"]), None, set())
    assert plan["a"]["action"] == services.SKIP and plan["b"]["action"] == services.MIGRATE


def test_a_cleared_target_means_everything_runs_again_even_though_the_history_says_completed(monkeypatch, tmp_path):
    """The reported case: tpm_migration was emptied, migration.table_status still says every table completed."""
    with_counts(monkeypatch, counts_for(present=()), earlier_status(done=NAMES))
    at = main_app(monkeypatch)
    assert not any("Everything is already migrated" in s.value for s in at.success)
    assert any(f"{len(NAMES)} table(s) are marked as migrated in the history but are empty in the target" in w.value
               for w in at.warning)
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert tables_in(command) == ["all"] and options["skipped"] == {}


def test_only_the_tables_missing_from_the_target_run_when_part_of_it_is_still_there(monkeypatch, tmp_path):
    kept = NAMES[:10]
    with_counts(monkeypatch, counts_for(present=kept), earlier_status(done=NAMES))
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert tables_in(command) == NAMES[10:] and set(options["skipped"]) == set(kept)


def test_a_table_whose_source_is_empty_is_skipped(monkeypatch, tmp_path):
    empty = NAMES[-1]
    with_counts(monkeypatch, counts_for(present=(), empty_source=[empty]), {})
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert empty not in tables_in(command) and set(options["skipped"]) == {empty}


def test_the_screen_shows_the_rows_of_both_databases_table_by_table(monkeypatch):
    with_counts(monkeypatch, counts_for(present=NAMES[:3]), earlier_status(done=NAMES[:3]))
    at = main_app(monkeypatch)
    assert any(e.label.startswith("Check of both databases") for e in at.expander)
    frames = [d.value for d in at.dataframe]
    check = next(f for f in frames if "Source rows" in f.columns)
    assert len(check) == len(NAMES) and {"Target rows", "Next run", "Why"} <= set(check.columns)
    assert any(b.label == "Check again" for b in at.button)


def test_rows_in_the_target_without_a_run_to_continue_from_need_a_developer_and_block_the_start(monkeypatch):
    plain = next(n for n in NAMES if n not in WINDOWED)
    with_counts(monkeypatch, counts_for(present=[plain]), {})               # rows there, no history at all
    at = main_app(monkeypatch)
    assert any(plain in e.value and "no completed run" in e.value for e in at.error)
    at.text_input(key="confirm_target").set_value("tpm_target").run()
    assert button(at, "Start migration").disabled
    assert any("need a developer first" in c.value for c in at.caption)


def test_a_partly_loaded_large_table_continues_from_its_history(monkeypatch, tmp_path):
    big = "autodata"
    status = earlier_status(done=[n for n in NAMES if n != big], failed=[big])
    with_counts(monkeypatch, counts_for(present=NAMES), status)               # autodata has rows, history: failed
    command, options = start_run(main_app(monkeypatch), monkeypatch, tmp_path)
    assert tables_in(command) == [big] and big not in options["skipped"]


def test_when_the_tables_cannot_be_counted_the_history_is_used_as_before(monkeypatch):
    monkeypatch.setattr(services, "fetch_status", lambda: (earlier_status(done=NAMES), None))
    monkeypatch.setattr(services, "fetch_row_counts", lambda ms, names, side="both", **kw: (None, "Cannot check the tables (X)."))
    at = main_app(monkeypatch)
    assert any("Everything is already migrated. There is nothing to run." in s.value for s in at.success)
    assert any("Using the migration history instead" in c.value for c in at.caption)


def test_offline_mode_does_not_look_at_the_databases():
    assert services.fetch_row_counts(load_mappings(), NAMES) == (None, "offline mode: the database is not used")


def test_the_role_is_remembered_but_never_the_password(tmp_path):
    f = tmp_path / "last_role.json"
    assert roles.remembered_role(f) is None
    roles.remember_role(ROLE_FIELD, f)
    assert roles.remembered_role(f) == ROLE_FIELD and "password" not in f.read_text().lower()
    roles.remember_role("Somebody Else", f)                          # an unknown role is ignored
    assert roles.remembered_role(f) == ROLE_FIELD
    f.write_text("not json")
    assert roles.remembered_role(f) is None

def _running_snapshot(tmp_path, status_override=None):
    from pipeline.progress import ProgressReporter
    reporter = ProgressReporter(tmp_path / "progress_20260101_000000.json")
    reporter.start_run("run-1", "real", ["autodata"])
    reporter.table_started("autodata")
    snap = dict(reporter.state)
    if status_override:
        snap["status"] = status_override
    return reporter, snap


def test_the_stop_button_shows_for_a_run_this_browser_did_not_start_and_writes_the_stop_request(monkeypatch, tmp_path):
    from ui.pages import live
    reporter, snap = _running_snapshot(tmp_path)
    monkeypatch.setattr(live, "current_run", lambda: (snap, True, None))      # no "proc" in this session: started elsewhere
    monkeypatch.setattr(live, "watched_path", lambda: reporter.path)
    at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_LIVE)
    assert "proc" not in at.session_state
    labels = [b.label for b in at.button]
    assert "Stop after the current window" in labels and "Stop immediately" in labels
    assert next(b for b in at.button if b.label == "Stop immediately").disabled          # needs the confirmation tick
    assert not reporter.stop_requested()
    button(at, "Stop after the current window").click().run()
    assert reporter.stop_requested()                                                      # the run will see this file
    assert any("Stop requested" in i.value for i in at.info)
    at.run()                                                                              # the next refresh
    assert "Stop after the current window" not in [b.label for b in at.button]            # asked once: no second button


def test_a_stop_request_made_earlier_shows_again_after_a_reload_and_there_is_no_stop_button_for_a_finished_or_starting_run(monkeypatch, tmp_path):
    from ui.pages import live
    from pipeline.progress import request_stop
    reporter, snap = _running_snapshot(tmp_path)
    request_stop(reporter.path)
    monkeypatch.setattr(live, "current_run", lambda: (snap, True, None))
    monkeypatch.setattr(live, "watched_path", lambda: reporter.path)
    at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_LIVE)
    assert any("Stop requested" in i.value for i in at.info)
    for status, active in (("starting", True), ("completed", False)):
        _, other = _running_snapshot(tmp_path, status)
        monkeypatch.setattr(live, "current_run", lambda other=other, active=active: (other, active, None))
        at = open_page(main_app(monkeypatch, ROLE_DEV), PAGE_LIVE)
        assert not any("Stop" in b.label for b in at.button)


def test_stop_immediately_ends_a_run_this_page_did_not_start_by_its_process_id(monkeypatch, tmp_path):
    import os
    import signal
    _, snap = _running_snapshot(tmp_path)
    snap["pid"] = 424242
    killed = []
    monkeypatch.setattr(services, "pid_is_running", lambda pid: True)
    monkeypatch.setattr(services, "mark_running_as_stopped", lambda: None)
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))
    stopped, message = services.stop_run_now(snap, None)
    assert stopped and killed == [(424242, signal.SIGTERM)] and "rolled back" in message
    killed.clear()
    monkeypatch.setattr(services, "pid_is_running", lambda pid: False)                   # already gone: kill nothing
    assert services.stop_run_now(snap, None)[0] is False and killed == []
    monkeypatch.setattr(services, "pid_is_running", lambda pid: True)
    own = dict(snap, pid=os.getpid())
    assert services.stop_run_now(own, None)[0] is False and killed == []                 # never this page's own process


def test_the_page_runs_the_preflight_checks_on_request_and_shows_each_finding(monkeypatch):
    from pipeline import preflight as pf
    report = pf.Report()
    report.add(pf.Check("Memory of this PC", pf.WARN, "600 MB free"), pf.Check("Target tables", pf.FAIL, "2 do not exist"),
               pf.Check("Python", pf.OK, "3.13"))
    seen = []
    monkeypatch.setattr(services, "run_preflight", lambda ms, names, mode="real": seen.append(list(names)) or (report, None))
    at = main_app(monkeypatch, ROLE_DEV)
    assert not any("Memory of this PC" in m.value for m in at.markdown)                 # nothing runs until it is asked for
    button(at, "Run the checks").click().run()
    texts = [m.value for m in at.markdown]
    assert any("⚠️ **Memory of this PC:** 600 MB free" in t for t in texts)
    assert any("❌ **Target tables:** 2 do not exist" in t for t in texts) and any("✅ **Python:**" in t for t in texts)
    assert any("must be fixed" in e.value for e in at.error)                            # the verdict
    assert seen and len(seen[0]) > 1


def test_the_preflight_panel_shows_why_the_checks_could_not_start(monkeypatch):
    monkeypatch.setattr(services, "run_preflight", lambda ms, names, mode="real": (None, "Cannot run the checks (OSError)."))
    at = main_app(monkeypatch, ROLE_DEV)
    button(at, "Run the checks").click().run()
    assert any("Cannot run the checks (OSError)." in e.value for e in at.error)


# ---------------------------------------------------------------- the Help page
def test_the_help_page_is_there_for_both_roles_and_the_developer_gets_more_sections(monkeypatch):
    from ui.pages import PAGE_HELP, help as help_page
    field_titles = [t for t, _ in help_page.sections(False)]
    dev_titles = [t for t, _ in help_page.sections(True)]
    assert dev_titles[:len(field_titles)] == field_titles and len(dev_titles) == len(field_titles) + 3
    assert not any(t.startswith("Developer") for t in field_titles) and all(t.startswith("Developer") for t in dev_titles[len(field_titles):])
    for role in (ROLE_FIELD, ROLE_DEV):
        at = open_page(main_app(monkeypatch, role), PAGE_HELP)
        assert not at.exception
        assert [e.label for e in at.expander][:len(field_titles)] == field_titles
        text = " ".join(m.value for m in at.markdown)
        assert "Stop after the current window" in text and "support package" in text and "exact name of the target database" in text


def test_the_help_text_matches_the_tool():
    from ui.pages import help as help_page
    import main
    text = " ".join(body for _, body in help_page.sections(True))
    example = open(".env.example", encoding="utf-8").read()                       # every setting the help names is documented there
    for name in ("MIGRATION_BATCH_SIZE", "MIGRATION_PROFILE", "MIGRATION_RETRY_ATTEMPTS", "MIGRATION_MAX_HELD_BACK_PERCENT",
                 "MIGRATION_COUNT_WORKERS", "MIGRATION_SOURCE_QUERY_TIMEOUT_S", "MIGRATION_LOCK_TIMEOUT_S"):
        assert name in text and name in example
    assert f"6 pre-flight failed" in text and main.EXIT_PREFLIGHT_FAILED == 6 and main.EXIT_STOPPED == 5


def test_new_hashes_are_salted_scrypt_and_old_sha256_values_still_work(monkeypatch):
    first, second = roles.hash_password("same-password-1"), roles.hash_password("same-password-1")
    assert first != second and first.startswith("scrypt$")                      # a random salt: equal passwords differ
    assert roles._matches("same-password-1", first) and not roles._matches("other-password", first)
    assert not roles._matches("x", "scrypt$broken")                              # a damaged value never signs anyone in
    monkeypatch.setenv("MIGRATION_DEV_PASSWORD_SHA256", first)
    assert roles.check_password(ROLE_DEV, "same-password-1") and not roles.check_password(ROLE_DEV, "nope")
    monkeypatch.setenv("MIGRATION_DEV_PASSWORD_SHA256", hashlib.sha256(b"legacy-pass-1").hexdigest())
    assert roles.check_password(ROLE_DEV, "legacy-pass-1")                       # the old format still opens the page


def test_too_many_wrong_passwords_lock_sign_in_for_the_whole_page_not_one_tab():
    roles.reset_failures()
    try:
        for i in range(roles.MAX_FAILURES - 1):
            roles.register_failure(now=1000.0 + i)
        assert roles.retry_after(now=1010.0) == 0
        roles.register_failure(now=1010.0)
        assert 0 < roles.retry_after(now=1011.0) <= 30
        assert roles.retry_after(now=1100.0) == 0                                # the wait is over
        assert roles.retry_after(now=1010.0 + roles.WINDOW_S + 1) == 0           # old failures are forgotten
    finally:
        roles.reset_failures()


def test_settings_are_per_thread_and_a_provider_serves_each_session():
    import threading
    mine = {"source": {"server": "mine"}, "target": {"host": "mine"}}
    seen = {}
    connections.use_runtime_provider(lambda: mine if threading.current_thread().name == "A" else None)
    try:
        def look():
            seen[threading.current_thread().name] = connections.runtime_settings()
        threads = [threading.Thread(target=look, name=n) for n in ("A", "B")]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert seen["A"] == mine and seen["B"] is None                           # B never sees A's databases
        connections.use_runtime_settings({"source": {"server": "x"}, "target": {"host": "x"}})
        t = threading.Thread(target=look, name="A"); t.start(); t.join()
        assert seen["A"] == mine                                                 # a thread override does not leak across threads
    finally:
        connections.use_runtime_provider(None)
        connections.use_runtime_settings(None)


def test_a_server_or_database_name_cannot_add_odbc_attributes():
    for key in ("src_server", "src_database"):
        assert any("must not contain" in p for p in cf.validate(dict(VALUES, **{key: "S;Encrypt=no"})))
    assert not any("must not contain" in p for p in cf.validate(VALUES))
