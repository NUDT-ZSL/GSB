from __future__ import annotations

import unittest

from manuscript_room.engine import (
    decay_factor,
    evaluate_dataset,
    half_life_monotonicity_check,
    interval_increment_factor,
    truth_check,
)
from manuscript_room.generator import generate_dataset
from manuscript_room.loader import load_dataset


class LoaderAndEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = generate_dataset(seed=42)
        self.dataset = load_dataset(self.payload)
        self.runs = evaluate_dataset(self.dataset)

    def test_loader_reports_errors_and_keeps_first_valid_metadata(self) -> None:
        codes = {error.code for error in self.dataset.errors}
        self.assertIn("conflicting_duplicate_version", codes)
        self.assertIn("unknown_topic_tag", codes)
        self.assertIn("unknown_event_version", codes)
        self.assertIn("unknown_event_topic", codes)
        self.assertIn("unknown_action_type", codes)
        self.assertIn("invalid_event_timestamp", codes)
        self.assertIn("unknown_session", codes)

        version = self.dataset.versions["V003"]
        first_record = next(
            item
            for item in self.payload["versions"]
            if item["version_id"] == "V003"
        )
        self.assertEqual(version.page_count, first_record["page_count"])
        self.assertNotEqual(version.page_count, 999)
        self.assertIn("V099", {error.version_id for error in self.dataset.errors})

    def test_alias_normalization_table(self) -> None:
        self.assertEqual(
            self.dataset.topic_aliases["源流"], "历史源流"
        )
        self.assertEqual(
            self.dataset.topic_aliases["校勘"], "版本校勘"
        )
        self.assertEqual(
            self.dataset.topic_aliases["刻工"], "刊刻工艺"
        )
        self.assertEqual(
            self.dataset.topic_aliases["译本比较"], "译注比较"
        )
        self.assertEqual(
            set(self.dataset.canonical_topics),
            {
                "刊刻工艺",
                "历史源流",
                "文本异文",
                "版本校勘",
                "译注比较",
            },
        )

    def test_decay_and_interval_increment_are_monotone(self) -> None:
        short = decay_factor(600, 300)
        long = decay_factor(600, 1200)
        self.assertLess(short, long)
        self.assertLess(short, 1.0)

        close = interval_increment_factor(10, 180)
        distant = interval_increment_factor(1000, 180)
        self.assertGreater(close, distant)
        self.assertAlmostEqual(close, 180 / 190)

        check = half_life_monotonicity_check(self.dataset)
        self.assertTrue(check["passed"])
        self.assertEqual(
            check["relation"], "larger_half_life_implies_slower_decay"
        )

    def test_preference_switch_truth_and_trajectory(self) -> None:
        first = self.runs["batch-1-history-to-translation"]
        self.assertIn("译注比较", first.dominant_topics)
        self.assertTrue(first.crossover_events)
        self.assertEqual(
            first.crossover_events[-1]["to_topic"], "译注比较"
        )
        self.assertEqual(len(first.trajectory), len(first.events))
        for step in first.trajectory:
            self.assertGreaterEqual(step["increment_factor"], 0.0)
            self.assertIn("decay_factors", step)
            self.assertAlmostEqual(
                sum(step["topic_distribution"].values()), 1.0
            )

        check = truth_check(
            first,
            self.dataset.sessions[first.session_id].truth,
            self.dataset,
        )
        self.assertTrue(check["passed"])
        second = self.runs["batch-2-late-print"]
        self.assertIn("刊刻工艺", second.dominant_topics)
        self.assertTrue(
            truth_check(
                second,
                self.dataset.sessions[second.session_id].truth,
                self.dataset,
            )["passed"]
        )

    def test_recommendation_components_and_stable_rank(self) -> None:
        run = self.runs["batch-1-history-to-translation"]
        self.assertEqual(run.recommendations[0]["version_id"], "V005")
        self.assertEqual(
            [item["version_id"] for item in run.recommendations[:3]],
            ["V005", "V011", "V004"],
        )
        ranks = [item["rank"] for item in run.recommendations]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        for item in run.recommendations:
            self.assertAlmostEqual(
                item["recommendation_score"],
                item["interest_contribution"]
                + item["similarity_contribution"],
            )
            self.assertIn("rank_scope", item)
            self.assertIn("rank_basis", item)
            self.assertIn("version_interest", item)

    def test_tie_result_is_not_forced_to_single_dominant(self) -> None:
        payload = {
            "topic_aliases": {"甲": "甲", "乙": "乙"},
            "versions": [
                {
                    "version_id": "V1",
                    "topic_tags": ["甲"],
                    "manuscript_year": 1900,
                    "page_count": 10,
                },
                {
                    "version_id": "V2",
                    "topic_tags": ["乙"],
                    "manuscript_year": 1901,
                    "page_count": 20,
                },
            ],
            "sessions": [
                {
                    "session_id": "s",
                    "started_at": "2026-01-01T00:00:00Z",
                    "initial_weights": {"甲": 0.5, "乙": 0.5},
                    "half_life_seconds": 600,
                }
            ],
            "events": [
                {
                    "event_id": "E1",
                    "session_id": "s",
                    "version_id": "V1",
                    "action_type": "view",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "topic": "甲",
                    "search_term": "甲",
                },
                {
                    "event_id": "E2",
                    "session_id": "s",
                    "version_id": "V2",
                    "action_type": "view",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "topic": "乙",
                    "search_term": "乙",
                },
            ],
            "tie_threshold": 0.05,
            "recommendation_weights": {"interest": 0.6, "similarity": 0.4},
        }
        dataset = load_dataset(payload)
        run = evaluate_dataset(dataset)["s"]
        self.assertTrue(run.is_tie)
        self.assertIsNone(run.dominant_topic)
        self.assertEqual(set(run.dominant_topics), {"甲", "乙"})

    def test_alias_chain_resolves_and_cycle_is_reported(self) -> None:
        payload = {
            "topic_aliases": {
                "A": "B",
                "B": "C",
                "C": "C",
                "D": "A",
                "E": "F",
                "F": "E",
            },
            "versions": [
                {
                    "version_id": "V1",
                    "topic_tags": ["D"],
                    "manuscript_year": 1900,
                    "page_count": 10,
                }
            ],
            "sessions": [
                {
                    "session_id": "s",
                    "started_at": "2026-01-01T00:00:00Z",
                    "initial_weights": {"D": 1},
                    "half_life_seconds": 600,
                }
            ],
            "events": [],
        }
        dataset = load_dataset(payload)
        self.assertEqual(dataset.versions["V1"].topic_tags, ("C",))
        self.assertIn("C", dataset.canonical_topics)
        self.assertIn(
            "topic_alias_cycle",
            {error.code for error in dataset.errors},
        )

    def test_invalid_duplicate_does_not_block_later_valid_entry(self) -> None:
        payload = {
            "topic_aliases": {"甲": "甲"},
            "versions": [
                {
                    "version_id": "V1",
                    "topic_tags": ["未知"],
                    "manuscript_year": 1900,
                    "page_count": 10,
                },
                {
                    "version_id": "V1",
                    "topic_tags": ["甲"],
                    "manuscript_year": 1901,
                    "page_count": 20,
                },
                {
                    "version_id": "V1",
                    "topic_tags": ["甲"],
                    "manuscript_year": 1902,
                    "page_count": 30,
                },
            ],
            "sessions": [
                {
                    "session_id": "s",
                    "started_at": "2026-01-01T00:00:00Z",
                    "initial_weights": {"甲": 1},
                    "half_life_seconds": 600,
                }
            ],
            "events": [],
        }
        dataset = load_dataset(payload)
        self.assertEqual(dataset.versions["V1"].page_count, 20)
        codes = {error.code for error in dataset.errors}
        self.assertIn("unknown_topic_tag", codes)
        self.assertIn("conflicting_duplicate_version", codes)


if __name__ == "__main__":
    unittest.main()
