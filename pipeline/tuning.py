"""Settings that depend on the machine the tool runs on. A customer PC may be old, with little free memory, so the rows read
and loaded per chunk follow the free memory instead of one fixed number. Anything set by the user (MIGRATION_BATCH_SIZE,
--batch-size) always wins; this only chooses the default.

The memory steps below are rules of thumb, not measurements: a chunk of 50,000 rows is a few hundred MB while it is read, converted
and loaded, so a PC with less than about 4 GB free gets smaller chunks. A smaller chunk costs a little speed (more round trips)
and nothing else: the result is the same."""
import os
import sys
from dataclasses import dataclass

DEFAULT_BATCH_SIZE = 50_000
LOW_PROFILE_BATCH_SIZE = 10_000
PROFILES = ("auto", "low", "standard")

# free memory (MB) below which the chunk is this many rows, checked from the smallest limit up
BATCH_BY_FREE_MB = ((1024, 5_000), (2048, 10_000), (4096, 25_000))


@dataclass(frozen=True)
class Tuning:
    profile : str                       # what was asked for: auto, low or standard
    batch_size : int
    total_mb : int | None               # None: memory could not be read
    free_mb : int | None
    reason : str                        # one line for the log and the pre-flight report


def read_memory() -> tuple[int | None, int | None]:
    """(total, free) memory of this PC in MB, or (None, None) when it cannot be read."""
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("free", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                            ("page_free", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                            ("virtual_free", ctypes.c_ulonglong), ("extended_free", ctypes.c_ulonglong)]
            status = Status()
            status.length = ctypes.sizeof(Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None, None
            return int(status.total // 2**20), int(status.free // 2**20)
        values = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                key, _, rest = line.partition(":")
                values[key] = int(rest.split()[0])
        return values["MemTotal"] // 1024, values.get("MemAvailable", values["MemFree"]) // 1024
    except Exception:                                      # noqa: BLE001 - tuning is a nicety, never a reason to stop
        return None, None


def profile_from_env() -> str:
    """MIGRATION_PROFILE: auto (default), low (small chunks, for an old PC) or standard (the fixed default)."""
    value = (os.environ.get("MIGRATION_PROFILE") or "auto").strip().lower()
    if value not in PROFILES:
        raise ValueError(f"MIGRATION_PROFILE must be one of {', '.join(PROFILES)}, not '{value}'")
    return value


def recommend(profile : str = "auto" , memory : tuple[int | None, int | None] | None = None) -> Tuning:
    """The default chunk size for this machine. memory=(total_mb, free_mb) is for tests; None reads this PC."""
    total, free = memory if memory is not None else read_memory()
    if profile == "standard":
        return Tuning(profile, DEFAULT_BATCH_SIZE, total, free, "profile 'standard': the fixed default")
    if profile == "low":
        return Tuning(profile, LOW_PROFILE_BATCH_SIZE, total, free, "profile 'low': small chunks")
    if free is None:
        return Tuning(profile, DEFAULT_BATCH_SIZE, total, free, "memory could not be read: the fixed default")
    for limit, rows in BATCH_BY_FREE_MB:
        if free < limit:
            return Tuning(profile, rows, total, free, f"only {free:,} MB of memory is free: smaller chunks")
    return Tuning(profile, DEFAULT_BATCH_SIZE, total, free, f"{free:,} MB of memory is free: the standard chunk")
