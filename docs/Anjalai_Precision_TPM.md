# Migration findings: what went wrong, per table and column

First full test: source `Anjalai_Precision_TPM` (SQL Server, local) to target `tpm_migration` (PostgreSQL, localhost:5433).
Final run `81d81670-5086-4aa6-acd1-fdb8b8d04b04`, real mode, from an empty target, 28 Nov 2026, 16:01:26 to 16:18:55 (17 min 29 s).
Result: **completed with exceptions**. 26 tables ran, none failed. 6,056,142 rows were loaded.
Time: `autodata` took about 17 minutes (1,014 s, 30 windows); `shift_down_time_details` 19 s; `shift_production_down_details` 14 s; every master under 2 s.
An earlier run on the same source (15:39, before this one) failed in three tables and was used to find the problems in section 4.

Use this page as the checklist for the next databases. Section 0 shows what the mapping covers, section 5 says what
to do before and after each database.

> Status of this document: the numbers come from the progress file, the run log, the exception reports of the final run
> and read-only queries on the source and target after it. Items marked **Not verified** are my reading, not a confirmed fact.
> Draft for the developers and the DBA to review. It does not replace your change-control review.

---

## 0. What our mapping covers, and what it does not

The source database has **263 tables**. Our mapping reads **28** of them (30 target tables are mapped; two pairs share one source table, and some source tables are only used for lookups). **235 source tables are not in our mapping at all**: 98 of them hold rows, 137 are empty.

**Mapped tables, and what this source has for them**

| Mapped table | Source table | Source rows | Note |
|---|---|---:|---|
| company_information | company | 1 |  |
| customer_information | customerinformation | 12 |  |
| down_category | DownCategoryInformation | 9 |  |
| employee_information | employeeinformation | 94 |  |
| employee_roles_master | EmployeeRoles_Master | - | source table does not exist |
| machine_information | machineinformation | 37 |  |
| plant_information | PlantInformation | 1 |  |
| rejection_code_information | rejectioncodeinformation | 12 |  |
| rework_information | Reworkinformation | 0 | source empty, nothing to migrate |
| shift_details | shiftdetails | 4 |  |
| tpmweb_efficiency_color_coding | TPMWEB_EfficiencyColorCoding | 4 |  |
| component_information | componentinformation | 256 |  |
| down_code_information | downcodeinformation | 21 |  |
| efficiency_target | EfficiencyTarget | 119 |  |
| holiday_list | HolidayList | 0 | source empty, nothing to migrate |
| machine_control_information | MachineControlInformation | 35 |  |
| machine_make_information | machinemakeinformation | 35 |  |
| machine_module_settings | machineinformation | 37 |  |
| plant_employee | PlantEmployee | 71 |  |
| plant_groups | PlantMachineGroups | 24 |  |
| plant_machine | PlantMachine | 22 |  |
| plant_machine_groups | PlantMachineGroups | 24 |  |
| shift_hour_definition | ShiftHourDefinition | 32 |  |
| component_operation_pricing | componentoperationpricing | 14,112 |  |
| scheduled_reports | ScheduledReports | 1 |  |
| autodata | autodata | 5,851,338 |  |
| shift_down_time_details | ShiftDownTimeDetails | 165,493 |  |
| shift_production_down_details | ShiftProductionDetails | 23,903 |  |
| shift_rejection_details | ShiftRejectionDetails | 1 |  |
| shift_rework_details | ShiftReworkDetails | 0 | source empty, nothing to migrate |

**Source tables with rows that are NOT in our mapping.** Nothing from these is migrated. The team must decide for each customer whether the data is needed. I did not check what these tables hold or whether they matter.

Larger than 1,000 rows:

| Source table | Rows |
|---|---:|
| RawData | 5,082,437 |
| SmartDataErrorLog | 1,068,088 |
| FocasWeb_HourwiseTimeInfo | 377,136 |
| Focas_AlarmHistory | 356,050 |
| FocasWeb_HourwiseCycles | 317,610 |
| FocasWeb_ShiftwiseStoppages | 299,004 |
| PlannedDownTimes | 169,114 |
| FocasWeb_DownFreq | 125,798 |
| FocasWeb_ShiftwiseSummary | 102,550 |
| FocasWeb_FrequencyWiseData | 71,130 |
| ShiftAggTrail | 49,312 |
| FocasWeb_ShiftwiseCockpit | 39,579 |
| FocasWeb_Statistics | 34,111 |
| AuditTrail | 15,830 |
| TPMTrakLog | 5,365 |
| autodata_ICD | 4,055 |
| FocasWeb_RuntimeData | 2,300 |
| Focas_CycleDetails | 1,631 |
| MultiLingual | 1,178 |

Smaller (under 1,000 rows each): Focas_LiveData (910), DatabaseVersion (893), TempPlannedDownTimes (860), MultiLingual_MC (847), rptactualdata (833), processcapabilitydetails (677), Focas_ToolLife (539), tmpprocesscapabilitydetails (475), CockpitDefaults (223), rptonlinedata (193), Focas_PMCSignalMaster (167), ShopDefaults (165), ss_UserAccessDefault (148), ItemMaster (130), useraccessrights_Web (109), AutodataRejections (104), useraccessrights (91), TroubleShootingGuide (55), DrawingNoAuditDetails (51), CreateSchDuleTemp1 (41), rpttargetvsperformance (33), Focas_Defaults (31), Focas_UserDetails (31), onlinemachinelist (30), Autodata_MaxTime (28), FOCAS_OEE_MacroLocation (26), machinefinanceinformation (24), machineserviceinformation (24), productlist (24), ShiftHourTargets (24), FocasWeb_ShiftwiseRejection (23), MachineOnlineStatus (22), Focas_MachineModels (21), Focas_AlarmCategory (18), MachineAlarmInformation (17), rptproductionold (17), componetlistrept (14), UserPreferences (14), PM_Information (13), rptdowngraph (13), LoadSchedule (12), PowerCalculatorConstant (11), rptmchropnprcanalysis (10), controlconstants (9), Focas_MachineColorcode (9), Focas_PowerCalculatorConstants_AMS (9), Focas_ToolwiseMaxTimeDetails (9), processcapabilityheader (9), SPC_XBARRCONTROL (9), ControlInformation (8), ProgramHistory (8), Focas_RunDownTimeAggTrail (7), histogram (7), rbar (7), xbar (7), EventCategoryInformation (6), Focas_SpindleMaster_AMS (6), Focas_SpindleTrans_AMS (6), Focas_ToolLifeTemp (6), FocasWeb_RowHeader (6), productinfo (6), AutoDataAlarms (5), DeviceCategory (5), ScreenDetails_SSWL (5), AndonDefaults (3), HolidayShift (3), MODetails (3), PM_Category (3), AutodataDetails (2), ToolSequence (2), VendorWorkOrder (2), ItemsSentToVendor (1), MachineElectricalInfo (1), QualityRequestMaster (1), results (1), rptcomponentwise (1), rptdowngraphheader (1), rptproduction (1), SmartdataPortRefreshDefaults (1).

The other 137 unmapped tables are empty in this database and are not listed.

The list changes per database: every customer database carries different extra tables (customer-specific modules, report tables, logs). Run the same comparison on each new source before you call it fully migrated.

---


## 1. Result of the run, table by table

| Table | Source rows | Loaded | Held back | Status |
|---|---:|---:|---:|---|
| company_information | 1 | 1 | 0 | ok |
| customer_information | 12 | 12 | 0 | ok |
| down_category | 9 | 9 | 0 | ok |
| employee_information | 94 | 94 | 0 | ok |
| machine_information | 37 | 37 | 0 | ok |
| plant_information | 1 | 1 | 0 | ok |
| rejection_code_information | 12 | 12 | 0 | ok |
| shift_details | 4 | 4 | 0 | ok |
| tpmweb_efficiency_color_coding | 4 | 4 | 0 | ok |
| component_information | 256 | 256 | 0 | ok |
| down_code_information | 21 | 21 | 0 | ok |
| efficiency_target | 119 | 119 | 0 | ok |
| machine_control_information | 35 | 35 | 0 | ok |
| machine_make_information | 35 | 35 | 0 | ok |
| machine_module_settings | 37 | 37 | 0 | ok |
| plant_employee | 71 | 71 | 0 | ok, 66 links empty (3.3) |
| plant_groups | 24 | 1 | 0 | ok, 24 rows become 1 group by design |
| plant_machine | 22 | 22 | 0 | ok |
| plant_machine_groups | 24 | 22 | 2 | held back (3.2) |
| shift_hour_definition | 32 | 32 | 0 | ok, 8 links empty |
| component_operation_pricing | 14,112 | 14,050 | 116 | held back (3.1) |
| scheduled_reports | 1 | 1 | 0 | ok, 1 link empty |
| autodata | 5,851,338 | 5,851,337 | 1 | held back (3.4) |
| shift_down_time_details | 165,493 | 164,934 | 559 | held back (3.5) |
| shift_production_down_details | 32,961 read | 24,994 | about 8,500 | held back (3.6) |
| shift_rejection_details | 1 | 1 | 0 | ok |

Mapped but not run, and not failures:

| Table | Why |
|---|---|
| employee_roles_master | The source has no table `dbo.EmployeeRoles_Master` (an older design). |
| holiday_list | The source table `HolidayList` has 0 rows. |
| rework_information | The source table `Reworkinformation` has 0 rows. |
| shift_rework_details | The source table `ShiftReworkDetails` has 0 rows. |

Counts in the target after the run match the loaded column: autodata 5,851,337, shift_down_time_details 164,934,
shift_production_down_details 24,994, component_operation_pricing 14,050, migration history 26 tables done, 0 failed.

---

## 2. Columns this source does not have

This source is an older TPM design. A mapping rule whose source column is missing is left out, and the target
column gets its database default (or stays empty). The run log lists each one as `mapping adapted`. The list
below was made by checking every mapping against the source's real columns.

**Large history tables** (these matter most):

| Table (source table) | Target column left to its default | Missing source column |
|---|---|---|
| autodata (autodata) | kwh | KWH |
| | net_kwh | NetKWH |
| | serial_number | SerialNumber |
| | heat_code | HeatCode |
| | supervisor_code | SupervisorCode |
| | action_taken | ActionTaken |
| | is_modified | IsModified |
| shift_down_time_details (ShiftDownTimeDetails) | shift_start | ShiftStart |
| | shift_end | ShiftEnd |
| | heat_code | HeatCode |
| | kilowatt_hours | KWH |
| | exclude_from_target | ExcludeFromTarget |
| | action_taken | ActionTaken |
| | remarks | Remarks |
| shift_production_down_details (ShiftProductionDetails) | shift_start_time | ShiftStart |
| | shift_end_time | ShiftEnd |
| | heat_code | HeatCode |
| | kilowatt_hours | KWH |
| | spindle_run_time | SpindleRunTime |
| | energy_consumption | EnergyConsumption |
| | incentive_time | IncentiveTime |
| shift_rejection_details (ShiftRejectionDetails) | heat_code | HeatCode (on the parent production row) |
| shift_rework_details (ShiftReworkDetails) | heat_code | HeatCode (on the parent production row; table was empty) |

**Master tables**

| Table (source table) | Target column left to its default | Missing source column |
|---|---|---|
| machine_information | opr_red, opr_green | OPRRed, OPRGreen |
| machine_module_settings (machineinformation) | pp_enabled, help_request_enabled, atwoc_enabled, eshopx_enabled, program_transfer_enabled | PPEnabled, HelpRequestEnabled, AtwocEnabled, EshopxEnabled, ProgramTransferEnabled |
| rejection_code_information | rejection_description_hindi, rejection_description_in_seclang | RejDescriptionHindi, RejDescInSecLang |
| component_information | component_description_hindi | CompDescriptionHindi |
| down_code_information | exclude_from_target, down_threshold | ExcludeFromTarget, DownThreshold |
| component_operation_pricing | incentive_time | IncentiveTime |
| tpmweb_efficiency_color_coding | opr_green, opr_red | OPRGreen, OPRRed |

**`updated_at` (source `UpdatedTS`)** is missing in 13 tables: down_category, employee_information,
machine_information, rejection_code_information, rework_information, shift_details, component_information,
down_code_information, machine_module_settings, plant_groups, plant_machine, plant_machine_groups,
shift_hour_definition. This column is only a change timestamp.

**Table missing altogether:** `employee_roles_master` (source table `EmployeeRoles_Master`).

What it means: those target columns are empty or hold the default, for every row of this customer. Nothing
fails because of it, but the data is not there. A column that is NOT NULL with no default would stop the table
with a clear message; that did not happen in this run.

**Not verified:** whether a missing `ShiftStart` / `ShiftEnd` should have been filled in from the shift definition
instead (the mapping comment says old rows have no ShiftStart and uses `pDate` plus the shift's start time).
In this run those two target columns were left to their default. A developer should check.

---

## 3. Rows held back (not loaded), and why

A held-back row is never lost silently: it is listed in `reports/` with the reason, the column and the natural key.
No row values are written there.

### 3.1 component_operation_pricing: 116 rows
- Reason: `duplicate_key` (62 on the text ids, 54 on the iot ids): the same component + machine + operation appears more than once.
- Also 365 rows have no matching component. They loaded, but `component_iot_id` is empty. Cause (checked in the source): **6 component IDs** used in this table are not in `componentinformation`.
- Action: fix the master data (add the 6 components), and decide what to do with the repeats.

### 3.2 plant_machine_groups: 2 rows
- Reason: `dropped_no_parent` on `machine_iot_id`. The machines `CNC-28` and `CNC-29` (group `UNIT-2(NIGHOJE)`) are not in the machine master.
- Action: add the machines to the source, or accept leaving the links out.

### 3.3 plant_employee: 66 empty links (rows loaded)
- 66 employee IDs in `PlantEmployee` are not in `employeeinformation`, so `employee_iot_id` is empty (checked in the source).

### 3.4 autodata: 1 row
- Reason: `start_after_end` (`mst_time` later than `nd_time`). One source row has `msttime` 2025-11-01 02:39:18 and `ndtime` 02:10:21.
- Before the fix, this one row made Postgres reject the whole window of about 211,568 rows (error SQLSTATE 22000, see section 4).
- Action: a developer should look at the source record. It looks like a bad row.

### 3.5 shift_down_time_details: 559 rows
- Reason: `duplicate_key`. The unique key includes `heat_code`, which this source does not have, so rows that match on everything else are treated as copies. The first row stays.
- Checked for April 2024 only: the repeated rows in the source are exact copies (same end time, down code and down time).
  251 of 4,146 rows were held back that month (target 3,895).
- **Verified on the final run:** all 559 held rows each have another source row with the same key and the same end time, down code and down time. They are exact copies, so nothing real is lost.

### 3.6 shift_production_down_details: about 8,500 reasons, about 7,967 rows not loaded
A row can fail for more than one reason, so the reason counts add up to more than the rows not loaded.

| Reason | Rows | Cause |
|---|---:|---|
| operator not found (`operator_iot_id` required) | 6,007 | **28 operator IDs** used in the production rows are not in `employeeinformation` (5,513 of 23,903 source rows). |
| operation not found (`operation_iot_id` required) | 1,404 | The operation is missing from the pricing master, partly from 3.1. |
| duplicate key | 673 | No `HeatCode` to tell rows apart (as in 3.5). |
| component not found (`component_iot_id` required) | 420 | 66 source production rows use a component not in `componentinformation`. |

Action (developers): add the 28 operators and the missing components and operations to the masters, then the held rows need
loading again. This is **not** automatic yet: a table already marked done is skipped by the next run.

### 3.7 autodata: rows loaded, but with empty links (the largest gap in this migration)
All 5,851,337 rows loaded. The link columns are empty where the id used in `autodata` is not in the master table. This is checked
against the source: the counts below are exactly the empty links found in the target.

| Target column (empty link) | Rows | Share | Cause |
|---|---:|---:|---|
| `operator_iot_id` | 1,336,251 | 22.8% | The operator's interface id in `autodata.opr` is not in `employeeinformation`. Same gap as 3.6. |
| `component_iot_id` | 127,842 | 2.2% | The component's interface id in `autodata.comp` is not in `componentinformation`. |
| `operation_iot_id` | 209,599 | 3.6% | The machine + component + operation combination is not in `componentoperationpricing` (see 3.1). |

The original text ids stay in `component_interface_id` and `operation_interface_id`, so the links can be repaired later. There is
no stored operator id in the target for the operator gap. **Action (developers):** the missing operators and components need adding to
the masters first. After that, the empty links in `autodata` can be filled by a repair step. That step does not exist yet.

---

## 4. Problems we hit during the run, and what was changed in the pipeline

These are now fixed in the code. They are the same on every older source database, so expect them again.

| # | Problem | Seen as | Cause | Fix |
|---|---|---|---|---|
| 1 | A missing source table failed the table | `Invalid object name 'dbo.EmployeeRoles_Master'` (SQL Server 208) | The older source has no such table. | A missing source table is skipped as "not in source database" and does not count as a failure. |
| 2 | The progress card looked wrong (no total, no time left, odd percentage) | no "of N rows", no ETA | One table had no row count because its source table was missing. | The missing table counts as 0 rows, so all counts are known. |
| 3 | shift_production_down_details failed at once | `Invalid column name 'HeatCode', 'ShiftStart', 'ShiftEnd'` (207) | The down-time calculation always read those columns. | Key columns missing on either side now leave the key. |
| 4 | shift_down_time_details failed | `UniqueViolation` (SQLSTATE 23505) | `heat_code` was left to a constant default, so many rows looked identical, but the duplicate check skipped the key. | A column left to a constant default is taken out of the duplicate check; the copies are listed as `duplicate_key`. |
| 5 | autodata failed in window 19 | `DataException` (SQLSTATE 22000) | One row with `mst_time` after `nd_time`; the target column `cycletime_range` is generated as `tsrange(mst_time, nd_time)`. | The row is listed as `start_after_end`; the rest of the window loads. |
| 6 | The page said tables "need a developer" after the target was cleared | "tables already hold rows in the target" | The row counts were cached for 5 minutes. | The target count is now refreshed every 5 seconds. |

All 320 tests passed after these changes. The full re-run from an empty target is the real proof (see section 5).

---

## 5. For the next databases: checklist

**Before the run**
1. In the connect screen, test both connections. Note the source database name.
2. Check the source for missing tables and columns. Compare with section 2: the list changes per database.
3. Check which source tables are empty. They are skipped by design.
4. Clear the target database fully. The final run's history table shows 2 runs (the 15:39 run and the final one) because the `migration` schema was not cleared. Clear the data tables; clear the history too if you want a clean record.

**After the run: read these in order**
1. The result check on the Live progress page (100% or not). If not, which tables.
2. `logs/run_<id>.log`: search for `mapping adapted` (missing columns), `lookup misses` (links left empty), and `could not be loaded` (rows held back).
3. `reports/<table>_exceptions.csv`: the reason and key of every held-back row.
4. The counts in the "Check of both databases" panel (source rows against target rows).

**Where to look for each kind of problem**

| You see | It means | Who fixes it |
|---|---|---|
| `mapping adapted ... source column missing` | An older source lacks that column. Target left empty. | Developers decide if it matters. |
| `lookup misses` | An id is not in the master table. The row loads with an empty link. | Fix the master data in the source. |
| `null_in_not_null_column` | A required link has no match, so the row cannot load. | Fix the master data, then reload the table. |
| `duplicate_key` | Two rows look the same on the target's unique key. | Check whether they are pure copies. |
| `start_after_end` | A source row ends before it starts. | Check the source record. |
| `dropped_no_parent` | The parent row is not in the target. | Add the parent to the source. |
| Run status `failed` and a table `failed` | A real error. Send the support package to the developers. | Developers. |

**Open questions before the customer is signed off**
1. The 673 `duplicate_key` rows in shift_production_down_details: are they pure copies too? (The 559 in shift_down_time_details are verified.) **Not verified.**
2. Should `shift_start` and `shift_end` be derived for old data, not left to a default?
3. How are held-back rows reloaded, and the empty links in autodata repaired, after the masters are fixed? Today there is no automatic way.
4. The post-migration seed of `etl.shift_agg_trail` is still a proposal and needs DBA review.
5. Any run that changes a customer database needs the usual testing and change-control approval first.

Keep the `logs/` and `reports/` folders for each database before you clear the target. They were emptied after the
first test, which is why this page was rebuilt from the source and the target.
