from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import polars as pl

from pipeline.mapping_config import TableMapping, ColumnRule
from pipeline.target_schema import TargetColumn, polars_dtype, DEFAULT_LITERAL, DEFAULT_NOW
from pipeline.lookups import LookupUse
from pipeline.down_aggregate import DOWN_ONLY

# While a batch is being built, every target column lives under this prefix. That keeps target
# names from clashing with source names (for example the target 'status' and the source 'status').
T = "__t__"
MISS_SUFFIX = "__miss"        # temporary flag column of a lookup with on_miss: drop


@dataclass
class TransformContext:
    load_time : datetime                              # one timestamp for the whole run
    target_schema : dict[str, TargetColumn]           # from target_schema.read_target_schema
    lookups : Any = None                              # a LookupCache (anything with .get(LookupUse))
    references : dict[str, pl.DataFrame] = field(default_factory=dict)   # for example PredefinedDownCodeInfo
    lookup_misses : dict[str, int] = field(default_factory=dict)         # "table.column" -> rows with no match
    unique_keys : list[list[str]] = field(default_factory=list)          # unique keys read from the target table
    default_filled : frozenset = frozenset()          # columns left out of the mapping (the source lacks them): the target
                                                      # fills the same constant default in every row, so they cannot tell rows apart


@dataclass
class TransformResult:
    rows : pl.DataFrame            # rows that can be loaded, columns in target order
    exceptions : pl.DataFrame      # rows that cannot be loaded: reason, column, key (natural key only)
    split_extra : int = 0          # rows added by target.split_by_shift (a batch cut into several parts)


# ----------------------------------------------------------------------------- rules
# Each rule builds a Polars expression from a ColumnRule. 'schema' holds the SOURCE dtypes.

def _rule_copy(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src)


def _rule_cast(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    target = polars_dtype(col.params["to"])
    expr = pl.col(col.src)
    src_dtype = schema[col.src]

    # A float must go through its decimal text: casting the binary float directly can fail,
    # and the text ('0.1') is the value people see, not 0.1000000000000000055.
    if isinstance(target, pl.Decimal) and src_dtype in (pl.Float32, pl.Float64):
        expr = expr.cast(pl.String)

    if target == pl.Date and isinstance(src_dtype, pl.Datetime):
        return expr.dt.date()

    # strict=False turns a value that does not fit into NULL; the caller reports those rows.
    return expr.cast(target, strict=False)


def _rule_trim(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src).str.strip_chars()


def _rule_coalesce(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    first = pl.col(col.src)
    if col.params.get("blank_as_null"):            # '' and spaces count as missing, like the live NULLIF(x, '')
        text = first.cast(pl.String).str.strip_chars()
        first = pl.when(text == "").then(None).otherwise(first)
    parts = [first]
    if "fallback_col" in col.params:
        parts.append(pl.col(col.params["fallback_col"]))
    if "fallback" in col.params:
        fallback = col.params["fallback"]
        parts.append(pl.lit(ctx.load_time) if fallback == "load_time" else pl.lit(fallback))
    return pl.coalesce(parts)


def _rule_bool(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src).cast(pl.Boolean)        # 0 = false, non-zero = true, NULL stays NULL


def _rule_bool_from_text(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    text = pl.col(col.src).cast(pl.String).str.strip_chars()
    true_values = [str(v) for v in col.params["true_values"]]
    false_values = [str(v) for v in col.params["false_values"]]
    return (pl.when(text.is_in(true_values)).then(pl.lit(True))
              .when(text.is_in(false_values)).then(pl.lit(False))
              .otherwise(pl.lit(None, dtype=pl.Boolean)))


def _rule_constant(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(col.params["value"])


def _rule_map(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    values = col.params["values"]
    text = pl.col(col.src).cast(pl.String)
    otherwise = pl.lit(col.params.get("else"))

    chain = None
    for source_value, mapped in values.items():
        condition = text == str(source_value)
        chain = pl.when(condition).then(pl.lit(mapped)) if chain is None else chain.when(condition).then(pl.lit(mapped))

    return otherwise if chain is None else chain.otherwise(otherwise)


def _rule_load_time(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(ctx.load_time)


def _rule_set_null(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(None)


def _rule_exists_in(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    ref_name = col.params["table"]
    if ref_name not in ctx.references:
        raise ValueError(f"Rule 'exists_in' needs the reference table '{ref_name}' in the context.")
    names = (ctx.references[ref_name][col.params["column"]]
             .drop_nulls().cast(pl.String).str.to_lowercase().to_list())
    return pl.col(col.src).cast(pl.String).str.to_lowercase().is_in(names).fill_null(False)


def _rule_aggregated(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    # first_non_null and max are computed in _group_table; here the column is already aggregated.
    return pl.col(col.src)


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
        derived = base + pl.duration(seconds=shift.replace_strict(_shift_seconds(ctx, "from_time"),
                                                                  default=None, return_dtype=pl.Int64))
    else:
        days = ctx.lookups.get(LookupUse(table="shift_details", keys=("shift_name",), ret="to_day"))
        day_map = {n: int(v) for n, v in zip(days["shift_name"], days["to_day"]) if v is not None}
        derived = (base
                   + pl.duration(days=shift.replace_strict(day_map, default=0, return_dtype=pl.Int64))
                   + pl.duration(seconds=shift.replace_strict(_shift_seconds(ctx, "to_time"),
                                                              default=None, return_dtype=pl.Int64)))
    return pl.coalesce([pl.col(col.src), derived])


def _rule_derived(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    name = col.params["name"]
    if name not in schema:
        raise ValueError(f"Derived rule '{name}' needs a column called '{name}' from the extract step.")
    return pl.col(name)


RULE_BUILDERS = {
    "copy": _rule_copy,
    "cast": _rule_cast,
    "trim": _rule_trim,
    "coalesce": _rule_coalesce,
    "bool": _rule_bool,
    "bool_from_text": _rule_bool_from_text,
    "constant": _rule_constant,
    "map": _rule_map,
    "load_time": _rule_load_time,
    "set_null": _rule_set_null,
    "exists_in": _rule_exists_in,
    "first_non_null": _rule_aggregated,
    "max": _rule_aggregated,
    "derived": _rule_derived,
    "shift_time": _rule_shift_time,
    # "lookup" is a join (see _apply_lookup) and "omit" writes nothing
}


def _apply_when(expr : pl.Expr , col : ColumnRule) -> pl.Expr:
    """when: {column: X, in: [..]} -> the rule applies only on those rows, NULL elsewhere."""
    when = col.params.get("when")
    if not when:
        return expr
    return pl.when(pl.col(when["column"]).is_in(when["in"])).then(expr).otherwise(None)


def _apply_null_as(expr : pl.Expr , col : ColumnRule , ctx : TransformContext) -> pl.Expr:
    """null_as: zero -> a NULL becomes 0 (the live aggregation fills these columns with COALESCE(..., 0)).
    null_as: ddl_default -> a NULL becomes the column's default in the target database."""
    if col.params.get("null_as") == "zero":
        return expr.fill_null(0)
    if col.params.get("null_as") is False:                  # YAML  null_as: false  -> a NULL flag is false
        return expr.fill_null(False)
    if col.params.get("null_as") != "ddl_default":
        return expr

    target_col = ctx.target_schema.get(col.dst)
    if target_col is None:
        return expr
    if target_col.default_kind == DEFAULT_LITERAL:
        return expr.fill_null(pl.lit(target_col.default_value))
    if target_col.default_kind == DEFAULT_NOW:
        return expr.fill_null(pl.lit(ctx.load_time))
    return expr            # no usable default: the NULL stays


# ----------------------------------------------------------------------------- lookups

def _left_name(value : str) -> str:
    """'@machine_iot_id' = a target column already resolved earlier; anything else is a source column."""
    return T + value[1:] if value.startswith("@") else value


def _join_lookup(work : pl.DataFrame , left_cols : list[str] , frame : pl.DataFrame ,
                 right_keys : list[str] , ret : str , out : str , lower : bool = False) -> tuple[pl.DataFrame, int]:
    """Left-join `ret` from `frame` onto `work` as column `out`. Returns (frame, number of misses)."""
    n = len(left_cols)

    # temporary key columns, typed like the lookup keys, so a NULL-typed batch column still joins
    key_exprs = []
    for i, left in enumerate(left_cols):
        expr = pl.col(left).cast(frame.schema[right_keys[i]], strict=False)
        if lower:
            expr = expr.str.to_lowercase()
        key_exprs.append(expr.alias(f"__lk{i}"))
    work = work.with_columns(key_exprs)

    right_exprs = []
    for i, key in enumerate(right_keys):
        expr = pl.col(key)
        if lower:
            expr = expr.str.to_lowercase()
        right_exprs.append(expr.alias(f"__rk{i}"))
    right = frame.select(right_exprs + [pl.col(ret).alias(out)])

    rows_before = work.height
    joined = work.join(right, left_on=[f"__lk{i}" for i in range(n)],
                       right_on=[f"__rk{i}" for i in range(n)], how="left")
    if joined.height != rows_before:
        raise ValueError(f"Lookup on {right_keys} multiplied the rows ({rows_before} -> {joined.height}): "
                         f"the lookup keys are not unique.")

    all_keys_present = pl.all_horizontal([pl.col(f"__lk{i}").is_not_null() for i in range(n)])
    misses = joined.filter(all_keys_present & pl.col(out).is_null()).height

    drop = [c for c in joined.columns if c.startswith("__lk") or c.startswith("__rk")]
    return joined.drop(drop), misses


def _apply_lookup(work : pl.DataFrame , col : ColumnRule , ctx : TransformContext , m : TableMapping) -> pl.DataFrame:
    if ctx.lookups is None:
        raise ValueError(f"Table '{m.name}' needs lookups but the context has no lookup cache.")

    params = col.params
    table, ret = params["table"], params["return"]
    out = T + col.dst
    drop_on_miss = params.get("on_miss") == "drop"
    if drop_on_miss and "predefined_match" in params:
        raise ValueError(f"Table '{m.name}', column '{col.dst}': on_miss: drop cannot be combined with predefined_match.")

    match = params["match"]
    keys = list(match.keys())
    left_cols = [_left_name(v) for v in match.values()]
    frame = ctx.lookups.get(LookupUse(table=table, keys=tuple(keys), ret=ret))
    joined, misses = _join_lookup(work, left_cols, frame, keys, ret, out)

    # on_miss: drop = a row whose key has no match in the parent table is not migrated (it is listed, with the
    # reason 'dropped_no_parent', so the drop is never silent). The flag is turned into a mask by transform_batch.
    if drop_on_miss:
        unmatched = pl.all_horizontal([pl.col(c).is_not_null() for c in left_cols]) & pl.col(out).is_null()
        joined = joined.with_columns(unmatched.alias(out + MISS_SUFFIX))

    # Predefined down codes (NO_DATA, SCI, ...) are matched on another column, by name.
    if "predefined_match" in params:
        pre_match = params["predefined_match"]
        pre_keys = list(pre_match.keys())
        pre_left = [_left_name(v) for v in pre_match.values()]
        pre_frame = ctx.lookups.get(LookupUse(table=table, keys=tuple(pre_keys), ret=ret))
        joined, _ = _join_lookup(joined, pre_left, pre_frame, pre_keys, ret, out + "__pre", lower=True)

        ref_table, ref_column = params["predefined_names_from"].split(".")
        names = (ctx.references[ref_table][ref_column]
                 .drop_nulls().cast(pl.String).str.to_lowercase().to_list())
        is_predefined = pl.col(pre_left[0]).cast(pl.String).str.to_lowercase().is_in(names).fill_null(False)
        joined = joined.with_columns(
            pl.when(is_predefined).then(pl.col(out + "__pre")).otherwise(pl.col(out)).alias(out)
        ).drop(out + "__pre")
        misses = joined.filter(pl.col(pre_left[0]).is_not_null() & pl.col(out).is_null()).height

    # report_miss: false = an unmatched value simply becomes NULL and is not counted or warned about.
    # A dropped row is reported through the exceptions, so it is not counted a second time here.
    if params.get("report_miss", True) and not drop_on_miss:
        name = f"{m.name}.{col.dst}"
        ctx.lookup_misses[name] = ctx.lookup_misses.get(name, 0) + misses
    return joined


def _fill_from_master(work : pl.DataFrame , col : ColumnRule , ctx : TransformContext , m : TableMapping) -> pl.DataFrame:
    """fill_from: {table, match, return} on a column. On a DOWN-ONLY row (a key with down rows but no production row, made by
    DownAggregate.leftover; marker column __down_only) a NULL value is taken from that master table. Rows read from the source
    are never changed. The master is matched on a target column already resolved earlier in the file ('@operation_iot_id')."""
    if DOWN_ONLY not in work.columns:
        return work
    spec = dict(col.params["fill_from"])
    minus = spec.pop("minus", None)           # minus: <column of the same master> -> the value is  return - minus  (NULL if either is NULL)
    helper, helper_minus = col.dst + "__fill", col.dst + "__fill_minus"
    work = _apply_lookup(work, ColumnRule(dst=helper, src=None, rule="lookup", params={**spec, "report_miss": False}), ctx, m)
    filled = pl.col(T + helper)
    drop = [T + helper]
    if minus:
        work = _apply_lookup(work, ColumnRule(dst=helper_minus, src=None, rule="lookup",
                                              params={**spec, "return": minus, "report_miss": False}), ctx, m)
        filled = filled - pl.col(T + helper_minus)
        drop.append(T + helper_minus)
    current = pl.col(T + col.dst)
    dtype = work.schema[T + col.dst]
    if dtype == pl.Null:                                   # a down-only batch: the source value was NULL everywhere
        value = pl.when(pl.col(DOWN_ONLY)).then(filled).otherwise(None)
    else:
        value = pl.when(pl.col(DOWN_ONLY) & current.is_null()).then(filled.cast(dtype, strict=False)).otherwise(current)
    return work.with_columns(value.alias(T + col.dst)).drop(drop)


# ----------------------------------------------------------------------------- grouping

def _group_table(df : pl.DataFrame , m : TableMapping) -> pl.DataFrame:
    """Tables built from a grouped source (for example plant_groups): one output row per group."""
    group_by = (m.raw.get("source") or {}).get("group_by")
    if not group_by:
        return df

    aggregations : dict[str, pl.Expr] = {}
    sort_by : list[str] = []
    for col in m.columns:
        if col.rule == "first_non_null":
            aggregations[col.src] = pl.col(col.src).drop_nulls().first()
            order_by = col.params.get("order_by") or []
            sort_by = list(order_by) if isinstance(order_by, list) else [order_by]
        elif col.rule == "max":
            aggregations[col.src] = pl.col(col.src).max()

    allowed = set(group_by) | set(aggregations)
    for col in m.columns:
        if col.src and col.src not in allowed:
            raise ValueError(f"Table '{m.name}': column '{col.dst}' reads '{col.src}', which is neither a "
                             f"group_by column nor aggregated.")

    if sort_by:
        df = df.sort(sort_by, nulls_last=True)
    return df.group_by(group_by, maintain_order=True).agg(list(aggregations.values()))


# ----------------------------------------------------------------------------- main

def duplicate_key_sets(m : TableMapping , extra : list[list[str]] | None = None ,
                       default_filled : frozenset | set = frozenset()) -> list[list[str]]:
    """Target column sets that must be unique in the loaded rows: the primary key, the unique constraints, and
    'dedupe' keys (unique in the migrated data without a database constraint, for example autodata's
    machine_iot_id + st_time). The first row of a key is kept, later ones become 'duplicate_key' exceptions."""
    target_sec = m.raw.get("target") or {}
    key_sets : list[list[str]] = []
    if target_sec.get("primary_key"):
        key_sets.append(list(target_sec["primary_key"]))
    key_sets.extend(list(k) for k in (target_sec.get("unique") or []))
    key_sets.extend(list(k) for k in (target_sec.get("dedupe") or []))
    key_sets.extend(list(k) for k in (extra or []))          # the target table's own unique keys
    merging = {k for k in ((target_sec.get("merge") or {}).get("key") or []) if k not in default_filled}   # repeats of this key are MERGED (pipeline/merge_duplicates.py), not dropped
    unique : list[list[str]] = []
    for keys in key_sets:                                    # each key set once
        keys = [k for k in keys if k not in default_filled]  # a constant default is the same in every row: it is not part of the key
        if merging and set(keys) == merging:
            continue
        if keys and keys not in unique:
            unique.append(keys)
    return unique


def _key_expr(work : pl.DataFrame , m : TableMapping) -> pl.Expr:
    """The natural key of a row as text, used to identify rows in the exceptions report."""
    natural_key = (m.raw.get("source") or {}).get("natural_key") or []
    present = [c for c in natural_key if c in work.columns]
    if not present:
        return pl.lit("")
    return pl.concat_str([pl.col(c).cast(pl.String) for c in present], separator="|", ignore_nulls=True)


def _empty_exceptions() -> pl.DataFrame:
    return pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})


def transform_batch(df : pl.DataFrame , m : TableMapping , ctx : TransformContext) -> TransformResult:
    split_cfg = (m.raw.get("target") or {}).get("split_by_shift")
    split_extra = 0
    if split_cfg:
        before = df.height
        df = split_by_shift(df, split_cfg, ctx)
        split_extra = df.height - before
    work = _group_table(df, m)
    source_schema = dict(work.schema)

    out_cols : list[str] = []
    masks : list[tuple[str, str, str]] = []          # (mask column, reason, target column)

    # 1. apply the rules in file order (a later rule may refer to an earlier result with "@column")
    for col in m.columns:
        if col.rule == "omit":
            continue

        target_col = ctx.target_schema.get(col.dst)
        if target_col is None:
            raise ValueError(f"Table '{m.name}': target column '{col.dst}' does not exist in the target table.")
        if target_col.generated:
            continue                                  # a generated column must never be written

        if col.rule == "lookup":
            work = _apply_lookup(work, col, ctx, m)
            if "null_as" in col.params:                   # a lookup that finds nothing can still give 0 / false
                work = work.with_columns(_apply_null_as(pl.col(T + col.dst), col, ctx).alias(T + col.dst))
            if col.params.get("on_miss") == "drop":
                mask_col = f"__m{len(masks)}"
                work = work.with_columns(pl.col(T + col.dst + MISS_SUFFIX).alias(mask_col))
                masks.append((mask_col, "dropped_no_parent", col.dst))
        else:
            builder = RULE_BUILDERS.get(col.rule)
            if builder is None:
                raise ValueError(f"Table '{m.name}', column '{col.dst}': no builder for rule '{col.rule}'.")

            base = builder(col, ctx, source_schema)
            expr = _apply_null_as(_apply_when(base, col), col, ctx)
            work = work.with_columns(expr.alias(T + col.dst))
            if "fill_from" in col.params:
                work = _fill_from_master(work, col, ctx, m)

            # A cast that turned a real value into NULL did not fit the target type.
            if col.rule == "cast" and "when" not in col.params:
                mask_col = f"__m{len(masks)}"
                work = work.with_columns((pl.col(col.src).is_not_null() & base.is_null()).alias(mask_col))
                masks.append((mask_col, "value_does_not_fit_type", col.dst))

        out_cols.append(col.dst)

    # 2. final cast to the exact target types, flagging values that do not fit
    final_exprs : dict[str, pl.Expr] = {}
    for dst in out_cols:
        target_col = ctx.target_schema[dst]
        casted = pl.col(T + dst).cast(polars_dtype(target_col.pg_type), strict=False)
        final_exprs[dst] = casted

        mask_col = f"__m{len(masks)}"
        work = work.with_columns((pl.col(T + dst).is_not_null() & casted.is_null()).alias(mask_col))
        masks.append((mask_col, "value_does_not_fit_type", dst))

        # NOT NULL columns that the database does not fill itself must have a value
        if not target_col.nullable and not target_col.db_generates_value:
            mask_col = f"__m{len(masks)}"
            work = work.with_columns(casted.is_null().alias(mask_col))
            masks.append((mask_col, "null_in_not_null_column", dst))

    # 3. duplicate primary / unique keys inside this batch (the later duplicates cannot be loaded)
    prefer_cfg = (m.raw.get("target") or {}).get("dedupe_prefer") or {}
    if prefer_cfg.get("first_by"):                            # the copy with the smallest value (for example the shortest batch) is the first one
        order = [T + c for c in prefer_cfg["first_by"] if T + c in work.columns]
        if order:
            work = work.sort(order, nulls_last=True, maintain_order=True)
    if prefer_cfg.get("in_shift"):
        work = _prefer_in_shift(work, prefer_cfg["in_shift"], ctx)   # the copy inside its shift hours is the first one
    key_sets = duplicate_key_sets(m, ctx.unique_keys, ctx.default_filled)
    for keys in key_sets:
        if not keys or not all(k in out_cols for k in keys):
            continue
        complete = pl.all_horizontal([pl.col(T + k).is_not_null() for k in keys])    # NULLs never collide
        later_duplicate = complete & ~pl.struct([pl.col(T + k) for k in keys]).is_first_distinct()
        mask_col = f"__m{len(masks)}"
        work = work.with_columns(later_duplicate.alias(mask_col))
        masks.append((mask_col, "duplicate_key", ",".join(keys)))

    # 3b. pairs that must be in order (target.not_after: [[first, second]] = first <= second). A generated range such as
    # tsrange(mst_time, nd_time) makes Postgres reject the WHOLE batch for one row that starts after it ends, so that
    # row is listed as an exception instead and the others load.
    for first, second in (m.raw.get("target") or {}).get("not_after") or []:
        if first in out_cols and second in out_cols:
            wrong = (pl.col(T + first).is_not_null() & pl.col(T + second).is_not_null()
                     & (pl.col(T + first) > pl.col(T + second)))
            mask_col = f"__m{len(masks)}"
            work = work.with_columns(wrong.alias(mask_col))
            masks.append((mask_col, "start_after_end", f"{first},{second}"))

    # 4. split into loadable rows and exceptions
    if masks:
        has_issue = pl.any_horizontal([pl.col(name) for name, _, _ in masks])
        key = _key_expr(work, m)

        parts = []
        for name, reason, column in masks:
            failed = work.filter(pl.col(name))
            if failed.height == 0:
                continue          # a select made only of literals would still return one row
            parts.append(failed.select(
                pl.lit(reason).alias("reason"), pl.lit(column).alias("column"), key.alias("key")))
        exceptions = pl.concat(parts) if parts else _empty_exceptions()
        good = work.filter(~has_issue)
    else:
        exceptions = _empty_exceptions()
        good = work

    rows = good.select([final_exprs[dst].alias(dst) for dst in out_cols])
    return TransformResult(rows=rows, exceptions=exceptions, split_extra=split_extra)


if __name__ == "__main__":
    from collections import Counter

    from pipeline.mapping_config import load_mappings
    from pipeline.connections import source_connection, target_connection
    from pipeline.extract import extract_batches, extract_reference_table
    from pipeline.lookups import LookupCache
    from pipeline.target_schema import read_target_schema

    ms = load_mappings()
    masters = [n for n in ms.load_order if "batching" not in ms.tables[n].raw]

    with source_connection() as src, target_connection() as tgt:
        references = {"PredefinedDownCodeInfo": extract_reference_table(src, "PredefinedDownCodeInfo")}
        cache = LookupCache(tgt, ms.tables)

        print(f"{'table':35s} {'in':>5s} {'out':>5s} {'exceptions':>10s}  lookup misses")
        for name in masters:
            tbl = ms.tables[name]
            schema_name = (tbl.raw.get("target") or {}).get("schema", "public")
            ctx = TransformContext(
                load_time=datetime.now(),
                target_schema=read_target_schema(tgt, schema_name, tbl.tgt_table),
                lookups=cache,
                references=references,
            )

            rows_in = rows_out = 0
            reasons : Counter = Counter()
            for batch in extract_batches(src, tbl):
                result = transform_batch(batch, tbl, ctx)
                rows_in += batch.height
                rows_out += result.rows.height
                reasons.update(result.exceptions["reason"].to_list())

            misses = {k: v for k, v in ctx.lookup_misses.items() if v}
            # Only counts and column names are printed, never row values.
            print(f"{name:35s} {rows_in:5d} {rows_out:5d} {sum(reasons.values()):10d}  {misses or ''} {dict(reasons) or ''}")
