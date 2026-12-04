"""End-to-end tests for deterministic generation, analysis and snapshots."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from archive_aligner.analysis import analyze_performance, load_snapshot
from archive_aligner.config import load_score_config, resolve_analysis_params
from archive_aligner.evaluation import evaluate_analysis
from archive_aligner.generator import generate_performance
from archive_aligner.util import file_sha256, read_json


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "demo_score.json"


def test_generation_is_byte_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_performance(CONFIG, first)
    generate_performance(CONFIG, second)
    for filename in (
        "performance.wav",
        "score.json",
        "truth.json",
        "generation_manifest.json",
    ):
        assert file_sha256(first / filename) == file_sha256(second / filename)
    truth = read_json(first / "truth.json")
    assert truth["seed"] == 24681357
    assert len(truth["beats"]) == 64
    assert len(truth["notes"]) == truth["score_summary"]["rendered_events"]
    assert any(note["role"] == "ornament" for note in truth["notes"])
    assert any(note["instrument"] == "cello" for note in truth["notes"])
    assert (first / "stems" / "piano.wav").exists()


def test_analysis_evaluation_and_snapshot_consistency(tmp_path: Path) -> None:
    generated = tmp_path / "generated"
    generate_performance(CONFIG, generated)
    snapshot_dir = tmp_path / "snapshots"
    analysis_a = analyze_performance(
        generated / "score.json",
        generated / "performance.wav",
        tmp_path / "analysis_a",
        snapshot_dir,
        config_path=CONFIG,
        label="test-recording",
    )
    analysis_b = analyze_performance(
        generated / "score.json",
        generated / "performance.wav",
        tmp_path / "analysis_b",
        snapshot_dir,
        config_path=CONFIG,
        label="test-recording",
    )
    assert analysis_a["snapshot_id"] == analysis_b["snapshot_id"]
    assert file_sha256(tmp_path / "analysis_a/analysis.json") == file_sha256(
        tmp_path / "analysis_b/analysis.json"
    )

    snapshot = load_snapshot(
        snapshot_dir / f"{analysis_a['snapshot_id']}.json"
    )
    review = read_json(tmp_path / "analysis_a/export/review.json")
    assert snapshot["events"] == analysis_a["event_timeline"]
    assert review["events"] == analysis_a["event_timeline"]
    assert snapshot["beats"] == analysis_a["beat_tracking"]["beats"]
    assert len(analysis_a["detection"]["envelope"]["strength"]) == len(
        analysis_a["detection"]["envelope"]["threshold"]
    )
    with (tmp_path / "analysis_a/export/events.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        event_rows = list(csv.DictReader(handle))
    with (tmp_path / "analysis_a/export/beats.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        beat_rows = list(csv.DictReader(handle))
    with (tmp_path / "analysis_a/export/measures.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        measure_rows = list(csv.DictReader(handle))
    assert len(event_rows) == len(analysis_a["event_timeline"])
    assert len(beat_rows) == len(analysis_a["beat_tracking"]["beats"])
    assert len(measure_rows) == len(analysis_a["measure_mapping"]["measures"])

    evaluation = evaluate_analysis(
        generated / "truth.json",
        tmp_path / "analysis_a/analysis.json",
        tmp_path / "evaluation",
    )
    assert evaluation["passes_acceptance"]
    assert evaluation["overall"]["onset_recall"] >= 0.95
    assert evaluation["overall"]["onset_precision"] >= 0.90
    assert evaluation["overall"]["alignment_relation_error_count"] == 0
    assert evaluation["overall"]["measure_boundary_abs_error_ms"]["max"] <= 80.0
    assert len(evaluation["segments"]) == 4
    for segment in evaluation["segments"]:
        assert segment["truth_note_count"] > 0
        assert segment["missed_count"] == 0

    config = load_score_config(CONFIG)
    changed = resolve_analysis_params(config["analysis"])
    changed["detection"]["threshold_mad_multiplier"] = 1.35
    changed_analysis = analyze_performance(
        generated / "score.json",
        generated / "performance.wav",
        tmp_path / "analysis_changed",
        snapshot_dir,
        config_path=CONFIG,
        label="test-recording",
        analysis_params=changed,
    )
    assert changed_analysis["snapshot_id"] != analysis_a["snapshot_id"]
    assert (
        snapshot_dir / f"{analysis_a['snapshot_id']}.json"
    ).exists()
    assert (
        snapshot_dir / f"{changed_analysis['snapshot_id']}.json"
    ).exists()


def test_cli_verify(tmp_path: Path, capsys) -> None:
    from archive_aligner.cli import main

    exit_code = main(
        [
            "verify",
            "--config",
            str(CONFIG),
            "--out",
            str(tmp_path / "verification"),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    verification = json.loads(
        (tmp_path / "verification/verification.json").read_text(encoding="utf-8")
    )
    assert verification["passes"]
    assert verification["analysis_json_identical"]
    assert verification["same_snapshot_id"]
    assert verification["parameter_snapshot_isolated"]
    assert "generation_hashes" in verification
    assert captured.out

