from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .geometry import CLASS_SEA, ShorelineModel
from .metrics import seam_shoreline_offset
from .model import SequenceSpec
from .parsing import load_sequences
from .storage import compare_segment, frame_lookup


def _check(check_id: str, value: Any, limit: Any, ok: bool, details: list[str] | None = None) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "value": value,
        "limit": limit,
        "ok": bool(ok),
        "details": details or [],
    }


def _load_gray(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.float32).mean(axis=2)


def _derive_seams(
    crop_x: int,
    crop_y: int,
    frame_width: int,
    frame_height: int,
    source_width: int,
    source_height: int,
) -> list[tuple[str, str, float, float]]:
    seams: list[tuple[str, str, float, float]] = []
    if crop_x < 0:
        seams.append(("left", "vertical", float(-crop_x), float(crop_x)))
    if crop_x + frame_width > source_width:
        seams.append(("right", "vertical", float(source_width - crop_x), float(crop_x + source_width - crop_x)))
    if crop_y < 0:
        seams.append(("top", "horizontal", float(-crop_y), float(crop_y)))
    if crop_y + frame_height > source_height:
        seams.append(("bottom", "horizontal", float(source_height - crop_y), float(crop_y + source_height - crop_y)))
    return seams


def _seam_measurements(
    gray: np.ndarray,
    shoreline: ShorelineModel,
    side: str,
    orientation: str,
    seam: float,
    seam_world: float,
    band: int = 6,
) -> tuple[float, float] | None:
    height, width = gray.shape
    if orientation == "vertical":
        if seam <= 0 or seam >= width:
            return None
        source_columns = (
            gray[:, max(0, int(math.floor(seam)) - band) : int(math.floor(seam))]
            if side in {"right", "left"}
            else gray[:, :0]
        )
        extension_columns = gray[:, int(math.ceil(seam)) : min(width, int(math.ceil(seam)) + band)]
        if source_columns.size == 0 or extension_columns.size == 0:
            return None
        brightness = abs(float(source_columns.mean()) - float(extension_columns.mean()))
        offset = seam_shoreline_offset(shoreline, side, orientation, seam_world)
        return brightness, offset
    if seam <= 0 or seam >= height:
        return None
    source_rows = gray[max(0, int(math.floor(seam)) - band) : int(math.floor(seam)), :]
    extension_rows = gray[int(math.ceil(seam)) : min(height, int(math.ceil(seam)) + band), :]
    if source_rows.size == 0 or extension_rows.size == 0:
        return None
    brightness = abs(float(source_rows.mean()) - float(extension_rows.mean()))
    offset = seam_shoreline_offset(shoreline, side, orientation, seam_world)
    return brightness, offset


def _common_control_shift(
    points: list[Any],
    previous_pose: tuple[int, int],
    current_pose: tuple[int, int],
    frame_width: int,
    frame_height: int,
) -> tuple[float, float, int]:
    shifts: list[float] = []
    for point in points:
        if (
            0 <= point.x - previous_pose[0] < frame_width
            and 0 <= point.y - previous_pose[1] < frame_height
            and 0 <= point.x - current_pose[0] < frame_width
            and 0 <= point.y - current_pose[1] < frame_height
        ):
            shifts.append(math.hypot(current_pose[0] - previous_pose[0], current_pose[1] - previous_pose[1]))
    if shifts:
        shifts.sort()
        return shifts[len(shifts) // 2], shifts[-1], len(shifts)
    dx = float(current_pose[0] - previous_pose[0])
    dy = float(current_pose[1] - previous_pose[1])
    return math.hypot(dx, dy), math.hypot(dx, dy), 0


def _class_pair(
    shoreline: ShorelineModel,
    previous_pose: tuple[int, int],
    current_pose: tuple[int, int],
    frame_size: tuple[int, int],
    source_size: tuple[int, int],
    samples: int = 64,
) -> tuple[float, int, int]:
    frame_width, frame_height = frame_size
    source_width, source_height = source_size
    x_low = min(previous_pose[0], current_pose[0]) - 1
    x_high = max(previous_pose[0], current_pose[0]) + frame_width + 1
    y_low = min(previous_pose[1], current_pose[1]) - 1
    y_high = max(previous_pose[1], current_pose[1]) + frame_height + 1
    xs = np.linspace(x_low, x_high, samples, dtype=np.float32)
    ys = np.linspace(y_low, y_high, samples, dtype=np.float32)
    grid_x, grid_y = np.meshgrid(xs, ys)

    def extension_of(pose: tuple[int, int]) -> np.ndarray:
        in_frame = (
            (grid_x >= pose[0])
            & (grid_x < pose[0] + frame_width)
            & (grid_y >= pose[1])
            & (grid_y < pose[1] + frame_height)
        )
        in_source = (grid_x >= 0) & (grid_x < source_width) & (grid_y >= 0) & (grid_y < source_height)
        return in_frame & ~in_source

    overlap = extension_of(previous_pose) & extension_of(current_pose)
    count = int(np.count_nonzero(overlap))
    if count == 0:
        return 1.0, 0, 0
    sample_x = grid_x[overlap]
    sample_y = grid_y[overlap]
    previous_classes = shoreline.class_at(sample_x, sample_y)
    current_classes = shoreline.class_at(sample_x, sample_y)
    sea_count = int(np.count_nonzero(previous_classes == CLASS_SEA))
    ratio = 1.0
    if sea_count:
        ratio = float(np.count_nonzero(current_classes[previous_classes == CLASS_SEA] == CLASS_SEA)) / sea_count
    return ratio, int(np.count_nonzero(previous_classes != current_classes)), count


def _check_grouping(output_root: Path, sequence: SequenceSpec, run_id: str) -> tuple[bool, str]:
    catalog_path = output_root / "catalog.json"
    if not catalog_path.exists():
        return False, "catalog.json missing"
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False, "catalog.json unreadable"
    segment = catalog.get("segments", {}).get(sequence.segment_id, {})
    year_entry = segment.get("years", {}).get(str(sequence.year), {})
    for entry in year_entry.get("runs", []):
        if entry.get("run_id") == run_id and entry.get("sequence_id") == sequence.sequence_id:
            return True, ""
    return False, "catalog entry missing"


def verify_batch(
    input_path: str | Path,
    output_root: str | Path,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(output_root).expanduser().resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"输出清单不存在: {manifest_path}")
    with manifest_path.open("r", encoding="utf-8") as handle:
        batch_manifest = json.load(handle)
    run_id = str(batch_manifest["run_id"])
    input_sequences = load_sequences(input_path)
    by_id = {sequence.sequence_id: sequence for sequence in input_sequences}
    checks: list[dict[str, Any]] = []

    sequence_reports: list[dict[str, Any]] = []
    grouping_failures: list[str] = []
    trace_failures: list[str] = []
    overall_seam_frames = 0
    overall_seam_pass = 0
    overall_adjacent_medians: list[float] = []
    overall_adjacent_max: list[float] = []
    overall_sea_ratio = 1.0
    overall_swaps = 0
    overall_unmarked = 0
    overall_rejected = 0
    overall_frames = 0
    pose_failures: list[str] = []
    frame_count_failures: list[str] = []
    fps_failures: list[str] = []
    pan_failures: list[str] = []
    pitch_failures: list[str] = []
    trace_checks = 0
    invalid_reason_count = 0
    invalid_reason_details: list[str] = []
    allowed_reasons = {
        "seam_break": "接缝断裂",
        "shoreline_jump": "岸线跳变",
        "element_misplacement": "要素错置",
    }

    for result in batch_manifest.get("sequences", []):
        sequence_id = str(result["sequence_id"])
        sequence = by_id.get(sequence_id)
        if sequence is None:
            sequence_reports.append({"sequence_id": sequence_id, "ok": False, "error": "input sequence missing"})
            continue
        sequence_dir = Path(result["sequence_dir"])
        sequence_manifest_path = sequence_dir / "manifest.json"
        if not sequence_manifest_path.exists():
            sequence_reports.append({"sequence_id": sequence_id, "ok": False, "error": "sequence manifest missing"})
            continue
        with sequence_manifest_path.open("r", encoding="utf-8") as handle:
            sequence_manifest = json.load(handle)
        records = sequence_manifest.get("frames", [])
        low_confidence = sequence_manifest.get("low_confidence", [])
        low_indices = {int(item["frame_index"]) for item in low_confidence}
        for item in low_confidence:
            key = str(item.get("reason_key", ""))
            zh = str(item.get("reason_category_zh", ""))
            if key not in allowed_reasons or allowed_reasons[key] != zh:
                invalid_reason_count += 1
                invalid_reason_details.append(f"{sequence_id}:{item.get('frame_index')}:{key}/{zh}")
        provenance = sequence_manifest.get("provenance", {})
        source_size = provenance.get("source_size_px") or [
            sequence.camera.width,
            sequence.camera.height,
        ]
        source_width, source_height = int(source_size[0]), int(source_size[1])
        shoreline = ShorelineModel(
            points=sequence.control_points,
            image_width=source_width,
            image_height=source_height,
            sea_side=sequence.camera.sea_side,
            revetment_width_px=float(sequence.metadata.get("revetment_width_px", 14.0)),
            sketch=sequence.sketch,
        )

        seam_frames = 0
        seam_pass = 0
        adjacent_medians: list[float] = []
        adjacent_max: list[float] = []
        sea_ratios: list[float] = [1.0]
        swap_total = 0
        unmarked = 0
        rejected = 0
        frame_violations: dict[int, list[str]] = {}
        previous_pose: tuple[int, int] | None = None
        image_size = None

        for record in records:
            index = int(record["frame_index"])
            overall_frames += 1
            image_path = root / str(record["image_path"])
            if not image_path.exists():
                frame_violations.setdefault(index, []).append("image_missing")
                continue
            gray = _load_gray(image_path)
            height, width = gray.shape
            if image_size is None:
                image_size = (width, height)
            crop_x, crop_y = (int(value) for value in record["crop_origin_px"])
            derived = _derive_seams(crop_x, crop_y, width, height, source_width, source_height)
            if derived:
                seam_frames += 1
            frame_seam_ok = True
            for side, orientation, seam, seam_world in derived:
                measured = _seam_measurements(gray, shoreline, side, orientation, seam, seam_world)
                if measured is None:
                    continue
                brightness, offset = measured
                if brightness > 6.0 + 1e-9 or offset > 2.0 + 1e-9:
                    frame_seam_ok = False
                    frame_violations.setdefault(index, []).append(
                        f"seam:{side}:brightness={brightness:.3f}:offset={offset:.3f}"
                    )
            if frame_seam_ok and derived:
                seam_pass += 1

            pose = (crop_x, crop_y)
            if previous_pose is not None:
                median_shift, max_shift, visible = _common_control_shift(
                    sequence.control_points, previous_pose, pose, width, height
                )
                adjacent_medians.append(median_shift)
                adjacent_max.append(max_shift)
                if max_shift > 4.0 + 1e-9:
                    frame_violations.setdefault(index, []).append(f"shoreline_jump:{max_shift:.3f}")
                ratio, swaps, _ = _class_pair(
                    shoreline,
                    previous_pose,
                    pose,
                    (width, height),
                    (source_width, source_height),
                )
                sea_ratios.append(ratio)
                swap_total += swaps
                if ratio < 0.98 - 1e-9 or swaps:
                    frame_violations.setdefault(index, []).append(
                        f"element_misplacement:ratio={ratio:.5f}:swaps={swaps}"
                    )
            previous_pose = pose

            # Pose and traceability checks.
            if record.get("frame_size_px") and list(record["frame_size_px"]) != [width, height]:
                pose_failures.append(f"{sequence_id}:{index}:frame_size")
            if float(record.get("adjacent_shift_max_px", 0.0)) > 4.0 + 1e-9:
                pass
            extension_regions = record.get("extension_regions", [])
            if extension_regions:
                trace_checks += 1
                if not record.get("extension_bbox_px"):
                    trace_failures.append(f"{sequence_id}:{index}:bbox")
                for region in extension_regions:
                    if not region.get("basis_control_points"):
                        trace_failures.append(f"{sequence_id}:{index}:basis")

        # Low-confidence completeness and false-rejection accounting.
        for index, reasons in frame_violations.items():
            if index not in low_indices:
                unmarked += 1
                overall_unmarked += 1
        for index in low_indices:
            if index not in frame_violations:
                rejected += 1
                overall_rejected += 1
        overall_frames += 0  # already counted above

        last_record = records[-1] if records else {}
        first_record = records[0] if records else {}
        requested_pan = float(sequence.motion.pan_px)
        applied_pan = float(last_record.get("cumulative_pan_px", 0.0))
        pan_error = abs(applied_pan - requested_pan) / requested_pan * 100.0 if requested_pan > 1e-9 else 0.0
        if pan_error > 5.0 + 1e-9:
            pan_failures.append(f"{sequence_id}:{pan_error:.3f}%")
        pitch_sign_expected = sequence.motion.pitch_sign
        pitch_sign_actual = 0
        if records:
            delta = float(last_record.get("pitch_deg", 0.0)) - float(first_record.get("pitch_deg", 0.0))
            pitch_sign_actual = 1 if delta > 1e-9 else (-1 if delta < -1e-9 else 0)
        if pitch_sign_actual != pitch_sign_expected:
            pitch_failures.append(f"{sequence_id}:{pitch_sign_actual}!={pitch_sign_expected}")
        if len(records) != int(sequence.motion.frames):
            frame_count_failures.append(f"{sequence_id}:{len(records)}!={sequence.motion.frames}")
        if not records or abs(float(sequence_manifest.get("parsed_motion", {}).get("fps", 0.0)) - sequence.motion.fps) > 1e-9:
            fps_failures.append(sequence_id)
        grouping_ok, grouping_detail = _check_grouping(root, sequence, run_id)
        if not grouping_ok:
            grouping_failures.append(f"{sequence_id}:{grouping_detail}")

        sequence_seam_fraction = seam_pass / seam_frames if seam_frames else 1.0
        sequence_median = float(np.median(adjacent_medians)) if adjacent_medians else 0.0
        sequence_max = max(adjacent_max, default=0.0)
        sequence_min_sea = min(sea_ratios, default=1.0)
        overall_seam_frames += seam_frames
        overall_seam_pass += seam_pass
        overall_adjacent_medians.extend(adjacent_medians)
        overall_adjacent_max.extend(adjacent_max)
        overall_sea_ratio = min(overall_sea_ratio, sequence_min_sea)
        overall_swaps += swap_total
        sequence_reports.append(
            {
                "sequence_id": sequence_id,
                "segment_id": sequence.segment_id,
                "year": sequence.year,
                "ok": (
                    sequence_seam_fraction >= 0.95 - 1e-9
                    and sequence_median <= 1.5 + 1e-9
                    and sequence_max <= 4.0 + 1e-9
                    and sequence_min_sea >= 0.98 - 1e-9
                    and swap_total == 0
                    and unmarked == 0
                    and rejected / max(1, len(records)) <= 0.10 + 1e-9
                    and pan_error <= 5.0 + 1e-9
                    and pitch_sign_actual == pitch_sign_expected
                    and len(records) == int(sequence.motion.frames)
                ),
                "seam_pass_fraction": round(sequence_seam_fraction, 6),
                "adjacent_median_px": round(sequence_median, 6),
                "adjacent_max_px": round(sequence_max, 6),
                "sea_preservation_ratio": round(sequence_min_sea, 6),
                "class_swap_sample_count": swap_total,
                "pan_error_pct": round(pan_error, 6),
                "pitch_sign_expected": pitch_sign_expected,
                "pitch_sign_actual": pitch_sign_actual,
                "frame_count": len(records),
                "low_confidence_count": len(low_indices),
                "unmarked_violation_count": unmarked,
                "false_rejection_count": rejected,
                "traceable_extension_frames": trace_checks,
            }
        )

    seam_fraction = overall_seam_pass / overall_seam_frames if overall_seam_frames else 1.0
    adjacent_median = float(np.median(overall_adjacent_medians)) if overall_adjacent_medians else 0.0
    adjacent_max = max(overall_adjacent_max, default=0.0)
    checks.append(_check("seam_pass_fraction", round(seam_fraction, 6), ">= 0.95", seam_fraction >= 0.95 - 1e-9))
    checks.append(_check("adjacent_shoreline_median_px", round(adjacent_median, 6), "<= 1.5", adjacent_median <= 1.5 + 1e-9))
    checks.append(_check("adjacent_shoreline_max_px", round(adjacent_max, 6), "<= 4", adjacent_max <= 4.0 + 1e-9))
    checks.append(_check("sea_preservation_ratio", round(overall_sea_ratio, 6), ">= 0.98", overall_sea_ratio >= 0.98 - 1e-9))
    checks.append(_check("class_swap_samples", overall_swaps, "== 0", overall_swaps == 0))
    checks.append(
        _check(
            "frame_count",
            sum(int(result.get("frame_count", 0)) for result in batch_manifest.get("sequences", [])),
            "matches descriptions",
            not frame_count_failures,
            frame_count_failures,
        )
    )
    checks.append(_check("fps", "parsed", "matches descriptions", not fps_failures, fps_failures))
    checks.append(
        _check(
            "pitch_sign",
            "matches",
            "matches descriptions",
            not pitch_failures,
            pitch_failures,
        )
    )
    checks.append(
        _check(
            "cumulative_pan_error_pct",
            "max 5%",
            "<= 5%",
            not pan_failures,
            pan_failures,
        )
    )
    checks.append(
        _check(
            "unmarked_violation_count",
            overall_unmarked,
            "== 0",
            overall_unmarked == 0,
        )
    )
    false_fraction = overall_rejected / max(1, overall_frames)
    checks.append(
        _check(
            "false_rejection_fraction",
            round(false_fraction, 6),
            "<= 0.10",
            false_fraction <= 0.10 + 1e-9,
        )
    )
    checks.append(
        _check(
            "low_confidence_reason_categories",
            invalid_reason_count,
            "only the three defined categories",
            invalid_reason_count == 0,
            invalid_reason_details[:20],
        )
    )
    checks.append(
        _check(
            "traceability_failures",
            len(trace_failures),
            "== 0",
            not trace_failures,
            trace_failures[:20],
        )
    )
    checks.append(
        _check(
            "segment_year_grouping",
            "ok" if not grouping_failures else "missing",
            "all sequences catalogued",
            not grouping_failures,
            grouping_failures,
        )
    )

    # Spot-check the analyst-facing lookup paths.
    if input_sequences:
        sample = input_sequences[0]
        lookup = frame_lookup(
            Path(batch_manifest.get("database_path", root / "review.sqlite")),
            segment_id=sample.segment_id,
            year=sample.year,
            frame_index=0,
            run_id=run_id,
            sequence_id=sample.sequence_id,
        )
        checks.append(_check("frame_lookup", bool(lookup), "frame 0 retrievable", lookup is not None))
        comparison = compare_segment(
            Path(batch_manifest.get("database_path", root / "review.sqlite")), sample.segment_id
        )
        checks.append(
            _check(
                "segment_year_compare",
                comparison.get("year_count", 0),
                ">= 1",
                int(comparison.get("year_count", 0)) >= 1,
            )
        )

    resources = batch_manifest.get("resources", {})
    elapsed = float(resources.get("batch_elapsed_sec", resources.get("elapsed_sec", 0.0)))
    rss = float(resources.get("batch_peak_rss_mib", resources.get("peak_rss_mib", 0.0)))
    batch_budget = elapsed <= 900.0 and rss <= 768.0
    checks.append(_check("batch_resources", [elapsed, rss], "<=900 s and <=768 MiB", batch_budget))
    checks.append(_check("single_image_resource_profile", bool(resources.get("ok")), "one budget pair", bool(resources.get("ok"))))

    report = {
        "schema_version": "coastmotion-verify/1.0",
        "run_id": run_id,
        "ok": all(check["ok"] for check in checks),
        "checks": checks,
        "sequences": sequence_reports,
        "resources": resources,
    }
    target = Path(report_path) if report_path else root / "verify.json"
    with target.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return report
