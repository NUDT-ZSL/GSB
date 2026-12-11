from __future__ import annotations

import json
import sqlite3
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from PIL import Image

from .inputs import angle_delta, load_tasks


ALLOWED_CATEGORIES = {"condition_conflict", "outline_break", "landmark_misplacement"}

CODE_CATEGORY = {
    "missing_environment_text": "condition_conflict",
    "missing_visibility": "condition_conflict",
    "pitch_beyond_coverage": "condition_conflict",
    "duplicate_azimuth": "condition_conflict",
    "out_of_order": "condition_conflict",
    "text_terrain_conflict": "condition_conflict",
    "terrain_gap": "outline_break",
    "no_terrain": "outline_break",
    "insufficient_overlap": "outline_break",
    "invalid_landmark_coordinate": "landmark_misplacement",
    "unknown_landmark_reference": "landmark_misplacement",
    "invalid_rescue_position": "landmark_misplacement",
}


@dataclass(slots=True)
class Check:
    check_id: str
    description: str
    ok: bool
    value: Any
    limit: Any
    details: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "description": self.description,
            "ok": self.ok,
            "value": self.value,
            "limit": self.limit,
            "details": self.details,
        }


@dataclass(slots=True)
class TaskEvaluation:
    task: Any
    manifest: dict[str, Any]
    frames: list[dict[str, Any]]
    contour_ratio: float
    contour_pairs: int
    landmark_median_deg: float
    landmark_pairs: int
    rescue_median_deg: float
    rescue_pairs: int
    ridge_max_error_norm: float
    valley_as_ridge_fraction: float
    image_failures: list[str] = field(default_factory=list)
    contour_failures: list[str] = field(default_factory=list)


def _median(values: Iterable[float]) -> float:
    values = list(values)
    return float(statistics.median(values)) if values else 0.0


def _frame_pair_metrics(
    first: dict[str, Any], second: dict[str, Any], wrapped: bool
) -> tuple[float, int, float, int, list[str]]:
    first_center = float(first["azimuth_deg"])
    second_center = float(second["azimuth_deg"])
    if wrapped:
        second_center += 360.0
    first_fov = float(first["horizontal_fov_deg"])
    second_fov = float(second["horizontal_fov_deg"])
    overlap_start = max(first_center - first_fov / 2.0, second_center - second_fov / 2.0)
    overlap_end = min(first_center + first_fov / 2.0, second_center + second_fov / 2.0)
    overlap = overlap_end - overlap_start
    if overlap <= 0.0:
        return 0.0, 0, 0.0, 0, [
            f"{first['direction_id']} 与 {second['direction_id']} 无重叠"
        ]

    first_points = {
        point["point_id"]: point for point in first.get("control_points", [])
    }
    second_points = {
        point["point_id"]: point for point in second.get("control_points", [])
    }
    expected_ids = [
        point_id
        for point_id in first_points
        if overlap_start - 1e-9 <= float(first_points[point_id]["azimuth_deg"]) <= overlap_end + 1e-9
    ]
    common_ids = sorted(set(expected_ids) & set(second_points))
    correspondence = (
        1.0 if not expected_ids else len(common_ids) / len(expected_ids)
    )
    failures: list[str] = []
    for point_id in common_ids:
        point = first_points[point_id]
        azimuth = float(point["azimuth_deg"])
        first_measured = (
            first_center + (float(point["x_norm"]) - 0.5) * first_fov
        ) % 360.0
        second_point = second_points[point_id]
        second_measured = (
            second_center % 360.0
            + (float(second_point["x_norm"]) - 0.5) * second_fov
        ) % 360.0
        if abs(angle_delta(first_measured, azimuth)) > 0.02:
            failures.append(f"{point_id} 在 {first['direction_id']} 的投影偏离")
        if abs(angle_delta(second_measured, azimuth)) > 0.02:
            failures.append(f"{point_id} 在 {second['direction_id']} 的投影偏离")

    first_landmarks = {
        item["landmark_id"]: item
        for item in first.get("landmark_projections", [])
        if item.get("in_frame") and item.get("projection")
    }
    second_landmarks = {
        item["landmark_id"]: item
        for item in second.get("landmark_projections", [])
        if item.get("in_frame") and item.get("projection")
    }
    landmark_errors: list[float] = []
    for landmark_id in sorted(set(first_landmarks) & set(second_landmarks)):
        first_bearing = float(first_landmarks[landmark_id]["projection"]["measured_bearing_deg"])
        second_bearing = float(second_landmarks[landmark_id]["projection"]["measured_bearing_deg"])
        landmark_errors.append(abs(angle_delta(first_bearing, second_bearing)))
    return correspondence, len(expected_ids), _median(landmark_errors), len(landmark_errors), failures


def evaluate_task(task: Any, manifest_path: Path) -> TaskEvaluation:
    with manifest_path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    frames = sorted(
        manifest["directions"], key=lambda item: int(item["nav_index"])
    )
    ridge_errors: list[float] = []
    valley_fractions: list[float] = []
    contour_ratios: list[float] = []
    contour_pairs = 0
    landmark_errors: list[float] = []
    landmark_pairs = 0
    rescue_errors: list[float] = []
    rescue_pairs = 0
    contour_failures: list[str] = []
    image_failures: list[str] = []

    global_rescue_bearings: list[float] = []
    for frame in frames:
        fov = float(frame["horizontal_fov_deg"])
        center = float(frame["azimuth_deg"])
        for point in frame.get("control_points", []):
            measured_x = 0.5 + angle_delta(float(point["azimuth_deg"]), center) / fov
            ridge_errors.append(abs(float(point["x_norm"]) - measured_x))
        valley_fractions.append(float(frame.get("valley_rendered_as_ridge_fraction", 0.0)))
        image_path = manifest_path.parents[2] / frame["image_path"]
        if not image_path.is_file():
            image_failures.append(f"{frame['direction_id']}: missing {image_path}")
        else:
            try:
                with Image.open(image_path) as image:
                    if image.size != (int(frame["width_px"]), int(frame["height_px"])):
                        image_failures.append(
                            f"{frame['direction_id']}: image size {image.size} != "
                            f"{(frame['width_px'], frame['height_px'])}"
                        )
            except OSError as error:
                image_failures.append(f"{frame['direction_id']}: {error}")
        annotation = frame.get("rescue_annotation") or {}
        if annotation.get("bearing_deg") is not None:
            true_bearing = float(annotation["bearing_deg"])
            global_rescue_bearings.append(true_bearing)
            if annotation.get("inside_frame") and annotation.get("measured_bearing_deg") is not None:
                measured = float(annotation["measured_bearing_deg"])
                rescue_errors.append(abs(angle_delta(measured, true_bearing)))

    if len(frames) > 1:
        for index, first in enumerate(frames):
            wrapped = index == len(frames) - 1
            second = frames[(index + 1) % len(frames)]
            ratio, expected_count, landmark_error, landmark_count, failures = _frame_pair_metrics(
                first, second, wrapped
            )
            contour_ratios.append(ratio)
            contour_pairs += expected_count
            contour_failures.extend(failures)
            if landmark_count:
                landmark_errors.append(landmark_error)
                landmark_pairs += landmark_count
    if len(global_rescue_bearings) > 1:
        reference = global_rescue_bearings[0]
        for bearing in global_rescue_bearings[1:]:
            rescue_errors.append(abs(angle_delta(bearing, reference)))
        rescue_pairs = len(global_rescue_bearings)

    return TaskEvaluation(
        task=task,
        manifest=manifest,
        frames=frames,
        contour_ratio=min(contour_ratios) if contour_ratios else 1.0,
        contour_pairs=contour_pairs,
        landmark_median_deg=_median(landmark_errors),
        landmark_pairs=landmark_pairs,
        rescue_median_deg=_median(rescue_errors),
        rescue_pairs=rescue_pairs,
        ridge_max_error_norm=max(ridge_errors, default=0.0),
        valley_as_ridge_fraction=max(valley_fractions, default=0.0),
        image_failures=image_failures,
        contour_failures=contour_failures,
    )


def _database_checks(
    db_path: Path,
    run_id: str,
    evaluations: list[TaskEvaluation],
) -> tuple[list[Check], dict[str, Any]]:
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    checks: list[Check] = []
    details: dict[str, Any] = {}
    try:
        run = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run is None:
            checks.append(
                Check("sqlite_run", "SQLite 中存在本轮批次记录", False, 0, 1)
            )
            return checks, details
        details["run"] = dict(run)
        expected_frames = sum(len(evaluation.frames) for evaluation in evaluations)
        direction_count = connection.execute(
            "SELECT COUNT(*) FROM directions WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        nav_count = connection.execute(
            "SELECT COUNT(*) FROM navigation_frames WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        checks.append(
            Check(
                "sqlite_coverage",
                "SQLite 覆盖全部方向与导航帧",
                direction_count == expected_frames and nav_count == expected_frames,
                {"directions": direction_count, "navigation": nav_count},
                expected_frames,
            )
        )

        incomplete_version_rows = connection.execute(
            """
            SELECT COUNT(*) FROM directions
            WHERE run_id = ? AND (
                environment_text = '' OR terrain_version = '' OR landmark_version = ''
            )
            """,
            (run_id,),
        ).fetchone()[0]
        checks.append(
            Check(
                "review_versions",
                "每个方向可回看环境文本、地形版本与地标版本",
                incomplete_version_rows == 0,
                incomplete_version_rows,
                0,
            )
        )

        unclassified = connection.execute(
            """
            SELECT COUNT(*) FROM directions
            WHERE run_id = ? AND status = 'alternative' AND (
                reason_category IS NULL OR reason_category NOT IN
                ('condition_conflict', 'outline_break', 'landmark_misplacement')
                OR reason_refs_json = '[]'
            )
            """,
            (run_id,),
        ).fetchone()[0]
        checks.append(
            Check(
                "review_classification",
                "所有不一致方向均有唯一类别和涉及引用",
                unclassified == 0,
                unclassified,
                0,
            )
        )

        missing_status = connection.execute(
            """
            SELECT COUNT(*) FROM navigation_frames
            WHERE run_id = ? AND (status IS NULL OR status = '')
            """,
            (run_id,),
        ).fetchone()[0]
        alt_without_substitute = connection.execute(
            """
            SELECT COUNT(*) FROM navigation_frames
            WHERE run_id = ? AND status = 'alternative'
              AND (substitute_source_json IS NULL OR substitute_source_json = 'null')
            """,
            (run_id,),
        ).fetchone()[0]
        checks.append(
            Check(
                "navigation_status",
                "导航帧状态与替代来源无缺失",
                missing_status == 0 and alt_without_substitute == 0,
                {"missing_status": missing_status, "missing_substitute": alt_without_substitute},
                0,
            )
        )

        text_contradictions = connection.execute(
            """
            SELECT COUNT(*) FROM text_entries
            WHERE run_id = ? AND is_contradiction = 1
              AND (terrain_segment_id = '' OR char_start < 0 OR text = '')
            """,
            (run_id,),
        ).fetchone()[0]
        checks.append(
            Check(
                "text_contradiction_locators",
                "环境描述矛盾可定位到具体文本条目与地形分段",
                text_contradictions == 0,
                text_contradictions,
                0,
            )
        )

        category_mismatches = 0
        finding_total = 0
        for row in connection.execute(
            "SELECT direction_id, reason_category, findings_json FROM directions WHERE run_id = ?",
            (run_id,),
        ):
            for finding in json.loads(row["findings_json"]):
                finding_total += 1
                expected = CODE_CATEGORY.get(finding.get("code"))
                if expected and expected != finding.get("category"):
                    category_mismatches += 1
            if row["reason_category"] is not None and row["reason_category"] not in ALLOWED_CATEGORIES:
                category_mismatches += 1
        checks.append(
            Check(
                "category_accuracy",
                "依据类别与发现来源一致",
                category_mismatches == 0,
                category_mismatches,
                0,
                [f"checked {finding_total} finding(s)"],
            )
        )
    finally:
        connection.close()
    return checks, details


def verify_batch(
    input_path: str | Path,
    output_dir: str | Path,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    source = Path(input_path)
    output = Path(output_dir)
    manifest_file = output / "manifest.json"
    if not manifest_file.is_file():
        raise FileNotFoundError(f"batch manifest not found: {manifest_file}")
    with manifest_file.open("r", encoding="utf-8") as handle:
        batch_manifest = json.load(handle)
    tasks = {task.task_id: task for task in load_tasks(source)}
    evaluations: list[TaskEvaluation] = []
    task_details: list[dict[str, Any]] = []
    missing_tasks: list[str] = []
    for summary in batch_manifest["tasks"]:
        task_id = summary["task_id"]
        task = tasks.get(task_id)
        if task is None:
            missing_tasks.append(task_id)
            continue
        manifest_path = output / summary["manifest_path"]
        evaluation = evaluate_task(task, manifest_path)
        evaluations.append(evaluation)
        task_details.append(
            {
                "task_id": task_id,
                "direction_count": len(evaluation.frames),
                "contour_correspondence": evaluation.contour_ratio,
                "contour_control_points": evaluation.contour_pairs,
                "landmark_median_bearing_error_deg": evaluation.landmark_median_deg,
                "landmark_pairs": evaluation.landmark_pairs,
                "rescue_median_bearing_error_deg": evaluation.rescue_median_deg,
                "ridge_max_x_error_fraction": evaluation.ridge_max_error_norm,
                "valley_as_ridge_fraction": evaluation.valley_as_ridge_fraction,
                "image_failures": evaluation.image_failures,
                "contour_failures": evaluation.contour_failures,
            }
        )

    checks: list[Check] = []
    checks.append(
        Check(
            "task_scope",
            "任务数处于 3..12",
            3 <= len(evaluations) <= 12,
            len(evaluations),
            "3..12",
            missing_tasks,
        )
    )
    direction_counts = [len(evaluation.frames) for evaluation in evaluations]
    checks.append(
        Check(
            "direction_scope",
            "每任务方向数处于 8..36",
            bool(direction_counts) and all(8 <= count <= 36 for count in direction_counts),
            direction_counts,
            "8..36",
        )
    )
    ridge_max = max((evaluation.ridge_max_error_norm for evaluation in evaluations), default=1.0)
    checks.append(
        Check(
            "ridge_alignment",
            "逐方向山脊横向位置偏差不超过画幅宽度 6%",
            ridge_max <= 0.06,
            ridge_max,
            0.06,
        )
    )
    valley_max = max(
        (evaluation.valley_as_ridge_fraction for evaluation in evaluations), default=1.0
    )
    checks.append(
        Check(
            "valley_not_ridge",
            "被判为沟谷的区段生成为脊线的比例不高于 0.1",
            valley_max <= 0.1,
            valley_max,
            0.1,
        )
    )
    contour_min = min((evaluation.contour_ratio for evaluation in evaluations), default=0.0)
    checks.append(
        Check(
            "adjacent_contour",
            "相邻方向重叠区山脊转折点对应比例不低于 0.85",
            contour_min >= 0.85,
            contour_min,
            0.85,
            [
                failure
                for evaluation in evaluations
                for failure in evaluation.contour_failures[:5]
            ],
        )
    )
    checks.append(
        Check(
            "contour_sample_coverage",
            "每个任务的重叠区都实际输出了可用于比对的脊线转折点",
            bool(evaluations)
            and all(evaluation.contour_pairs > 0 for evaluation in evaluations),
            [evaluation.contour_pairs for evaluation in evaluations],
            ">0 per task",
        )
    )
    landmark_max = max(
        (evaluation.landmark_median_deg for evaluation in evaluations), default=999.0
    )
    checks.append(
        Check(
            "adjacent_landmarks",
            "跨方向地标投影方位角偏差中位数不超过 4 度",
            landmark_max <= 4.0,
            landmark_max,
            4.0,
            [
                f"{evaluation.task.task_id}: landmark pairs={evaluation.landmark_pairs}"
                for evaluation in evaluations
                if evaluation.landmark_pairs == 0
            ],
        )
    )
    checks.append(
        Check(
            "landmark_output_coverage",
            "每个任务都在相邻帧重叠区输出并比对地标",
            bool(evaluations)
            and all(evaluation.landmark_pairs > 0 for evaluation in evaluations),
            [evaluation.landmark_pairs for evaluation in evaluations],
            ">0 per task",
        )
    )
    rescue_max = max(
        (evaluation.rescue_median_deg for evaluation in evaluations), default=999.0
    )
    checks.append(
        Check(
            "rescue_annotation",
            "呼救点方向间方位角偏差中位数不超过 4 度",
            rescue_max <= 4.0,
            rescue_max,
            4.0,
            [
                f"{evaluation.task.task_id}: annotated={evaluation.rescue_pairs}/"
                f"{len(evaluation.frames)}"
                for evaluation in evaluations
                if evaluation.rescue_pairs != len(evaluation.frames)
            ],
        )
    )
    checks.append(
        Check(
            "rescue_output_coverage",
            "每个方向都输出呼救点预估方位标注",
            bool(evaluations)
            and all(
                evaluation.rescue_pairs == len(evaluation.frames)
                for evaluation in evaluations
            ),
            {
                evaluation.task.task_id: {
                    "annotated": evaluation.rescue_pairs,
                    "directions": len(evaluation.frames),
                }
                for evaluation in evaluations
            },
            "all directions",
        )
    )
    image_failures = [
        f"{evaluation.task.task_id}: {failure}"
        for evaluation in evaluations
        for failure in evaluation.image_failures
    ]
    checks.append(
        Check(
            "image_integrity",
            "全部参照画面存在且尺寸符合画幅声明",
            not image_failures,
            len(image_failures),
            0,
            image_failures[:20],
        )
    )

    unclassified = 0
    regeneration_total = 0
    total_directions = 0
    nav_errors: list[str] = []
    for evaluation in evaluations:
        task = evaluation.task
        frames = evaluation.frames
        total_directions += len(frames)
        for frame in frames:
            if frame["status"] == "alternative":
                if frame.get("reason_category") not in ALLOWED_CATEGORIES or not frame.get("reason_refs"):
                    unclassified += 1
                if frame.get("substitute_source") is None:
                    unclassified += 1
            if frame.get("regenerated"):
                regeneration_total += 1
        expected_azimuths = sorted(direction.azimuth_deg for direction in task.directions)
        actual_azimuths = [float(frame["azimuth_deg"]) for frame in frames]
        if len(expected_azimuths) != len(actual_azimuths):
            nav_errors.append(f"{task.task_id}: expected {len(expected_azimuths)} got {len(actual_azimuths)}")
        for index in range(min(len(expected_azimuths), len(actual_azimuths))):
            if abs(angle_delta(actual_azimuths[index], expected_azimuths[index])) > 1e-6:
                nav_errors.append(
                    f"{task.task_id}: nav index {index} azimuth mismatch"
                )
            if index and actual_azimuths[index] + 1e-9 < actual_azimuths[index - 1]:
                nav_errors.append(f"{task.task_id}: nav azimuth not sorted at {index}")
    checks.append(
        Check(
            "attribution",
            "无法归类方向数为 0",
            unclassified == 0,
            unclassified,
            0,
        )
    )
    regeneration_fraction = regeneration_total / max(1, total_directions)
    checks.append(
        Check(
            "regeneration_bound",
            "须重新生成方向数不超过全部方向 25%",
            regeneration_fraction <= 0.25 + 1e-9,
            regeneration_fraction,
            0.25,
        )
    )
    checks.append(
        Check(
            "navigation_sequence",
            "导航序列覆盖全部方向、按方位角排序且差异帧数为 0",
            not nav_errors,
            len(nav_errors),
            0,
            nav_errors[:20],
        )
    )

    db_path = Path(batch_manifest["database_path"])
    db_checks, db_details = _database_checks(db_path, batch_manifest["run_id"], evaluations)
    checks.extend(db_checks)
    resources = batch_manifest.get("resources", {})
    resources_ok = bool(resources.get("ok"))
    checks.append(
        Check(
            "resource_envelope",
            "端到端耗时与峰值常驻内存满足对应档位",
            resources_ok,
            {
                "elapsed_sec": resources.get("elapsed_sec"),
                "peak_rss_mib": resources.get("peak_rss_mib"),
            },
            {
                "elapsed_sec": 1200.0,
                "peak_rss_mib": "512 if <=600s else 768",
            },
        )
    )
    report = {
        "schema_version": "1.0",
        "run_id": batch_manifest.get("run_id"),
        "ok": all(check.ok for check in checks),
        "checks": [check.payload() for check in checks],
        "tasks": task_details,
        "database": db_details,
    }
    if report_path:
        destination = Path(report_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
    return report
