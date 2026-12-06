SELECT
    t.station_id,
    t.collected_at,
    t.level_m,
    t.flow_m3s,
    t.device_status,
    i.anomaly_flag
FROM telemetry AS t
LEFT JOIN inspection_records AS i
  ON i.station_id = t.station_id
 AND i.inspected_at = t.collected_at
WHERE t.collected_at BETWEEN :window_start AND :window_end
  AND t.station_id IN (:station_ids)
  AND t.level_m >= 1.65
  AND t.device_status <> 'maintenance'
ORDER BY t.station_id, t.collected_at;

