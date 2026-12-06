from __future__ import annotations

import unittest

import numpy as np

from pottery_nmf.errors import RankDimensionError
from pottery_nmf.nmf import NMFConfig, solve_nmf


def _independent_updates(
    matrix: np.ndarray,
    coefficients: np.ndarray,
    basis: np.ndarray,
    iterations: int,
    floor: float,
    tolerance: float,
) -> list[tuple[float, float]]:
    x = matrix
    w = coefficients.copy()
    h = basis.copy()
    errors: list[tuple[float, float]] = []

    def error() -> tuple[float, float]:
        residual = x - w @ h
        absolute = float(np.linalg.norm(residual, ord="fro"))
        relative = absolute / max(float(np.linalg.norm(x, ord="fro")), 1.0e-15)
        return absolute, relative

    errors.append(error())
    for _ in range(iterations):
        h = h * (w.T @ x) / np.maximum(w.T @ w @ h, floor)
        w = w * (x @ h.T) / np.maximum(w @ h @ h.T, floor)
        current = error()
        errors.append(current)
        if errors[-2][1] - current[1] <= tolerance * max(errors[-2][1], 1.0):
            break
    return errors


class NMFTests(unittest.TestCase):
    def test_error_curve_matches_independent_multiplicative_update(self) -> None:
        rng = np.random.default_rng(8)
        latent_w = rng.uniform(0.1, 1.0, size=(20, 2))
        latent_h = rng.uniform(0.1, 1.0, size=(2, 4))
        matrix = latent_w @ latent_h + rng.uniform(0.0, 0.03, size=(20, 4))
        config = NMFConfig(max_iter=120, tolerance=1.0e-8)
        result = solve_nmf(matrix, 2, config=config, feature_names=["a", "b", "c", "d"])
        expected = _independent_updates(
            matrix,
            result.initial_coefficients,
            result.initial_basis,
            iterations=config.max_iter,
            floor=config.denominator_floor,
            tolerance=config.tolerance,
        )
        self.assertLessEqual(len(result.iterations), len(expected))
        for row, independent in zip(result.iterations, expected):
            self.assertAlmostEqual(
                row["reconstruction_error"], independent[0], places=8
            )
            self.assertAlmostEqual(
                row["relative_reconstruction_error"], independent[1], places=10
            )
        self.assertLess(result.relative_error, result.iterations[0]["relative_reconstruction_error"])

    def test_rank_above_dimension_raises_business_error_code(self) -> None:
        matrix = np.ones((3, 4), dtype=float)
        with self.assertRaises(RankDimensionError) as context:
            solve_nmf(matrix, 5)
        self.assertEqual(context.exception.code, "RANK_EXCEEDS_DIMENSION")
        self.assertEqual(context.exception.details["maximum_rank"], 3)

    def test_all_zero_columns_are_removed_before_iteration(self) -> None:
        matrix = np.asarray(
            [
                [1.0, 0.0, 2.0],
                [3.0, 0.0, 4.0],
                [2.0, 0.0, 1.0],
            ]
        )
        result = solve_nmf(
            matrix,
            2,
            config=NMFConfig(max_iter=50),
            feature_names=["x", "zero", "y"],
        )
        self.assertEqual(result.dropped_feature_names, ["zero"])
        self.assertEqual(result.basis_full.shape, (2, 3))
        self.assertTrue(np.all(result.basis_full[:, 1] == 0.0))

    def test_nonfinite_factor_triggers_rollback_event(self) -> None:
        matrix = np.full((3, 3), 1.0e308)
        result = solve_nmf(
            matrix,
            2,
            config=NMFConfig(max_iter=5),
        )
        self.assertEqual(result.status, "protected_nonfinite_rollback")
        self.assertGreaterEqual(len(result.protection_events), 1)
        event = result.protection_events[0]
        self.assertEqual(event["rank"], 2)
        self.assertEqual(event["iteration"], 1)
        self.assertEqual(event["rolled_back_to_iteration"], 0)


if __name__ == "__main__":
    unittest.main()
