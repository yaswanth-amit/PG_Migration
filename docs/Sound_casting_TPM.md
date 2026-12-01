# Sound_casting_TPM: migration report

Source `Sound_TPM` (SQL Server, local) to target `tpm_migration` (PostgreSQL, localhost:5433).
Run `0bb10529-4806-4684-84f9-0135ad52c49a`, real mode, 30 Nov 2026, 11:04:45 to 11:05:30 (**45 seconds**).

**Result: completed with exceptions.** 24 tables ran, none failed. 411,007 rows were loaded. 1,281 rows were held back.
Almost all of them are in one table (`shift_production_down_details`). The cause is master data, not a migration fault.

> Status of this document: the numbers come from the progress file, the run log, the exception reports and
> read-only queries on the source and the target after the run. Items marked **Not verified** are my reading, not a
> confirmed fact. Draft for the developers and DBA to review. It does not replace your change-control review.
> The same pipeline problems found on the first test database are listed in `MIGRATION_FINDINGS.md`.

---

## 1. Summary

| Item | Result |
|---|---|
| Tables mapped | 30 |
| Tables run | 24 (all finished, 22 clean and 2 with rows held back) |
| Tables not run | 6, because their source tables are empty (section 2) |
| Rows loaded | 411,007 |
| Rows held back | 1,281 (1 + 1,280) |
| Failed or blocked tables | 0 |
| Source design | Newer TPM design: only 1 table has missing columns (section 3) |
| Largest table | `autodata`, 158,093 rows, 17 seconds |

What needs attention:
1. `shift_production_down_details`: 1,280 rows held back because an operator, component or operation link has no match (section 5.1).
2. `shift_down_time_details`: 1 row held back as a duplicate (section 5.2).
3. Small lookup gaps in `plant_employee` and `scheduled_reports` (section 5.3).

---

## 2. Result table by table

| Table | Source rows | Loaded | Held back | Time | Status |
|---|---:|---:|---:|---:|---|
| down_category | 10 | 10 | 0 | 0 s | ok |
| employee_information | 207 | 207 | 0 | 0 s | ok |
| employee_roles_master | 15 | 15 | 0 | 0 s | ok |
| machine_information | 28 | 28 | 0 | 0 s | ok |
| plant_information | 1 | 1 | 0 | 0 s | ok |
| shift_details | 6 | 6 | 0 | 0 s | ok |
| tpmweb_efficiency_color_coding | 4 | 4 | 0 | 0 s | ok |
| component_information | 63 | 63 | 0 | 0 s | ok |
| down_code_information | 36 | 36 | 0 | 0 s | ok |
| efficiency_target | 38 | 38 | 0 | 0 s | ok |
| holiday_list | 28 | 28 | 0 | 0 s | ok |
| machine_control_information | 26 | 26 | 0 | 0 s | ok |
| machine_make_information | 26 | 26 | 0 | 0 s | ok |
| machine_module_settings | 28 | 28 | 0 | 0 s | ok, 5 columns left to default (section 3) |
| plant_employee | 221 | 221 | 0 | 0 s | ok, 17 links empty (5.3) |
| plant_groups | 28 | 4 | 0 | 0 s | ok, 28 rows become 4 groups by design |
| plant_machine | 27 | 27 | 0 | 0 s | ok |
| plant_machine_groups | 28 | 28 | 0 | 0 s | ok |
| shift_hour_definition | 24 | 24 | 0 | 0 s | ok |
| component_operation_pricing | 314 | 314 | 0 | 0 s | ok |
| scheduled_reports | 2 | 2 | 0 | 0 s | ok, 6 links empty (5.3) |
| autodata | 158,093 | 158,093 | 0 | 17 s | ok (5 of 5 windows) |
| shift_down_time_details | 183,653 | 183,652 | 1 | 14 s | held back (5.2), 15 of 15 windows |
| shift_production_down_details | 69,258 read | 68,126 | 1,280 | 12 s | held back (5.1), 14 of 14 windows |

`shift_production_down_details`: the source table has 53,816 rows. The migration reads 69,258, because it also adds a row for
every down-time key that has no production row (15,442 rows). This is by design.

**Tables mapped but not run.** The source tables are empty (0 rows), so there is nothing to migrate:
`company_information` (`company`), `customer_information` (`customerinformation`), `rejection_code_information`
(`rejectioncodeinformation`), `rework_information` (`Reworkinformation`), `shift_rejection_details` (`ShiftRejectionDetails`),
`shift_rework_details` (`ShiftReworkDetails`).

**Check in the target after the run** (read-only):

| Table | Target rows | Matches the loaded column |
|---|---:|---|
| autodata | 158,093 | yes |
| shift_down_time_details | 183,652 | yes |
| shift_production_down_details | 68,126 | yes |
| employee_information | 207 | yes |
| machine_information | 28 | yes |

The migration history of this run shows 22 tables completed and 2 completed with exceptions. `autodata` runs from
2026-08-26 00:00:51 to 2026-11-25 11:19:17.

---

## 3. What is missing in this source (mapped tables only)

**Columns.** I compared every mapping with the source's real columns. This is a newer design, and only one table has gaps:

| Table (source table) | Target columns left to their default | Missing source columns |
|---|---|---|
| machine_module_settings (machineinformation) | pp_enabled, help_request_enabled, atwoc_enabled, eshopx_enabled, program_transfer_enabled | PPEnabled, HelpRequestEnabled, AtwocEnabled, EshopxEnabled, ProgramTransferEnabled |

No `HeatCode`, `ShiftStart`, `ShiftEnd` or `UpdatedTS` gaps this time. That is why the shift tables loaded without the
duplicate-key trouble seen on the older database.

**Tables.** All source tables that our mapping reads exist in this database. Six of them are empty (section 2).

---

## 4. Warnings in the run log

| Log line | Meaning |
|---|---|
| `lookup misses: plant_employee.employee_iot_id = 17` | 17 rows loaded with an empty employee link (5.3). |
| `lookup misses: scheduled_reports.group_iot_id / machine_iot_id / shift_id = 2` each | Both rows loaded with three empty links (5.3). |
| `N window(s) are marked completed in the history but have no rows in the target: they will be loaded again` (autodata 30, shift_down_time_details 30, shift_production_down_details 29) | Harmless. The migration history still holds windows from earlier runs, but the target was cleared, so the pipeline loaded them again. The history has 6 runs in total. |

---

## 5. Rows held back, and why

A held-back row is not lost silently: it is listed in `reports/` with the reason, the column and the source key.
No row values are written there.

### 5.1 shift_production_down_details: 1,280 rows (1.8% of 69,258)

| Reason | Rows |
|---|---:|
| operation not found (`operation_iot_id` is required) | 845 |
| operator not found (`operator_iot_id` is required) | 302 |
| component not found (`component_iot_id` is required) | 133 |

These are counted by reason, and a row can fail for more than one reason. The windows with the most held rows are window 2
(653) and window 1 (257).

What I could check in the source:
- 198 of the 53,816 production rows use an operator that is not in `employeeinformation` (5 distinct operators).
- No production row uses a component that is missing from `componentinformation`, and every machine + component + operation
  combination exists in `componentoperationpricing`.
- In the down-time table, 1,007 of 183,653 rows use an operator that is not in the master, and 353 use a component that is
  not in the master.

**Reading (Not verified row by row):** most of the held rows probably come from the 15,442 rows the migration adds from
down-time keys that have no production row, because the down-time table has the larger gaps. The production table alone has
no component or pricing gaps.

Action (developers): add the 5 missing operators, and check the operators and components used in the down-time table. Then the
held rows need loading again. This is not automatic yet: a table already marked done is skipped by the next run.

### 5.2 shift_down_time_details: 1 row
- Reason: `duplicate_key` (window 4): the same date, shift, machine, component, operator, work order, heat code and start time as a row already loaded.
- **Not verified:** whether it is an exact copy. My check on the source (without the heat code) did not find another row with the
  same key, so the heat code or the way the values are compared may differ. A developer should look at the source record.

### 5.3 Empty links on rows that did load
- `plant_employee`: 17 rows have an empty `employee_iot_id`. Verified: 17 employee IDs in `PlantEmployee` are not in `employeeinformation`.
- `scheduled_reports`: both rows have an empty `group_iot_id`, `machine_iot_id` and `shift_id`. **Not verified:** the cause (probably a group,
  machine or shift that is not in the masters, or a blank value in the source).
- `autodata`: all 158,093 rows loaded. The operator and component links are complete (0 empty). 7 rows have an empty
  `operation_iot_id`. **Not verified:** which operations are missing.

I also checked the source directly for `autodata`: no row uses an operator or component interface id that is missing from the masters.
So `autodata` is fully linked here, unlike the first test database.

---

## 6. Sign-off checklist

1. Review section 5.1: add the missing operators, then reload the held rows. Agree who does it.
2. Look at the one duplicate row in section 5.2.
3. Check the 17 `plant_employee` and 6 `scheduled_reports` empty links with the customer's data owner.
4. The migration history has 6 runs from earlier tests. Clear it if you want a clean record for hand-over.
5. Keep the `logs/` and `reports/` folders for this run before you clear anything.
6. A real migration changes the customer's database, so testing and the normal change-control approval come first.
