import json
import tempfile
import unittest
from pathlib import Path

from signmath.config import bottom_anchored_rules
from signmath.pipeline import run_pipeline


class ReportConsistencyTest(unittest.TestCase):
    def test_segment_verdicts_match_frame_table(self):
        with tempfile.TemporaryDirectory() as temp:
            artifacts = run_pipeline(
                output_root=Path(temp) / "out",
                rules=bottom_anchored_rules(),
            )
            report = json.loads(
                artifacts.report_path.read_text(encoding="utf-8")
            )

            table = report["frame_occlusion_table"]
            for segment in report["segments"]:
                index = segment["index"]
                segment_rows = [
                    row for row in table if row["segment_index"] == index
                ]
                occluded = [row for row in segment_rows if row["occludes"]]

                if segment["verdict"]["overlap_ratio"] > 0:
                    self.assertTrue(occluded)
                    self.assertEqual(
                        len(occluded), len(segment["failing_frames"])
                    )
                    report_frames = {
                        item["frame_index"] for item in segment["failing_frames"]
                    }
                    table_frames = {row["frame_index"] for row in occluded}
                    self.assertEqual(report_frames, table_frames)
                else:
                    self.assertFalse(occluded)
                    self.assertEqual(segment["failing_frames"], [])

            self.assertTrue(report["local_vs_full"]["consistent"])


if __name__ == "__main__":
    unittest.main()
