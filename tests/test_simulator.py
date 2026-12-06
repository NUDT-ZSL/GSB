from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harbor_sim.engine import Simulator, compare_rules, diagnose, simulate
from harbor_sim.errors import HarborError
from harbor_sim.loader import load_rules, load_scenario, parse_rules, parse_scenario
from harbor_sim.selftest import run_selftest


SCENARIO_PATH = ROOT / "data" / "sample_scenario.json"
RULES_V1_PATH = ROOT / "data" / "rules_v1.json"
RULES_V2_PATH = ROOT / "data" / "rules_v2.json"


def rules(policy: str = "immediate", version: str | None = None):
    return parse_rules(
        {
            "version_id": version or f"test-{policy}",
            "charge_recovery_policy": policy,
            "clauses": {
                "cooldown_not_ready": f"{version or policy}-CD",
                "charge_not_ready": f"{version or policy}-CHARGE",
                "mutual_exclusion": f"{version or policy}-EXCLUSIVE",
                "dispatch_window": f"{version or policy}-DISPATCH",
                "duplicate_request": f"{version or policy}-DUPLICATE",
            },
        }
    )


def base_scenario() -> dict:
    return {
        "seed": 7,
        "scenario_id": "test",
        "units": [
            {
                "id": "u1",
                "dispatch_slots": 1,
                "skills": ["a", "b"],
            }
        ],
        "skills": [
            {
                "id": "a",
                "base_cooldown": 3,
                "max_charges": 1,
                "charge_based": False,
                "priority": 10,
            },
            {
                "id": "b",
                "base_cooldown": 3,
                "max_charges": 1,
                "charge_based": False,
                "priority": 20,
            },
        ],
        "turns": [1, 2, 3],
    }


def add_requests(data: dict, flat_requests: list[dict]) -> None:
    data["requests"] = flat_requests


class SampleAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = load_scenario(SCENARIO_PATH)
        cls.rules_v1 = load_rules(RULES_V1_PATH)
        cls.rules_v2 = load_rules(RULES_V2_PATH)

    def test_embedded_expected_selftest(self):
        result = run_selftest(self.scenario, self.rules_v1, self.rules_v2)
        self.assertTrue(result["ok"])
        self.assertEqual(result["summary"]["passed"], result["summary"]["total"])
        self.assertEqual(result["summary"]["total"], 11)

    def test_expected_covers_charge_one_shot_cap_and_shared_group(self):
        expected = self.scenario.expected
        self.assertEqual(expected["format"], "harbor-sim-expected-v1")
        self.assertEqual(
            set(expected["versions"]),
            {"legacy-immediate", "strict-next-turn"},
        )
        sample_turn = expected["versions"]["legacy-immediate"]["turns"]["1"]["pilot_alpha"]
        self.assertIn("pilot_ladder", sample_turn["skills"])
        self.assertTrue(sample_turn["skills"]["pilot_ladder"][0] is False)
        self.assertTrue(sample_turn["skills"]["tug_assist"][3] == 0)
        rejected = sample_turn["rejected"]
        self.assertTrue(
            any(item[2] == "V1-EXCLUSIVE-03" for item in rejected)
        )
        run = simulate(self.scenario, self.rules_v1)
        channel = next(
            row
            for row in run.data["frames"][0]["units"][1]["skills"]
            if row["skill"] == "channel_control"
        )
        self.assertEqual(channel["effective_cooldown"], 4)
        self.assertEqual(channel["reduction_applied"], 1)
        turn2 = run.data["frames"][1]["units"][1]["skills"]
        channel2 = next(row for row in turn2 if row["skill"] == "channel_control")
        self.assertEqual(channel2["reduction_total"], 3)
        self.assertEqual(channel2["reduction_applied"], 2)
        self.assertEqual(channel2["effective_cooldown"], 3)

    def test_difference_table_contract(self):
        comparison = compare_rules(self.scenario, self.rules_v1, self.rules_v2)
        self.assertEqual(comparison["ok"], True)
        self.assertEqual(len(comparison["rows"]), 8 * (5 + 3))
        self.assertEqual(len(comparison["differences"]), 4)
        target = next(
            row
            for row in comparison["differences"]
            if row["turn"] == 2 and row["skill"] == "pilot_ladder"
        )
        self.assertEqual(
            target["availability"],
            {"legacy-immediate": True, "strict-next-turn": False},
        )
        self.assertEqual(target["remaining_cooldown_delta"], 0)
        self.assertEqual(target["charges_delta"], -1)
        self.assertEqual(
            target["released"],
            {"legacy-immediate": True, "strict-next-turn": False},
        )

    def test_diagnose_cooldown_charge_and_preemption(self):
        cooldown = diagnose(
            self.scenario,
            self.rules_v1,
            turn=4,
            unit_id="pilot_alpha",
            skill_id="channel_control",
        )["diagnostics"][0]
        self.assertEqual(cooldown["state"], "cooldown_not_ready")
        self.assertEqual(cooldown["rule_clause"], "V1-CD-01")
        self.assertEqual(cooldown["remaining_cooldown"], 2)

        charge = diagnose(
            self.scenario,
            self.rules_v2,
            turn=2,
            unit_id="pilot_alpha",
            skill_id="pilot_ladder",
        )["diagnostics"][0]
        self.assertEqual(charge["state"], "charge_not_ready")
        self.assertEqual(charge["charges"], 0)
        self.assertEqual(charge["pending_charges"], 1)
        self.assertEqual(charge["rule_clause"], "V2-CHARGE-12")

        preempted = diagnose(
            self.scenario,
            self.rules_v1,
            turn=1,
            unit_id="pilot_alpha",
            skill_id="tug_standby",
        )["diagnostics"][0]
        self.assertEqual(preempted["state"], "preempted")
        self.assertEqual(preempted["preempted_by"], ["tug_assist"])
        self.assertEqual(preempted["contest_object"], "shared_group:tug_window")

    def test_snapshot_resume_matches_full_slice_and_rejects_version(self):
        for version in (self.rules_v1, self.rules_v2):
            full = simulate(self.scenario, version)
            for turn in [spec.turn for spec in self.scenario.turns]:
                snapshot = full.snapshot(turn)
                resumed = Simulator(self.scenario, version).resume(snapshot)
                expected_frames = [
                    frame for frame in full.data["frames"] if frame["turn"] > turn
                ]
                self.assertEqual(resumed.data["frames"], expected_frames)
        snapshot = simulate(self.scenario, self.rules_v1).snapshot(2)
        with self.assertRaises(HarborError) as caught:
            Simulator(self.scenario, self.rules_v2).resume(snapshot)
        self.assertEqual(caught.exception.code, "E_SNAPSHOT")
        self.assertEqual(caught.exception.details["snapshot_version"], "legacy-immediate")
        self.assertEqual(caught.exception.details["requested_version"], "strict-next-turn")


class SchemaTests(unittest.TestCase):
    def test_duplicate_skill_id(self):
        data = base_scenario()
        data["skills"].append(copy.deepcopy(data["skills"][0]))
        with self.assertRaises(HarborError) as caught:
            parse_scenario(data)
        error = caught.exception
        self.assertEqual(error.code, "E_SCHEMA")
        self.assertEqual(error.path, "skills[2].id")

    def test_non_positive_base_cooldown(self):
        data = base_scenario()
        data["skills"][1]["base_cooldown"] = 0
        with self.assertRaises(HarborError) as caught:
            parse_scenario(data)
        error = caught.exception
        self.assertEqual(error.code, "E_SCHEMA")
        self.assertEqual(error.path, "skills[1].base_cooldown")

    def test_undefined_reduction_source_unit(self):
        data = base_scenario()
        data["skills"][0]["reduction_sources"] = [
            {
                "id": "boost",
                "source_unit": "missing",
                "amount": 1,
                "duration_segments": 1,
            }
        ]
        with self.assertRaises(HarborError) as caught:
            parse_scenario(data)
        error = caught.exception
        self.assertEqual(error.code, "E_SCHEMA")
        self.assertEqual(
            error.path,
            "skills[0].reduction_sources[0].source_unit",
        )
        self.assertEqual(error.source_unit, "missing")

    def test_invalid_request_turn_is_schema_error(self):
        data = base_scenario()
        data["requests"] = [{"turn": 9, "unit": "u1", "skill": "a"}]
        with self.assertRaises(HarborError) as caught:
            parse_scenario(data)
        self.assertEqual(caught.exception.code, "E_SCHEMA")
        self.assertEqual(caught.exception.path, "requests[0].turn")


class AdjudicationTests(unittest.TestCase):
    def test_equal_priority_shared_group_is_conflict(self):
        data = base_scenario()
        data["units"][0]["dispatch_slots"] = 2
        data["skills"][0]["shared_group"] = "group"
        data["skills"][1]["shared_group"] = "group"
        data["skills"][0]["priority"] = 5
        data["skills"][1]["priority"] = 5
        add_requests(
            data,
            [
                {"turn": 1, "unit": "u1", "skill": "a"},
                {"turn": 1, "unit": "u1", "skill": "b"},
            ],
        )
        with self.assertRaises(HarborError) as caught:
            simulate(parse_scenario(data), rules())
        error = caught.exception
        self.assertEqual(error.code, "E_CONFLICT")
        self.assertEqual(error.details["contest_object"], "shared_group:group")
        self.assertEqual(len(error.details["contenders"]), 2)
        self.assertIn("equal top priority", error.details["priority_basis"])

    def test_equal_priority_dispatch_cutoff_is_conflict(self):
        data = base_scenario()
        data["skills"][0]["priority"] = 10
        data["skills"][1]["priority"] = 10
        add_requests(
            data,
            [
                {"turn": 1, "unit": "u1", "skill": "a"},
                {"turn": 1, "unit": "u1", "skill": "b"},
            ],
        )
        with self.assertRaises(HarborError) as caught:
            simulate(parse_scenario(data), rules())
        error = caught.exception
        self.assertEqual(error.code, "E_CONFLICT")
        self.assertEqual(error.details["contest_object"], "dispatch_window")
        self.assertEqual(
            {item["skill"] for item in error.details["contenders"]},
            {"a", "b"},
        )

    def test_priority_resolution_is_input_order_independent(self):
        data = base_scenario()
        parsed = parse_scenario(data)

        data["requests"] = [
            {"turn": 1, "unit": "u1", "skill": "a"},
            {"turn": 1, "unit": "u1", "skill": "b"},
        ]
        ordered = simulate(parse_scenario(data), rules())
        data["requests"] = [
            {"turn": 1, "unit": "u1", "skill": "b"},
            {"turn": 1, "unit": "u1", "skill": "a"},
        ]
        reversed_order = simulate(parse_scenario(data), rules())

        first = ordered.data["frames"][0]["units"][0]
        second = reversed_order.data["frames"][0]["units"][0]
        self.assertEqual(
            [item["skill"] for item in first["accepted_releases"]],
            ["b"],
        )
        self.assertEqual(
            [item["skill"] for item in second["accepted_releases"]],
            ["b"],
        )
        self.assertEqual(first["state_after"], second["state_after"])
        del parsed

    def test_rejected_request_does_not_consume_dispatch_or_change_baseline(self):
        data = {
            "seed": 1,
            "units": [
                {
                    "id": "u1",
                    "dispatch_slots": 1,
                    "skills": [
                        {"skill": "cooling", "remaining_cooldown": 2},
                        {"skill": "ready"}
                    ],
                }
            ],
            "skills": [
                {
                    "id": "cooling",
                    "base_cooldown": 3,
                    "max_charges": 1,
                    "charge_based": False,
                    "priority": 100,
                },
                {
                    "id": "ready",
                    "base_cooldown": 3,
                    "max_charges": 1,
                    "charge_based": False,
                    "priority": 1,
                },
            ],
            "turns": [1, 2],
            "requests": [
                {"turn": 1, "unit": "u1", "skill": "cooling"},
                {"turn": 1, "unit": "u1", "skill": "ready"},
                {"turn": 2, "unit": "u1", "skill": "cooling"},
            ],
        }
        run = simulate(parse_scenario(data), rules())
        turn1 = run.data["frames"][0]["units"][0]
        accepted1 = [item["skill"] for item in turn1["accepted_releases"]]
        rejected1 = [item["skill"] for item in turn1["rejected_requests"]]
        self.assertEqual(accepted1, ["ready"])
        self.assertEqual(rejected1, ["cooling"])
        after1 = {row["skill"]: row for row in turn1["state_after"]}
        self.assertEqual(after1["cooling"]["remaining_cooldown"], 1)
        self.assertEqual(after1["ready"]["remaining_cooldown"], 3)
        turn2 = run.data["frames"][1]["units"][0]
        self.assertEqual(
            [item["skill"] for item in turn2["accepted_releases"]],
            ["cooling"],
        )
        ready2 = next(row for row in turn2["skills"] if row["skill"] == "ready")
        self.assertEqual(ready2["remaining_cooldown"], 2)
        self.assertFalse(ready2["available"])


class TimingAndRuleTests(unittest.TestCase):
    def test_staggered_cooldowns_advance_independently(self):
        data = base_scenario()
        data["turns"] = [1, 2, 3, 4, 5]
        data["requests"] = [
            {"turn": 1, "unit": "u1", "skill": "a"},
            {"turn": 2, "unit": "u1", "skill": "b"},
        ]
        run = simulate(parse_scenario(data), rules())
        expected = {
            2: (2, 0),
            3: (1, 2),
            4: (0, 1),
            5: (0, 0),
        }
        for turn, (a, b) in expected.items():
            frame = run.data["frames"][turn - 1]["units"][0]
            rows = {row["skill"]: row for row in frame["skills"]}
            self.assertEqual(rows["a"]["remaining_cooldown"], a)
            self.assertEqual(rows["b"]["remaining_cooldown"], b)
            if turn == 2:
                after = {row["skill"]: row for row in frame["state_after"]}
                self.assertEqual(after["b"]["remaining_cooldown"], 3)

    def test_charge_recovery_policy_versions_differ_by_one_turn(self):
        data = {
            "seed": 2,
            "units": [
                {
                    "id": "u1",
                    "dispatch_slots": 1,
                    "skills": [
                        {
                            "skill": "charge",
                            "current_charges": 0,
                            "charge_recovery": [1, 2, 3],
                        }
                    ],
                }
            ],
            "skills": [
                {
                    "id": "charge",
                    "base_cooldown": 10,
                    "max_charges": 3,
                    "charge_based": True,
                    "reduction_cap": 0,
                }
            ],
            "turns": [1, 2, 3, 4],
        }
        scenario = parse_scenario(data)
        immediate = simulate(scenario, rules("immediate", "immediate"))
        delayed = simulate(scenario, rules("next_turn", "delayed"))
        states_immediate = []
        states_delayed = []
        for frame in immediate.data["frames"]:
            row = frame["units"][0]["skills"][0]
            states_immediate.append(
                (row["charges"], row["pending_charges"], row["charge_recovery"])
            )
        for frame in delayed.data["frames"]:
            row = frame["units"][0]["skills"][0]
            states_delayed.append(
                (row["charges"], row["pending_charges"], row["charge_recovery"])
            )
        self.assertEqual(states_immediate[0], (1, 0, [1, 2]))
        self.assertEqual(states_delayed[0], (0, 1, [1, 2]))
        self.assertEqual(states_immediate[1], (2, 0, [1]))
        self.assertEqual(states_delayed[1], (1, 1, [1]))
        self.assertEqual(states_immediate[2], (3, 0, []))
        self.assertEqual(states_delayed[2], (2, 1, []))
        self.assertEqual(states_delayed[3], (3, 0, []))

    def test_reduction_cap_and_expiry(self):
        data = {
            "seed": 3,
            "units": [
                {
                    "id": "u1",
                    "skills": [
                        {"skill": "a"},
                    ],
                }
            ],
            "skills": [
                {
                    "id": "a",
                    "base_cooldown": 6,
                    "max_charges": 1,
                    "charge_based": False,
                    "reduction_cap": 2,
                    "reduction_sources": [
                        {
                            "id": "s1",
                            "source_unit": "u1",
                            "amount": 2,
                            "duration_segments": 2,
                            "start_turn": 1,
                        },
                        {
                            "id": "s2",
                            "source_unit": "u1",
                            "amount": 2,
                            "duration_segments": 1,
                            "start_turn": 2,
                        },
                    ],
                }
            ],
            "turns": [1, 2, 3],
        }
        run = simulate(parse_scenario(data), rules())
        rows = [
            frame["units"][0]["skills"][0]
            for frame in run.data["frames"]
        ]
        self.assertEqual(rows[0]["reduction_total"], 2)
        self.assertEqual(rows[0]["effective_cooldown"], 4)
        self.assertEqual(rows[1]["reduction_total"], 4)
        self.assertEqual(rows[1]["reduction_applied"], 2)
        self.assertEqual(rows[1]["effective_cooldown"], 4)
        self.assertEqual(rows[2]["reduction_total"], 0)
        self.assertEqual(rows[2]["effective_cooldown"], 6)


if __name__ == "__main__":
    unittest.main()
