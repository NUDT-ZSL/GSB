"""Acceptance-oriented tests for the standard-library geological core."""

from __future__ import annotations

import copy
import json
import struct
import tempfile
import unittest
from pathlib import Path

from geo_section.cli import apply_edit, main as cli_main
from geo_section.engine import GeologicalEngine
from geo_section.geometry import is_self_intersecting, polygon_area
from geo_section.render import render_png, render_text, write_views
from geo_section.scenario import CANONICAL_SEED, generate_dataset


class GeologicalCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = generate_dataset(CANONICAL_SEED)
        cls.engine = GeologicalEngine(cls.dataset)
        cls.report = cls.engine.run()

    def test_seeded_generation_is_reproducible(self) -> None:
        first = generate_dataset(CANONICAL_SEED)
        second = generate_dataset(CANONICAL_SEED)
        self.assertEqual(first, second)
        self.assertEqual(first["seed"], CANONICAL_SEED)
        other = generate_dataset(42)
        self.assertNotEqual(
            json.dumps(first, ensure_ascii=False, sort_keys=True),
            json.dumps(other, ensure_ascii=False, sort_keys=True),
        )
        self.assertEqual(generate_dataset(42), generate_dataset(42))

    def test_standardization_repairs_and_quarantine(self) -> None:
        columns = {column["hole_id"]: column for column in self.report["standardized_columns"]}
        self.assertEqual(columns["BH09"]["quarantine_reason"], "E1001_DEPTH_INVERTED")
        self.assertEqual(columns["BH10"]["quarantine_reason"], "E1003_DUPLICATE_COORDS")
        self.assertTrue(columns["BH11"]["isolated"])
        self.assertEqual(len(columns["BH11"]["layers"]), 2)

        bh01 = columns["BH01"]
        merged = next(layer for layer in bh01["layers"] if layer["layer_id"] == "BH01-04")
        self.assertEqual(merged["source_raw_indices"], [5, 6])
        self.assertGreater(merged["thickness"], 0)
        self.assertIn(
            "同岩性相邻合并：并入原始层 6",
            merged["corrections"],
        )
        self.assertTrue(
            all(layer["thickness"] > 0 for layer in bh01["layers"]),
            "zero-thickness layers must be removed",
        )

        bh02 = columns["BH02"]
        merged_sh = next(layer for layer in bh02["layers"] if layer["litho"] == "SH")
        self.assertEqual(merged_sh["source_raw_indices"], [2, 4])
        self.assertEqual(bh02["quarantine_reason"], "")
        codes = {issue["code"] for issue in self.report["diagnostic_issues"]}
        self.assertIn("E1002_LITHO_UNREGISTERED", codes)
        self.assertIn("W2001_ZERO_THICKNESS", codes)

    def test_unique_layer_matching_and_rejection_reasons(self) -> None:
        self.assertEqual(len(self.report["layer_matches"]), 26)
        for pair_validation in self.report["pair_validations"]:
            left, right = pair_validation["pair"]
            matches = [
                match
                for match in self.report["layer_matches"]
                if match["hole_a"] == left and match["hole_b"] == right
            ]
            self.assertEqual(len({match["layer_a"] for match in matches}), len(matches))
            self.assertEqual(len({match["layer_b"] for match in matches}), len(matches))
            for match in matches:
                self.assertGreaterEqual(match["overlap_ratio"], 0.25)
                self.assertGreater(match["score"], 0.0)
                for rejected in match["rejected_candidates"]:
                    self.assertTrue(rejected["rejected_reason"])
        match = next(
            item
            for item in self.report["layer_matches"]
            if item["layer_a"] == "BH04-03" and item["hole_b"] == "BH05"
        )
        self.assertEqual(match["layer_b"], "BH05-03")
        self.assertTrue(any("唯一裁决让位" in item["rejected_reason"] for item in match["rejected_candidates"]))

    def test_polygon_interface_contract_and_no_self_intersection(self) -> None:
        columns = {column["hole_id"]: column for column in self.report["standardized_columns"]}
        layer_by_id = {
            layer["layer_id"]: layer
            for column in columns.values()
            for layer in column["layers"]
        }
        for polygon in self.report["polygons"]:
            vertices = polygon["vertices"]
            self.assertEqual(len(vertices), 4)
            self.assertGreater(polygon_area(vertices), 0.0)
            self.assertFalse(is_self_intersecting(vertices))
            top_a = layer_by_id[polygon["layer_a"]]["top"]
            bottom_a = layer_by_id[polygon["layer_a"]]["bottom"]
            top_b = layer_by_id[polygon["layer_b"]]["top"]
            bottom_b = layer_by_id[polygon["layer_b"]]["bottom"]
            self.assertEqual(vertices[0][1], top_a)
            self.assertEqual(vertices[1][1], bottom_a)
            self.assertEqual(vertices[2][1], bottom_b)
            self.assertEqual(vertices[3][1], top_b)
            self.assertEqual(vertices[0][0], columns[polygon["hole_a"]]["x"])
            self.assertEqual(vertices[2][0], columns[polygon["hole_b"]]["x"])
        self.assertEqual(self.report["summary"]["self_intersecting_polygons"], [])

    def test_wedge_retention_records_area(self) -> None:
        self.assertEqual(len(self.report["wedges"]), 6)
        for wedge in self.report["wedges"]:
            self.assertIn(wedge["status"], {"KEPT", "DISCARDED"})
            self.assertIsNotNone(wedge["area"])
            self.assertIn("楔形面积", wedge["reason"])
            if float(wedge["area"]) <= 1e-6:
                self.assertEqual(wedge["status"], "DISCARDED")
            else:
                self.assertEqual(wedge["status"], "KEPT")

    def test_connectivity_units_cover_all_nodes_once(self) -> None:
        polygon_ids = {polygon["polygon_id"] for polygon in self.report["polygons"]}
        wedge_ids = {wedge["wedge_id"] for wedge in self.report["wedges"] if wedge["status"] == "KEPT"}
        unit_join = [
            node_id
            for unit in self.report["connected_units"]
            for node_id in unit["polygon_ids"] + unit["wedge_ids"]
        ]
        self.assertEqual(set(unit_join), polygon_ids | wedge_ids)
        self.assertEqual(len(unit_join), len(polygon_ids) + len(wedge_ids))
        self.assertEqual(self.report["summary"]["connected_units"], 7)
        for unit in self.report["connected_units"]:
            self.assertGreaterEqual(len(unit["multi_hop_paths"]), 1)
            self.assertEqual(
                set(path[-1] for path in unit["multi_hop_paths"]),
                set(unit["polygon_ids"] + unit["wedge_ids"]),
            )
            for path in unit["multi_hop_paths"]:
                self.assertEqual(path[0], min(unit["polygon_ids"] + unit["wedge_ids"]))
        by_litho = [unit["lithologies"] for unit in self.report["connected_units"]]
        self.assertIn(["LS", "SS"], by_litho)

    def test_break_offsets_are_exact_interface_differences(self) -> None:
        pair = next(item for item in self.report["pair_validations"] if item["pair"] == ["BH04", "BH05"])
        depth_breaks = [item for item in pair["breaks"] if item["code"] == "W4002_BREAK_DEPTH"]
        self.assertEqual(len(depth_breaks), 4)
        columns = {column["hole_id"]: column for column in self.report["standardized_columns"]}
        layer_by_id = {
            layer["layer_id"]: layer
            for column in columns.values()
            for layer in column["layers"]
        }
        for item in depth_breaks:
            layer_a = layer_by_id[item["layer_a"]]
            layer_b = layer_by_id[item["layer_b"]]
            self.assertEqual(
                item["top_delta"],
                round(abs(layer_b["top"] - layer_a["top"]), 3),
            )
            self.assertEqual(
                item["bottom_delta"],
                round(abs(layer_b["bottom"] - layer_a["bottom"]), 3),
            )
            self.assertEqual(
                item["offset"],
                max(item["top_delta"], item["bottom_delta"]),
            )
            self.assertGreater(item["offset"], 2.0)
        self.assertEqual(
            pair["max_abs_depth_delta"],
            max(item["offset"] for item in depth_breaks),
        )
        self.assertEqual(
            [item["offset"] for item in depth_breaks],
            [2.5, 2.134, 2.265, 2.89],
        )

    def test_incremental_matches_full_unit_by_unit(self) -> None:
        edits = [
            {
                "type": "edit_litho",
                "hole_id": "BH04",
                "raw_index": 5,
                "litho": "SH",
            },
            {
                "type": "move_hole",
                "hole_id": "BH08",
                "x": 720.0,
                "y": 12.0,
            },
        ]
        for edit in edits:
            edited = apply_edit(self.dataset, edit)
            report = self.engine.incremental_analyze(edited, edit)
            incremental = report["incremental"]
            self.assertTrue(incremental["consistent"])
            self.assertEqual(incremental["differences"], [])
            expected_reused = 6 if edit["type"] == "move_hole" else 5
            self.assertEqual(len(incremental["reused_pairs"]), expected_reused)

    def test_state_round_trip_supports_incremental(self) -> None:
        state = self.engine.state()
        state = json.loads(json.dumps(state, ensure_ascii=False))
        restored = GeologicalEngine.from_state(state)
        edit = {"type": "move_hole", "hole_id": "BH08", "x": 720.0, "y": 12.0}
        report = restored.incremental_analyze(apply_edit(self.dataset, edit), edit)
        self.assertTrue(report["incremental"]["consistent"])

    def test_views_render_text_and_png(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            text = render_text(self.report, self.dataset, "section")
            self.assertIn("BH04-BH05", text)
            self.assertIn("深度错位超限", text)
            paths = write_views(
                self.report,
                self.dataset,
                temp_path,
                "baseline",
                views=("column", "section", "unit"),
                include_png=False,
            )
            self.assertEqual(len(paths), 3)
            png_path = temp_path / "section.png"
            render_png(self.report, self.dataset, "section", png_path)
            signature = png_path.read_bytes()[:8]
            self.assertEqual(signature, b"\x89PNG\r\n\x1a\n")
            data = png_path.read_bytes()
            self.assertEqual(struct.unpack(">II", data[16:24]), (1400, 760))

    def test_cli_generate_and_verify_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            sample = temp_path / "sample.json"
            report_path = temp_path / "report.json"
            verification = temp_path / "verification.json"
            self.assertEqual(
                cli_main(["generate", "--seed", str(CANONICAL_SEED), "-o", str(sample)]),
                0,
            )
            self.assertEqual(
                cli_main(["analyze", "--dataset", str(sample), "--out", str(report_path), "--no-png"]),
                0,
            )
            loaded = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["summary"]["polygon_count"], 26)
            self.assertEqual(
                cli_main(["verify", "--seed", str(CANONICAL_SEED), "--out", str(verification)]),
                0,
            )
            result = json.loads(verification.read_text(encoding="utf-8"))
            self.assertTrue(result["passed"])
            self.assertEqual(result["summary"]["total_checks"], 11)

    def test_unknown_anomalies_do_not_pollute_neighbors(self) -> None:
        modified = copy.deepcopy(self.dataset)
        # Corrupt a dedicated anomaly hole further and add another duplicate;
        # established pairs must retain exactly the same match set.
        bh09 = next(hole for hole in modified["boreholes"] if hole["hole_id"] == "BH09")
        bh09["raw_layers"][0]["bottom"] = -1.0
        new_hole = {
            "hole_id": "BH12",
            "x": 0.0,
            "y": -5.414,
            "raw_layers": [{"raw_index": 1, "litho": "SS", "top": 0.0, "bottom": 2.0}],
        }
        modified["boreholes"].append(new_hole)
        report = GeologicalEngine(modified).run()
        self.assertIn("BH12", report["summary"]["quarantined_holes"])
        base_pairs = {
            tuple(pair["pair"]): pair["matched_layers"]
            for pair in self.report["pair_validations"]
        }
        active_pairs = {
            tuple(pair["pair"]): pair["matched_layers"]
            for pair in report["pair_validations"]
        }
        for pair, matched in base_pairs.items():
            self.assertEqual(active_pairs[pair], matched)


if __name__ == "__main__":
    unittest.main()
