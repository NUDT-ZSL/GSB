import tempfile
import unittest
from pathlib import Path

import numpy as np

from signmath.datasynth import SegmentConfig, generate_sample
from signmath.detection import detect_key_regions
from signmath.layout import full_relayout
from signmath.segments import aggregate_segments
from signmath.pipeline import run_pipeline
from signmath.snapshot import (
    config_version_hash,
    diff_versions,
    load_snapshot,
    save_snapshot,
)


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.sample = generate_sample()
        self.aggregates = aggregate_segments(
            self.sample, detect_key_regions(self.sample)
        )
        self.verdicts = full_relayout(
            self.sample, self.aggregates, self.sample.configs
        )
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_version_hash_changes_with_revision(self):
        baseline_hash = config_version_hash(
            self.sample.seed, self.sample.configs
        )
        revised = dict(self.sample.configs)
        revised[1] = SegmentConfig("小号", "远景机位")
        self.assertNotEqual(
            baseline_hash, config_version_hash(self.sample.seed, revised)
        )

    def test_save_and_load_roundtrip(self):
        target = self.root / "snap"
        stored = save_snapshot(
            target,
            self.sample,
            self.sample.configs,
            self.verdicts,
            evidence_paths={},
        )
        again = load_snapshot(target)
        self.assertIsNotNone(again)
        self.assertEqual(stored.version_hash, again.version_hash)

        loaded_frames = np.load(target / "frames.npy")
        self.assertTrue(np.array_equal(loaded_frames, self.sample.frames))
        segment = again.segment_dict(0)
        self.assertEqual(segment["index"], 0)
        self.assertIn("candidates", segment)

    def test_full_replacement_identifies_version_change(self):
        target = self.root / "snap"
        first = save_snapshot(
            target,
            self.sample,
            self.sample.configs,
            self.verdicts,
            evidence_paths={},
        )

        revised_configs = dict(self.sample.configs)
        revised_configs[2] = SegmentConfig("中号", "远景机位")
        revised_verdicts = full_relayout(
            self.sample, self.aggregates, revised_configs
        )
        second = save_snapshot(
            target,
            self.sample,
            revised_configs,
            revised_verdicts,
            evidence_paths={},
        )

        self.assertNotEqual(first.version_hash, second.version_hash)
        diff = diff_versions(
            load_snapshot(target), first.version_hash, self.sample.configs
        )
        self.assertTrue(diff["version_changed"])
        self.assertTrue(any("片段 2" in item for item in diff["changes"]))

    def test_pipeline_persists_and_detects_previous_version(self):
        out = self.root / "run"
        run_pipeline(output_root=out)
        revised = {1: SegmentConfig("中号", "远景机位")}
        artifacts = run_pipeline(
            output_root=out, revisions=revised, revised_index=1
        )
        self.assertTrue(artifacts.comparison.consistent)
        stored = load_snapshot(out / "snapshot")
        self.assertEqual(
            stored.manifest["segment_configs"]["1"]["view_name"], "远景机位"
        )


if __name__ == "__main__":
    unittest.main()
