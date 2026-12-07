"""End-to-end offline processing orchestration.

``process_audio`` is a pure-ish deterministic function from WAV path to the
full result structure (used by the determinism check and tests).
``run_batch`` additionally writes the human-readable artifacts and persists
the snapshot to SQLite.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import PIPELINE_VERSION, SCHEMA_VERSION
from .audioio import read_wav_mono, sha256_file
from .config import BATCH_SPECS, DEFAULT_CONFIG, PipelineConfig, batch_dir_name
from .merge import build_paragraphs, merge_segments
from .review import build_review_items
from .segment import segment_speech
from .storage import connect, persist_result
from .timestamps import assign_timestamps, render_timed_transcript, renumber_events
from .transcribe import LocalTranscriber


def json_default(obj: Any) -> Any:
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (set, tuple)):
        return list(obj)
    return str(obj)


def dump_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=json_default)
        handle.write("\n")


def canonical_json(payload: Any) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, indent=2, default=json_default
    )


def process_audio(
    wav_path: str | Path,
    config: PipelineConfig = DEFAULT_CONFIG,
    batch_id: str = "batch",
    transcriber: LocalTranscriber | None = None,
) -> dict[str, Any]:
    track, sample_rate = read_wav_mono(wav_path)
    if sample_rate != config.sample_rate:
        raise ValueError(
            f"expected {config.sample_rate} Hz mono WAV, got {sample_rate} Hz"
        )

    segments, vad_diagnostics = segment_speech(track, config)
    transcriber = transcriber or LocalTranscriber(config)
    for seg in segments:
        seg.update(transcriber.transcribe_segment(track, seg))

    outcome = merge_segments(segments, config)
    clip_events = assign_timestamps(outcome.groups, segments, config)
    outcome.events.extend(clip_events)
    renumber_events(outcome.events)

    paragraphs = build_paragraphs(outcome.groups)
    sentences = [sent for group in outcome.groups for sent in group.get("sentences", [])]
    review_items = build_review_items(segments, outcome.groups, config, batch_id)
    timed_text = render_timed_transcript(outcome.groups, config.sample_rate)

    total_clip = sum(int(sent.get("clip_samples", 0)) for sent in sentences)
    stats = {
        "segment_count": len(segments),
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "merge_event_count": sum(1 for e in outcome.events if e["event_kind"] == "merge"),
        "adjacent_pair_count": sum(
            1 for e in outcome.events if e["event_kind"] == "adjacent_pair"
        ),
        "dedup_event_count": sum(1 for e in outcome.events if e["event_kind"] == "dedup"),
        "clip_event_count": sum(
            1 for e in outcome.events if e["event_kind"] == "timestamp_clip"
        ),
        "review_item_count": len(review_items),
        "low_confidence_segment_count": sum(
            1 for seg in segments if seg.get("needs_review")
        ),
        "total_clip_samples": total_clip,
        "total_clip_ms": round(total_clip * 1000.0 / config.sample_rate, 3),
        "mean_confidence": round(
            float(np.mean([seg["confidence"] for seg in segments])) if segments else 0.0,
            4,
        ),
    }

    return {
        "format": "excav-record-result/1",
        "batch_id": batch_id,
        "pipeline_version": PIPELINE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "config_hash": config.config_hash(),
        "config": config.to_dict(),
        "sample_rate": sample_rate,
        "n_samples": int(track.shape[0]),
        "duration_sec": round(track.shape[0] / sample_rate, 6),
        "segments": segments,
        "paragraphs": paragraphs,
        "sentences": sentences,
        "merge_log": outcome.events,
        "review_items": review_items,
        "transcript_timed_text": timed_text,
        "vad_diagnostics": vad_diagnostics,
        "stats": stats,
    }


REVIEW_CSV_COLUMNS = [
    "review_id", "batch_id", "seg_id", "sentence_id", "start_ms", "end_ms",
    "trigger_reason", "confidence", "snr_db", "flatness", "decode_margin",
    "candidate_text", "alternative_text", "suggested_check",
]


def _write_review_csv(path: Path, items: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_CSV_COLUMNS,
                                extrasaction="ignore")
        writer.writeheader()
        for item in items:
            writer.writerow(item)


def load_truth(batch_dir: str | Path) -> dict[str, Any] | None:
    truth_path = Path(batch_dir) / "truth.json"
    if not truth_path.exists():
        return None
    with open(truth_path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def run_batch(
    batch_dir: str | Path,
    db_path: str | Path | None = None,
    config: PipelineConfig = DEFAULT_CONFIG,
) -> dict[str, Any]:
    batch_dir = Path(batch_dir)
    wav_path = batch_dir / "recording.wav"
    if not wav_path.exists():
        raise FileNotFoundError(f"missing recording.wav in {batch_dir}")

    truth = load_truth(batch_dir)
    batch_id = truth["batch_id"] if truth else batch_dir.name.split("_seed")[0]
    result = process_audio(wav_path, config=config, batch_id=batch_id)
    if truth:
        result["batch_kind"] = truth.get("kind")
        result["seed"] = truth.get("seed")
        result["title"] = truth.get("title")
    else:
        result["batch_kind"] = None
        result["seed"] = None
        result["title"] = None

    audio_sha = sha256_file(wav_path)
    truth_path = batch_dir / "truth.json"
    truth_sha = sha256_file(truth_path) if truth_path.exists() else None
    result["audio_sha256"] = audio_sha
    result["truth_sha256"] = truth_sha

    dump_json(batch_dir / "pipeline_result.json", result)
    dump_json(
        batch_dir / "transcript.json",
        {
            "format": "excav-record-transcript/1",
            "batch_id": batch_id,
            "pipeline_version": PIPELINE_VERSION,
            "sample_rate": result["sample_rate"],
            "duration_sec": result["duration_sec"],
            "paragraphs": result["paragraphs"],
            "sentences": [
                {
                    "sentence_id": s["sentence_id"],
                    "paragraph_id": s["paragraph_id"],
                    "seg_id": s["seg_id"],
                    "text": s["text"],
                    "start_sample": s["start_sample"],
                    "end_sample": s["end_sample"],
                    "start_ms": s["start_ms"],
                    "end_ms": s["end_ms"],
                    "clip_samples": s["clip_samples"],
                }
                for s in result["sentences"]
            ],
        },
    )
    with open(batch_dir / "transcript_timed.txt", "w", encoding="utf-8") as handle:
        handle.write(result["transcript_timed_text"])
    dump_json(
        batch_dir / "merge_log.json",
        {"batch_id": batch_id, "pipeline_version": PIPELINE_VERSION,
         "events": result["merge_log"]},
    )
    dump_json(
        batch_dir / "review_list.json",
        {"batch_id": batch_id, "items": result["review_items"]},
    )
    _write_review_csv(batch_dir / "review_list.csv", result["review_items"])

    snapshot_id = None
    if db_path is not None:
        conn = connect(db_path)
        try:
            snapshot_id = persist_result(
                conn,
                result,
                audio_sha256=audio_sha,
                truth_sha256=truth_sha,
                seed=result.get("seed"),
                batch_kind=result.get("batch_kind"),
                title=result.get("title"),
            )
        finally:
            conn.close()
    result["snapshot_id"] = snapshot_id
    return result


def discover_batch_dirs(data_dir: str | Path) -> list[Path]:
    data_dir = Path(data_dir)
    dirs = sorted(
        p for p in data_dir.iterdir()
        if p.is_dir() and (p / "recording.wav").exists()
    ) if data_dir.exists() else []
    return dirs


def process_all(
    data_dir: str | Path = "data",
    db_path: str | Path | None = "data/db/excavation_records.db",
    config: PipelineConfig = DEFAULT_CONFIG,
) -> list[dict[str, Any]]:
    results = []
    for batch_dir in discover_batch_dirs(data_dir):
        results.append(run_batch(batch_dir, db_path=db_path, config=config))
    return results


def expected_batch_dirs(data_dir: str | Path) -> list[Path]:
    data_dir = Path(data_dir)
    return [
        data_dir / batch_dir_name(spec["batch_id"], int(spec["seed"]))
        for spec in BATCH_SPECS
    ]
