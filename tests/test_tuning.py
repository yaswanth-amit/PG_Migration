"""The default chunk size follows the machine (pipeline/tuning.py); anything the user sets wins."""
import pytest

import main
from pipeline import tuning


@pytest.mark.parametrize("free_mb, rows", [(512, 5_000), (1500, 10_000), (3000, 25_000), (4096, 50_000), (16000, 50_000)])
def test_the_chunk_gets_smaller_when_little_memory_is_free(free_mb, rows):
    assert tuning.recommend("auto", (16000, free_mb)).batch_size == rows


def test_profiles_fix_the_size_whatever_the_memory():
    assert tuning.recommend("low", (32000, 30000)).batch_size == 10_000
    assert tuning.recommend("standard", (2000, 300)).batch_size == 50_000


def test_unreadable_memory_gives_the_standard_chunk_and_says_so():
    t = tuning.recommend("auto", (None, None))
    assert t.batch_size == 50_000 and "could not be read" in t.reason


def test_a_bad_profile_is_refused(monkeypatch):
    monkeypatch.setenv("MIGRATION_PROFILE", "turbo")
    with pytest.raises(ValueError, match="MIGRATION_PROFILE"):
        tuning.profile_from_env()


def test_this_pcs_memory_can_be_read_or_is_reported_unknown():
    total, free = tuning.read_memory()
    assert (total is None and free is None) or (0 < free <= total)


def test_no_batch_size_given_follows_the_free_memory_and_a_given_one_always_wins(monkeypatch):
    monkeypatch.delenv("MIGRATION_BATCH_SIZE", raising=False)
    monkeypatch.delenv("MIGRATION_PROFILE", raising=False)
    monkeypatch.setattr(main, "_load_dotenv", lambda: None)                  # never read this PC's own .env in a test
    monkeypatch.setattr(tuning, "read_memory", lambda: (8000, 1500))
    assert main.batch_size_from_env() == 10_000
    monkeypatch.setenv("MIGRATION_BATCH_SIZE", "80000")
    assert main.batch_size_from_env() == 80_000                               # the user's value, whatever the memory
    monkeypatch.setenv("MIGRATION_BATCH_SIZE", "12")
    with pytest.raises(ValueError, match="between"):
        main.batch_size_from_env()
