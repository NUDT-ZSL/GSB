from __future__ import annotations

import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .audio import read_wav
from .config import load_plan_config
from .consistency import run_consistency_check
from .detection import detect_events
from .evaluation import evaluate_against_truth
from .features import compute_frame_features
from .findings import build_findings, build_unrecognized_events
from .fusion import localize_events_fused
from .matching import match_steps
from .reporting import render_summary_markdown, write_bundle_outputs
from .storage import persist_sqlite, sqlite_counts
from .synthesis import generate_from_config_file
from .util import ensure_dir, read_json, sha256_file, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_generation(sample_config_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    output = ensure_dir(output_dir)
    result = generate_from_config_file(sample_config_path, output)
    config_path = Path(sample_config_path).resolve()
    return {
        "output_dir": str(output),
        "recording": str(result["recording"]),
        "ground_truth": str(result["ground_truth"]),
        "sample_config_path": str(config_path),
        "sample_config_sha256": sha256_file(config_path),
        "recording_sha256": sha256_file(result["recording"]),
        "ground_truth_sha256": sha256_file(result["ground_truth"]),
    }


def run_process(
    output_dir: str | Path,
    plan_config_path: str | Path,
    audio_path: str | Path | None = None,
    ground_truth_path: str | Path | None = None,
    sample_config_path: str | Path | None = None,
) -> dict[str, Any]:
    out = ensure_dir(output_dir).resolve()
    audio_path = Path(audio_path or out / "recording.wav")
    ground_truth_path = Path(ground_truth_path or out / "ground_truth.json")
    if not audio_path.exists():
        raise FileNotFoundError(f"录音不存在，请先运行 generate/run-all: {audio_path}")
    if not ground_truth_path.exists():
        raise FileNotFoundError(f"标注文件不存在: {ground_truth_path}")

    plan = load_plan_config(plan_config_path)
    annotation = read_json(ground_truth_path)
    audio, sample_rate = read_wav(audio_path)
    expected_channels = int(annotation.get("channels", audio.shape[0]))
    if audio.shape[0] != expected_channels:
        raise ValueError(f"录音声道数 {audio.shape[0]} 与标注 {expected_channels} 不一致")
    if sample_rate != int(annotation.get("sample_rate", sample_rate)):
        raise ValueError(f"采样率 {sample_rate} 与标注 {annotation.get('sample_rate')} 不一致")
    mics = annotation.get("mic_layout") or []
    if len(mics) != audio.shape[0]:
        raise ValueError("标注中的麦克风坐标数量与录音声道数不一致")
    sound_speed = float(annotation.get("sound_speed_mps", 343.0))
    reference_mic_id = annotation.get("reference_mic_id", mics[0].get("id"))
    reference_mic = next((mic for mic in mics if mic.get("id") == reference_mic_id), mics[0])
    array_heading_deg = float(reference_mic.get("heading_deg", 0.0))

    features = compute_frame_features(audio, sample_rate)
    events, scores, _ = detect_events(audio, sample_rate, features)
    localizations = localize_events_fused(
        events, audio, sample_rate, mics, sound_speed, array_heading_deg=array_heading_deg
    )
    for event, localization in zip(events, localizations):
        event["localization"] = localization

    matching = match_steps(events, plan)
    findings = build_findings(events, plan, matching)
    unrecognized = build_unrecognized_events(events)
    truth_check = evaluate_against_truth(events, annotation, matching["mappings"])

    plan_path = Path(plan_config_path).resolve()
    sample_config_sha = sha256_file(Path(sample_config_path).resolve()) if sample_config_path is not None else None
    run_id = f"run-{annotation.get('sample_id', 'sample')}-{annotation.get('seed', 'noseed')}"
    sqlite_path = (out / "fire_drill.sqlite3").resolve()
    run_metadata = {
        "run_id": run_id,
        "sample_id": annotation.get("sample_id"),
        "seed": annotation.get("seed"),
        "sample_rate": sample_rate,
        "channels": audio.shape[0],
        "duration_s": annotation.get("duration_s"),
        "sample_config_path": str(Path(sample_config_path).resolve()) if sample_config_path else None,
        "plan_config_path": str(plan_path),
        "output_dir": str(out.resolve()),
        "numpy_version": np.__version__,
        "python_version": platform.python_version(),
        "created_utc": _utc_now(),
        "sample_config_sha256": sample_config_sha,
        "plan_config_sha256": sha256_file(plan_path),
        "recording_sha256": sha256_file(audio_path),
        "ground_truth_sha256": sha256_file(ground_truth_path),
        "sqlite_path": str(sqlite_path),
    }

    bundle = {
        "features": features,
        "scores": scores,
        "events": events,
        "matching": matching,
        "findings": findings,
        "unrecognized": unrecognized,
        "truth_check": truth_check,
        "plan": plan,
        "annotation": annotation,
        "run": run_metadata,
    }
    paths = write_bundle_outputs(out, bundle)
    persist_sqlite(sqlite_path, bundle)
    db_counts = sqlite_counts(sqlite_path)
    consistency = run_consistency_check(out)

    report_context = {
        "events": events,
        "matching": matching,
        "findings": findings,
        "unrecognized": unrecognized,
        "truth_check": truth_check,
        "plan": plan,
        "run": run_metadata,
        "consistency": consistency,
        "db_counts": db_counts,
    }
    report_text = render_summary_markdown(report_context)
    report_path = out / "evaluation_summary.md"
    report_path.write_text(report_text, encoding="utf-8")
    paths["summary_report"] = report_path

    manifest = {
        "run_id": run_id,
        "created_utc": run_metadata["created_utc"],
        "input": {
            "audio": str(audio_path),
            "ground_truth": str(ground_truth_path),
            "plan_config": str(plan_path),
            "sample_config": str(Path(sample_config_path).resolve()) if sample_config_path else None,
        },
        "hashes": {
            "recording_sha256": run_metadata["recording_sha256"],
            "ground_truth_sha256": run_metadata["ground_truth_sha256"],
            "plan_config_sha256": run_metadata["plan_config_sha256"],
            "sample_config_sha256": sample_config_sha,
        },
        "counts": {
            "frames": int(len(features.frame_starts_s)),
            "events": len(events),
            "mappings": len(matching["mappings"]),
            "findings": len(findings),
            "omissions": sum(1 for item in findings if item["kind"] == "omission"),
            "out_of_order_pairs": sum(1 for item in findings if item["kind"] == "out_of_order"),
            "unrecognized": len(unrecognized),
            "truth_matches": truth_check["matched_count"],
        },
        "db_counts": db_counts,
        "consistency_ok": consistency["ok"],
        "output_files": {key: str(value) for key, value in paths.items()},
    }
    write_json(out / "run_manifest.json", manifest)
    return {
        "output_dir": str(out),
        "paths": {key: str(value) for key, value in paths.items()},
        "manifest": manifest,
        "truth_check": truth_check,
        "matching": matching,
        "findings": findings,
        "consistency": consistency,
        "db_counts": db_counts,
    }


def run_all(sample_config_path: str | Path, plan_config_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    generation = run_generation(sample_config_path, output_dir)
    process_result = run_process(
        output_dir,
        plan_config_path,
        audio_path=generation["recording"],
        ground_truth_path=generation["ground_truth"],
        sample_config_path=sample_config_path,
    )
    process_result["generation"] = generation
    return process_result
