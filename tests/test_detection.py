import unittest

from signmath.datasynth import generate_sample
from signmath.detection import detect_key_regions, verify_detections
from signmath.geometry import center_displacement


class DetectionTest(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample()
        self.detections = detect_key_regions(self.sample)

    def test_every_frame_has_bbox(self):
        self.assertEqual(len(self.detections), self.sample.frame_count)
        for detection in self.detections:
            self.assertFalse(detection.bbox.is_empty)

    def test_truth_iou_within_tolerance(self):
        report = verify_detections(self.detections, self.sample.rules)
        self.assertEqual(report["out_of_tolerance_frames"], [])
        self.assertGreaterEqual(
            report["min_iou"], self.sample.rules.iou_tolerance
        )

    def test_displacement_matches_center_motion(self):
        for index in range(1, len(self.detections)):
            expected = center_displacement(
                self.detections[index - 1].bbox, self.detections[index].bbox
            )
            self.assertAlmostEqual(
                self.detections[index].displacement, expected, places=6
            )
        self.assertEqual(self.detections[0].displacement, 0.0)


if __name__ == "__main__":
    unittest.main()
