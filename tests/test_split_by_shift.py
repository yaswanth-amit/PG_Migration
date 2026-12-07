"""target.split_by_shift: a batch that crosses shift boundaries is cut into one part per shift."""
from datetime import date, datetime, time

import polars as pl

from pipeline.lookups import LookupUse
from pipeline.transform import split_by_shift

SPEC = {"date": "Date", "shift": "Shift", "start": "BatchStart", "end": "BatchEnd", "duration": "Stoppagetime",
        "shift_start": "ShiftStart", "shift_end": "ShiftEnd"}


class FakeLookups:
    """Shift-A 06:00-14:00, Shift-B 14:00-22:00, Shift-C 22:00-06:00 (next day)."""
    NAMES = ["Shift-A", "Shift-B", "Shift-C"]
    VALUES = {"from_day": [0, 0, 0], "to_day": [0, 0, 1],
              "from_time": [time(6), time(14), time(22)], "to_time": [time(14), time(22), time(6)]}

    def get(self, use : LookupUse) -> pl.DataFrame:
        assert use.table == "shift_details" and use.keys == ("shift_name",)
        return pl.DataFrame({"shift_name": self.NAMES, use.ret: self.VALUES[use.ret]})


class Ctx:
    lookups = FakeLookups()


def frame(start, end, shift="Shift-B", day=date(2026, 11, 22)):
    return pl.DataFrame({"Date": [datetime(day.year, day.month, day.day)], "Shift": [shift], "MachineID": ["M1"],
                         "BatchStart": [start], "BatchEnd": [end], "Stoppagetime": [int((end - start).total_seconds())],
                         "ShiftStart": [None], "ShiftEnd": [None]},
                        schema_overrides={"ShiftStart": pl.Datetime("us"), "ShiftEnd": pl.Datetime("us")})


def test_a_batch_over_three_shifts_gives_three_parts():
    out = split_by_shift(frame(datetime(2026, 11, 22, 5, 30), datetime(2026, 11, 22, 20, 30)), SPEC, Ctx())
    assert out.height == 3
    assert out["Shift"].to_list() == ["Shift-C", "Shift-A", "Shift-B"]
    assert [d.day for d in out["Date"].to_list()] == [21, 22, 22]            # 05:30 - 06:00 is the third shift of the day before
    assert out["BatchStart"].to_list() == [datetime(2026, 11, 22, 5, 30), datetime(2026, 11, 22, 6, 0), datetime(2026, 11, 22, 14, 0)]
    assert out["BatchEnd"].to_list() == [datetime(2026, 11, 22, 6, 0), datetime(2026, 11, 22, 14, 0), datetime(2026, 11, 22, 20, 30)]
    assert out["Stoppagetime"].to_list() == [1800, 28800, 23400]
    assert out["ShiftStart"].to_list() == [datetime(2026, 11, 21, 22, 0), datetime(2026, 11, 22, 6, 0), datetime(2026, 11, 22, 14, 0)]
    assert out["ShiftEnd"].to_list() == [datetime(2026, 11, 22, 6, 0), datetime(2026, 11, 22, 14, 0), datetime(2026, 11, 22, 22, 0)]


def test_a_batch_inside_one_shift_stays_one_row_with_its_shift():
    out = split_by_shift(frame(datetime(2026, 11, 22, 15, 0), datetime(2026, 11, 22, 16, 0), shift="Shift-A"), SPEC, Ctx())
    assert out.height == 1
    assert out["Shift"].to_list() == ["Shift-B"]                            # the cut decides the shift, not the stored name
    assert out["Stoppagetime"].to_list() == [3600]


def test_the_third_shift_runs_into_the_next_day():
    out = split_by_shift(frame(datetime(2026, 11, 22, 21, 0), datetime(2026, 11, 23, 7, 0), shift="Shift-C"), SPEC, Ctx())
    assert out["Shift"].to_list() == ["Shift-B", "Shift-C", "Shift-A"]
    assert [d.day for d in out["Date"].to_list()] == [22, 22, 23]
    assert out["BatchEnd"].to_list()[1] == datetime(2026, 11, 23, 6, 0)


def test_a_row_without_end_or_with_start_after_end_is_passed_on_unchanged():
    bad = frame(datetime(2026, 11, 22, 10, 0), datetime(2026, 11, 22, 9, 0))
    assert split_by_shift(bad, SPEC, Ctx()).equals(bad)


def test_two_stored_copies_of_one_batch_give_identical_parts():
    a = frame(datetime(2026, 11, 22, 10, 3, 43), datetime(2026, 11, 22, 22, 0), shift="Shift-A")
    b = frame(datetime(2026, 11, 22, 10, 3, 43), datetime(2026, 11, 23, 6, 0), shift="Shift-B", day=date(2026, 11, 23))
    out = split_by_shift(pl.concat([a, b]), SPEC, Ctx())
    first = out.filter(pl.col("BatchStart") == datetime(2026, 11, 22, 10, 3, 43))
    assert first.height == 2 and first.select(pl.exclude("MachineID")).unique().height == 1   # same part twice: the second is a duplicate_key
