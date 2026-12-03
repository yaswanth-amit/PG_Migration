# Changelog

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
