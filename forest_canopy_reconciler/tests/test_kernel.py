import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.comparison import compare_order_runs, first_field_difference
from canopy_kernel.generator import DEFAULT_SEED, generate_samples
from canopy_kernel.kernel import ReconciliationEngine
from canopy_kernel.parser import load_baseline, load_log_entries, parse_log_text


def run_with_order(baseline, entries, order, seed=DEFAULT_SEED):
    ordered = list(entries)
    if order == "reverse":
        ordered.reverse()
    elif order == "shuffle":
        random.Random(seed).shuffle(ordered)
    return ReconciliationEngine(baseline).replay(ordered)


class GeneratedSampleAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.sample_dir = Path(cls.temp_dir.name) / "samples"
        cls.paths = generate_samples(cls.sample_dir, seed=DEFAULT_SEED)
        cls.baseline = load_baseline(cls.paths["baseline"])
        cls.entries = load_log_entries(cls.paths["log"])
        cls.expected = json.loads(cls.paths["expected"].read_text(encoding="utf-8"))
        cls.result = ReconciliationEngine(cls.baseline).replay(list(cls.entries))

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def test_merged_values_match_embedded_expected(self):
        expected_by_object = {
            (record["plot_id"], record["species_id"]): record
            for record in self.expected["expected_merged_records"]
        }
        self.assertEqual(len(self.result["merged_records"]), len(expected_by_object))
        for record in self.result["merged_records"]:
            expected = expected_by_object[(record["plot_id"], record["species_id"])]
            self.assertEqual(record["status"], expected["status"])
            self.assertEqual(record["conflict_fields"], expected["conflict_fields"])
            for field_name, expected_value in expected["values"].items():
                actual_value = record["values"].get(field_name)
                self.assertEqual(
                    actual_value,
                    expected_value,
                    msg=f"{record['object_key']}.{field_name}: {actual_value!r} != {expected_value!r}",
                )

    def test_replay_relations_match_embedded_partial_order(self):
        actual_by_entry = {
            decision["entry_id"]: decision for decision in self.result["replay_decisions"]
        }
        for expected_decision in self.expected["expected_replay_relations"]:
            actual = actual_by_entry[expected_decision["entry_id"]]
            self.assertEqual(actual["relation"], expected_decision["relation"])
            self.assertIn("candidate_version_vector", actual)
            self.assertIn("current_version_vector_before", actual)

    def test_conflicts_and_manual_list_match_expected(self):
        expected_conflicts = {
            (item["plot_id"], item["species_id"], item["field_name"]): item
            for item in self.expected["expected_field_conflicts"]
        }
        self.assertEqual(len(self.result["field_conflicts"]), len(expected_conflicts))
        for conflict in self.result["field_conflicts"]:
            expected = expected_conflicts[
                (conflict["plot_id"], conflict["species_id"], conflict["field_name"])
            ]
            self.assertEqual(conflict["conflict_relation"], expected["conflict_relation"])
            self.assertEqual(len(conflict["candidates"]), len(expected["candidates"]))
            for actual_candidate, expected_candidate in zip(
                conflict["candidates"], expected["candidates"]
            ):
                for key in ("value", "site_id", "entry_id", "logical_time", "version_vector"):
                    self.assertEqual(actual_candidate[key], expected_candidate[key])
                if "delivery_count" in expected_candidate:
                    self.assertEqual(
                        actual_candidate["delivery_count"],
                        expected_candidate["delivery_count"],
                    )

        manual_keys = [
            (item["plot_id"], item["species_id"], item["field_name"])
            for item in self.result["manual_confirmations"]
        ]
        self.assertEqual(manual_keys, sorted(manual_keys))
        self.assertEqual(len(manual_keys), 2)
        for item in self.result["manual_confirmations"]:
            self.assertEqual(item["status"], "pending_manual")
            self.assertEqual(len(item["parties"]), 2)
            self.assertEqual(len(item["original_values_preserved"]), 2)

    def test_duplicate_delivery_does_not_create_extra_candidate(self):
        counts = self.result["counts"]
        self.assertEqual(counts["raw_log_deliveries"], 14)
        self.assertEqual(counts["unique_log_entries"], 12)
        self.assertEqual(counts["duplicate_delivery_groups"], 2)
        p04_health = next(
            conflict
            for conflict in self.result["field_conflicts"]
            if conflict["plot_id"] == "P04" and conflict["field_name"] == "health_grade"
        )
        self.assertEqual(p04_health["candidate_count"], 2)
        duplicated_candidate = next(
            candidate
            for candidate in p04_health["candidates"]
            if candidate["entry_id"] == "TX-P04-SP04-A-001"
        )
        self.assertEqual(duplicated_candidate["delivery_count"], 2)

    def test_value_sources_match_embedded_provenance(self):
        actual_sources = {
            (source["plot_id"], source["species_id"], source["field_name"]): source
            for source in self.result["value_sources"]
        }
        self.assertEqual(len(actual_sources), len(self.expected["expected_value_sources"]))
        for expected in self.expected["expected_value_sources"]:
            actual = actual_sources[
                (expected["plot_id"], expected["species_id"], expected["field_name"])
            ]
            for key in (
                "adopted_value",
                "source_kind",
                "site_id",
                "entry_id",
                "logical_time",
                "version_vector",
                "version_vector_relation",
                "trace_status",
            ):
                self.assertEqual(
                    actual[key],
                    expected[key],
                    msg=f"source mismatch {expected} key={key}: {actual[key]!r}",
                )

    def test_forward_reverse_and_shuffled_replay_have_identical_fields(self):
        runs = {
            order: run_with_order(self.baseline, self.entries, order)
            for order in ("input", "reverse", "shuffle")
        }
        report = compare_order_runs(runs)
        self.assertTrue(
            report["identical"],
            msg=json.dumps(report, ensure_ascii=False, indent=2, default=str),
        )
        for order, order_report in report["orders"].items():
            self.assertIsNone(order_report["first_difference"], msg=order)


class KernelSemanticTests(unittest.TestCase):
    def _entries(self, entries):
        return parse_log_text(json.dumps({"entries": entries}, ensure_ascii=False))

    def test_late_causal_predecessor_unrelated_field_is_still_preserved(self):
        entries = self._entries(
            [
                {
                    "entry_id": "E-health-newer",
                    "site_id": "A",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 2,
                    "version_vector": {"A": 2},
                    "changes": {"health_grade": "A"},
                },
                {
                    "entry_id": "E-dbh-older",
                    "site_id": "A",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"A": 1},
                    "changes": {"dbh_cm": 20.0},
                },
            ]
        )
        result = ReconciliationEngine().replay(entries)
        self.assertEqual(
            result["merged_records"][0]["values"],
            {"health_grade": "A", "dbh_cm": 20.0},
        )

    def test_disjoint_concurrent_fields_are_all_retained(self):
        entries = self._entries(
            [
                {
                    "entry_id": "A1",
                    "site_id": "A",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"A": 1, "B": 0},
                    "changes": {"dbh_cm": 21.0},
                },
                {
                    "entry_id": "B1",
                    "site_id": "B",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"A": 0, "B": 1},
                    "changes": {"crown_width_m": 5.5},
                },
            ]
        )
        result = ReconciliationEngine().replay(entries)
        record = result["merged_records"][0]
        self.assertEqual(record["values"], {"dbh_cm": 21.0, "crown_width_m": 5.5})
        self.assertEqual(result["field_conflicts"], [])
        self.assertEqual(len(result["value_sources"]), 2)

    def test_same_field_concurrent_values_both_enter_manual_list(self):
        entries = self._entries(
            [
                {
                    "entry_id": "A1",
                    "site_id": "A",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"A": 1},
                    "changes": {"dbh_cm": 26.4},
                },
                {
                    "entry_id": "B1",
                    "site_id": "B",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"B": 1},
                    "changes": {"dbh_cm": 27.1},
                },
            ]
        )
        result = ReconciliationEngine().replay(entries)
        record = result["merged_records"][0]
        self.assertIsNone(record["values"]["dbh_cm"])
        self.assertEqual(record["conflict_fields"], ["dbh_cm"])
        conflict = result["field_conflicts"][0]
        self.assertEqual([candidate["value"] for candidate in conflict["candidates"]], [26.4, 27.1])
        manual = result["manual_confirmations"][0]
        self.assertEqual(manual["field_name"], "dbh_cm")
        self.assertEqual(manual["original_values_preserved"], [26.4, 27.1])

    def test_equal_concurrent_values_are_marked_pending_source_review(self):
        entries = self._entries(
            [
                {
                    "entry_id": "A1",
                    "site_id": "A",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"A": 1},
                    "changes": {"health_grade": "B"},
                },
                {
                    "entry_id": "B1",
                    "site_id": "B",
                    "plot_id": "P",
                    "species_id": "S",
                    "logical_time": 1,
                    "version_vector": {"B": 1},
                    "changes": {"health_grade": "B"},
                },
            ]
        )
        result = ReconciliationEngine().replay(entries)
        record = result["merged_records"][0]
        self.assertEqual(record["values"]["health_grade"], "B")
        self.assertEqual(result["field_conflicts"], [])
        self.assertEqual(len(result["value_sources"]), 1)
        source = result["value_sources"][0]
        self.assertEqual(source["trace_status"], "pending_verification")
        self.assertIn("无法唯一追溯到单一日志条目", source["review_reason"])
        self.assertEqual(result["counts"]["pending_verification_sources"], 1)

    def test_first_field_difference_is_sorted_and_reported(self):
        left = {
            "merged_records": [
                {"plot_id": "P1", "species_id": "S1", "values": {"dbh_cm": 1, "health_grade": "A"}}
            ]
        }
        right = {
            "merged_records": [
                {"plot_id": "P1", "species_id": "S1", "values": {"dbh_cm": 1, "health_grade": "B"}}
            ]
        }
        difference = first_field_difference(left, right)
        self.assertIsNotNone(difference)
        self.assertEqual(difference["field_name"], "health_grade")
        self.assertEqual(difference["left_value"], "A")
        self.assertEqual(difference["right_value"], "B")


if __name__ == "__main__":
    unittest.main()
