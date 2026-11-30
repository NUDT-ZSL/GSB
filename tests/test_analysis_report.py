from __future__ import annotations

import json
import unittest
from pathlib import Path

from mcts_workbench import SearchConfig, load_game, run_search
from mcts_workbench.analysis import (
    budget_scan,
    repeatability_check,
)
from mcts_workbench.report import build_report, game_fingerprint

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "mini_tactics.json"


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.game = load_game(SAMPLE)
        cls.config = SearchConfig(64, 4, 20261201)

    def test_repeatability_checks_all_bitwise_fields(self) -> None:
        analysis = repeatability_check(self.game, self.config, repeats=3)
        self.assertTrue(analysis["strict_bitwise_equal"])
        self.assertTrue(all(analysis["checks"].values()))
        self.assertEqual(len(analysis["runs"]), 3)
        self.assertEqual(
            len({run["signature_digest"] for run in analysis["runs"]}), 1
        )

    def test_budget_scan_reports_threshold_and_cause_evidence(self) -> None:
        scan = budget_scan(
            self.game,
            self.config,
            [8, 16, 24, 32, 48, 64, 96, 128, 192, 256],
        )
        self.assertEqual(len(scan["snapshots"]), 10)
        self.assertTrue(scan["transitions"])
        for transition in scan["transitions"]:
            self.assertLess(
                transition["threshold_low"], transition["threshold_high"]
            )
            self.assertIn(transition["cause"], {"prior", "exploration"})
            self.assertIn("root_exploration_share", transition["evidence"])
            self.assertIn("prior_rank", transition["evidence"]["new_position"])
            self.assertIn(
                "win_rate_rank", transition["evidence"]["new_position"]
            )
        self.assertTrue(
            any(transition["top_changed"] for transition in scan["transitions"])
        )

    def test_refined_scan_gives_unit_threshold(self) -> None:
        scan = budget_scan(
            self.game, self.config, [16, 24], refine=True
        )
        self.assertEqual(scan["scanned_budgets"], list(range(16, 25)))
        for transition in scan["transitions"]:
            self.assertEqual(
                transition["threshold_high"] - transition["threshold_low"], 1
            )

    def test_report_contains_required_batch_fields(self) -> None:
        result = run_search(self.game, self.config)
        repeat = repeatability_check(self.game, self.config, repeats=2)
        scan = budget_scan(self.game, self.config, [16, 32, 64])
        report = build_report(
            self.game,
            result,
            review_analysis={"repeatability": repeat, "budget_scan": scan},
            generated_at="2026-12-01T00:00:00+00:00",
        )
        self.assertEqual(report["game"]["game_id"], "mini-tactics-01")
        self.assertEqual(len(report["game"]["fingerprint_sha256"]), 64)
        self.assertEqual(report["game"]["fingerprint_sha256"], game_fingerprint(self.game))
        self.assertEqual(report["search_parameters"]["seed"], 20261201)
        self.assertEqual(
            report["recommendation"]["move"],
            result["ranking"][0]["move"],
        )
        self.assertIn("ranking", report["recommendation"])
        self.assertIn("main_variation", report)
        self.assertIn("key_branches", report)
        self.assertIn("budget_ledger", report)
        self.assertIn("review_analysis", report)
        json.dumps(report, ensure_ascii=False, allow_nan=False)

    def test_ledger_reconciles_budget(self) -> None:
        for budget in (0, 3, 7, 64):
            result = run_search(self.game, SearchConfig(budget, 3, 5))
            ledger = result["ledger"]
            self.assertEqual(ledger["assigned_total"], budget)
            self.assertEqual(ledger["completed_total"], budget)
            self.assertEqual(ledger["difference_total"], 0)
            keys = {item["key"] for item in ledger["reconciliation"]}
            self.assertIn("tie_break_decisions", keys)
            self.assertIn("expansion_cap_omissions", keys)
            self.assertIn("budget_insufficient_marks", keys)


if __name__ == "__main__":
    unittest.main()
