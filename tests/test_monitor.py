from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from coastline.analysis import (
    apply_observation_overrides,
    build_constraints,
    parse_observations,
    parse_sketch,
)
from coastline.constants import CHANGE_CODES, DEFAULT_SEED
from coastline.evolution import generate_evolution
from coastline.generator import generate_sample_payload
from coastline.pipeline import build_round_bundle
from coastline.storage import (
    RoundIntegrityError,
    compare_rounds,
    load_round,
    save_round,
    verify_round,
)


class SampleAndParsingTests(unittest.TestCase):
    def test_generator_embeds_truth(self) -> None:
        for kind in ("normal", "conflict", "invalid"):
            sample = generate_sample_payload(kind, DEFAULT_SEED)
            self.assertEqual(sample["seed"], DEFAULT_SEED)
            self.assertIn("truth", sample)
            self.assertIn("segments", sample["truth"])
            self.assertTrue(sample["truth"]["control_vertex_ids"])

    def test_invalid_geometry_and_data_gaps_are_registered(self) -> None:
        sample = generate_sample_payload("invalid", DEFAULT_SEED)
        parsed = parse_sketch(sample["sketch"])
        section_map = {section.id: section for section in parsed.sections}
        self.assertFalse(section_map["S02"].geometry_valid)
        self.assertFalse(section_map["S03"].geometry_valid)
        self.assertFalse(section_map["AUTO01"].generated)
        self.assertFalse(section_map["S05"].generated)
        self.assertIn("self_intersection", " ".join(section_map["S02"].invalid_reasons))
        self.assertIn("zero_spacing", " ".join(section_map["S03"].invalid_reasons))
        self.assertFalse(section_map["AUTO01"].morphology_valid)
        codes = {item["code"] for item in parsed.sketch_issues}
        self.assertIn("missing_morphology", codes)
        self.assertIn("unknown_morphology", codes)
        self.assertIn("invalid_geometry", codes)

    def test_normal_geometry_is_all_valid(self) -> None:
        sample = generate_sample_payload("normal", DEFAULT_SEED)
        parsed = parse_sketch(sample["sketch"])
        self.assertTrue(all(section.geometry_valid for section in parsed.sections))
        self.assertTrue(all(section.generated for section in parsed.sections))


class EvolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.normal_sample = generate_sample_payload("normal", DEFAULT_SEED)
        cls.normal_bundle = build_round_bundle(
            cls.normal_sample, seed=DEFAULT_SEED
        )

    def test_pixel_identical_repeat(self) -> None:
        repeated = build_round_bundle(self.normal_sample, seed=DEFAULT_SEED)
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.evolution_image,
                repeated.artifacts.evolution_image,
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.change_image,
                repeated.artifacts.change_image,
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.offset_raster,
                repeated.artifacts.offset_raster,
                equal_nan=True,
            )
        )

    def test_wave_change_only_changes_affected_segments(self) -> None:
        changed = apply_observation_overrides(
            self.normal_sample, wave_direction_deg=250.0
        )
        altered = build_round_bundle(
            changed,
            seed=DEFAULT_SEED,
        )
        self.assertEqual(altered.conditions["changed_channels"], ["wave"])
        truth = altered.quality["truth_comparison"]
        self.assertFalse(truth["applicable"])
        self.assertTrue(truth["valid"])
        affected = set(altered.conditions["affected_segment_ids"])
        section_ids = [
            constraint.section.id
            for constraint in self.normal_bundle.artifacts.generated_constraints
        ]
        unaffected = np.zeros_like(
            self.normal_bundle.artifacts.zone_id, dtype=bool
        )
        for index, segment_id in enumerate(section_ids):
            if segment_id not in affected:
                unaffected |= self.normal_bundle.artifacts.zone_id == index
        self.assertTrue(np.any(unaffected))
        self.assertFalse(
            np.any(
                self.normal_bundle.artifacts.evolution_image[unaffected]
                != altered.artifacts.evolution_image[unaffected]
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.change_image[unaffected],
                altered.artifacts.change_image[unaffected],
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.class_raster[unaffected],
                altered.artifacts.class_raster[unaffected],
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.offset_raster[unaffected],
                altered.artifacts.offset_raster[unaffected],
                equal_nan=True,
            )
        )

    def test_tide_change_only_changes_affected_segments(self) -> None:
        changed = apply_observation_overrides(
            self.normal_sample, tide_level_m=1.2
        )
        altered = build_round_bundle(
            changed,
            seed=DEFAULT_SEED,
        )
        self.assertEqual(altered.conditions["changed_channels"], ["tide"])
        affected = set(altered.conditions["affected_segment_ids"])
        section_ids = [
            constraint.section.id
            for constraint in self.normal_bundle.artifacts.generated_constraints
        ]
        unaffected = np.zeros_like(
            self.normal_bundle.artifacts.zone_id, dtype=bool
        )
        for index, segment_id in enumerate(section_ids):
            if segment_id not in affected:
                unaffected |= self.normal_bundle.artifacts.zone_id == index
        self.assertTrue(np.any(unaffected))
        self.assertFalse(
            np.any(
                self.normal_bundle.artifacts.evolution_image[unaffected]
                != altered.artifacts.evolution_image[unaffected]
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.change_image[unaffected],
                altered.artifacts.change_image[unaffected],
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.class_raster[unaffected],
                altered.artifacts.class_raster[unaffected],
            )
        )
        self.assertTrue(
            np.array_equal(
                self.normal_bundle.artifacts.offset_raster[unaffected],
                altered.artifacts.offset_raster[unaffected],
                equal_nan=True,
            )
        )

    def test_truth_offsets_are_checked_per_segment(self) -> None:
        truth = self.normal_bundle.quality["truth_comparison"]
        self.assertIsNotNone(truth)
        assert truth is not None
        self.assertTrue(truth["all_within_tolerance"])
        self.assertTrue(truth["all_classes_match"])
        self.assertTrue(truth["control_vertices_match"])
        self.assertTrue(truth["valid"])
        self.assertEqual(
            truth["aggregation"], "per_segment_only_no_mean_suppression"
        )
        for item in truth["per_segment"]:
            if item["generated"]:
                self.assertLessEqual(
                    item["absolute_error_px"], truth["tolerance_px"]
                )

    def test_class_raster_and_segment_list_agree(self) -> None:
        quality = self.normal_bundle.quality
        self.assertTrue(quality["class_consistency"]["valid"])
        self.assertTrue(quality["class_connectivity"]["continuous_regions"])
        self.assertFalse(quality["class_connectivity"]["has_isolated_pixel"])
        for record in self.normal_bundle.sections["segments"]:
            if not record["generated"]:
                continue
            index = [
                item.section.id
                for item in self.normal_bundle.artifacts.generated_constraints
            ].index(record["segment_id"])
            zone = self.normal_bundle.artifacts.zone_id == index
            self.assertEqual(
                np.unique(self.normal_bundle.artifacts.class_raster[zone]).tolist(),
                [CHANGE_CODES[record["class"]]],
            )


class ConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = build_round_bundle(
            generate_sample_payload("conflict", DEFAULT_SEED), seed=DEFAULT_SEED
        )

    def test_conflict_attribution_and_observation_basis(self) -> None:
        conflicts = self.bundle.conflicts
        self.assertEqual(len(conflicts), 2)
        by_segment = {item["segment_id"]: item for item in conflicts}
        self.assertEqual(by_segment["S02"]["cause"], "contour_deviation")
        self.assertEqual(
            by_segment["S04"]["cause"], "morphology_class_inconsistent"
        )
        for conflict in conflicts:
            self.assertIn("wave_direction_deg", conflict["observation_values"])
            self.assertIn("tide_level_m", conflict["observation_values"])
            self.assertTrue(conflict["key_vertex_ids"])

    def test_review_traceability_and_sorting(self) -> None:
        review = self.bundle.review_list
        self.assertTrue(review["traceability"]["valid"])
        items = review["items"]
        lengths = [item["affected_length_px"] for item in items]
        self.assertEqual(lengths, sorted(lengths, reverse=True))
        conflict_ids = {item["conflict_id"] for item in self.bundle.conflicts}
        point_ids = {point.id for point in self.bundle.parsed.points}
        for item in items:
            self.assertIn(item["conflict_id"], conflict_ids)
            self.assertTrue(set(item["key_vertex_ids"]).issubset(point_ids))

    def test_invalid_and_missing_segments_never_generate(self) -> None:
        generated = {
            item.section_id for item in self.bundle.artifacts.section_evolutions
        }
        self.assertEqual(generated, {"S01", "S02", "S04"})
        self.assertNotIn("AUTO01", generated)
        self.assertNotIn("S05", generated)


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.rounds = self.base / "rounds"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_round_is_atomic_verified_and_does_not_overwrite(self) -> None:
        normal = build_round_bundle(
            generate_sample_payload("normal", DEFAULT_SEED), seed=DEFAULT_SEED
        )
        first = save_round(
            normal,
            self.rounds,
            created_at="2026-12-07T00:00:00+00:00",
        )
        first_manifest = (first / "manifest.json").read_bytes()
        second = save_round(
            build_round_bundle(
                generate_sample_payload("conflict", DEFAULT_SEED),
                seed=DEFAULT_SEED,
            ),
            self.rounds,
            created_at="2026-12-07T00:01:00+00:00",
        )
        self.assertEqual(first.name, "round_0001")
        self.assertEqual(second.name, "round_0002")
        self.assertEqual((first / "manifest.json").read_bytes(), first_manifest)
        self.assertTrue(verify_round(first)["valid"])
        self.assertTrue(verify_round(second)["valid"])
        loaded = load_round(first)
        self.assertEqual(loaded["meta"]["round_id"], "round_0001")
        leftovers = [
            path
            for path in self.rounds.iterdir()
            if path.name.startswith(".") and path.name != ".rounds.lock"
        ]
        self.assertFalse(leftovers)

    def test_tampered_round_fails_readback(self) -> None:
        normal = build_round_bundle(
            generate_sample_payload("normal", DEFAULT_SEED), seed=DEFAULT_SEED
        )
        path = save_round(normal, self.rounds)
        offset_path = path / "offset_raster.npy"
        data = np.load(offset_path, allow_pickle=False)
        data[0, 0] = 999.0
        np.save(offset_path, data, allow_pickle=False)
        result = verify_round(path)
        self.assertFalse(result["valid"])
        self.assertTrue(any("哈希" in error or "hash" in error for error in result["errors"]))
        with self.assertRaises(RoundIntegrityError):
            load_round(path)

    def test_compare_reports_same_segment_changes(self) -> None:
        normal = build_round_bundle(
            generate_sample_payload("normal", DEFAULT_SEED), seed=DEFAULT_SEED
        )
        first = save_round(normal, self.rounds)
        changed_sample = apply_observation_overrides(
            generate_sample_payload("normal", DEFAULT_SEED),
            wave_direction_deg=250.0,
        )
        changed = build_round_bundle(
            changed_sample,
            seed=DEFAULT_SEED,
            base_observations=parse_observations(
                generate_sample_payload("normal", DEFAULT_SEED)["observations"]
            ),
        )
        second = save_round(changed, self.rounds)
        comparison = compare_rounds(first, second)
        self.assertEqual(comparison["changed_channels"], ["wave"])
        self.assertEqual(
            comparison["affected_segment_ids"],
            ["S01", "S02", "S03", "S05", "S06"],
        )
        common = [
            item
            for item in comparison["segments"]
            if item["before_present"] and item["after_present"]
        ]
        self.assertTrue(common)
        self.assertTrue(all(item["offset_delta_px"] is not None for item in common))


if __name__ == "__main__":
    unittest.main()
