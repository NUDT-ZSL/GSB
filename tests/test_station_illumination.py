from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from station_illumination.generator import write_project_bundle
from station_illumination.pipeline import run_audit
from station_illumination.util import canonical_json_bytes


class StationIlluminationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.bundle = write_project_bundle(cls.root / "project", 20261206, "small")
        cls.audit = run_audit(
            cls.bundle["project_path"],
            cls.bundle["reference_path"],
            cls.root / "audit",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_project_generation_is_byte_stable(self) -> None:
        second = write_project_bundle(self.root / "project_second", 20261206, "small")
        first_project = Path(self.bundle["project_path"]).read_bytes()
        second_project = Path(second["project_path"]).read_bytes()
        first_reference = Path(self.bundle["reference_path"]).read_bytes()
        second_reference = Path(second["reference_path"]).read_bytes()
        self.assertEqual(first_project, second_project)
        self.assertEqual(first_reference, second_reference)
        self.assertEqual(first_project, canonical_json_bytes(json.loads(first_project)))

    def test_reference_and_soft_shadow_checks(self) -> None:
        reference = self.audit["reference_comparison"]
        self.assertTrue(reference["all_direct_within_tolerance"])
        self.assertTrue(reference["all_visibility_within_tolerance"])
        self.assertTrue(reference["all_unoccluded_within_tolerance"])
        self.assertLessEqual(reference["max_direct_relative_error"], 0.03)
        self.assertLessEqual(reference["max_visibility_absolute_error"], 0.025)

    def test_cache_fallback_and_local_update_consistency(self) -> None:
        cache = self.audit["cache"]["queries"]["aggregate"]
        self.assertGreater(cache["fallback_count"], 0)
        self.assertEqual(cache["no_probe_fallback_count"], 0)
        local = self.audit["local_update"]
        mutation = local["cache_mutation"]
        self.assertTrue(mutation["invalidated_set_equals_actual_changed_set"])
        self.assertTrue(mutation["noninvalidated_entries_reused_verbatim"])
        self.assertTrue(local["unaffected_viewpoints_exactly_equal"])
        self.assertTrue(local["unaffected_viewpoint_ids"])
        self.assertGreaterEqual(local["affected_viewpoint_max_deviation_lux"], 0.0)
        for item in local["viewpoint_comparisons"]:
            if item["affected"] and item["first_divergence"] is not None:
                self.assertIn("on_cache_cell_boundary", item["first_divergence"])

    def test_heatmap_attribution_and_recommendation_coverage(self) -> None:
        heatmap = self.audit["heatmaps"]["summary"]
        self.assertTrue(heatmap["every_segment_has_attribution"])
        self.assertTrue(heatmap["all_threshold_segments_boundary_marked"])
        for category in ("fixture_coverage", "soft_shadow", "column_occlusion"):
            self.assertGreater(heatmap["attribution_counts"][category], 0)
        recommendations = self.audit["recommendations"]
        self.assertTrue(
            recommendations["boarding_zone_coverage"]["all_deficient_bins_covered"]
        )
        for item in recommendations["recommendations"]:
            self.assertTrue(item["based_on_segment_ids"])
            self.assertTrue(item["affected_viewpoint_ids"])
            self.assertIn(item["attribution"], {
                "fixture_coverage",
                "soft_shadow",
                "column_occlusion",
            })

    def test_audit_overall_pass(self) -> None:
        self.assertTrue(self.audit["summary"]["overall_pass"])
        for name, checks in self.audit["summary"]["checks"].items():
            self.assertTrue(checks, name)


if __name__ == "__main__":
    unittest.main()
