"""Read-only reads of the two databases' structure: columns, whole-database catalogs, keys, row counts."""
from datetime import date
from ui.services.common import is_offline


def fetch_source_range(m) -> tuple[date | None, date | None]:
    """First and last day of the windowed table in the SOURCE (read-only), so the date boxes start on data.
    (None, None) when it cannot be read."""
    if is_offline():
        return None, None
    try:
        from pipeline import extract as ex
        from pipeline.connections import source_connection
        with source_connection() as conn:
            low, high = ex.source_time_range(conn, m, m.raw["batching"]["column"])
        return (low.date() if low else None), (high.date() if high else None)
    except Exception:                           # noqa: BLE001 - the page must keep working without the source
        return None, None


SOURCE_COLUMNS_SQL = """
SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE
FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION
"""


def fetch_source_columns(m) -> tuple[list[dict], str | None]:
    """Columns of the SOURCE table (read-only): name, type (with size), nullable."""
    if is_offline():
        return [], "offline mode: the database is not used"
    try:
        from pipeline.connections import source_connection
        schema = (m.raw.get("source") or {}).get("schema", "dbo")
        with source_connection() as conn:
            cur = conn.cursor()
            cur.execute(SOURCE_COLUMNS_SQL, (schema, m.src_table))
            rows = cur.fetchall()
        out = []
        for name, dtype, length, prec, scale, nullable in rows:
            if length and length > 0:
                shown = f"{dtype}({length})"
            elif length == -1:
                shown = f"{dtype}(max)"
            elif dtype in ("decimal", "numeric") and prec:
                shown = f"{dtype}({prec},{scale})"
            else:
                shown = dtype
            out.append({"name": name, "type": dtype, "type_text": shown, "nullable": nullable == "YES"})
        return out, None
    except Exception as e:                      # noqa: BLE001 - the page must keep working without the source
        return [], f"Cannot read the source database ({type(e).__name__})."


def fetch_target_columns(m) -> tuple[dict, str | None]:
    """Columns of the TARGET table (read-only) as TargetColumn objects."""
    if is_offline():
        return {}, "offline mode: the database is not used"
    try:
        from pipeline.connections import target_connection
        from pipeline.target_schema import read_target_schema
        schema = (m.raw.get("target") or {}).get("schema", "public")
        with target_connection() as conn:
            cols = read_target_schema(conn, schema, m.tgt_table)
            conn.rollback()
        return cols, None
    except Exception as e:                      # noqa: BLE001
        return {}, f"Cannot read the target database ({type(e).__name__})."


SOURCE_CATALOG_SQL = """
SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION,
       c.NUMERIC_SCALE, c.IS_NULLABLE
FROM INFORMATION_SCHEMA.COLUMNS c
JOIN INFORMATION_SCHEMA.TABLES t ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
WHERE t.TABLE_TYPE = 'BASE TABLE'
ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION
"""

SOURCE_ROWS_SQL = """
SELECT s.name, t.name, SUM(p.rows)
FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
GROUP BY s.name, t.name
"""


def source_type_text(dtype : str , length , prec , scale) -> str:
    """The type as a person reads it: nvarchar(50), decimal(18,2), int."""
    if length and length > 0:
        return f"{dtype}({length})"
    if length == -1:
        return f"{dtype}(max)"
    if dtype in ("decimal", "numeric") and prec:
        return f"{dtype}({prec},{scale})"
    return dtype


def fetch_source_catalog() -> tuple[dict | None, str | None]:
    """EVERY base table of the SOURCE database with its columns and an approximate row count (two read-only queries).
    {"schema.table" (lower case): {"schema", "name", "rows", "columns": [{name, type, type_text, nullable}]}}."""
    if is_offline():
        return None, "offline mode: the database is not used"
    try:
        from pipeline.connections import source_connection
        with source_connection() as conn:
            cur = conn.cursor()
            cur.execute(SOURCE_CATALOG_SQL)
            rows = cur.fetchall()
            cur.execute(SOURCE_ROWS_SQL)
            counts = {(a.lower(), b.lower()): int(n or 0) for a, b, n in cur.fetchall()}
        catalog : dict[str, dict] = {}
        for schema, table, name, dtype, length, prec, scale, nullable in rows:
            entry = catalog.setdefault(f"{schema}.{table}".lower(), {
                "schema": schema, "name": table, "rows": counts.get((schema.lower(), table.lower()), 0), "columns": []})
            entry["columns"].append({"name": name, "type": dtype, "type_text": source_type_text(dtype, length, prec, scale),
                                     "nullable": nullable == "YES"})
        return catalog, None
    except Exception as e:                      # noqa: BLE001 - the page must keep working without the source
        return None, f"Cannot read the source database ({type(e).__name__})."


TARGET_CATALOG_SQL = r"""
SELECT n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       a.attgenerated <> '' OR a.attidentity <> '', pg_get_expr(d.adbin, d.adrelid)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND n.nspname NOT LIKE 'pg\_%' AND n.nspname NOT LIKE '\_%' AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname, a.attnum
"""


def fetch_target_catalog() -> tuple[dict | None, str | None]:
    """EVERY base table of the TARGET database with its columns (one read-only query).
    {"schema.table": {"schema", "name", "columns": [{name, pg_type, nullable, generated, default}]}}."""
    if is_offline():
        return None, "offline mode: the database is not used"
    try:
        from pipeline.connections import target_connection
        with target_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(TARGET_CATALOG_SQL)
                rows = cur.fetchall()
            conn.rollback()
        catalog : dict[str, dict] = {}
        for schema, table, name, pg_type, nullable, generated, default in rows:
            entry = catalog.setdefault(f"{schema}.{table}".lower(), {"schema": schema, "name": table, "columns": []})
            entry["columns"].append({"name": name, "pg_type": pg_type, "nullable": bool(nullable),
                                     "generated": bool(generated), "default": default or ""})
        return catalog, None
    except Exception as e:                      # noqa: BLE001
        return None, f"Cannot read the target database ({type(e).__name__})."


SOURCE_PK_SQL = """
SELECT k.COLUMN_NAME
FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE k ON k.CONSTRAINT_NAME = tc.CONSTRAINT_NAME AND k.TABLE_SCHEMA = tc.TABLE_SCHEMA
WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY' AND tc.TABLE_SCHEMA = ? AND tc.TABLE_NAME = ?
ORDER BY k.ORDINAL_POSITION
"""


def fetch_pair_keys(source_schema : str , source_table : str , target_schema : str , target_table : str) -> dict:
    """Keys of ONE table pair for the starter draft (read-only): the source primary key and the target's unique keys, the
    primary key first. A side that cannot be read gives an empty list; the draft then says TODO."""
    out : dict = {"source_pk": [], "target_unique": []}
    if is_offline():
        return out
    try:
        from pipeline.connections import source_connection
        with source_connection() as conn:
            cur = conn.cursor()
            cur.execute(SOURCE_PK_SQL, (source_schema, source_table))
            out["source_pk"] = [r[0] for r in cur.fetchall()]
    except Exception:                           # noqa: BLE001
        pass
    try:
        from pipeline.connections import target_connection
        from pipeline.target_schema import UNIQUE_KEYS_SQL
        sql = UNIQUE_KEYS_SQL.replace("SELECT array_agg(a.attname ORDER BY k.ord) AS columns",
                                      "SELECT array_agg(a.attname ORDER BY k.ord) AS columns, bool_or(i.indisprimary) AS pk")                              .rstrip() + " ORDER BY bool_or(i.indisprimary) DESC, count(*)"
        with target_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (target_schema, target_table))
                out["target_unique"] = [list(r[0]) for r in cur.fetchall()]       # the primary key first
            conn.rollback()
    except Exception:                           # noqa: BLE001
        pass
    return out


def fetch_target_schemas(ms) -> tuple[dict | None, str | None]:
    """The columns of every MAPPED target table as TargetColumn objects, on one connection: {table name: {column: TargetColumn}}.
    A target table that does not exist gives an empty dict."""
    if is_offline():
        return None, "offline mode: the database is not used"
    try:
        from pipeline.connections import target_connection
        from pipeline.load import target_schema_name
        from pipeline.target_schema import read_target_schema
        out : dict[str, dict] = {}
        with target_connection() as conn:
            for name, m in ms.tables.items():
                try:
                    out[name] = read_target_schema(conn, target_schema_name(m), m.tgt_table)
                except Exception:                  # noqa: BLE001 - a missing table must not hide the others
                    conn.rollback()
                    out[name] = {}
            conn.rollback()
        return out, None
    except Exception as e:                      # noqa: BLE001
        return None, f"Cannot read the target database ({type(e).__name__})."


def range_has_data(start : date , end : date , low : date | None , high : date | None) -> bool:
    """False only when the chosen days are known to lie entirely outside the days that hold data."""
    if low is None or high is None:
        return True
    return start <= high and end >= low


def fetch_row_counts(ms , names : list[str] , side : str = "both") -> tuple[dict[str, dict] | None, str | None]:
    """The rows each table holds RIGHT NOW in the source and in the target, counted in the data tables themselves
    (read-only), never taken from the migration history: after the target was cleared the history still says
    'completed'. Returns ({table: {"source": n or None, "target": n}}, None), or (None, message) when it cannot
    be read (callers then fall back to the history). A missing target table counts as 0 rows.
    side='source' or 'target' counts one database only (the other value is then None / 0): the page counts the
    target often, because somebody may have cleared it, and the large source only now and then."""
    if is_offline():
        return None, "offline mode: the database is not used"
    try:
        from contextlib import ExitStack

        from psycopg import errors, sql
        from pipeline import extract as ex
        from pipeline.connections import source_connection, target_connection
        from pipeline.load import target_schema_name
        from pipeline.schema_adapt import source_table_exists
        counts : dict[str, dict] = {}
        with ExitStack() as stack:
            src = stack.enter_context(source_connection()) if side in ("both", "source") else None
            tgt = stack.enter_context(target_connection()) if side in ("both", "target") else None
            for name in names:
                m = ms.tables[name]
                missing, source, target = False, None, 0
                if src is not None:
                    missing = source_table_exists(src, m) is False
                    try:
                        source = 0 if missing else ex.count_source_rows(src, m)
                    except Exception:           # noqa: BLE001 - unknown source count: the table is not skipped on it
                        source = None
                if tgt is not None:
                    query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(target_schema_name(m), m.tgt_table))
                    try:
                        with tgt.transaction():     # a savepoint: a missing table must not end the session
                            target = int(tgt.execute(query).fetchone()[0])
                    except errors.UndefinedTable:
                        target = 0
                counts[name] = {"source": source, "target": target, "missing": missing}
            if tgt is not None:
                tgt.rollback()
        return counts, None
    except Exception as e:                      # noqa: BLE001 - the page must keep working without the databases
        return None, f"Cannot check the tables in both databases ({type(e).__name__})."
