"""Offline tests for main.py (argument handling and the safety checks). No database is touched.
Run with:  python test_main.py     (or: pytest test_main.py)
"""
from pipeline.mapping_config import load_mappings
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # the project folder

import contextlib
import io
from datetime import datetime, time
from unittest import mock

from pipeline import connections
import main
from main import EXIT_BAD_REQUEST, EXIT_OK


def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main.main(argv)
    return code, out.getvalue()


def parse(argv):
    return main.build_parser().parse_args(argv)


# ---------------------------------------------------------------- parsing
def test_tables_all_means_every_table_and_a_list_is_split():
    assert main.parse_tables("all") is None and main.parse_tables(None) is None
    assert main.parse_tables(" a , b ,") == ["a", "b"]


def test_dates_are_parsed_and_bad_dates_are_refused():
    assert main.parse_day("2026-11-03") == datetime(2026, 11, 3)
    try:
        main.parse_day("03/11/2026")
    except Exception as e:                       # argparse.ArgumentTypeError
        assert "not a date" in str(e)
    else:
        raise AssertionError("a bad date must be refused")


def test_rehearsal_defaults_to_two_windows_and_real_to_all():
    assert main.options_from_args(parse(["run"])).max_windows == 2
    assert main.options_from_args(parse(["run", "--mode", "real"])).max_windows is None
    assert main.options_from_args(parse(["run", "--max-windows", "0"])).max_windows is None
    assert main.options_from_args(parse(["run", "--max-windows", "5"])).max_windows == 5


def test_the_to_date_includes_the_whole_day():
    o = main.options_from_args(parse(["run", "--from", "2026-11-03", "--to", "2026-11-18"]))
    assert o.start == datetime(2026, 11, 3) and o.end == datetime.combine(datetime(2026, 11, 18).date(), time.max)


def test_bad_option_values_are_refused():
    for argv in (["run", "--days", "0"], ["run", "--from", "2026-11-18", "--to", "2026-11-03"]):
        try:
            main.options_from_args(parse(argv))
        except ValueError:
            continue
        raise AssertionError(f"{argv} must be refused")


def test_the_default_mode_is_a_rehearsal_and_resume_is_on():
    o = main.options_from_args(parse(["run"]))
    assert o.mode == "rehearsal" and o.resume is True and o.tables is None


# ---------------------------------------------------------------- list and plan (no database)
def test_list_shows_every_table_in_load_order():
    code, text = run_cli(["list"])
    assert code == EXIT_OK
    lines = [l for l in text.splitlines()[1:] if l.strip()]
    assert len(lines) == len(load_mappings().tables) and any(l.split()[1] == "shift_rework_details" for l in lines)
    assert any("component_operation_pricing" in l and "machine_information" in l for l in lines)


def test_plan_refuses_cop_without_its_parents_and_accepts_it_when_they_are_migrated():
    code, text = run_cli(["plan", "--tables", "component_operation_pricing"])
    assert code == EXIT_BAD_REQUEST and "machine_information" in text and "component_information" in text

    code, text = run_cli(["plan", "--tables", "component_operation_pricing",
                          "--migrated", "machine_information,component_information"])
    assert code == EXIT_OK and "component_operation_pricing" in text


def test_plan_all_lists_every_table_in_order():
    code, text = run_cli(["plan"])
    assert code == EXIT_OK and len(text.strip().splitlines()) == len(load_mappings().tables)
    assert text.index("customer_information") < text.index("component_information") < text.index("autodata")


# ---------------------------------------------------------------- safety of `run`
def settings():
    return {"source": {"database": "TPM_PGSQL"}, "target": {"database": "tpm_target"}}


def test_a_real_run_without_the_target_name_is_refused_before_any_connection():
    with mock.patch.object(connections, "load_settings", settings), \
         mock.patch.object(connections, "source_connection", side_effect=AssertionError("must not connect")), \
         mock.patch.object(connections, "target_connection", side_effect=AssertionError("must not connect")):
        code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real"])
    assert code == EXIT_BAD_REQUEST and "--confirm-target tpm_target" in text


def test_a_real_run_with_the_wrong_target_name_is_refused():
    with mock.patch.object(connections, "load_settings", settings), \
         mock.patch.object(connections, "source_connection", side_effect=AssertionError("must not connect")):
        code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real",
                              "--confirm-target", "something_else"])
    assert code == EXIT_BAD_REQUEST


def test_a_real_run_cannot_switch_tracking_off():
    code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real", "--no-tracking"])
    assert code == EXIT_BAD_REQUEST and "must be tracked" in text


def test_a_bad_option_gives_exit_2_not_a_traceback():
    code, text = run_cli(["run", "--days", "0"])
    assert code == EXIT_BAD_REQUEST and "ERROR" in text


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except Exception as e:                    # noqa: BLE001 - a test runner reports every kind of failure
            failed += 1
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)


# ---------------------------------------------------------------- the pre-flight gate of `run`
def _patched_run(report, run_called):
    """Everything `run` opens is replaced: dummy connections, no run lock, a ready-made pre-flight report."""
    from pipeline import preflight, run_lock, runner, tracking

    @contextlib.contextmanager
    def conn(*a, **k):
        yield mock.MagicMock()

    @contextlib.contextmanager
    def no_lock():
        yield

    def fake_run(*a, **k):
        run_called.append(True)
        return runner.RunResult(run_id="R", mode=a[1].mode, status="completed")
    stack = contextlib.ExitStack()
    for target, value in ((connections, {"load_settings": lambda: {"source": {"database": "S", "driver": "d"}, "target": {"database": "tpm_target"}},
                                         "source_connection": conn, "target_connection": conn}),
                          (run_lock, {"run_lock": no_lock}), (preflight, {"run_preflight": lambda *a, **k: report}),
                          (main, {"run_migration": fake_run}), (tracking, {"Tracker": lambda c: mock.MagicMock()})):
        for name, replacement in value.items():
            stack.enter_context(mock.patch.object(target, name, replacement))
    return stack


def _report(level):
    from pipeline import preflight
    r = preflight.Report()
    r.add(preflight.Check("Target tables", level, "3 do not exist"))
    return r


def test_a_real_run_is_refused_when_a_preflight_check_fails():
    called = []
    with _patched_run(_report("fail"), called):
        code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real", "--confirm-target", "tpm_target"])
    assert code == main.EXIT_PREFLIGHT_FAILED and not called
    assert "[ FAIL ] Target tables: 3 do not exist" in text and "python main.py preflight" in text


def test_a_warning_does_not_stop_a_real_run_but_is_printed():
    called = []
    with _patched_run(_report("warn"), called):
        code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real", "--confirm-target", "tpm_target"])
    assert code == EXIT_OK and called and "[ WARN ] Target tables" in text


def test_a_rehearsal_prints_the_failure_but_still_runs():
    called = []
    with _patched_run(_report("fail"), called):
        code, text = run_cli(["run", "--tables", "customer_information"])
    assert called and "[ FAIL ]" in text


def test_skip_preflight_runs_without_the_checks():
    called = []
    with _patched_run(_report("fail"), called):
        code, text = run_cli(["run", "--tables", "customer_information", "--mode", "real", "--confirm-target", "tpm_target",
                              "--skip-preflight"])
    assert code == EXIT_OK and called and "[ FAIL ]" not in text


def test_the_preflight_command_prints_every_check_and_the_exit_code_follows_the_result():
    from pipeline import preflight
    for level, code_expected in (("ok", EXIT_OK), ("fail", main.EXIT_PREFLIGHT_FAILED)):
        with mock.patch.object(preflight, "run_preflight_standalone", lambda ms, names, mode: _report(level)):
            code, text = run_cli(["preflight", "--tables", "customer_information"])
        assert code == code_expected and "Target tables" in text and ("Ready" in text or "must be fixed" in text)
    code, text = run_cli(["preflight", "--tables", "no_such_table"])
    assert code == EXIT_BAD_REQUEST and "no_such_table" in text
