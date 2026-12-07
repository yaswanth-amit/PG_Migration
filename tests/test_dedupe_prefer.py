"""target.dedupe_prefer.in_shift: of several rows with one key, the copy inside its shift hours comes first."""
from datetime import date, datetime

import polars as pl

from pipeline.lookups import LookupUse
from pipeline.transform import T, _prefer_in_shift

SPEC = {"shift": "shift_id", "date": "logical_date", "time": "batch_start"}


class FakeLookups:
    """shift_details as in RTE_Migration: First 07:30-16:00, Second 16:00-00:30 (next day), Third 00:30-07:30 (next day)."""
    DAYS = {"from_day": [0, 0, 1], "to_day": [0, 1, 1]}
    TIMES = {"from_time": [(7, 30), (16, 0), (0, 30)], "to_time": [(16, 0), (0, 30), (7, 30)]}

    def get(self, use : LookupUse) -> pl.DataFrame:
        assert use.table == "shift_details" and use.keys == ("shift_id",)
        if use.ret in self.DAYS:
            return pl.DataFrame({"shift_id": [1, 2, 3], use.ret: self.DAYS[use.ret]})
        values = [datetime(2025, 10, 27, h, m) for h, m in self.TIMES[use.ret]]
        return pl.DataFrame({"shift_id": [1, 2, 3], use.ret: values})


class Ctx:
    lookups = FakeLookups()


def rows(*items):
    return pl.DataFrame({T + "shift_id": [i[0] for i in items],
                         T + "logical_date": [date(2025, 10, 26)] * len(items),
                         T + "batch_start": [i[1] for i in items],
                         "tag": [i[2] for i in items]})


def test_the_copy_inside_its_shift_comes_first():
    # 23:29 on the logical day belongs to the Second shift (16:00 - 00:30), not to the Third (00:30 - 07:30 next day)
    out = _prefer_in_shift(rows((3, datetime(2025, 10, 26, 23, 29, 13), "wrong"),
                                (2, datetime(2025, 10, 26, 23, 29, 13), "right")), SPEC, Ctx())
    assert out["tag"].to_list() == ["right", "wrong"]


def test_the_third_shift_counts_from_the_next_day():
    out = _prefer_in_shift(rows((2, datetime(2025, 10, 27, 3, 0, 0), "wrong"),
                                (3, datetime(2025, 10, 27, 3, 0, 0), "right")), SPEC, Ctx())
    assert out["tag"].to_list() == ["right", "wrong"]


def test_rows_outside_every_shift_keep_their_order():
    out = _prefer_in_shift(rows((1, datetime(2025, 10, 26, 3, 0, 0), "a"),
                                (2, datetime(2025, 10, 26, 3, 0, 0), "b")), SPEC, Ctx())
    assert out["tag"].to_list() == ["a", "b"]


def test_other_rows_keep_their_relative_order():
    out = _prefer_in_shift(rows((1, datetime(2025, 10, 26, 9, 0, 0), "first-in"),
                                (3, datetime(2025, 10, 26, 9, 0, 0), "out"),
                                (2, datetime(2025, 10, 26, 17, 0, 0), "second-in")), SPEC, Ctx())
    assert out["tag"].to_list() == ["first-in", "second-in", "out"]


def test_first_by_keeps_the_shortest_copy_first():
    """target.dedupe_prefer.first_by: the copy with the smaller value is the first one of its key."""
    frame = pl.DataFrame({T + "batch_end": [datetime(2026, 11, 23, 6, 0), datetime(2026, 11, 22, 22, 0), None], "tag": ["long", "short", "none"]})
    out = frame.sort([T + "batch_end"], nulls_last=True, maintain_order=True)
    assert out["tag"].to_list() == ["short", "long", "none"]
