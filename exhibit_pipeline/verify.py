from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from .media import decode_audio_raw, frame_md5s, probe_media
from .reporting import _diag
from .util import ensure_dir, read_json, sha256_file, write_csv, write_json


def verify_bundle(bundle_dir: str | Path, *, write: bool = True) -> dict[str, Any]:
    root = Path(bundle_dir).resolve()
    manifest = read_json(root / "manifest.json")
    project_tolerance = float(manifest.get("sync_tolerance_ms", 20.0))
    diagnostics: list[dict[str, Any]] = []
    terminal_reports: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []

    for terminal_id, terminal_entry in manifest["terminals"].items():
        package_manifest = read_json(root / terminal_entry["manifest_path"])
        terminal = package_manifest["terminal"]
        tolerance = project_tolerance
        expected_frames_per_stage = {
            entry["stage_id"]: int(entry["frame_count"]) for entry in package_manifest["stages"]
        }
        stage_reports = []
        for entry in package_manifest["stages"]:
            row, issues = _verify_segment(root, terminal_id, terminal, entry, tolerance)
            rows.append(row)
            diagnostics.extend(issues)
            stage_reports.append(row)

        program_path = root / "packages" / terminal_id / package_manifest["program"]["path"]
        program_report = _verify_program(program_path, terminal, package_manifest)
        if not program_report["program_decode_pass"]:
            diagnostics.append(
                _diag(
                    "PROGRAM_DECODE_FAILED",
                    "error",
                    "",
                    "",
                    terminal_id,
                    "终端播放包 program.mp4 解码核验失败",
                    program_report,
                    program_path.relative_to(root).as_posix(),
                )
            )
        total_bytes = sum(int(stage["video_bytes"]) for stage in package_manifest["stages"])
        duration_s = int(package_manifest["total_duration_ticks"]) / 90000.0
        measured_total_kbps = total_bytes * 8.0 / max(duration_s, 1e-9) / 1000.0
        budget = int(package_manifest["budget_kbps"])
        plan_feasible = bool(package_manifest.get("budget_feasible", True))
        budget_pass = measured_total_kbps <= budget * 1.02 and plan_feasible
        if not budget_pass:
            reason = (
                "逐阶段最低码率之和已超总预算"
                if not plan_feasible
                else "实测平均码率超过总预算"
            )
            diagnostics.append(
                _diag(
                    "TERMINAL_BUDGET_EXCEEDED",
                    "error",
                    "",
                    "",
                    terminal_id,
                    reason,
                    {
                        "measured_kbps": measured_total_kbps,
                        "budget_kbps": budget,
                        "budget_feasible_at_allocation": package_manifest["budget_feasible"],
                    },
                    f"packages/{terminal_id}/manifest.json",
                )
            )
        passed = (
            all(item["status"] == "pass" for item in stage_reports)
            and program_report["program_decode_pass"]
            and budget_pass
        )
        terminal_reports[terminal_id] = {
            "status": "pass" if passed else "fail",
            "segments": len(stage_reports),
            "segments_pass": sum(item["status"] == "pass" for item in stage_reports),
            "program_decode_pass": program_report["program_decode_pass"],
            "program_probe": program_report,
            "measured_segment_total_kbps": round(measured_total_kbps, 3),
            "budget_kbps": budget,
            "budget_pass": budget_pass,
        }

    all_pass = all(item["status"] == "pass" for item in terminal_reports.values())
    report = {
        "schema_version": 1,
        "bundle": str(root),
        "status": "pass" if all_pass else "fail",
        "terminal_count": len(terminal_reports),
        "terminals": terminal_reports,
        "diagnostics": diagnostics,
        "segment_results": rows,
    }
    if write:
        write_json(root / "reports" / "verification_report.json", report)
        _write_segment_csv(root / "reports" / "terminal_verification.csv", rows)
        _write_terminal_diagnostics(root / "reports" / "terminal_diagnostics.csv", rows)
    return report


def _verify_segment(
    root: Path,
    terminal_id: str,
    terminal: dict[str, Any],
    entry: dict[str, Any],
    tolerance_ms: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    video_path = root / entry["video_path"]
    diagnostics: list[dict[str, Any]] = []
    row: dict[str, Any] = {
        "terminal_id": terminal_id,
        "stage_id": entry["stage_id"],
        "segment_path": entry["video_path"],
        "segment_sha256": entry["video_sha256"],
        "probe_ok": False,
        "video_codec": "",
        "video_width": "",
        "video_height": "",
        "pix_fmt": "",
        "frame_count": "",
        "expected_frame_count": entry["frame_count"],
        "audio_codec": "",
        "audio_rate": "",
        "audio_channels": "",
        "decoded_audio_samples": "",
        "expected_audio_samples": entry["audio_samples"],
        "geometry_bbox": "",
        "geometry_expected_rect": str(entry["geometry"]["content_rect"]),
        "decoded_dar_error": "",
        "bar_overflow_px": "",
        "av_video_marker_ms": "",
        "av_audio_marker_ms": "",
        "av_offset_ms": "",
        "sync_pass": False,
        "geometry_pass": False,
        "decode_pass": False,
        "status": "fail",
        "failure_codes": "",
    }
    try:
        probe = probe_media(video_path)
        video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
        audio = next(stream for stream in probe["streams"] if stream["codec_type"] == "audio")
        row.update(
            {
                "probe_ok": True,
                "video_codec": video.get("codec_name", ""),
                "video_width": int(video.get("width", 0)),
                "video_height": int(video.get("height", 0)),
                "pix_fmt": video.get("pix_fmt", ""),
                "audio_codec": audio.get("codec_name", ""),
                "audio_rate": int(audio.get("sample_rate", 0)),
                "audio_channels": int(audio.get("channels", 0)),
            }
        )
    except Exception as exc:
        diagnostics.append(
            _diag(
                "TERMINAL_DECODE_FAILED",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "分段播放包无法被 ffprobe 回读",
                {"error": str(exc), "segment_path": entry["video_path"]},
                entry["video_path"],
            )
        )
        row["failure_codes"] = "TERMINAL_DECODE_FAILED"
        return row, diagnostics

    probe_ok = (
        row["video_codec"] == "h264"
        and int(row["video_width"]) == int(entry["geometry"]["target_width"])
        and int(row["video_height"]) == int(entry["geometry"]["target_height"])
        and row["pix_fmt"] == "yuv420p"
        and row["audio_codec"] == "aac"
        and int(row["audio_rate"]) == int(entry["audio_sample_rate"])
        and int(row["audio_channels"]) == int(entry["audio_channels"])
    )
    if not probe_ok:
        diagnostics.append(
            _diag(
                "TERMINAL_PROFILE_MISMATCH",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "封装流的编码、分辨率、像素格式或声道参数与终端规格不符",
                {
                    "probe": {
                        "video_codec": row["video_codec"],
                        "width": row["video_width"],
                        "height": row["video_height"],
                        "pix_fmt": row["pix_fmt"],
                        "audio_codec": row["audio_codec"],
                        "audio_rate": row["audio_rate"],
                        "audio_channels": row["audio_channels"],
                    },
                    "expected": {
                        "width": entry["geometry"]["target_width"],
                        "height": entry["geometry"]["target_height"],
                        "audio_rate": entry["audio_sample_rate"],
                        "audio_channels": entry["audio_channels"],
                    },
                },
                entry["video_path"],
            )
        )
    try:
        hashes = frame_md5s(video_path)
        row["frame_count"] = len(hashes)
    except Exception as exc:
        hashes = []
        diagnostics.append(
            _diag(
                "TERMINAL_VIDEO_DECODE_FAILED",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "视频帧解码失败",
                {"error": str(exc)},
                entry["video_path"],
            )
        )
    frame_count_ok = len(hashes) == int(entry["frame_count"])
    if not frame_count_ok:
        diagnostics.append(
            _diag(
                "PACKAGE_FRAME_COUNT_MISMATCH",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "解码帧数与阶段时间线不一致",
                {"decoded": len(hashes), "expected": entry["frame_count"]},
                entry["video_path"],
            )
        )

    expected_audio_samples = int(entry["audio_samples"])
    try:
        audio_pcm = decode_audio_raw(video_path, int(entry["audio_sample_rate"]), int(entry["audio_channels"]))
        row["decoded_audio_samples"] = int(audio_pcm.shape[0])
    except Exception as exc:
        audio_pcm = np.zeros((0, int(entry["audio_channels"])), dtype=np.float32)
        diagnostics.append(
            _diag(
                "TERMINAL_AUDIO_DECODE_FAILED",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "音频解码失败",
                {"error": str(exc)},
                entry["video_path"],
            )
        )
    audio_count_ok = abs(audio_pcm.shape[0] - expected_audio_samples) <= 2048
    if not audio_count_ok:
        diagnostics.append(
            _diag(
                "PACKAGE_AUDIO_SAMPLE_COUNT_MISMATCH",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "解码音频采样数超出 AAC 帧对齐容差",
                {"decoded": int(audio_pcm.shape[0]), "expected": expected_audio_samples},
                entry["video_path"],
            )
        )

    geometry_check = _verify_geometry(video_path, entry, terminal)
    row.update(
        {
            "geometry_bbox": str(geometry_check["bbox"]),
            "decoded_dar_error": geometry_check["decoded_dar_error"],
            "bar_overflow_px": geometry_check["bar_overflow_px"],
            "geometry_pass": geometry_check["geometry_pass"],
        }
    )
    if not geometry_check["geometry_pass"]:
        diagnostics.append(
            _diag(
                "GEOMETRY_DECODE_MISMATCH",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "解码画面的有效区域宽高比或黑边边界不符合几何计划",
                geometry_check,
                entry["video_path"],
            )
        )

    sync_check = _verify_av_sync(video_path, entry, audio_pcm, int(entry["audio_sample_rate"]), tolerance_ms)
    row.update(
        {
            "av_video_marker_ms": sync_check["video_marker_ms"],
            "av_audio_marker_ms": sync_check["audio_marker_ms"],
            "av_offset_ms": sync_check["av_offset_ms"],
            "sync_pass": sync_check["sync_pass"],
        }
    )
    if not sync_check["sync_pass"]:
        diagnostics.append(
            _diag(
                "AV_SYNC_TERMINAL_DECODE_EXCEEDED",
                "error",
                entry["stage_id"],
                "",
                terminal_id,
                "终端解码后音画标记偏差超过容差",
                {**sync_check, "tolerance_ms": tolerance_ms},
                entry["video_path"],
            )
        )

    decode_pass = probe_ok and frame_count_ok and audio_count_ok
    status = "pass" if decode_pass and geometry_check["geometry_pass"] and sync_check["sync_pass"] else "fail"
    failure_codes = []
    if not probe_ok:
        failure_codes.append("TERMINAL_PROFILE_MISMATCH")
    if not frame_count_ok:
        failure_codes.append("PACKAGE_FRAME_COUNT_MISMATCH")
    if not audio_count_ok:
        failure_codes.append("PACKAGE_AUDIO_SAMPLE_COUNT_MISMATCH")
    if not geometry_check["geometry_pass"]:
        failure_codes.append("GEOMETRY_DECODE_MISMATCH")
    if not sync_check["sync_pass"]:
        failure_codes.append("AV_SYNC_TERMINAL_DECODE_EXCEEDED")
    row.update(
        {
            "decode_pass": decode_pass,
            "status": status,
            "failure_codes": ",".join(failure_codes),
        }
    )
    return row, diagnostics


def _verify_geometry(video_path: Path, entry: dict[str, Any], terminal: dict[str, Any]) -> dict[str, Any]:
    width = int(entry["geometry"]["target_width"])
    height = int(entry["geometry"]["target_height"])
    frame_index = int(entry["av_marker"]["video_frame"]) + 5
    frame_index %= max(int(entry["frame_count"]), 1)
    frame = _extract_single_frame(video_path, width, height, frame_index)
    if frame is None:
        return {
            "bbox": [],
            "decoded_dar_error": 1.0,
            "bar_overflow_px": width + height,
            "geometry_pass": False,
            "error": "could not extract inspection frame",
        }
    # 40/255 ignores yuv420 chroma bleed and ringing around synthetic borders
    # while still detecting a real one-pixel geometry error on bright content.
    visibility_threshold = 40
    mask = frame.max(axis=2) > visibility_threshold
    if not mask.any():
        return {
            "bbox": [],
            "decoded_dar_error": 1.0,
            "bar_overflow_px": width + height,
            "geometry_pass": False,
            "error": "inspection frame is entirely black",
        }
    ys, xs = np.where(mask)
    bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    active_w = bbox[2] - bbox[0]
    active_h = bbox[3] - bbox[1]
    expected = [int(value) for value in entry["geometry"]["content_rect"]]
    left_overflow = max(0, expected[0] - bbox[0])
    top_overflow = max(0, expected[1] - bbox[1])
    right_overflow = max(0, bbox[2] - expected[2])
    bottom_overflow = max(0, bbox[3] - expected[3])
    overflow = max(left_overflow, top_overflow, right_overflow, bottom_overflow)
    source_dar = float(entry["geometry"].get("source_dar", 1.0))
    plan_dar = source_dar
    decoded_dar = active_w / max(active_h, 1)
    decoded_dar_error = abs(decoded_dar / source_dar - 1.0)
    max_error = float(terminal.get("max_aspect_error", 0.005))
    max_overflow = int(terminal.get("max_black_overflow_px", 0))
    outside = np.ones(mask.shape, dtype=bool)
    outside[expected[1] : expected[3], expected[0] : expected[2]] = False
    outside_nonblack = int((mask & outside).sum())
    outside_total = int(outside.sum())
    outside_fraction = outside_nonblack / max(outside_total, 1)
    passed = decoded_dar_error <= max_error and overflow <= max_overflow and outside_fraction <= 0.001
    return {
        "bbox": bbox,
        "expected_rect": expected,
        "active_width": active_w,
        "active_height": active_h,
        "decoded_dar": round(decoded_dar, 9),
        "expected_plan_dar": round(plan_dar, 9),
        "decoded_dar_error": round(decoded_dar_error, 9),
        "left_overflow_px": left_overflow,
        "top_overflow_px": top_overflow,
        "right_overflow_px": right_overflow,
        "bottom_overflow_px": bottom_overflow,
        "bar_overflow_px": overflow,
        "outside_nonblack_fraction": round(outside_fraction, 9),
        "visibility_threshold": visibility_threshold,
        "geometry_pass": bool(passed),
    }


def _verify_av_sync(
    video_path: Path,
    entry: dict[str, Any],
    decoded_audio: np.ndarray,
    rate: int,
    tolerance_ms: float,
) -> dict[str, Any]:
    video_index, video_ms = _detect_flash_frame(video_path)
    expected_audio_sample = int(entry["av_marker"]["audio_sample"])
    search_radius = int(round(0.12 * rate))
    if decoded_audio.size == 0:
        return {
            "video_marker_frame": video_index,
            "video_marker_ms": video_ms,
            "audio_marker_sample": -1,
            "audio_marker_ms": -1.0,
            "av_offset_ms": 9999.0,
            "expected_audio_sample": expected_audio_sample,
            "sync_pass": False,
            "error": "no decoded audio",
        }
    mono = decoded_audio.mean(axis=1)
    start = max(0, expected_audio_sample - search_radius)
    end = min(mono.size, expected_audio_sample + search_radius)
    local = np.abs(mono[start:end])
    audio_index = int(np.argmax(local)) + start
    audio_ms = audio_index * 1000.0 / rate
    offset = audio_ms - video_ms
    return {
        "video_marker_frame": video_index,
        "video_marker_ms": round(video_ms, 6),
        "audio_marker_sample": audio_index,
        "audio_marker_ms": round(audio_ms, 6),
        "expected_audio_sample": expected_audio_sample,
        "av_offset_ms": round(offset, 6),
        "tolerance_ms": tolerance_ms,
        "sync_pass": abs(offset) <= tolerance_ms,
    }


def _detect_flash_frame(video_path: Path) -> tuple[int, float]:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-map",
        "0:v:0",
        "-vf",
        "scale=64:36",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"flash detection decode failed: {result.stderr.decode(errors='replace')}")
    frame_bytes = 64 * 36
    count = len(result.stdout) // frame_bytes
    if count == 0:
        raise RuntimeError("flash detection found no frames")
    frames = np.frombuffer(result.stdout[: count * frame_bytes], dtype=np.uint8).reshape(count, frame_bytes)
    means = frames.mean(axis=1)
    index = int(np.argmax(means))
    return index, index * 1000.0 / 30.0


def _extract_single_frame(path: Path, width: int, height: int, index: int) -> np.ndarray | None:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-vf",
        f"select=eq(n\\,{index})",
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True)
    frame_bytes = width * height * 3
    if result.returncode or len(result.stdout) < frame_bytes:
        return None
    return np.frombuffer(result.stdout[:frame_bytes], dtype=np.uint8).reshape(height, width, 3)


def _verify_program(program_path: Path, terminal: dict[str, Any], package_manifest: dict[str, Any]) -> dict[str, Any]:
    if not program_path.exists():
        return {"program_decode_pass": False, "error": "missing program.mp4"}
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(program_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    try:
        probe = probe_media(program_path)
        video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
        audio = next(stream for stream in probe["streams"] if stream["codec_type"] == "audio")
        duration = float(probe["format"].get("duration", 0.0))
        expected_duration = int(package_manifest["total_duration_ticks"]) / 90000.0
        dimensions_ok = int(video.get("width", 0)) == int(terminal["width"]) and int(video.get("height", 0)) == int(
            terminal["height"]
        )
        duration_ok = abs(duration - expected_duration) <= 0.15
        passed = result.returncode == 0 and dimensions_ok and duration_ok
        return {
            "program_decode_pass": passed,
            "ffmpeg_decode_returncode": result.returncode,
            "stderr": result.stderr,
            "width": int(video.get("width", 0)),
            "height": int(video.get("height", 0)),
            "video_codec": video.get("codec_name", ""),
            "audio_codec": audio.get("codec_name", ""),
            "duration_s": duration,
            "expected_duration_s": expected_duration,
            "duration_ok": duration_ok,
            "dimensions_ok": dimensions_ok,
            "sha256": sha256_file(program_path),
        }
    except Exception as exc:
        return {"program_decode_pass": False, "error": str(exc), "stderr": result.stderr}


def _write_segment_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    fieldnames = [
        "terminal_id",
        "stage_id",
        "segment_path",
        "segment_sha256",
        "probe_ok",
        "video_codec",
        "video_width",
        "video_height",
        "pix_fmt",
        "frame_count",
        "expected_frame_count",
        "audio_codec",
        "audio_rate",
        "audio_channels",
        "decoded_audio_samples",
        "expected_audio_samples",
        "geometry_bbox",
        "geometry_expected_rect",
        "decoded_dar_error",
        "bar_overflow_px",
        "av_video_marker_ms",
        "av_audio_marker_ms",
        "av_offset_ms",
        "sync_pass",
        "geometry_pass",
        "decode_pass",
        "status",
        "failure_codes",
    ]
    write_csv(path, rows, fieldnames=fieldnames)


def _write_terminal_diagnostics(path: Path, rows: list[dict[str, Any]]) -> None:
    diag_rows = []
    for row in rows:
        diag_rows.append(
            {
                "terminal_id": row["terminal_id"],
                "stage_id": row["stage_id"],
                "segment_path": row["segment_path"],
                "status": row["status"],
                "failure_codes": row["failure_codes"],
                "sync_pass": row["sync_pass"],
                "av_offset_ms": row["av_offset_ms"],
                "geometry_pass": row["geometry_pass"],
                "decoded_dar_error": row["decoded_dar_error"],
                "bar_overflow_px": row["bar_overflow_px"],
                "frame_count": row["frame_count"],
                "expected_frame_count": row["expected_frame_count"],
                "decoded_audio_samples": row["decoded_audio_samples"],
                "expected_audio_samples": row["expected_audio_samples"],
            }
        )
    write_csv(
        path,
        diag_rows,
        fieldnames=[
            "terminal_id",
            "stage_id",
            "segment_path",
            "status",
            "failure_codes",
            "sync_pass",
            "av_offset_ms",
            "geometry_pass",
            "decoded_dar_error",
            "bar_overflow_px",
            "frame_count",
            "expected_frame_count",
            "decoded_audio_samples",
            "expected_audio_samples",
        ],
    )

