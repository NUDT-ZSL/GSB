"""End-to-end project construction, evaluation and project-local rendering."""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import AnalysisResult, analyze_sources
from .constants import (
    CAMERAS,
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    DATA_DIR,
    DEFAULT_SEED,
    DURATION_S,
    FPS,
    PROJECTS_DIR,
    PROJECT_SCHEMA_VERSION,
    SAMPLE_RATE,
    SYNC_THRESHOLD_S,
)
from .layout import create_layout, layout_quality
from .render import render_segment_from_project
from .segments import detect_cue_onset, detect_gesture_frame
from .signal import (
    estimate_pulse_sync_error,
    fit_first_order,
    resample_to_unified,
)
from .timebase import build_unified_frame_plans
from .utils import (
    read_json,
    relative_path,
    sha256_file,
    write_json,
    write_npy,
    write_wav,
)


def project_name_for_seed(seed: int) -> str:
    return f"seed_{seed}"


def _project_relative(root: Path, path: Path) -> str:
    return relative_path(root, path)


def _source_for_frame(
    frame_plans: list[dict[str, Any]],
    unified_frame: int,
    camera: str,
    *,
    search_radius: int = 4,
) -> tuple[dict[str, Any] | None, int | None]:
    for distance in range(search_radius + 1):
        for candidate_index in (unified_frame, unified_frame - distance, unified_frame + distance):
            if candidate_index < 0 or candidate_index >= len(frame_plans):
                continue
            source = frame_plans[candidate_index]["sources"].get(camera)
            if source is not None:
                return source, candidate_index
    return None, None


def _copy_frame(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(source.read_bytes())


def _segment_pair_estimates(
    analysis: AnalysisResult,
    start_global_s: float,
    end_global_s: float,
    used_cameras: set[str],
) -> dict[str, Any]:
    estimates: dict[str, Any] = {}
    margin = 0.35
    for pair in analysis.document["pairs"]:
        pair_id = pair["pair_id"]
        left, right = pair["cameras"]
        if left not in used_cameras or right not in used_cameras:
            continue
        left_model = analysis.document["cameras"][left]
        matches = analysis.pair_matches[pair_id]
        selected = []
        for event in matches:
            event_global = (
                left_model["offset_s"]
                + left_model["rate"] * event.camera_a_time_s
            )
            if start_global_s - margin <= event_global <= end_global_s + margin:
                selected.append(event)
        fit = fit_first_order(
            np.array([event.camera_a_time_s for event in selected]),
            np.array([event.camera_b_time_s for event in selected]),
        )
        estimates[pair_id] = {
            "event_count": len(selected),
            "window_global_s": [start_global_s - margin, end_global_s + margin],
            "fitted_from_events": fit,
            "applied_global": pair["applied"],
            "residuals_ms": fit.get("residuals_ms", []),
        }
    return estimates


def _materialize_segment(
    *,
    project_root: Path,
    data_root: Path,
    manifest: dict[str, Any],
    analysis: AnalysisResult,
    segment_annotation: dict[str, Any],
    frame_plans: list[dict[str, Any]],
    aligned_audio: dict[str, np.ndarray],
    layout_overrides: dict[str, Any] | None,
    sync_threshold_s: float,
    snap_start_global_s: float | None = None,
) -> dict[str, Any]:
    segment_id = segment_annotation["id"]
    source_camera = segment_annotation["source_camera"]
    main_camera = segment_annotation["main_camera"]
    pip_camera = segment_annotation["pip_camera"]
    source_model = analysis.document["cameras"][source_camera]
    start_global = (
        source_model["offset_s"]
        + source_model["rate"] * segment_annotation["source_local_start_s"]
    )
    if snap_start_global_s is not None:
        start_global = float(snap_start_global_s)
    end_global = (
        source_model["offset_s"]
        + source_model["rate"] * segment_annotation["source_local_end_s"]
    )
    start_tick = int(round(start_global * SAMPLE_RATE))
    end_tick = int(round(end_global * SAMPLE_RATE))
    start_frame = max(0, int(math.ceil(start_global * FPS)))
    end_frame = min(len(frame_plans), int(math.ceil(end_global * FPS)))
    if end_frame <= start_frame:
        raise ValueError(f"Empty unified frame range for {segment_id}")

    segment_dir = project_root / "segments" / segment_id
    main_images_dir = segment_dir / "layers" / "main"
    pip_images_dir = segment_dir / "layers" / "pip"
    main_images_dir.mkdir(parents=True, exist_ok=True)
    pip_images_dir.mkdir(parents=True, exist_ok=True)

    mask_descriptor = manifest["cameras"][main_camera]
    mask_volume = np.load(
        data_root / mask_descriptor["mask_path"], mmap_mode="r", allow_pickle=False
    )
    segment_frame_plan: list[dict[str, Any]] = []
    main_masks: list[np.ndarray] = []
    for local_index, unified_frame in enumerate(range(start_frame, end_frame)):
        plan = frame_plans[unified_frame]
        main_source, _ = _source_for_frame(frame_plans, unified_frame, main_camera)
        pip_source, _ = _source_for_frame(frame_plans, unified_frame, pip_camera)
        if main_source is None or pip_source is None:
            raise ValueError(
                f"Missing source frame for {segment_id} at unified frame {unified_frame}"
            )
        main_path = data_root / main_source["path"]
        pip_path = data_root / pip_source["path"]
        main_destination = main_images_dir / f"main_{local_index:04d}.ppm"
        pip_destination = pip_images_dir / f"pip_{local_index:04d}.ppm"
        _copy_frame(main_path, main_destination)
        _copy_frame(pip_path, pip_destination)
        main_masks.append(
            np.asarray(mask_volume[main_source["local_frame"]], dtype=np.uint8)
        )
        segment_frame_plan.append(
            {
                "unified_frame": int(unified_frame),
                "unified_tick": int(plan["unified_tick"]),
                "unified_time_s": float(plan["unified_time_s"]),
                "main_image": _project_relative(project_root, main_destination),
                "main_source_frame": int(main_source["local_frame"]),
                "main_source_timecode_s": float(main_source["local_timecode_s"]),
                "main_remapped_tick": int(main_source["remapped_tick"]),
                "main_time_delta_ms": float(main_source["time_delta_ms"]),
                "pip_image": _project_relative(project_root, pip_destination),
                "pip_source_frame": int(pip_source["local_frame"]),
                "pip_source_timecode_s": float(pip_source["local_timecode_s"]),
                "pip_remapped_tick": int(pip_source["remapped_tick"]),
                "pip_time_delta_ms": float(pip_source["time_delta_ms"]),
            }
        )

    masks_array = np.stack(main_masks, axis=0).astype(np.uint8)
    masks_path = segment_dir / "layers" / "main_masks.npy"
    write_npy(masks_path, masks_array)

    layout = create_layout(
        masks_array,
        main_camera=main_camera,
        pip_camera=pip_camera,
        subtitle_text=f"{segment_id} {segment_annotation['caption']}",
        overrides=layout_overrides,
    )
    layout["subtitle"]["caption"] = (
        f"{segment_id}  {segment_annotation['caption']}"
    )

    cue_approximation = (
        source_model["offset_s"]
        + source_model["rate"] * segment_annotation["cue_source_local_s"]
    )
    cue = detect_cue_onset(
        aligned_audio[source_camera], SAMPLE_RATE, cue_approximation
    )
    gesture = detect_gesture_frame(
        data_root,
        analysis.timecodes[source_camera],
        source_model,
        segment_annotation["gesture_source_local_s"],
    )
    sync_error_s = float(gesture["time_s"] - cue["time_s"])
    sync_pass = abs(sync_error_s) <= sync_threshold_s

    audio_path = segment_dir / "audio.wav"
    audio_slice = aligned_audio[source_camera][max(0, start_tick) : min(end_tick, aligned_audio[source_camera].size)]
    write_wav(audio_path, audio_slice, SAMPLE_RATE)

    quality = layout_quality(layout)
    reasons = list(quality["reasons"])
    if not sync_pass:
        reasons.append("audio_video_sync_exceeds_threshold")
    reason_messages = {
        "subtitle_occlusion_nonzero": "字幕矩形与遮挡掩码交集非零",
        "pip_main_gap_below_minimum": "画中画窗口未满足与主画面的最小间距",
        "pip_outside_canvas": "画中画窗口超出画布",
        "subtitle_pip_overlap_or_too_close": "字幕与画中画距离过近",
        "audio_video_sync_exceeds_threshold": "口令起始与手势动作起始的同步误差超过阈值",
    }
    assessment = {
        "passes": len(reasons) == 0,
        "reasons": [
            {"code": code, "message": reason_messages[code]} for code in reasons
        ],
        "sync_error_ms": sync_error_s * 1e3,
        "sync_threshold_ms": sync_threshold_s * 1e3,
        "sync_passes": sync_pass,
        "subtitle_coverage_ratio_max": quality["subtitle_coverage_ratio_max"],
        "subtitle_overlap_pixels_max": quality["subtitle_overlap_pixels_max"],
    }

    segment = {
        "id": segment_id,
        "label": segment_annotation["label"],
        "caption": segment_annotation["caption"],
        "source_camera": source_camera,
        "main_camera": main_camera,
        "pip_camera": pip_camera,
        "annotation_source": {
            "timebase": "source_camera_local",
            "start_local_s": float(segment_annotation["source_local_start_s"]),
            "end_local_s": float(segment_annotation["source_local_end_s"]),
        },
        "unified": {
            "boundary_timebase": "unified",
            "start_tick": start_tick,
            "end_tick": end_tick,
            "start_s": float(start_global),
            "end_s": float(end_global),
            "start_frame": int(start_frame),
            "end_frame_exclusive": int(end_frame),
        },
        "cue": {
            "time_s": float(cue["time_s"]),
            "unified_tick": int(cue.get("sample", round(cue["time_s"] * SAMPLE_RATE))),
            "source_camera": source_camera,
            "detection": cue,
        },
        "gesture": {
            "time_s": float(gesture["time_s"]),
            "unified_tick": int(gesture["unified_tick"]),
            "source_camera": source_camera,
            "detection": gesture,
        },
        "sync": {
            "definition": "gesture_action_unified_time - cue_onset_unified_time",
            "error_ms": sync_error_s * 1e3,
            "threshold_ms": sync_threshold_s * 1e3,
            "passes": sync_pass,
        },
        "pair_estimates": _segment_pair_estimates(
            analysis, start_global, end_global, {source_camera, main_camera, pip_camera}
        ),
        "layout": layout,
        "assessment": assessment,
        "layers": {
            "frame_plan": segment_frame_plan,
            "main_masks": _project_relative(project_root, masks_path),
            "aligned_audio": _project_relative(project_root, audio_path),
        },
        "revision": {
            "uses_cameras": sorted(
                {source_camera, main_camera, pip_camera}
            )
        },
    }
    return segment


def _render_and_record(
    project_root: Path,
    project: dict[str, Any],
    segment: dict[str, Any],
) -> dict[str, Any]:
    view = dict(project)
    view["_project_root"] = str(project_root)
    output_dir = project_root / "renders" / segment["id"]
    manifest = render_segment_from_project(view, segment, output_dir)
    manifest_path = output_dir / "manifest.json"
    return {
        "manifest_path": _project_relative(project_root, manifest_path),
        "manifest_sha256": sha256_file(manifest_path),
        "frame_count": manifest["frame_count"],
        "frames": manifest["frames"],
    }


def _write_aligned_audio(
    project_root: Path,
    analysis: AnalysisResult,
    duration_s: float,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    audio_dir = project_root / "aligned" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    aligned: dict[str, np.ndarray] = {}
    document: dict[str, Any] = {}
    for camera in CAMERAS:
        model = analysis.document["cameras"][camera]
        synced = resample_to_unified(
            analysis.audio[camera],
            SAMPLE_RATE,
            model["offset_s"],
            model["rate"],
            duration_s,
        )
        aligned[camera] = synced
        path = audio_dir / f"{camera}.wav"
        write_wav(path, synced, SAMPLE_RATE)
        validation = estimate_pulse_sync_error(
            synced,
            SAMPLE_RATE,
            [pulse.time_s for pulse in analysis.pulses[camera]],
            model["offset_s"],
            model["rate"],
        )
        document[camera] = {
            "path": _project_relative(project_root, path),
            "sample_rate": SAMPLE_RATE,
            "sample_count": int(synced.size),
            "pulse_validation": validation,
        }
    return aligned, document


def build_project(
    *,
    seed: int = DEFAULT_SEED,
    data_root: Path = DATA_DIR,
    project_dir: Path | None = None,
    camera_overrides: dict[str, dict[str, float]] | None = None,
    layout_overrides_by_segment: dict[str, dict[str, Any]] | None = None,
    render: bool = True,
    sync_threshold_s: float = SYNC_THRESHOLD_S,
) -> dict[str, Any]:
    """Build a complete deterministic project from source media."""

    data_root = Path(data_root).resolve()
    if project_dir is None:
        project_dir = PROJECTS_DIR / project_name_for_seed(seed)
    project_dir = Path(project_dir).resolve()
    if project_dir.exists():
        # Keep unrelated directories but clear generated project artifacts.
        for child in project_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    project_dir.mkdir(parents=True, exist_ok=True)

    manifest = read_json(data_root / "manifest.json")
    annotations = read_json(data_root / manifest["annotations_path"])
    if manifest["seed"] != seed:
        raise ValueError(
            f"Data seed {manifest['seed']} does not match requested seed {seed}"
        )
    analysis = analyze_sources(
        manifest, data_root, camera_overrides=camera_overrides
    )
    frame_plans = build_unified_frame_plans(
        analysis.timecodes, analysis.document["cameras"], DURATION_S
    )
    aligned_audio, aligned_audio_document = _write_aligned_audio(
        project_dir, analysis, DURATION_S
    )

    project: dict[str, Any] = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "kind": "dive_training_sync_project",
        "seed": int(seed),
        "source_manifest_sha256": sha256_file(data_root / "manifest.json"),
        "sample_rate": SAMPLE_RATE,
        "fps": FPS,
        "duration_s": DURATION_S,
        "canvas": {"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT},
        "sync_threshold_ms": sync_threshold_s * 1e3,
        "estimates": analysis.document,
        "aligned_audio": aligned_audio_document,
        "annotations": annotations,
        "segments": [],
        "nonconforming": [],
    }
    project["artifacts"] = {
        "timebase_path": "timebase.json",
        "project_path": "project.json",
    }

    previous_end_global: float | None = None
    for annotation in annotations["segments"]:
        segment = _materialize_segment(
            project_root=project_dir,
            data_root=data_root,
            manifest=manifest,
            analysis=analysis,
            segment_annotation=annotation,
            frame_plans=frame_plans["frames"],
            aligned_audio=aligned_audio,
            layout_overrides=(layout_overrides_by_segment or {}).get(annotation["id"]),
            sync_threshold_s=sync_threshold_s,
            snap_start_global_s=previous_end_global,
        )
        previous_end_global = segment["unified"]["end_s"]
        if render:
            segment["render"] = _render_and_record(project_dir, project, segment)
        project["segments"].append(segment)
        if not segment["assessment"]["passes"]:
            project["nonconforming"].append(
                {
                    "segment_id": segment["id"],
                    "reasons": segment["assessment"]["reasons"],
                    "sync_error_ms": segment["sync"]["error_ms"],
                    "subtitle_coverage_ratio_max": segment["assessment"][
                        "subtitle_coverage_ratio_max"
                    ],
                }
            )

    project["pair_segment_table"] = {
        segment["id"]: _segment_pair_estimates(
            analysis,
            segment["unified"]["start_s"],
            segment["unified"]["end_s"],
            set(CAMERAS),
        )
        for segment in project["segments"]
    }
    timebase_document = {
        "fps": frame_plans["fps"],
        "sample_rate": frame_plans["sample_rate"],
        "tick_duration_s": frame_plans["tick_duration_s"],
        "target_frame_count": frame_plans["target_frame_count"],
        "tolerance_s": frame_plans["tolerance_s"],
        "frames": frame_plans["frames"],
        "ordered_by_camera": frame_plans["ordered_by_camera"],
    }
    write_json(project_dir / "timebase.json", timebase_document)
    write_json(project_dir / "project.json", project)
    write_json(project_dir / "report.json", _project_report(project))
    return project


def _project_report(project: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_kind": project["kind"],
        "schema_version": project["schema_version"],
        "seed": project["seed"],
        "camera_estimates": project["estimates"]["cameras"],
        "pair_estimates": project["estimates"]["pairs"],
        "segments": [
            {
                "id": segment["id"],
                "label": segment["label"],
                "unified_start_s": segment["unified"]["start_s"],
                "unified_end_s": segment["unified"]["end_s"],
                "cue_time_s": segment["cue"]["time_s"],
                "gesture_time_s": segment["gesture"]["time_s"],
                "sync_error_ms": segment["sync"]["error_ms"],
                "sync_passes": segment["sync"]["passes"],
                "subtitle_coverage_ratio_max": segment["assessment"][
                    "subtitle_coverage_ratio_max"
                ],
                "layout_passes": segment["assessment"]["passes"],
                "pip_inset_min_px": min(
                    segment["layout"]["constraints"]["pip_main_inset_px"].values()
                ),
            }
            for segment in project["segments"]
        ],
        "nonconforming": project["nonconforming"],
    }


def load_project(project_path: Path) -> dict[str, Any]:
    project_path = Path(project_path).resolve()
    project = read_json(project_path)
    project["_project_root"] = str(project_path.parent)
    return project


def save_project(project: dict[str, Any], project_path: Path) -> None:
    payload = dict(project)
    payload.pop("_project_root", None)
    write_json(Path(project_path), payload)
    report_path = Path(project_path).parent / "report.json"
    write_json(report_path, _project_report(payload))


def update_segment_layout(
    project_path: Path,
    segment_id: str,
    layout_overrides: dict[str, Any],
) -> dict[str, Any]:
    """Apply manual subtitle/PiP adjustments and re-render only that segment."""

    project = load_project(project_path)
    project_root = Path(project["_project_root"])
    segment = next(
        (item for item in project["segments"] if item["id"] == segment_id), None
    )
    if segment is None:
        raise KeyError(f"Unknown segment {segment_id}")
    masks = np.load(
        project_root / segment["layers"]["main_masks"], allow_pickle=False
    )
    layout = create_layout(
        masks,
        main_camera=segment["main_camera"],
        pip_camera=segment["pip_camera"],
        subtitle_text=f"{segment_id} {segment['caption']}",
        overrides=layout_overrides,
    )
    layout["subtitle"]["caption"] = f"{segment_id}  {segment['caption']}"
    quality = layout_quality(layout)
    reasons = list(quality["reasons"])
    if not segment["sync"]["passes"]:
        reasons.append("audio_video_sync_exceeds_threshold")
    reason_messages = {
        "subtitle_occlusion_nonzero": "字幕矩形与遮挡掩码交集非零",
        "pip_main_gap_below_minimum": "画中画窗口未满足与主画面的最小间距",
        "pip_outside_canvas": "画中画窗口超出画布",
        "subtitle_pip_overlap_or_too_close": "字幕与画中画距离过近",
        "audio_video_sync_exceeds_threshold": "口令起始与手势动作起始的同步误差超过阈值",
    }
    segment["layout"] = layout
    segment["revision"]["layout_overrides"] = layout_overrides
    segment["assessment"] = {
        "passes": len(reasons) == 0,
        "reasons": [
            {"code": code, "message": reason_messages[code]} for code in reasons
        ],
        "sync_error_ms": segment["sync"]["error_ms"],
        "sync_threshold_ms": segment["sync"]["threshold_ms"],
        "sync_passes": segment["sync"]["passes"],
        "subtitle_coverage_ratio_max": quality["subtitle_coverage_ratio_max"],
        "subtitle_overlap_pixels_max": quality["subtitle_overlap_pixels_max"],
    }
    segment["render"] = _render_and_record(project_root, project, segment)
    project["segments"] = [
        segment if item["id"] == segment_id else item
        for item in project["segments"]
    ]
    project["nonconforming"] = [
        {
            "segment_id": item["id"],
            "reasons": item["assessment"]["reasons"],
            "sync_error_ms": item["sync"]["error_ms"],
            "subtitle_coverage_ratio_max": item["assessment"][
                "subtitle_coverage_ratio_max"
            ],
        }
        for item in project["segments"]
        if not item["assessment"]["passes"]
    ]
    save_project(project, project_path)
    return segment


def render_saved_segment(
    project_path: Path, segment_id: str, output_dir: Path
) -> dict[str, Any]:
    """Render a segment from the persisted project without touching raw media."""

    project = load_project(project_path)
    segment = next(
        (item for item in project["segments"] if item["id"] == segment_id), None
    )
    if segment is None:
        raise KeyError(f"Unknown segment {segment_id}")
    return render_segment_from_project(project, segment, output_dir)


def project_summary(project: dict[str, Any]) -> dict[str, Any]:
    return _project_report(project)
