from __future__ import annotations

import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

import numpy as np

from pv_thermal.config import AnalysisConfig, GenerationConfig
from pv_thermal.engine import InspectionEngine
from pv_thermal.generator import generate_sequence
from pv_thermal.incremental import compare_maps, incremental_component_update
from pv_thermal.statistics import sort_review_items
from pv_thermal.storage import InspectionStore, parameter_hash


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generation = GenerationConfig(
            seed=42,
            component_ids=("PV-01", "PV-02"),
            frames_per_component=2,
            height=48,
            width=64,
        )
        cls.analysis = AnalysisConfig()
        cls.bundle = generate_sequence(cls.generation)
        cls.components = InspectionEngine(cls.analysis).analyze_bundle(cls.bundle)

    def test_flatfield_and_shadow_acceptance(self) -> None:
        for component in self.components:
            self.assertGreater(component.validation["uniformity_improvement"], 1.5)
            self.assertGreater(component.validation["shadow_hit_rate"], 0.90)
            self.assertFalse(component.frames[0].fit_fallback)
            params = component.frames[0].correction_params
            self.assertIn("coefficients", params)
            self.assertIn("peak_gain", params)
            self.assertIn("offset_x", params)
            self.assertIn("offset_y", params)
            self.assertLessEqual(
                component.frames[0].gain_field.max(),
                1.2 * component.frames[0].truth.vignette_peak_truth + 1.0e-6,
            )

    def test_review_sorting_and_categories(self) -> None:
        items = []
        for component in self.components:
            items.extend(component.review_items)
        ordered = sort_review_items(items)
        keys = [
            (-item.severity, {"热斑": 0, "阴影残留": 1, "探测器残差": 2}[item.category], item.component_id)
            for item in ordered
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(any(item.category == "热斑" for item in ordered))
        for item in ordered:
            self.assertEqual(len(item.polygon), 4)

    def test_zero_frame_is_accepted_and_fallback_marked(self) -> None:
        bundle = generate_sequence(
            GenerationConfig(
                seed=55,
                component_ids=("Z",),
                frames_per_component=2,
                height=40,
                width=48,
                anomaly="zero-frame",
            )
        )
        component = InspectionEngine(self.analysis).analyze_component(bundle.frames)
        self.assertEqual(component.zero_frames, 1)
        self.assertTrue(component.frames[0].fit_fallback)
        self.assertEqual(int(np.abs(component.frames[0].corrected_mk).max()), 0)

    def test_incremental_matches_full_and_reuses_other_components(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "inspection.db"
            config_payload = {
                "generation": asdict(self.generation),
                "analysis": asdict(self.analysis),
            }
            with InspectionStore(database) as store:
                baseline = InspectionEngine(self.analysis).analyze_bundle(self.bundle)
                store.save_batch(
                    batch_code="BASE",
                    seed=self.bundle.seed,
                    mode="run",
                    config=config_payload,
                    components=baseline,
                    cache_hash=parameter_hash(config_payload),
                )
                result = incremental_component_update(
                    bundle=self.bundle,
                    store=store,
                    component_id="PV-01",
                    gain_adjustment=1.10,
                    analysis_config=self.analysis,
                    batch_code="INC",
                    config_payload=config_payload,
                )
                self.assertTrue(result["comparison"]["consistent"])
                self.assertLessEqual(result["comparison"]["max_abs_difference_mk"], 1)
                self.assertEqual(result["reused_components"], ["PV-02"])
                report = store.trend_report(component_id="PV-01", threshold=0.05)[0]
                self.assertTrue(report["needs_review"])

    def test_diff_reports_first_pixel(self) -> None:
        left = np.zeros((4, 5), dtype=np.int32)
        right = left.copy()
        right[2, 3] = 5
        comparison = compare_maps(left, right, tolerance_mk=1)
        self.assertEqual(comparison["code"], "E_DIFF")
        self.assertEqual(comparison["first_mismatch"]["x"], 3)
        self.assertEqual(comparison["first_mismatch"]["y"], 2)
        self.assertEqual(comparison["first_mismatch"]["incremental_mk"], 0)
        self.assertEqual(comparison["first_mismatch"]["full_mk"], 5)


if __name__ == "__main__":
    unittest.main()
