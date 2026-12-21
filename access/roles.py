"""The two roles of the page and their passwords: Developer and Field Engineer.

Passwords are NOT in the code. Each role has one, set in the environment or in .env (never commit .env):

    MIGRATION_DEV_PASSWORD_SHA256     hash of the Developer password (preferred)
    MIGRATION_FIELD_PASSWORD_SHA256   hash of the Field Engineer password (preferred)
    MIGRATION_DEV_PASSWORD / MIGRATION_FIELD_PASSWORD     the password itself (if you must)

The variable names keep "SHA256" so existing .env files work. New hashes are salted scrypt, written as
scrypt$N$r$p$salt$hash (hex). An old value (64 hex characters, plain SHA-256) is still accepted; set the password
again (start_migration.bat passwords) to move it to scrypt.

A role whose password is not set cannot sign in on that PC: there is no default password. Make the lines for
.env with:   python -m access.make_hash

This is a gate against wrong clicks and against using the wrong screen on a shared site PC. It is not a security
boundary against someone with access to the PC: that person can already edit files or start main.py.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

from pipeline import connections

ROLE_DEV = "Developer"
ROLE_FIELD = "Field Engineer"
ROLES = (ROLE_DEV, ROLE_FIELD)

_ENV = {
    ROLE_DEV: ("MIGRATION_DEV_PASSWORD_SHA256", "MIGRATION_DEV_PASSWORD"),
    ROLE_FIELD: ("MIGRATION_FIELD_PASSWORD_SHA256", "MIGRATION_FIELD_PASSWORD"),
}


_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def hash_password(password : str) -> str:
    """Salted scrypt hash of a password: scrypt$N$r$p$salt$hash (hex)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def _matches(candidate : str , stored : str) -> bool:
    """Compare a candidate with a stored hash: scrypt$... or the old plain hex SHA-256. Constant-time."""
    if stored.startswith("scrypt$"):
        try:
            _, n, r, p, salt, expected = stored.split("$")
            digest = hashlib.scrypt(candidate.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                                    dklen=len(expected) // 2)
        except (ValueError, MemoryError):
            return False
        return hmac.compare_digest(digest.hex(), expected.lower())
    return hmac.compare_digest(hashlib.sha256(candidate.encode("utf-8")).hexdigest(), stored.lower())


# ----------------------------------------------------------------------------- guessing limit
# The page serves every browser session from one process, so the count of wrong passwords is kept here (not per
# session): opening a new tab does not reset it. After MAX_FAILURES wrong passwords within WINDOW_S, sign-in is
# refused for a wait that doubles with each further failure (30 s ... 5 min).
MAX_FAILURES, WINDOW_S = 5, 600
_failures : list[float] = []
_lock = threading.Lock()


def retry_after(now : float | None = None) -> int:
    """Seconds to wait before another sign-in is tried (0 = allowed now)."""
    now = time.time() if now is None else now
    with _lock:
        recent = [t for t in _failures if now - t < WINDOW_S]
        _failures[:] = recent
        if len(recent) < MAX_FAILURES:
            return 0
        wait = min(300, 30 * 2 ** (len(recent) - MAX_FAILURES))
        return max(0, int(recent[-1] + wait - now) + 1)


def register_failure(now : float | None = None) -> None:
    with _lock:
        _failures.append(time.time() if now is None else now)


def reset_failures() -> None:
    with _lock:
        _failures.clear()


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
    digest = (os.environ.get(hash_name) or "").strip()
    plain = os.environ.get(plain_name) or ""
    if digest:
        return _matches(candidate, digest)
    if plain:
        return hmac.compare_digest(candidate.encode("utf-8"), plain.encode("utf-8"))
    return False


def env_line(role : str , password : str) -> str:
    """The line to put in .env for this role (the hash, never the password)."""
    return f"{_ENV[role][0]}={hash_password(password)}"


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
