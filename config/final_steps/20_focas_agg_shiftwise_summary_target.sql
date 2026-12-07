-- requires: focas_agg_hourwise_cycles, focas_agg_shiftwise_summary
-- focas_agg_shiftwise_summary.target_time_sec: the sum of target_time_sec of the hourwise cycles of the same (logical_date, machine, shift),
-- as the live procedure etl.load_focas_agg_shiftwise writes it (owner's decision 2026-12-07). Safe to repeat.
UPDATE focas_core.focas_agg_shiftwise_summary s
   SET target_time_sec = c.target
  FROM (SELECT logical_date, machine_iot_id, shift_id, sum(target_time_sec) AS target
          FROM focas_core.focas_agg_hourwise_cycles
         GROUP BY 1, 2, 3) c
 WHERE s.logical_date = c.logical_date AND s.machine_iot_id = c.machine_iot_id AND s.shift_id = c.shift_id;
