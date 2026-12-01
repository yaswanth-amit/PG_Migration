"""The two roles of the page and their passwords: Developer and Field Engineer.

Passwords are NOT in the code. Each role has one, set in the environment or in .env (never commit .env):

    MIGRATION_DEV_PASSWORD_SHA256     hex SHA-256 of the Developer password (preferred)
    MIGRATION_FIELD_PASSWORD_SHA256   hex SHA-256 of the Field Engineer password (preferred)
    MIGRATION_DEV_PASSWORD / MIGRATION_FIELD_PASSWORD     the password itself (if you must)

A role whose password is not set cannot sign in on that PC: there is no default password. Make the lines for
.env with:   python -m access.make_hash

This is a gate against wrong clicks and against using the wrong screen on a shared site PC. It is not a security
boundary against someone with access to the PC: that person can already edit files or start main.py.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path

from pipeline import connections

ROLE_DEV = "Developer"
ROLE_FIELD = "Field Engineer"
ROLES = (ROLE_DEV, ROLE_FIELD)

_ENV = {
    ROLE_DEV: ("MIGRATION_DEV_PASSWORD_SHA256", "MIGRATION_DEV_PASSWORD"),
    ROLE_FIELD: ("MIGRATION_FIELD_PASSWORD_SHA256", "MIGRATION_FIELD_PASSWORD"),
}


def _load() -> None:
    connections._load_dotenv()                          # fills os.environ from .env without overriding it


def is_configured(role : str) -> bool:
    """Is a password set for this role on this PC?"""
    if role not in _ENV:
        return False
    _load()
    return any(os.environ.get(name) for name in _ENV[role])


def check_password(role : str , candidate : str) -> bool:
    """True when the candidate is this role's password. Constant-time compare. False for an unknown role, an
    empty candidate, or a role with no password set."""
    if role not in _ENV or not candidate:
        return False
    _load()
    hash_name, plain_name = _ENV[role]
    digest = (os.environ.get(hash_name) or "").strip().lower()
    plain = os.environ.get(plain_name) or ""
    if digest:
        return hmac.compare_digest(hashlib.sha256(candidate.encode("utf-8")).hexdigest(), digest)
    if plain:
        return hmac.compare_digest(candidate.encode("utf-8"), plain.encode("utf-8"))
    return False


def env_line(role : str , password : str) -> str:
    """The line to put in .env for this role (the hash, never the password)."""
    return f"{_ENV[role][0]}={hashlib.sha256(password.encode('utf-8')).hexdigest()}"


# ----------------------------------------------------------------------------- the role used last time
# Only the NAME of the role is remembered (it is not a secret), so the sign-in after a browser refresh needs just
# the password. The password is never stored.
LAST_ROLE_FILE = Path(__file__).resolve().parent.parent / "config" / "last_role.json"


def remembered_role(path : Path = LAST_ROLE_FILE) -> str | None:
    try:
        role = json.loads(path.read_text(encoding="utf-8")).get("role")
    except (OSError, ValueError, AttributeError):
        return None
    return role if role in ROLES else None


def remember_role(role : str , path : Path = LAST_ROLE_FILE) -> None:
    """Best effort: a read-only folder must not break the sign-in."""
    if role not in ROLES:
        return
    try:
        path.write_text(json.dumps({"role": role}), encoding="utf-8")
    except OSError:
        pass
