"""Unit tests for the blocked kernels, reduction and status-code contract."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from buoy_corr.accumulate import block_reduce_covariance  # noqa: E402
from buoy_corr.block_cholesky import CholeskyFailure, blocked_cholesky  # noqa: E402
from buoy_corr.block_inverse import blocked_symmetric_inverse  # noqa: E402
from buoy_corr.codes import Code, symbol_of  # noqa: E402
from buoy_corr.config import PipelineConfig  # noqa: E402
from buoy_corr.diagnostics import assess_condition  # noqa: E402
from buoy_corr.reference import serial_reference_correlation  # noqa: E402


@pytest.mark.parametrize("block_size", [1, 2, 3])
@pytest.mark.parametrize("n", [3, 4, 6])
def test_blocked_cholesky_matches_lapack(block_size, n):
    rng = np.random.default_rng(7)
    raw = rng.normal(size=(n, n)) * rng.uniform(0.2, 5.0, size=(n, 1))
    matrix = raw @ raw.T + np.eye(n) * 0.5
    config = PipelineConfig(block_size=block_size)
    result = blocked_cholesky(matrix, config, window_id="ut")
    reference_l = np.linalg.cholesky(matrix)
    assert np.max(np.abs(result.lower - reference_l)) < 1e-12
    assert len(result.block_logs) == (n + block_size - 1) // block_size
    for block in result.block_logs:
        assert len(block["diagonal_pivot_sqrt"]) == block["block_width"]


@pytest.mark.parametrize("block_size", [1, 2, 3])
def test_blocked_inverse_matches_numpy(block_size):
    rng = np.random.default_rng(11)
    n = 5
    matrix = rng.normal(size=(n, n))
    matrix = matrix @ matrix.T + np.eye(n)
    config = PipelineConfig(block_size=block_size)
    chol = blocked_cholesky(matrix, config)
    inv = blocked_symmetric_inverse(matrix, chol.lower, config)
    assert inv.identity_residual < 1e-10
    assert np.max(np.abs(inv.inverse - np.linalg.inv(matrix))) < 1e-10
    assert np.max(np.abs(inv.inverse - inv.inverse.T)) < 1e-14


def test_block_reduction_matches_serial_numpy():
    rng = np.random.default_rng(23)
    x = rng.normal(size=(40, 5)) * np.array([1.0, 5.0, 0.2, 3.0, 0.7])
    config = PipelineConfig(sample_reduce_block_rows=7)
    result = block_reduce_covariance(x, config, "ut-reduce")
    cov_ref, corr_ref = serial_reference_correlation(x)
    assert np.max(np.abs(result.covariance - cov_ref)) < 1e-12
    assert np.max(np.abs(result.correlation - corr_ref)) < 1e-12
    assert result.ledger["block_count"] == 6  # rows 40 / block 7 -> 6 blocks
    for block in result.ledger["blocks"]:
        assert block["input_row_range"][1] - block["input_row_range"][0] == block["n_rows"]
        assert np.shape(block["in_block_accumulated_value"]) == (5, 5)
    assert result.ledger["covariance_rescale_factor"] == pytest.approx(1 / 39)


def test_exact_linear_window_fails_cholesky_and_is_ill():
    rng = np.random.default_rng(31)
    x = rng.normal(size=(60, 4))
    x[:, 1] = 2.5 * x[:, 0] + 7.0
    result = block_reduce_covariance(x, PipelineConfig(block_size=2), "ut-linear")
    with pytest.raises(CholeskyFailure) as excinfo:
        blocked_cholesky(result.covariance, PipelineConfig(block_size=2))
    assert excinfo.value.code in (3001, 3002)
    diag = assess_condition(
        result.covariance, PipelineConfig(), cholesky_failed=True,
        cholesky_failure_code=excinfo.value.code,
    )
    assert diag["ill_conditioned"]
    assert abs(result.correlation[0, 1] - 1.0) < 1e-10


def test_weak_correlation_window_is_not_ill():
    rng = np.random.default_rng(41)
    common = rng.normal(size=240)
    independent = rng.normal(size=240)
    x = rng.normal(size=(240, 4))
    x[:, 0] = common
    x[:, 1] = 0.2 * common + np.sqrt(1 - 0.2 ** 2) * independent
    result = block_reduce_covariance(x, PipelineConfig(), "ut-weak")
    diag = assess_condition(result.covariance, PipelineConfig())
    assert not diag["ill_conditioned"]
    assert abs(result.correlation[0, 1] - 0.2) < 0.12


def test_threshold_boundary_classification():
    config = PipelineConfig(ill_condition_log10_threshold=8.0)
    healthy = np.diag([1.0, 1.0, 1e-4, 1e-6])   # kappa ~ 1e6
    severe = np.diag([1.0, 1.0, 1e-7, 1e-9])    # kappa ~ 1e9
    assert not assess_condition(healthy, config)["ill_conditioned"]
    assert assess_condition(severe, config)["ill_conditioned"]


def test_status_code_contract():
    for member in Code:
        assert member.name.startswith("E_")
        assert isinstance(int(member), int)
        assert symbol_of(int(member)) == member.name
    assert int(Code.E_OK) == 0
    assert int(Code.E_ILL_CONDITIONED) == 5001
    assert int(Code.E_PATH_DEGRADED_REGULARIZED) == 5002


def test_config_validation():
    with pytest.raises(Exception):
        PipelineConfig(window_minutes=0).validate()
    with pytest.raises(Exception):
        PipelineConfig(step_minutes=99, window_minutes=30).validate()
    config = PipelineConfig(regularization_relative_strength=1e-6)
    covariance = np.diag([4.0, 1.0])
    lam = config.regularization_lambda(covariance)
    assert lam == pytest.approx(1e-6 * 2.5)
