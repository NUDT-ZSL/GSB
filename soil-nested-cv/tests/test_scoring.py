from __future__ import annotations

import unittest

import numpy as np

from soil_ncv.scoring import score_combination


class ScoringTest(unittest.TestCase):
    def test_k_larger_than_training_is_penalized(self) -> None:
        rng = np.random.default_rng(0)
        X_train = rng.normal(size=(4, 2))
        X_validation = rng.normal(size=(8, 2))
        result = score_combination(
            X_train, X_validation, k=5, penalty_score=-1.0, random_state=1
        )
        self.assertTrue(result.penalized)
        self.assertEqual(result.reasons, ("k_too_large_train",))
        self.assertEqual(result.score, -1.0)

    def test_k_larger_than_validation_is_penalized(self) -> None:
        rng = np.random.default_rng(1)
        X_train = rng.normal(size=(12, 2))
        X_validation = rng.normal(size=(3, 2))
        result = score_combination(
            X_train, X_validation, k=4, penalty_score=-1.0, random_state=2
        )
        self.assertTrue(result.penalized)
        self.assertIn("k_too_large", result.reasons)

    def test_singleton_and_empty_clusters_are_flagged(self) -> None:
        rng = np.random.default_rng(2)
        X_train = rng.normal(size=(20, 2))
        # One distant row plus a tight trio gives a singleton cluster at k=3.
        X_validation = np.vstack(
            [
                np.zeros((3, 2)),
                np.array([[20.0, 20.0]]),
            ]
        )
        result = score_combination(
            X_train, X_validation, k=3, penalty_score=-1.0, random_state=3
        )
        self.assertTrue(result.penalized)
        self.assertIn("singleton_cluster", result.reasons)

    def test_valid_combination_returns_silhouette_range(self) -> None:
        rng = np.random.default_rng(4)
        X_train = np.vstack(
            [
                rng.normal(loc=0.0, scale=0.2, size=(20, 2)),
                rng.normal(loc=5.0, scale=0.2, size=(20, 2)),
            ]
        )
        X_validation = np.vstack(
            [
                rng.normal(loc=0.0, scale=0.2, size=(10, 2)),
                rng.normal(loc=5.0, scale=0.2, size=(10, 2)),
            ]
        )
        result = score_combination(
            X_train, X_validation, k=2, penalty_score=-1.0, random_state=4
        )
        self.assertFalse(result.penalized)
        self.assertEqual(result.reasons, ())
        self.assertGreater(result.score, 0.5)
        self.assertLessEqual(result.score, 1.0)


if __name__ == "__main__":
    unittest.main()
