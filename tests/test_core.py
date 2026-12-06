"""核心模块单元测试：生成确定性、基线边缘截断、回并记录、峰计数、端到端裁定。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from radio_adjudicator.evaluate import match_segments_to_truth
from radio_adjudicator.features import angular_separation_deg, count_prominent_peaks
from radio_adjudicator.loading import load_batch, load_truth
from radio_adjudicator.paths import REPO_ROOT, load_json
from radio_adjudicator.pipeline import analyze_batch
from radio_adjudicator.segmentation import merge_runs
from radio_adjudicator.synthesize import generate_all, render_batch
from radio_adjudicator.baseline import compute_change_frames, sliding_median_baseline

CONFIG = REPO_ROOT / "config" / "generate_config.json"
ANA_CONFIG = REPO_ROOT / "config" / "analysis_config.json"
REFS = REPO_ROOT / "references" / "morphology_refs.json"


class TestSynthesis(unittest.TestCase):
    def setUp(self):
        self.gen_cfg = load_json(CONFIG)
        self.refs = load_json(REFS)
        self.b1_cfg = next(b for b in self.gen_cfg["batches"] if b["batch_id"] == "batch_night_001")

    def test_fixed_seed_deterministic(self):
        first = render_batch(self.b1_cfg, self.refs)
        second = render_batch(self.b1_cfg, self.refs)
        np.testing.assert_array_equal(first["intensity"], second["intensity"])
        self.assertEqual(first["intensity"].shape, (360, 160))

    def test_required_scenarios_present(self):
        batch = render_batch(self.b1_cfg, self.refs)
        scenarios = {e["scenario"] for e in batch["truth_events"]}
        for required in ("weak_astro_adjacent_strong_rfi", "short_scintillation", "pointing_deviation"):
            self.assertIn(required, scenarios)
        labels = {e["event_id"]: e["truth_label"] for e in batch["truth_events"]}
        self.assertEqual(labels["EVT-ADJ-ASTRO-01"], "astro")
        self.assertEqual(labels["EVT-ADJ-RFI-01"], "rfi")
        self.assertEqual(labels["EVT-POINT-DEV-01"], "rfi")

    def test_generate_all_writes_separate_truth(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = generate_all(CONFIG, output_root=Path(tmp))
            self.assertEqual(len(written), 2)
            batch_dir = Path(tmp) / "batch_night_001"
            self.assertTrue((batch_dir / "spectrum.npz").exists())
            self.assertTrue((batch_dir / "truth.json").exists())
            with np.load(batch_dir / "spectrum.npz") as npz:
                self.assertEqual(npz["intensity"].shape, (360, 160))


class TestBaselineAndSegmentation(unittest.TestCase):
    def test_sliding_median_edge_truncation(self):
        rng = np.random.default_rng(0)
        intensity = 100.0 + rng.normal(0, 0.7, size=(120, 32))
        baseline = sliding_median_baseline(intensity, 101)
        self.assertEqual(baseline.shape, intensity.shape)
        self.assertTrue(np.isfinite(baseline).all())
        self.assertAlmostEqual(float(np.median(baseline)), 100.0, delta=0.5)

    def test_quiet_batch_has_no_change_frames(self):
        rng = np.random.default_rng(1)
        intensity = 100.0 + rng.normal(0, 0.7, size=(200, 64))
        baseline = sliding_median_baseline(intensity, 51)
        changes = compute_change_frames(intensity, baseline, {"change_z_threshold": 6.0, "change_min_abs_delta": 4.0})
        self.assertEqual(changes["change_frame_indices"], [])

    def test_merge_runs_records_gap(self):
        merged, gaps = merge_runs([(0, 2), (4, 6), (9, 12)], max_gap=6)
        self.assertEqual(merged, [(0, 12)])
        self.assertEqual(len(gaps), 2)
        self.assertEqual(gaps[0]["gap_start_frame"], 3)
        self.assertEqual(gaps[0]["gap_end_frame"], 3)
        self.assertEqual(gaps[0]["gap_frames"], 1)
        self.assertEqual(gaps[1]["gap_frames"], 2)

    def test_peak_count_flat_and_multipeak(self):
        flat = np.ones(40) + 0.01 * np.sin(np.arange(40) / 3)
        count, _ = count_prominent_peaks(flat, 0.25, 3)
        self.assertEqual(count, 1)
        u = np.linspace(0, 1, 40)
        multi = 0.15 * np.ones(40)
        for pos in (0.18, 0.4, 0.62, 0.84):
            multi += np.exp(-0.5 * ((u - pos) / 0.06) ** 2)
        count4, frames = count_prominent_peaks(multi, 0.25, 3)
        self.assertGreaterEqual(count4, 3)
        self.assertEqual(len(frames), count4)

    def test_angular_separation(self):
        sep = angular_separation_deg(0.0, 0.0, 0.0, 1.0)
        self.assertAlmostEqual(sep, 1.0, places=5)


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ana_cfg = load_json(ANA_CONFIG)
        cls.refs = load_json(REFS)
        cls.batch_dir = REPO_ROOT / "data" / "batches" / "batch_night_001"
        if not (cls.batch_dir / "spectrum.npz").exists():
            generate_all(CONFIG)
        cls.batch = load_batch(cls.batch_dir)
        cls.truth = load_truth(cls.batch_dir)["events"]

    def test_segment_ids_stable_on_rerun(self):
        first = analyze_batch(self.batch, self.ana_cfg, self.refs)
        second = analyze_batch(self.batch, self.ana_cfg, self.refs)
        ids_first = [s["segment_id"] for s in first["segments"]]
        ids_second = [s["segment_id"] for s in second["segments"]]
        self.assertEqual(ids_first, ids_second)

    def test_adjacent_pair_and_pointing_case(self):
        bundle = analyze_batch(self.batch, self.ana_cfg, self.refs)
        matching = match_segments_to_truth(bundle["segments"], self.truth, self.ana_cfg["evaluation"])
        by_truth = {m["truth_event_id"]: m for m in matching["matches"]}
        weak = by_truth["EVT-ADJ-ASTRO-01"]
        strong = by_truth["EVT-ADJ-RFI-01"]
        self.assertNotEqual(weak["segment_id"], strong["segment_id"])
        seg_by_id = {s["segment_id"]: s for s in bundle["segments"]}
        self.assertEqual(weak["pred_label"], "astro")
        self.assertEqual(strong["pred_label"], "rfi")
        self.assertGreaterEqual(seg_by_id[weak["segment_id"]]["classification"]["confidence"], 0.8)
        self.assertGreaterEqual(seg_by_id[strong["segment_id"]]["classification"]["confidence"], 0.9)

        point = by_truth["EVT-POINT-DEV-01"]
        point_seg = seg_by_id[point["segment_id"]]
        types = {c["type"] for c in point_seg["classification"]["contradictions"]}
        self.assertIn("astro_morphology_pointing_mismatch", types)
        self.assertTrue(point_seg["classification"]["unresolved_contradiction"])
        self.assertEqual(point_seg["classification"]["label"], "rfi")

    def test_review_order_and_evidence_versions(self):
        bundle = analyze_batch(self.batch, self.ana_cfg, self.refs)
        confs = [r["confidence"] for r in bundle["review_rows"]]
        self.assertEqual(confs, sorted(confs, reverse=True))
        for seg in bundle["segments"]:
            self.assertTrue(seg["classification"]["evidence"])
            for ev in seg["classification"]["evidence"]:
                self.assertEqual(ev["config_version"], self.ana_cfg["config_version"])
                self.assertTrue(ev["component"])
                self.assertTrue(ev["threshold"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
