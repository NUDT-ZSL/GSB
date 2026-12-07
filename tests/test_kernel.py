from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mvv_kernel.audit import AuditStore, canonical_json
from mvv_kernel.comparison import compare_manual_cases, compare_with_reference
from mvv_kernel.generator import generate_sample
from mvv_kernel.kernel import evaluate_sample, evaluate_schedule
from mvv_kernel.parser import parse_operations
from mvv_kernel.versions import visible_version_at_timestamp


def two_round_schedule():
    return parse_operations(
        {
            "transactions": [
                {
                    "tx_id": "T1",
                    "timestamp": 100,
                    "role": "PROJECT_APPROVER",
                    "application_id": "APP-RETRY",
                    "operations": [
                        {"type": "WRITE", "object_key": "APPLICATION-A"},
                        {"type": "WRITE", "object_key": "BUDGET-X"},
                        {"type": "READ", "object_key": "BUDGET-B"},
                        {"type": "READ", "object_key": "OUTPUT-Y"},
                    ],
                },
                {
                    "tx_id": "T2",
                    "timestamp": 200,
                    "role": "RECORDER",
                    "application_id": "APP-RETRY",
                    "operations": [
                        {"type": "WRITE", "object_key": "BUDGET-B"},
                        {"type": "WRITE", "object_key": "BUDGET-X"},
                        {"type": "READ", "object_key": "APPLICATION-A"},
                    ],
                },
                {
                    "tx_id": "T3",
                    "timestamp": 150,
                    "role": "FINANCE_APPROVER",
                    "application_id": "APP-RETRY",
                    "operations": [
                        {"type": "WRITE", "object_key": "OUTPUT-Y"},
                        {"type": "READ", "object_key": "BUDGET-X"},
                    ],
                },
            ],
            "schedule": [
                "T1:1",
                "T1:2",
                "T2:1",
                "T2:2",
                "T1:3",
                "T2:3",
                "T3:1",
                "T3:2",
                "T1:4",
            ],
        }
    )


class ParserTests(unittest.TestCase):
    def test_same_transaction_accesses_are_merged_and_traced(self) -> None:
        schedule = parse_operations(
            {
                "transactions": [
                    {
                        "tx_id": "T1",
                        "timestamp": 10,
                        "role": "PROJECT_MANAGER",
                        "application_id": "APP-1",
                        "operations": [
                            {"type": "READ", "object_key": "BUDGET-X"},
                            {"type": "WRITE", "object_key": "BUDGET-X"},
                            {"type": "READ", "object_key": "BUDGET-X"},
                            {"type": "WRITE", "object_key": "OUTPUT-Z"},
                        ],
                    }
                ]
            }
        )
        transaction = schedule.transactions[0]
        normalized = transaction.to_normalized_dict()
        self.assertEqual(normalized["operation_count"], 4)
        self.assertEqual(normalized["read_set"], ["BUDGET-X"])
        self.assertEqual(normalized["write_set"], ["BUDGET-X", "OUTPUT-Z"])
        self.assertEqual(normalized["access_order"], ["BUDGET-X", "OUTPUT-Z"])
        merged_budget = normalized["merged_accesses"][0]
        self.assertEqual(merged_budget["read_op_indices"], [1, 3])
        self.assertEqual(merged_budget["write_op_indices"], [2])
        self.assertEqual([op["tx_op_index"] for op in normalized["operations"]], [1, 2, 3, 4])

    def test_flat_operation_stream_preserves_global_order(self) -> None:
        text = "\n".join(
            [
                "T1|100|PROJECT_MANAGER|APP-1|R|BUDGET-1",
                "T2|120|RECORDER|APP-1|W|BUDGET-1",
                "T1|100|PROJECT_MANAGER|APP-1|W|OUTPUT-1",
                "T3|140|PROJECT_APPROVER|APP-1|R|OUTPUT-1",
            ]
        )
        schedule = parse_operations(text)
        self.assertEqual(
            [(op.schedule_index, op.tx_id, op.tx_op_index) for op in schedule.operation_order],
            [(1, "T1", 1), (2, "T2", 1), (3, "T1", 2), (4, "T3", 1)],
        )

    def test_schedule_id_is_deterministic(self) -> None:
        first = parse_operations(
            {
                "transactions": [
                    {
                        "tx_id": "T1",
                        "timestamp": 10,
                        "role": "RECORDER",
                        "operations": [{"type": "WRITE", "object_key": "OUTPUT-1"}],
                    }
                ]
            }
        )
        second = parse_operations(
            {
                "transactions": [
                    {
                        "tx_id": "T1",
                        "timestamp": 10,
                        "role": "RECORDER",
                        "operations": [{"type": "WRITE", "object_key": "OUTPUT-1"}],
                    }
                ]
            }
        )
        self.assertEqual(first.schedule_id, second.schedule_id)


class GeneratorAndDeterminismTests(unittest.TestCase):
    def test_all_fixed_seed_truth_samples(self) -> None:
        for seed in (11, 22, 33, 44, 55, 66):
            result = evaluate_sample(seed)
            self.assertTrue(result["truth_check"]["all_match"], seed)
            self.assertTrue(result["truth_check"]["final_serializable_match"], seed)
            self.assertTrue(result["reference_comparison"]["all_match"], seed)

    def test_same_seed_is_byte_for_byte_deterministic(self) -> None:
        first_sample = generate_sample(55)
        second_sample = generate_sample(55)
        self.assertEqual(first_sample.schedule.schedule_id, second_sample.schedule.schedule_id)
        self.assertEqual(
            json.dumps(
                [tx.to_normalized_dict() for tx in first_sample.schedule.transactions],
                sort_keys=True,
            ),
            json.dumps(
                [tx.to_normalized_dict() for tx in second_sample.schedule.transactions],
                sort_keys=True,
            ),
        )
        first_report = evaluate_schedule(first_sample.schedule)
        second_report = evaluate_schedule(second_sample.schedule)
        self.assertEqual(
            json.dumps(canonical_json(first_report), sort_keys=True),
            json.dumps(canonical_json(second_report), sort_keys=True),
        )


class VersionAndDependencyTests(unittest.TestCase):
    def test_multiversion_chain_and_unique_read_versions(self) -> None:
        sample = generate_sample(33)
        result = evaluate_schedule(sample.schedule)
        object_key = sample.schedule.transactions[0].write_set[0]
        chain = result["version_chains"][object_key]
        self.assertEqual([version["writer_tx"] for version in chain["versions"]], ["T1", "T2", "T4"])
        self.assertEqual([version["timestamp"] for version in chain["versions"]], [1340, 1350, 1370])
        self.assertEqual(chain["versions"][1]["write_op_count"], 2)
        self.assertEqual(chain["versions"][1]["write_tx_op_indices"], [1, 3])
        visibility = {
            row["tx_id"]: row["version_no"]
            for row in result["visibility_table"]
            if row["object_key"] == object_key
        }
        self.assertEqual(visibility, {"T2": 2, "T3": 2, "T5": 3})
        self.assertEqual(visible_version_at_timestamp(chain, 1350), 2)
        self.assertEqual(visible_version_at_timestamp(chain, 1340), 1)

    def test_direct_and_indirect_ww_edges_are_both_retained(self) -> None:
        sample = generate_sample(33)
        result = evaluate_schedule(sample.schedule)
        object_key = sample.schedule.transactions[0].write_set[0]
        ww_edges = [
            edge
            for edge in result["dependencies"]
            if edge["dependency_type"] == "WW" and edge["object_key"] == object_key
        ]
        self.assertEqual(len(ww_edges), 3)
        self.assertEqual(
            {(edge["from_tx"], edge["to_tx"], edge["direct"]) for edge in ww_edges},
            {("T1", "T2", True), ("T2", "T4", True), ("T1", "T4", False)},
        )
        indirect = next(edge for edge in ww_edges if not edge["direct"])
        self.assertEqual(indirect["intermediate_versions"], [2])
        t2_to_t4 = [edge for edge in result["dependencies"] if edge["from_tx"] == "T2" and edge["to_tx"] == "T4"]
        self.assertEqual({edge["dependency_type"] for edge in t2_to_t4}, {"RW", "WW"})
        self.assertTrue(all(edge["direct"] for edge in t2_to_t4))
        self.assertEqual(result["dependency_summary"]["direct_count"], 6)
        self.assertEqual(result["dependency_summary"]["indirect_count"], 1)

    def test_numpy_matrices_and_merged_sets(self) -> None:
        sample = generate_sample(33)
        result = evaluate_schedule(sample.schedule)
        matrix = result["matrix_statistics"]
        self.assertEqual(matrix["transaction_order"], ["T1", "T2", "T3", "T4", "T5"])
        self.assertEqual(matrix["dependency_type_matrices"]["WW"][0][1], 1)
        self.assertEqual(matrix["dependency_type_matrices"]["WW"][0][3], 1)
        self.assertEqual(matrix["statistics"]["read_count"], 4)
        self.assertEqual(matrix["statistics"]["write_count"], 4)
        self.assertEqual(matrix["statistics"]["merged_read_entries"], 3)
        self.assertEqual(matrix["statistics"]["merged_write_entries"], 3)


class CycleTests(unittest.TestCase):
    def test_cross_subject_cycle_and_canonical_rotation(self) -> None:
        sample = generate_sample(22)
        result = evaluate_schedule(sample.schedule)
        self.assertEqual(len(result["detected_cycles"]), 1)
        cycle = result["detected_cycles"][0]
        self.assertEqual(cycle["transactions"], ["T1", "T3", "T2"])
        self.assertEqual(cycle["transaction_sequence"], ["T1", "T3", "T2", "T1"])
        self.assertEqual(cycle["dependency_types"], ["WR", "WR", "WR"])
        self.assertEqual(cycle["objects"], sample.truth["expected_cycles"][0]["objects"])

    def test_multi_cycle_is_sorted_and_complete(self) -> None:
        sample = generate_sample(55)
        result = evaluate_schedule(sample.schedule)
        self.assertEqual(len(result["detected_cycles"]), 2)
        self.assertEqual(
            [cycle["min_timestamp"] for cycle in result["detected_cycles"]],
            sorted(cycle["min_timestamp"] for cycle in result["detected_cycles"]),
        )
        self.assertEqual(
            [cycle["transactions"] for cycle in result["detected_cycles"]],
            [["T1", "T2"], ["T3", "T4"]],
        )
        self.assertEqual(
            [cycle["transaction_sequence"] for cycle in result["detected_cycles"]],
            [["T1", "T2", "T1"], ["T3", "T4", "T3"]],
        )
        self.assertTrue(result["reference_comparison"]["all_match"])

    def test_primary_and_reference_components_match(self) -> None:
        sample = generate_sample(55)
        comparison = compare_with_reference(sample.schedule)
        self.assertTrue(comparison["weak_components_match"])
        self.assertEqual(
            comparison["main_weak_components"],
            [["T1", "T2"], ["T3", "T4"]],
        )

    def test_manual_branches_match(self) -> None:
        comparison = compare_manual_cases()
        self.assertTrue(comparison["all_match"])
        self.assertEqual(len(comparison["cases"]), 3)


class AdjudicationTests(unittest.TestCase):
    def test_each_cycle_rolls_back_its_lowest_priority_member(self) -> None:
        result = evaluate_sample(55)
        self.assertEqual(
            [record["tx_id"] for record in result["adjudication"]["rolled_back_transactions"]],
            ["T2", "T4"],
        )
        first_round = result["adjudication"]["rounds"][0]
        self.assertEqual(
            [record["trigger_cycle_ids"] for record in first_round["rollback_transactions"]],
            [["C0001"], ["C0002"]],
        )
        self.assertTrue(result["adjudication"]["final_serializable"])

    def test_same_timestamp_uses_role_level(self) -> None:
        result = evaluate_sample(66)
        self.assertEqual(
            [record["tx_id"] for record in result["adjudication"]["rolled_back_transactions"]],
            ["T2"],
        )
        self.assertEqual(result["adjudication"]["rolled_back_transactions"][0]["role"], "RECORDER")
        self.assertEqual(result["adjudication"]["rolled_back_transactions"][0]["role_level"], 1)

    def test_rollback_rebinds_versions_and_requires_second_round(self) -> None:
        schedule = two_round_schedule()
        result = evaluate_schedule(schedule)
        rounds = result["adjudication"]["rounds"]
        self.assertEqual(len(rounds), 2)
        self.assertEqual([record["tx_id"] for record in rounds[0]["rollback_transactions"]], ["T2"])
        self.assertEqual([record["tx_id"] for record in rounds[1]["rollback_transactions"]], ["T3"])
        self.assertEqual(
            rounds[1]["trigger_cycles"][0]["transaction_sequence"],
            ["T1", "T3", "T1"],
        )
        self.assertEqual(result["adjudication"]["final_active_tx_ids"], ["T1"])
        self.assertTrue(result["adjudication"]["final_serializable"])
        self.assertTrue(result["reference_comparison"]["all_match"])


class AuditTests(unittest.TestCase):
    def test_persist_rerun_and_query_by_application(self) -> None:
        sample = generate_sample(55)
        report = canonical_json(evaluate_schedule(sample.schedule))
        application_id = sample.schedule.application_ids[0]
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "audit.db"
            with AuditStore(db_path) as store:
                first = store.save_report(report)
                second = store.save_report(report)
                counts = store.table_counts()
                matches = store.query_by_application(application_id)
            self.assertEqual(first["status"], "inserted")
            self.assertEqual(second["status"], "unchanged")
            self.assertTrue(second["rerun_identical"])
            self.assertEqual(second["field_differences"], [])
            self.assertEqual(counts["approval_schedules"], 1)
            self.assertEqual(counts["audit_cycles"], 4)
            self.assertEqual(counts["audit_rollbacks"], 2)
            self.assertEqual(len(matches), 1)
            match = matches[0]
            self.assertEqual(match["application_id"], application_id)
            self.assertEqual(len(match["initial_conflict_cycles"]), 2)
            self.assertEqual(
                [reason["tx_id"] for reason in match["rollback_reasons"]],
                ["T2", "T4"],
            )
            self.assertEqual(
                match["rollback_reasons"][0]["trigger_cycle_ids"],
                ["C0001"],
            )
            self.assertEqual(
                match["initial_conflict_cycles"][0]["transaction_sequence"],
                ["T1", "T2", "T1"],
            )

            with AuditStore(db_path) as reopened:
                third = reopened.save_report(report)
                self.assertEqual(third["status"], "unchanged")
                self.assertEqual(third["field_differences"], [])

    def test_changed_report_is_not_allowed_to_overwrite_history(self) -> None:
        sample = generate_sample(55)
        report = canonical_json(evaluate_schedule(sample.schedule))
        altered = json.loads(json.dumps(report))
        altered["final_serializable"] = False
        altered["conclusion"] = "tampered"
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "audit.db"
            with AuditStore(db_path) as store:
                store.save_report(report)
                mismatch = store.save_report(altered)
            self.assertEqual(mismatch["status"], "mismatch")
            self.assertFalse(mismatch["rerun_identical"])
            self.assertTrue(mismatch["field_differences"])


if __name__ == "__main__":
    unittest.main()
