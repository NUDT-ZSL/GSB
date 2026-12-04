from __future__ import annotations

import json
import unittest

from solar_aggregator.engine import load_and_run
from solar_aggregator.oracle import verify_run

from tests.support import SCENARIO_ROOT, ensure_scenarios, fresh_test_dir


def setUpModule() -> None:
    ensure_scenarios()


class SimulationAndOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.runs = {}
        cls.reports = {}
        for name in ("inspection_burst", "consumer_decline"):
            result = load_and_run(SCENARIO_ROOT / name)
            cls.runs[name] = result
            cls.reports[name] = verify_run(SCENARIO_ROOT / name, result)

    def test_oracle_matches_every_tick_and_every_adjustment(self) -> None:
        for name, report in self.reports.items():
            with self.subTest(scenario=name):
                self.assertTrue(report["ok"])
                self.assertIsNone(report["first_mismatch"])
                self.assertEqual(
                    report["curve_comparison"]["max_abs_backlog_difference"], 0
                )
                self.assertEqual(
                    report["curve_comparison"]["max_abs_lag_difference"], 0
                )
                self.assertEqual(
                    report["adjustment_comparison"]["mismatch_count"], 0
                )
                self.assertEqual(report["drop_comparison"]["mismatch_count"], 0)

    def test_burst_engages_adaptive_consumer_without_degradation(self) -> None:
        result = self.runs["inspection_burst"]
        adjustments = result.ledger["adjustments"]
        inspection = [
            entry
            for entry in adjustments
            if entry["topic"] == "plant-a/inspection/image-events"
        ]
        self.assertGreaterEqual(len(inspection), 2)
        self.assertTrue(any(entry["action"] == "adjust_up" for entry in inspection))
        self.assertEqual(result.ledger["drops"], [])
        self.assertTrue(
            any(
                entry["kind"] == "consumer_control"
                for entry in result.ledger["recoveries"]
            )
        )

    def test_consumer_decline_triggers_only_lowest_level_drops(self) -> None:
        result = self.runs["consumer_decline"]
        inspection = "plant-a/inspection/image-events"
        drops = [entry for entry in result.ledger["drops"] if entry["topic"] == inspection]
        self.assertGreater(len(drops), 0)
        self.assertEqual({entry["level"] for entry in drops}, {"info"})
        self.assertGreaterEqual(min(entry["tick"] for entry in drops), 52)
        self.assertTrue(
            any(
                entry["kind"] == "degradation"
                for entry in result.ledger["recoveries"]
            )
        )
        timeline = [
            entry
            for entry in result.ledger["tick_ledger"]
            if entry["topic"] == inspection
        ]
        self.assertEqual(timeline[52]["processing_limit"], 120)
        self.assertLess(
            timeline[52]["processing_limit"],
            timeline[51]["processing_limit"],
        )

    def test_highest_level_is_never_dropped_and_reconciles(self) -> None:
        for name, result in self.runs.items():
            with self.subTest(scenario=name):
                for topic, totals in result.ledger["topic_totals"].items():
                    self.assertEqual(
                        totals["accounted_events"], totals["injected"]
                    )
                    self.assertTrue(totals["accounting_equal"])
                critical_drops = [
                    entry
                    for entry in result.ledger["drops"]
                    if entry["level"] == result.ledger["highest_level"]
                ]
                self.assertEqual(critical_drops, [])
                for topic, reconciliation in result.ledger[
                    "highest_level_reconciliation"
                ].items():
                    self.assertEqual(reconciliation["dropped"], 0)
                    self.assertEqual(
                        reconciliation["not_dropped"],
                        reconciliation["original_injected"],
                    )
                    self.assertTrue(
                        reconciliation["all_original_injected_not_dropped"]
                    )
                    self.assertEqual(
                        reconciliation["consumed"] + reconciliation["pending"],
                        reconciliation["original_injected"],
                    )

    def test_waterline_never_exceeds_topic_capacity(self) -> None:
        for name, result in self.runs.items():
            capacities = {
                entry["topic"]: entry["capacity"]
                for entry in result.topic_summary["topics"]
            }
            with self.subTest(scenario=name):
                for tick in result.curves["ticks"]:
                    for topic, values in tick["topics"].items():
                        self.assertLessEqual(values["backlog"], capacities[topic])
                self.assertEqual(
                    self.reports[name]["capacity_guard"]["violation_count"], 0
                )

    def test_adjustment_records_expose_integer_ratio_and_cooldown(self) -> None:
        result = self.runs["consumer_decline"]
        adjustments = result.ledger["adjustments"]
        self.assertTrue(adjustments)
        for entry in adjustments:
            self.assertEqual(
                entry["integer_ratio"],
                entry["ratio_numerator"] // entry["ratio_denominator"],
            )
            self.assertEqual(
                entry["ratio_denominator"], entry["old_processing_rate"]
            )
            self.assertIn("waterline_before", entry)
            self.assertIn("waterline_after", entry)
            self.assertIn("trigger_rule", entry)
        by_topic: dict[str, list[int]] = {}
        for entry in adjustments:
            by_topic.setdefault(entry["topic"], []).append(entry["tick"])
        for ticks in by_topic.values():
            for left, right in zip(ticks, ticks[1:]):
                self.assertGreaterEqual(right - left, 4)

    def test_tick_ledger_distinguishes_consumption_and_drop_reduction(self) -> None:
        result = self.runs["consumer_decline"]
        inspection = [
            entry
            for entry in result.ledger["tick_ledger"]
            if entry["topic"] == "plant-a/inspection/image-events"
        ]
        drop_ticks = [entry for entry in inspection if entry["dropped"] > 0]
        self.assertTrue(drop_ticks)
        for entry in drop_ticks:
            attribution = entry["reduction_attribution"]
            self.assertEqual(attribution["drop_effect"], -entry["dropped"])
            self.assertEqual(attribution["consumption_effect"], -entry["consumed"])
            if attribution["net_decrease_events"] > 0:
                self.assertIn("drop", attribution["decrease_sources"])

        consumption_decreases = [
            entry
            for entry in inspection
            if entry["dropped"] == 0
            and entry["reduction_attribution"]["net_decrease_from_consumption"] > 0
        ]
        self.assertTrue(consumption_decreases)
        for entry in consumption_decreases:
            self.assertIn(
                "consumption",
                entry["reduction_attribution"]["decrease_sources"],
            )

    def test_lag_is_zero_when_queue_empty_and_nonnegative_otherwise(self) -> None:
        for result in self.runs.values():
            for tick in result.curves["ticks"]:
                for values in tick["topics"].values():
                    self.assertGreaterEqual(values["lag_ticks"], 0)
                    if values["backlog"] == 0:
                        self.assertEqual(values["lag_ticks"], 0)
                        self.assertIsNone(values["oldest_pending_tick"])
                    else:
                        self.assertIsNotNone(values["oldest_pending_tick"])

    def test_same_tick_multi_topic_adjustments_are_traceable_per_topic(self) -> None:
        root = fresh_test_dir("multitopic")
        topic_template = {
            "capacity": 1000,
            "arrival_model": {"baseline_rate_per_tick": 0, "bursts": []},
            "level_weights": {"info": 9, "critical": 1},
            "payload_bytes": {"min": 10, "max": 20},
            "consumer": {
                "initial_concurrency": 1,
                "min_concurrency": 1,
                "max_concurrency": 10,
                "initial_batch": 4,
                "min_batch": 4,
                "max_batch": 40,
                "processing_limit": 400,
                "drain_target_ticks": 2,
                "processing_limit_schedule": [],
            },
            "control": {
                "hysteresis_ticks": 2,
                "drop_watermark_ratio": 0.9,
                "drop_target_ratio": 0.7,
                "recovery_ratio": 0.5,
            },
        }
        topics = []
        for name in ("plant-a/alpha", "plant-a/beta"):
            topic = {"topic": name, "kind": "test", **topic_template}
            topics.append(topic)
        config = {
            "schema_version": "1.0",
            "scenario": "multitopic",
            "seed": 1,
            "horizon_ticks": 5,
            "event_levels": {"info": 1, "critical": 4},
            "highest_level": "critical",
            "topics": topics,
        }
        scenario_dir = root / "scenario"
        scenario_dir.mkdir()
        (scenario_dir / "config.json").write_text(
            json.dumps(config, sort_keys=True), encoding="utf-8"
        )
        lines = []
        sequence = 0
        for topic_name in ("plant-a/alpha", "plant-a/beta"):
            for index in range(200):
                lines.append(
                    json.dumps(
                        {
                            "event_id": f"multi-{sequence:04d}",
                            "topic": topic_name,
                            "level": "critical" if index % 10 == 0 else "info",
                            "arrival_tick": 1,
                            "payload_bytes": 10 + index % 10,
                        },
                        sort_keys=True,
                    )
                )
                sequence += 1
        (scenario_dir / "events.jsonl").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        result = load_and_run(scenario_dir)
        report = verify_run(scenario_dir, result)
        self.assertTrue(report["ok"])
        tick_one = [
            entry for entry in result.ledger["adjustments"] if entry["tick"] == 1
        ]
        self.assertEqual(
            {entry["topic"] for entry in tick_one},
            {"plant-a/alpha", "plant-a/beta"},
        )
        for entry in tick_one:
            self.assertEqual(entry["waterline_before"], 200)
            self.assertEqual(entry["new_concurrency"], 10)
            self.assertEqual(entry["new_batch"], 40)
            self.assertEqual(
                entry["integer_ratio"],
                entry["ratio_numerator"] // entry["ratio_denominator"],
            )

    def test_degradation_drops_levels_strictly_low_to_high(self) -> None:
        root = fresh_test_dir("drop-order")
        topic = {
            "topic": "plant-a/drop-order",
            "kind": "test",
            "capacity": 100,
            "arrival_model": {"baseline_rate_per_tick": 0, "bursts": []},
            "level_weights": {"info": 1, "warning": 1, "major": 1, "critical": 1},
            "payload_bytes": {"min": 10, "max": 10},
            "consumer": {
                "initial_concurrency": 1,
                "min_concurrency": 1,
                "max_concurrency": 5,
                "initial_batch": 4,
                "min_batch": 4,
                "max_batch": 20,
                "processing_limit": 20,
                "drain_target_ticks": 2,
                "processing_limit_schedule": [],
            },
            "control": {
                "hysteresis_ticks": 2,
                "drop_watermark_ratio": 0.9,
                "drop_target_ratio": 0.5,
                "recovery_ratio": 0.3,
            },
        }
        config = {
            "schema_version": "1.0",
            "scenario": "drop-order",
            "seed": 7,
            "horizon_ticks": 3,
            "event_levels": {"info": 1, "warning": 2, "major": 3, "critical": 4},
            "highest_level": "critical",
            "topics": [topic],
        }
        scenario_dir = root / "scenario"
        scenario_dir.mkdir()
        (scenario_dir / "config.json").write_text(
            json.dumps(config, sort_keys=True), encoding="utf-8"
        )
        lines = []
        for rank, level in enumerate(("info", "warning", "major", "critical")):
            for index in range(50):
                lines.append(
                    json.dumps(
                        {
                            "event_id": f"{rank}-{level}-{index:03d}",
                            "topic": "plant-a/drop-order",
                            "level": level,
                            "arrival_tick": 0,
                            "payload_bytes": 10,
                        },
                        sort_keys=True,
                    )
                )
        (scenario_dir / "events.jsonl").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        result = load_and_run(scenario_dir)
        report = verify_run(scenario_dir, result)
        self.assertTrue(report["ok"])
        drops = result.ledger["drops"]
        self.assertEqual(
            [(entry["level"], entry["count"]) for entry in drops],
            [("info", 30), ("warning", 50), ("major", 50)],
        )
        self.assertEqual(
            [entry["severity"] for entry in drops],
            [1, 2, 3],
        )
        self.assertNotIn(
            "critical", {entry["level"] for entry in drops}
        )
        self.assertEqual(result.curves["ticks"][0]["topics"]["plant-a/drop-order"]["backlog"], 50)
        self.assertEqual(
            result.ledger["highest_level_reconciliation"]["plant-a/drop-order"][
                "not_dropped"
            ],
            50,
        )


if __name__ == "__main__":
    unittest.main()

