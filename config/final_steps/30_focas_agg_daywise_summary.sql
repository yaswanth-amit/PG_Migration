-- requires: focas_agg_shiftwise_summary
-- focas_core.focas_agg_daywise_summary: built from the migrated focas_agg_shiftwise_summary.
-- The source has no daywise table, so the day row is the sum of the day's shift rows (owner's decision 2026-12-07).
-- The live procedure etl.load_focas_agg_daywise recomputes the times from the whole day's raw readings; the two can differ slightly.
--
-- Runs automatically as the last step of the migration, after focas_agg_shiftwise_summary and its target_time_sec step (20_...). A real run needs change control.
-- Repeating it is safe: a machine-day that exists is updated, not duplicated (unique index uq_focas_agg_daywise_summary).
--
--   start_time / end_time = the day's first shift start and last shift end (shift_details: from_day / from_time, to_day / to_time,
--                           counted from logical_date); total_time_sec = end_time - start_time, as the live procedure does
--   parts_count, power_on_time_sec, operating_time_sec, cut_time_sec, down_time_sec, target_time_sec = sum over the day's shifts
--   oee = 0 (the live procedure writes 0)

INSERT INTO focas_core.focas_agg_daywise_summary (
    logical_date, machine_iot_id, machine_id, start_time, end_time,
    parts_count, total_time_sec, power_on_time_sec, operating_time_sec, cut_time_sec,
    down_time_sec, target_time_sec, oee, updated_at
)
WITH shift_hours AS (
    SELECT s.logical_date,
           min(s.logical_date + sd.from_day + sd.from_time::time) AS day_start,
           max(s.logical_date + sd.to_day   + sd.to_time::time)   AS day_end
    FROM (SELECT DISTINCT logical_date, shift_id FROM focas_core.focas_agg_shiftwise_summary) s
    JOIN master_data.shift_details sd ON sd.shift_id = s.shift_id
    GROUP BY s.logical_date
)
SELECT ss.logical_date,
       ss.machine_iot_id,
       min(ss.machine_id),
       h.day_start,
       h.day_end,
       sum(ss.parts_count)::integer,
       extract(epoch FROM (h.day_end - h.day_start))::numeric,
       sum(ss.power_on_time_sec),
       sum(ss.operating_time_sec),
       sum(ss.cut_time_sec),
       sum(ss.down_time_sec),
       sum(ss.target_time_sec),
       0,
       LOCALTIMESTAMP
FROM focas_core.focas_agg_shiftwise_summary ss
JOIN shift_hours h ON h.logical_date = ss.logical_date
GROUP BY ss.logical_date, ss.machine_iot_id, h.day_start, h.day_end
ON CONFLICT (logical_date, machine_iot_id) DO UPDATE
SET machine_id          = EXCLUDED.machine_id,
    start_time          = EXCLUDED.start_time,
    end_time            = EXCLUDED.end_time,
    parts_count         = EXCLUDED.parts_count,
    total_time_sec      = EXCLUDED.total_time_sec,
    power_on_time_sec   = EXCLUDED.power_on_time_sec,
    operating_time_sec  = EXCLUDED.operating_time_sec,
    cut_time_sec        = EXCLUDED.cut_time_sec,
    down_time_sec       = EXCLUDED.down_time_sec,
    target_time_sec     = EXCLUDED.target_time_sec,
    oee                 = EXCLUDED.oee,
    updated_at          = EXCLUDED.updated_at;
