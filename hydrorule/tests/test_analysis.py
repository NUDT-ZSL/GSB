import unittest

from hydrorule.config import AnalysisConfig
from hydrorule.pipeline import run_analysis


def hand_dataset() -> dict:
    samples_p1 = [{"ts": ts, "value": 1.0} for ts in range(0, 7200, 300)]
    samples_p2 = [{"ts": ts, "value": 2.0} for ts in range(0, 7200, 300)]
    samples_p3 = [
        {"ts": ts, "value": None if ts in (900, 4500) else 3.0}
        for ts in range(0, 7200, 300)
        if ts not in (1500, 1800, 2100, 5100, 5400, 5700)
    ]
    return {
        "schema_version": "test",
        "sample_interval_seconds": 300,
        "window_seconds": 3600,
        "signals": {
            "P1": samples_p1,
            "P2": samples_p2,
            "P3": samples_p3,
        },
        "status_periods": [
            {"label": "abnormal", "start_ts": 0, "end_ts": 1200},
            {"label": "normal", "start_ts": 1200, "end_ts": 3600},
            {"label": "abnormal", "start_ts": 3600, "end_ts": 4800},
            {"label": "normal", "start_ts": 4800, "end_ts": 7200},
        ],
        "rules": [
            {"rule_id": "R1", "point_id": "P1", "max_triggers": None},
            {"rule_id": "R2", "point_id": "P2", "max_triggers": None},
            {"rule_id": "R3", "point_id": "P3", "max_triggers": None},
            {"rule_id": "R4", "point_id": "P1", "max_triggers": 2},
        ],
        "triggers": [
            {"trigger_id": "T1", "rule_id": "R1", "point_id": "P1",
             "start_ts": 300, "end_ts": 600},
            {"trigger_id": "T2", "rule_id": "R1", "point_id": "P1",
             "start_ts": 3900, "end_ts": 4200},
            {"trigger_id": "T3", "rule_id": "R2", "point_id": "P2",
             "start_ts": 300, "end_ts": 600},
            {"trigger_id": "T4", "rule_id": "R2", "point_id": "P2",
             "start_ts": 3900, "end_ts": 4200},
            {"trigger_id": "T5", "rule_id": "R4", "point_id": "P1",
             "start_ts": 1200, "end_ts": 1320},
            {"trigger_id": "T6", "rule_id": "R4", "point_id": "P1",
             "start_ts": 1800, "end_ts": 1920},
            {"trigger_id": "T7", "rule_id": "R4", "point_id": "P1",
             "start_ts": 2400, "end_ts": 2520},
            {"trigger_id": "T8", "rule_id": "R4", "point_id": "P1",
             "start_ts": 4800, "end_ts": 4920},
            {"trigger_id": "T9", "rule_id": "R4", "point_id": "P1",
             "start_ts": 5400, "end_ts": 5520},
        ],
    }


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.report = run_analysis(hand_dataset(), AnalysisConfig())

    def test_coverage_counts_and_rates(self):
        r1 = self.report["coverage"]["total"]["R1"]
        self.assertEqual(r1["trigger_count"], 2)
        self.assertEqual(r1["abnormal_trigger_count"], 2)
        self.assertEqual(r1["normal_trigger_count"], 0)
        self.assertEqual(r1["abnormal_covered_seconds"], 600)
        self.assertAlmostEqual(r1["coverage"], 600 / 2400)
        self.assertEqual(r1["false_alarm_rate"], 0.0)

    def test_redundant_pair_and_group(self):
        redundancy = self.report["redundancy"]
        self.assertEqual(
            [pair["rules"] for pair in redundancy["redundant_pairs"]],
            [["R1", "R2"]],
        )
        self.assertEqual(redundancy["matrix"]["R1"]["R2"], 1.0)
        group = redundancy["redundant_groups"][0]
        self.assertEqual(group["member_ids"], ["R1", "R2"])
        self.assertEqual(group["low_coverage_members"], ["R1", "R2"])

    def test_never_triggered_undeterminable(self):
        dead = self.report["never_triggered"]["never_triggered"]
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["rule_id"], "R3")
        self.assertEqual(dead[0]["classification"], "undeterminable")
        stats = {item["window_id"]: item
                 for item in dead[0]["window_signal_stats"]}
        self.assertEqual(stats["W0"]["actual_samples"], 9)
        self.assertEqual(stats["W0"]["valid_samples"], 8)

    def test_over_triggered(self):
        findings = self.report["over_triggered"]["over_triggered"]
        self.assertEqual(len(findings), 1)
        item = findings[0]
        self.assertEqual(item["rule_id"], "R4")
        self.assertEqual(item["declared_limit"], 2)
        self.assertEqual(item["total_trigger_count"], 5)
        self.assertEqual(item["min_interval_seconds"], 600)
        self.assertEqual(item["status_distribution"],
                         {"abnormal": 0, "normal": 5})

    def test_priority_order_and_actions(self):
        actions = {
            item["rule_id"]: item["action"]
            for item in self.report["priority"]["suggestions"]
        }
        self.assertEqual(actions["R3"], "fix_signal")
        self.assertEqual(actions["R4"], "lower_sensitivity")
        self.assertIn(actions["R1"], {"merge_or_retire", "tune_threshold"})
        scores = [item["priority_score"]
                  for item in self.report["priority"]["suggestions"]]
        self.assertEqual(scores, sorted(scores, reverse=True))


if __name__ == "__main__":
    unittest.main()

