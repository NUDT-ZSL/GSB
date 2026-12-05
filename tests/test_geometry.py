import unittest

from signmath.geometry import (
    Rect,
    bbox_from_mask,
    center_displacement,
    intersection,
    intersection_area,
    iou,
    union_bbox,
)


class GeometryTest(unittest.TestCase):
    def test_intersection_and_iou(self):
        a = Rect(0, 0, 10, 10)
        b = Rect(5, 5, 10, 10)
        self.assertEqual(intersection(a, b), Rect(5, 5, 5, 5))
        self.assertEqual(intersection_area(a, b), 25)
        self.assertAlmostEqual(iou(a, b), 25 / 175)

    def test_disjoint_rects(self):
        a = Rect(0, 0, 4, 4)
        b = Rect(10, 10, 4, 4)
        self.assertTrue(intersection(a, b).is_empty)
        self.assertEqual(iou(a, b), 0.0)

    def test_union_bbox_and_displacement(self):
        union = union_bbox([Rect(1, 2, 3, 4), Rect(5, 6, 2, 2)])
        self.assertEqual(union, Rect(1, 2, 6, 6))
        self.assertAlmostEqual(
            center_displacement(Rect(0, 0, 2, 2), Rect(4, 0, 2, 2)), 4.0
        )

    def test_bbox_from_mask(self):
        import numpy as np

        mask = np.zeros((6, 6), dtype=bool)
        mask[1:3, 2:5] = True
        self.assertEqual(bbox_from_mask(mask), Rect(2, 1, 3, 2))
        self.assertTrue(bbox_from_mask(np.zeros((3, 3), dtype=bool)).is_empty)


if __name__ == "__main__":
    unittest.main()
