from __future__ import annotations

import json
import math
import unittest
from collections import Counter
from pathlib import Path

from mcts_workbench import (
    InputError,
    SearchConfig,
    load_game,
    parse_game,
    run_search,
)

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "mini_tactics.json"


def tiny_game() -> dict:
    return {
        "game_id": "tiny-6",
        "title": "六分支预算测试",
        "root": {
            "id": "r",
            "children": [
                {
                    "id": f"a{index}",
                    "move": f"move-{index}",
                    "prior": prior,
                    "evaluation": evaluation,
                    "children": [
                        {
                            "id": f"a{index}-x",
                            "move": f"reply-{index}-x",
                            "prior": 0.6,
                            "evaluation": min(0.95, evaluation + 0.05),
                        },
                        {
                            "id": f"a{index}-y",
                            "move": f"reply-{index}-y",
                            "prior": 0.4,
                            "evaluation": max(0.05, evaluation - 0.05),
                        },
                    ],
                }
                for index, (prior, evaluation) in enumerate(
                    [
                        (0.30, 0.50),
                        (0.25, 0.55),
                        (0.18, 0.60),
                        (0.12, 0.45),
                        (0.09, 0.40),
                        (0.06, 0.35),
                    ]
                )
            ],
        },
    }


class EngineContractTests(unittest.TestCase):
    def test_sample_acceptance_values(self) -> None:
        game = load_game(SAMPLE)
        result = run_search(game, SearchConfig(64, 4, 20261201))
        expected = {
            "1. Nf3": (19, 11.14758600687998, 0.586715052993683),
            "1. e4": (16, 8.27889762707967, 0.517431101692479),
            "1. c4": (15, 8.682058462523234, 0.578803897501549),
            "1. d4": (8, 4.031466260895908, 0.503933282611988),
            "1. O-O": (5, 2.609168401395362, 0.521833680279072),
            "1. g4": (1, 0.319442845858187, 0.319442845858187),
        }
        self.assertEqual(result["summary"]["completed_simulations"], 64)
        self.assertEqual(result["summary"]["root_visits"], 64)
        self.assertEqual(result["ranking"][0]["move"], "1. Nf3")
        for item in result["ranking"]:
            visits, value_sum, win_rate = expected[item["move"]]
            self.assertEqual(item["visits"], visits)
            self.assertEqual(item["value_sum"], value_sum)
            self.assertEqual(item["win_rate"], win_rate)
        self.assertEqual(
            [step["node_id"] for step in result["main_variation"]["steps"]],
            ["root/c1", "root/c1/c0", "root/c1/c0/c0", "root/c1/c0/c0/c0"],
        )
        self.assertEqual(result["main_variation"]["stop_reason"], "terminal")

    def test_root_selection_events_match_candidate_visits(self) -> None:
        game = load_game(SAMPLE)
        result = run_search(game, SearchConfig(47, 4, 20261201))
        root_events = [
            event
            for event in result["trace"]["selections"]
            if event["parent_id"] == "root"
        ]
        self.assertEqual(len(root_events), 47)
        self.assertEqual(
            {event["iteration"] for event in root_events},
            set(range(1, 48)),
        )
        counts = Counter(event["selected_id"] for event in root_events)
        for candidate in result["ranking"]:
            self.assertEqual(counts[candidate["node_id"]], candidate["visits"])
        for event in root_events:
            self.assertEqual(event["parent_visits_before"], event["iteration"] - 1)
            self.assertEqual(event["tie_rule"], result["config"]["tie_rule"])

    def test_exact_budget_and_insufficient_branch_marks(self) -> None:
        game = parse_game(tiny_game())
        for budget in range(0, 13):
            result = run_search(game, SearchConfig(budget, 2, 99))
            self.assertEqual(result["summary"]["completed_simulations"], budget)
            self.assertEqual(
                sum(item["visits"] for item in result["ranking"]), budget
            )
            self.assertLessEqual(
                result["summary"]["completed_simulations"],
                result["config"]["budget"],
            )
            insufficient = [
                item
                for item in result["ranking"]
                if item["status"] == "budget_insufficient"
            ]
            self.assertEqual(len(insufficient), max(0, 6 - budget))
            self.assertEqual(
                result["ledger"]["budget_insufficient_branches"],
                len(insufficient),
            )
            if insufficient:
                active_priors = [
                    item["prior"]
                    for item in result["ranking"]
                    if item["status"] != "budget_insufficient"
                ]
                if active_priors:
                    active_min = min(active_priors)
                    for item in insufficient:
                        self.assertLessEqual(item["prior"], active_min)
                for item in insufficient:
                    self.assertEqual(item["visits"], 0)
                    self.assertIsNotNone(item["node_id"])

    def test_node_statistics_decompose_to_children(self) -> None:
        game = load_game(SAMPLE)
        result = run_search(game, SearchConfig(120, 3, 17))
        by_id = {node["node_id"]: node for node in result["trace"]["nodes"]}
        for node in result["trace"]["nodes"]:
            child_visits = sum(
                by_id[child_id]["visits"] for child_id in node["children"]
            )
            child_value = sum(
                by_id[child_id]["value_sum"] for child_id in node["children"]
            )
            self.assertEqual(node["visits"], node["direct_visits"] + child_visits)
            self.assertTrue(
                math.isclose(
                    node["value_sum"],
                    node["direct_value_sum"] + child_value,
                    rel_tol=0.0,
                    abs_tol=1e-12,
                )
            )
            if node["visits"]:
                recomputed = (
                    node["direct_value_sum"] + child_value
                ) / node["visits"]
                self.assertAlmostEqual(node["win_rate"], recomputed, places=12)
            self.assertTrue(node["decomposition"]["value_consistent"])

    def test_repeat_run_is_bitwise_identical(self) -> None:
        game = load_game(SAMPLE)
        config = SearchConfig(96, 3, 20261201)
        first = json.dumps(run_search(game, config), ensure_ascii=False, sort_keys=True)
        second = json.dumps(run_search(game, config), ensure_ascii=False, sort_keys=True)
        third = json.dumps(run_search(game, config), ensure_ascii=False, sort_keys=True)
        self.assertEqual(first, second)
        self.assertEqual(second, third)

    def test_expansion_cap_is_recorded_and_stops_pv(self) -> None:
        raw = {
            "game_id": "cap-test",
            "root": {
                "id": "root",
                "children": [
                    {
                        "id": "only",
                        "move": "only-move",
                        "prior": 1.0,
                        "evaluation": 0.5,
                        "children": [
                            {
                                "id": f"child-{index}",
                                "move": f"child-{index}",
                                "prior": 0.3 - index * 0.04,
                                "evaluation": 0.5,
                            }
                            for index in range(5)
                        ],
                    }
                ],
            },
        }
        game = parse_game(raw)
        result = run_search(game, SearchConfig(10, 2, 3))
        candidate = result["trace"]["nodes"][1]
        self.assertTrue(candidate["cap_hit"])
        self.assertEqual(candidate["omitted_children"], 3)
        self.assertEqual(result["ledger"]["truncated_expansions"], 1)
        self.assertEqual(result["ledger"]["omitted_children"], 3)
        self.assertEqual(
            result["main_variation"]["stop_reason"], "expansion_cap"
        )
        self.assertEqual(
            result["key_branches"]["thresholds"]["subtree_concentration_share"],
            0.72,
        )

    def test_generated_evidence_is_strict_json(self) -> None:
        result = run_search(
            load_game(SAMPLE), SearchConfig(30, 2, 20261201)
        )
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        decoded = json.loads(encoded)
        self.assertTrue(decoded["summary"]["strict_budget_ok"])
        self.assertTrue(decoded["summary"]["node_stats_consistent"])
        self.assertIn("recommendation_evidence", decoded)
        self.assertIn("ledger", decoded)


class InputValidationTests(unittest.TestCase):
    def test_root_candidates_require_prior(self) -> None:
        raw = tiny_game()
        del raw["root"]["children"][0]["prior"]
        with self.assertRaises(InputError):
            parse_game(raw)

    def test_duplicate_source_id_rejected(self) -> None:
        raw = tiny_game()
        raw["root"]["children"][1]["id"] = raw["root"]["children"][0]["id"]
        with self.assertRaises(InputError):
            parse_game(raw)

    def test_invalid_config_rejected(self) -> None:
        with self.assertRaises(InputError):
            SearchConfig(-1, 2, 1)
        with self.assertRaises(InputError):
            SearchConfig(10, 0, 1)
        with self.assertRaises(InputError):
            SearchConfig(10, 2, 1, c_puct=-1)

    def test_nested_prior_normalisation(self) -> None:
        game = parse_game(tiny_game())
        for child in game.root.children:
            self.assertAlmostEqual(sum(item.prior for item in child.children), 1.0)


if __name__ == "__main__":
    unittest.main()
