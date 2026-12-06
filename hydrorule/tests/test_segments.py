import unittest

from hydrorule.segments import (
    intersect,
    intersection_duration,
    jaccard,
    label_at,
    merge,
    min_gap,
    split_by_labels,
)


class SegmentTest(unittest.TestCase):
    def test_merge_and_intersect(self):
        self.assertEqual(merge([(0, 10), (5, 15), (20, 25)]),
                         [(0, 15), (20, 25)])
        self.assertEqual(intersect((0, 10), (8, 12)), (8, 10))
        self.assertIsNone(intersect((0, 10), (10, 12)))

    def test_jaccard_manual_case(self):
        left = [(0, 10), (20, 30)]
        right = [(5, 15), (20, 30)]
        self.assertEqual(intersection_duration(left, right), 5 + 10)
        union = 10 + 10 + 5
        self.assertAlmostEqual(jaccard(left, right), 15 / union)
        self.assertEqual(jaccard([], []), 0.0)

    def test_label_and_gap(self):
        periods = [("abnormal", 0, 10), ("normal", 10, 20)]
        self.assertEqual(label_at(0, periods), "abnormal")
        self.assertEqual(label_at(10, periods), "normal")
        self.assertIsNone(label_at(20, periods))
        self.assertEqual(min_gap([10, 2, 20]), 8)
        self.assertIsNone(min_gap([1]), None)

    def test_split_by_labels(self):
        parts = split_by_labels([(2, 12)],
                                [("abnormal", 0, 10), ("normal", 10, 20)])
        self.assertEqual(parts["abnormal"], [(2, 10)])
        self.assertEqual(parts["normal"], [(10, 12)])


if __name__ == "__main__":
    unittest.main()

