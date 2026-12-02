"""Merge the rows of a load that share one key (mapping key target.merge).

Why: the old SQL system built some tables by incremental aggregation, so one key can hold several source rows
(for example 9,710 keys of ShiftProductionDetails have 2-3 rows). The live Postgres design keeps ONE row per key.
Dropping the later copies would lose their quantities, so copies are merged instead.

Two modes (target.merge.mode):

  add      (shift_production_down_details) the copies are partial results of the same key:
             sum      -> added (quantities, cycle times, planned down time)
             max      -> the greater value;  min -> the lesser value, 0 and NULL ignored
             first    -> the value of the first copy (the down columns: every copy already holds the same key total)
             agree    -> master-derived columns: all non-NULL values must be equal, the newest non-NULL value is kept.
                         A key whose copies disagree is NOT merged: its first row is loaded, the others are listed
                         as 'merge_conflict' exceptions so the owner can look at them.
             anything else -> the newest non-NULL value
  replace  (shift_down_time_details) a repeated key is the same event: exact copies (audit columns in `ignore`, such as
           updated_at, are not compared) collapse into one row; copies
           that differ keep the NEWEST row (the live loader's ON CONFLICT DO UPDATE replaces), the older ones are
           listed as 'duplicate_replaced' exceptions.

A NULL part of a key counts as equal to another NULL (the database would store it as a distinct value, which is how
the duplicates got through before). 'Newest' = the later row of the load (rows are read in source ID order).
"""
from dataclasses import dataclass

import polars as pl

ROW = "__merge_row"
GROUP = "__merge_group"
NULL_TEXT = "\x00null"


@dataclass
class MergeOutcome:
    rows : pl.DataFrame
    exceptions : pl.DataFrame
    merged : int = 0            # rows that were folded into another row (not loaded, not exceptions)


def merge_config(m) -> dict | None:
    return ((m.raw.get("target") or {}).get("merge")) or None


def merge_key(m) -> list[str]:
    cfg = merge_config(m)
    return list(cfg["key"]) if cfg else []


def _key_text(keys : list[str]) -> pl.Expr:
    return pl.concat_str([pl.col(k).cast(pl.String).fill_null(NULL_TEXT) for k in keys], separator="\x1f")


def _exception_rows(frame : pl.DataFrame , reason : str , keys : list[str]) -> pl.DataFrame:
    return frame.select(
        pl.lit(reason).alias("reason"),
        pl.lit(",".join(keys)).alias("column"),
        pl.concat_str([pl.col(k).cast(pl.String).fill_null("") for k in keys], separator="|").alias("key"))


def merge_rows(rows : pl.DataFrame , cfg : dict) -> MergeOutcome:
    keys : list[str] = list(cfg["key"])
    mode = cfg.get("mode", "add")
    empty = pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})
    if rows.height == 0 or not all(k in rows.columns for k in keys):
        return MergeOutcome(rows, empty)

    work = rows.with_row_index(ROW).with_columns(_key_text(keys).alias(GROUP))
    counts = work.group_by(GROUP).len().rename({"len": "__n"})
    work = work.join(counts, on=GROUP, how="left")
    single = work.filter(pl.col("__n") == 1)
    repeated = work.filter(pl.col("__n") > 1)
    if repeated.height == 0:
        return MergeOutcome(rows, empty)

    columns = rows.columns
    if mode == "replace":
        kept, lost, exceptions = _replace(repeated, columns, keys, cfg.get("ignore", []))
    else:
        kept, lost, exceptions = _add(repeated, columns, keys, cfg)

    out = (pl.concat([single.select([ROW] + columns), kept.select([ROW] + columns)], how="vertical_relaxed")
             .sort(ROW).drop(ROW))
    return MergeOutcome(out, exceptions if exceptions.height else empty, merged=lost)


# ----------------------------------------------------------------------------- replace (down-time rows)

def _replace(repeated : pl.DataFrame , columns : list[str] , keys : list[str] , ignore : list[str] = ()):
    """Exact copies collapse; a group whose copies differ keeps the last row and lists the others.
    `ignore` = audit columns (updated_at ...) that differ between otherwise identical copies."""
    values = [c for c in columns if c not in keys and c not in ignore]
    fingerprint = (pl.concat_str([pl.col(c).cast(pl.String).fill_null(NULL_TEXT) for c in values], separator="\x1f")
                   if values else pl.lit(""))
    work = repeated.with_columns(fingerprint.alias("__fp"))
    newest = work.group_by(GROUP).agg(pl.col(ROW).max().alias("__newest"))
    work = work.join(newest, on=GROUP, how="left")
    kept = work.filter(pl.col(ROW) == pl.col("__newest"))
    older = work.filter(pl.col(ROW) != pl.col("__newest"))
    # an older copy is only listed when it holds something the newest row does not (an identical one loses nothing)
    differing = older.join(kept.select(GROUP, pl.col("__fp").alias("__fp_new")), on=GROUP, how="left") \
                     .filter(pl.col("__fp") != pl.col("__fp_new"))
    # an exact copy is only 'merged'; a differing older row is reported
    exceptions = _exception_rows(differing, "duplicate_replaced", keys) if differing.height else \
        pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})
    return kept, older.height, exceptions


# ----------------------------------------------------------------------------- add (production rows)

def _add(repeated : pl.DataFrame , columns : list[str] , keys : list[str] , cfg : dict):
    sums = [c for c in cfg.get("sum", []) if c in columns]
    maxes = [c for c in cfg.get("max", []) if c in columns]
    mins = [c for c in cfg.get("min", []) if c in columns]
    firsts = [c for c in cfg.get("first", []) if c in columns]
    agrees = [c for c in cfg.get("agree", []) if c in columns]
    special = set(sums + maxes + mins + firsts + agrees + keys)
    newest_cols = [c for c in columns if c not in special]

    ordered = repeated.sort([GROUP, ROW])
    # a key conflicts when a master-derived column holds two different non-NULL values
    conflict_flags = [pl.col(c).drop_nulls().n_unique().alias(f"__c_{c}") for c in agrees]
    conflict = ordered.group_by(GROUP).agg(conflict_flags) if conflict_flags else \
        ordered.group_by(GROUP).agg(pl.lit(0).alias("__c_none"))
    flag_cols = [c for c in conflict.columns if c.startswith("__c_")]
    conflict = conflict.with_columns(pl.any_horizontal([pl.col(c) > 1 for c in flag_cols]).alias("__conflict"))
    ordered = ordered.join(conflict.select(GROUP, "__conflict"), on=GROUP, how="left")

    bad = ordered.filter(pl.col("__conflict"))
    good = ordered.filter(~pl.col("__conflict"))

    aggs = [pl.col(ROW).min().alias(ROW)]
    aggs += [pl.col(c).sum().alias(c) if repeated.schema[c].is_numeric()
             else pl.col(c).drop_nulls().last().alias(c) for c in sums]
    aggs += [pl.col(c).max().alias(c) for c in maxes]
    aggs += [pl.col(c).filter(pl.col(c).is_not_null() & (pl.col(c) != 0)).min().alias(c) for c in mins]
    aggs += [pl.col(c).first().alias(c) for c in firsts + keys]
    aggs += [pl.col(c).drop_nulls().last().alias(c) for c in agrees + newest_cols]
    merged = good.group_by(GROUP, maintain_order=True).agg(aggs) if good.height else None

    # a sum / min of nothing but NULLs stays NULL for the sums that sum() turned into 0 is acceptable only when
    # the column is never NULL: the mapping gives these columns null_as: zero, so they are 0 already.
    # a min with only 0 / NULL copies falls back to 0 (the copy's own value)
    if merged is not None and mins:
        fallback = good.group_by(GROUP, maintain_order=True).agg([pl.col(c).first().alias(f"__f_{c}") for c in mins])
        merged = merged.join(fallback, on=GROUP, how="left").with_columns(
            [pl.coalesce([pl.col(c), pl.col(f"__f_{c}")]).alias(c) for c in mins]).drop([f"__f_{c}" for c in mins])

    # conflicting keys: the first row stays as it is, the other copies are listed
    first_row = bad.group_by(GROUP).agg(pl.col(ROW).min().alias("__first")) if bad.height else None
    if bad.height:
        bad = bad.join(first_row, on=GROUP, how="left")
        kept_bad = bad.filter(pl.col(ROW) == pl.col("__first"))
        lost_bad = bad.filter(pl.col(ROW) != pl.col("__first"))
        exceptions = _exception_rows(lost_bad, "merge_conflict", keys)
    else:
        kept_bad = bad
        lost_bad = bad
        exceptions = pl.DataFrame(schema={"reason": pl.String, "column": pl.String, "key": pl.String})

    parts = [p.select([ROW] + columns) for p in (merged, kept_bad) if p is not None and p.height]
    kept = pl.concat(parts, how="vertical_relaxed") if parts else repeated.head(0).select([ROW] + columns)
    folded = (good.height - (merged.height if merged is not None else 0))
    return kept, folded, exceptions
