"""Project-level analysis, master assembly, local remix, and verification."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    ACCOMPANIMENT_METRIC,
    DEFAULT_CAP_TOLERANCE_DB,
    DEFAULT_LOUDNESS_TOLERANCE_DB,
    DEFAULT_MASK_THRESHOLD_DB,
    DEFAULT_SPEECH_BAND_HZ,
    LOUDNESS_METRIC,
    MASKING_METRIC,
    SCHEMA_VERSION,
)
from .masking import estimate_masking
from .mixing import mix_chapter
from .project import (
    apply_pause_edit,
    array_sha256,
    chapter_by_id,
    load_project,
    read_json,
    save_array,
    write_json,
)


def write_wav(path: Path, signal: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(np.asarray(signal, dtype=np.float64), -1.0, 1.0)
    pcm = np.round(pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm.tobytes())


def _save_gate_diagnostics(root: Path, chapter_id: str, gates: dict[str, Any]) -> str:
    path = root / "results" / "gates" / f"{chapter_id}.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        frame_starts=gates["frame_starts"],
        voiced=gates["voiced"],
        unvoiced=gates["unvoiced"],
        silence=gates["silence"],
        speech_active=gates["speech_active"],
        pause=gates["pause"],
        raw_envelope_db=gates["raw_envelope_db"],
    )
    return path.relative_to(root).as_posix()


def _save_masking_diagnostics(root: Path, chapter_id: str, masking: dict[str, Any]) -> str:
    path = root / "results" / "masking" / f"{chapter_id}.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        frame_starts=masking["frame_starts"],
        dialogue_band_db=masking["dialogue_band_db"],
        accompaniment_band_db=masking["accompaniment_band_db"],
        masking_excess_db=masking["masking_excess_db"],
        active=masking["active"],
        masked=masking["masked"],
        speech_band_bins=masking["speech_band_bins"],
    )
    return path.relative_to(root).as_posix()


def _save_gain_diagnostics(root: Path, chapter_id: str, gains: dict[str, Any]) -> str:
    path = root / "results" / "gain_curves" / f"{chapter_id}.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        dialogue_curve_raw_db=gains["dialogue_curve_raw_db"],
        dialogue_curve_db=gains["dialogue_curve_db"],
        accompaniment_curve_raw_db=gains["accompaniment_curve_raw_db"],
        accompaniment_curve_db=gains["accompaniment_curve_db"],
        dialogue_segment_gains_db=gains["dialogue_segment_gains_db"],
        accompaniment_segment_gains_db=gains["accompaniment_segment_gains_db"],
    )
    return path.relative_to(root).as_posix()


def _masking_summary(masking: dict[str, Any]) -> dict[str, Any]:
    return {
        "branch": masking["branch"],
        "masked_ratio": float(masking["masked_ratio"]),
        "mean_excess_db": float(masking["mean_excess_db"]),
        "threshold_db": float(masking["threshold_db"]),
        "masked_intervals": masking["masked_intervals"],
        "analytic": masking["analytic"],
        "speech_band_hz": masking["speech_band_hz"],
        "masking_metric": MASKING_METRIC,
    }


def analyze_project(
    project_dir: str | Path,
    *,
    frame_size: int | None = None,
    hop_size: int | None = None,
) -> dict[str, Any]:
    """Recompute all chapter diagnostics and the full mastering render."""

    root, manifest = load_project(project_dir)
    analysis_options = manifest.get("analysis", {})
    frame_size = int(frame_size or analysis_options.get("frame_size", 1024))
    hop_size = int(hop_size or analysis_options.get("hop_size", 256))
    speech_band = tuple(
        analysis_options.get("speech_band_hz", list(DEFAULT_SPEECH_BAND_HZ))
    )
    sample_rate = int(manifest["sample_rate"])
    master = np.zeros(int(manifest["master"]["length_samples"]), dtype=np.float64)
    chapter_reports: list[dict[str, Any]] = []

    for chapter in manifest["chapters"]:
        result = mix_chapter(
            root,
            chapter,
            frame_size=frame_size,
            hop_size=hop_size,
            speech_band_hz=speech_band,
        )
        chapter_id = str(chapter["id"])
        gates_path = _save_gate_diagnostics(root, chapter_id, result["gates"])
        masking_path = _save_masking_diagnostics(
            root, chapter_id, result["masking_before"]
        )
        gains_path = _save_gain_diagnostics(root, chapter_id, result["gains"])
        stem_dir = root / "results" / "chapter_renders"
        dialogue_path = save_array(
            root, stem_dir / f"{chapter_id}_dialogue.npy", result["dialogue_out"]
        )
        accompaniment_path = save_array(
            root,
            stem_dir / f"{chapter_id}_accompaniment.npy",
            result["accompaniment_out"],
        )
        stem_path = save_array(
            root, stem_dir / f"{chapter_id}_stem.npy", result["master_stem"]
        )
        start = int(chapter["timeline"]["start_sample"])
        end = start + int(result["master_stem"].size)
        master[start:end] += result["master_stem"]
        gain_summary = result["gains"]
        report = {
            "id": chapter_id,
            "index": int(chapter["index"]),
            "title": chapter["title"],
            "duration_s": float(chapter["duration_s"]),
            "timeline": chapter["timeline"],
            "target_dialogue_dbfs": float(chapter["target_dialogue_dbfs"]),
            "accompaniment_max_dbfs": float(chapter["accompaniment_max_dbfs"]),
            "branch": result["masking_before"]["branch"],
            "stats": result["stats"],
            "gate": {
                "source": result["gates"]["gate_source"],
                "pause_preserved": result["gates"]["pause_preserved"],
                "active_frames": int(np.count_nonzero(result["gates"]["speech_active"])),
                "voiced_frames": int(np.count_nonzero(result["gates"]["voiced"])),
                "unvoiced_frames": int(np.count_nonzero(result["gates"]["unvoiced"])),
                "pause_frames": int(np.count_nonzero(result["gates"]["pause"])),
                "pause_intervals": result["gates"]["pause_intervals"],
                "pause_frame_counts": result["gates"]["pause_frame_counts"],
                "diagnostics_path": gates_path,
            },
            "masking": _masking_summary(result["masking_before"]),
            "masking_after": _masking_summary(result["masking_after"]),
            "gains": {
                "segments": gain_summary["segments"],
                "constraints": gain_summary["constraints"],
                "seam_report": gain_summary["seam_report"],
                "smoothing_difference": gain_summary["smoothing_difference"],
                "diagnostics_path": gains_path,
                "masking_diagnostics_path": masking_path,
            },
            "renders": {
                "dialogue_path": dialogue_path,
                "accompaniment_path": accompaniment_path,
                "stem_path": stem_path,
            },
        }
        chapter_reports.append(report)

    failed = [
        report["id"] for report in chapter_reports if not report["stats"]["passed"]
    ]
    analysis = {
        "schema_version": SCHEMA_VERSION,
        "seed": int(manifest["seed"]),
        "sample_rate": sample_rate,
        "metrics": {
            "loudness": LOUDNESS_METRIC,
            "accompaniment": ACCOMPANIMENT_METRIC,
            "masking": MASKING_METRIC,
            "loudness_tolerance_db": DEFAULT_LOUDNESS_TOLERANCE_DB,
            "cap_tolerance_db": DEFAULT_CAP_TOLERANCE_DB,
            "mask_threshold_db": DEFAULT_MASK_THRESHOLD_DB,
        },
        "master": {
            "length_samples": int(master.size),
            "length_s": master.size / sample_rate,
            "sha256": array_sha256(master),
            "path": "results/master.npy",
            "wav_path": "results/master.wav",
            "peak_dbfs": float(
                20.0 * np.log10(max(1e-6, float(np.max(np.abs(master)))))
            ),
        },
        "chapters": chapter_reports,
        "failed_chapters": failed,
        "all_passed": len(failed) == 0,
        "diagnostic_only": False,
    }
    results_dir = root / "results"
    save_array(root, results_dir / "master.npy", master)
    write_wav(results_dir / "master.wav", master, sample_rate)
    write_json(results_dir / "analysis.json", analysis)
    return analysis


def affected_chapters(
    old_manifest: dict[str, Any],
    new_manifest: dict[str, Any],
    changed_chapters: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """Return changed chapters plus chapters whose timeline position changed."""

    changed = set(str(item) for item in changed_chapters)
    old_lookup = {chapter["id"]: chapter for chapter in old_manifest["chapters"]}
    affected: list[str] = []
    for chapter in new_manifest["chapters"]:
        chapter_id = str(chapter["id"])
        old = old_lookup.get(chapter_id)
        timeline = chapter.get("timeline", {})
        old_timeline = old.get("timeline", {}) if old else {}
        position_changed = (
            old is None
            or int(timeline.get("start_sample", -1))
            != int(old_timeline.get("start_sample", -2))
            or int(timeline.get("end_sample", -1))
            != int(old_timeline.get("end_sample", -2))
        )
        if chapter_id in changed or position_changed:
            affected.append(chapter_id)
    return affected


def build_local_master(
    project_dir: str | Path,
    old_manifest: dict[str, Any],
    old_master: np.ndarray,
    *,
    changed_chapters: list[str] | tuple[str, ...] = (),
    frame_size: int = 1024,
    hop_size: int = 256,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Re-render only dependency-affected chapters and preserve all others."""

    root, manifest = load_project(project_dir)
    sample_rate = int(manifest["sample_rate"])
    affected = affected_chapters(old_manifest, manifest, changed_chapters)
    affected_set = set(affected)
    old_lookup = {chapter["id"]: chapter for chapter in old_manifest["chapters"]}
    out = np.zeros(int(manifest["master"]["length_samples"]), dtype=np.float64)
    preserved: list[dict[str, Any]] = []
    old_master = np.asarray(old_master, dtype=np.float64)

    for chapter in manifest["chapters"]:
        chapter_id = str(chapter["id"])
        if chapter_id in affected_set:
            continue
        old = old_lookup[chapter_id]
        new_start = int(chapter["timeline"]["start_sample"])
        new_end = int(chapter["timeline"]["end_sample"])
        old_start = int(old["timeline"]["start_sample"])
        old_end = int(old["timeline"]["end_sample"])
        if (new_start, new_end) != (old_start, old_end):
            affected.append(chapter_id)
            affected_set.add(chapter_id)
            continue
        if old_end > old_master.size:
            raise ValueError(f"old master does not contain chapter {chapter_id}")
        out[new_start:new_end] = old_master[old_start:old_end].copy()
        preserved.append(
            {
                "id": chapter_id,
                "start_sample": new_start,
                "end_sample": new_end,
                "sha256": array_sha256(out[new_start:new_end]),
            }
        )

    rendered: list[dict[str, Any]] = []
    for chapter in manifest["chapters"]:
        chapter_id = str(chapter["id"])
        if chapter_id not in affected_set:
            continue
        result = mix_chapter(
            root,
            chapter,
            frame_size=frame_size,
            hop_size=hop_size,
            speech_band_hz=tuple(
                manifest.get("analysis", {}).get(
                    "speech_band_hz", list(DEFAULT_SPEECH_BAND_HZ)
                )
            ),
        )
        start = int(chapter["timeline"]["start_sample"])
        end = start + int(result["master_stem"].size)
        out[start:end] += result["master_stem"]
        rendered.append(
            {
                "id": chapter_id,
                "start_sample": start,
                "end_sample": end,
                "sha256": array_sha256(out[start:end]),
            }
        )
    return out, {
        "affected_chapters": affected,
        "rendered_chapters": rendered,
        "preserved_chapters": preserved,
        "sample_rate": sample_rate,
    }


def compare_masters(local: np.ndarray, full: np.ndarray) -> dict[str, Any]:
    local = np.asarray(local, dtype=np.float64)
    full = np.asarray(full, dtype=np.float64)
    same_length = local.size == full.size
    common = min(local.size, full.size)
    difference = np.abs(local[:common] - full[:common])
    mismatch = int(np.count_nonzero(difference))
    if not same_length:
        mismatch += abs(local.size - full.size)
    return {
        "identical": bool(same_length and mismatch == 0),
        "same_length": bool(same_length),
        "local_length_samples": int(local.size),
        "full_length_samples": int(full.size),
        "mismatch_samples": mismatch,
        "max_abs_diff": float(np.max(difference) if difference.size else 0.0),
        "local_sha256": array_sha256(local),
        "full_sha256": array_sha256(full),
    }


def verify_remix(
    project_dir: str | Path,
    *,
    chapter_id: str = "ch05",
    pause_id: str | None = None,
    delta_s: float = 0.08,
) -> dict[str, Any]:
    """Edit a layout pause, locally remix, then compare against a full remix."""

    root, old_manifest = load_project(project_dir)
    master_path = root / "results" / "master.npy"
    if not master_path.exists():
        analyze_project(root)
        old_manifest = load_project(root)[1]
    old_master = np.load(master_path, allow_pickle=False)
    chapter = chapter_by_id(old_manifest, chapter_id)
    if pause_id is None:
        if not chapter["layout_pause_marks"]:
            raise ValueError(f"{chapter_id} has no layout pause marks")
        pause_id = str(chapter["layout_pause_marks"][-1]["id"])
    mark = next(
        item for item in chapter["layout_pause_marks"] if item["id"] == pause_id
    )
    old_duration = float(mark["duration_s"])
    new_duration = float(
        min(2.0, max(0.02, old_duration + float(delta_s)))
    )
    if abs(new_duration - old_duration) < 1e-12:
        raise ValueError("pause edit must change the duration")
    old_manifest = apply_pause_edit(
        root, chapter_id, pause_id, new_duration, write=True
    )
    _, new_manifest = load_project(root)
    full_analysis = analyze_project(root)
    full_master = np.load(root / "results" / "master.npy", allow_pickle=False)
    local_master, local_info = build_local_master(
        root,
        old_manifest,
        old_master,
        changed_chapters=[chapter_id],
        frame_size=int(new_manifest.get("analysis", {}).get("frame_size", 1024)),
        hop_size=int(new_manifest.get("analysis", {}).get("hop_size", 256)),
    )
    comparison = compare_masters(local_master, full_master)
    preserved_ok = True
    preserved_checks: list[dict[str, Any]] = []
    old_lookup = {item["id"]: item for item in old_manifest["chapters"]}
    for item in local_info["preserved_chapters"]:
        chapter_id_value = item["id"]
        start = int(item["start_sample"])
        end = int(item["end_sample"])
        old_chapter = old_lookup[chapter_id_value]
        old_start = int(old_chapter["timeline"]["start_sample"])
        old_end = int(old_chapter["timeline"]["end_sample"])
        exact = bool(
            end <= old_master.size
            and np.array_equal(local_master[start:end], old_master[old_start:old_end])
        )
        preserved_ok = preserved_ok and exact
        preserved_checks.append(
            {
                "id": chapter_id_value,
                "samples_identical_to_previous_master": exact,
                "sha256": item["sha256"],
            }
        )
    report = {
        "verified": bool(comparison["identical"] and preserved_ok),
        "conclusion": (
            "局部重混与全量重混逐采样一致"
            if comparison["identical"]
            else "局部重混与全量重混存在采样差异"
        ),
        "edit": {
            "chapter_id": chapter_id,
            "pause_id": pause_id,
            "old_duration_s": old_duration,
            "new_duration_s": new_duration,
            "delta_s": new_duration - old_duration,
        },
        "dependency": {
            "affected_chapters": local_info["affected_chapters"],
            "rendered_chapters": local_info["rendered_chapters"],
            "preserved_chapters": preserved_checks,
            "unaffected_samples_preserved": bool(preserved_ok),
        },
        "comparison": comparison,
        "full_analysis_all_passed": bool(full_analysis["all_passed"]),
        "failed_chapters": full_analysis["failed_chapters"],
    }
    save_array(root, root / "results" / "remix_local_master.npy", local_master)
    write_json(root / "results" / "remix_verification.json", report)
    return report


def validate_project(project_dir: str | Path) -> dict[str, Any]:
    root, manifest = load_project(project_dir)
    analysis_path = root / "results" / "analysis.json"
    verification_path = root / "results" / "remix_verification.json"
    analysis = read_json(analysis_path) if analysis_path.exists() else None
    verification = read_json(verification_path) if verification_path.exists() else None
    checks: dict[str, Any] = {
        "manifest_exists": (root / "manifest.json").exists(),
        "analysis_exists": analysis is not None,
        "all_chapters_passed": bool(analysis and analysis.get("all_passed")),
        "all_gates_preserve_pauses": bool(
            analysis
            and all(
                chapter["gate"]["pause_preserved"] for chapter in analysis["chapters"]
            )
        ),
        "all_analytic_masking_verified": bool(
            analysis
            and all(
                chapter["masking"]["analytic"]["passed"]
                for chapter in analysis["chapters"]
            )
        ),
        "all_gain_constraints_hold": bool(
            analysis
            and all(
                chapter["stats"]["loudness_ok"]
                and chapter["stats"]["accompaniment_cap_ok"]
                and chapter["gains"]["constraints"]["accompaniment_gains_nonpositive"]
                and chapter["gains"]["constraints"]["cap_respected_during_solve"]
                for chapter in analysis["chapters"]
            )
        ),
        "all_gain_slopes_limited": bool(
            analysis
            and all(
                chapter["gains"]["seam_report"]["passed"]
                for chapter in analysis["chapters"]
            )
        ),
        "remix_verification_exists": verification is not None,
        "local_remix_matches_full": bool(
            verification and verification.get("comparison", {}).get("identical")
        ),
        "unaffected_samples_preserved": bool(
            verification
            and verification.get("dependency", {}).get(
                "unaffected_samples_preserved"
            )
        ),
    }
    checks["passed"] = all(checks.values())
    return {
        "project": str(root),
        "seed": int(manifest["seed"]),
        "checks": checks,
        "analysis_summary": {
            "failed_chapters": analysis.get("failed_chapters", [])
            if analysis
            else None,
            "chapter_count": len(manifest["chapters"]),
        },
        "remix": verification,
    }


def project_summary(project_dir: str | Path) -> dict[str, Any]:
    root = Path(project_dir)
    manifest = read_json(root / "manifest.json")
    analysis_path = root / "results" / "analysis.json"
    verification_path = root / "results" / "remix_verification.json"
    return {
        "manifest": manifest,
        "analysis": read_json(analysis_path) if analysis_path.exists() else None,
        "remix_verification": (
            read_json(verification_path) if verification_path.exists() else None
        ),
    }
