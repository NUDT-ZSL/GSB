from __future__ import annotations

import csv
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .audio import StageAudioResult, load_audio_runtime, process_stage_audio
from .bitrate import TerminalAllocation, allocate_all
from .config import PIPELINE_VERSION, Project, load_project
from .geometry import GeometryPlan, plan_all_geometry
from .packaging import concat_program, copy_reusable, encode_stage_segment
from .reporting import (
    audio_rows,
    base_diagnostics,
    bitrate_rows,
    conversion_summary_rows,
    crosswalk_rows,
    frame_conversion_rows,
    geometry_rows,
    ground_truth_comparison,
    interlace_rows,
    terminal_crosswalk_rows,
    timebase_calibration_rows,
)
from .timeline import Timeline, build_timeline
from .util import ensure_dir, read_json, sha256_bytes, sha256_file, stable_json_hash, write_csv, write_json


def build_bundle(
    config_path: str | Path,
    out_dir: str | Path,
    *,
    reuse_from: str | Path | None = None,
    run_verification: bool = True,
) -> dict[str, Any]:
    project = load_project(config_path)
    out = Path(out_dir).resolve()
    reuse_root = Path(reuse_from).resolve() if reuse_from else None
    if reuse_root and reuse_root == out:
        raise ValueError("reuse-from and output must be different directories")
    if out.exists():
        shutil.rmtree(out)
    ensure_dir(out)
    temp_dir = ensure_dir(out / ".tmp")

    timeline = build_timeline(project)
    audio_runtime = load_audio_runtime(project)
    allocations = allocate_all(project, timeline.stages)
    geometry = plan_all_geometry(timeline.stages, project.raw["terminals"])
    audio_results: dict[tuple[str, str], StageAudioResult] = {}
    for stage in timeline.stages:
        for terminal_id, terminal in project.raw["terminals"].items():
            audio_results[(stage.stage_id, terminal_id)] = process_stage_audio(
                audio_runtime, timeline, stage, terminal_id, terminal
            )

    reuse_map = _load_reuse_map(reuse_root) if reuse_root else {}
    reuse_records: list[dict[str, Any]] = []
    terminal_manifests: dict[str, dict[str, Any]] = {}

    for terminal_id, terminal in project.raw["terminals"].items():
        package_dir = ensure_dir(out / "packages" / terminal_id)
        segment_dir = ensure_dir(package_dir / "segments")
        stage_entries: list[dict[str, Any]] = []
        segment_paths: list[Path] = []
        allocation = allocations[terminal_id]
        allocation_by_stage = {item.stage_id: item for item in allocation.stages}
        for stage in timeline.stages:
            geom = geometry[(stage.stage_id, terminal_id)]
            audio = audio_results[(stage.stage_id, terminal_id)]
            allocated = allocation_by_stage[stage.stage_id]
            signature = _segment_signature(
                project,
                timeline,
                stage.stage_id,
                terminal_id,
                terminal,
                allocated.allocated_video_kbps,
                audio,
            )
            video_path = segment_dir / f"{stage.stage_id}.mp4"
            wav_path = segment_dir / f"{stage.stage_id}.wav"
            base_entry = reuse_map.get((terminal_id, stage.stage_id))
            reused = False
            reused_from = ""
            if (
                base_entry
                and base_entry.get("signature") == signature
                and video_path.name == Path(base_entry["video_path"]).name
            ):
                base_video = reuse_root / base_entry["video_path"]
                base_wav = reuse_root / base_entry["wav_path"]
                copy_reusable(base_video, video_path, str(base_entry["video_sha256"]))
                copy_reusable(base_wav, wav_path, str(base_entry["wav_sha256"]))
                reused = True
                reused_from = str(reuse_root)
            else:
                encode_stage_segment(
                    video_path,
                    wav_path,
                    stage,
                    audio,
                    geom,
                    terminal,
                    allocated.allocated_video_kbps,
                    temp_dir,
                    f"{project.timebase.target_fps_num}/{project.timebase.target_fps_den}",
                )
            video_sha = sha256_file(video_path)
            wav_sha = sha256_file(wav_path)
            entry = {
                "stage_id": stage.stage_id,
                "signature": signature,
                "video_path": video_path.relative_to(out).as_posix(),
                "wav_path": wav_path.relative_to(out).as_posix(),
                "video_sha256": video_sha,
                "wav_sha256": wav_sha,
                "video_bytes": video_path.stat().st_size,
                "frame_count": len(stage.output_frames),
                "audio_samples": int(audio.samples.shape[0]),
                "audio_channels": audio.channels,
                "audio_sample_rate": audio.sample_rate,
                "channel_layout": audio.layout,
                "allocated_video_kbps": allocated.allocated_video_kbps,
                "activity_level": allocated.activity_level,
                "texture_activity": stage.texture_activity,
                "interpolated_frames": stage.interpolated_frames,
                "reused_byte_identical": reused,
                "reused_from": reused_from,
                "geometry": {
                    "target_width": geom.target_width,
                    "target_height": geom.target_height,
                    "content_rect": list(geom.rect),
                    "source_dar": geom.source_dar,
                    "dar_error": geom.dar_error,
                },
                "av_marker": {
                    "video_frame": stage.marker_target_frame,
                    "audio_sample": audio.marker_expected_sample,
                    "audio_rate": audio.sample_rate,
                },
            }
            stage_entries.append(entry)
            segment_paths.append(video_path)
            reuse_records.append(
                {
                    "terminal_id": terminal_id,
                    "stage_id": stage.stage_id,
                    "signature": signature,
                    "reused_byte_identical": reused,
                    "video_sha256": video_sha,
                    "wav_sha256": wav_sha,
                    "source_bundle": reused_from,
                }
            )

        program_path = package_dir / "program.mp4"
        concat_program(segment_paths, program_path, temp_dir)
        terminal_manifest = {
            "schema_version": 1,
            "pipeline_version": PIPELINE_VERSION,
            "project_id": project.project_id,
            "terminal_id": terminal_id,
            "terminal": terminal,
            "budget_kbps": allocation.budget_kbps,
            "audio_kbps": allocation.audio_kbps,
            "available_video_kbps": allocation.available_video_kbps,
            "allocated_video_kbps": allocation.allocated_video_kbps,
            "budget_feasible": allocation.feasible,
            "total_duration_ticks": timeline.stages[-1].end_tick if timeline.stages else 0,
            "stages": stage_entries,
            "program": {
                "path": program_path.relative_to(package_dir).as_posix(),
                "sha256": sha256_file(program_path),
                "bytes": program_path.stat().st_size,
            },
        }
        write_json(package_dir / "manifest.json", terminal_manifest)
        terminal_manifests[terminal_id] = terminal_manifest

    _write_timeline_reports(out, project, timeline, allocations, geometry, audio_results)
    diagnostics = base_diagnostics(timeline, allocations, geometry, audio_results)
    _write_diagnostics(out, diagnostics)
    truth_comparison = ground_truth_comparison(project, timeline, allocations, geometry, audio_results)
    write_json(out / "reports" / "groundtruth_compare.json", truth_comparison)
    write_json(out / "reports" / "reuse_report.json", {"segments": reuse_records})

    manifest = {
        "schema_version": 1,
        "pipeline_version": PIPELINE_VERSION,
        "project_id": project.project_id,
        "config_path": str(project.path),
        "project_fingerprint": project.fingerprint,
        "timebase": project.raw["timebase"],
        "target_fps": project.raw["timebase"]["target_fps"],
        "sync_tolerance_ms": float(project.raw.get("sync_tolerance_ms", 20.0)),
        "terminals": {
            terminal_id: {
                "manifest_path": f"packages/{terminal_id}/manifest.json",
                "program_sha256": terminal_manifest["program"]["sha256"],
                "stages": {
                    entry["stage_id"]: {
                        "signature": entry["signature"],
                        "video_sha256": entry["video_sha256"],
                        "wav_sha256": entry["wav_sha256"],
                    }
                    for entry in terminal_manifest["stages"]
                },
            }
            for terminal_id, terminal_manifest in terminal_manifests.items()
        },
        "reuse_from": str(reuse_root) if reuse_root else None,
        "reports": {
            "verification": "reports/verification_report.json",
            "diagnostics": "reports/diagnostics.csv",
            "ground_truth": "reports/groundtruth_compare.json",
            "reuse": "reports/reuse_report.json",
        },
    }
    write_json(out / "manifest.json", manifest)

    if run_verification:
        from .verify import verify_bundle

        verification = verify_bundle(out, write=True)
        diagnostics.extend(verification.get("diagnostics", []))
        _write_diagnostics(out, diagnostics)
        manifest["verification"] = {
            "status": verification["status"],
            "report": "reports/verification_report.json",
            "diagnostic_count": len(diagnostics),
        }
        write_json(out / "manifest.json", manifest)
        for terminal_id, terminal_manifest in terminal_manifests.items():
            terminal_manifest["verification"] = verification["terminals"].get(terminal_id, {})
            write_json(out / "packages" / terminal_id / "manifest.json", terminal_manifest)
    else:
        verification = {"status": "not_run"}

    shutil.rmtree(temp_dir, ignore_errors=True)
    return {
        "bundle": str(out),
        "manifest": str(out / "manifest.json"),
        "verification": verification,
        "stages": len(timeline.stages),
        "terminals": len(project.raw["terminals"]),
    }


def _segment_signature(
    project: Project,
    timeline: Timeline,
    stage_id: str,
    terminal_id: str,
    terminal: dict[str, Any],
    allocated_video_kbps: int,
    audio: StageAudioResult,
) -> str:
    stage = next(item for item in timeline.stages if item.stage_id == stage_id)
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "target_fps": project.raw["timebase"]["target_fps"],
        "stage": {
            "id": stage.stage_id,
            "start_tick": stage.start_tick,
            "end_tick": stage.end_tick,
            "source_in_s": stage.stage.get("source_in_s", 0.0),
            "marker_offset_s": stage.stage.get("marker_offset_s", 1.0),
            "source_timestamp_us": stage.source_timestamp_us_effective,
        },
        "clip": {
            "id": stage.clip.config["id"],
            "sha256": stage.clip.file_sha256,
            "detected_field_order": stage.field_analysis.detected_order if stage.field_analysis else "progressive",
        },
        "terminal": {
            "spec": terminal,
            "allocated_video_kbps": allocated_video_kbps,
        },
        "audio": {
            "stage_output_pcm_sha256": sha256_bytes(
                np.ascontiguousarray(audio.samples, dtype=np.float32).tobytes()
            ),
            "source_offset_ms": round(audio.source_offset_ms, 6),
            "sample_rate": audio.sample_rate,
            "channels": audio.channels,
            "layout": audio.layout,
            "narration_gain_db": round(audio.narration_gain_db, 6),
            "ambience_gain_db": round(audio.ambience_gain_db, 6),
        },
    }
    return stable_json_hash(payload)


def _load_reuse_map(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    mapping: dict[tuple[str, str], dict[str, Any]] = {}
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise ValueError(f"reuse bundle has no manifest: {root}")
    manifest = read_json(manifest_path)
    for terminal_id, terminal_entry in manifest.get("terminals", {}).items():
        package_manifest_path = root / terminal_entry["manifest_path"]
        package_manifest = read_json(package_manifest_path)
        for entry in package_manifest["stages"]:
            mapping[(terminal_id, entry["stage_id"])] = entry
    return mapping


def _write_timeline_reports(
    out: Path,
    project: Project,
    timeline: Timeline,
    allocations: dict[str, TerminalAllocation],
    geometry: dict[tuple[str, str], GeometryPlan],
    audio_results: dict[tuple[str, str], StageAudioResult],
) -> None:
    timeline_dir = ensure_dir(out / "timeline")
    reports_dir = ensure_dir(out / "reports")
    write_csv(timeline_dir / "crosswalk.csv", crosswalk_rows(timeline))
    write_csv(
        timeline_dir / "terminal_crosswalk.csv",
        terminal_crosswalk_rows(timeline, audio_results),
    )
    write_csv(timeline_dir / "timebase_calibration.csv", timebase_calibration_rows(timeline))
    write_csv(timeline_dir / "frame_conversion.csv", frame_conversion_rows(timeline))
    write_csv(timeline_dir / "conversion_summary.csv", conversion_summary_rows(timeline))
    write_csv(timeline_dir / "interlace_analysis.csv", interlace_rows(timeline))
    write_csv(timeline_dir / "geometry_correction.csv", geometry_rows(geometry, timeline))
    write_csv(timeline_dir / "bitrate_allocation.csv", bitrate_rows(allocations, timeline))
    write_csv(reports_dir / "audio_remap.csv", audio_rows(audio_results, timeline))
    stage_audio_rows = []
    tolerance = float(project.raw.get("sync_tolerance_ms", 20.0))
    for result in audio_results.values():
        row = result.report_row()
        stage = next(item for item in timeline.stages if item.stage_id == result.stage_id)
        row["clip_id"] = stage.clip.config["id"]
        row["segment_path"] = f"packages/{result.terminal_id}/segments/{result.stage_id}.mp4"
        row["tolerance_ms"] = tolerance
        row["source_offset_exceeded"] = abs(result.source_offset_ms) > tolerance
        row["corrected_status"] = "aligned" if result.residual_sync_ms <= tolerance else "over_tolerance"
        stage_audio_rows.append(row)
    write_csv(
        reports_dir / "av_sync.csv",
        stage_audio_rows,
        fieldnames=list(stage_audio_rows[0].keys()) if stage_audio_rows else None,
    )
    write_json(
        timeline_dir / "crosswalk.json",
        {
            "timebase": project.raw["timebase"],
            "stages": crosswalk_rows(timeline),
            "terminal_crosswalk": terminal_crosswalk_rows(timeline, audio_results),
        },
    )


def _write_diagnostics(out: Path, diagnostics: list[dict[str, Any]]) -> None:
    rows = []
    for index, item in enumerate(diagnostics, start=1):
        rows.append(
            {
                "diagnostic_id": f"D{index:03d}",
                "code": item.get("code", ""),
                "severity": item.get("severity", ""),
                "stage_id": item.get("stage_id", ""),
                "clip_id": item.get("clip_id", ""),
                "terminal_id": item.get("terminal_id", ""),
                "message": item.get("message", ""),
                "evidence": item.get("evidence", {}),
                "recompute_locator": item.get("recompute_locator", {}),
            }
        )
    fieldnames = [
        "diagnostic_id",
        "code",
        "severity",
        "stage_id",
        "clip_id",
        "terminal_id",
        "message",
        "evidence",
        "recompute_locator",
    ]
    write_csv(out / "reports" / "diagnostics.csv", rows, fieldnames=fieldnames)
    write_json(out / "reports" / "diagnostics.json", {"diagnostics": rows})

