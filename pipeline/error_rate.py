"""Stop a table when too many of its rows are held back (exceptions), so a wrong mapping or a wrong source does not run
for hours and fill the exceptions report. Off unless MIGRATION_MAX_HELD_BACK_PERCENT is set: some tables legitimately hold back a lot."""
import os

MIN_ROWS = 1_000          # below this many rows read the share means little (one bad row of ten is 10%)


class HeldBackTooHighError(RuntimeError):
    """More rows were held back than the limit allows. The windows finished so far stay."""


def limit_from_env() -> float | None:
    """MIGRATION_MAX_HELD_BACK_PERCENT (1 to 100); empty or 0 = off."""
    text = (os.environ.get("MIGRATION_MAX_HELD_BACK_PERCENT") or "").strip()
    if not text or text == "0":
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"MIGRATION_MAX_HELD_BACK_PERCENT must be a number, not '{text}'") from None
    if not 1 <= value <= 100:
        raise ValueError(f"MIGRATION_MAX_HELD_BACK_PERCENT must be between 1 and 100 (0 = off), not {value:g}")
    return value


def check(table : str , rows_read : int , rows_excepted : int , limit_percent : float | None , min_rows : int | None = None) -> None:
    """Raise HeldBackTooHighError when the share of held-back rows is above the limit (and enough rows were read to judge)."""
    if not limit_percent or rows_read < (MIN_ROWS if min_rows is None else min_rows):
        return
    share = 100.0 * rows_excepted / rows_read
    if share > limit_percent:
        raise HeldBackTooHighError(
            f"{table}: {rows_excepted:,} of {rows_read:,} rows ({share:.1f}%) were held back, above the limit of "
            f"{limit_percent:g}% (MIGRATION_MAX_HELD_BACK_PERCENT). The windows finished so far stay. Check the exceptions "
            f"report and the mapping, then run again.")
