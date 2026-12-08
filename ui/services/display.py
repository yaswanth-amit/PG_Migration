"""Labels and row builders for the screens, and the plan of which tables to run."""
from ui.services.common import DONE_STATUSES


# what the next run does with a table
SKIP, MIGRATE, CONTINUE, ATTENTION = "skip", "migrate", "continue", "needs a developer"


def plan_tables(names : list[str] , status : dict[str, dict] , counts : dict[str, dict] | None ,
                windowed : set[str]) -> dict[str, dict]:
    """What the next run should do with each table, decided from the rows that are really there.

      source has no rows                      -> skip (nothing to migrate)
      target has no rows                      -> migrate (even when the history says done: the target was cleared)
      target has rows, history says done      -> skip (already migrated)
      target has rows, a windowed table with history that is not done -> continue (resumes at its first
                                                 unfinished window)
      target has rows, anything else          -> needs a developer: the runner refuses to load into a table that
                                                 already holds rows, and there is no history to resume from.
    counts=None (the tables could not be counted) falls back to the history alone."""
    plan : dict[str, dict] = {}
    for name in names:
        row = status.get(name)
        done = bool(row) and row.get("status") in DONE_STATUSES
        if counts is None or name not in counts:
            plan[name] = {"action": SKIP if done else MIGRATE,
                          "reason": "per the history (the tables could not be counted)"}
            continue
        source, target = counts[name].get("source"), counts[name].get("target") or 0
        if counts[name].get("missing"):
            plan[name] = {"action": SKIP, "reason": "the source database has no such table (older design)"}
        elif source == 0:
            plan[name] = {"action": SKIP, "reason": "the source table is empty"}
        elif target == 0:
            plan[name] = {"action": MIGRATE, "reason": ("the history says done, but the target is empty (cleared)"
                                                        if done else "the target has no rows yet")}
        elif done:
            plan[name] = {"action": SKIP, "reason": "already in the target"}
        elif name in windowed and row:
            plan[name] = {"action": CONTINUE, "reason": "partly loaded: continues at its first unfinished window"}
        else:
            plan[name] = {"action": ATTENTION,
                          "reason": "the target already has rows but there is no completed run to continue from"}
    return plan


# ----------------------------------------------------------------------------- display helpers

STATUS_LABELS = {
    "completed": "✅ migrated",
    "completed_with_exceptions": "⚠️ migrated, some rows held back",
    "failed": "❌ failed",
}


def status_label(row : dict | None) -> str:
    if not row:
        return "— not migrated"
    return STATUS_LABELS.get(row.get("status"), str(row.get("status")))


def mapping_table_rows(ms , status : dict[str, dict]) -> list[dict]:
    """One row per table for the selection grid, in load order."""
    from pipeline.mapping_config import table_dependencies
    rows = []
    for position, name in enumerate(ms.load_order, start=1):
        m = ms.tables[name]
        schema = (m.raw.get("target") or {}).get("schema", "")
        rows.append({
            "order": position, "name": name,
            "source": f"{(m.raw.get('source') or {}).get('schema', 'dbo')}.{m.src_table}",
            "target": f"{schema}.{m.tgt_table}",
            "needs": sorted(table_dependencies(m)),
            "status": status_label(status.get(name)),
            "rows_loaded": (status.get(name) or {}).get("rows_loaded"),
            "windowed": "batching" in m.raw,
        })
    return rows


def window_progress(windows : list[dict]) -> tuple[int, int]:
    """(finished windows, total windows) for a progress bar."""
    finished = sum(1 for w in windows if w.get("status") in DONE_STATUSES)
    return finished, len(windows)
