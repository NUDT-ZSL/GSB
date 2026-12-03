from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from generate_sample import build_sample
from med_explore import ExplorationConfig, ExplorationKernel, KernelError
from med_explore.matching import cold_start_prior, ranking_score, topic_match
from med_explore.models import Query, Resource


def resource(
    resource_id: str,
    signs: list[str],
    quality: float = 0.8,
    uploaded: str = "2026-12-01",
    body: str = "肝脏",
) -> dict:
    return {
        "resource_id": resource_id,
        "body_part": body,
        "signs": signs,
        "quality_score": quality,
        "uploaded_at": uploaded,
        "title": resource_id,
    }


def query(query_id: str, text: str, day: str = "2026-12-04") -> dict:
    return {"query_id": query_id, "query_text": text, "query_date": day}


class MatchingTests(unittest.TestCase):
    def test_separate_body_and_sign_matching_filters_wrong_anatomy(self) -> None:
        config = ExplorationConfig.from_mapping(
            {"display_slots": 3, "daily_exploration_budget": 0}
        )
        with ExplorationKernel(config, ":memory:") as kernel:
            resources = [
                resource("R1", ["低密度灶"]),
                resource("R2", ["低密度灶"], body="肺"),
                resource("R3", ["钙化"]),
            ]
            result = kernel.run_batch(
                resources,
                [query("Q1", "肝脏CT可见低密度灶")],
            )
        q = result["queries"][0]
        self.assertEqual([item["resource_id"] for item in q["display"]], ["R1"])
        by_id = {item["resource_id"]: item for item in q["resources"]}
        self.assertTrue(by_id["R1"]["related"])
        self.assertFalse(by_id["R2"]["related"])
        self.assertFalse(by_id["R3"]["related"])
        self.assertEqual(by_id["R1"]["matched_topics"], ["低密度灶"])
        self.assertEqual(by_id["R1"]["theme_match_score"], 1.0)
        self.assertEqual(q["uncovered_query_topics"], [])

    def test_raw_substrings_are_not_treated_as_topics(self) -> None:
        config = ExplorationConfig.from_mapping({"daily_exploration_budget": 0})
        with ExplorationKernel(config, ":memory:") as kernel:
            result = kernel.run_batch(
                [
                    resource("R1", ["低密度灶"]),
                ],
                [query("Q1", "肝门部低密度灶")],
            )
        failed = result["queries"][0]
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["errors"][0]["code"], "E_QUERY_MISSING_BODY")

    def test_single_character_canonical_name_is_not_a_query_substring(self) -> None:
        config = ExplorationConfig.from_mapping({"daily_exploration_budget": 0})
        with ExplorationKernel(config, ":memory:") as kernel:
            result = kernel.run_batch(
                [resource("R1", ["低密度灶"], body="肺")],
                [query("Q1", "肺炎患者可见低密度灶")],
            )
        failed = result["queries"][0]
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["errors"][0]["code"], "E_QUERY_MISSING_BODY")

    def test_resource_tag_is_not_matched_by_substring(self) -> None:
        config = ExplorationConfig.from_mapping({"daily_exploration_budget": 0})
        with ExplorationKernel(config, ":memory:") as kernel:
            result = kernel.run_batch(
                [resource("R1", ["低密度灶并钙化"])],
                [query("Q1", "肝脏低密度灶")],
            )
        q = result["queries"][0]
        item = next(x for x in q["resources"] if x["resource_id"] == "R1")
        self.assertFalse(item["related"])
        self.assertEqual(item["matched_signs"], [])
        self.assertEqual(q["uncovered_query_topics"], ["低密度灶"])

    def test_uncovered_query_topics_are_reported(self) -> None:
        config = ExplorationConfig.from_mapping({"daily_exploration_budget": 0})
        with ExplorationKernel(config, ":memory:") as kernel:
            result = kernel.run_batch(
                [resource("R1", ["低密度灶"])],
                [query("Q1", "肝脏低密度灶伴环形强化")],
            )
        q = result["queries"][0]
        self.assertEqual(q["uncovered_query_topics"], ["环形强化"])


class PriorTests(unittest.TestCase):
    def test_quality_and_freshness_order_cold_start_resources(self) -> None:
        config = ExplorationConfig.from_mapping(
            {
                "daily_exploration_budget": 0,
                "prior_mix": 0.25,
                "quality_weight": 0.65,
                "freshness_weight": 0.35,
                "freshness_half_life_days": 365,
            }
        )
        query_obj = Query(
            query_id="Q",
            text="肝脏低密度灶",
            query_date=date(2026, 12, 4),
            body_parts=("肝脏",),
            signs=("低密度灶",),
            mentions=(),
        )
        newer_high = Resource(
            resource_id="A",
            body_part="肝脏",
            signs=("低密度灶",),
            quality_score=0.9,
            uploaded_at=date(2026, 12, 1),
        )
        newer_low = Resource(
            resource_id="B",
            body_part="肝脏",
            signs=("低密度灶",),
            quality_score=0.6,
            uploaded_at=date(2026, 12, 1),
        )
        old_high = Resource(
            resource_id="C",
            body_part="肝脏",
            signs=("低密度灶",),
            quality_score=0.9,
            uploaded_at=date(2024, 12, 4),
        )
        scores = {}
        for item in (newer_high, newer_low, old_high):
            match = topic_match(item, query_obj, config)
            prior = cold_start_prior(item, query_obj.query_date, 0, config)
            scores[item.resource_id] = ranking_score(
                match["theme_match_score"], prior, config
            )
        self.assertGreater(scores["A"], scores["B"])
        self.assertGreater(scores["A"], scores["C"])

    def test_prior_list_and_weights_are_exposed(self) -> None:
        config = ExplorationConfig.from_mapping({"daily_exploration_budget": 0})
        with ExplorationKernel(config, ":memory:") as kernel:
            result = kernel.run_batch(
                [resource("R1", ["低密度灶"], quality=0.9)],
                [query("Q1", "肝脏低密度灶")],
            )
        q = result["queries"][0]
        self.assertEqual(len(q["prior_adjusted_resources"]), 1)
        prior = q["prior_adjusted_resources"][0]
        self.assertEqual(prior["resource_id"], "R1")
        self.assertEqual(prior["prior_weight"], config.prior_mix)
        self.assertGreater(prior["prior_score"], 0)


class BudgetAndCoverageTests(unittest.TestCase):
    def test_budget_is_never_overspent_and_stops_exploration(self) -> None:
        config = ExplorationConfig.from_mapping(
            {
                "daily_exploration_budget": 1,
                "display_slots": 3,
                "min_coverage_ratio": 0.9,
            }
        )
        resources = [
            resource("R1", ["低密度灶"], quality=0.95),
            resource("R2", ["低密度灶"], quality=0.9),
            resource("R3", ["低密度灶"], quality=0.85),
            resource("R4", ["低密度灶"], quality=0.8),
        ]
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(
                resources,
                [
                    query("Q1", "肝脏低密度灶"),
                    query("Q2", "肝脏低密度灶"),
                ],
            )
            first, second = result["queries"]
            self.assertEqual(first["exploration_slots_spent"], 1)
            self.assertEqual(first["remaining_budget"], 0.0)
            self.assertEqual(second["exploration_slots_spent"], 0)
            self.assertEqual(second["remaining_budget"], 0.0)
            self.assertFalse(any(item["is_exploration"] for item in second["display"]))
            self.assertEqual(kernel.remaining_budget("2026-12-04"), 0.0)
            self.assertEqual(kernel.store.daily_spent("2026-12-04"), 1.0)

            coverage = kernel.coverage_state()
            topic = coverage["topics"]["低密度灶"]
            self.assertEqual(topic["covered_resources"], 3)
            self.assertEqual(topic["coverage_ratio"], 0.75)
            self.assertEqual(topic["gap_ratio"], 0.25)
            self.assertTrue(
                any(
                    point["coverage_ratio"] >= 0.75
                    for point in coverage["coverage_curve"][0]["points"]
                )
            )

    def test_sufficiently_exposed_resource_cannot_consume_exploration(self) -> None:
        config = ExplorationConfig.from_mapping(
            {
                "daily_exploration_budget": 2,
                "display_slots": 3,
                "sufficient_exposure_count": 2,
            }
        )
        resources = [
            resource("W", ["低密度灶"], quality=0.99),
            resource("C1", ["低密度灶"], quality=0.8),
            resource("C2", ["低密度灶"], quality=0.7),
        ]
        history = [
            {
                "exposure_id": "H1",
                "resource_id": "W",
                "query_date": "2026-12-03",
                "position": 1,
                "clicked": False,
            },
            {
                "exposure_id": "H2",
                "resource_id": "W",
                "query_date": "2026-12-03",
                "position": 2,
                "clicked": False,
            },
        ]
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(
                resources,
                [query("Q1", "肝脏低密度灶", "2026-12-05")],
                history,
            )
        q = result["queries"][0]
        warm = next(item for item in q["display"] if item["resource_id"] == "W")
        self.assertFalse(warm["is_exploration"])
        self.assertFalse(warm["exploration_eligible"])
        self.assertEqual(q["exploration_slots_spent"], 2)

    def test_zero_budget_still_allows_relevance_competition(self) -> None:
        config = ExplorationConfig.from_mapping(
            {"daily_exploration_budget": 0, "display_slots": 2}
        )
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(
                [
                    resource("R1", ["低密度灶"], quality=0.9),
                    resource("R2", ["低密度灶"], quality=0.6),
                ],
                [query("Q1", "肝脏低密度灶")],
            )
        q = result["queries"][0]
        self.assertEqual(len(q["display"]), 2)
        self.assertEqual(q["exploration_slots_spent"], 0)
        self.assertEqual(q["remaining_budget"], 0.0)
        self.assertTrue(all(not item["is_exploration"] for item in q["display"]))


class ExplorerCase:
    def __init__(self, config: ExplorationConfig) -> None:
        self.config = config
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "kernel.db"
        self.kernel = ExplorationKernel(config, self.db_path)

    def __enter__(self) -> ExplorationKernel:
        return self.kernel

    def __exit__(self, exc_type, exc, tb) -> None:
        self.kernel.close()
        self._tmp.cleanup()


class PersistenceTests(unittest.TestCase):
    def test_restart_restores_budget_and_coverage_without_respending(self) -> None:
        config = ExplorationConfig.from_mapping(
            {
                "daily_exploration_budget": 2,
                "display_slots": 3,
            }
        )
        resources = [
            resource("R1", ["低密度灶"], quality=0.95),
            resource("R2", ["低密度灶"], quality=0.9),
            resource("R3", ["低密度灶"], quality=0.85),
        ]
        q1 = query("Q1", "肝脏低密度灶")
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "kernel.db"
            kernel = ExplorationKernel(config, db_path)
            first = kernel.run_batch(resources, [q1])
            first_query = first["queries"][0]
            first_coverage = kernel.coverage_state()
            first_events = kernel.exposure_history(resource_id="R1")
            kernel.close()

            kernel = ExplorationKernel(config, db_path)
            self.assertEqual(kernel.remaining_budget("2026-12-04"), 0.0)
            restored_coverage = kernel.coverage_state()
            self.assertEqual(
                restored_coverage["topics"], first_coverage["topics"]
            )
            replay = kernel.run_batch(resources, [q1])
            self.assertEqual(replay["queries"][0], first_query)
            self.assertEqual(len(kernel.exposure_history(resource_id="R1")), len(first_events))
            self.assertEqual(kernel.store.daily_spent("2026-12-04"), 2.0)

            new_query = query("Q2", "肝脏低密度灶")
            after_budget = kernel.run_batch(resources, [new_query])
            self.assertEqual(after_budget["queries"][0]["remaining_budget"], 0.0)
            self.assertEqual(
                after_budget["queries"][0]["exploration_slots_spent"], 0
            )
            kernel.close()

    def test_query_decision_and_attribution_are_in_sqlite(self) -> None:
        resources, queries, exposures, config_raw, _ = build_sample()
        config = ExplorationConfig.from_mapping(config_raw)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "kernel.db"
            kernel = ExplorationKernel(config, db_path)
            result = kernel.run_batch(resources, queries, exposures)
            kernel.close()
            connection = sqlite3.connect(db_path)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM query_decisions").fetchone()[0],
                5,
            )
            self.assertGreater(
                connection.execute(
                    "SELECT COUNT(*) FROM attribution_records"
                ).fetchone()[0],
                0,
            )
            history = connection.execute(
                """
                SELECT COUNT(*) FROM exposure_events
                WHERE query_date = ? AND resource_id = ?
                """,
                ("2026-12-04", "R03"),
            ).fetchone()[0]
            self.assertGreater(history, 0)
            connection.close()
        self.assertEqual(result["daily_budgets"][0]["spent"], 3.0)


class AttributionTests(unittest.TestCase):
    def test_three_attribution_categories_have_ledger_consistent_values(self) -> None:
        resources, queries, exposures, config_raw, _ = build_sample()
        config = ExplorationConfig.from_mapping(config_raw)
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(resources, queries, exposures)
            attribution = result["attribution"]
            self.assertEqual(
                set(attribution["summary"]),
                {"budget_limited", "low_topic_match", "low_position", "total"},
            )
            self.assertTrue(attribution["summary"]["budget_limited"] > 0)
            self.assertTrue(attribution["summary"]["low_topic_match"] > 0)
            self.assertTrue(attribution["summary"]["low_position"] > 0)

            by_id = {item["resource_id"]: item for item in attribution["records"]}
            low_topic = by_id["R05"]
            self.assertEqual(low_topic["category"], "low_topic_match")
            self.assertLess(low_topic["match_score"], config.relevance_floor)

            budget = by_id["R17"]
            self.assertEqual(budget["category"], "budget_limited")
            self.assertIsNone(budget["position"])
            self.assertEqual(budget["evidence"]["budget_after"], 0.0)

            position = by_id["R02"]
            self.assertEqual(position["category"], "low_position")
            self.assertEqual(position["position"], 4)
            history = kernel.exposure_history(resource_id="R02")
            self.assertEqual(history[0]["position"], position["position"])

            # Every displayed attribution position and score is read from the
            # same query's persisted evaluation or its exposure event.
            for record in attribution["records"]:
                if record["position_type"] != "exposure":
                    continue
                events = kernel.exposure_history(
                    resource_id=record["resource_id"]
                )
                self.assertTrue(
                    any(
                        event["position"] == record["position"]
                        for event in events
                    )
                )

    def test_sample_relevance_grades_are_respected(self) -> None:
        resources, queries, exposures, config_raw, _ = build_sample()
        config = ExplorationConfig.from_mapping(
            {**config_raw, "daily_exploration_budget": 0}
        )
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(resources, queries, exposures)
        for query_item, output in zip(queries["queries"], result["queries"]):
            grades = query_item["relevance_grade"]
            for evaluation in output["resources"]:
                grade = grades.get(evaluation["resource_id"], 0)
                if grade > 0:
                    self.assertTrue(
                        evaluation["related"],
                        (query_item["query_id"], evaluation["resource_id"]),
                    )
        self.assertEqual(result["queries"][0]["display"][0]["resource_id"], "R03")
        self.assertEqual(result["queries"][1]["display"][0]["resource_id"], "R08")
        self.assertEqual(result["queries"][2]["display"][0]["resource_id"], "R12")


class ValidationTests(unittest.TestCase):
    def test_invalid_budget_has_stable_error_code(self) -> None:
        with self.assertRaises(KernelError) as caught:
            ExplorationConfig.from_mapping({"daily_exploration_budget": -1})
        self.assertEqual(caught.exception.code, "E_BUDGET_INVALID")

    def test_bad_query_does_not_stop_later_queries(self) -> None:
        config = ExplorationConfig.from_mapping(
            {"daily_exploration_budget": 0, "display_slots": 1}
        )
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(
                [resource("R1", ["低密度灶"])],
                [
                    query("Q1", "肝脏CT"),
                    query("Q2", "肝脏低密度灶"),
                    query("Q3", "低密度灶"),
                    query("Q4", "肝脏低密度灶"),
                ],
            )
        first, second, third, fourth = result["queries"]
        self.assertEqual(first["errors"][0]["code"], "E_QUERY_MISSING_SIGN")
        self.assertEqual(second["status"], "ok")
        self.assertEqual(third["errors"][0]["code"], "E_QUERY_MISSING_BODY")
        self.assertEqual(fourth["status"], "ok")

    def test_bad_resource_is_skipped_but_other_resources_are_ranked(self) -> None:
        config = ExplorationConfig.from_mapping(
            {"daily_exploration_budget": 0, "display_slots": 2}
        )
        missing_signs = {
            "resource_id": "BAD1",
            "body_part": "肝脏",
            "quality_score": 0.9,
            "uploaded_at": "2026-12-01",
        }
        missing_quality = {
            "resource_id": "BAD2",
            "body_part": "肝脏",
            "signs": ["低密度灶"],
            "uploaded_at": "2026-12-01",
        }
        with ExplorerCase(config) as kernel:
            result = kernel.run_batch(
                [
                    resource("GOOD", ["低密度灶"]),
                    missing_signs,
                    missing_quality,
                ],
                [query("Q1", "肝脏低密度灶")],
            )
        q = result["queries"][0]
        self.assertEqual(q["status"], "ok")
        self.assertEqual(q["display"][0]["resource_id"], "GOOD")
        codes = {error["code"] for error in result["skipped_resources"]}
        self.assertIn("E_RESOURCE_MISSING_SIGNS", codes)
        self.assertIn("E_RESOURCE_MISSING_QUALITY", codes)


class ReproducibilityTests(unittest.TestCase):
    def test_generator_and_kernel_are_deterministic(self) -> None:
        first_sample = build_sample()
        second_sample = build_sample()
        self.assertEqual(
            json.dumps(first_sample, sort_keys=True, ensure_ascii=False),
            json.dumps(second_sample, sort_keys=True, ensure_ascii=False),
        )
        resources, queries, exposures, config_raw, _ = first_sample
        config = ExplorationConfig.from_mapping(config_raw)
        with tempfile.TemporaryDirectory() as tmp:
            outputs = []
            for name in ("one.db", "two.db"):
                kernel = ExplorationKernel(config, Path(tmp) / name)
                outputs.append(kernel.run_batch(resources, queries, exposures))
                kernel.close()
        self.assertEqual(
            json.dumps(outputs[0], sort_keys=True, ensure_ascii=False),
            json.dumps(outputs[1], sort_keys=True, ensure_ascii=False),
        )
        self.assertEqual(
            [item["display_order"] for item in outputs[0]["queries"]],
            [item["display_order"] for item in outputs[1]["queries"]],
        )


if __name__ == "__main__":
    unittest.main()
