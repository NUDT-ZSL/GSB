from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Iterable

import numpy as np

from .constants import (
    CONTOUR_STEP_PX,
    DEFAULT_CHANNELS,
    IMAGE_HEIGHT,
    IMAGE_WIDTH,
    MIN_VERTEX_SPACING_PX,
    MORPHOLOGY_CLASSES,
    RESPONSE_CHANNELS,
    SPARSE_SPACING_PX,
    TURN_THRESHOLD_DEG,
)
from .io_utils import finite_float, read_json
from .models import (
    CoastSection,
    ConditionVector,
    Observations,
    SectionConstraint,
    SegmentAnnotation,
    SketchParseResult,
    SketchPoint,
)


def _angle_diff_deg(first: float, second: float) -> float:
    return abs((first - second + 180.0) % 360.0 - 180.0)


def _turn_angle(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    n1 = math.hypot(*v1)
    n2 = math.hypot(*v2)
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    cosine = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cosine))


def _cross(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))


def _on_segment(a: np.ndarray, b: np.ndarray, p: np.ndarray, eps: float = 1e-9) -> bool:
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
        and abs(_cross(a, b, p)) <= eps
    )


def segments_intersect(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    d: tuple[float, float],
) -> bool:
    """Return True for a crossing or collinear overlap between two closed segments."""

    pa, pb, pc, pd = map(np.asarray, (a, b, c, d))
    o1 = _cross(pa, pb, pc)
    o2 = _cross(pa, pb, pd)
    o3 = _cross(pc, pd, pa)
    o4 = _cross(pc, pd, pb)

    if (o1 > 0.0) != (o2 > 0.0) and (o3 > 0.0) != (o4 > 0.0):
        return True
    if abs(o1) <= 1e-9 and _on_segment(pa, pb, pc):
        return True
    if abs(o2) <= 1e-9 and _on_segment(pa, pb, pd):
        return True
    if abs(o3) <= 1e-9 and _on_segment(pc, pd, pa):
        return True
    if abs(o4) <= 1e-9 and _on_segment(pc, pd, pb):
        return True
    return False


def parse_observations(payload: dict[str, Any], *, source: str = "observations") -> Observations:
    if not isinstance(payload, dict):
        raise ValueError(f"{source} 必须为对象")
    tide = finite_float(payload.get("tide_level_m"), f"{source}.tide_level_m")
    tide_range_raw = payload.get("tide_range_m")
    if not isinstance(tide_range_raw, (list, tuple)) or len(tide_range_raw) != 2:
        raise ValueError(f"{source}.tide_range_m 必须为 [低潮位, 高潮位]")
    tide_min = finite_float(tide_range_raw[0], f"{source}.tide_range_m[0]")
    tide_max = finite_float(tide_range_raw[1], f"{source}.tide_range_m[1]")
    if tide_max <= tide_min:
        raise ValueError(f"{source}.tide_range_m 最大值必须大于最小值")
    wave_direction = finite_float(
        payload.get("wave_direction_deg"), f"{source}.wave_direction_deg"
    ) % 360.0
    wave_energy = finite_float(payload.get("wave_energy", 0.6), f"{source}.wave_energy")
    if wave_energy < 0.0:
        raise ValueError(f"{source}.wave_energy 不能为负")
    wave_period = finite_float(payload.get("wave_period_s", 8.0), f"{source}.wave_period_s")
    if wave_period <= 0.0:
        raise ValueError(f"{source}.wave_period_s 必须大于零")
    observed_at = str(payload.get("observed_at", "unknown"))
    return Observations(
        tide_level_m=tide,
        tide_range_m=(tide_min, tide_max),
        wave_direction_deg=wave_direction,
        wave_energy=wave_energy,
        wave_period_s=wave_period,
        observed_at=observed_at,
    )


def build_condition_vector(observations: Observations) -> ConditionVector:
    tide_min, tide_max = observations.tide_range_m
    tide_norm = (observations.tide_level_m - tide_min) / (tide_max - tide_min)
    angle = math.radians(observations.wave_direction_deg)
    return ConditionVector(
        tide_level_m=observations.tide_level_m,
        tide_normalized=tide_norm,
        tide_min_m=tide_min,
        tide_max_m=tide_max,
        wave_direction_deg=observations.wave_direction_deg,
        wave_sin=math.sin(angle),
        wave_cos=math.cos(angle),
        wave_energy=observations.wave_energy,
        wave_period_s=observations.wave_period_s,
    )


def _parse_band(raw: Any, default: tuple[float, float], name: str) -> tuple[float, float]:
    if raw is None:
        return default
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"{name} 必须为两个数值")
    low = finite_float(raw[0], f"{name}[0]")
    high = finite_float(raw[1], f"{name}[1]")
    if low > high:
        raise ValueError(f"{name} 下界不能大于上界")
    return low, high


def _parse_annotations(raw_annotations: Any, point_ids: set[str]) -> list[SegmentAnnotation]:
    if raw_annotations is None:
        raw_annotations = []
    if not isinstance(raw_annotations, list):
        raise ValueError("sketch.annotations 必须为数组")
    annotations: list[SegmentAnnotation] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_annotations):
        if not isinstance(raw, dict):
            raise ValueError(f"sketch.annotations[{index}] 必须为对象")
        segment_id = str(raw.get("segment_id") or f"S{index + 1:02d}")
        if segment_id in seen_ids:
            raise ValueError(f"地貌标注 segment_id 重复: {segment_id}")
        seen_ids.add(segment_id)
        start_vertex = str(raw.get("start_vertex", ""))
        end_vertex = str(raw.get("end_vertex", ""))
        if start_vertex not in point_ids:
            raise ValueError(f"标注 {segment_id} 引用了不存在的折点 {start_vertex!r}")
        if end_vertex not in point_ids:
            raise ValueError(f"标注 {segment_id} 引用了不存在的折点 {end_vertex!r}")
        morphology_raw = raw.get("morphology")
        morphology = None if morphology_raw is None else str(morphology_raw).strip()
        if morphology == "":
            morphology = None
        horizontal = _parse_band(
            raw.get("horizontal_band"), (-20.0, 20.0), f"{segment_id}.horizontal_band"
        )
        vertical = _parse_band(
            raw.get("vertical_band"), (-20.0, 20.0), f"{segment_id}.vertical_band"
        )
        channels_raw = raw.get("response_channels", list(DEFAULT_CHANNELS))
        if not isinstance(channels_raw, (list, tuple)):
            raise ValueError(f"{segment_id}.response_channels 必须为数组")
        channels = tuple(str(item) for item in channels_raw)
        if not channels:
            channels = ()
        bad_channels = sorted(set(channels) - set(RESPONSE_CHANNELS))
        if bad_channels:
            raise ValueError(
                f"{segment_id}.response_channels 含未约定通道: {', '.join(bad_channels)}"
            )
        bias = finite_float(raw.get("process_bias_px", 0.0), f"{segment_id}.process_bias_px")
        annotations.append(
            SegmentAnnotation(
                id=segment_id,
                start_vertex=start_vertex,
                end_vertex=end_vertex,
                morphology=morphology,
                horizontal_band=horizontal,
                vertical_band=vertical,
                response_channels=channels,
                process_bias_px=bias,
                source_index=index,
            )
        )
    return annotations


def _select_vertices(
    raw_points: list[dict[str, Any]],
) -> tuple[list[SketchPoint], list[dict[str, Any]]]:
    all_points: list[SketchPoint] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_points):
        if not isinstance(raw, dict):
            raise ValueError(f"sketch.points[{index}] 必须为对象")
        point_id = str(raw.get("id", "")).strip()
        if not point_id:
            raise ValueError(f"sketch.points[{index}].id 不能为空")
        if point_id in seen_ids:
            raise ValueError(f"折点编号重复: {point_id}")
        seen_ids.add(point_id)
        x = finite_float(raw.get("x"), f"{point_id}.x")
        y = finite_float(raw.get("y"), f"{point_id}.y")
        role = str(raw.get("role", "control"))
        if role not in {"control", "trace"}:
            raise ValueError(f"{point_id}.role 必须为 control 或 trace")
        all_points.append(SketchPoint(point_id, x, y, index, role))

    if len(all_points) < 2:
        raise ValueError("岸线至少需要两个折点")

    referenced_ids = {
        str(raw.get("start_vertex"))
        for raw in raw_points
        if isinstance(raw, dict)
    }
    # Annotation endpoint preservation is handled by the caller before selection.
    if all(point.role == "control" for point in all_points):
        return all_points, []

    selected: list[SketchPoint] = []
    skipped: list[dict[str, Any]] = []
    for index, point in enumerate(all_points):
        is_endpoint = index == 0 or index == len(all_points) - 1
        if point.role == "control" or is_endpoint or point.id in referenced_ids:
            selected.append(point)
            continue
        previous_selected = selected[-1] if selected else None
        next_raw = all_points[index + 1] if index + 1 < len(all_points) else None
        if previous_selected is None or next_raw is None:
            selected.append(point)
            continue
        spacing = math.hypot(point.x - previous_selected.x, point.y - previous_selected.y)
        turn = _turn_angle(
            (previous_selected.x, previous_selected.y),
            (point.x, point.y),
            (next_raw.x, next_raw.y),
        )
        if spacing >= MIN_VERTEX_SPACING_PX and turn >= TURN_THRESHOLD_DEG:
            selected.append(point)
        else:
            skipped.append(
                {
                    "point_id": point.id,
                    "reason": "trace_densification_omitted",
                    "spacing_px": round(spacing, 4),
                    "turn_angle_deg": round(turn, 4),
                }
            )
    return selected, skipped


def _build_vertex_metrics(points: list[SketchPoint]) -> list[dict[str, Any]]:
    metrics: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        spacing_before = (
            math.hypot(point.x - points[index - 1].x, point.y - points[index - 1].y)
            if index > 0
            else None
        )
        spacing_after = (
            math.hypot(points[index + 1].x - point.x, points[index + 1].y - point.y)
            if index + 1 < len(points)
            else None
        )
        turn = None
        if 0 < index < len(points) - 1:
            turn = _turn_angle(
                (points[index - 1].x, points[index - 1].y),
                (point.x, point.y),
                (points[index + 1].x, points[index + 1].y),
            )
        metrics.append(
            {
                "point_id": point.id,
                "source_index": point.source_index,
                "role": point.role,
                "x": point.x,
                "y": point.y,
                "spacing_before_px": None if spacing_before is None else round(spacing_before, 4),
                "spacing_after_px": None if spacing_after is None else round(spacing_after, 4),
                "turn_angle_deg": None if turn is None else round(turn, 4),
                "sparse_neighbor": bool(
                    (spacing_before is not None and spacing_before > SPARSE_SPACING_PX)
                    or (spacing_after is not None and spacing_after > SPARSE_SPACING_PX)
                ),
            }
        )
    return metrics


def _section_invalid_reasons(
    point_map: dict[str, SketchPoint],
    vertex_ids: tuple[str, ...],
) -> tuple[bool, list[str], list[dict[str, Any]]]:
    reasons: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    points = [point_map[vertex_id] for vertex_id in vertex_ids]

    for first, second in zip(points, points[1:]):
        distance = math.hypot(second.x - first.x, second.y - first.y)
        if distance <= 1e-9:
            reasons.append(f"zero_spacing:{first.id}->{second.id}")
            diagnostics.append(
                {
                    "code": "zero_spacing",
                    "point_ids": [first.id, second.id],
                    "message": f"相邻折点 {first.id} 与 {second.id} 间距为零",
                }
            )

    edges = [
        (
            (first.x, first.y),
            (second.x, second.y),
            first.id,
            second.id,
        )
        for first, second in zip(points, points[1:])
    ]
    for left_index in range(len(edges)):
        for right_index in range(left_index + 2, len(edges)):
            a, b, a0, a1 = edges[left_index]
            c, d, c0, c1 = edges[right_index]
            if segments_intersect(a, b, c, d):
                reasons.append(f"self_intersection:{a0}-{a1}/{c0}-{c1}")
                diagnostics.append(
                    {
                        "code": "self_intersection",
                        "point_ids": [a0, a1, c0, c1],
                        "message": f"折点顺序边 {a0}-{a1} 与 {c0}-{c1} 相交",
                    }
                )
                break
        if any(item["code"] == "self_intersection" for item in diagnostics):
            break
    return not reasons, reasons, diagnostics


def parse_sketch(sketch_payload: dict[str, Any]) -> SketchParseResult:
    if not isinstance(sketch_payload, dict):
        raise ValueError("sketch 必须为对象")
    raw_points = sketch_payload.get("points")
    if not isinstance(raw_points, list):
        raise ValueError("sketch.points 必须为数组")

    raw_annotations = sketch_payload.get("annotations", [])
    annotation_endpoint_ids = set()
    if isinstance(raw_annotations, list):
        for raw in raw_annotations:
            if isinstance(raw, dict):
                annotation_endpoint_ids.add(str(raw.get("start_vertex", "")))
                annotation_endpoint_ids.add(str(raw.get("end_vertex", "")))

    # Make annotation endpoints sticky before selecting trace vertices.
    augmented_raw_points = []
    for raw in raw_points:
        item = dict(raw)
        if str(item.get("id")) in annotation_endpoint_ids:
            item["role"] = "control"
        augmented_raw_points.append(item)
    points, skipped = _select_vertices(augmented_raw_points)

    point_ids = {point.id for point in points}
    annotations = _parse_annotations(raw_annotations, point_ids)
    point_map = {point.id: point for point in points}
    index_map = {point.id: index for index, point in enumerate(points)}
    vertex_metrics = _build_vertex_metrics(points)
    sketch_issues: list[dict[str, Any]] = []
    for item in skipped:
        sketch_issues.append(
            {
                "code": "trace_vertex_omitted",
                "severity": "info",
                "point_ids": [item["point_id"]],
                "message": "按折点间距与转折角判定为加密描摹点，不参与折点连接",
                "detail": item,
            }
        )

    for metric in vertex_metrics:
        if metric["sparse_neighbor"]:
            point_id = metric["point_id"]
            if not any(
                item["code"] == "sparse_vertices" and point_id in item.get("point_ids", [])
                for item in sketch_issues
            ):
                sketch_issues.append(
                    {
                        "code": "sparse_vertices",
                        "severity": "warning",
                        "point_ids": [point_id],
                        "message": f"折点 {point_id} 相邻间距超过 {SPARSE_SPACING_PX:g}px",
                    }
                )

    section_keys: list[tuple[int, int, SegmentAnnotation | None]] = []
    explicit_ranges: list[tuple[int, int, str]] = []
    for annotation in annotations:
        start = index_map[annotation.start_vertex]
        end = index_map[annotation.end_vertex]
        if start == end:
            raise ValueError(f"标注 {annotation.id} 起止折点不能相同")
        explicit_ranges.append((min(start, end), max(start, end), annotation.id))
        section_keys.append((start, end, annotation))

    for first_index, first_end, first_id in explicit_ranges:
        for second_index, second_end, second_id in explicit_ranges:
            if first_id == second_id:
                continue
            if max(first_index, second_index) < min(first_end, second_end):
                if first_index <= second_index:
                    overlap = (second_index, min(first_end, second_end))
                    sketch_issues.append(
                        {
                            "code": "overlapping_annotations",
                            "severity": "warning",
                            "segment_ids": [first_id, second_id],
                            "message": f"标注 {first_id} 与 {second_id} 覆盖相交岸段",
                        }
                    )

    covered = np.zeros(max(0, len(points) - 1), dtype=bool)
    for start, end, _ in explicit_ranges:
        covered[start:end] = True
    gap_sections: list[tuple[int, int, None]] = []
    cursor = 0
    while cursor < len(points) - 1:
        if covered[cursor]:
            cursor += 1
            continue
        start = cursor
        while cursor < len(points) - 1 and not covered[cursor]:
            cursor += 1
        gap_sections.append((start, cursor, None))
    section_keys.extend(gap_sections)

    sections: list[CoastSection] = []
    used_ids: set[str] = set()
    auto_counter = 1
    for start, end, annotation in sorted(section_keys, key=lambda item: min(item[0], item[1])):
        if annotation is None:
            while f"AUTO{auto_counter:02d}" in used_ids or any(
                item.id == f"AUTO{auto_counter:02d}" for item in annotations
            ):
                auto_counter += 1
            section_id = f"AUTO{auto_counter:02d}"
            auto_counter += 1
            morphology = None
            horizontal = (-20.0, 20.0)
            vertical = (-20.0, 20.0)
            channels: tuple[str, ...] = ()
            process_bias = 0.0
            annotation_id = None
            auto_created = True
        else:
            section_id = annotation.id
            morphology = annotation.morphology
            horizontal = annotation.horizontal_band
            vertical = annotation.vertical_band
            channels = annotation.response_channels
            process_bias = annotation.process_bias_px
            annotation_id = annotation.id
            auto_created = False
        if section_id in used_ids:
            raise ValueError(f"岸段编号重复: {section_id}")
        used_ids.add(section_id)

        low, high = sorted((start, end))
        vertex_ids = tuple(point.id for point in points[low : high + 1])
        geometry_valid, invalid_reasons, diagnostics = _section_invalid_reasons(
            point_map, vertex_ids
        )
        morphology_valid = morphology in MORPHOLOGY_CLASSES if morphology is not None else False

        points_in_section = [point_map[vertex_id] for vertex_id in vertex_ids]
        length = sum(
            math.hypot(second.x - first.x, second.y - first.y)
            for first, second in zip(points_in_section, points_in_section[1:])
        )
        sparse = any(
            math.hypot(second.x - first.x, second.y - first.y) > SPARSE_SPACING_PX
            for first, second in zip(points_in_section, points_in_section[1:])
        )
        if sparse:
            sketch_issues.append(
                {
                    "code": "sparse_segment",
                    "severity": "warning",
                    "segment_ids": [section_id],
                    "point_ids": list(vertex_ids),
                    "message": f"岸段 {section_id} 折点稀疏，仍保留真实折点并继续登记",
                }
            )
        if morphology is None:
            invalid_reasons.append("missing_morphology")
            sketch_issues.append(
                {
                    "code": "missing_morphology",
                    "severity": "warning",
                    "segment_ids": [section_id],
                    "point_ids": [vertex_ids[0], vertex_ids[-1]],
                    "message": f"岸段 {section_id} 缺少地貌标注，未补全虚拟类别",
                }
            )
        elif not morphology_valid:
            invalid_reasons.append(f"unknown_morphology:{morphology}")
            sketch_issues.append(
                {
                    "code": "unknown_morphology",
                    "severity": "warning",
                    "segment_ids": [section_id],
                    "point_ids": [vertex_ids[0], vertex_ids[-1]],
                    "message": f"岸段 {section_id} 的地貌类别 {morphology!r} 不在约定集合内",
                }
            )
        if not geometry_valid:
            sketch_issues.append(
                {
                    "code": "invalid_geometry",
                    "severity": "error",
                    "segment_ids": [section_id],
                    "point_ids": list(vertex_ids),
                    "message": f"岸段 {section_id} 轮廓无效，禁止进入后续生成",
                    "detail": diagnostics,
                }
            )

        generated = geometry_valid and morphology_valid
        sections.append(
            CoastSection(
                id=section_id,
                start_vertex_id=vertex_ids[0],
                end_vertex_id=vertex_ids[-1],
                vertex_ids=vertex_ids,
                start_index=low,
                end_index=high,
                morphology=morphology,
                horizontal_band=horizontal,
                vertical_band=vertical,
                response_channels=channels,
                process_bias_px=process_bias,
                length_px=length,
                geometry_valid=geometry_valid,
                morphology_valid=morphology_valid,
                generated=generated,
                sparse=sparse,
                invalid_reasons=invalid_reasons,
                diagnostics=diagnostics,
                annotation_id=annotation_id,
                auto_created=auto_created,
            )
        )

    return SketchParseResult(
        points=points,
        sections=sections,
        vertex_metrics=vertex_metrics,
        sketch_issues=sketch_issues,
        raw_points=raw_points,
    )


def load_sample(path: str) -> tuple[dict[str, Any], SketchParseResult, Observations]:
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ValueError("样本文件必须包含 JSON 对象")
    if "sketch" not in payload:
        raise ValueError("样本缺少 sketch")
    if "observations" not in payload:
        raise ValueError("样本缺少 observations")
    parsed = parse_sketch(payload["sketch"])
    observations = parse_observations(payload["observations"])
    return payload, parsed, observations


def _catmull_rom(
    p0: np.ndarray,
    p1: np.ndarray,
    p2: np.ndarray,
    p3: np.ndarray,
    t: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    t_col = t[:, None]
    point = 0.5 * (
        2.0 * p1
        + (-p0 + p2) * t_col
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * (t_col**2)
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * (t_col**3)
    )
    derivative = 0.5 * (
        (-p0 + p2)
        + 2.0 * (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t_col
        + 3.0 * (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * (t_col**2)
    )
    return point, derivative


def sample_section_curve(
    points: list[SketchPoint],
    start_index: int,
    end_index: int,
    *,
    step_px: float = CONTOUR_STEP_PX,
) -> tuple[np.ndarray, np.ndarray]:
    if end_index < start_index:
        section_points = list(reversed(points[end_index : start_index + 1]))
    else:
        section_points = points[start_index : end_index + 1]
    if len(section_points) < 2:
        return np.empty((0, 2)), np.empty((0, 2))

    coords = [np.asarray((point.x, point.y), dtype=np.float64) for point in section_points]
    sampled: list[np.ndarray] = []
    derivatives: list[np.ndarray] = []
    for index in range(len(coords) - 1):
        p0 = coords[index - 1] if index > 0 else coords[index]
        p1 = coords[index]
        p2 = coords[index + 1]
        p3 = coords[index + 2] if index + 2 < len(coords) else coords[index + 1]
        span_length = float(np.linalg.norm(p2 - p1))
        count = max(1, int(math.ceil(span_length / step_px)))
        fractions = np.arange(count, dtype=np.float64) / float(count)
        span_points, span_derivatives = _catmull_rom(p0, p1, p2, p3, fractions)
        sampled.append(span_points)
        derivatives.append(span_derivatives)
    sampled.append(coords[-1][None, :])
    derivatives.append((coords[-1] - coords[-2])[None, :])

    curve = np.concatenate(sampled, axis=0)
    tangent_raw = np.concatenate(derivatives, axis=0)
    norms = np.linalg.norm(tangent_raw, axis=1)
    norms[norms <= 1e-12] = 1.0
    tangents = tangent_raw / norms[:, None]
    return curve, tangents


def _normal_range_from_bands(
    normal_x: np.ndarray,
    normal_y: np.ndarray,
    horizontal_band: tuple[float, float],
    vertical_band: tuple[float, float],
) -> tuple[np.ndarray, np.ndarray]:
    lower = np.full(normal_x.shape, -60.0, dtype=np.float64)
    upper = np.full(normal_x.shape, 60.0, dtype=np.float64)
    for normal_component, band in (
        (normal_x, horizontal_band),
        (normal_y, vertical_band),
    ):
        with np.errstate(divide="ignore", invalid="ignore"):
            first = band[0] / normal_component
            second = band[1] / normal_component
        low = np.minimum(first, second)
        high = np.maximum(first, second)
        active = np.abs(normal_component) > 1e-9
        lower = np.where(active, np.maximum(lower, low), lower)
        upper = np.where(active, np.minimum(upper, high), upper)
        inactive_violation = (~active) & ((band[0] > 0.0) | (band[1] < 0.0))
        lower = np.where(inactive_violation, 0.0, lower)
        upper = np.where(inactive_violation, 0.0, upper)
    invalid = lower > upper
    lower = np.where(invalid, 0.0, lower)
    upper = np.where(invalid, 0.0, upper)
    return lower, upper


def build_constraints(
    parsed: SketchParseResult,
    observations: Observations,
) -> list[SectionConstraint]:
    tide_min, tide_max = observations.tide_range_m
    tide_normalized = (observations.tide_level_m - tide_min) / (tide_max - tide_min)
    constraints: list[SectionConstraint] = []
    for section in parsed.sections:
        if not section.geometry_valid:
            continue
        curve, tangents = sample_section_curve(
            parsed.points, section.start_index, section.end_index
        )
        if curve.shape[0] == 0:
            continue
        normal_x = -tangents[:, 1]
        normal_y = tangents[:, 0]
        allowed_min, allowed_max = _normal_range_from_bands(
            normal_x, normal_y, section.horizontal_band, section.vertical_band
        )
        normal_angles = np.degrees(np.arctan2(normal_y, normal_x))
        onshore_angles = (normal_angles + 180.0) % 360.0
        difference = (observations.wave_direction_deg - onshore_angles + 180.0) % 360.0 - 180.0
        incidences = np.abs(difference)
        constraints.append(
            SectionConstraint(
                section=section,
                baseline_x=curve[:, 0],
                baseline_y=curve[:, 1],
                tangent_x=tangents[:, 0],
                tangent_y=tangents[:, 1],
                normal_x=normal_x,
                normal_y=normal_y,
                allowed_min=allowed_min,
                allowed_max=allowed_max,
                local_wave_incidence_deg=incidences,
                local_tide_normalized=np.full(
                    curve.shape[0], tide_normalized, dtype=np.float64
                ),
            )
        )
    return constraints


def apply_observation_overrides(
    sample: dict[str, Any],
    *,
    tide_level_m: float | None = None,
    wave_direction_deg: float | None = None,
    wave_energy: float | None = None,
    wave_period_s: float | None = None,
) -> dict[str, Any]:
    updated = dict(sample)
    observations = dict(sample.get("observations", {}))
    if tide_level_m is not None:
        observations["tide_level_m"] = float(tide_level_m)
    if wave_direction_deg is not None:
        observations["wave_direction_deg"] = float(wave_direction_deg) % 360.0
    if wave_energy is not None:
        observations["wave_energy"] = float(wave_energy)
    if wave_period_s is not None:
        observations["wave_period_s"] = float(wave_period_s)
    updated["observations"] = observations
    return updated


def changed_observation_channels(
    before: Observations, after: Observations
) -> list[str]:
    channels: list[str] = []
    if (
        before.tide_level_m != after.tide_level_m
        or before.tide_range_m != after.tide_range_m
    ):
        channels.append("tide")
    if (
        before.wave_direction_deg != after.wave_direction_deg
        or before.wave_energy != after.wave_energy
        or before.wave_period_s != after.wave_period_s
    ):
        channels.append("wave")
    return channels


def affected_segment_ids(
    parsed: SketchParseResult, channels: Iterable[str]
) -> list[str]:
    changed = set(channels)
    return [
        section.id
        for section in parsed.sections
        if section.generated and changed.intersection(section.response_channels)
    ]


def sketch_payload_for_round(
    sample: dict[str, Any], parsed: SketchParseResult
) -> dict[str, Any]:
    sketch = sample.get("sketch", {})
    result = dict(sketch)
    result["image_size"] = [
        int(sketch.get("image_size", [IMAGE_WIDTH, IMAGE_HEIGHT])[0]),
        int(sketch.get("image_size", [IMAGE_WIDTH, IMAGE_HEIGHT])[1]),
    ]
    result["identified_vertex_ids"] = [point.id for point in parsed.points]
    result["vertex_metrics"] = parsed.vertex_metrics
    return result
