from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from asset_composer.cli import main as cli_main
from asset_composer.engine import Engine
from asset_composer.errors import ProjectValidationError
from asset_composer.parser import load_project_file, parse_project
from asset_composer.sample_generator import generate_sample
from asset_composer.semantics import deficit_for_constraint
from asset_composer.web import DemoState


class KernelAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.generated = Path(cls.temp.name) / "generated"
        cls.truth = generate_sample(cls.generated)
        cls.project = load_project_file(cls.generated / "sample_project.json")
        cls.engine = Engine(cls.project)
        cls.result = cls.engine.analyze()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generator_deterministic_and_truth_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            second = Path(temp) / "generated"
            generate_sample(second)
            names = sorted(
                path.name for path in self.generated.iterdir() if path.is_file()
            )
            self.assertEqual(
                names,
                sorted(path.name for path in second.iterdir() if path.is_file()),
            )
            for name in names:
                self.assertEqual(
                    (self.generated / name).read_bytes(),
                    (second / name).read_bytes(),
                    name,
                )
        truth = json.loads(
            (self.generated / "sample_truth.json").read_text(encoding="utf-8")
        )
        for case in truth["invalid_cases"]:
            data = json.loads(
                (self.generated / case["file"]).read_text(encoding="utf-8")
            )
            with self.assertRaises(ProjectValidationError) as caught:
                parse_project(data)
            issues = {issue.code: issue for issue in caught.exception.issues}
            self.assertIn(case["expected_code"], issues)
            self.assertEqual(
                issues[case["expected_code"]].path,
                case["path"],
            )

    def test_graph_has_typed_nodes_constraints_and_step_params(self) -> None:
        graph = self.result.graph
        node_types = {node["type"] for node in graph["nodes"]}
        self.assertEqual(
            node_types,
            {"material", "recipe", "intermediate", "demand"},
        )
        step_edge = next(
            edge
            for edge in graph["edges"]
            if edge["type"] == "has_step"
            and edge["from"] == "recipe:R01"
            and edge["step_id"] == "grade"
        )
        self.assertEqual(step_edge["process"], "color_grade")
        self.assertEqual(step_edge["params"]["contrast"], 1.08)
        self.assertTrue(
            any(
                constraint["attribute"] == "quality"
                and constraint["operator"] == "min"
                for constraint in step_edge["constraints"]
            )
        )
        material_edge = next(
            edge
            for edge in graph["edges"]
            if edge["type"] == "requires_material"
            and edge["from"] == "recipe:R01"
            and edge["to"] == "material:M001"
        )
        self.assertEqual(material_edge["slot"], "main_video")
        self.assertTrue(material_edge["constraints"])
        self.assertTrue(graph["constraint_manifest"])
        self.assertTrue(
            any(edge["type"] == "candidate_recipe" for edge in graph["edges"])
        )

    def test_combinations_are_sorted_complete_and_reproducible(self) -> None:
        second = Engine(self.project).analyze()
        self.assertEqual(
            self.result.demand_results,
            second.demand_results,
        )
        for demand_result in self.result.demand_results:
            if not demand_result["feasible"]:
                self.assertIsNotNone(demand_result["missing_attribution"])
                continue
            self.assertIsNone(demand_result["missing_attribution"])
            last_key = None
            for index, combo in enumerate(demand_result["combinations"], start=1):
                self.assertEqual(
                    combo["combination_id"],
                    f"{demand_result['demand']['id']}::C{index:03d}",
                )
                current_key = (
                    combo["material_use_units"],
                    combo["step_count"],
                    combo["recipe_id"],
                )
                if last_key is not None:
                    self.assertLessEqual(last_key, current_key)
                last_key = current_key
                self.assertEqual(
                    combo["material_use_units"],
                    sum(
                        item["total_units"]
                        for item in combo["material_selections"]
                    ),
                )
                self.assertEqual(
                    combo["step_count"],
                    sum(
                        len(plan["steps"]) * plan["runs"]
                        for plan in combo["recipe_plans"]
                    ),
                )
                self.assertEqual(
                    [step["sequence"] for step in combo["steps"]],
                    list(range(1, len(combo["steps"]) + 1)),
                )
                self.assertTrue(combo["execution_basis"]["all_passed"])
                for attr, spec in demand_result["demand"]["attributes"].items():
                    self.assertLessEqual(
                        deficit_for_constraint(combo["output_attributes"].get(attr), spec),
                        0,
                        (combo["combination_id"], attr),
                    )
                for process in demand_result["demand"]["required_processes"]:
                    self.assertIn(process, combo["processes"])
        short = next(
            item
            for item in self.result.demand_results
            if item["demand"]["id"] == "D02"
        )
        self.assertEqual(short["combination_count"], 1)
        self.assertEqual(short["combinations"][0]["runs"], 2)
        self.assertEqual(short["combinations"][0]["output_quantity"], 2)

    def test_discovery_order_and_duplicate_links(self) -> None:
        discovery = self.result.discovery
        firsts = discovery["first_discoveries"]
        self.assertEqual(
            [item["discovery_index"] for item in firsts],
            list(range(1, len(firsts) + 1)),
        )
        first_ids = {item["first_discovery_id"] for item in firsts}
        self.assertEqual(len(first_ids), len(firsts))
        for event in discovery["events"]:
            if event["status"] == "duplicate":
                self.assertIn(event["first_discovery_id"], first_ids)
                self.assertIsNone(event["discovery_index"])
            else:
                self.assertIsNotNone(event["path"]["demand_id"])
                self.assertIn(
                    event["recipe_id"],
                    event["path"]["recipe_path"],
                )
        unreachable = {
            item["recipe_id"] for item in discovery["unreachable_recipes"]
        }
        self.assertIn("R05", unreachable)
        self.assertIn("R07", unreachable)
        self.assertNotIn("R01", unreachable)
        self.assertEqual(
            discovery["distribution"]["first"],
            len(firsts),
        )

    def test_missing_attribution_has_three_specific_causes(self) -> None:
        results = {
            item["demand"]["id"]: item for item in self.result.demand_results
        }
        self.assertIsNone(results["D01"]["missing_attribution"])
        self.assertEqual(
            {
                item["kind"]
                for item in results["D04"]["missing_attribution"]["items"]
            },
            {"missing_material"},
        )
        self.assertEqual(
            {
                item["kind"]
                for item in results["D05"]["missing_attribution"]["items"]
            },
            {"missing_step"},
        )
        self.assertIn(
            "attribute_gap",
            {
                item["kind"]
                for item in results["D06"]["missing_attribution"]["items"]
            },
        )
        closest = results["D06"]["missing_attribution"]["closest_candidates"]
        self.assertTrue(closest)
        self.assertTrue(closest[0]["deficits"])
        self.assertEqual(closest[0]["candidate_id"], "D06::NEAR001")

    def test_stats_use_feasible_combination_ledger(self) -> None:
        stats = self.result.stats
        material_units = sum(
            combo["material_use_units"]
            for demand_result in self.result.demand_results
            for combo in demand_result["combinations"]
        )
        self.assertEqual(stats["materials"]["total_reference_units"], material_units)
        recipe_references = sum(
            len(combo["recipe_plans"])
            for demand_result in self.result.demand_results
            for combo in demand_result["combinations"]
        )
        self.assertEqual(
            sum(row["combination_references"] for row in stats["recipes"]["rows"]),
            recipe_references,
        )
        self.assertEqual(
            stats["discovery_distribution"]["first"],
            len(self.result.discovery["first_discoveries"]),
        )
        found = self.result.search_assets(
            material_type="video",
            attributes={"quality": 80},
        )
        self.assertTrue(found["materials"])
        self.assertTrue(
            all(
                row["material_type"] == "video"
                and row["attributes"]["quality"] >= 80
                for row in found["materials"]
            )
        )

    def test_incremental_material_and_recipe_events_match_full(self) -> None:
        engine = Engine(self.project)
        baseline = engine.analyze()
        replacement = {
            "type": "replace_material",
            "material_id": "M001",
            "replacement": {
                "id": "M001",
                "type": "video",
                "duration": 14,
                "scene": "S01",
                "attributes": {
                    "quality": 52,
                    "color": 0.62,
                    "stability": 0.8,
                    "compatibility": 45,
                },
                "available": 3,
            },
        }
        incremental = engine.apply_event(replacement)
        self.assertTrue(incremental.consistency["consistent"])
        self.assertIn("M001", incremental.affected["direct_materials"])
        self.assertTrue(incremental.affected["dependency_closure_recipes"])
        self.assertTrue(incremental.affected["reused_demands"])
        for row in incremental.consistency["per_demand"]:
            self.assertTrue(row["consistent"], row)
        self.assertEqual(
            incremental.incremental_result.demand_results,
            incremental.full_result.demand_results,
        )
        self.assertEqual(
            engine.project.raw,
            incremental.incremental_result.project.raw,
        )

        recipe_event = {
            "type": "update_recipe",
            "recipe_id": "R01",
            "step_id": "grade",
            "params": {"contrast": 1.18, "saturation": 1.12},
            "effects": {
                "quality": {"add": 9},
                "color": {"add": 0.08},
            },
        }
        second = engine.apply_event(recipe_event)
        self.assertTrue(second.consistency["consistent"])
        self.assertEqual(
            second.incremental_result.demand_results,
            second.full_result.demand_results,
        )
        self.assertNotEqual(
            baseline.summary["combinations"],
            second.incremental_result.summary["combinations"],
        )

    def test_invalid_event_does_not_partially_apply(self) -> None:
        engine = Engine(self.project)
        before_raw = copy.deepcopy(engine.project.raw)
        before_summary = engine.analyze().summary
        invalid = {
            "type": "replace_material",
            "material_id": "M001",
            "replacement": {
                "id": "M001",
                "type": "video",
                "duration": 14,
                "scene": "S01",
                "attributes": {
                    "quality": 120,
                    "color": 0.8,
                    "stability": 0.9,
                    "compatibility": 55,
                },
                "available": 3,
            },
        }
        with self.assertRaises(ProjectValidationError):
            engine.apply_event(invalid)
        self.assertEqual(engine.project.raw, before_raw)
        self.assertEqual(engine.result().summary, before_summary)

    def test_stock_shortage_is_a_material_attribution(self) -> None:
        engine = Engine(self.project)
        engine.analyze()
        material = next(
            item for item in self.project.raw["materials"] if item["id"] == "M007"
        )
        replacement = copy.deepcopy(material)
        replacement["available"] = 1
        incremental = engine.apply_event(
            {
                "type": "replace_material",
                "material_id": "M007",
                "replacement": replacement,
            }
        )
        demand = next(
            item
            for item in incremental.incremental_result.demand_results
            if item["demand"]["id"] == "D02"
        )
        self.assertFalse(demand["feasible"])
        stock_items = [
            item
            for item in demand["missing_attribution"]["items"]
            if item.get("reason") == "insufficient_stock"
        ]
        self.assertTrue(stock_items)
        self.assertEqual(stock_items[0]["material_id"], "M007")
        self.assertTrue(incremental.consistency["consistent"])

    def test_cli_run_and_web_state_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "result.json"
            code = cli_main(
                [
                    "run",
                    str(self.generated / "sample_project.json"),
                    "--output",
                    str(output),
                    "--no-project",
                ]
            )
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["combinations"], 63)
        state = DemoState(self.generated / "sample_project.json")
        payload = state.result_payload()
        self.assertTrue(payload["ok"])
        self.assertEqual(
            payload["result"]["summary"]["demands"],
            len(self.project.demands),
        )


if __name__ == "__main__":
    unittest.main()
