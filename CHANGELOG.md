# Changelog

## 1.1.0 (in progress, not released)

**Page layout**
- The pages (Migrate, Live progress, Mapping, History) are now a side bar with large items; it also shows the two databases, a
  "migration is running" note with a Watch button, Change connection and Log out. The top bar is gone from the main screen.
- Wider page (up to 1680 px), buttons fill their column; the table list is taller.
- Developer: one button per target schema on the Migrate page. It ticks every table of the schema and the tables they need from
  other schemas; the run keeps the dependency order.
- Draft rules: `mc`, `comp`, `opn`, `opr` are always copied to `machine_/component_/operation_/operator_interface_id` (`FIXED_COPIES`).

**Loading a table again without duplicates**
- New `pipeline/load_methods.py`: each table allows only what is safe: `first_load` (as before), `window` (tables with `batching`) or
  `upsert` (a table with a match key). The same check runs on the page, in `main.py` (`--method TABLE=METHOD`) and in the runner.
- New `pipeline/upsert.py`: COPY into a temporary staging table, then one UPDATE (only rows whose data really differs) and one INSERT
  (new keys). Never deletes, never overwrites ids or creation columns, refuses repeated or empty keys, one SHARE ROW EXCLUSIVE lock
  (readers are not blocked, lock_timeout applies), all in one transaction. Mapping key: `load: {match: [...]}`; `load: {upsert: false}` forbids it.
- Eight FOCAS event-log mappings now have a `batching` block (30-day windows on the event time): alarm_history, focas_cycle_details,
  focas_predictive_maintenance_history, focas_spindle_info, focas_tool_life_history, tool_offset_history, operator_message_info,
  program_upload_logs. `program_change_logs` stays as it was (its dedupe key has no time column): decision for the team.
- Migrate page: a "How it loads" column; the choice appears only for a ticked table that has one, resets when unticked, and a changed
  table needs the engineer to confirm. The Start card stays in view while the list scrolls.
- Match keys written for 18 masters and 3 FOCAS settings tables (the source's own identifier, e.g. `machine_information: [machine_id]`),
  so they can all be updated by a later run. Not available: `shift_details` (the QA source repeats shift ids: shift history is still
  open), `alarm_master`, `planned_down_times`, `plant_machine`, `scheduled_reports` (their identifier is not migrated): hover the
  "How it loads" cell to see why. All keys are for the team to review.
- Tests run real SQL on a throwaway PostgreSQL (`scratch_pg` fixture in tests/conftest.py; skipped when PostgreSQL is not installed).

**Code structure (no behaviour change)**
- `pipeline/transform.py` split: `rules.py` (column rules), `shifts.py` (shift-hour logic), `transform_types.py`; `ui/services.py` became the
  package `ui/services/` (common, database, catalog, launch, progress, files, display). Old import paths keep working.
- New `docs/DEVELOPER_GUIDE.md`, `pipeline/README.md`, `ui/README.md`; a docstring in every module.

**New: one run at a time, and limits on the target session**
- Every `run` first takes a PostgreSQL advisory lock (`pipeline/run_lock.py`) on its own connection and stops with exit code 4 when
  another run holds it (the page and the command line, or two people). The server releases it if the process dies. It blocks nothing else.
  It needs a direct (or session-pooled) connection to PostgreSQL, not a transaction-pooling PgBouncer.
- Target connections now set `application_name` (`tpm-migration`, `-tracker`, `-run-lock`) and `lock_timeout` 30 s,
  `statement_timeout` 2 h, `idle_in_transaction_session_timeout` 30 min. Change with `MIGRATION_LOCK_TIMEOUT_S`,
  `MIGRATION_STATEMENT_TIMEOUT_S`, `MIGRATION_IDLE_TX_TIMEOUT_S` (seconds, 0 = off).

**New: Schema mapping page (developer mode)**
- Pulls the tables and columns of both databases (read-only, names and types only). Three tabs: Overview (per mapped table: columns
  mapped / left out / undecided, type problems, health), Table columns (source → target map with a data-type check ✅ ⚠️ ⛔, the
  columns nobody maps, saved choices with YAML download, "Rehearse this table"), Tables not mapped (source tables nobody reads with a
  suggested target, target tables nobody fills, starter YAML draft for a pair).
- The starter draft is editable: every target column is a row where the source column, the rule and its details can be changed or set
  to (unmapped); the YAML is written again and each change is type-checked.
- The edited draft is validated as a whole after every change (type fit, cast type, lengths and precision, NULL into NOT NULL, required
  and key columns, lookups, a source used twice, unrelated names). ⛔ problems switch the YAML download off.
- New first tab ✏️ Map columns: the simple way to map. One row per target column with a big drop-down for the source column (or skip), a
  status icon and a plain message per row; the rule is chosen automatically (a lookup stays a lookup, copy/convert/yes-no by type), with
  "Show rule and details" for those who want it. Works on a table that is already mapped (rehearse only) and on a new table (starter YAML).
- Rehearse a changed mapping: A developer can change the source column, rule or details of any
  target column of a reviewed table; the change is validated and can be REHEARSED only (`main.py run --experiment FILE`, refused for
  `--mode real`). The reviewed YAML is never changed; the changed columns, who and when are saved under `logs/experiments/`.
- A ❓ Help tab explains each starter-draft rule (when it is used, an example line) and lists the lookups learned from the reviewed mappings.
- Nothing maps automatically (cross-database); a reviewed mapping is never changed, choices only fill gaps in `config/overrides`.
- The starter YAML draft follows the reviewed mappings (`ui/draft_rules.py` learns from them): ids they resolve through a lookup become
  lookups with `depends_on`, renames they use (UpdatedTS -> updated_at), conversions with the target type, `null_as` / fallback for NOT NULL
  targets, flags as `bool`, audit columns by convention (`updated_by`, `created_at`, `is_active`), keys from both databases, a `batching`
  hint for big tables. Checked on all 46 unmapped pairs of the QA databases: every draft is valid YAML.
- New `ui/schema_view.py` (logic) and `tests/test_schema_view.py`; 414 tests pass.

**New: FOCAS aggregation tables (`focas_core`)**
- Five new mappings: `focas_agg_shiftwise_summary`, `focas_agg_shiftwise_stoppages`, `focas_agg_runtime_data`,
  `focas_agg_hourwise_summary` (source `FocasWeb_HourwiseTimeInfo`) and `focas_agg_hourwise_cycles`. All load in 30-day windows on the
  source `Date`, look the shift up in `shift_details` by name (the source `ShiftID` is not used), and drop a row whose machine is not in
  `machine_information` (listed as `dropped_no_parent`).
- `focas_agg_shiftwise_summary`: `down_time_sec` is taken from the source `Stoppages` column with no threshold (owner's decision).
- `focas_agg_hourwise_cycles`: of two rows with the same key the one with a program name is kept; an empty `ProgramBlock` becomes NULL.
- `focas_agg_daywise_stoppages` is not migrated (no source, and no procedure loads it).

**New: batches are cut at the shift boundaries** (`target.split_by_shift`, used by `focas_agg_runtime_data` and `focas_agg_shiftwise_stoppages`)
- A batch that runs over a shift boundary becomes one part per shift, like the live procedure `etl.load_focas_agg_shiftwise`
  (05:30 - 20:30 with shifts at 06:00 / 14:00 / 22:00 gives three parts). Each part gets its own logical date, shift, start, end and length.
- The old source stored a crossing batch under two shifts; both copies give the same parts, so the repeat is listed as `duplicate_key`.
- The run's row check counts the rows the cutting adds (rows read + rows added = rows loaded + exceptions).

**New: final steps** (`config/final_steps/*.sql`, `pipeline/final_steps.py`)
- SQL files that the migration runs on the target after every table has loaded, in file-name order. A file starts with
  `-- requires: <tables>` and is skipped (and reported) when one of them was not migrated. A real run commits each step; a rehearsal rolls
  it back. A failing step is reported and the next one still runs; the run is then marked failed. `main.py` prints them under the table list.
- `10_` fills `focas_agg_hourwise_summary.parts_count` from the hourwise cycles; `20_` fills `focas_agg_shiftwise_summary.target_time_sec`
  from the hourwise cycles; `30_` builds `focas_agg_daywise_summary` as the sum of the day's shift rows (no source table exists; the live
  procedure recomputes the counter times from raw readings, so the two can differ slightly).

**New: program log tables (`focas_core`)**
- `program_change_logs` from `ParameterDetailsLog` (the only source table with PreviousData / ChangedData / ChangedAt / ChangedBy;
  `ParameterID` holds the program, e.g. `O5588()`). A repeat of (machine, program, previous, changed) is listed as `duplicate_key`,
  like the live function `upsert_program_change_logs`.
- `program_upload_logs` from `MachineProgramTransferDetails` (`Event` -> `event_type`). Repeats are loaded, like the live function.
- Both: an unknown machine is not loaded (`dropped_no_parent`); `IDD` is not migrated. The source `TPM_PGSQL` has 1 and 0 rows.
- `focas_predictive_maintenance_master` from `Focas_PredictiveMaintenanceMaster` (no dependencies; `created_at` = load time,
  `updated_at` NULL) and `focas_predictive_maintenance_history` from `Focas_PredictiveMaintenance` (machine looked up, unknown machine
  dropped). The history is copied one for one (the live "only when changed" filter is not applied) and
  `focas_predictive_maintenance_current` is not filled. The source `TPM_PGSQL` has 0 and 2 rows.
- `focas_tool_life_history` from `Focas_ToolLife` (12,540 rows in `TPM_PGSQL`). The machine is matched on `machine_id` (the source holds
  the name), component / operation on interface id; an unknown machine is dropped, an unknown component or operation keeps its
  interface id with a NULL iot id (most source rows: component `1000` is not in the master). Copied one for one;
  `focas_tool_life_current` is not filled.
- `alarm_history` and `operator_message_info`: one source table, `Focas_AlarmHistory` (149 rows in `TPM_PGSQL`), split on
  `AlarmGroupNo`: 9999 (operator messages) goes to `operator_message_info` (`alarm_no` / `alarm_group_no` as text), every other
  row to `alarm_history`, like `load_stg_alarms_to_alarm_history`. Repeats are dropped like the live `DISTINCT`; an unknown machine is dropped.
- `alarm_master` from `Focas_AlarmMaster` (0 rows in `TPM_PGSQL`): a plain copy of the 9 data columns, no dependencies; `updated_by` = `'pct'`.
- `alarm_category` from `Focas_AlarmCategory` (18 rows in `TPM_PGSQL`: the FANUC alarm types): `AlarmNo` -> `alarm_group_no`, `Name` -> `name`;
  no dependencies, `updated_by` = `'pct'`.
- `focas_cycle_details` from `Focas_CycleDetails` and `focas_programwise_target` from `Focas_ProgramwiseTarget` (both 0 rows in
  `TPM_PGSQL`). Both keep the machine name and look up the iot id (unknown machine dropped), and are unique on (machine, timestamp) and
  (machine, program): a repeat is listed as `duplicate_key`. In the programwise target a NULL `Target` / `Cycletime` becomes 0 (DDL default).
- `focas_spindle_info` from `Focas_SpindleInfo` (72,891 rows in `TPM_PGSQL`: machines CNC-01 and VMC-01, axes X / Z / Spindle, three rows per
  timestamp). Copied one for one (no unique key on the target); the decimals widen to numeric(18,4); an unknown machine is dropped.
- `mtb_alarm_master` from `MTB_AlarmMaster` (0 rows in `TPM_PGSQL`): plain copy, a NULL `IsCritical` becomes false, `updated_by` = `'pct'`.
- New lookup option `drop_null_key: true` (with `on_miss: drop`): a NULL key is dropped too, listed as `dropped_no_parent`. Used by
  `program_upload_logs`: a row without a machine master (unknown or NULL machine) is discarded (owner, 2026-12-08).
- `tool_offset_history` from `Focas_ToolOffsetHistory` (8 rows in `TPM_PGSQL`). The source keeps all four values of a row in
  `WearOffsetX/Z/R/T` (its `GeometryOffset*` columns are empty); the live service keeps a `Geom` / `Geometry` row in
  `geometry_offset_1..4`. So the four values go to `wear_offset_1..4` for a Wear row and to `geometry_offset_1..4` for a Geom / Geometry
  row (X, Z, R, T = 1, 2, 3, 4); `offset_type` empty or NULL becomes `UNKNOWN`, like the live loader. Copied one for one;
  `tool_offset_current` is not filled.
- New condition `when: {column: X, not_in: [..]}` for a rule (every other row, a NULL included), next to `in`.
- New mapping key `source.filter`: a fixed SQL condition written in the mapping file (child columns as `a.[Column]`). It is applied to
  every read of the source (data, row count, date range), so a table split over several targets counts only its own rows.

**Other mapping changes**
- `production_core.autodata`: a row whose machine is not in `machine_information` is no longer loaded (listed as `dropped_no_parent`).
- New mapping `config.planned_down_times`; the `tpmweb_efficiency_color_coding` mapping was removed.
- `target.dedupe_prefer` (`in_shift`, `first_by`): decides which copy of a repeated key is kept (available for any mapping).
- `requirements.txt`: `polars[rtcompat]` instead of `polars`, for PCs whose CPU lacks the newer instructions.
- 35 mappings; 380 tests.

**Not done yet / open**
- Nothing here has been run on a database; a real run needs testing and the normal change-control approval.
- Batches are cut with the current `shift_details` hours; source rows of 23 - 24 Nov used a 13:00 shift boundary.
- A batch cut into parts can land on the neighbouring 30-day window, where reloading that window may remove or duplicate it.
- The two TPM tables `analytics_historic.hourwise_cycles` and `hourwise_time_info` are not mapped yet.
- New rows added to the source after a table was migrated are not picked up unless the window is run again with resume off.

## 1.0.2

- Fix: a real migration started after a rehearsal in the same page session kept the rehearsal's "Only the first N windows" = 2, so
  it loaded only the first 2 windows of `autodata` and the shift tables (about 9% of a 1.8 million row source). Real and rehearsal
  now have their own value (real: 0 = all windows), and a real migration limited to some windows shows a warning before Start.
- The rehearsal choice is switched off on the page for now: the page always starts a real migration (`REHEARSAL_ENABLED = False` in
  `ui/pages/migrate.py` brings it back). The command line is unchanged: `python main.py run` is still a rehearsal by default.
- Fix: the Developer table list showed only the rows loaded according to the history, so it was blank before the first run. It now shows
  the rows in the source and in the target, counted in the databases themselves.
- Change: `plant_employee` no longer loads a row whose employee is not in `employee_information` (it is listed as `dropped_no_parent`);
  before, the row was loaded with an empty `employee_iot_id`.
- Fix: repeated keys in `shift_rejection_details` and `shift_rework_details` are merged by adding the quantity (like the live loader and
  like production), not dropped as `duplicate_key`.
- Fix: a blank work order or heat code (empty or spaces) now counts as '0' in all four shift tables, like a NULL, so the key is formed
  the way the live aggregation forms it (`coalesce` rule option `blank_as_null`; the down-time key match follows the same rule).

## 1.0.1

- Fix: `autodata` stopped with `SchemaError: type UInt64 is incompatible with expected type UInt32` (failed to vstack column `_row`)
  on a polars build whose row index is 64-bit. It happened only in a window that had at least one in-cycle downtime (ICD) hit.
  The ICD step no longer assumes the index type. Run `autodata` again on the PC where it failed.

## 1.0.0

First release for site engineers.

**Easy start**
- `start_migration.bat`: creates `venv` in the folder if it is missing, installs and checks the packages, asks for the sign-in
  passwords that are not set yet (stored as a hash in `.env`), and opens the page. `passwords` and `check` options.
- `requirements.txt` (packages) and `requirements-dev.txt` (tests), `.env.example`, `VERSION`, README quick start.

**Migration**
- 31 mapped tables: master data, `production_core.autodata`, and the shift tables of `analytics_historic`
  (`shift_down_time_details`, `shift_production_down_details`, `shift_rejection_details`, `shift_rework_details`),
  plus `planned_down_times`.
- Repeated keys in the two shift tables are merged instead of dropped, and a NULL part of a key no longer lets a duplicate through.
- Down-only rows (down time with no production row): measures 0, standard times, sub operation and machine hour rate from the masters.
- Rehearsal by default, rollback of everything, exceptions report for every row not loaded, resume by window, live progress page.

**Known limits**
- The down-only fills are covered by tests but have not been run on real data yet; a reload of `shift_production_down_details` is needed.
- The target tables must be empty before a real run; rows with a missing master (machine, component, operation, operator) are listed, not loaded.
- The production table's down columns are summed from every source down row, including the repeated ones; the down-time table keeps one.
- A real migration needs testing and the normal change-control approval first.
