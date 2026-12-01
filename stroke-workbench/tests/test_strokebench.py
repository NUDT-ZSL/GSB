#!/usr/bin/env python3
"""Unit tests for parsing, geometry, generation, synthesis and snapshots."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from strokebench import geometry as geo  # noqa: E402
from strokebench.codes import BusinessError  # noqa: E402
from strokebench.draft import load_draft  # noqa: E402
from strokebench.generator import generate_contour  # noqa: E402
from strokebench.nlparse import parse_command  # noqa: E402
from strokebench.snapshot import save_snapshot, verify_snapshot  # noqa: E402
from strokebench.synth import audit_immutability, synthesize_glyph  # noqa: E402


class ParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.draft = load_draft(ROOT / "data" / "glyph_draft.json")

    def test_named_stroke_and_semantic_slots(self) -> None:
        parsed = parse_command(
            {"id": "t1", "text": "请修改“永”字的捺笔：收锋更尖锐，末端轻微上挑，粗细适中，曲率自然连贯。",
             "seed": 7, "steps": 32},
            self.draft,
        )
        target = parsed["slots"]["target"]
        self.assertEqual(target["target_char"], "永")
        self.assertEqual(target["target_stroke_id"], "yong-na")
        self.assertEqual(target["stroke_order"], 8)
        self.assertEqual(parsed["slots"]["thickness"]["label"], "neutral")
        self.assertTrue(parsed["slots"]["tip"]["sharpen"])
        self.assertEqual(parsed["slots"]["tip"]["lift_sign"], 1)
        self.assertGreater(parsed["coefficients"]["tip_sharp_exponent"], 0)
        self.assertGreater(parsed["coefficients"]["tip_lift_pt"], 0)

    def test_chinese_numeral_order(self) -> None:
        parsed = parse_command({"id": "t2", "text": "把永字第8笔改得更粗。", "seed": 1, "steps": 24}, self.draft)
        self.assertEqual(parsed["slots"]["target"]["target_stroke_id"], "yong-na")
        self.assertEqual(parsed["slots"]["thickness"]["polarity"], 1)
        self.assertGreater(parsed["coefficients"]["width_scale"], 1.0)

    def test_unknown_char(self) -> None:
        with self.assertRaises(BusinessError) as ctx:
            parse_command({"id": "t3", "text": "把“龘”字的捺笔改细。"}, self.draft)
        self.assertEqual(ctx.exception.code, "E_EDIT")
        self.assertIn("target_char", ctx.exception.details["conflict_fields"])

    def test_unknown_stroke_number(self) -> None:
        with self.assertRaises(BusinessError) as ctx:
            parse_command({"id": "t4", "text": "把“永”字第9笔改粗。"}, self.draft)
        self.assertEqual(ctx.exception.code, "E_EDIT")
        self.assertIn("target_stroke", ctx.exception.details["conflict_fields"])

    def test_contradictory_thickness(self) -> None:
        with self.assertRaises(BusinessError) as ctx:
            parse_command({"id": "t5", "text": "“永”字捺笔既要明显加粗，又要收得非常纤细。"}, self.draft)
        self.assertEqual(ctx.exception.code, "E_EDIT")
        self.assertEqual(ctx.exception.details["conflict_fields"], ["thickness"])


class GeometryTests(unittest.TestCase):
    def test_ring_distance_and_bbox(self) -> None:
        square_a = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])
        square_b = np.array([[20.0, 0.0], [30.0, 0.0], [30.0, 10.0], [20.0, 10.0]])
        self.assertAlmostEqual(geo.min_distance_between_rings(square_a, square_b), 10.0, places=6)
        self.assertEqual(geo.bbox_of(square_a), (0.0, 0.0, 10.0, 10.0))

    def test_width_samples_positive(self) -> None:
        draft = load_draft(ROOT / "data" / "glyph_draft.json")
        ring = draft.glyph("永").stroke("yong-na").contours[0].points
        spine, hw = geo.recover_spine_and_width(ring, 64)
        self.assertEqual(spine.shape, (64, 2))
        self.assertGreater(np.median(2 * hw), 5.0)


class GenerationAndSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.draft = load_draft(ROOT / "data" / "glyph_draft.json")
        cls.ring = cls.draft.glyph("永").stroke("yong-na").contours[0].points
        cls.coeffs = {"width_scale": 1.2, "curvature_scale": 1.4, "direction_scale": 1.0,
                      "latent_scale": 1.0, "tip_sharp_exponent": 1.8, "tip_lift_pt": 3.0}

    def test_deterministic_closed_continuous(self) -> None:
        a = generate_contour(self.ring, seed=12345, steps=32, coefficients=self.coeffs)
        b = generate_contour(self.ring, seed=12345, steps=32, coefficients=self.coeffs)
        self.assertTrue(np.array_equal(a.points, b.points))
        self.assertTrue(a.diagnostics["closed"])
        self.assertTrue(a.diagnostics["curvature_continuous"])
        self.assertEqual(len(a.points), 64)
        c = generate_contour(self.ring, seed=12346, steps=32, coefficients=self.coeffs)
        self.assertFalse(np.array_equal(a.points, c.points))

    def test_immutability_and_snapshot_tamper(self) -> None:
        generation = generate_contour(self.ring, seed=999, steps=24, coefficients=self.coeffs)
        glyph = self.draft.glyph("永")
        synth = synthesize_glyph(glyph, "yong-na", generation)
        audit = audit_immutability(glyph, synth)
        self.assertTrue(audit["non_target_contours_preserved_exactly"])

        command = {
            "command_id": "unit-cmd",
            "text": "unit test",
            "seed": 999,
            "steps": 24,
            "coefficients": self.coeffs,
            "coefficient_overrides": {},
            "slots": {"target": {"target_char": "永", "target_stroke_id": "yong-na"}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path, _ = save_snapshot(Path(tmp), command=command,
                                    source_contour_points=self.ring,
                                    generation_result=generation,
                                    target_bbox_pt=list(glyph.stroke("yong-na").bbox))
            self.assertTrue(verify_snapshot(path)["ok"])
            import json
            snap = json.loads(path.read_text(encoding="utf-8"))
            snap["contour_points"][5][1] += 11.0
            tampered = Path(tmp) / "tampered.json"
            tampered.write_text(json.dumps(snap), encoding="utf-8")
            with self.assertRaises(BusinessError) as ctx:
                verify_snapshot(tampered)
            self.assertEqual(ctx.exception.code, "E_SNAPSHOT")
            self.assertEqual(ctx.exception.details["first_diff_index"], 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
