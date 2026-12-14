"""Step 1 of 3, EXTRACT: builds the SELECT of the mapped source columns and reads them in chunks (plain tables or date windows)."""
import polars as pl
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Iterator, Sequence
from pipeline.mapping_config import TableMapping
from pipeline.down_aggregate import DOWN_COLUMNS, DownAggregate

# DATEDIFF counts second boundaries crossed, so a cycle can be up to one second longer than the
# value it returns. A small safety margin keeps the lookback below from ever excluding a real match.
ICD_LOOKBACK_MARGIN_SECONDS = 2


def _add_column(name, columns : list[str], seen : set[str]) -> None:
    """Add a source column once. SQL Server column names are case-insensitive,
    so 'machineid' and 'MachineID' count as the same column."""
    if isinstance(name, str) and name and name.lower() not in seen:
        seen.add(name.lower())
        columns.append(name)


def collect_source_columns(m : TableMapping) -> list[str]:
    columns : list[str] = []
    seen : set[str] = set()

    for col in m.columns:
        _add_column(col.src, columns, seen)

        # Additional source columns named in the rule parameters
        _add_column(col.params.get("fallback_col"), columns, seen)

        order_by = col.params.get("order_by")
        if isinstance(order_by, list):
            for c in order_by:
                _add_column(c, columns, seen)
        else:
            _add_column(order_by, columns, seen)

        # Lookups match target columns to SOURCE columns; values starting with "@" refer to a
        # target column that is already resolved, so they are not source columns.
        for key in ("match", "predefined_match"):
            match = col.params.get(key)
            if isinstance(match, dict):
                for value in match.values():
                    if isinstance(value, str) and not value.startswith("@"):
                        _add_column(value, columns, seen)

        # shift_time reads its date and shift columns as well
        if col.rule == "shift_time":
            _add_column(col.params.get("date"), columns, seen)
            _add_column(col.params.get("shift"), columns, seen)

        # when: {column: X, in: [...]} reads source column X
        when = col.params.get("when")
        if isinstance(when, dict):
            _add_column(when.get("column"), columns, seen)

    src_sec = m.raw.get("source") or {}
    for extra in ("group_by", "natural_key"):
        values = src_sec.get(extra)
        if isinstance(values, list):
            for c in values:
                _add_column(c, columns, seen)

    return columns


def quote_ident(name : str) -> str:
    """[name]. A name with an alias in front ('p.pDate', a column of the joined parent table) becomes p.[pDate]."""
    alias, dot, column = name.partition(".")
    if dot and alias.isidentifier():
        return f"{alias}.[{column.replace(']', ']]')}]"
    clean = name.replace("]", "]]")
    return f"[{clean}]"


def _source_table_sql(m : TableMapping) -> str:
    src_sec = m.raw.get("source") or {}
    schema = src_sec.get("schema", "dbo")
    table = m.src_table or src_sec.get("table")
    if not table:
        raise ValueError(f"Table '{m.name}' has no source table defined.")
    return f"{quote_ident(schema)}.{quote_ident(table)}"


def _join_sql(m : TableMapping) -> str:
    """The optional parent join of a source table (mapping key source.join), for a child table that holds only the
    parent's ID (for example ShiftRejectionDetails -> ShiftProductionDetails). The child is alias a, the parent p; a
    parent column is named 'p.<column>' everywhere in the mapping. LEFT JOIN: a child row without a parent is still read
    (its parent columns are NULL) and ends up in the exceptions report, never silently lost."""
    join = (m.raw.get("source") or {}).get("join")
    if not join:
        return ""
    schema = join.get("schema", (m.raw.get("source") or {}).get("schema", "dbo"))
    on = " AND ".join(f"a.{quote_ident(child)} = p.{quote_ident(parent)}" for child, parent in join["match"].items())
    return f" LEFT JOIN {quote_ident(schema)}.{quote_ident(join['table'])} AS p ON {on}"


def _from_sql(m : TableMapping) -> str:
    return f"{_source_table_sql(m)} AS a{_join_sql(m)}"


def _with_source_filter(m : TableMapping , where : str | None) -> str | None:
    """Adds the optional fixed row condition of the mapping (key source.filter, a SQL condition written in the mapping
    file, never user input) to the batch condition. It applies to every read of the source: the data, the row count and
    the date range, so a table that is split over several targets counts only its own rows. A child column of a joined
    table is written a.<column>."""
    fixed = (m.raw.get("source") or {}).get("filter")
    if not fixed:
        return where
    fixed = f"({str(fixed).strip()})"
    return f"{fixed} AND ({where})" if where else fixed


def _select_column(name : str , joined : bool) -> str:
    """One column of the SELECT. With a join every child column is qualified (both tables have an ID)."""
    if name.partition(".")[1] and name.partition(".")[0].isidentifier():
        return f"{quote_ident(name)} AS [{name}]"
    return f"a.{quote_ident(name)}" if joined else quote_ident(name)


def derived_columns(m : TableMapping) -> list[str]:
    return [c.params["name"] for c in m.columns if c.rule == "derived"]


def build_select_sql(m : TableMapping , where : str | None = None , ordered : bool = True) -> str:
    """SELECT of only the source columns the mapping needs. Derived columns (is_icd) are NOT selected:
    they are added to every batch in Polars (see add_is_icd).
    where   - optional SQL condition using ? placeholders (the batch windows)
    ordered - ORDER BY the natural key, so every run reads the rows in the same order"""
    joined = bool((m.raw.get("source") or {}).get("join"))
    columns = [_select_column(c, joined) for c in collect_source_columns(m)]
    cols_sql = ", ".join(columns) if columns else "*"
    sql = f"SELECT {cols_sql} FROM {_from_sql(m)}"

    where = _with_source_filter(m, where)
    if where:
        sql += f" WHERE {where}"

    if ordered:
        key = (m.raw.get("source") or {}).get("natural_key")
        if isinstance(key, list) and key:
            sql += " ORDER BY " + ", ".join(_select_column(c, joined).split(" AS ")[0] for c in key)

    return sql


def polars_dtype(desc) -> pl.DataType | None:
    """The Polars type of one result column, from the driver's cursor.description entry
    (name, python type, display size, internal size, precision, scale, nullable). None = unknown type: Polars infers it.
    The type comes from the database, not from the first rows, so a column that is NULL in a whole batch keeps its type."""
    py_type = desc[1] if len(desc) > 1 else None
    if py_type is bool:                                   # before int: bool is a subclass of int
        return pl.Boolean
    if py_type is int:
        return pl.Int64
    if py_type is float:
        return pl.Float64
    if py_type is str:
        return pl.String
    if py_type is datetime:                               # before date: datetime is a subclass of date
        return pl.Datetime("us")
    if py_type is date:
        return pl.Date
    if py_type is time:
        return pl.Time
    if py_type in (bytes, bytearray):
        return pl.Binary
    if py_type is Decimal:
        precision = desc[4] if len(desc) > 4 else None
        scale = desc[5] if len(desc) > 5 else None
        if isinstance(precision, int) and isinstance(scale, int) and 1 <= precision <= 38 and 0 <= scale <= precision:
            return pl.Decimal(precision, scale)
    return None


def frame_from_rows(rows : Sequence , col_names : list[str] , dtypes : list) -> pl.DataFrame:
    """A DataFrame from the rows the driver returned, built by column. zip(*rows) walks the rows in C code, so no
    tuple is made per row, and a column of known type is not scanned to find its type."""
    columns = list(zip(*rows))
    return pl.DataFrame([pl.Series(name, values, dtype=dtype)
                         for name, values, dtype in zip(col_names, columns, dtypes)])


def extract_batches(conn , m : TableMapping , where : str | None = None , params : Sequence = () ,
                    batch_size : int = 50_000 , icd_lookback_seconds : int | None = None ,
                    prod_icd_cycles : pl.DataFrame | None = None ,
                    down : DownAggregate | None = None) -> Iterator[pl.DataFrame]:
    """Read rows in chunks. A table with the derived column is_icd needs prod_icd_cycles (the candidate cycles):
    is_icd is computed here in the DataFrame by add_is_icd. A table with the down columns needs `down` (the sums of
    the down rows of the window): they are added to every chunk, and the keys with no production row follow as a last chunk."""
    in_frame = prod_icd_cycles is not None
    derived = derived_columns(m)
    if not in_frame and "is_icd" in derived_columns(m):
        raise ValueError(f"Table '{m.name}': the derived rule 'is_icd' needs prod_icd_cycles.")
    if down is None and any(c in derived for c in DOWN_COLUMNS):
        raise ValueError(f"Table '{m.name}': the down columns need the down rows of the window (down_aggregate).")
    sql = build_select_sql(m, where=where)
    cursor = conn.cursor()
    try:
        cursor.execute(sql, *params)

        col_names = [desc[0] for desc in cursor.description]
        dtypes = [polars_dtype(desc) for desc in cursor.description]     # None = not known, inferred per column
        first_schema : dict | None = None

        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                break

            df = frame_from_rows(rows, col_names, dtypes)

            # A column of unknown type that is entirely NULL in a later batch gets the Null type:
            # use the type of the first batch.
            if first_schema is None:
                first_schema = dict(df.schema)
            else:
                fix = {c: t for c, t in first_schema.items()
                       if df.schema[c] == pl.Null and t != pl.Null}
                if fix:
                    df = df.cast(fix)

            if in_frame:
                df = add_is_icd(df, prod_icd_cycles, icd_lookback_seconds or 0)
            if down is not None:
                df = down.apply(df)
            if "cn" in derived:
                df = add_cn(df)
            yield df

        if down is not None:                         # down rows whose key has no production row
            extra = down.leftover(collect_source_columns(m))
            if extra.height:
                if "cn" in derived:
                    extra = add_cn(extra)
                yield extra
    finally:
        cursor.close()


def count_source_rows(conn , m : TableMapping , where : str | None = None , params : Sequence = ()) -> int:
    sql = f"SELECT COUNT(*) FROM {_from_sql(m)}"
    where = _with_source_filter(m, where)
    if where:
        sql += f" WHERE {where}"

    cursor = conn.cursor()
    try:
        cursor.execute(sql, *params)
        row = cursor.fetchone()
        return int(row[0]) if row else 0
    finally:
        cursor.close()


# ----------------------------------------------------------------------------- time windows (autodata)

def generate_windows(start : datetime | None , end : datetime | None , days : int ,
                     include_null_window : bool = True) -> list[tuple[datetime | None, datetime | None]]:
    """Consecutive half-open windows [start, start + days) that cover every time from start to end.
    The first window starts at midnight of the start day. (None, None) is the extra 'time is NULL'
    window, so rows without a time are not lost."""
    if days < 1:
        raise ValueError("days must be at least 1")

    windows : list[tuple[datetime | None, datetime | None]] = []
    if start is not None and end is not None:
        first = datetime(start.year, start.month, start.day)
        step = timedelta(days=days)
        current = first
        while current <= end:               # a row exactly at 'end' falls into the window that starts at 'end'
            windows.append((current, current + step))
            current += step

    if include_null_window:
        windows.append((None, None))
    return windows


def source_time_range(conn , m : TableMapping , column : str) -> tuple[datetime | None, datetime | None]:
    """Smallest and largest value of the window column in the source (None, None for an empty table)."""
    sql = f"SELECT MIN({quote_ident(column)}), MAX({quote_ident(column)}) FROM {_from_sql(m)}"
    fixed = _with_source_filter(m, None)
    if fixed:
        sql += f" WHERE {fixed}"
    cursor = conn.cursor()
    try:
        cursor.execute(sql)
        low, high = cursor.fetchone()
        return low, high
    finally:
        cursor.close()


def occupied_spans(conn , m : TableMapping , column : str) -> list[tuple[datetime, datetime]]:
    """(earliest, latest) value of the window column for each calendar day that has rows in the source, oldest first.
    One query for the whole table. It lets a run leave out the windows that hold no rows (for example the hundreds of empty
    months between real data and one row dated far in the future) instead of visiting each of them. The spans of different
    days never overlap. Rows without a time are not part of it (they have their own window)."""
    col = quote_ident(column)
    where = f"{col} IS NOT NULL"
    fixed = _with_source_filter(m, None)
    if fixed:
        where = f"{fixed} AND {where}"
    cursor = conn.cursor()
    try:
        cursor.execute(f"SELECT MIN({col}), MAX({col}) FROM {_from_sql(m)} WHERE {where} GROUP BY CAST({col} AS date)")
        return sorted((low, high) for low, high in cursor.fetchall())
    finally:
        cursor.close()


def window_condition(column : str , start : datetime | None , end : datetime | None) -> tuple[str, tuple]:
    """(SQL condition, parameters) for one window. Half-open: column >= start AND column < end.
    (None, None) selects the rows where the column is NULL."""
    col = quote_ident(column)
    if start is None and end is None:
        return f"{col} IS NULL", ()
    return f"{col} >= ? AND {col} < ?", (start, end)


def list_machines(conn , m : TableMapping) -> list[str]:
    """The machines (column mc) that have rows, read once per run so the per-batch cycle query can seek per machine."""
    cursor = conn.cursor()
    try:
        cursor.execute(f"SELECT DISTINCT [mc] FROM {_source_table_sql(m)} WHERE [mc] IS NOT NULL")
        return sorted(str(r[0]) for r in cursor.fetchall())
    finally:
        cursor.close()


def extract_batch_prod_icd_cycles(conn , m : TableMapping , machines : Sequence[str] , start : datetime | None ,
                             end : datetime | None , lookback_seconds : int) -> pl.DataFrame:
    """The cycles (datatype 1, longer than their cycletime) that can contain a down row OWNED by the batch
    [start, end): the cycles that start in the batch, plus the cycles that started EARLIER and run into it
    (for example 00:00 to 07:00 when the batch starts at 06:00). The earlier ones are context only: they are used to
    flag the down rows and are never loaded again, because the batch that owns them (by sttime) loads them.

    No cycle that contains a down row can start before start - lookback (the lookback is the longest qualifying
    cycle), so the range [start - lookback - margin, end) is exact. One index seek per machine on (mc, sttime).
    (A row whose end time is before its start time cannot be loaded anyway, so it is not a concern here.)"""
    schema = {"mc": pl.String, "sttime": pl.Datetime, "ndtime": pl.Datetime}
    if start is None or end is None:                     # the 'time is NULL' batch: a NULL time is never inside a cycle
        return pl.DataFrame(schema=schema)
    seconds = int(lookback_seconds) + ICD_LOOKBACK_MARGIN_SECONDS
    sql = (f"SELECT [mc], [sttime], [ndtime] FROM {_source_table_sql(m)} WHERE [mc] = ? AND [datatype] = 1"
           f" AND [sttime] >= DATEADD(second, -{seconds}, ?) AND [sttime] < ?"
           " AND DATEDIFF_BIG(second, [sttime], [ndtime]) > [cycletime]")
    rows : list[tuple] = []
    cursor = conn.cursor()
    try:
        for machine in machines:
            cursor.execute(sql, machine, start, end)
            rows += [tuple(r) for r in cursor.fetchall()]
    finally:
        cursor.close()
    return pl.DataFrame(rows, schema=list(schema), orient="row", infer_schema_length=None) if rows else pl.DataFrame(schema=schema)


def add_is_icd(batch : pl.DataFrame , cycles : pl.DataFrame , lookback_seconds : int) -> pl.DataFrame:
    """Add the column is_icd (1 / 0), with exactly the rule of s_GetCockpitData: a down row (datatype 2) is an ICD when a
    cycle of the same machine, longer than its cycletime, starts before it and ends after it. A NULL time is never
    inside a cycle. Cycles never overlap in practice, but the join does not assume it: any containing cycle counts."""
    seconds = int(lookback_seconds) + ICD_LOOKBACK_MARGIN_SECONDS
    key = pl.col("mc").str.to_lowercase().str.strip_chars_end()                 # SQL Server compares text without case / trailing spaces
    down = (batch.with_row_index("_row")
            .filter((pl.col("datatype") == 2) & pl.col("sttime").is_not_null() & pl.col("ndtime").is_not_null())
            .select("_row", key.alias("_mc"), "sttime", "ndtime")
            .with_columns((pl.min_horizontal("sttime", "ndtime") - pl.duration(seconds=seconds)).alias("_low")))
    hits : list[pl.DataFrame] = []         # frames of "_row"; the row index type is UInt32 or UInt64 depending on the polars build
    if down.height and cycles.height:
        cycles = cycles.filter((pl.col("sttime") < down["sttime"].max()) & (pl.col("sttime") >= down["_low"].min()))
    if down.height and cycles.height:
        by_machine = cycles.select(key.alias("_mc"), pl.col("sttime").alias("_cst"), pl.col("ndtime").alias("_cnd"))                            .partition_by("_mc", as_dict=True)
        for (machine,), rows in down.partition_by("_mc", as_dict=True).items():
            mine = by_machine.get((machine,))
            if mine is not None:           # one machine at a time, so the join only needs the three range conditions
                hits.append(rows.join_where(mine.drop("_mc"), pl.col("_cst") < pl.col("sttime"),
                                            pl.col("ndtime") < pl.col("_cnd"), pl.col("_cst") >= pl.col("_low"))
                            .select("_row"))
    # An empty result takes its type from the same call that made `_row`; a fixed UInt32 here failed on a polars build whose
    # row index is UInt64 ("type UInt64 is incompatible with expected type UInt32" while joining the hits).
    flagged = pl.concat(hits).unique() if hits else down.select("_row").clear()
    return (batch.with_row_index("_row")
            .with_columns(pl.col("_row").is_in(flagged["_row"].implode()).cast(pl.Int64).alias("is_icd"))
            .drop("_row"))


CN_COLUMNS = ["Prod_Qty", "CO_StdMachiningTime", "CO_StdLoadUnload", "SubOperation"]


def add_cn(batch : pl.DataFrame) -> pl.DataFrame:
    """Add the derived column cn (ShiftProductionDetails -> shift_production_down_details):
        cn = Prod_Qty * (CO_StdMachiningTime + CO_StdLoadUnload) / SubOperation
    This is the live aggregation's SUM((std_cycletime / COALESCE(sub_operation, 1)) * part_count) for one summary row,
    where std_cycletime is the standard machining time plus the standard load/unload time (checked on the live rows of
    2026-11-13). A NULL or 0 SubOperation counts as 1. A NULL in a quantity or a standard time gives NULL.
    The live version leaves out parts made inside a planned downtime; this table has no count of them."""
    missing = [c for c in CN_COLUMNS if c not in batch.columns]
    if missing:
        raise ValueError(f"Derived rule 'cn' needs the source column(s) {missing} in the extract.")
    sub = pl.col("SubOperation").fill_null(1)
    sub = pl.when(sub == 0).then(1).otherwise(sub)
    cn = pl.col("Prod_Qty") * (pl.col("CO_StdMachiningTime") + pl.col("CO_StdLoadUnload")) / sub
    return batch.with_columns(cn.cast(pl.Float64).alias("cn"))


def compute_icd_lookback(conn , m : TableMapping) -> int:
    """Longest cycle (in seconds) that qualifies for is_icd: a datatype 1 row that ran longer than its cycletime.
    Measure it once per run on the real source; it bounds how far back a containing cycle can start."""
    sql = (f"SELECT MAX(DATEDIFF_BIG(second, [sttime], [ndtime])) FROM {_source_table_sql(m)} "
           "WHERE [datatype] = 1 AND DATEDIFF_BIG(second, [sttime], [ndtime]) > [cycletime]")
    cursor = conn.cursor()
    try:
        cursor.execute(sql)
        value = cursor.fetchone()[0]
        return int(value) if value is not None else 0
    finally:
        cursor.close()


def extract_reference_table(conn , table : str , columns : list[str] | None = None ,
                            schema : str = "dbo") -> pl.DataFrame:
    """Read a small table in one go (for example PredefinedDownCodeInfo)."""
    cols_sql = ", ".join(quote_ident(c) for c in columns) if columns else "*"
    sql = f"SELECT {cols_sql} FROM {quote_ident(schema)}.{quote_ident(table)}"

    cursor = conn.cursor()
    try:
        cursor.execute(sql)
        col_names = [desc[0] for desc in cursor.description]
        rows = cursor.fetchall()
    finally:
        cursor.close()

    if not rows:
        return pl.DataFrame(schema=col_names)

    return pl.DataFrame(
        [tuple(r) for r in rows],
        schema=col_names,
        orient="row",
        infer_schema_length=None,
    )


if __name__ == "__main__":
    from pipeline.mapping_config import load_mappings
    from pipeline.connections import source_connection

    ms = load_mappings()

    # Masters only: tables with date-window batching (autodata) are handled later.
    master_names = [n for n in ms.load_order if "batching" not in ms.tables[n].raw]

    mismatches = 0
    with source_connection() as conn:
        for name in master_names:
            tbl = ms.tables[name]
            expected = count_source_rows(conn, tbl)

            total = 0
            batches = 0
            for batch in extract_batches(conn, tbl):
                total += batch.height
                batches += 1

            status = "OK" if total == expected else "MISMATCH"
            if total != expected:
                mismatches += 1

            # Only counts are printed, never row values (employee_information holds passwords).
            print(f"{status:9s} {name:35s} source={expected:6d} read={total:6d} batches={batches}")

    print(f"\n{len(master_names)} tables checked, {mismatches} mismatches")
