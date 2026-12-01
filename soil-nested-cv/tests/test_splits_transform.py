from __future__ import annotations

import unittest

import numpy as np

from soil_ncv.splits import (
    fold_train_test,
    make_folds,
    outer_point_assignments,
    split_fingerprint,
)
from soil_ncv.transform import fit_fold_transform


class SplitsTransformTest(unittest.TestCase):
    def test_deterministic_balanced_folds(self) -> None:
        first = make_folds(20, 4, 99)
        second = make_folds(20, 4, 99)
        np.testing.assert_array_equal(first, second)
        counts = np.bincount(first, minlength=4)
        self.assertTrue(np.all(counts >= 4))
        self.assertEqual(sorted(np.unique(first).tolist()), [0, 1, 2, 3])

    def test_train_test_partition_and_fingerprint(self) -> None:
        fold_ids = make_folds(20, 4, 99)
        train, test = fold_train_test(fold_ids, 2)
        self.assertEqual(
            sorted(train.tolist() + test.tolist()), list(range(20))
        )
        fingerprint = split_fingerprint(1, "outer", 2, None, train, test)
        self.assertEqual(len(fingerprint), 64)

        assignments = outer_point_assignments(
            [f"P{i + 1:04d}" for i in range(20)], fold_ids
        )
        self.assertEqual(len(assignments), 20)
        self.assertNotIn(
            assignments[0]["held_out_fold"],
            assignments[0]["training_folds"],
        )

    def test_transform_is_fold_local(self) -> None:
        rng = np.random.default_rng(3)
        X = rng.normal(size=(30, 4))
        names = ["sand", "clay", "organic_matter", "ph"]
        transform = fit_fold_transform(X, names, max_selected=3)
        self.assertEqual(len(transform.selector.selected_names), 3)
        scaled = transform.transform_train(X)
        self.assertAlmostEqual(float(np.mean(scaled)), 0.0, places=8)
        self.assertAlmostEqual(float(np.var(scaled, ddof=0)), 1.0, places=6)

        other = rng.normal(size=(12, 4)) + 5.0
        transformed = transform.transform_validation(other)
        # Validation rows use training statistics and are not re-centered.
        self.assertTrue(np.all(np.abs(transformed) > 0.5))


if __name__ == "__main__":
    unittest.main()
