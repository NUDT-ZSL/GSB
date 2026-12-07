"""Verification orchestration: independent reference comparison + rerun
determinism checks + a combined acceptance summary."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .audioio import sha256_file
from .config import DEFAULT_CONFIG
from .pipeline import (
    canonical_json,
    dump_json,
    load_truth,
    process_audio,
    run_batch,
)
from .reference import compare_pipeline


def verify_batch_dir(
    batch_dir: str | Path,
    *,
    run_if_missing: bool = True,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    batch_dir = Path(batch_dir)
    truth = load_truth(batch_dir)
    if truth is None:
        raise FileNotFoundError(f"truth.json not found in {batch_dir}")
    result_path = batch_dir / "pipeline_result.json"
    if result_path.exists():
        import json

        with open(result_path, "r", encoding="utf-8") as handle:
            result = json.load(handle)
    elif run_if_missing:
        result = run_batch(batch_dir, db_path=db_path)
    else:
        raise FileNotFoundError(f"pipeline_result.json not found in {batch_dir}")

    report = compare_pipeline(truth, result)
    dump_json(batch_dir / "verification_report.json", report)
    return report


def determinism_check(batch_dir: str | Path) -> dict[str, Any]:
    """Run the pure audio pipeline twice and compare canonical field output."""
    batch_dir = Path(batch_dir)
    wav_path = batch_dir / "recording.wav"
    first = process_audio(wav_path, config=DEFAULT_CONFIG, batch_id="determinism")
    second = process_audio(wav_path, config=DEFAULT_CONFIG, batch_id="determinism")
    first_blob = canonical_json(first)
    second_blob = canonical_json(second)
    return {
        "batch_dir": str(batch_dir),
        "identical": bool(first_blob == second_blob),
        "canonical_sha256": sha256_bytes(first_blob.encode("utf-8")),
        "byte_length": len(first_blob.encode("utf-8")),
    }


def sha256_bytes(payload: bytes) -> str:
    import hashlib

    return hashlib.sha256(payload).hexdigest()


def verify_all(
    data_dir: str | Path = "data",
    *,
    check_determinism: bool = True,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    batch_dirs = sorted(
        p for p in data_dir.iterdir()
        if p.is_dir() and (p / "truth.json").exists()
    ) if data_dir.exists() else []

    reports: list[dict[str, Any]] = []
    determinism: list[dict[str, Any]] = []
    for batch_dir in batch_dirs:
        report = verify_batch_dir(batch_dir)
        reports.append(report)
        if check_determinism:
            determinism.append(determinism_check(batch_dir))

    summary = {
        "format": "excav-record-verification-summary/1",
        "data_dir": str(data_dir),
        "batch_count": len(reports),
        "all_overall_pass": all(r["overall_pass"] for r in reports),
        "all_checks": {
            check: all(r["checks"].get(check) for r in reports)
            for check in (reports[0]["checks"].keys() if reports else [])
        },
        "determinism": determinism,
        "determinism_all_identical": all(d["identical"] for d in determinism),
        "batches": [
            {
                "batch_id": r["batch_id"],
                "kind": r.get("kind"),
                "overall_pass": r["overall_pass"],
                "checks": r["checks"],
                "segmentation_counts": {
                    "truth": r["segmentation"]["truth_segment_count"],
                    "detected": r["segmentation"]["detected_segment_count"],
                },
                "repeat_recovered": len(r["merge_dedup"]["recovered_repeat_pairs"]),
                "repeat_total": len(r["merge_dedup"]["truth_repeat_pairs"]),
                "text_exact": r["transcription"]["exact_segment_text_count"],
                "text_compared": r["transcription"]["compared_segment_count"],
                "boundary_max_abs_ms": {
                    "start": r["segmentation"][
                        "start_abs_err_ms_distribution"]["max"],
                    "end": r["segmentation"][
                        "end_abs_err_ms_distribution"]["max"],
                },
                "timestamp_vs_ref_median_ms": {
                    "start": r["timestamps"][
                        "start_vs_reference_ms_distribution"]["median"],
                    "end": r["timestamps"][
                        "end_vs_reference_ms_distribution"]["median"],
                },
                "oob_detected": len(
                    r["timestamps"]["out_of_bounds_against_detected_segments"]
                ),
                "oob_truth": len(
                    r["timestamps"]["out_of_bounds_against_truth_segments"]
                ),
                "review_items": None,
            }
            for r in reports
        ],
    }
    dump_json(data_dir / "verification_summary.json", summary)
    return summary
