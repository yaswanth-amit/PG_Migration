# TPM migration: SQL Server → PostgreSQL

**Version 1.2.0.** Copies the 50 mapped tables from SQL Server to PostgreSQL: the `master_data` tables (25), `production_core` (2, autodata
and autodata_rejections), the shift tables of `analytics_historic` (4) and the `focas_core` tables (19). One YAML file per table (`config/mappings/`) says where each target column comes from.
It is a plain copy with column mapping and lookups, plus a merge of repeated keys in the two shift tables (section 5).

> Anything that changes a production system needs testing and your normal change-control review first.
> Run a rehearsal (the command line default) before a real migration. The page has no rehearsal choice for now.

## Quick start

0. *(first time only)* keep this folder on a **short path** such as `C:\PG_migration`; Windows stops at 260 characters and the packages have long file names.
1. **Double-click `start_migration.bat`.** The first time it creates the folder `venv`, installs the packages (needs internet once),
   asks you to set the sign-in passwords, and opens the page in your browser. Later starts skip what is done.
2. **Sign in** with your role (Developer or Field Engineer) and its password.
3. **Connect:** type the SQL Server and PostgreSQL logins and press *Test connection*. The logins stay in memory and are never saved.
4. **Migrate:** pick the tables and press Start. **The page always runs a real migration** (the rehearsal choice is switched off on
   the page for now), so it needs the normal change-control approval, an empty target, and the target database name typed in.
   A rehearsal (everything runs and is rolled back) is still available on the command line: `python main.py run` without `--mode real`.

| Command | What it does |
|---|---|
| `start_migration.bat` | set up if needed, then open the page |
| `start_migration.bat passwords` | change the sign-in passwords |
| `start_migration.bat check` | only check Python, packages and the SQL Server ODBC driver |

Needs: Windows, Python 3.11 or newer, and the Microsoft ODBC Driver 17 or 18 for SQL Server (the page warns if it is missing).
If Python is missing, `start_migration.bat` offers to install Python 3.13 for your Windows user (no administrator rights), adds it to your PATH, then creates the `venv` folder. The installer is downloaded from python.org and runs only if it is signed by the Python Software Foundation. No internet: put `python-3.13.14-amd64.exe` in a folder `installers` next to the batch file.
No internet on the PC? Put the package files in a folder `wheels` next to the batch file and it installs from there.

*Diagrams are Mermaid. They show on GitHub and in the VS Code markdown preview.*

---

## 1. The pipeline in one picture

```mermaid
flowchart LR
    A[("SQL Server")] -->|"1 EXTRACT<br/>read rows in chunks"| B["DataFrame<br/>source columns"]
    B -->|"2 TRANSFORM<br/>map, look up, check"| C["DataFrame<br/>target columns"]
    C -->|"3 LOAD<br/>COPY in a transaction"| D[("PostgreSQL")]
    B -. "bad rows" .-> E["exceptions file<br/>with a reason"]
    C -. "counts" .-> F["migration.* tables<br/>logs, progress"]
```

Every table goes through the same three steps. Tables run in dependency order (parents before children).
A **rehearsal** does everything inside one transaction and rolls it back. A **real** run keeps the data.

---

## 2. Extract

SQL Server rows are read in chunks of 50,000 into a DataFrame. Only the columns the mapping uses are read.

Small tables are read in one go. The big table, `autodata`, is read in **windows of one logical month** (default).
A *logical day* starts when the first shift starts (for example 06:00), taken from `utility.get_logical_day`.
Fixed windows of N days (`--days N`, 15 in the mapping) are also possible.

**Terms used in this file:** a **window** is one time range of `autodata` (loaded in one transaction).
A **chunk** is the next 50,000 rows read from inside a window.

```
 window 1: 2026-10-01 06:00  ->  2026-11-01 06:00
 window 2: 2026-11-01 06:00  ->  2026-12-01 06:00      each window starts where the last one ended
```

* A row belongs to the window that contains its start time (`sttime`). No gaps, no overlaps.
  Rows with `sttime` NULL get one extra window, so no row is lost.
* The run stops if the windows miss any row (their total must equal the table's row count).

---

## 3. Transform

Each DataFrame goes through the rules of its YAML file: `copy`, `cast`, `trim`, `coalesce`, `map`, `lookup`, and so on.

* **Lookup:** a business id from the source (for example a machine code) is replaced by the target's `iot_id`,
  using the parent table already loaded in PostgreSQL.
* **Checks:** the value fits the target type, NOT NULL columns have a value, no duplicate key, the parent was found.
* A row that fails a check is **not dropped silently**. It goes to `reports/<table>_exceptions.csv` with a reason.
* After every table: `rows read = rows loaded + rows in the exceptions file`, or the run stops.

### How `is_icd` is solved for autodata

`autodata` has two kinds of rows: **cycles** (`datatype = 1`, a part being machined) and **downtimes** (`datatype = 2`).
A downtime is an **ICD** (in-cycle downtime) when it happens *inside* a cycle that ran longer than its own `cycletime`.

> **Rule:** downtime is ICD when a cycle of the **same machine**, with `duration > cycletime`,
> **starts before** the downtime starts and **ends after** the downtime ends.

SQL Server did this with a slow check per row. Here it is done in Polars, with **two frames** per window.
`prod_icd_cycles` means *production cycles that can hold an ICD*: the cycles that ran longer than their `cycletime`.

| Frame | What it holds | How it is read | How often |
|---|---|---|---|
| **Frame 1** `prod_icd_cycles` | Only the candidate cycles: `datatype = 1` and `duration > cycletime`. Columns `mc, sttime, ndtime`. Includes cycles that started *before* the window start and run into it. | `extract_batch_prod_icd_cycles(window_start, window_end)`: one query per machine, range `[window_start - lookback, window_end)` | **Once per window** |
| **Frame 2** `df` | The real rows to migrate (all `datatype`s): one chunk of up to **50,000 rows** of the window | `extract_batches`: `SELECT ... WHERE sttime >= window_start AND sttime < window_end`, read with `fetchmany(50000)` | **Repeated** until the window is finished |

`lookback` is the longest cycle that qualifies (measured once per run, `compute_icd_lookback`). No cycle that contains a
downtime can start earlier than `window_start - lookback`, so Frame 1 stays small but is still exact.

**Steps for one window:**

1. Read **Frame 1** (`prod_icd_cycles`) once.
2. Read the next chunk of up to 50,000 rows as **Frame 2** (`df`).
3. Call `add_is_icd(df, prod_icd_cycles)`. It checks each downtime row of `df` against the Frame 1 cycles of the same machine.
4. It returns `df` with the new `is_icd` column. Transform and load continue with that frame.
5. Go back to step 2 for the next chunk. Frame 1 is reused. When no rows are left, the window is done.

```mermaid
flowchart TD
    W["One window<br/>window_start .. window_end"]
    W --> F1["FRAME 1: prod_icd_cycles<br/>extract_batch_prod_icd_cycles<br/>(window_start, window_end)<br/>only cycles with duration > cycletime<br/>incl. cycles that began before window_start<br/>read ONCE per window"]
    W --> F2["FRAME 2: df<br/>extract_batches<br/>SELECT ... WHERE sttime in the window<br/>next 50,000 rows, all datatypes<br/>read again for every chunk"]
    F1 --> A["add_is_icd(df, prod_icd_cycles)"]
    F2 --> A
    A --> R{"downtime row (datatype = 2)<br/>inside a Frame 1 cycle<br/>of the same machine?"}
    R -->|yes| T["is_icd = 1"]
    R -->|no| N["is_icd = 0"]
    cyc["cycle rows (datatype = 1)<br/>are not tested"] --> N
    T --> OUT["returns Frame 2 with new column is_icd<br/>(same rows, same order)<br/>then transform and load<br/>next 50,000 rows: back to Frame 2<br/>(Frame 1 is reused)"]
    N --> OUT
```

Key points:

* `add_is_icd` takes both frames but **returns Frame 2** (the data rows) with the new `is_icd` column added.
  **Frame 1 is never changed and never loaded.** It is only used to look things up.
* Frame 1 is read once and reused for every 50,000-row chunk of the same window.
* Only downtime rows (`datatype = 2`) are tested. Cycle rows simply get `is_icd = 0`.

**Worked example.** Window 2 starts at 06:00. One cycle began before 06:00 and is still running, so it belongs to window 1
but is needed here. Machine M1:

```
 06:00 window_start
   |
 00:00 ================== 07:00     cycle C1  (cycletime 1 h, ran 7 h)   <- belongs to window 1
   |     06:45-06:50                downtime D1
   |        06:55-06:58             downtime D2
   |                07:01-07:04     normal cycle N1
   |                         09:00-09:20  downtime D3
   |                                10:00 ======== 10:30   cycle C2 (cycletime 10 min, ran 30 min)
   |                                           10:10-10:15  downtime D4
```

| Frame | Rows | Notes |
|---|---|---|
| **Frame 1: `prod_icd_cycles`** | C1, C2 | C1 is *borrowed* from window 1. It is used only to check, and is **never loaded again**. C2 belongs to window 2. |
| **Frame 2: `df`** (window 2 rows) | D1, D2, N1, D3, C2, D4 | The rows that are loaded. |

| Row in Frame 2 | Inside a Frame 1 cycle? | `is_icd` in the returned frame |
|---|---|---|
| D1 06:45-06:50 | yes, C1 (00:00-07:00) | **1** |
| D2 06:55-06:58 | yes, C1 | **1** |
| N1 (a cycle) | not tested | 0 |
| D3 09:00-09:20 | no | 0 |
| C2 (a cycle) | not tested | 0 |
| D4 10:10-10:15 | yes, C2 (10:00-10:30) | **1** |

Why a *borrowed* cycle is needed: without C1, D1 and D2 would look like ordinary downtimes. A cycle can start in one
window and its downtimes fall in the next one.

The result equals the original SQL rule. Checked on real data with windows of 7 minutes, 1 hour and 6 hours:
same flags, none missing, none extra.

---

## 4. Load

```mermaid
flowchart LR
    subgraph P["Normal table: one transaction"]
        direction TB
        P1["target must be empty"] --> P2["COPY all chunks"] --> P3["record the result"] --> P4(["COMMIT"])
    end
    subgraph W["autodata and the shift tables: one transaction per window"]
        direction TB
        W1["delete this window's rows"] --> W2["COPY the window"] --> W3["record the window"] --> W4(["COMMIT"])
    end
```

* A table or window is stored **completely or not at all**. Its result is recorded in the same commit, so the history can
  never say "done" for rows that were rolled back.
* Deleting a window first makes it **safe to repeat**. Resume skips windows finished earlier, but only if their rows are still in the target.
* If a table fails, the tables that depend on it are skipped. The others continue.
* Counts, times and errors go to `migration.*`, logs and `logs/progress_*.json` (the page reads this live). Never row values.

### autodata_maxtime

`production_core.autodata_maxtime` holds the latest row of each machine. It is **not read from SQL Server**.
While `autodata` loads, one global DataFrame (`pipeline/maxtime.py`) keeps one row per machine:

1. Every chunk that goes to the load is folded into the global frame (`update`): only `datatype` 1 and 2, the latest `nd_time` wins (tie: later `st_time`).
2. After the **last window**, the frame is inserted into `autodata_maxtime` (`write`): one row per machine.
3. A machine already in the table is replaced only when the new `nd_time` is not older, so a newer live row is never overwritten.
4. On a resumed run the skipped windows are not seen, so the frame is first filled from the `autodata` rows already in the target.

In a rehearsal the insert is rolled back with everything else.

---

## 5. The aggregation tables (`analytics_historic`)

The shift tables are the totals that the old SQL system built from `autodata` (the live Postgres service builds them the same way
with `etl.load_agg_prod_summary_from_autodata`). They are **not recomputed**: the migration copies the SQL Server rows and adds only
what the target needs. Each is read in windows of 30 days and loaded like `autodata` (one transaction per window, safe to repeat).

| Target table | Source | One row per | Window column |
|---|---|---|---|
| `shift_production_down_details` | `ShiftProductionDetails`, plus the down sums of `ShiftDownTimeDetails` (5.1) | date, shift, plant, group, machine, component, operation, operator, work order, heat code | `pDate` |
| `shift_down_time_details` | `ShiftDownTimeDetails` | the same key + start time | `dDate` |
| `shift_rejection_details`, `shift_rework_details` | `ShiftRejectionDetails`, `ShiftReworkDetails`, read with a join to their parent production row | the parent's key + the rejection or rework code | the parent's `pDate` |

Names are resolved to ids with lookups on the master tables (plant, group, machine, component, operator, shift, the operation in
`component_operation_pricing`). A missing shift start or end time is filled from `shift_details`.
`config.planned_down_times` (planned stops per machine) is a master data table and is migrated with them.

### 5.1 The down columns of the production table

`ShiftProductionDetails` has no down columns. `pipeline/down_aggregate.py` sums the rows of `ShiftDownTimeDetails` that share the
production key, per window, as the live procedure does:

| Column | Rule |
|---|---|
| `net_downtime` | sum of `DownTime` (already without the planned part) |
| `down_planned_downtime` | sum of `PDT` |
| `management_loss` | sum of `DownTime`, each capped at its `Threshold` when that is above 0, over `ML_Flag` rows |
| `management_loss_planned_downtime` | sum of `cap(DownTime + PDT) - cap(DownTime)` over `ML_Flag` rows |
| `operator_loss`, `operator_loss_planned_downtime` | sum of `DownTime`, sum of `PDT`, over rows with `prodeffy` and not `ThresholdfromCO` |
| `total_minor_downtime` | sum of `DownTime + PDT` over `PE_Flag` rows |

If the source down table has no `prodeffy` or `ThresholdfromCO` column (newer designs keep them only per down code), they are taken
from the down code master by `DownID`.

### 5.2 Repeated keys are merged, not dropped

The old system added to a row as data arrived, so one key can have 2 or 3 partial rows, and the target keeps one row per key. The
merge (`target.merge` in the mapping, `pipeline/merge_duplicates.py`) runs once per window, after all chunks are read. A NULL part
of a key (for example a group that is not in the master) counts as equal to another NULL; before, those repeats slipped past the
unique index and were loaded twice.

| Table | Mode | What happens to the copies of a key |
|---|---|---|
| `shift_production_down_details` | add | quantities, cycle times, rework counts, `cn` and planned downtime are **added**; max times take the greater, min times the lesser (0 and NULL ignored); the down columns are taken **once** (every copy already holds the key's total); master-derived columns (standard times, finished flag, price, owner, machine hour rate) must **agree**, otherwise the key is not merged: the first row loads and the others are listed as `merge_conflict`; everything else takes the newest non-NULL value |
| `shift_down_time_details` | replace | a repeat of the key and start time is the same down event: exact copies collapse into one row (the audit columns `updated_at` / `updated_by` are not compared); of copies that differ, the **newest** (later source ID) is kept, as the live loader's `ON CONFLICT DO UPDATE` does, and each older one is listed as `duplicate_replaced` |

### 5.3 Down-only rows

A key with down time but no production row (for example a down logged under an operator who made no parts that shift) becomes a
row with zero production, because the live table has such rows too. The source has no production row to copy, so:
* the measures are 0: max and min times, kilowatt hours, spindle run time, energy, repeat and dummy cycles;
* `sub_operation_number` comes from the operation's COP row, `machine_hour_rate` from `machine_information`;
* `standard_machining_time` = COP `machining_time`, `standard_load_unload_time` = COP `cycle_time - machining_time`
  (the live staging formula; the COP column `load_unload` is something else, do not use it);
* price, finished flag, incentive time, owner and critical flag stay NULL, and `updated_by` is `migration`.

A row read from SQL Server is never filled from a master: its values are copied as they are (`fill_from` in the mapping applies to
down-only rows only). The live procedure leaves most of these NULL on a down-only row, so a validator comparison will show such rows
as "only Postgres".

### 5.4 What is not loaded, and the checks

A row is not loaded when a required id has no master: the machine, component, operation (machine + component + operation in COP)
or operator. It is listed in `reports/` with the reason (`null_in_not_null_column` or `dropped_no_parent`), the column and the key,
never with values. Master rows must be added first; then the table is loaded again (a table already marked done is skipped).

After every table the run checks: `rows read = rows loaded + merged rows + rows listed as exceptions`. A row may only be missing
if it is explained. On the test source `TPM_01122026` a real run was compared with SQL Server (`docs/TPM_01122026_merge_run.md`):
the down-time table equals the source in rows and in down time in all 61 months, and in the production table every measure equals
the source in total and by month, with all 9,294 merged keys equal to the sum of their copies.

---

## 6. Run it

```
python main.py list                                    # tables, sources, targets, dependencies
python main.py plan --tables autodata                  # dependency check, no database used
python main.py run  --tables all                       # REHEARSAL (default): runs everything, rolls it back
python main.py run  --tables all --mode real --confirm-target <target database name>
streamlit run ui_app.py                                # the same, with a page
```
Useful options: `--from/--to` (logical days) · `--days N` (fixed windows instead of months) · `--no-resume` ·
`--max-windows 0` (all windows).

**Setup:** `start_migration.bat` does it (see the Quick start). By hand: `pip install -r requirements.txt`. For the command line,
passwords come from the environment variables named in `config/connections.yaml`, or from `.env` (in `.gitignore`; `.env.example`
shows the names). The page's sign-in passwords are stored in `.env` as a hash only. Use a dedicated migration login.
A DBA reviews `sql/migration_schema.sql` first. Tests: `pip install -r requirements-dev.txt`, then `python -m pytest -q`.

**Rules:** the target tables must be empty before a real run, and source rows must not change during it.
`autodata_ICD` is not migrated; `is_icd` is derived as in section 3.

**Duplicates:** no unique constraint is added to the target. Rows with the same key (`autodata`: `machine_iot_id` + `st_time`) are
removed from the data before the insert. The first row stays; the others go to the exceptions report as `duplicate_key`.
The two shift tables are different: the old system left several partial rows for one key, so repeats are **merged**, not dropped
(`target.merge` in the mapping, `pipeline/merge_duplicates.py`). `shift_production_down_details` adds the copies (quantities and times
are summed; copies whose master values disagree are listed as `merge_conflict`). `shift_down_time_details` keeps the newest of
differing copies (older ones are listed as `duplicate_replaced`). A NULL part of a key counts as equal to another NULL.
A key that has down time but no production row becomes a row with zero production; its measures are 0, and its standard times,
sub operation and machine hour rate come from the COP and machine masters.
**Open items:** production-size timing of the per-window cycle query is not measured yet.
