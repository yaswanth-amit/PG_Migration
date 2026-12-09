"""How a table may be loaded again: the methods, which of them a table allows, and the checks that keep a wrong choice out.

Three methods exist, and a table never offers more than it can do safely:

  first_load  Today's behaviour. The target table must be empty (or the table is skipped when it is already migrated).
  window      A table with a `batching` block: each date window is deleted and loaded again. Safe to repeat. The only
              method such a table has.
  upsert      A table that is NOT windowed and has a match key: rows whose key is already in the target are updated when
              something changed, new keys are inserted, everything else is left alone. Rows are never deleted.

The match key is written in the mapping (reviewed like the rest of it):

    load:
      match: [interface_id]      # target columns that identify a row; without it the target's own unique key is used
      upsert: false              # optional: forbids the upsert for this table

A table without a key has no upsert. There is no "replace all": nothing here empties a table.
Pure functions, no database: the command line, the runner and the page all ask the same questions.
"""
from pipeline.mapping_config import MappingSet, TableMapping

FIRST_LOAD = "first_load"
WINDOW = "window"
UPSERT = "upsert"
METHODS = (FIRST_LOAD, WINDOW, UPSERT)

METHOD_TEXT = {
    FIRST_LOAD: "Load once (skip when already migrated)",
    WINDOW: "Reload the date windows",
    UPSERT: "Update changed rows and add new ones",
}
METHOD_WARNING = {
    FIRST_LOAD: "",
    WINDOW: "Each window is deleted from the target and loaded again. Rows of the window that were not migrated "
            "(for example written by the live system) are removed too.",
    UPSERT: "Rows that exist in the target with the same key are overwritten when the source differs. "
            "Rows that are only in the target are kept.",
}


def is_windowed(m : TableMapping) -> bool:
    return "batching" in m.raw


def declared(m : TableMapping) -> dict:
    return m.raw.get("load") or {}


def written_columns(m : TableMapping) -> set[str]:
    """Target columns the migration writes (an 'omit' column is left to the database)."""
    return {c.dst for c in m.columns if c.dst and c.rule != "omit"}


def match_columns(m : TableMapping) -> list[str]:
    """The target columns that identify a row: `load.match` when the mapping declares it, otherwise the first unique
    key of the target. [] when there is none."""
    given = declared(m).get("match")
    if given:
        return [str(c) for c in given]
    unique = (m.raw.get("target") or {}).get("unique") or []
    return [str(c) for c in unique[0]] if unique and unique[0] else []


def upsert_problem(m : TableMapping) -> str | None:
    """Why this table has no upsert, or None when it has."""
    if is_windowed(m):
        return "the table is loaded in date windows"
    if declared(m).get("upsert") is False:
        return "the mapping forbids it (load: upsert: false)"
    match = match_columns(m)
    if not match:
        return "the mapping has no match key (add `load: match: [columns]`, reviewed by the team)"
    missing = [c for c in match if c not in written_columns(m)]
    if missing:
        return f"the match key column(s) {', '.join(missing)} are not written by the mapping"
    return None


def allowed_methods(m : TableMapping) -> list[str]:
    """The methods the page and the command line offer for this table, the default first."""
    if is_windowed(m):
        return [WINDOW]
    return [FIRST_LOAD] + ([UPSERT] if upsert_problem(m) is None else [])


def default_method(m : TableMapping) -> str:
    return allowed_methods(m)[0]


def validate_load_block(m : TableMapping) -> list[str]:
    """Mistakes in a `load:` block, for the mapping validation. Also stops a key that the target cannot match on."""
    block = m.raw.get("load")
    if block is None:
        return []
    where = f"Table '{m.name}': load"
    if not isinstance(block, dict):
        return [f"{where}: must be a block with `match` and/or `upsert`."]
    errors = [f"{where}: unknown setting '{k}' (known: match, upsert)." for k in block if k not in ("match", "upsert")]
    if "match" in block:
        match = block["match"]
        if not isinstance(match, list) or not match or not all(isinstance(c, str) and c for c in match):
            errors.append(f"{where}: match must be a list of target column names.")
        elif len(set(match)) != len(match):
            errors.append(f"{where}: match names a column twice.")
        else:
            missing = [c for c in match if c not in written_columns(m)]
            if missing:
                errors.append(f"{where}: match column(s) {', '.join(missing)} are not columns this mapping writes.")
    if "upsert" in block and not isinstance(block["upsert"], bool):
        errors.append(f"{where}: upsert must be true or false.")
    if is_windowed(m) and block:
        errors.append(f"{where}: a windowed table (it has `batching`) is always reloaded by window; remove the load block.")
    return errors


def validate_choices(ms : MappingSet , chosen : dict[str, str] , selected : set[str]) -> list[str]:
    """Check the method chosen for each table (table -> method). Tables without a choice get their default.
    The same rules run on the page, in main.py and in the runner, so a wrong choice cannot get through any door."""
    errors = []
    for name, method in sorted(chosen.items()):
        if name not in ms.tables:
            errors.append(f"'{name}' is not a mapped table.")
        elif name not in selected:
            errors.append(f"A load method is given for '{name}', but the table is not part of this run.")
        elif method not in METHODS:
            errors.append(f"'{name}': unknown load method '{method}' (use {', '.join(METHODS)}).")
        elif method not in allowed_methods(ms.tables[name]):
            m = ms.tables[name]
            why = upsert_problem(m) if method == UPSERT else f"this table is loaded with: {', '.join(allowed_methods(m))}"
            errors.append(f"'{name}': the method '{method}' is not allowed ({why}).")
    return errors


def method_for(ms : MappingSet , name : str , chosen : dict[str, str] | None) -> str:
    return (chosen or {}).get(name) or default_method(ms.tables[name])
