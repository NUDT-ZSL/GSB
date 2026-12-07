import unittest

from tomato_edit.align import load_alignment
from tomato_edit.io import read_json, read_png, write_json
from tomato_edit.pipeline import run_edit
from tomato_edit.verify import compare_runs

from ._util import assert_trees_identical, build_tiny, make_temp


class GeneratorAlignmentTest(unittest.TestCase):
    def test_generator_is_byte_identical_including_truth(self):
        work = make_temp(self)
        a = build_tiny(work, "slow", frames=8, width=128, height=96, anomaly_frames=(4,))
        b = build_tiny(work / "repeat", "slow", frames=8, width=128, height=96, anomaly_frames=(4,))
        assert_trees_identical(self, a, b)

    def test_truth_files_do_not_affect_pipeline(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=6, width=128, height=96, anomaly_frames=())
        first = run_edit(data, work / "run_a", overwrite=True)
        truth_path = data / "ground_truth" / "frame_0002.json"
        truth = read_json(truth_path)
        truth["synthetic_truth_mutation"] = "this must be invisible to editing"
        write_json(truth_path, truth)
        second = run_edit(data, work / "run_b", overwrite=True)
        report = compare_runs(first, second)
        self.assertTrue(report["identical"], report)
        alignment = load_alignment(data)
        self.assertEqual(
            alignment.dataset_sha256,
            read_json(first / "run_config.json")["dataset_sha256"],
        )

    def test_missing_mask_and_duplicate_timestamp_are_skipped(self):
        work = make_temp(self)
        data = build_tiny(
            work,
            "alignment_broken",
            frames=8,
            width=128,
            height=96,
            anomaly_frames=(),
            drop_masks=(3,),
            duplicate_timestamps=(5,),
        )
        run = run_edit(data, work / "run", overwrite=True)
        alignment = read_json(run / "alignment.json")
        frames = {f["frame_id"]: f for f in alignment["frames"]}
        self.assertFalse(frames["frame_0003"]["editable"])
        self.assertIn("missing_mask", frames["frame_0003"]["reasons"])
        self.assertFalse(frames["frame_0005"]["editable"])
        self.assertIn("duplicate_timestamp", frames["frame_0005"]["reasons"])
        self.assertFalse((run / "edited" / "frame_0003.png").exists())
        self.assertFalse((run / "edited" / "frame_0005.png").exists())
        ledger = read_json(run / "ledger.json")
        self.assertEqual(ledger["run"]["skipped_frames"], 2)
        self.assertEqual(ledger["run"]["editable_frames"], 6)

    def test_split_crops_and_background_are_written(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=4, width=128, height=96, anomaly_frames=())
        run = run_edit(data, work / "run", overwrite=True)
        for frame_id in ("frame_0001", "frame_0004"):
            self.assertTrue((run / "aligned" / "fruit" / f"{frame_id}.png").is_file())
            self.assertTrue((run / "aligned" / "fruit_mask" / f"{frame_id}.png").is_file())
            bg = read_png(run / "aligned" / "background" / f"{frame_id}.png")
            mask = read_png(data / "masks" / f"{frame_id}.png") > 0
            self.assertTrue((bg[mask] == 0).all())


if __name__ == "__main__":
    unittest.main()
