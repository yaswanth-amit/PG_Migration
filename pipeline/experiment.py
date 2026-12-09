"""An EXPERIMENT mapping: the columns of one table as a developer changed them on the Schema Mapping page, for a REHEARSAL only.

The reviewed YAML is never edited. The page saves the changed columns to a file under logs/experiments/ (who, when, what) and
starts `main.py run --experiment <file>`. Here the file replaces the columns of that one table in memory, the mapping is checked
again, and the run goes on as a rehearsal: it is rolled back, and a real run with an experiment is refused.
"""
from datetime import datetime
from pathlib import Path

import yaml

from pipeline.mapping_config import BASE_DIR, ColumnRule, MappingSet, build_load_order, validate_mapping

EXPERIMENT_DIR = BASE_DIR / "logs" / "experiments"


def save_experiment(table : str , columns : list[dict] , user : str , changes : list[dict] | None = None ,
                    folder : Path | None = None) -> Path:
    """Write the changed columns of one table. `columns` = every column of the table as {dst, src, rule, **params};
    `changes` = what differs from the reviewed mapping (kept in the file as the record of who changed what)."""
    folder = folder or EXPERIMENT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"{table}_{stamp}.yaml"
    body = {"table": table, "saved_by": user, "saved_at": datetime.now().isoformat(timespec="seconds"),
            "purpose": "rehearsal only; the reviewed mapping is unchanged", "changes": changes or [], "columns": columns}
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(body, f, sort_keys=False, allow_unicode=True)
    return path


def load_experiment(path : Path | str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not data.get("table") or not isinstance(data.get("columns"), list):
        raise ValueError(f"{Path(path).name}: an experiment needs 'table' and a list of 'columns'.")
    return data


def apply_experiment(ms : MappingSet , data : dict) -> list[str]:
    """Replace the columns of one table with the experiment's. Returns the problems found (empty = applied).
    The mapping set is only changed when the checked table is valid."""
    name = data["table"]
    m = ms.tables.get(name)
    if m is None:
        return [f"Experiment: table '{name}' is not a mapped table."]
    columns = []
    for col in data["columns"]:
        params = {k: v for k, v in col.items() if k not in ("dst", "src", "rule")}
        columns.append(ColumnRule(dst=col.get("dst"), src=col.get("src"), rule=col.get("rule", "copy"), params=params))
    original = m.columns
    m.columns = columns
    errors = validate_mapping(m, set(ms.tables))
    if errors:
        m.columns = original
        return errors
    ms.load_order[:] = build_load_order(ms.tables)
    m.raw = {**m.raw, "experiment": {"saved_by": data.get("saved_by"), "saved_at": data.get("saved_at")}}
    return []
