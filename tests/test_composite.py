import unittest

import numpy as np

from tomato_edit.align import load_alignment
from tomato_edit.editing import produce_edit
from tomato_edit.io import read_png
from tomato_edit.pipeline import run_edit
from tomato_edit.verify import verify_run

from ._util import build_tiny, make_temp


class CompositeTest(unittest.TestCase):
    def test_outside_pixels_are_bit_exact_and_boundary_is_continuous(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=6, width=160, height=120, anomaly_frames=(4,))
        alignment = load_alignment(data)
        entry = alignment.entries[2]
        frame = read_png(entry.frame_path)
        mask = read_png(entry.mask_path) > 0
        edited = produce_edit(
            frame,
            mask,
            entry.instruction_text,
            frame_id=entry.frame_id,
            frame_number=entry.frame_number,
            seed=123,
            band=4,
        )
        np.testing.assert_array_equal(
            edited.composite.image[~mask],
            frame[~mask],
        )
        stats = edited.composite.stats
        self.assertEqual(stats["outside_changed_pixels"], 0)
        self.assertEqual(stats["outside_change_rate"], 0.0)
        self.assertGreaterEqual(stats["boundary_gradient_continuity"], 0.90)
        self.assertGreater(stats["boundary_pixels"], 0)
        self.assertFalse(edited.appearance.object_full[~mask].any())

    def test_all_three_actions_change_inside_only(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=4, width=160, height=120, anomaly_frames=())
        alignment = load_alignment(data)
        entry = alignment.entries[1]
        frame = read_png(entry.frame_path)
        mask = read_png(entry.mask_path) > 0
        for action in ("highlight", "deocclude", "recolor"):
            edited = produce_edit(
                frame,
                mask,
                f"{action} 果实 成熟 红色 光泽 均匀",
                frame_id=entry.frame_id,
                frame_number=entry.frame_number,
                seed=321,
                band=4,
            )
            np.testing.assert_array_equal(edited.composite.image[~mask], frame[~mask])
            changed = np.any(edited.composite.image != frame, axis=2) & mask
            self.assertGreater(int(changed.sum()), 0, action)

    def test_boundary_matches_truth_and_verify_passes(self):
        work = make_temp(self)
        data = build_tiny(work, "slow", frames=6, width=224, height=160, anomaly_frames=())
        run = run_edit(data, work / "run", overwrite=True)
        report = verify_run(run, data)
        self.assertTrue(report["pass"], report["failures"])
        for frame in report["frames"]:
            if frame["status"] != "edited":
                continue
            self.assertTrue(frame["checks"]["outside_pixels_unchanged"])
            self.assertTrue(frame["checks"]["mask_sha_matches_truth"])
            self.assertTrue(frame["checks"]["boundary_matches_truth"])


if __name__ == "__main__":
    unittest.main()
