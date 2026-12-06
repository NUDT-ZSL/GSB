"""端到端集成测试：生成 -> 重建 -> 验收 -> 持久化 -> 重载 -> 跨批次比较。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bee_bwe.acceptance import evaluate_run
from bee_bwe.batch import compare_batches, load_batch
from bee_bwe.gen import DEFAULT_SEED, generate_dataset
from bee_bwe.pcm import read_wav_header, sha256_file
from bee_bwe.pipeline import run_pipeline


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    data_root = tmp_path_factory.mktemp("bee_data")
    batch_root = tmp_path_factory.mktemp("bee_batches")
    dataset = generate_dataset(data_root, seed=DEFAULT_SEED)
    run = run_pipeline(dataset.manifest_path, "b01", batch_root=batch_root)
    report = evaluate_run(run)
    return {
        "manifest": dataset.manifest_path,
        "batch_root": batch_root,
        "run": run,
        "report": report,
        "batch_dir": run.batch_dir,
    }


def test_acceptance_metrics_on_known_truth(workspace: dict[str, Path]) -> None:
    report = workspace["report"]
    assert report["passed"] is True, json.dumps(report["checks"], ensure_ascii=False)
    swarm = report["swarm_pulse"]
    assert swarm["precision"] >= 0.85
    assert swarm["recall"] >= 0.70
    # 12 次振翅脉冲在 8s 固定种子样本中都应形成被标记的帧簇
    assert len(swarm["truth_pulse_frame_indices"]) >= 30
    stable = report["per_recording"]["stable_hum"]
    assert stable["low_confidence_frame_indices"] == []
    assert stable["reference"]["reference_band_absent_count"] == 159


def test_batch_artifacts_persisted(workspace: dict[str, Path]) -> None:
    batch_dir: Path = workspace["batch_dir"]
    for rec in ("stable_hum", "nest_building", "swarm_pulse"):
        rec_dir = batch_dir / "recordings" / rec
        for name in (
            "frame_plan.csv",
            "bands.json",
            "frame_accounts.csv",
            "confidence.csv",
            "harmonic_peaks.csv",
            "frame_mapping.csv",
            "high_lines.csv",
            "reference_report.csv",
            "reference_report.json",
            "account_anomalies.json",
            "evidence.npz",
            "recon_wb16k_i16_mono.wav",
        ):
            assert (rec_dir / name).exists(), f"缺少产物 {rec}/{name}"
    assert (batch_dir / "batch_summary.json").exists()
    assert (batch_dir / "manifest.snapshot.json").exists()
    assert (batch_dir / "acceptance_report.json").exists()


def test_reload_restores_accounts_and_confidence(workspace: dict[str, Path]) -> None:
    batch = load_batch(workspace["batch_dir"])
    assert batch.batch_id == "b01"
    run = workspace["run"]
    for rec_run in run.runs:
        art = batch.recording(rec_run.recording_id)
        assert len(art.ledger_rows) == len(rec_run.ledger.rows) == 159
        np.testing.assert_allclose(
            art.npz_arrays["confidence"],
            [row["confidence"] for row in rec_run.ledger.rows],
            rtol=0.0,
            atol=1e-15,
        )
        np.testing.assert_allclose(
            art.npz_arrays["high_gain_ratio"], rec_run.result.high_gain_ratio, atol=1e-15
        )
        ref_rows = art.reference_rows
        assert len(ref_rows) == 159
        assert all(row["classification_criterion_source"] for row in ref_rows
                   if row["is_error_frame"] == "True")


def test_repeat_run_audio_and_evidence_identical(workspace: dict[str, Path]) -> None:
    root: Path = workspace["batch_root"]
    manifest: Path = workspace["manifest"]
    run_again = run_pipeline(manifest, "b01_repeat", batch_root=root)
    first = load_batch(root / "b01")
    second = load_batch(root / "b01_repeat")
    for rec_id in ("stable_hum", "nest_building", "swarm_pulse"):
        a = first.recording(rec_id).npz_arrays
        b = second.recording(rec_id).npz_arrays
        for key in ("confidence", "high_gain_ratio", "low_conservation_dev_rel",
                    "env_high_curves", "recon_spectra", "frame_waveforms_wb"):
            np.testing.assert_array_equal(a[key], b[key], err_msg=f"{rec_id}.{key} 重跑不一致")
        wav_a = root / "b01" / "recordings" / rec_id / "recon_wb16k_i16_mono.wav"
        wav_b = root / "b01_repeat" / "recordings" / rec_id / "recon_wb16k_i16_mono.wav"
        assert sha256_file(wav_a) == sha256_file(wav_b)
    assert run_again.runs[0].result.length_audit["length_consistent"]


def test_cross_batch_compare_detects_parameter_change(workspace: dict[str, Path]) -> None:
    root: Path = workspace["batch_root"]
    manifest: Path = workspace["manifest"]
    run_pipeline(
        manifest,
        "b02_narrow_high",
        batch_root=root,
        overrides=["bands.high.hi_hz=6800"],
    )
    comparison = compare_batches(root, "b01", "b02_narrow_high", "swarm_pulse")
    assert comparison["aligned_frame_count"] == 159
    assert comparison["mean_sd_between_recons_db"] > 0.05
    assert Path(comparison["csv_path"]).exists()
    assert Path(comparison["json_path"]).exists()


def test_account_anomaly_records_narrowband_features(workspace: dict[str, Path]) -> None:
    root: Path = workspace["batch_root"]
    manifest: Path = workspace["manifest"]
    run_pipeline(
        manifest,
        "b_anomaly",
        batch_root=root,
        overrides=["energy_budget.low_conservation_max_rel=1e-6"],
    )
    batch = load_batch(root / "b_anomaly")
    swarm = batch.recording("swarm_pulse")
    assert len(swarm.anomaly_features) > 0
    feature = swarm.anomaly_features[0]
    for key in ("frame_index", "f0_hz", "low_band_mean_square", "peak_count",
                "spectral_centroid_hz", "top_peak_freq_hz", "conservation_dev_rel",
                "budget_max_rel"):
        assert key in feature


def test_recon_wav_length_matches_grid(workspace: dict[str, Path]) -> None:
    batch_dir: Path = workspace["batch_dir"]
    wav = batch_dir / "recordings" / "swarm_pulse" / "recon_wb16k_i16_mono.wav"
    header = read_wav_header(wav)
    assert header.sample_rate == 16000
    assert header.sample_width_bits == 16
    assert header.frame_count == 128000


def test_reference_cause_lists_are_distinguishable(workspace: dict[str, Path]) -> None:
    run = workspace["run"]
    by_id = {r.recording_id: r.reference.summary for r in run.runs}
    swarm = by_id["swarm_pulse"]
    assert swarm["reference_band_absent_count"] >= 100
    assert swarm["recon_strategy_failure_count"] >= 10
    assert swarm["reference_band_missing_count"] >= 1
    assert set(swarm["reference_band_missing_frames"]).isdisjoint(
        set(swarm["recon_strategy_failure_frames"])
    )
    assert by_id["stable_hum"]["reference_band_absent_count"] == 159
