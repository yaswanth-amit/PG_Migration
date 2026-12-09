"""Load a table again WITHOUT duplicates: update the rows whose key is already there, add the new keys, leave the rest.

How, and why it is built this way:

* The rows go by COPY into a temporary staging table (one table per target, dropped at the end), then ONE UPDATE and ONE
  INSERT compare them with the target in the database. COPY keeps its speed and the matching is set-based.
* UPDATE ... FROM + INSERT ... WHERE NOT EXISTS, not INSERT ... ON CONFLICT: it works on a key without a unique index (most
  master tables have none), and an update never uses up a sequence value, so ids have no gaps.
* The key is compared with `=`, so the database can use a hash join or the target's index. That is why a NULL in a key
  column is refused up front (a NULL never equals anything; it would be inserted again on every run).
* A row is updated only when a data column really differs, so an unchanged table writes nothing: no dead rows, no WAL.
  Columns that change on every run by design (created_at, updated_at, valid_from, anything with the load_time rule) are not
  part of that comparison, and the creation columns (created_at, created_by, valid_from) and ids are never overwritten.
* Everything happens in the caller's transaction: all or nothing. A rehearsal rolls it back.
* Locks: one SHARE ROW EXCLUSIVE lock on the target table for the load. It lets everybody read, blocks other writers (so no
  one can add the same key between our check and our insert) and gives up after the session's lock_timeout instead of
  waiting for ever. Only one migration runs at a time anyway (pipeline.run_lock).
* Refused, with a message that never quotes a value: a repeated key in the data to load, a NULL in a key column, or a key that
  is already repeated in the target (an update would not know which row is meant).
"""
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import polars as pl
from psycopg import sql

from pipeline import load as ld
from pipeline.load_methods import match_columns
from pipeline.mapping_config import TableMapping
from pipeline.transform import TransformContext, TransformResult

NEVER_OVERWRITTEN = frozenset({"id", "iot_id", "created_at", "created_by", "valid_from"})
CHANGES_EVERY_RUN = frozenset({"created_at", "updated_at", "valid_from"})
ANALYZE_ABOVE = 20_000                  # rows: give the planner statistics for a big staging table


class UpsertError(ValueError):
    """The rows cannot be merged safely. The message names columns and counts, never values."""


@dataclass
class MergeCounts:
    inserted : int = 0
    updated : int = 0
    unchanged : int = 0

    @property
    def total(self) -> int:
        return self.inserted + self.updated + self.unchanged


def stage_name(table : str) -> str:
    return "_mig_stage_" + re.sub(r"\W", "_", table)[:40]


def _cols(names : Iterable[str]) -> sql.Composed:
    return sql.SQL(", ").join(sql.Identifier(c) for c in names)


def _same_key(left : str , right : str , match : list[str]) -> sql.Composed:
    return sql.SQL(" AND ").join(sql.SQL("{l}.{c} = {r}.{c}").format(l=sql.Identifier(left), r=sql.Identifier(right),
                                                                     c=sql.Identifier(c)) for c in match)


def comparison_columns(m : TableMapping , written : list[str] , match : list[str]) -> list[str]:
    """The columns whose difference makes a row 'changed'."""
    by_load_time = {c.dst for c in m.columns if c.rule == "load_time"}
    skip = set(match) | NEVER_OVERWRITTEN | CHANGES_EVERY_RUN | by_load_time
    return [c for c in written if c not in skip]


def update_columns(m : TableMapping , written : list[str] , match : list[str]) -> list[str]:
    """The columns an UPDATE sets: the changed data columns plus updated_at (a changed row gets a fresh one)."""
    skip = set(match) | NEVER_OVERWRITTEN
    return [c for c in written if c not in skip and c not in {"created_at", "valid_from"}]


def merge_staged(conn , schema : str , table : str , stage : str , written : list[str] , match : list[str] ,
                 compare : list[str] , setcols : list[str]) -> MergeCounts:
    """Compare the staging table with the target and write the difference. See the module notes."""
    tgt = sql.Identifier(schema, table)
    stg = sql.Identifier(stage)
    counts = MergeCounts()
    with conn.cursor() as cur:
        no_key = sql.SQL(" OR ").join(sql.SQL("{c} IS NULL").format(c=sql.Identifier(c)) for c in match)
        cur.execute(sql.SQL("SELECT count(*) FROM {s} WHERE {n}").format(s=stg, n=no_key))
        if cur.fetchone()[0]:
            raise UpsertError(f"{schema}.{table}: some rows have no value in the match key ({', '.join(match)}). "
                              "Such rows cannot be matched; fix the data or the key.")
        cur.execute(sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {s} GROUP BY {k} HAVING count(*) > 1) d")
                    .format(s=stg, k=_cols(match)))
        repeated = cur.fetchone()[0]
        if repeated:
            raise UpsertError(f"{schema}.{table}: {repeated} key(s) ({', '.join(match)}) appear more than once in the data to "
                              "load, so it is not clear which row is right. Remove the repeats in the source.")
        cur.execute(sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {t} t JOIN {s} s ON {on} GROUP BY {tk} HAVING count(*) > 1) d")
                    .format(t=tgt, s=stg, on=_same_key("t", "s", match),
                            tk=sql.SQL(", ").join(sql.SQL("t.{c}").format(c=sql.Identifier(c)) for c in match)))
        in_target = cur.fetchone()[0]
        if in_target:
            raise UpsertError(f"{schema}.{table}: {in_target} key(s) ({', '.join(match)}) are already repeated in the target "
                              "table, so an update cannot tell which row is meant. Nothing was changed.")

        cur.execute(sql.SQL("SELECT count(*) FROM {s} s JOIN {t} t ON {on}").format(s=stg, t=tgt, on=_same_key("t", "s", match)))
        matched = cur.fetchone()[0]

        if compare and setcols:
            cur.execute(sql.SQL(
                "UPDATE {t} t SET {sets} FROM {s} s WHERE {on} AND ROW({tc}) IS DISTINCT FROM ROW({sc})").format(
                t=tgt, s=stg, on=_same_key("t", "s", match),
                sets=sql.SQL(", ").join(sql.SQL("{c} = s.{c}").format(c=sql.Identifier(c)) for c in setcols),
                tc=sql.SQL(", ").join(sql.SQL("t.{c}").format(c=sql.Identifier(c)) for c in compare),
                sc=sql.SQL(", ").join(sql.SQL("s.{c}").format(c=sql.Identifier(c)) for c in compare)))
            counts.updated = cur.rowcount
        counts.unchanged = matched - counts.updated

        cur.execute(sql.SQL(
            "INSERT INTO {t} ({cols}) SELECT {scols} FROM {s} s WHERE NOT EXISTS (SELECT 1 FROM {t} t WHERE {on})").format(
            t=tgt, s=stg, cols=_cols(written),
            scols=sql.SQL(", ").join(sql.SQL("s.{c}").format(c=sql.Identifier(c)) for c in written),
            on=_same_key("t", "s", match)))
        counts.inserted = cur.rowcount
    return counts


def load_table_upsert(conn , m : TableMapping , ctx : TransformContext , results : Iterable[TransformResult] ,
                      report_dir : Path = ld.REPORT_DIR , rehearse : bool = False , before_commit : Callable | None = None ,
                      manage_transaction : bool = True) -> ld.LoadSummary:
    """Like load.load_table, but merging into a table that may already hold rows (see the module notes).
    The summary's rows_loaded counts every row that was matched or added; rows_inserted / updated / unchanged split it."""
    schema, table = ld.target_schema_name(m), m.tgt_table
    match = match_columns(m)
    if not match:
        raise UpsertError(f"{m.name}: no match key; the upsert is not available for this table.")
    summary = ld.LoadSummary(table=m.name, rehearsal=rehearse)
    started = time.monotonic()
    exception_parts : list[pl.DataFrame] = []
    written : list[str] = []
    stage = stage_name(table)
    staged = 0

    if manage_transaction:
        conn.commit()
    try:
        for result in results:
            if result.exceptions.height:
                exception_parts.append(result.exceptions)
            summary.rows_with_exceptions += result.exceptions.height
            if result.rows.height == 0:
                continue
            if not written:
                written = list(result.rows.columns)
                absent = [c for c in match if c not in written]
                if absent:
                    raise UpsertError(f"{m.name}: the match key column(s) {', '.join(absent)} are not in the rows to load.")
                with conn.cursor() as cur:
                    cur.execute(sql.SQL("LOCK TABLE {t} IN SHARE ROW EXCLUSIVE MODE").format(t=sql.Identifier(schema, table)))
                    cur.execute(sql.SQL("CREATE TEMP TABLE {s} AS SELECT {c} FROM {t} WITH NO DATA").format(
                        s=sql.Identifier(stage), c=_cols(written), t=sql.Identifier(schema, table)))
            staged += ld.copy_dataframe(conn, "pg_temp", stage, result.rows)

        if written:
            if staged > ANALYZE_ABOVE:
                with conn.cursor() as cur:
                    cur.execute(sql.SQL("ANALYZE {s}").format(s=sql.Identifier(stage)))
            counts = merge_staged(conn, schema, table, stage, written, match,
                                  comparison_columns(m, written, match), update_columns(m, written, match))
            with conn.cursor() as cur:
                cur.execute(sql.SQL("DROP TABLE {s}").format(s=sql.Identifier(stage)))
            summary.rows_inserted, summary.rows_updated, summary.rows_unchanged = counts.inserted, counts.updated, counts.unchanged
            summary.rows_loaded = counts.total
            if not rehearse and counts.inserted:
                ld.advance_sequences(conn, schema, table, written, ctx.target_schema)

        if manage_transaction:
            if rehearse:
                conn.rollback()
            else:
                if before_commit is not None:
                    before_commit(conn, summary)
                conn.commit()
    except Exception:
        if manage_transaction:
            conn.rollback()
        raise

    summary.seconds = time.monotonic() - started
    summary.lookup_misses = {k: v for k, v in ctx.lookup_misses.items() if k.startswith(m.name + ".") and v}
    if exception_parts:
        summary.exceptions_file = ld.write_exceptions(report_dir, m.name, pl.concat(exception_parts))
    return summary
