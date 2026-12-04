from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout

from solar_aggregator.cli import main
from solar_aggregator.reporting import load_diagnostic
from solar_aggregator.runner import execute_scenario

from tests.support import SCENARIO_ROOT, ensure_scenarios, fresh_test_dir, walk_bytes


def setUpModule() -> None:
    ensure_scenarios()


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = fresh_test_dir("artifacts")
        cls.scenario = SCENARIO_ROOT / "consumer_decline"
        cls.out_one = cls.root / "one"
        cls.out_two = cls.root / "two"
        cls.one = execute_scenario(cls.scenario, output_dir=cls.out_one)
        cls.two = execute_scenario(cls.scenario, output_dir=cls.out_two)

    def test_artifact_files_are_byte_stable_across_replays(self) -> None:
        self.assertEqual(walk_bytes(self.out_one), walk_bytes(self.out_two))
        manifest = json.loads((self.out_one / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["oracle_ok"])
        self.assertIn("ledger.json", manifest["files"])
        self.assertIn("diagnostics/index.json", manifest["files"])

    def test_per_topic_diagnostic_contains_curve_timeline_and_drop_list(self) -> None:
        topic = "plant-a/inspection/image-events"
        diagnostic = load_diagnostic(self.out_one, topic)
        self.assertEqual(len(diagnostic["curve"]), 150)
        self.assertGreater(len(diagnostic["adjustment_timeline"]), 0)
        self.assertGreater(len(diagnostic["drop_list"]), 0)
        self.assertEqual(
            diagnostic["drop_list"],
            [
                entry
                for entry in self.one.result.ledger["drops"]
                if entry["topic"] == topic
            ],
        )
        self.assertEqual(
            diagnostic["adjustment_timeline"],
            [
                entry
                for entry in self.one.result.ledger["adjustments"]
                if entry["topic"] == topic
            ],
        )
        self.assertNotEqual(
            diagnostic["operator_signals"]["decision_hint"], "normal"
        )

    def test_diagnose_cli_shows_all_required_views(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(
                [
                    "diagnose",
                    "--run",
                    str(self.out_one),
                    "--topic",
                    "plant-a/inspection/image-events",
                    "--every",
                    "25",
                ]
            )
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("Backlog curve", text)
        self.assertIn("Adjustment timeline", text)
        self.assertIn("Degradation drop list", text)
        self.assertIn("Highest level: critical", text)
        self.assertIn("Decision hint:", text)

    def test_run_cli_returns_success_for_oracle_match(self) -> None:
        output_dir = self.root / "cli-run"
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(
                [
                    "run",
                    "--name",
                    "inspection_burst",
                    "--scenario",
                    str(SCENARIO_ROOT / "inspection_burst"),
                    "--output",
                    str(output_dir),
                    "--checkpoint-every",
                    "0",
                ]
            )
        self.assertEqual(code, 0)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["oracle_ok"])
        self.assertEqual(payload["status"], "complete")
        self.assertTrue((output_dir / "ledger.json").exists())


if __name__ == "__main__":
    unittest.main()

