-- requires: focas_agg_hourwise_cycles, focas_agg_hourwise_summary
-- focas_agg_hourwise_summary.parts_count: the source has no part count, so it is the sum of parts_count of the hourwise cycles of the
-- same (logical_date, machine, shift, hour), as the live procedure etl.load_focas_agg_shiftwise writes it (owner's decision 2026-12-07).
-- Safe to repeat: it sets the same value again.
UPDATE focas_core.focas_agg_hourwise_summary s
   SET parts_count = c.parts
  FROM (SELECT logical_date, machine_iot_id, shift_id, hour_id, sum(parts_count)::integer AS parts
          FROM focas_core.focas_agg_hourwise_cycles
         GROUP BY 1, 2, 3, 4) c
 WHERE s.logical_date = c.logical_date AND s.machine_iot_id = c.machine_iot_id
   AND s.shift_id = c.shift_id AND s.hour_id = c.hour_id;
