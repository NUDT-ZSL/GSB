-- Generated view definitions. Materialized tables are maintained by lab_ops.

-- mv_course_type: 课程与实验类型的结束会话计数及耗材汇总
-- tolerance=900s cost_weight=1.0 budget=5.0
CREATE VIEW mv_course_type_source AS
SELECT
  s.course_id AS course_id,
  s.experiment_type AS experiment_type,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
WHERE c.enabled = 1
  AND s.end_ts IS NOT NULL
  AND s.status IN ('completed', 'aborted')
GROUP BY s.course_id, s.experiment_type;

-- mv_time_slot: 按小时时段、课程与实验类型聚合的完成会话
-- tolerance=600s cost_weight=2.0 budget=8.0
CREATE VIEW mv_time_slot_source AS
SELECT
  strftime('%Y-%m-%dT%H:00:00', s.start_ts) AS time_bucket,
  s.course_id AS course_id,
  s.experiment_type AS experiment_type,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
WHERE c.enabled = 1
  AND s.end_ts IS NOT NULL
  AND s.status = 'completed'
GROUP BY strftime('%Y-%m-%dT%H:00:00', s.start_ts), s.course_id, s.experiment_type;

-- mv_lab_neighbor: 实验台近邻组、实验台与运行状态的会话计数及耗材汇总
-- tolerance=1200s cost_weight=1.5 budget=4.5
CREATE VIEW mv_lab_neighbor_source AS
SELECT
  l.neighbor_group AS lab_neighbor,
  s.lab_id AS lab_id,
  s.status AS status,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
JOIN dim_lab l ON l.lab_id = s.lab_id
WHERE c.enabled = 1
  AND l.enabled = 1
  AND s.end_ts IS NOT NULL
GROUP BY l.neighbor_group, s.lab_id, s.status;
