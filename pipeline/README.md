# pipeline/ : the engine

No Streamlit and no UI code in here. Entry points: `runner.run_migration` (called by `main.py`) and `planner` (what can run, in which order).

| Stage | Files |
|---|---|
| **Configure** | `mapping_config.py` (YAML → `TableMapping`/`ColumnRule`), `mapping_overrides.py` (developer choices that fill gaps), `schema_adapt.py` (fit a mapping to the databases it meets), `connections.py` |
| **Plan** | `planner.py` (selection, dependencies, order), `batching.py` (date windows), `run_lock.py` (one run at a time) |
| **1 Extract** | `extract.py` (SELECT of the mapped columns, in chunks) |
| **2 Transform** | `transform.py` (main `transform_batch`, lookups, grouping) · `rules.py` (column rules) · `shifts.py` (shift-hour logic, `split_by_shift`) · `transform_types.py` (`TransformContext`, `TransformResult`) · `lookups.py` (lookup cache) · `merge_duplicates.py` · `down_aggregate.py` · `maxtime.py` |
| **3 Load** | `load.py` (COPY, exceptions report), `target_schema.py` (target columns, defaults, keys), `final_steps.py` (SQL run after all tables) |
| **Track** | `tracking.py` (`migration.*` tables), `progress.py` (live progress file), `log_setup.py` |
| **Checks** | `master_check.py` (`python main.py check-masters`) |

`runner.py` ties the stages together: per table, extract → transform → load → record; windowed tables loop over date windows and can
resume. Its helpers (`_run_plain_table`, `_run_window_table`, `_check_nothing_vanished`) are private to it.

Read order for a newcomer: `mapping_config.py` → `planner.py` → `runner.py` → `transform.py` → `rules.py` → `load.py`.
Details and how-tos: [docs/DEVELOPER_GUIDE.md](../docs/DEVELOPER_GUIDE.md).
