"""Constants and the offline switch shared by every services module."""
import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent.parent      # the project folder
DONE_STATUSES = ("completed", "completed_with_exceptions")
NOT_IN_SOURCE = "not_in_source"        # the source database has no such table: nothing to migrate, not a failure
FINISHED = DONE_STATUSES + (NOT_IN_SOURCE, "failed", "blocked")


def is_offline() -> bool:
    """PG_MIGRATION_UI_OFFLINE=1 (tests and demos): never touch a database. Read at call time on purpose."""
    return os.getenv("PG_MIGRATION_UI_OFFLINE") == "1"
