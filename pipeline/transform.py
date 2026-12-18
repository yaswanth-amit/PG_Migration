"""Builds one batch of target rows from one batch of source rows: lookups, grouping, the duplicate check and the main
transform_batch(). The rules live in rules.py, shift cutting in shifts.py, the shared types in transform_types.py
(re-exported here, so callers can keep importing them from pipeline.transform)."""
from datetime import datetime

import polars as pl

from pipeline.mapping_config import TableMapping, ColumnRule
from pipeline.target_schema import polars_dtype
from pipeline.lookups import LookupUse
from pipeline.down_aggregate import DOWN_ONLY

from pipeline.transform_types import T, MISS_SUFFIX, TransformContext, TransformResult      # noqa: F401 (re-exported)
from pipeline.rules import RULE_BUILDERS, _apply_when, _apply_null_as, _rule_coalesce            # noqa: F401
from pipeline.shifts import split_by_shift, _prefer_in_shift, _shift_seconds, _seconds_of_day   # noqa: F401


# ----------------------------------------------------------------------------- lookups

def trim_text(df : pl.DataFrame) -> pl.DataFrame:
    """Removes the spaces at the start and end of every text column. SQL Server pads char / nchar columns and the live
    screens leave stray spaces in free text; they are not part of the value, and they stop two equal codes from matching
    ('VARIOUS DEFECT ' vs 'VARIOUS DEFECT'). Only the plain space is removed: tabs, line breaks and the text inside stay."""
    text = [name for name, dtype in df.schema.items() if dtype == pl.String]
    return df.with_columns([pl.col(name).str.strip_chars(" ") for name in text]) if text else df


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
        if frame.schema[right_keys[i]] == pl.String:
            expr = expr.str.strip_chars(" ")           # a padded master value still matches (see trim_text)
        if lower:
            expr = expr.str.to_lowercase()
        key_exprs.append(expr.alias(f"__lk{i}"))
    work = work.with_columns(key_exprs)

    right_exprs = []
    for i, key in enumerate(right_keys):
        expr = pl.col(key)
        if frame.schema[key] == pl.String:
            expr = expr.str.strip_chars(" ")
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


def _fallback_value(fallback : dict , table : str , ret : str , ctx : TransformContext , m : TableMapping , col : ColumnRule):
    """The value of `ret` on the master row picked by fallback_match (constants). It must exist: a run that cannot find its
    default row stops with a clear message instead of loading NULLs."""
    frame = ctx.lookups.get(LookupUse(table=table, keys=tuple(fallback), ret=ret))
    found = frame.filter(pl.all_horizontal([pl.col(k).cast(pl.String) == str(v) for k, v in fallback.items()]))
    if found.height == 0 or found[ret][0] is None:
        raise ValueError(f"Table '{m.name}', column '{col.dst}': the fallback row {fallback} was not found in '{table}'. "
                         f"Load '{table}' with that row first.")
    return found[ret][0]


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
        if params.get("drop_null_key"):                   # drop_null_key: true -> a NULL key has no parent either
            unmatched = pl.col(out).is_null()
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

    # fallback_match: {column: value} = a NULL result (no key, or no match) is replaced by the value this master row returns,
    # for example the default operator {employee_id: pct}. The miss is still counted, so it stays visible in the report.
    if params.get("fallback_match"):
        value = _fallback_value(params["fallback_match"], table, ret, ctx, m, col)
        joined = joined.with_columns(pl.col(out).fill_null(pl.lit(value, dtype=joined.schema[out])).alias(out))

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
    df = trim_text(df)                                # padding is removed first, so every rule, lookup and duplicate check sees the clean value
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

