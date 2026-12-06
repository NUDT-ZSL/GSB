from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from acoustic_survey.classify import CategoryLadder, stabilize_category_sequence
from acoustic_survey.grid import assign_bar_interval
from acoustic_survey.loader import load_survey
from acoustic_survey.localize import gcc_phat_pair
from acoustic_survey.utils import REPO_ROOT, write_csv, write_wav


CONFIG = json.loads((REPO_ROOT / "config" / "survey_config.json").read_text(encoding="utf-8"))


def test_loader_reports_field_paths_and_cross_references(tmp_path: Path) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    sample_rate = 16000
    t = np.arange(sample_rate * 2) / sample_rate
    tone = 0.2 * np.sin(2 * np.pi * 440 * t)
    write_wav(audio_dir / "S01.wav", tone, sample_rate)
    write_wav(audio_dir / "S03.wav", tone, sample_rate)

    write_csv(
        tmp_path / "recordings.csv",
        [
            {"station_id": "S01", "audio_path": "audio/S01.wav", "sample_rate": 8000, "channels": 1, "duration_s": 2.0},
            {"station_id": "S03", "audio_path": "audio/S03.wav", "sample_rate": 16000, "channels": 1, "duration_s": 2.0},
        ],
    )
    write_csv(
        tmp_path / "stations.csv",
        [
            {"station_id": "S01", "x_m": 0.0, "y_m": 0.0},
            {"station_id": "S02", "x_m": 10.0, "y_m": 0.0},
        ],
    )
    write_csv(
        tmp_path / "sound_levels.csv",
        [
            {"station_id": "S01", "time_s": 0.1, "laeq_db": 55.0},
            {"station_id": "S01", "time_s": 0.2, "laeq_db": 56.0},
        ],
    )

    survey = load_survey(tmp_path, {"sample_rate": 16000})
    codes = {issue.code for issue in survey.issues}
    assert "SAMPLE_RATE_MISMATCH" in codes
    assert "STATION_NOT_IN_COORDINATES" in codes
    assert "RECORDING_NOT_IN_MANIFEST" in codes
    assert survey.recordings["S01"].sample_rate == 16000
    field_paths = " ".join(issue.field_path for issue in survey.issues)
    assert "recordings.csv#rows/2/sample_rate" in field_paths
    assert "stations.csv#station_id" in field_paths


def test_gcc_recovers_known_delay_sign() -> None:
    rng = np.random.default_rng(7)
    sample_rate = 16000
    reference = rng.standard_normal(8000)
    delay_samples = 123
    delayed = np.zeros_like(reference)
    delayed[delay_samples:] = reference[:-delay_samples]
    measurement = gcc_phat_pair(reference, delayed, sample_rate, max_lag_s=0.2)
    assert measurement["tdoa_b_minus_a_s"] == pytest.approx(delay_samples / sample_rate, abs=2.0 / sample_rate)


def test_ladder_hysteresis_accepts_sustained_step_and_rejects_spike() -> None:
    ladder = CategoryLadder.from_config(CONFIG)
    sustained = np.concatenate([np.full(12, 120.0), np.full(12, 360.0)])
    _, stable, _ = stabilize_category_sequence(sustained, ladder, CONFIG)
    assert stable[-1] == 1
    assert stable[0] == 0

    spike = np.full(30, 120.0)
    spike[15] = 1800.0
    _, stable_spike, _ = stabilize_category_sequence(spike, ladder, CONFIG)
    assert np.all(stable_spike == 0)


def test_bar_assignment_handles_equal_overlap_tie() -> None:
    assignment = assign_bar_interval(85.2, 87.6, 2.4)
    assert assignment["primary_bar"] == 35
    assert assignment["crossed_bar_numbers"] == [35, 36]
    assert sum(item["overlap_s"] for item in assignment["bar_overlaps"]) == pytest.approx(2.4, abs=1e-6)


def test_fixed_seed_generator_is_byte_reproducible(tmp_path: Path) -> None:
    from acoustic_survey.generator import generate_dataset

    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_dataset(CONFIG, first, seed=CONFIG["seed"])
    generate_dataset(CONFIG, second, seed=CONFIG["seed"])
    first_checks = json.loads((first / "checksums.json").read_text(encoding="utf-8"))["sha256"]
    second_checks = json.loads((second / "checksums.json").read_text(encoding="utf-8"))["sha256"]
    assert first_checks == second_checks
    assert (first / "truth" / "ground_truth.json").exists()
    assert (first / "audio" / "S06.wav").stat().st_size > 1_000_000
