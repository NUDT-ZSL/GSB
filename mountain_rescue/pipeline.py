from __future__ import annotations

import json
import math
import resource
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .audit import AuditResult, audit_task
from .inputs import Direction, Task, angle_delta, load_tasks, task_warnings
from .render import FrameRenderer
from .storage import ReviewStore
from .terrain import TerrainModel


ProgressCallback = Callable[[str], None]


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    temporary.replace(path)


def _peak_rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _nearest_consistent(
    direction: Direction,
    ordered: list[Direction],
    audits: dict[str, AuditResult],
    frames_by_reported_index: dict[int, dict[str, Any]],
) -> dict[str, Any] | None:
    candidates = [
        item
        for item in ordered
        if audits[item.direction_id].status == "ok"
        and item.reported_index != direction.reported_index
    ]
    if not candidates:
        return None
    candidate = min(
        candidates,
        key=lambda item: (
            abs(angle_delta(item.azimuth_deg, direction.azimuth_deg)),
            item.reported_index,
        ),
    )
    source_frame = frames_by_reported_index[candidate.reported_index]
    return {
        "type": "nearest_consistent_frame",
        "direction_id": candidate.direction_id,
        "reported_index": candidate.reported_index,
        "azimuth_deg": candidate.azimuth_deg,
        "image_path": source_frame["image_path"],
        "terrain_version": candidate_frame_version(source_frame),
        "landmark_version": source_frame["landmark_version"],
        "landmark_ids": [
            item["landmark_id"]
            for item in source_frame["landmark_projections"]
            if item["in_frame"]
        ],
        "review_points": [
            f"以{candidate.direction_id}（方位角{candidate.azimuth_deg:.1f}°）作为替代参照",
            "在岔沟口同时核对该替代帧的橙色脊线、蓝色沟谷和菱形地标投影",
        ],
    }


def candidate_frame_version(frame: dict[str, Any]) -> str:
    return str(frame.get("terrain_version", "unknown"))


def _terrain_fallback_source(direction: Direction, task: Task) -> dict[str, Any]:
    return {
        "type": "terrain_reference",
        "direction_id": None,
        "reported_index": None,
        "azimuth_deg": direction.azimuth_deg,
        "image_path": None,
        "terrain_version": task.terrain_version,
        "landmark_version": task.landmarks_version,
        "review_points": [
            f"本轮无一致方向可借用，按地形摘要{task.terrain_version}在方位角"
            f"{direction.azimuth_deg:.1f}°重建轮廓",
            "该方向仅作地形复核，不得单独作为岔沟口行进依据",
        ],
    }


def _task_manifest(
    run_id: str,
    task: Task,
    terrain: TerrainModel,
    ordered: list[Direction],
    metadata_frames: list[dict[str, Any]],
    warnings: list[str],
    regenerated_indices: set[int],
) -> dict[str, Any]:
    navigation_frames: list[dict[str, Any]] = []
    previous_azimuth: float | None = None
    for seq, frame in enumerate(metadata_frames):
        delta = (
            None
            if previous_azimuth is None
            else float(frame["azimuth_deg"] - previous_azimuth)
        )
        navigation_frames.append(
            {
                "seq": seq,
                "direction_id": frame["direction_id"],
                "reported_index": frame["reported_index"],
                "azimuth_deg": frame["azimuth_deg"],
                "previous_delta_deg": delta,
                "status": frame["status"],
                "reason_category": frame["reason_category"],
                "substitute_source": frame["substitute_source"],
                "image_path": frame["image_path"],
                "status_present": True,
            }
        )
        previous_azimuth = float(frame["azimuth_deg"])
    reviews = [
        {
            "direction_id": frame["direction_id"],
            "reported_index": frame["reported_index"],
            "reason_category": frame["reason_category"],
            "reason_category_label": frame["reason_category_label"],
            "reason_detail": frame["reason_detail"],
            "reason_refs": frame["reason_refs"],
            "substitute_source": frame["substitute_source"],
            "review_points": frame["review_points"],
        }
        for frame in metadata_frames
        if frame["status"] != "ok"
    ]
    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "task_id": task.task_id,
        "rescue": {
            "summary": task.rescue_summary,
            "point": {
                "lat": task.rescue_point.lat,
                "lon": task.rescue_point.lon,
                "elevation_m": task.rescue_point.elevation_m,
            },
            "observer": {
                "lat": task.observer.lat,
                "lon": task.observer.lon,
                "elevation_m": task.observer.elevation_m,
            },
        },
        "versions": {
            "terrain": task.terrain_version,
            "landmarks": task.landmarks_version,
        },
        "terrain_segments": list(terrain.terrain_segment_payload()),
        "landmarks": [
            {
                "landmark_id": landmark.landmark_id,
                "name": landmark.name,
                "lat": landmark.lat,
                "lon": landmark.lon,
                "elevation_m": landmark.elevation_m,
                "visibility": landmark.visibility,
            }
            for landmark in task.landmarks
        ],
        "directions": metadata_frames,
        "navigation_frames": navigation_frames,
        "review_queue": reviews,
        "summary": {
            "direction_count": len(metadata_frames),
            "ordered_direction_count": len(ordered),
            "alternative_count": len(reviews),
            "regenerated_count": len(regenerated_indices),
            "review_fraction": len(reviews) / max(1, len(metadata_frames)),
            "all_directions_in_navigation": len(navigation_frames)
            == len(metadata_frames),
            "max_control_x_error_norm": max(
                (
                    float(frame["max_control_x_error_norm"])
                    for frame in metadata_frames
                ),
                default=0.0,
            ),
            "max_valley_rendered_as_ridge_fraction": max(
                (
                    float(frame["valley_rendered_as_ridge_fraction"])
                    for frame in metadata_frames
                ),
                default=0.0,
            ),
            "warnings": warnings,
        },
    }


def generate_batch(
    input_path: str | Path,
    output_dir: str | Path,
    db_path: str | Path | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    source = Path(input_path)
    output_root = Path(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    database = Path(db_path) if db_path else output_root / "review.sqlite"
    run_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()

    def notify(message: str) -> None:
        if progress:
            progress(message)

    tasks = load_tasks(source)
    store = ReviewStore(database)
    store.start_run(run_id, created_at, str(source.resolve()), str(output_root.resolve()))
    notify(f"loaded {len(tasks)} task(s); run {run_id}")

    task_summaries: list[dict[str, Any]] = []
    total_directions = 0
    total_alternatives = 0
    total_regenerated = 0
    status = "complete"
    try:
        for task_index, task in enumerate(tasks):
            notify(
                f"task {task_index + 1}/{len(tasks)} {task.task_id}: "
                f"{len(task.directions)} direction(s)"
            )
            warnings = task_warnings(task)
            terrain = TerrainModel(task)
            audits, ordered = audit_task(task, terrain)
            renderer = FrameRenderer(task, terrain, output_root)
            frames_by_reported_index: dict[int, dict[str, Any]] = {}
            for nav_index, direction in enumerate(ordered):
                frame = renderer.render(
                    direction,
                    audits[direction.direction_id],
                    nav_index,
                    len(ordered),
                    None,
                )
                frames_by_reported_index[direction.reported_index] = frame

            alternatives: dict[int, dict[str, Any] | None] = {}
            for direction in ordered:
                audit = audits[direction.direction_id]
                if audit.status == "ok":
                    alternatives[direction.reported_index] = None
                    continue
                substitutes = _nearest_consistent(
                    direction, ordered, audits, frames_by_reported_index
                )
                if substitutes is None:
                    substitutes = _terrain_fallback_source(direction, task)
                alternatives[direction.reported_index] = substitutes
                frames_by_reported_index[direction.reported_index][
                    "substitute_source"
                ] = substitutes

            candidates = [
                direction
                for direction in ordered
                if audits[direction.direction_id].regenerate
            ]
            regeneration_cap = int(math.floor(len(ordered) * 0.25))
            regenerated_directions = candidates[:regeneration_cap]
            regenerated_indices = {
                direction.reported_index for direction in regenerated_directions
            }
            for direction in regenerated_directions:
                frame = renderer.render(
                    direction,
                    audits[direction.direction_id],
                    ordered.index(direction),
                    len(ordered),
                    alternatives[direction.reported_index],
                )
                frame["regenerated"] = True
                frames_by_reported_index[direction.reported_index] = frame

            metadata_frames = [
                frames_by_reported_index[direction.reported_index]
                for direction in ordered
            ]
            manifest = _task_manifest(
                run_id, task, terrain, ordered, metadata_frames, warnings, regenerated_indices
            )
            manifest_relative = (
                f"manifests/{_safe(task.task_id)}/task_manifest.json"
            )
            _write_json(output_root / manifest_relative, manifest)
            store.add_task(
                run_id,
                task,
                manifest_relative,
                metadata_frames,
                {
                    direction.direction_id: alternatives[direction.reported_index]
                    for direction in ordered
                },
                regenerated_indices,
            )
            total_directions += len(ordered)
            total_alternatives += manifest["summary"]["alternative_count"]
            total_regenerated += len(regenerated_indices)
            task_summaries.append(
                {
                    "task_id": task.task_id,
                    "manifest_path": manifest_relative,
                    "direction_count": len(ordered),
                    "alternative_count": manifest["summary"]["alternative_count"],
                    "regenerated_count": len(regenerated_indices),
                    "warnings": warnings,
                }
            )
            notify(
                f"task {task.task_id}: {len(ordered)} frame(s), "
                f"{manifest['summary']['alternative_count']} alternative(s)"
            )
    except Exception:
        status = "failed"
        raise
    finally:
        elapsed_sec = time.perf_counter() - started
        peak_rss_mib = _peak_rss_mib()
        if elapsed_sec <= 600.0:
            target_rss_mib = 512.0
        elif elapsed_sec <= 1200.0:
            target_rss_mib = 768.0
        else:
            target_rss_mib = 768.0
        resources_ok = peak_rss_mib <= target_rss_mib and elapsed_sec <= 1200.0
        store.finish_run(
            run_id,
            status,
            elapsed_sec,
            peak_rss_mib,
            len(tasks),
            total_directions,
            total_alternatives,
            total_regenerated,
            resources_ok,
            target_rss_mib,
        )
        store.close()

    elapsed_sec = time.perf_counter() - started
    peak_rss_mib = _peak_rss_mib()
    if elapsed_sec <= 600.0:
        target_rss_mib = 512.0
    elif elapsed_sec <= 1200.0:
        target_rss_mib = 768.0
    else:
        target_rss_mib = 768.0
    resources_ok = peak_rss_mib <= target_rss_mib and elapsed_sec <= 1200.0
    batch_manifest = {
        "schema_version": "1.0",
        "run_id": run_id,
        "created_at": created_at,
        "status": status,
        "input_path": str(source.resolve()),
        "output_dir": str(output_root.resolve()),
        "database_path": str(database.resolve()),
        "task_count": len(tasks),
        "direction_count": total_directions,
        "alternative_count": total_alternatives,
        "regenerated_count": total_regenerated,
        "regenerated_fraction": total_regenerated / max(1, total_directions),
        "resources": {
            "elapsed_sec": elapsed_sec,
            "peak_rss_mib": peak_rss_mib,
            "target_rss_mib": target_rss_mib,
            "elapsed_limit_sec": 1200.0,
            "ok": resources_ok,
        },
        "tasks": task_summaries,
        "review_database": str(database.resolve()),
        "review_query_example": (
            f"python -m mountain_rescue review --db {database} "
            f"--task {tasks[0].task_id if tasks else 'TASK'} --direction DIRECTION"
        ),
    }
    _write_json(output_root / "manifest.json", batch_manifest)
    notify(
        f"done: {total_directions} frame(s) in {elapsed_sec:.1f}s, "
        f"peak RSS {peak_rss_mib:.1f} MiB"
    )
    return batch_manifest


def _safe(value: str) -> str:
    return "".join(
        character if character.isalnum() or character in "-_." else "_"
        for character in value
    )[:96] or "item"
