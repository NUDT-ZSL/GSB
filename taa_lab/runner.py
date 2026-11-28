"""Top-level run orchestration, resume and quality reporting."""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import write_preview_arrays
from .config import PIPELINE_VERSION, SNAPSHOT_VERSION
from .imaging import write_ppm
from .pipeline import process_frame, processing_parameters, write_json
from .scene import Scene, load_scene
from .snapshot import SnapshotStore, config_hash


def _mean_present(values: list[float | None]) -> float | None:
    present = [float(value) for value in values if value is not None]
    return float(np.mean(present)) if present else None


def build_quality_report_from_qualities(
    frames: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    failed: list[dict[str, Any]] = []
    for quality in frames:
        reasons: list[str] = []
        if not quality["sharpness"]["pass"]:
            reasons.append("sharpness")
        if not quality["temporal_stability"]["pass"]:
            reasons.append("temporal_stability")
        if reasons:
            failed.append({"frame": quality["frame"], "reasons": reasons})
    return {
        "pipeline_version": PIPELINE_VERSION,
        "metric_definitions": {
            "sharpness": "mean(gx^2 + gy^2) over luminance; Sobel kernels scaled by 1/8; reflect borders",
            "temporal_stability": "mean absolute luminance difference between adjacent output frames",
            "sharpness_comparison": "final TAA vs morphological spatial AA and vs high-sample reference",
            "temporal_comparison": "final TAA adjacent-frame luma MAD vs raw single-sample adjacent-frame luma MAD",
        },
        "thresholds": config["quality"],
        "frames": frames,
        "aggregate": {
            "frame_count": len(frames),
            "mean_gradient_energy_final": _mean_present(
                [item["sharpness"]["gradient_energy_final"] for item in frames]
            ),
            "mean_gradient_energy_spatial_aa": _mean_present(
                [item["sharpness"]["gradient_energy_spatial_aa"] for item in frames]
            ),
            "mean_gradient_energy_reference": _mean_present(
                [item["sharpness"]["gradient_energy_reference"] for item in frames]
            ),
            "mean_sharpness_ratio_vs_spatial_aa": _mean_present(
                [item["sharpness"]["ratio_vs_spatial_aa"] for item in frames]
            ),
            "mean_temporal_ratio_vs_raw": _mean_present(
                [item["temporal_stability"]["ratio_vs_raw"] for item in frames]
            ),
            "pass": not failed,
        },
        "failed_frames": failed,
        "not_meeting_frames": failed,
    }


def build_quality_report(store: SnapshotStore, config: dict[str, Any]) -> dict[str, Any]:
    frames = [store.read_json(int(entry["frame"]), "quality.json") for entry in store.entries()]
    return build_quality_report_from_qualities(frames, config)


def _write_previews(out: Path, scene: Scene, store: SnapshotStore) -> None:
    for entry in store.entries():
        frame = int(entry["frame"])
        target = out / "frames" / f"{frame:06d}"
        write_ppm(target / "final_color.ppm", store.load_array(frame, "final_color.npy"))
        write_ppm(target / "spatial_aa.ppm", store.load_array(frame, "spatial_aa.npy"))
        write_ppm(target / "reference.ppm", scene.load_frame(frame).reference)
        write_preview_arrays(
            target,
            {
                "motion_vectors": store.load_array(frame, "motion_vectors.npy"),
                "motion_confidence": store.load_array(frame, "motion_confidence.npy"),
                "validity_mask": store.load_array(frame, "validity_mask.npy"),
                "ghost_mask": store.load_array(frame, "ghost_mask.npy"),
                "history_weight": store.load_array(frame, "history_weight.npy"),
            },
        )


def run_scene(
    scene_root: str | Path,
    output_dir: str | Path,
    *,
    config: dict[str, Any] | None = None,
    resume: bool = True,
    kill_after_commit: int | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    scene = load_scene(scene_root)
    cfg = scene.config if config is None else config
    runtime_config_hash = config_hash(cfg)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    store = SnapshotStore(out, scene.signature, runtime_config_hash)
    recovery = store.open()
    if not resume and store.next_frame > 0:
        # A fresh run in an existing directory is deliberately explicit: move
        # the old snapshot aside instead of trusting any committed prefix.
        invalidation = {
            "status": "invalidated",
            "reason": "fresh run requested with resume disabled",
            "at": time.time(),
        }
        write_json(out / "snapshot_invalidation.json", invalidation)
        shutil.rmtree(store.root)
        store = SnapshotStore(out, scene.signature, runtime_config_hash)
        recovery = store.open()

    if kill_after_commit is None:
        raw_kill = os.environ.get("TAA_KILL_AFTER_COMMIT")
        if raw_kill:
            try:
                kill_after_commit = int(raw_kill)
            except ValueError:
                kill_after_commit = None

    started_from = store.next_frame
    processed: list[int] = []
    previous = None
    history_color = None
    previous_final = None
    if started_from > 0 and started_from <= scene.frame_count:
        previous = scene.load_frame(started_from - 1)
        history_color = store.load_array(started_from - 1, "final_color.npy")
        previous_final = history_color

    for frame_index in range(started_from, scene.frame_count):
        frame = scene.load_frame(frame_index)
        if frame_index == 0:
            previous = frame
            history_color = frame.history_color
            previous_final = None
        if previous is None or history_color is None:
            raise RuntimeError("pipeline history initialization failed")
        if progress is not None:
            progress(
                f"processing frame {frame_index + 1}/{scene.frame_count} "
                f"(resume start {started_from})"
            )
        result = process_frame(frame, previous, history_color, previous_final, cfg)
        store.commit_frame(frame_index, result)
        processed.append(frame_index)
        if kill_after_commit is not None and frame_index == int(kill_after_commit):
            if progress is not None:
                progress(f"test termination requested after committed frame {frame_index}")
            os._exit(137)
        previous = frame
        history_color = result["final_color"]
        previous_final = result["final_color"]

    if store.next_frame == scene.frame_count:
        store.mark_complete()
    store.materialize(out / "frames")
    _write_previews(out, scene, store)
    quality_report = build_quality_report(store, cfg)
    write_json(out / "quality_report.json", quality_report)
    write_json(out / "processing_parameters.json", processing_parameters(cfg))
    run_manifest = {
        "pipeline_version": PIPELINE_VERSION,
        "snapshot_version": SNAPSHOT_VERSION,
        "scene_root": str(scene.root),
        "scene_signature": scene.signature,
        "config_hash": runtime_config_hash,
        "frame_count": scene.frame_count,
        "started_from_frame": started_from,
        "processed_frames": processed,
        "resumed": started_from > 0,
        "snapshot_recovery": recovery,
        "complete": store.complete,
        "last_committed": store.last_committed,
        "quality_pass": quality_report["aggregate"]["pass"],
    }
    write_json(out / "run_manifest.json", run_manifest)
    return run_manifest
