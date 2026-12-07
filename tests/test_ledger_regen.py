import unittest

from tomato_edit.io import read_json
from tomato_edit.ledger import (
    inspect_frame,
    read_drift_frames,
    read_frame_record,
    read_step_log,
    regenerate_range,
)
from tomato_edit.pipeline import run_edit
from tomato_edit.verify import compare_runs

from ._util import build_tiny, make_temp


class LedgerRegenTest(unittest.TestCase):
    def test_frame_readback_and_step_log(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=10, width=160, height=120, anomaly_frames=(5,))
        run = run_edit(data, work / "run", overwrite=True)
        by_number = inspect_frame(run, 5)
        by_id = inspect_frame(run, "frame_0005")
        self.assertEqual(by_number["frame_id"], by_id["frame_id"])
        self.assertIn("boundary_displacement_px", by_number["drift"]["basis"])
        self.assertGreaterEqual(len(by_number["drift"]["boundary_coords"]), 1)
        self.assertEqual(
            len(by_number["step_log"]["step_log"]),
            by_number["step_log"]["steps"],
        )
        record = read_frame_record(run, 5)
        self.assertEqual(record["generation"]["log_ref"], "logs/frame_0005.json")
        self.assertEqual(read_step_log(run, 5)["steps"], record["generation"]["steps"])
        self.assertTrue(read_drift_frames(run))

    def test_regen_range_matches_original_and_only_writes_range(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=12, width=160, height=120, anomaly_frames=(6,))
        run = run_edit(data, work / "run", overwrite=True)
        result = regenerate_range(run, 4, 7, data_dir=data)
        self.assertTrue(result["all_match_original"])
        ids = {item["frame_id"] for item in result["frames"]}
        self.assertEqual(ids, {"frame_0004", "frame_0005", "frame_0006", "frame_0007"})
        self.assertTrue(
            all(
                item["matches_original_step_log"]
                for item in result["frames"]
                if item["status"] == "edited"
            )
        )
        range_dir = run / "regenerated" / "range_0004_0007"
        self.assertTrue((range_dir / "edited" / "frame_0004.png").is_file())
        self.assertFalse((range_dir / "edited" / "frame_0003.png").exists())
        self.assertFalse((range_dir / "edited" / "frame_0008.png").exists())

    def test_two_runs_are_byte_identical(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=10, width=160, height=120, anomaly_frames=(5,))
        first = run_edit(data, work / "run_a", overwrite=True)
        second = run_edit(data, work / "run_b", overwrite=True)
        report = compare_runs(first, second)
        self.assertTrue(report["identical"], report)
        ledger_a = read_json(first / "ledger.json")
        ledger_b = read_json(second / "ledger.json")
        self.assertEqual(ledger_a["summary"], ledger_b["summary"])
        for frame in ledger_a["frames"]:
            if frame["editable"]:
                self.assertEqual(frame["hashes"], ledger_b["frames"][frame["frame_number"] - 1]["hashes"])


if __name__ == "__main__":
    unittest.main()
