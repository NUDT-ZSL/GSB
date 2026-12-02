"""Acceptance and regression tests for the robotblur kernel.

Run from the repository root:
    python3 -m pytest tests -v
    ./run.sh test
"""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from robotblur.config import RunConfig  # noqa: E402
from robotblur.inject import CASES, run_case, run_suite  # noqa: E402
from robotblur.pipeline import run_incremental_demo, run_pipeline  # noqa: E402
from robotblur.generator import generate_bundle  # noqa: E402
from robotblur.schema import load_bundle  # noqa: E402
from robotblur.verify import verify_run  # noqa: E402

MASTER_SEED = 20261203


@pytest.fixture(scope="module")
def sample_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("samples") / "bundle"
    generate_bundle(directory, seed=MASTER_SEED)
    return directory


@pytest.fixture(scope="module")
def run_dir(sample_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("run") / "run1"
    run_pipeline(sample_dir, out, RunConfig(), mode="full",
                 build_diagnostics_views=True, log=lambda _m: None)
    return out


def _png_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


# ---------------------------------------------------------------------------
# Requirement 1: deterministic generator + analytic truth
# ---------------------------------------------------------------------------

def test_generator_is_deterministic_bytes(tmp_path: Path) -> None:
    first = tmp_path / "a"
    second = tmp_path / "b"
    kwargs = dict(seed=777, truth_subsamples=6)
    manifest_a = generate_bundle(first, **kwargs)
    manifest_b = generate_bundle(second, **kwargs)
    assert manifest_a["artifact_sha256"] == manifest_b["artifact_sha256"]
    for name in ["color.npy", "depth.npy", "truth_blur.npy", "flow_expected.npy",
                 "baseline.json", "manifest.json"]:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def test_bundle_contract_and_baseline(sample_dir: Path) -> None:
    bundle = load_bundle(sample_dir)
    assert bundle.n_frames == 8
    assert (bundle.width, bundle.height) == (320, 240)
    assert bundle.color.dtype == np.uint8 and bundle.color.shape == (8, 240, 320, 3)
    assert bundle.depth.dtype == np.float32 and np.isfinite(bundle.depth).all()
    assert bundle.normals.shape == (8, 240, 320, 3)
    norms = np.linalg.norm(bundle.normals, axis=-1)
    assert np.allclose(norms, 1.0, atol=1e-5)
    assert (bundle.omega > 0).all() and np.isfinite(bundle.omega).all()
    assert bundle.baseline["frame_order"] == list(range(8))
    assert bundle.truth.shape == bundle.color.shape
    assert (bundle.truth >= 0).all() and (bundle.truth <= 255).all()


# ---------------------------------------------------------------------------
# Requirement 2: depth-reprojection motion vectors vs analytic expectation
# ---------------------------------------------------------------------------

def test_motion_vectors_match_analytic(run_dir: Path) -> None:
    report = json.loads((run_dir / "motion_report.json").read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["length_max_abs_diff_px"] <= 0.05
    assert report["confidence_mean_dynamic"] >= 0.99
    mv = np.load(run_dir / "motion_vectors.npy")
    conf = np.load(run_dir / "motion_confidence.npy")
    assert mv.shape == (8, 240, 320, 2)
    assert conf.shape == (8, 240, 320)
    assert ((conf >= 0.0) & (conf <= 1.0)).all()


# ---------------------------------------------------------------------------
# Requirements 3-5: adaptive sampling, blur accuracy, static exactness
# ---------------------------------------------------------------------------

def test_adaptive_counts_distribution(run_dir: Path, sample_dir: Path) -> None:
    counts = np.load(run_dir / "sampling_counts.npy")
    bundle = load_bundle(sample_dir)
    assert counts.min() >= 1 and counts.max() <= 64
    dist = json.loads((run_dir / "sampling_distribution.json").read_text())
    assert dist["single_sample_pixels"] > 500_000
    fast = bundle.path_expected >= 5.0
    assert (counts[fast] >= 2).all()
    paths = np.load(run_dir / "path_length.npy")
    under = paths / np.maximum(counts, 1) > 1.0 + 1e-9
    assert not (under & fast).any()


def test_blur_matches_analytic_truth_fast_region(run_dir: Path, sample_dir: Path) -> None:
    bundle = load_bundle(sample_dir)
    blur = np.load(run_dir / "blur.npy")
    fast = bundle.path_expected >= 5.0
    mae = np.abs(blur.astype(np.int16) - bundle.truth.astype(np.int16))[fast].mean()
    assert mae <= 6.0  # /255, matches the documented acceptance tolerance
    overall = np.abs(blur.astype(np.int16) - bundle.truth.astype(np.int16)).mean()
    assert overall < 1.0


def test_static_slow_pixels_byte_identical(run_dir: Path) -> None:
    blur = np.load(run_dir / "blur.npy")
    color = np.load(run_dir / "color.npy")
    counts = np.load(run_dir / "sampling_counts.npy")
    single = counts == 1
    assert single.sum() > 500_000
    assert np.array_equal(blur[single], color[single])
    assert np.abs(blur[single].astype(int) - color[single].astype(int)).max() == 0


def test_energy_normalization_no_luma_drift(run_dir: Path, sample_dir: Path) -> None:
    bundle = load_bundle(sample_dir)
    blur = np.load(run_dir / "blur.npy").astype(np.float64)
    truth = bundle.truth.astype(np.float64)
    luma = lambda img: 0.299 * img[..., 0] + 0.587 * img[..., 1] + 0.114 * img[..., 2]
    for f in range(8):
        assert abs(luma(blur[f]).mean() - luma(truth[f]).mean()) < 1.0  # /255
    accum = np.load(run_dir / "accum_color.npy")
    weight = np.load(run_dir / "weight_sum.npy")
    assert np.isfinite(accum).all() and np.isfinite(weight).all()
    assert (weight > 0).all()


# ---------------------------------------------------------------------------
# Requirement 7: diagnostic views
# ---------------------------------------------------------------------------

def test_diagnostic_views_exist_and_valid(run_dir: Path) -> None:
    diag = run_dir / "diagnostics"
    for name in ["blur_diagnostics.png", "sampling_distribution.png",
                 "motion_vectors.png", "motion_confidence.png",
                 "sample_count_histogram.png"]:
        path = diag / name
        assert path.is_file() and path.stat().st_size > 1000
        width, height = _png_dimensions(path)
        assert width > 320 and height > 240
    report = json.loads((run_dir / "diagnostic_report.json").read_text())
    assert report["totals"]["under_sampled_pixels"] == 0
    assert report["all_fast_pixels_meet_step"] is True
    for f in report["frames"]:
        assert {"frame", "fast_pixels", "under_sampled_pixels",
                "drift_or_error_pixels", "blur_mae_fast_255"} <= set(f)


# ---------------------------------------------------------------------------
# Requirement 6: persistence + incremental recompute consistency
# ---------------------------------------------------------------------------

def test_incremental_recompute_matches_full(tmp_path: Path, sample_dir: Path) -> None:
    doc = run_incremental_demo(sample_dir, tmp_path / "incr")
    assert doc["passed"] is True
    for scenario in doc["scenarios"]:
        comp = scenario["comparison"]
        assert comp["pixel_identical"] is True
        for key in ["blur", "sampling_counts", "plan_signature", "accum_color",
                    "weight_sum", "motion_vectors"]:
            assert comp["arrays"][key]["identical"] is True, (scenario["scenario"], key)
        assert 0 < scenario["recomputed_pixels"] < 8 * 240 * 320
        assert scenario["reused_pixels"] > 0
        assert scenario["passed"] is True
    report_path = tmp_path / "incr" / "incremental_consistency.json"
    assert report_path.is_file()


def test_run_auto_incremental_on_config_change(sample_dir: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    run_pipeline(sample_dir, store, RunConfig(exposure=0.09, max_samples=64),
                mode="full", build_diagnostics_views=False, log=lambda _m: None)
    inc = run_pipeline(sample_dir, store,
                       RunConfig(exposure=0.11, max_samples=64),
                       mode="auto", build_diagnostics_views=False,
                       log=lambda _m: None)
    assert inc["incremental"] is not None
    assert "exposure" in inc["incremental"]["changed_config_fields"]
    full_b = tmp_path / "full_b"
    run_pipeline(sample_dir, full_b, RunConfig(exposure=0.11, max_samples=64),
                 mode="full", build_diagnostics_views=False, log=lambda _m: None)
    for name in ["blur.npy", "sampling_counts.npy", "accum_color.npy",
                 "weight_sum.npy"]:
        a = np.load(store / name)
        b = np.load(full_b / name)
        assert np.array_equal(a, b), name


# ---------------------------------------------------------------------------
# Acceptance orchestration + error injection
# ---------------------------------------------------------------------------

def test_verify_acceptance_passes(sample_dir: Path, run_dir: Path,
                                 tmp_path: Path) -> None:
    doc = verify_run(
        sample_dir, run_dir,
        incremental_work_dir=tmp_path / "verify_incr",
        injection_work_dir=tmp_path / "verify_inj")
    assert doc["passed"] is True, json.dumps(doc["checks"], ensure_ascii=False)
    assert (run_dir / "acceptance.json").is_file()
    for name, check in doc["checks"].items():
        assert check["passed"] is True, name


@pytest.mark.parametrize("case,expected_code,expected_exit", [
    ("exposure", "E_EXPOSURE_RANGE", 10),
    ("angular", "E_ANGULAR_SPEED_INVALID", 11),
    ("missing_buffer", "E_BUFFER_MISSING", 12),
    ("baseline_order", "E_BASELINE_ORDER", 13),
])
def test_injection_cases_in_process(case: str, expected_code: str,
                                    expected_exit: int, sample_dir: Path,
                                    tmp_path: Path) -> None:
    result = run_case(case, samples_dir=sample_dir,
                      work_root=tmp_path / "inj" / case)
    assert result["matched"] is True
    assert result["observed_code"] == expected_code
    assert result["exit_code"] == expected_exit
    assert result["record"]["code"] == expected_code


def test_injection_suite_report(sample_dir: Path, tmp_path: Path) -> None:
    doc = run_suite(tmp_path / "suite", samples_dir=sample_dir)
    assert doc["passed"] is True
    assert {item["case"] for item in doc["cases"]} == set(CASES)
    assert (tmp_path / "suite" / "injection_report.json").is_file()


def test_cli_injection_subprocess_codes(sample_dir: Path, tmp_path: Path) -> None:
    for case, code, exit_code in [
        ("exposure", "E_EXPOSURE_RANGE", 10),
        ("missing_buffer", "E_BUFFER_MISSING", 12),
        ("baseline_order", "E_BASELINE_ORDER", 13),
    ]:
        proc = subprocess.run(
            [sys.executable, "-m", "robotblur.cli", "inject", "--case", case,
             "--samples-dir", str(sample_dir), "--work-dir",
             str(tmp_path / "inj_work")],
            cwd=str(ROOT), capture_output=True, text=True)
        assert proc.returncode == exit_code, (case, proc.returncode, proc.stdout, proc.stderr)
        record = json.loads(proc.stdout)
        assert record["code"] == code


def test_cli_bad_flag_emits_json_error(sample_dir: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "robotblur.cli", "run", "--samples-dir",
         str(sample_dir), "--out", str(sample_dir.parent / "pytest_tmp_run"),
         "--exposure", "0"],
        cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 10
    assert json.loads(proc.stdout)["code"] == "E_EXPOSURE_RANGE"


def test_cli_validate_ok(sample_dir: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "robotblur.cli", "validate", "--samples-dir",
         str(sample_dir), "--json"],
        cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["valid"] is True and summary["n_frames"] == 8


def test_side_camera_view_full_chain(tmp_path: Path) -> None:
    samples = tmp_path / "side_samples"
    generate_bundle(samples, view="side", truth_subsamples=12)
    out = tmp_path / "side_run"
    report = run_pipeline(samples, out, RunConfig(), mode="full",
                          build_diagnostics_views=False, log=lambda _m: None)
    assert report["motion"]["passed"] is True
    assert report["motion"]["length_max_abs_diff_px"] <= 0.05
    bundle = load_bundle(samples)
    blur = np.load(out / "blur.npy")
    fast = bundle.path_expected >= 5.0
    mae = np.abs(blur.astype(np.int16) - bundle.truth.astype(np.int16))[fast].mean()
    assert mae <= 12.0
