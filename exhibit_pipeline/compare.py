from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .media import frame_md5s, read_pcm16_wav
from .util import read_json, write_json


def compare_bundles(
    left_dir: str | Path,
    right_dir: str | Path,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    left = Path(left_dir).resolve()
    right = Path(right_dir).resolve()
    left_manifest = read_json(left / "manifest.json")
    right_manifest = read_json(right / "manifest.json")
    reuse_root_value = right_manifest.get("reuse_from")
    base_entries = _load_base_entries(Path(reuse_root_value)) if reuse_root_value else {}
    stage_reports: list[dict[str, Any]] = []
    all_equal = True
    all_reuse_ok = True
    all_signatures_equal = True

    common_terminals = sorted(set(left_manifest["terminals"]) & set(right_manifest["terminals"]))
    for terminal_id in common_terminals:
        left_package = read_json(left / left_manifest["terminals"][terminal_id]["manifest_path"])
        right_package = read_json(right / right_manifest["terminals"][terminal_id]["manifest_path"])
        left_entries = {entry["stage_id"]: entry for entry in left_package["stages"]}
        right_entries = {entry["stage_id"]: entry for entry in right_package["stages"]}
        for stage_id in sorted(set(left_entries) & set(right_entries)):
            left_entry = left_entries[stage_id]
            right_entry = right_entries[stage_id]
            same_signature = left_entry["signature"] == right_entry["signature"]
            base_entry = base_entries.get((terminal_id, stage_id))
            base_signature_present = bool(base_entry and base_entry.get("signature") == right_entry["signature"])
            byte_hash_equal = (
                left_entry["video_sha256"] == right_entry["video_sha256"]
                and left_entry["wav_sha256"] == right_entry["wav_sha256"]
            )
            base_hash_equal = bool(
                base_entry
                and base_entry.get("video_sha256") == right_entry["video_sha256"]
                and base_entry.get("wav_sha256") == right_entry["wav_sha256"]
            )
            left_video = left / left_entry["video_path"]
            right_video = right / right_entry["video_path"]
            left_wav = left / left_entry["wav_path"]
            right_wav = right / right_entry["wav_path"]
            left_frames = frame_md5s(left_video)
            right_frames = frame_md5s(right_video)
            frames_equal = left_frames == right_frames
            left_pcm, left_rate, left_channels = read_pcm16_wav(left_wav)
            right_pcm, right_rate, right_channels = read_pcm16_wav(right_wav)
            audio_count_equal = left_pcm.shape == right_pcm.shape
            if audio_count_equal and left_pcm.size:
                audio_diff = np.abs(left_pcm - right_pcm)
                max_audio_diff = float(audio_diff.max())
                audio_samples_equal = bool(np.array_equal(left_pcm, right_pcm))
            else:
                max_audio_diff = float("inf")
                audio_samples_equal = False
            stage_equal = (
                frames_equal
                and audio_samples_equal
                and left_rate == right_rate
                and left_channels == right_channels
                and left_entry["frame_count"] == right_entry["frame_count"]
            )
            reuse_ok = (
                not base_signature_present
                or (
                    base_hash_equal
                    and bool(right_entry.get("reused_byte_identical", False))
                )
            )
            all_equal = all_equal and stage_equal
            all_reuse_ok = all_reuse_ok and reuse_ok
            all_signatures_equal = all_signatures_equal and same_signature
            stage_reports.append(
                {
                    "terminal_id": terminal_id,
                    "stage_id": stage_id,
                    "same_segment_signature": same_signature,
                    "byte_hashes_equal": byte_hash_equal,
                    "base_signature_present": base_signature_present,
                    "base_byte_hashes_equal": base_hash_equal,
                    "expected_byte_reuse": base_signature_present,
                    "reused_byte_identical": bool(right_entry.get("reused_byte_identical", False)),
                    "unaffected_byte_reuse_pass": reuse_ok,
                    "video_frame_count_left": len(left_frames),
                    "video_frame_count_right": len(right_frames),
                    "video_frames_equal": frames_equal,
                    "audio_samples_left": int(left_pcm.shape[0]),
                    "audio_samples_right": int(right_pcm.shape[0]),
                    "audio_sample_rate_left": left_rate,
                    "audio_sample_rate_right": right_rate,
                    "audio_channels_left": left_channels,
                    "audio_channels_right": right_channels,
                    "audio_samples_equal": audio_samples_equal,
                    "max_abs_audio_sample_difference": max_audio_diff,
                    "stage_equal": stage_equal,
                }
            )

    result = {
        "left_bundle": str(left),
        "right_bundle": str(right),
        "terminal_count": len(common_terminals),
        "stage_terminal_pairs": len(stage_reports),
        "video_and_audio_all_equal": all_equal,
        "unaffected_byte_reuse_all_pass": all_reuse_ok,
        "segment_signatures_all_equal": all_signatures_equal,
        "all_pass": all_equal and all_reuse_ok and all_signatures_equal,
        "stages": stage_reports,
    }
    if report_path:
        write_json(report_path, result)
    return result


def _load_base_entries(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        return {}
    manifest = read_json(manifest_path)
    output: dict[tuple[str, str], dict[str, Any]] = {}
    for terminal_id, terminal_entry in manifest.get("terminals", {}).items():
        package = read_json(root / terminal_entry["manifest_path"])
        for entry in package.get("stages", []):
            output[(terminal_id, entry["stage_id"])] = entry
    return output

