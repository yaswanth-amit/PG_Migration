"""Everything that depends on shift hours (shift_details): shift_time rule, dedupe_prefer in_shift, and cutting a batch per shift
(target.split_by_shift)."""
import polars as pl

from pipeline.mapping_config import ColumnRule
from pipeline.lookups import LookupUse
from pipeline.transform_types import T, TransformContext


def _shift_seconds(ctx : TransformContext , ret : str) -> dict[str, int]:
    """shift name -> seconds since midnight of the shift_details time column `ret` (from_time or to_time)."""
    frame = ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_name",), ret=ret))
    return {n: v.hour * 3600 + v.minute * 60 + v.second
            for n, v in zip(frame["shift_name"], frame[ret]) if v is not None}


def _seconds_of_day(frame : pl.DataFrame , key : str , ret : str) -> dict[int, int]:
    """shift id -> seconds since midnight of the shift_details time column `ret`."""
    return {int(k): v.hour * 3600 + v.minute * 60 + v.second
            for k, v in zip(frame[key], frame[ret]) if k is not None and v is not None}


def _prefer_in_shift(work : pl.DataFrame , spec : dict , ctx : TransformContext) -> pl.DataFrame:
    """target.dedupe_prefer.in_shift: when several rows have the same key, the row that is kept is the one whose shift
    contains the time. The same event can be stored under two shifts (a shift boundary was changed later); the shift
    whose hours (shift_details: from_day / from_time to to_day / to_time, counted from the date) contain the time is the
    right one. Rows are only sorted: the stable sort puts the rows inside their shift first, the duplicate check that
    follows keeps the first row of a key, and the order of all other rows is unchanged."""
    if ctx.lookups is None:
        raise ValueError("target.dedupe_prefer needs lookups for shift_details.")
    shift_col, date_col, time_col = T + spec["shift"], T + spec["date"], T + spec["time"]
    if not all(c in work.columns for c in (shift_col, date_col, time_col)):
        return work

    def frame(ret : str) -> pl.DataFrame:
        return ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_id",), ret=ret))

    shift = pl.col(shift_col).cast(pl.Int64)
    base = pl.col(date_col).cast(pl.Datetime("us")).dt.truncate("1d")

    def at(ret_day : str , ret_time : str) -> pl.Expr:
        days = {int(k): int(v) for k, v in zip(frame(ret_day)["shift_id"], frame(ret_day)[ret_day]) if v is not None}
        seconds = _seconds_of_day(frame(ret_time), "shift_id", ret_time)
        return (base
                + pl.duration(days=shift.replace_strict(days, default=0, return_dtype=pl.Int64))
                + pl.duration(seconds=shift.replace_strict(seconds, default=None, return_dtype=pl.Int64)))

    when = pl.col(time_col)
    inside = ((when >= at("from_day", "from_time")) & (when < at("to_day", "to_time"))).fill_null(False)
    return (work.with_columns(inside.alias("__in_shift"))
                .sort("__in_shift", descending=True, maintain_order=True)
                .drop("__in_shift"))


def split_by_shift(df : pl.DataFrame , spec : dict , ctx : TransformContext) -> pl.DataFrame:
    """target.split_by_shift: a batch (start - end) that runs over a shift boundary is cut into one part per shift, as the
    live aggregation does (etl.load_focas_agg_shiftwise cuts every batch at the start and end of the shift).
    The shifts and their hours come from shift_details (from_day / from_time to to_day / to_time, counted from the
    logical date); the shift stored in the row is not used, the cut decides it. Each part gets the logical date and the
    shift name of its shift, its own start and end, and (when named in the spec) its length in seconds and the
    shift's start and end. A row that overlaps no shift (or has no start / end, or start >= end) is passed on unchanged,
    so it is still loaded or listed as an exception. Source column names in the spec: date, shift, start, end,
    optional duration, shift_start, shift_end."""
    if ctx.lookups is None:
        raise ValueError("target.split_by_shift needs lookups for shift_details.")
    cols = {k: spec[k] for k in ("date", "shift", "start", "end")}
    if not all(c in df.columns for c in cols.values()):
        return df

    def days(ret : str) -> dict[str, int]:
        frame = ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_name",), ret=ret))
        return {n: int(v) for n, v in zip(frame["shift_name"], frame[ret]) if v is not None}

    from_sec, to_sec, from_day, to_day = _shift_seconds(ctx, "from_time"), _shift_seconds(ctx, "to_time"), days("from_day"), days("to_day")
    rows = [(n, from_day.get(n, 0) * 86400 + from_sec[n], to_day.get(n, 0) * 86400 + to_sec[n]) for n in from_sec if n in to_sec]
    if not rows or df.height == 0:
        return df
    shifts = pl.DataFrame(rows, schema={"__sname": pl.String, "__from": pl.Int64, "__to": pl.Int64}, orient="row")

    us = pl.Datetime("us")
    start, end = pl.col(cols["start"]).cast(us), pl.col(cols["end"]).cast(us)
    numbered = df.with_row_index("__row")
    cuttable = numbered.filter(start.is_not_null() & end.is_not_null() & (start < end))
    if cuttable.height == 0:
        return df
    day0 = start.dt.truncate("1d")
    parts = (cuttable
             .with_columns(day0.alias("__d0"), (end.dt.truncate("1d") - day0).dt.total_days().alias("__n"))
             .with_columns(pl.int_ranges(-1, pl.col("__n") + 1).alias("__k"))      # the day before the start counts: a shift may begin on it
             .explode("__k")
             .with_columns((pl.col("__d0") + pl.duration(days=pl.col("__k"))).alias("__day"))
             .join(shifts, how="cross")
             .with_columns((pl.col("__day") + pl.duration(seconds=pl.col("__from"))).alias("__s"),
                           (pl.col("__day") + pl.duration(seconds=pl.col("__to"))).alias("__e"))
             .with_columns(pl.max_horizontal(start, pl.col("__s")).alias("__ps"),
                           pl.min_horizontal(end, pl.col("__e")).alias("__pe"))
             .filter(pl.col("__ps") < pl.col("__pe")))
    if parts.height == 0:
        return df

    schema = numbered.schema

    def put(name : str , expr : pl.Expr) -> pl.Expr:
        return expr.cast(schema[name]).alias(name)

    changes = [put(cols["date"], pl.col("__day")), put(cols["shift"], pl.col("__sname")),
               put(cols["start"], pl.col("__ps")), put(cols["end"], pl.col("__pe"))]
    if spec.get("duration") in schema:
        changes.append(put(spec["duration"], (pl.col("__pe") - pl.col("__ps")).dt.total_seconds()))
    if spec.get("shift_start") in schema:
        changes.append(put(spec["shift_start"], pl.col("__s")))
    if spec.get("shift_end") in schema:
        changes.append(put(spec["shift_end"], pl.col("__e")))
    parts = parts.with_columns(changes).select(numbered.columns)

    rest = numbered.filter(~pl.col("__row").is_in(parts["__row"].unique().implode()))
    return (pl.concat([rest, parts])
              .sort(["__row", cols["start"]], maintain_order=True)
              .drop("__row"))


def _rule_shift_time(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    """The source value when it has one, else the shift's start (part: start) or end (part: end) on the date.
    Old rows have no ShiftStart / ShiftEnd; shift_details holds the shift's time of day, and to_day = 1 when the shift
    ends on the next day (the third shift, 22:00 - 06:00). Same rule as the live aggregation: date + shift time."""
    if ctx.lookups is None:
        raise ValueError(f"Rule 'shift_time' ('{col.dst}') needs lookups for shift_details.")
    part = col.params["part"]
    if part not in ("start", "end"):
        raise ValueError(f"Column '{col.dst}': shift_time part must be 'start' or 'end', not '{part}'.")
    shift = pl.col(col.params["shift"])
    base = pl.col(col.params["date"]).cast(pl.Datetime("us")).dt.truncate("1d")
    if part == "start":
        starts = ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_name",), ret="from_day"))
        start_day_map = {n: int(v) for n, v in zip(starts["shift_name"], starts["from_day"]) if v is not None}
        derived = (base
                   + pl.duration(days=shift.replace_strict(start_day_map, default=0, return_dtype=pl.Int64))
                   + pl.duration(seconds=shift.replace_strict(_shift_seconds(ctx, "from_time"),
                                                              default=None, return_dtype=pl.Int64)))
    else:
        days = ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_name",), ret="to_day"))
        day_map = {n: int(v) for n, v in zip(days["shift_name"], days["to_day"]) if v is not None}
        derived = (base
                   + pl.duration(days=shift.replace_strict(day_map, default=0, return_dtype=pl.Int64))
                   + pl.duration(seconds=shift.replace_strict(_shift_seconds(ctx, "to_time"),
                                                              default=None, return_dtype=pl.Int64)))
    return pl.coalesce([pl.col(col.src), derived])

