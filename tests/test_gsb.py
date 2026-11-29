from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from gsb.adjudication import adjudicate
from gsb.engine import ReviewEngine
from gsb.errors import ModificationError, ProjectError
from gsb.generator import canonical_json, generate_project
from gsb.incremental import first_difference, incremental_review
from gsb.modifications import apply_modifications
from gsb.validation import validate_project


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_byte_identical(self) -> None:
        a = generate_project(42)
        b = generate_project(42)
        self.assertEqual(canonical_json(a), canonical_json(b))
        self.assertEqual(a["summary"], b["summary"])
        c = generate_project(43)
        self.assertNotEqual(a["summary"], c["summary"])

    def test_generated_project_validates(self) -> None:
        project = generate_project(42)
        validate_project(project)
        self.assertEqual(project["summary"][:7], "sha256:")
        self.assertEqual(project["features"]["intended_modified_turns"], [4, 8])


class AdjudicationTests(unittest.TestCase):
    def card(self, card_id: str, priority: int, **kwargs) -> dict:
        card = {
            "id": card_id,
            "priority": priority,
            "trigger": {"all": []},
            "effects": {"allow": True},
            "conflicts": [],
            "suppresses": [],
        }
        card.update(kwargs)
        return card

    def test_priority_conflict_suppresses_lower_card(self) -> None:
        result = adjudicate(
            [
                self.card("HIGH", 30, conflicts=["LOW"]),
                self.card("LOW", 10, conflicts=["HIGH"]),
            ]
        )
        self.assertTrue(result["resolved"])
        self.assertEqual([c["card_id"] for c in result["active"]], ["HIGH"])
        self.assertEqual(result["suppressed"][0]["card_id"], "LOW")

    def test_equal_priority_conflict_is_unresolved(self) -> None:
        result = adjudicate(
            [
                self.card("A", 10, conflicts=["B"]),
                self.card("B", 10, conflicts=["A"]),
            ]
        )
        self.assertFalse(result["resolved"])
        self.assertEqual(result["reason"], "equal_priority")

    def test_suppression_cycle_is_unresolved(self) -> None:
        result = adjudicate(
            [
                self.card("A", 12, suppresses=["B"]),
                self.card("B", 11, suppresses=["C"]),
                self.card("C", 10, suppresses=["A"]),
            ]
        )
        self.assertFalse(result["resolved"])
        self.assertEqual(result["reason"], "cycle")
        self.assertEqual(result["cycle"], ["A", "B", "C"])


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project(42)
        cls.engine = ReviewEngine(cls.project)
        cls.report = cls.engine.run_all()

    def test_turn_status_truth(self) -> None:
        statuses = [turn["moves"][0]["status"] for turn in self.report["turns"]]
        self.assertEqual(
            statuses,
            [
                "legal",
                "legal",
                "legal",
                "out_of_bounds",
                "rule_disallowed",
                "unknown_rule",
                "trigger_conflict",
                "legal",
                "legal",
                "legal",
            ],
        )

    def test_illegal_moves_do_not_change_state(self) -> None:
        turn4 = self.report["turns"][3]
        self.assertEqual(turn4["state_before"], turn4["state"])
        turn6 = self.report["turns"][5]
        self.assertEqual(turn6["state_before"], turn6["state"])

    def test_priority_overlap_sequence(self) -> None:
        move = self.report["turns"][1]["moves"][0]
        self.assertEqual([c["card_id"] for c in move["triggered"]], ["R_BASE", "R_PRIO_HIGH"])
        self.assertEqual(
            {item["card_id"] for item in move["suppressed"]},
            {"R_PRIO_B", "R_PRIO_C"},
        )

    def test_unknown_rule_reference_preserved(self) -> None:
        conflict = next(c for c in self.report["conflicts"] if c["turn"] == 6)
        self.assertEqual(conflict["category"], "unknown_rule")
        self.assertEqual(conflict["unknown_rule_ref"], "R_UNKNOWN_42")
        self.assertEqual(conflict["rule_ref"], "R_UNKNOWN_42")

    def test_cycle_is_unresolved(self) -> None:
        move = self.report["turns"][6]["moves"][0]
        self.assertEqual(move["status"], "trigger_conflict")
        self.assertFalse(move["adjudication"]["resolved"])
        self.assertEqual(move["adjudication"]["cycle"], ["R_CYC_A", "R_CYC_B", "R_CYC_C"])

    def test_mesh_geometry_and_volume(self) -> None:
        for mesh in self.report["meshes"]:
            self.assertGreater(mesh["vertex_count"], 0)
            self.assertGreater(mesh["face_count"], 0)
            self.assertTrue(mesh["volume_within_tolerance"])
            self.assertLessEqual(mesh["volume_error"], mesh["volume_tolerance"]["value"])
            self.assertEqual(len(mesh["aabb"]["min"]), 3)
            self.assertEqual(len(mesh["aabb"]["max"]), 3)
            self.assertGreater(mesh["volume"], 0)
            self.assertEqual(mesh["volume_tolerance"]["sampling_step"], mesh["sampling_step"])
            self.assertLessEqual(
                mesh["volume_tolerance"]["radius_min"],
                mesh["volume_tolerance"]["radius_max"],
            )

    def test_placement_overlap_and_floating(self) -> None:
        turn3 = self.report["turns"][2]["moves"][0]["placement"]
        self.assertTrue(turn3["overlap"])
        self.assertIn("C0303", turn3["overlap_cells"])
        self.assertFalse(turn3["floating"])
        turn4 = self.report["turns"][3]["moves"][0]["placement"]
        self.assertTrue(turn4["floating"])
        self.assertEqual(turn4["support_area"], 0.0)


class IncrementalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project(42)

    def test_two_card_change_only_affects_turns_4_and_8(self) -> None:
        modified = apply_modifications(self.project, self.project["modifications"])
        validate_project(modified, verify_summary=False)
        bundle = incremental_review(self.project, modified)
        incremental = bundle["incremental_report"]
        self.assertEqual(incremental["plan"]["changed_rule_cards"], ["R_T4", "R_T8"])
        self.assertEqual(incremental["plan"]["seed_turns"], [4, 8])
        self.assertEqual(incremental["replay"]["recomputed_turns"], [4, 8])
        self.assertEqual(
            incremental["replay"]["reused_turns"],
            [1, 2, 3, 5, 6, 7, 9, 10],
        )
        self.assertTrue(incremental["full_comparison"]["consistent"])
        self.assertIsNone(incremental["full_comparison"]["first_divergence"])
        self.assertEqual([item["turn"] for item in incremental["changed_turns"]], [4, 8])

    def test_move_change_propagates_state_closure(self) -> None:
        modified = apply_modifications(
            self.project,
            [
                {
                    "type": "move",
                    "turn": 1,
                    "index": 0,
                    "changes": {
                        "to_cell": "C0103",
                        "landing": self.project["board"]["cells"][3]["centroid"],
                    },
                }
            ],
        )
        validate_project(modified, verify_summary=False)
        bundle = incremental_review(self.project, modified)
        incremental = bundle["incremental_report"]
        self.assertEqual(incremental["plan"]["seed_turns"], [1])
        self.assertIn(1, incremental["replay"]["recomputed_turns"])
        self.assertIn(2, incremental["replay"]["recomputed_turns"])
        self.assertTrue(incremental["full_comparison"]["consistent"])

    def test_first_difference_reports_field(self) -> None:
        left = {"turns": [{"turn": 1, "moves": [{"legal": True}]}]}
        right = {"turns": [{"turn": 1, "moves": [{"legal": False}]}]}
        diff = first_difference(left, right)
        self.assertIsNotNone(diff)
        self.assertEqual(diff["field"], "/turns/0/moves/0/legal")
        self.assertTrue(diff["left"])
        self.assertFalse(diff["right"])

    def test_bad_modification_target_is_business_error(self) -> None:
        with self.assertRaises(ModificationError) as ctx:
            apply_modifications(
                self.project,
                [{"type": "rule", "id": "NO_SUCH_RULE", "changes": {"priority": 1}}],
            )
        self.assertEqual(ctx.exception.code, "GSB-E150")


class ValidationAndCliTests(unittest.TestCase):
    def test_invalid_project_location_and_code(self) -> None:
        project = generate_project(42)
        del project["board"]["cells"][3]["polygon"]
        with self.assertRaises(ProjectError) as ctx:
            validate_project(project)
        self.assertEqual(ctx.exception.code, "GSB-E113")
        self.assertEqual(ctx.exception.location, "/board/cells/3/polygon")

    def test_cli_invalid_project_exits_nonzero_with_stderr(self) -> None:
        project = generate_project(42)
        del project["board"]["cells"][3]["polygon"]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(project, fh)
            proc = subprocess.run(
                [sys.executable, "-m", "gsb", "review", "--project", path],
                cwd=os.path.dirname(os.path.dirname(__file__)),
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("GSB-E113", proc.stderr)
        self.assertIn("/board/cells/3/polygon", proc.stderr)

    def test_cli_selfcheck(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "gsb", "selfcheck", "--seed", "42"],
            cwd=os.path.dirname(os.path.dirname(__file__)),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
