import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.errors import LogFormatError
from canopy_kernel.vectors import (
    RELATION_CONCURRENT,
    RELATION_EQUAL,
    RELATION_PREDECESSOR,
    RELATION_SUCCESSOR,
    compare_vectors,
    merge_vectors,
    normalize_version_vector,
)


class VersionVectorTests(unittest.TestCase):
    def test_strict_causal_successor(self):
        self.assertEqual(
            compare_vectors({"A": 2, "B": 1}, {"A": 1, "B": 1}),
            RELATION_SUCCESSOR,
        )

    def test_causal_predecessor(self):
        self.assertEqual(
            compare_vectors({"A": 1}, {"A": 2, "B": 1}),
            RELATION_PREDECESSOR,
        )

    def test_concurrent_when_each_has_independent_increment(self):
        self.assertEqual(compare_vectors({"A": 1}, {"B": 1}), RELATION_CONCURRENT)
        self.assertEqual(
            compare_vectors({"A": 2, "B": 0}, {"A": 1, "B": 1}),
            RELATION_CONCURRENT,
        )

    def test_equal_vectors(self):
        self.assertEqual(compare_vectors({"A": 1, "B": 2}, {"B": 2, "A": 1}), RELATION_EQUAL)

    def test_merge_is_commutative_max(self):
        left = {"A": 2, "B": 0}
        right = {"A": 1, "B": 3, "C": 1}
        self.assertEqual(merge_vectors(left, right), {"A": 2, "B": 3, "C": 1})
        self.assertEqual(merge_vectors(right, left), merge_vectors(left, right))

    def test_normalize_rejects_invalid_counter(self):
        with self.assertRaises(LogFormatError):
            normalize_version_vector({"A": -1}, error_type=LogFormatError)
        with self.assertRaises(LogFormatError):
            normalize_version_vector({"A": True}, error_type=LogFormatError)
        with self.assertRaises(LogFormatError):
            normalize_version_vector({"  ": 1}, error_type=LogFormatError)


if __name__ == "__main__":
    unittest.main()
