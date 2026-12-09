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
