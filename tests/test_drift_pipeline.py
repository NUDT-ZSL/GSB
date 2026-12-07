import unittest

from tomato_edit.io import read_json
from tomato_edit.pipeline import run_edit
from tomato_edit.verify import verify_run

from ._util import build_tiny, make_temp


class DriftPipelineTest(unittest.TestCase):
    def test_slow_and_fast_growth_use_different_thresholds_and_branches(self):
        work = make_temp(self)
        slow_data = build_tiny(
            work, "slow", width=224, height=160, anomaly_frames=None
        )
        fast_data = build_tiny(
            work, "fast", width=224, height=160, anomaly_frames=None
        )
        slow_run = run_edit(slow_data, work / "run_slow", overwrite=True)
        fast_run = run_edit(fast_data, work / "run_fast", overwrite=True)
        slow = read_json(slow_run / "ledger.json")
        fast = read_json(fast_run / "ledger.json")
        self.assertEqual(slow["run"]["growth"]["class"], "slow")
        self.assertEqual(fast["run"]["growth"]["class"], "fast")
        self.assertEqual(slow["run"]["growth"]["thresholds"]["name"], "slow")
        self.assertEqual(fast["run"]["growth"]["thresholds"]["name"], "fast")
        self.assertNotEqual(
            slow["run"]["growth"]["thresholds"]["boundary_displacement_px"],
            fast["run"]["growth"]["thresholds"]["boundary_displacement_px"],
        )
        self.assertTrue(slow["drift_frames"])
        self.assertTrue(fast["drift_frames"])
        for ledger in (slow, fast):
            reasons = {
                reason
                for item in ledger["drift_frames"]
                for reason in item["reasons"]
            }
            self.assertIn("boundary_displacement", reasons)
            self.assertIn("flow_inconsistency", reasons)
            self.assertIn("flicker", reasons)
            for item in ledger["drift_frames"]:
                self.assertTrue(item["boundary_coords"])
                self.assertTrue(item["flicker_coords"])
        self.assertEqual(
            {d["frame_id"] for d in slow["drift_frames"]},
            {"frame_0009", "frame_0010", "frame_0018", "frame_0019"},
        )
        self.assertEqual(
            {d["frame_id"] for d in fast["drift_frames"]},
            {"frame_0007", "frame_0008", "frame_0015", "frame_0016"},
        )
        for ledger in (slow, fast):
            for record in ledger["frames"]:
                if record["frame_id"] not in {
                    d["frame_id"] for d in ledger["drift_frames"]
                }:
                    self.assertFalse(record["drift"]["flagged"], record["frame_id"])
        self.assertTrue(verify_run(slow_run, slow_data)["pass"])
        self.assertTrue(verify_run(fast_run, fast_data)["pass"])

    def test_normal_dataset_has_no_drift(self):
        work = make_temp(self)
        data = build_tiny(
            work,
            "slow",
            frames=16,
            width=160,
            height=120,
            anomaly_frames=(),
        )
        run = run_edit(data, work / "run", overwrite=True)
        ledger = read_json(run / "ledger.json")
        self.assertEqual(ledger["drift_frames"], [])
        self.assertEqual(ledger["summary"]["mean_fidelity"], 0.0)


if __name__ == "__main__":
    unittest.main()
