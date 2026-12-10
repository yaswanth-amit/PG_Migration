# Changelog

## 1.1.0 (2026-12-10)

**New: batch size in `.env`**
- `MIGRATION_BATCH_SIZE` sets the rows read and loaded per chunk (1,000 to 1,000,000; default 50,000). `--batch-size` still wins.
  A value outside the range, or text, stops the run with a clear message.

**Faster source read**
- Each chunk is built by column with the types the database reports (cursor description), instead of one tuple per row and a scan of
  every row to infer types. A column that is NULL for a whole chunk keeps its type. A decimal column now has the database's
  precision (for example `Decimal(18,5)`, before it was inferred as 38).

**Changed: `focas_agg_shiftwise_stoppages` skips the whole-day copies**
- The source stores every stoppage twice: under its real shift and as a whole-day copy (`Shift` = `DAY`, `ShiftID` = 4). Only the
  real-shift rows are read (`source.filter`); the shift cutting rebuilds the full duration. This removes about 29,000 `duplicate_key`
  exceptions.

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
