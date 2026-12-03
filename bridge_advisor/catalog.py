"""Fixed slow queries and hand-authored rewrite candidates."""

from __future__ import annotations

from .model import CandidateSpec, QuerySpec


def build_catalog() -> tuple[QuerySpec, ...]:
    """Return the deterministic query/candidate catalogue."""

    q001_sql = """SELECT c.bridge_id,
       p.sensor_type,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS sample_count
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-01'
  AND p.sensor_type = 'vibration'
  AND e.event_hour >= '2026-01-10T00:00:00'
  AND e.event_hour < '2026-01-20T00:00:00'
GROUP BY c.bridge_id, p.sensor_type
ORDER BY c.bridge_id, p.sensor_type;"""

    q001_push = """SELECT c.bridge_id,
       p.sensor_type,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS sample_count
FROM (SELECT component_id, bridge_id FROM components WHERE bridge_id = 'JZ-01') AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points WHERE sensor_type = 'vibration') AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, event_hour FROM sensor_events WHERE event_hour >= '2026-01-10T00:00:00' AND event_hour < '2026-01-20T00:00:00') AS e
  ON p.point_id = e.point_id
GROUP BY c.bridge_id, p.sensor_type
ORDER BY c.bridge_id, p.sensor_type;"""

    q001_projection = """SELECT c.bridge_id,
       p.sensor_type,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS sample_count
FROM (SELECT component_id, bridge_id FROM components) AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, event_hour FROM sensor_events) AS e
  ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-01'
  AND p.sensor_type = 'vibration'
  AND e.event_hour >= '2026-01-10T00:00:00'
  AND e.event_hour < '2026-01-20T00:00:00'
GROUP BY c.bridge_id, p.sensor_type
ORDER BY c.bridge_id, p.sensor_type;"""

    q001_aggregate = """WITH remote_aggregate AS (
  SELECT c.bridge_id,
         p.sensor_type,
         ROUND(AVG(e.value), 4) AS avg_value,
         COUNT(*) AS sample_count
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE c.bridge_id = 'JZ-01'
    AND p.sensor_type = 'vibration'
    AND e.event_hour >= '2026-01-10T00:00:00'
    AND e.event_hour < '2026-01-20T00:00:00'
  GROUP BY c.bridge_id, p.sensor_type
)
SELECT bridge_id, sensor_type, avg_value, sample_count
FROM remote_aggregate
ORDER BY bridge_id, sensor_type;"""

    q002_sql = """SELECT c.component_id,
       p.point_id,
       COALESCE(MAX(e.value), 0) AS peak_value
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
  AND e.event_hour >= '2026-01-05T00:00:00'
  AND e.event_hour < '2026-01-15T00:00:00'
GROUP BY c.component_id, p.point_id
ORDER BY c.component_id, p.point_id;"""

    q002_push = """WITH remote_or_branch AS (
  SELECT c.component_id,
         p.point_id,
         e.value,
         e.event_hour
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
)
SELECT component_id,
       point_id,
       COALESCE(MAX(value), 0) AS peak_value
FROM remote_or_branch
WHERE event_hour >= '2026-01-05T00:00:00'
  AND event_hour < '2026-01-15T00:00:00'
GROUP BY component_id, point_id
ORDER BY component_id, point_id;"""

    q002_projection = """SELECT c.component_id,
       p.point_id,
       COALESCE(MAX(e.value), 0) AS peak_value
FROM (SELECT component_id, component_type FROM components) AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, event_hour FROM sensor_events) AS e
  ON p.point_id = e.point_id
WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
  AND e.event_hour >= '2026-01-05T00:00:00'
  AND e.event_hour < '2026-01-15T00:00:00'
GROUP BY c.component_id, p.point_id
ORDER BY c.component_id, p.point_id;"""

    q002_aggregate = """WITH remote_aggregate AS (
  SELECT c.component_id,
         p.point_id,
         COALESCE(MAX(e.value), 0) AS peak_value
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
    AND e.event_hour >= '2026-01-05T00:00:00'
    AND e.event_hour < '2026-01-15T00:00:00'
  GROUP BY c.component_id, p.point_id
)
SELECT component_id, point_id, peak_value
FROM remote_aggregate
ORDER BY component_id, point_id;"""

    q003_sql = """SELECT c.component_id,
       SUM(CASE WHEN e.quality IS NULL THEN 1 ELSE 0 END) AS missing_quality,
       COUNT(*) AS event_count
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-03'
  AND p.sensor_type = 'strain'
  AND e.event_hour >= '2026-01-15T00:00:00'
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q003_push = """SELECT c.component_id,
       SUM(CASE WHEN e.quality IS NULL THEN 1 ELSE 0 END) AS missing_quality,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components WHERE bridge_id = 'JZ-03') AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points WHERE sensor_type = 'strain') AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, quality, event_hour FROM sensor_events WHERE event_hour >= '2026-01-15T00:00:00') AS e
  ON p.point_id = e.point_id
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q003_projection = """SELECT c.component_id,
       SUM(0) AS missing_quality,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components WHERE bridge_id = 'JZ-03') AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points WHERE sensor_type = 'strain') AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, event_hour FROM sensor_events WHERE event_hour >= '2026-01-15T00:00:00') AS e
  ON p.point_id = e.point_id
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q003_aggregate = """WITH remote_aggregate AS (
  SELECT c.component_id,
         SUM(CASE WHEN e.quality IS NULL THEN 1 ELSE 0 END) AS missing_quality,
         COUNT(*) AS event_count
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE c.bridge_id = 'JZ-03'
    AND p.sensor_type = 'strain'
    AND e.event_hour >= '2026-01-15T00:00:00'
  GROUP BY c.component_id
)
SELECT component_id, missing_quality, event_count
FROM remote_aggregate
ORDER BY component_id;"""

    q004_sql = """SELECT c.bridge_id,
       SUM(e.value) AS total_value,
       COUNT(*) AS event_count
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-04'
  AND p.sensor_type = 'strain'
  AND e.quality IS NOT NULL
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q004_push = """SELECT c.bridge_id,
       SUM(e.value) AS total_value,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components WHERE bridge_id = 'JZ-04') AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points WHERE sensor_type = 'strain') AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, quality FROM sensor_events WHERE quality IS NOT NULL) AS e
  ON p.point_id = e.point_id
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q004_projection = """SELECT c.bridge_id,
       SUM(e.value) AS total_value,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components) AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, quality FROM sensor_events) AS e
  ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-04'
  AND p.sensor_type = 'strain'
  AND e.quality IS NOT NULL
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q004_aggregate = """WITH remote_aggregate AS (
  SELECT c.bridge_id,
         SUM(e.value) AS total_value,
         COUNT(*) AS event_count
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE c.bridge_id = 'JZ-04'
    AND p.sensor_type = 'strain'
    AND e.quality IS NOT NULL
  GROUP BY c.bridge_id
)
SELECT bridge_id, total_value, event_count
FROM remote_aggregate
ORDER BY bridge_id;"""

    q005_sql = """SELECT e.event_hour,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS event_count
FROM sensor_events AS e
WHERE e.event_hour >= '2026-01-01T00:00:00'
  AND e.event_hour < '2026-01-15T00:00:00'
GROUP BY e.event_hour
ORDER BY e.event_hour;"""

    q005_push = """SELECT e.event_hour,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS event_count
FROM (SELECT event_hour, value FROM sensor_events WHERE event_hour >= '2026-01-01T00:00:00' AND event_hour < '2026-01-15T00:00:00') AS e
GROUP BY e.event_hour
ORDER BY e.event_hour;"""

    q005_projection = """SELECT e.event_hour,
       ROUND(AVG(e.value), 4) AS avg_value,
       COUNT(*) AS event_count
FROM (SELECT event_hour, value FROM sensor_events) AS e
WHERE e.event_hour >= '2026-01-01T00:00:00'
  AND e.event_hour < '2026-01-15T00:00:00'
GROUP BY e.event_hour
ORDER BY e.event_hour;"""

    q005_aggregate = """WITH remote_aggregate AS (
  SELECT e.event_hour,
         ROUND(AVG(e.value), 4) AS avg_value,
         COUNT(*) AS event_count
  FROM sensor_events AS e
  WHERE e.event_hour >= '2026-01-01T00:00:00'
    AND e.event_hour < '2026-01-15T00:00:00'
  GROUP BY e.event_hour
)
SELECT event_hour, avg_value, event_count
FROM remote_aggregate
ORDER BY event_hour;"""

    q006_sql = """SELECT c.bridge_id,
       COUNT(DISTINCT p.point_id) AS point_count,
       COUNT(*) AS event_count
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-05'
  AND p.active = 1
  AND e.event_hour >= '2026-01-01T00:00:00'
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q006_push = """SELECT c.bridge_id,
       COUNT(DISTINCT p.point_id) AS point_count,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components WHERE bridge_id = 'JZ-05') AS c
JOIN (SELECT point_id, component_id, active FROM measurement_points WHERE active = 1) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, event_hour FROM sensor_events WHERE event_hour >= '2026-01-01T00:00:00') AS e
  ON p.point_id = e.point_id
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q006_projection = """SELECT c.bridge_id,
       COUNT(DISTINCT p.point_id) AS point_count,
       COUNT(*) AS event_count
FROM (SELECT component_id, bridge_id FROM components) AS c
JOIN (SELECT point_id, component_id, active FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, event_hour FROM sensor_events) AS e
  ON p.point_id = e.point_id
WHERE c.bridge_id = 'JZ-05'
  AND p.active = 1
  AND e.event_hour >= '2026-01-01T00:00:00'
GROUP BY c.bridge_id
ORDER BY c.bridge_id;"""

    q006_aggregate = """WITH remote_aggregate AS (
  SELECT c.bridge_id,
         COUNT(DISTINCT p.point_id) AS point_count,
         COUNT(*) AS event_count
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE c.bridge_id = 'JZ-05'
    AND p.active = 1
    AND e.event_hour >= '2026-01-01T00:00:00'
  GROUP BY c.bridge_id
)
SELECT bridge_id, point_count, event_count
FROM remote_aggregate
ORDER BY bridge_id;"""

    q007_sql = """SELECT c.component_id,
       COALESCE(SUM(e.value), 0) AS total_value,
       COUNT(*) AS event_count
FROM components AS c
JOIN measurement_points AS p ON c.component_id = p.component_id
JOIN sensor_events AS e ON p.point_id = e.point_id
WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
  AND e.quality IS NULL
  AND e.event_hour >= '2026-01-01T00:00:00'
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q007_push = """SELECT c.component_id,
       COALESCE(SUM(e.value), 0) AS total_value,
       COUNT(*) AS event_count
FROM (SELECT component_id, component_type FROM components) AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, value, event_hour FROM sensor_events WHERE quality IS NULL AND event_hour >= '2026-01-01T00:00:00') AS e
  ON p.point_id = e.point_id
WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q007_projection = """SELECT c.component_id,
       0 AS total_value,
       COUNT(*) AS event_count
FROM (SELECT component_id, component_type FROM components) AS c
JOIN (SELECT point_id, component_id, sensor_type FROM measurement_points) AS p
  ON c.component_id = p.component_id
JOIN (SELECT point_id, quality, event_hour FROM sensor_events WHERE event_hour >= '2026-01-01T00:00:00') AS e
  ON p.point_id = e.point_id
WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
  AND e.quality IS NULL
GROUP BY c.component_id
ORDER BY c.component_id;"""

    q007_aggregate = """WITH remote_aggregate AS (
  SELECT c.component_id,
         COALESCE(SUM(e.value), 0) AS total_value,
         COUNT(*) AS event_count
  FROM components AS c
  JOIN measurement_points AS p ON c.component_id = p.component_id
  JOIN sensor_events AS e ON p.point_id = e.point_id
  WHERE (c.component_type = 'girder' OR p.sensor_type = 'acceleration')
    AND e.quality IS NULL
    AND e.event_hour >= '2026-01-01T00:00:00'
  GROUP BY c.component_id
)
SELECT component_id, total_value, event_count
FROM remote_aggregate
ORDER BY component_id;"""

    return (
        QuerySpec(
            query_id="Q001",
            name="safe_multi_table_curve",
            sql=q001_sql,
            candidates=(
                CandidateSpec(
                    "Q001-C1",
                    "Q001",
                    "predicate_pushdown",
                    "三条分支过滤条件下推",
                    q001_push,
                    pushed_conjunct_ids=("P1", "P2", "P3", "P4"),
                ),
                CandidateSpec(
                    "Q001-C2",
                    "Q001",
                    "projection_prune",
                    "只传输查询所需列",
                    q001_projection,
                    projected_columns={
                        "c": ("component_id", "bridge_id"),
                        "p": ("point_id", "component_id", "sensor_type"),
                        "e": ("point_id", "value", "event_hour"),
                    },
                    pruned_columns={
                        "c": (
                            "component_type",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "channel_no",
                            "install_date",
                            "active",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "quality",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q001-C3",
                    "Q001",
                    "remote_aggregate",
                    "在副本完成分组聚合",
                    q001_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q002",
            name="cross_table_or_projection",
            sql=q002_sql,
            candidates=(
                CandidateSpec(
                    "Q002-C1",
                    "Q002",
                    "predicate_pushdown",
                    "整枝下推跨表析取",
                    q002_push,
                    pushed_conjunct_ids=("P1",),
                ),
                CandidateSpec(
                    "Q002-C2",
                    "Q002",
                    "projection_prune",
                    "跨表析取下仅传输所需列",
                    q002_projection,
                    projected_columns={
                        "c": ("component_id", "component_type"),
                        "p": ("point_id", "component_id", "sensor_type"),
                        "e": ("point_id", "value", "event_hour"),
                    },
                    pruned_columns={
                        "c": (
                            "bridge_id",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "channel_no",
                            "install_date",
                            "active",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "quality",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q002-C3",
                    "Q002",
                    "remote_aggregate",
                    "在副本完成分组聚合",
                    q002_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q003",
            name="projection_drops_null_column",
            sql=q003_sql,
            candidates=(
                CandidateSpec(
                    "Q003-C1",
                    "Q003",
                    "predicate_pushdown",
                    "安全过滤条件下推",
                    q003_push,
                    pushed_conjunct_ids=("P1", "P2", "P3"),
                ),
                CandidateSpec(
                    "Q003-C2",
                    "Q003",
                    "projection_prune",
                    "裁剪 quality 列后仍做空值判断",
                    q003_projection,
                    projected_columns={
                        "c": ("component_id", "bridge_id"),
                        "p": ("point_id", "component_id", "sensor_type"),
                        "e": ("point_id", "event_hour"),
                    },
                    pruned_columns={
                        "c": (
                            "component_type",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "channel_no",
                            "install_date",
                            "active",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "value",
                            "quality",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q003-C3",
                    "Q003",
                    "remote_aggregate",
                    "在副本完成分组聚合",
                    q003_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q004",
            name="null_pushdown_rejected",
            sql=q004_sql,
            candidates=(
                CandidateSpec(
                    "Q004-C1",
                    "Q004",
                    "predicate_pushdown",
                    "把 IS NOT NULL 条件下推",
                    q004_push,
                    pushed_conjunct_ids=("P1", "P2", "P3"),
                ),
                CandidateSpec(
                    "Q004-C2",
                    "Q004",
                    "projection_prune",
                    "保留判空列并裁剪其余列",
                    q004_projection,
                    projected_columns={
                        "c": ("component_id", "bridge_id"),
                        "p": ("point_id", "component_id", "sensor_type"),
                        "e": ("point_id", "value", "quality"),
                    },
                    pruned_columns={
                        "c": (
                            "component_type",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "channel_no",
                            "install_date",
                            "active",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "event_hour",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q004-C3",
                    "Q004",
                    "remote_aggregate",
                    "在副本完成分组聚合",
                    q004_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q005",
            name="single_table_remote_aggregate",
            sql=q005_sql,
            candidates=(
                CandidateSpec(
                    "Q005-C1",
                    "Q005",
                    "predicate_pushdown",
                    "时间范围下推",
                    q005_push,
                    pushed_conjunct_ids=("P1", "P2"),
                ),
                CandidateSpec(
                    "Q005-C2",
                    "Q005",
                    "projection_prune",
                    "仅传输小时与数值列",
                    q005_projection,
                    projected_columns={"e": ("event_hour", "value")},
                    pruned_columns={
                        "e": (
                            "event_id",
                            "point_id",
                            "quality",
                            "observed_at",
                            "raw_payload",
                        )
                    },
                ),
                CandidateSpec(
                    "Q005-C3",
                    "Q005",
                    "remote_aggregate",
                    "单表聚合在副本完成",
                    q005_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q006",
            name="distinct_aggregate_join",
            sql=q006_sql,
            candidates=(
                CandidateSpec(
                    "Q006-C1",
                    "Q006",
                    "predicate_pushdown",
                    "三表过滤条件下推",
                    q006_push,
                    pushed_conjunct_ids=("P1", "P2", "P3"),
                ),
                CandidateSpec(
                    "Q006-C2",
                    "Q006",
                    "projection_prune",
                    "保留去重连接键并裁剪其余列",
                    q006_projection,
                    projected_columns={
                        "c": ("component_id", "bridge_id"),
                        "p": ("point_id", "component_id", "active"),
                        "e": ("point_id", "event_hour"),
                    },
                    pruned_columns={
                        "c": (
                            "component_type",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "sensor_type",
                            "channel_no",
                            "install_date",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "value",
                            "quality",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q006-C3",
                    "Q006",
                    "remote_aggregate",
                    "COUNT(DISTINCT) 在副本完成",
                    q006_aggregate,
                ),
            ),
        ),
        QuerySpec(
            query_id="Q007",
            name="all_rewrites_rejected",
            sql=q007_sql,
            candidates=(
                CandidateSpec(
                    "Q007-C1",
                    "Q007",
                    "predicate_pushdown",
                    "跨表析取与 NULL 条件下推",
                    q007_push,
                    pushed_conjunct_ids=("P1", "P2", "P3"),
                ),
                CandidateSpec(
                    "Q007-C2",
                    "Q007",
                    "projection_prune",
                    "裁剪 SUM 依赖的 value 列",
                    q007_projection,
                    projected_columns={
                        "c": ("component_id", "component_type"),
                        "p": ("point_id", "component_id", "sensor_type"),
                        "e": ("point_id", "quality", "event_hour"),
                    },
                    pruned_columns={
                        "c": (
                            "bridge_id",
                            "span_m",
                            "material",
                            "commission_year",
                            "load_rating",
                            "inspection_note",
                        ),
                        "p": (
                            "sensor_code",
                            "channel_no",
                            "install_date",
                            "active",
                            "description",
                        ),
                        "e": (
                            "event_id",
                            "value",
                            "observed_at",
                            "raw_payload",
                        ),
                    },
                ),
                CandidateSpec(
                    "Q007-C3",
                    "Q007",
                    "remote_aggregate",
                    "跨表聚合在副本完成",
                    q007_aggregate,
                ),
            ),
        ),
    )
