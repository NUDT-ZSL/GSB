from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

import numpy as np

from .utils import wrap_phase


def circular_mean_degrees(angles_deg: list[float]) -> float | None:
    values = np.asarray([angle for angle in angles_deg if angle is not None and np.isfinite(angle)], dtype=float)
    if len(values) == 0:
        return None
    radians = np.radians(values)
    mean_angle = np.degrees(np.arctan2(np.mean(np.sin(radians)), np.mean(np.cos(radians))))
    return round(float((mean_angle + 360.0) % 360.0), 3)


def build_bar_summary(
    timeline: list[dict[str, Any]],
    frame_rows: list[dict[str, Any]],
    grid: dict[str, Any],
    rhythm_result: dict[str, Any],
    config: dict[str, Any],
    source_group_by_event: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    bar_period = float(grid["bar_period_s"])
    duration_s = float(config.get("duration_s", 96.0))
    bar_count = int(np.ceil(duration_s / bar_period))
    selected_candidate = next((row for row in rhythm_result.get("candidates", []) if row.get("selected")), {})
    phase_consistency = float(rhythm_result.get("selected") and rhythm_result.get("selected_score", 0.0) or 0.0)
    phase_consistency = float(selected_candidate.get("phase_consistency_mean", 0.0))
    grid_residual = float(grid.get("grid_residual_rms_s") or 0.0)
    shifts = {station_id: float(station_grid.get("shift_s") or 0.0) for station_id, station_grid in grid["station_grids"].items()}

    frames_by_bar: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in frame_rows:
        station_id = row["station_id"]
        canonical_time = float(row["time_s"]) - shifts.get(station_id, 0.0)
        bar_number = int(np.floor(canonical_time / bar_period + 1e-9))
        if 0 <= bar_number < bar_count:
            frames_by_bar[bar_number].append(row)

    events_by_bar: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for event in timeline:
        events_by_bar[int(event["bar_number"])].append(event)

    rows: list[dict[str, Any]] = []
    for bar_number in range(bar_count):
        bar_events = sorted(events_by_bar.get(bar_number, []), key=lambda item: item["start_s"])
        category_counter: Counter[str] = Counter()
        azimuths: list[float] = []
        reliable_azimuths: list[float] = []
        centroid_weights: list[float] = []
        centroid_values: list[float] = []
        for event in bar_events:
            category_counter[event.get("dominant_category", "UNKNOWN")] += 1
            loc = event.get("localization") or {}
            if loc.get("azimuth_deg") is not None:
                azimuths.append(float(loc["azimuth_deg"]))
                if loc.get("azimuth_reliable"):
                    reliable_azimuths.append(float(loc["azimuth_deg"]))
            weight = max(0.1, float(event.get("duration_s", 1.0)))
            centroid_values.append(float(event.get("centroid_mean_hz") or 0.0))
            centroid_weights.append(weight)

        bar_frames = frames_by_bar.get(bar_number, [])
        frame_category_counter: Counter[str] = Counter(str(row.get("stable_category", "UNKNOWN")) for row in bar_frames)
        frame_centroid_mean = float(np.average([float(row["centroid_hz"]) for row in bar_frames])) if bar_frames else None

        group_ids = sorted({source_group_by_event.get(event["event_id"]) for event in bar_events if source_group_by_event})
        regularity_label = "no_event"
        if bar_events:
            if any(group_id and group_id.startswith("REGULAR_") for group_id in group_ids):
                regularity_label = "regular_construction"
            elif group_ids:
                regularity_label = "sporadic_noise"
            else:
                regularity_label = "unclassified"

        rows.append(
            {
                "bar_number": bar_number,
                "bar_start_s": round(bar_number * bar_period, 6),
                "bar_end_s": round((bar_number + 1) * bar_period, 6),
                "event_count": len(bar_events),
                "event_ids": ";".join(event["event_id"] for event in bar_events),
                "source_group_ids": ";".join(group_id or "" for group_id in group_ids),
                "category_counts": dict(sorted(category_counter.items())),
                "dominant_event_category": category_counter.most_common(1)[0][0] if category_counter else None,
                "azimuth_circular_mean_deg": circular_mean_degrees(reliable_azimuths or azimuths),
                "azimuth_reliable_count": len(reliable_azimuths),
                "azimuth_all_count": len(azimuths),
                "event_centroid_mean_hz": round(float(np.average(centroid_values, weights=centroid_weights)), 3)
                if centroid_values
                else None,
                "frame_count": len(bar_frames),
                "frame_category_counts": dict(sorted(frame_category_counter.items())),
                "frame_centroid_mean_hz": round(frame_centroid_mean, 3) if frame_centroid_mean is not None else None,
                "grid_residual_rms_s": grid_residual,
                "phase_consistency_mean": phase_consistency,
                "regularity_label": regularity_label,
            }
        )
    return rows


def cluster_source_groups(timeline: list[dict[str, Any]], radius_m: float = 18.0) -> dict[str, str]:
    groups: list[dict[str, Any]] = []
    mapping: dict[str, str] = {}
    for event in sorted(timeline, key=lambda item: item["start_s"]):
        loc = event.get("localization") or {}
        x = loc.get("source_x_m")
        y = loc.get("source_y_m")
        assigned = None
        if x is not None and y is not None:
            for group in groups:
                if float(np.hypot(float(x) - group["median_x"], float(y) - group["median_y"])) <= radius_m:
                    assigned = group["group_id"]
                    break
        if assigned is None:
            group_id = f"SRC-{len(groups) + 1:03d}"
            groups.append(
                {
                    "group_id": group_id,
                    "events": [],
                    "xs": [],
                    "ys": [],
                    "median_x": float(x) if x is not None else 0.0,
                    "median_y": float(y) if y is not None else 0.0,
                }
            )
            assigned = group_id
        group = next(item for item in groups if item["group_id"] == assigned)
        group["events"].append(event["event_id"])
        if x is not None and y is not None:
            group["xs"].append(float(x))
            group["ys"].append(float(y))
            group["median_x"] = float(np.median(group["xs"]))
            group["median_y"] = float(np.median(group["ys"]))
        mapping[event["event_id"]] = assigned
    return mapping


def assess_source_groups(
    timeline: list[dict[str, Any]],
    source_group_by_event: dict[str, str],
    grid: dict[str, Any],
    rhythm_result: dict[str, Any],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    reg_cfg = config.get("regularity", {})
    beat_period = float(grid["shared_beat_period_s"])
    selected_candidate = next((row for row in rhythm_result.get("candidates", []) if row.get("selected")), {})
    phase_consistency = float(selected_candidate.get("phase_consistency_mean", 0.0))
    grid_residual = float(grid.get("grid_residual_rms_s") or 0.0)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in timeline:
        grouped[source_group_by_event.get(event["event_id"], "SRC-UNKNOWN")].append(event)

    assessments: list[dict[str, Any]] = []
    regular_sources: list[dict[str, Any]] = []
    for group_id, events in sorted(grouped.items()):
        events = sorted(events, key=lambda item: item["start_s"])
        starts = np.asarray([float(event["start_s"]) for event in events], dtype=float)
        bars = sorted({int(event["bar_number"]) for event in events})
        category_counter = Counter(str(event.get("dominant_category", "UNKNOWN")) for event in events)
        representative_construction = sum(count for code, count in category_counter.items() if code in {"MECHANICAL_DRONE", "HIGH_HISS"})
        construction_category_ratio = representative_construction / max(1, len(events))

        quantized = [abs(float(wrap_phase(start, beat_period))) <= 0.12 for start in starts]
        bar_quantization_ratio = float(np.mean(quantized)) if len(starts) else 0.0

        normalized_intervals: list[float] = []
        raw_intervals = np.diff(starts)
        for interval in raw_intervals:
            beats = max(1, int(round(float(interval) / beat_period)))
            normalized_intervals.append(float(interval) / beats)
        if len(normalized_intervals) >= 2:
            interval_cv = float(np.std(normalized_intervals) / max(float(np.mean(normalized_intervals)), 1e-9))
        else:
            interval_cv = 1.0

        reliable_azimuths = [
            float((event.get("localization") or {}).get("azimuth_deg"))
            for event in events
            if (event.get("localization") or {}).get("azimuth_reliable") and (event.get("localization") or {}).get("azimuth_deg") is not None
        ]
        azimuth_mean = circular_mean_degrees(reliable_azimuths)
        coords_x = [(event.get("localization") or {}).get("source_x_m") for event in events]
        coords_y = [(event.get("localization") or {}).get("source_y_m") for event in events]
        coords_x = [float(value) for value in coords_x if value is not None]
        coords_y = [float(value) for value in coords_y if value is not None]
        median_x = round(float(np.median(coords_x)), 3) if coords_x else None
        median_y = round(float(np.median(coords_y)), 3) if coords_y else None
        if median_x is not None and median_y is not None:
            ref_x = float(config.get("localization", {}).get("azimuth_reference_x_m", 0.0))
            ref_y = float(config.get("localization", {}).get("azimuth_reference_y_m", 0.0))
            azimuth_from_coords = round(float((np.degrees(np.arctan2(median_x - ref_x, median_y - ref_y)) + 360.0) % 360.0), 3)
        else:
            azimuth_from_coords = None

        centroid_values = [float(event.get("centroid_mean_hz") or 0.0) for event in events]
        centroid_weights = [max(0.1, float(event.get("duration_s", 1.0))) for event in events]
        centroid_mean = round(float(np.average(centroid_values, weights=centroid_weights)), 3) if centroid_values else None
        reliable_loc_count = sum(1 for event in events if (event.get("localization") or {}).get("azimuth_reliable"))

        checks = {
            "event_count_min": len(events) >= int(reg_cfg.get("min_events", 8)),
            "distinct_bars_min": len(bars) >= int(reg_cfg.get("min_distinct_bars", 5)),
            "phase_consistency": phase_consistency >= float(reg_cfg.get("min_phase_consistency", 0.72)),
            "grid_residual": grid_residual <= float(reg_cfg.get("max_grid_residual_s", 0.075)),
            "bar_quantization": bar_quantization_ratio >= float(reg_cfg.get("min_bar_quantization_ratio", 0.82)),
            "normalized_interval_cv": interval_cv <= float(reg_cfg.get("max_start_interval_cv", 0.28)),
            "construction_timbre": construction_category_ratio >= 0.5,
            "reliable_localization": reliable_loc_count >= max(3, int(0.6 * len(events))),
        }
        score = float(
            0.18 * min(1.0, phase_consistency / 0.9)
            + 0.16 * float(np.clip(1.0 - grid_residual / 0.12, 0.0, 1.0))
            + 0.18 * bar_quantization_ratio
            + 0.14 * float(np.clip(1.0 - interval_cv / 0.5, 0.0, 1.0))
            + 0.12 * min(1.0, len(events) / 12.0)
            + 0.10 * min(1.0, len(bars) / 12.0)
            + 0.07 * construction_category_ratio
            + 0.05 * min(1.0, reliable_loc_count / max(1, len(events)))
        )
        is_regular = all(checks.values()) and score >= float(reg_cfg.get("regular_score_threshold", 0.72))
        if is_regular:
            label = "regular_construction"
            stable_group_id = f"REGULAR_{group_id}"
        elif len(events) <= 3 or interval_cv > 0.28 or bar_quantization_ratio < 0.82:
            label = "sporadic_noise"
            stable_group_id = f"SPORADIC_{group_id}"
        else:
            label = "uncertain"
            stable_group_id = f"UNCERTAIN_{group_id}"

        evidence = [
            f"事件数 {len(events)}，覆盖小节 {len(bars)} 个：{bars[:12]}{'...' if len(bars) > 12 else ''}",
            f"候选节拍片内相位一致度 {phase_consistency:.3f}，网格 RMS 残差 {grid_residual:.3f}s",
            f"事件起点拍网格量化率 {bar_quantization_ratio:.2%}，归一化起拍间隔 CV={interval_cv:.3f}",
            f"类别分布 {dict(category_counter)}，施工音色占比 {construction_category_ratio:.2%}",
            f"可靠方位事件 {reliable_loc_count}/{len(events)}，方位均值 {azimuth_mean if azimuth_mean is not None else azimuth_from_coords}°",
            f"评分 {score:.3f}，阈值 {float(reg_cfg.get('regular_score_threshold', 0.72)):.2f}",
        ]
        assessment = {
            "source_group_id": group_id,
            "label": label,
            "stable_group_id": stable_group_id,
            "regularity_score": round(score, 4),
            "checks": checks,
            "event_ids": [event["event_id"] for event in events],
            "event_count": len(events),
            "bar_numbers": bars,
            "category_counts": dict(category_counter),
            "construction_category_ratio": round(construction_category_ratio, 4),
            "bar_quantization_ratio": round(bar_quantization_ratio, 4),
            "normalized_start_interval_cv": round(interval_cv, 4),
            "phase_consistency_mean": round(phase_consistency, 4),
            "grid_residual_rms_s": grid_residual,
            "azimuth_circular_mean_deg": azimuth_mean,
            "source_x_median_m": median_x,
            "source_y_median_m": median_y,
            "azimuth_from_coordinates_deg": azimuth_from_coords,
            "centroid_mean_hz": centroid_mean,
            "reliable_localization_count": reliable_loc_count,
            "evidence": evidence,
        }
        assessments.append(assessment)
        mapping = {event_id: stable_group_id for event_id in assessment["event_ids"]}
        source_group_by_event.update(mapping)
        if is_regular:
            regular_sources.append(assessment)

    assessments.sort(key=lambda item: (item["label"] != "regular_construction", -item["regularity_score"], item["source_group_id"]))
    regular_sources.sort(key=lambda item: -item["regularity_score"])
    return assessments, regular_sources
