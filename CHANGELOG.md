# Changelog

## 1.2.0 (2026-12-21)

**Fixes from the pre-release review**
- `shift_time` (start part) now counts `from_day`, like the end part counts `to_day` and like `split_by_shift`: a shift that starts on
  the next day no longer gets a start one day too early. New test.
- `sql/create_target_role_postgres.sql`: the migration role gets USAGE on schema `utility` (`utility.get_logical_day` is called
  for every autodata run; without it the first run failed with "permission denied"), and on `migration` it no longer gets DELETE.
- The page keeps the typed database settings per browser session (a session provider and a per-thread override in
  `pipeline.connections`) instead of one process-wide global: a logout or test in one tab can no longer change the database
  another tab (or "Stop immediately") talks to.
- `.streamlit/config.toml` makes the page listen on localhost only, however it is started, with XSRF protection on.
- Sign-in passwords are stored as salted scrypt (`scrypt$N$r$p$salt$hash`). Old plain SHA-256 values in `.env` still work until the
  password is set again. Wrong passwords are counted for the whole page, not per browser tab: 5 wrong in 10 minutes lock sign-in for
  30 s, doubling to 5 min. The sign-in form clears the password after each try.
- Server, database and driver names typed on the Connect page may not contain `;`, `{`, `}` or control characters (they could add
  ODBC connection attributes).
- `VERSION` and the README now match this changelog; the README counts 50 mapped tables; the `main.py` exit codes list 5 and 6;
  `config/connections.yaml` (environment-variable names only, no secrets) stays tracked and is no longer listed in `.gitignore`.

**Python install on first start**
- `start_migration.bat` no longer stops when Python 3.11+ is missing: it asks, then installs Python 3.13 for the current user only
  (no administrator rights) with PATH added, and goes on to create `venv` and install the packages. The installer is taken from the
  folder `installers` if present (for a PC without internet), otherwise downloaded from python.org; it is run only when its digital
  signature is valid and belongs to the Python Software Foundation. Answering `n` shows the manual steps as before.

## 1.1.1 (2026-12-14)

**Text padding**
- Spaces at the start and end of every text value are removed before the rules run (SQL Server pads char/nchar columns, and
  stray spaces came from free text: supervisor_code ' ', alarm messages, rejection and down code names). Inner spaces, tabs and
  line breaks stay. Lookups also ignore padding on the master side, so 'VARIOUS DEFECT ' now matches 'VARIOUS DEFECT'.

**New table**
- `production_core.autodata_rejections` is now migrated from `dbo.AutodataRejections` (mapping `production_core/autodata_rejections.yaml`):
  ids resolved by interface id, rejection_code = the master's rejection_number, shift as its id, flag in lower case, default
  operator `pct`. `AutodataRejectionsBeforeMachining` has no target and is not migrated.

**Default operator**
- A blank or unknown operator is now replaced by the default operator `pct` (looked up by employee_id in employee_information, so
  its iot_id may differ per database) in shift_down_time_details, shift_production_down_details, shift_rejection_details,
  shift_rework_details and autodata. New lookup option `fallback_match: {employee_id: pct}`; the miss is still counted in the
  report. A run stops with a clear message if the `pct` row is not in the master.

**Help page**
- A "❓ Help" page for every role: the steps, what to check before Start, how to stop (gently or at once), how to read the result, what
  to do when something goes wrong, and where the logs and reports are. A Developer also gets the table and window options, the
  settings and the command line.

**Runs smoothly on any customer server**
- Pre-flight checks (`pipeline/preflight.py`, `python main.py preflight`, and a "Check this PC and the databases" panel on the
  Migrate page). Read-only: Python version, SQL Server ODBC driver, free memory and the chunk size that follows, disk space for
  logs; on the source its version, which mapped tables exist and the right to read; on the target its version, extensions, superuser
  login, the migration schema, every target schema and table, and the rights on them. A real run does the same checks first and
  refuses to start (exit code 6) when one fails; warnings are printed. `--skip-preflight` exists for support only.
- Retry with backoff (`pipeline/retry.py`). A window (or a table loaded in one piece) that fails with a deadlock (SQL Server 1205 /
  PostgreSQL), a lock timeout, SQL Server memory errors (701, 802, 8645, 8651), a source query timeout or a busy target table is
  tried again after 5, 10, 20 ... seconds (`MIGRATION_RETRY_ATTEMPTS` = 3 tries, `MIGRATION_RETRY_WAIT_S` = 5). Each try is a full
  rollback first, so nothing is loaded twice. Not repeated: data or mapping errors, permission errors and lost connections (the
  run stops and continues from its first unfinished window when started again). The Stop button also ends the waiting.
- Chunk size follows the machine (`pipeline/tuning.py`): below 4 GB of free memory the default chunk is 25,000, 10,000 or 5,000
  rows instead of 50,000. `MIGRATION_PROFILE=low|standard|auto`; `MIGRATION_BATCH_SIZE` and `--batch-size` always win.
- ODBC driver choice (`pipeline/odbc_driver.py`): a configured driver that is not installed is replaced by the best installed one
  (18, then 17 ...), with a log note; none installed gives a message saying what to install.
- Plain-language connection errors (`pipeline/error_hints.py`): login, host name, port, TLS certificate, pg_hba, memory, deadlock,
  rights, full disk, too many connections. Used by the Connect screen, the pre-flight report and the command line.
- Held-back limit (`MIGRATION_MAX_HELD_BACK_PERCENT`, off by default): a windowed table stops after the window that takes it above
  the limit; the finished windows stay.
- `MIGRATION_SOURCE_QUERY_TIMEOUT_S` limits one source query (0 = no limit). The target limits were already configurable.

**Faster "Checking the source tables"**
- The page counts the source tables reading without shared locks (READ UNCOMMITTED): the counts never wait for a writer and never block one.
  They only draw the page, so a count that is off by a row while the source is written to does no harm; a run counts again, exactly.
- One connection by default (gentle on an old PC or a small server). `MIGRATION_COUNT_WORKERS` (2 to 8) counts several tables at once
  on a machine with spare CPU and memory.
- A table that takes longer than 120 s, or cannot be counted, shows as unknown and is not skipped; the other tables go on.
- A progress line shows "N of 49 counted (last: <table>)" while it counts, and is gone afterwards.

**Empty windows are skipped**
- A windowed table no longer visits windows that hold no rows. Before a table starts, one query per side lists the days that have
  rows (source, and target); a window with none in either is left out (alarm_history had 555 windows because of one row dated 2070,
  almost all empty). Each visit cost a count, a table lock, a delete, a load and a commit.
- Kept: every window with source rows, every window that still has TARGET rows (its delete must clear them), and the window for rows
  without a time. If the lists cannot be read, nothing is left out. Windows are renumbered, so the page shows "window 3/12", and
  `--max-windows N` now means the first N windows that hold rows. Not changed: the check that the windows cover the whole table.

**Stop button that always works**
- The Live page's stop button no longer depends on the browser tab that pressed Start (it vanished after a reload, in another tab, for a
  run started from the command line, and during the first seconds). It now shows for any run that is going and is `running`.
- "Stop after the current window" writes a small `.stop` file next to the run's progress file. The run looks at it between windows and
  between tables, finishes the window or table it is in, and stops: the run ends `cancelled`, the unfinished table is marked skipped
  ("stopped by the operator after N of M windows"), final steps do not run, exit code 5. Pressing Start again continues from the
  first unfinished window. A table loaded in one piece finishes first (it is one transaction).
- "Stop immediately" (behind a confirmation tick) ends the run process by the process id in the progress file, also for a run this
  page did not start. The database rolls back the open window. Use it only when the gentle stop does not take effect.
- A stop request only works for a run that writes a progress file (the page always does; the command line needs `--progress-file`).

**Safer target connections**
- Every target connection now sets `application_name` (`tpm-migration`, `tpm-migration-tracker`, `tpm-migration-run-lock`, so a DBA can
  tell the tool's sessions apart in `pg_stat_activity`) and three limits: `lock_timeout` 30 s, `statement_timeout` 2 h and
  `idle_in_transaction_session_timeout` 30 min. Change them with `MIGRATION_LOCK_TIMEOUT_S`, `MIGRATION_STATEMENT_TIMEOUT_S` and
  `MIGRATION_IDLE_TX_TIMEOUT_S` (seconds, 0 = off). A wrong value stops the run before it connects.
- One run at a time: a run first takes a PostgreSQL advisory lock on the target database and refuses to start (exit code 4) when
  another run holds it. The server releases the lock when the run's connection ends, also after a crash. Nothing else is blocked.
  Do not put a transaction-pooling PgBouncer between the tool and PostgreSQL.

- Table lock: every table load (a first load, and every window) first takes `SHARE ROW EXCLUSIVE` on the target table, before the
  "target is empty" check or the window delete, and keeps it until its commit. Readers are not blocked; other writers wait. When the
  lock cannot be had within `lock_timeout` the load stops with "<table> is in use by another session ... Nothing was changed" and the
  run goes on with the next table. Stop any live service that writes to a migrated table while it runs. The table is also not vacuumed
  or altered during its own load (a short wait for autovacuum).

**Change: a windowed table can be run again without clearing it**
- Before, a windowed table (autodata, the shift tables, the FOCAS logs) refused to start from the first window when its target already
  held rows, so a full reload (Resume off) or a retry after a stale history needed a TRUNCATE. Now, when an earlier real run of this tool
  completed windows of the table, its rows are taken as its own: every window deletes its own dates and loads them again (a window is one
  transaction, so a failed window leaves the old rows, and a repeat gives the same result).
- Still refused, with a message that names the rows: rows that no window of a full reload would delete (dated before the first window, from
  the end of the last one on, or without a date when the table has no window for that), and rows in a table that no earlier run of this tool
  completed a window of (a live service, a test, a manual load): they would be deleted or stay mixed in without a trace.
- A resumed run (finished windows skipped) is unchanged. A rehearsal is unchanged.

**Migrate page: schema dropdown**
- The Developer's table list has a Schema dropdown (All schemas, or one schema with its table count). It only filters the list: it never
  ticks or unticks a table, tables that were ticked stay ticked while hidden, and "Select all" / "Clear" act on the shown tables.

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
