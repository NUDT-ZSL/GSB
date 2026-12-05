"""Regression tests for schema validation, engine semantics and acceptance."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from stand_planner.acceptance import run_acceptance
from stand_planner.compare import replay_same_input
from stand_planner.engine import run_scenario
from stand_planner.sample import build_sample_documents
from stand_planner.schema import SchemaValidationError, validate_scenario


def scenario_from_docs(docs: dict):
    return validate_scenario(
        docs["components"],
        docs["base_supports"],
        docs["initial_assembly"],
        docs["commands"],
    )


def report_from_docs(docs: dict):
    return run_scenario(scenario_from_docs(docs))


class SampleScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.docs = build_sample_documents(20261206)
        cls.scenario = scenario_from_docs(cls.docs)
        cls.report = run_scenario(cls.scenario)

    def test_builtin_acceptance_report_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample_dir = Path(tmp) / "sample"
            acceptance = run_acceptance(sample_dir, Path(tmp) / "out" / "acceptance.json")
            self.assertTrue(acceptance["ok"], [check for check in acceptance["checks"] if not check["ok"]])
            self.assertEqual(acceptance["failed_checks"], [])

    def test_injected_rejections_and_collapse_truth(self) -> None:
        ledgers = {entry["turn_index"]: entry for entry in self.report["ledger"]}
        expected_judgments = {
            1: [(1, False, "E_INTERFACE"), (2, True, None), (3, False, "E_HAS_DEPENDENT")],
            2: [(1, True, None), (2, False, "E_UNSUPPORTED")],
            3: [(1, True, None), (2, True, None), (3, False, "E_HAS_DEPENDENT")],
            4: [(1, True, None), (2, True, None)],
        }
        for turn_index, expected in expected_judgments.items():
            actual = [
                (result["seq"], result["accepted"], result["reason_code"])
                for result in ledgers[turn_index]["instruction_results"]
            ]
            self.assertEqual(actual, expected, turn_index)

        self.assertEqual(ledgers[3]["overload_list"][0]["component_id"], "C-L3-WEAK")
        self.assertGreaterEqual(ledgers[3]["overload_list"][0]["load_ratio"], 1.1)
        self.assertEqual(
            ledgers[2]["collapse"]["collapsed_component_ids"],
            ["C-L1-C"],
        )
        self.assertEqual(
            ledgers[3]["collapse"]["collapsed_component_ids"],
            ["C-L3-WEAK", "C-L4-DISPLAY"],
        )
        self.assertEqual(
            [item["propagation_edge_id"] for item in ledgers[3]["collapse"]["sequence"]],
            ["CN-L3WEAK-L2MAIN", "CN-L4-L3WEAK"],
        )

    def test_incremental_matches_full_with_tolerance(self) -> None:
        for entry in self.report["ledger"]:
            check = entry["incremental"]["check"]
            self.assertTrue(check["matched"], entry["turn_index"])
            self.assertEqual(check["max_abs_diff"], 0.0)
        first_turn = self.report["ledger"][0]
        self.assertIn("C-L1-C", first_turn["incremental"]["reused_component_ids"])
        self.assertEqual(
            first_turn["incremental"]["affected_component_ids"],
            ["C-L1-A", "C-L1-B", "C-L2-MAIN"],
        )

    def test_two_replays_are_identical(self) -> None:
        replay = replay_same_input(self.scenario)
        self.assertTrue(replay["match"], replay["differences"][:5])
        self.assertEqual(replay["canonical_hash_run_1"], replay["canonical_hash_run_2"])

    def test_diagnostic_forces_match_ledger(self) -> None:
        diagnostics = {item["turn_index"]: item for item in self.report["diagnostics"]}
        for entry in self.report["ledger"]:
            diagnostic = diagnostics[entry["turn_index"]]
            nodes = {node["component_id"]: node for node in diagnostic["nodes"]}
            for row in entry["component_loads"]:
                self.assertAlmostEqual(nodes[row["component_id"]]["actual_force"], row["actual_force"], places=12)
                self.assertAlmostEqual(nodes[row["component_id"]]["load_ratio"], row["load_ratio"], places=12)


class SchemaValidationTests(unittest.TestCase):
    def test_invalid_capacity_reports_component_and_path(self) -> None:
        docs = copy.deepcopy(build_sample_documents())
        docs["components"]["components"][0]["load_capacity"] = 0
        with self.assertRaises(SchemaValidationError) as context:
            validate_scenario(
                docs["components"],
                docs["base_supports"],
                docs["initial_assembly"],
                docs["commands"],
            )
        errors = context.exception.errors
        self.assertTrue(
            any(
                error["code"] == "E_SCHEMA"
                and error["component_id"] == "C-L1-A"
                and error["field_path"] == "components[0].load_capacity"
                for error in errors
            ),
            errors,
        )

    def test_interface_mismatch_reports_interface_and_path(self) -> None:
        docs = copy.deepcopy(build_sample_documents())
        docs["initial_assembly"]["support_contacts"][0]["interface_type"] = "BAD-TYPE"
        with self.assertRaises(SchemaValidationError) as context:
            validate_scenario(
                docs["components"],
                docs["base_supports"],
                docs["initial_assembly"],
                docs["commands"],
            )
        errors = context.exception.errors
        self.assertTrue(
            any(
                error["interface_id"] == "C-L1-A/BOTTOM"
                and error["field_path"] == "assembly.support_contacts[0].interface_type"
                for error in errors
            ),
            errors,
        )

    def test_missing_base_support_is_schema_error(self) -> None:
        docs = copy.deepcopy(build_sample_documents())
        docs["initial_assembly"]["support_contacts"][0]["support_id"] = "BASE-MISSING"
        with self.assertRaises(SchemaValidationError) as context:
            validate_scenario(
                docs["components"],
                docs["base_supports"],
                docs["initial_assembly"],
                docs["commands"],
            )
        self.assertTrue(any("BASE-MISSING" in error["message"] for error in context.exception.errors))


class MultiSourceCollapseTests(unittest.TestCase):
    def _docs(self) -> dict:
        return {
            "components": {
                "schema_version": "1.0",
                "seed": 7,
                "components": [
                    {
                        "id": "L1-LOW",
                        "name": "低层被切支撑",
                        "level": 1,
                        "self_weight": 10,
                        "load_capacity": 100,
                        "interface_type": "A",
                        "interfaces": [
                            {"id": "L1-LOW/B", "interface_type": "A", "role": "bottom"},
                            {"id": "L1-LOW/T", "interface_type": "A", "role": "top"},
                        ],
                    },
                    {
                        "id": "L2-UPPER",
                        "name": "切断支路上层",
                        "level": 2,
                        "self_weight": 10,
                        "load_capacity": 100,
                        "interface_type": "A",
                        "interfaces": [
                            {"id": "L2-UPPER/B", "interface_type": "A", "role": "bottom"},
                            {"id": "L2-UPPER/T", "interface_type": "A", "role": "top"},
                        ],
                    },
                    {
                        "id": "L1-HIGH",
                        "name": "超载分支下层",
                        "level": 1,
                        "self_weight": 10,
                        "load_capacity": 100,
                        "interface_type": "A",
                        "interfaces": [
                            {"id": "L1-HIGH/B", "interface_type": "A", "role": "bottom"},
                            {"id": "L1-HIGH/T", "interface_type": "A", "role": "top"},
                        ],
                    },
                    {
                        "id": "L2-OVER",
                        "name": "高层超载构件",
                        "level": 2,
                        "self_weight": 50,
                        "load_capacity": 40,
                        "interface_type": "A",
                        "weak_interface_id": "L2-OVER/B",
                        "interfaces": [
                            {"id": "L2-OVER/B", "interface_type": "A", "role": "bottom"},
                            {"id": "L2-OVER/T", "interface_type": "A", "role": "top"},
                        ],
                    },
                ],
            },
            "base_supports": {
                "base_supports": [
                    {"id": "B-LOW", "interface_id": "B-LOW/I", "interface_type": "A"},
                    {"id": "B-HIGH", "interface_id": "B-HIGH/I", "interface_type": "A"},
                ]
            },
            "initial_assembly": {
                "active_component_ids": ["L1-LOW", "L2-UPPER", "L1-HIGH"],
                "connections": [
                    {
                        "id": "CN-UPPER-LOW",
                        "upper_component_id": "L2-UPPER",
                        "upper_interface_id": "L2-UPPER/B",
                        "lower_component_id": "L1-LOW",
                        "lower_interface_id": "L1-LOW/T",
                        "interface_type": "A",
                    }
                ],
                "support_contacts": [
                    {
                        "id": "SC-LOW",
                        "support_id": "B-LOW",
                        "base_interface_id": "B-LOW/I",
                        "component_id": "L1-LOW",
                        "component_interface_id": "L1-LOW/B",
                        "interface_type": "A",
                    },
                    {
                        "id": "SC-HIGH",
                        "support_id": "B-HIGH",
                        "base_interface_id": "B-HIGH/I",
                        "component_id": "L1-HIGH",
                        "component_interface_id": "L1-HIGH/B",
                        "interface_type": "A",
                    },
                ],
            },
            "commands": {
                "turns": [
                    {
                        "turn": 1,
                        "instructions": [
                            {"seq": 1, "op": "cut_edge", "edge_id": "SC-LOW"},
                            {
                                "seq": 2,
                                "op": "add",
                                "component_id": "L2-OVER",
                                "attachment": {
                                    "edge_id": "CN-OVER-HIGH",
                                    "attachment_type": "connection",
                                    "lower_component_id": "L1-HIGH",
                                    "lower_interface_id": "L1-HIGH/T",
                                    "component_interface_id": "L2-OVER/B",
                                    "interface_type": "A",
                                },
                            },
                        ],
                    }
                ]
            },
        }

    def test_multiple_sources_propagate_low_level_first(self) -> None:
        report = report_from_docs(self._docs())
        collapse = report["ledger"][0]["collapse"]
        self.assertEqual(collapse["source_count"], 2)
        self.assertEqual(
            collapse["collapsed_component_ids"],
            ["L1-LOW", "L2-UPPER", "L2-OVER"],
        )
        self.assertEqual(collapse["sequence"][0]["root_cause_type"], "SUPPORT_PATH_CUT")
        self.assertIn("SUPPORT_PATH_CUT", collapse["sequence"][1]["attribution_types"])
        self.assertEqual(collapse["sequence"][2]["root_cause_type"], "INTERFACE_OVERLOAD")
        self.assertEqual([source["component_id"] for source in collapse["sources"]], ["L1-LOW", "L2-OVER"])


class CliSmokeTests(unittest.TestCase):
    def test_run_cli_writes_report(self) -> None:
        from stand_planner.cli import main

        docs = build_sample_documents()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("components", "base_supports", "initial_assembly", "commands"):
                path = root / f"{name}.json"
                path.write_text(json.dumps(docs[name], ensure_ascii=False), encoding="utf-8")
            output = root / "report.json"
            code = main(
                [
                    "run",
                    "--components",
                    str(root / "components.json"),
                    "--base-supports",
                    str(root / "base_supports.json"),
                    "--assembly",
                    str(root / "initial_assembly.json"),
                    "--commands",
                    str(root / "commands.json"),
                    "--output",
                    str(output),
                ]
            )
            self.assertEqual(code, 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(report["ledger"]), 4)
            self.assertTrue(all(entry["incremental"]["check"]["matched"] for entry in report["ledger"]))


if __name__ == "__main__":
    unittest.main()
