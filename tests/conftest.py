"""pytest: make the project folder importable (main.py, ui_app.py and the pipeline package)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


import pytest


@pytest.fixture(autouse=True)
def _no_real_role_file(tmp_path, monkeypatch):
    """The sign-in remembers the last role in a file: tests must never read or write the real one."""
    from access import roles
    monkeypatch.setattr(roles, "LAST_ROLE_FILE", tmp_path / "last_role.json")
    monkeypatch.setattr(roles, "remembered_role", lambda path=tmp_path / "last_role.json", _f=roles.remembered_role: _f(path))
    monkeypatch.setattr(roles, "remember_role", lambda role, path=tmp_path / "last_role.json", _f=roles.remember_role: _f(role, path))


# ----------------------------------------------------------------------------- a throwaway PostgreSQL for the tests that must run real SQL
@pytest.fixture(scope="session")
def scratch_pg(tmp_path_factory):
    """A brand-new PostgreSQL server in a temporary folder, on a free local port, trust login for 127.0.0.1 only. It is
    deleted at the end and touches no real database. The test is skipped when PostgreSQL's programs are not installed
    (set PG_BIN to their folder, or have initdb on the PATH)."""
    import os, shutil, socket, subprocess
    bin_dir = os.environ.get("PG_BIN") or (str(Path(shutil.which("initdb")).parent) if shutil.which("initdb") else None)
    if not bin_dir:
        for guess in sorted(Path("C:/Program Files/PostgreSQL").glob("*/bin"), reverse=True):
            bin_dir = str(guess)
            break
    if not bin_dir or not (Path(bin_dir) / ("initdb.exe" if os.name == "nt" else "initdb")).exists():
        pytest.skip("PostgreSQL programs (initdb) not found: set PG_BIN")
    data = tmp_path_factory.mktemp("pgdata")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    run = lambda *a: subprocess.run([str(Path(bin_dir) / a[0]), *a[1:]], check=True, capture_output=True, text=True)
    run("initdb", "-D", str(data), "-U", "scratch", "-A", "trust", "-E", "UTF8")
    # the server must not inherit our pipes (on Windows pg_ctl would then never return): its output goes to a file
    subprocess.run([str(Path(bin_dir) / "pg_ctl"), "-D", str(data), "-o", f"-p {port} -c listen_addresses=127.0.0.1 -c fsync=off",
                    "-l", str(data / "log.txt"), "-w", "start"], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    try:
        yield {"host": "127.0.0.1", "port": port, "user": "scratch", "dbname": "postgres"}
    finally:
        subprocess.run([str(Path(bin_dir) / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


@pytest.fixture()
def pg(scratch_pg):
    """A connection to a fresh empty database of the scratch server (autocommit off, like the pipeline)."""
    import uuid, psycopg
    name = "t_" + uuid.uuid4().hex[:10]
    with psycopg.connect(**scratch_pg, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    conn = psycopg.connect(**{**scratch_pg, "dbname": name})
    try:
        yield conn
    finally:
        conn.close()
        with psycopg.connect(**scratch_pg, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
