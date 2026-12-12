from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from oral_generation_audit.catalog import INITIAL_CATALOG
from oral_generation_audit.common import write_json, write_jsonl
from oral_generation_audit.pipeline import run_pipeline
from oral_generation_audit.verifier import verify_output


ROOT = Path(__file__).resolve().parents[1]


def build_minimal_dataset(directory: Path) -> None:
    write_json(directory / "初始对象目录.json", INITIAL_CATALOG)
    write_jsonl(
        directory / "代次发布时刻清单.jsonl",
        [
            {"generation_id": "G001", "generation_seq": 1, "released_at": 0},
            {"generation_id": "G002", "generation_seq": 2, "released_at": 1000},
        ],
    )
    write_jsonl(
        directory / "结构变更流水.jsonl",
        [
            {
                "change_id": "CHG-000001",
                "seq": 1,
                "generation_id": "G001",
                "generation_seq": 1,
                "effective_at": 0,
                "object": "submission_batch",
                "op": "no_op",
            },
            {
                "change_id": "CHG-000002",
                "seq": 2,
                "generation_id": "G002",
                "generation_seq": 2,
                "effective_at": 1000,
                "object": "submission_batch",
                "op": "add_column",
                "column": "new_metric",
                "data_type": "INTEGER",
                "nullable": True,
            },
            {
                "change_id": "CHG-000003",
                "seq": 3,
                "generation_id": "G002",
                "generation_seq": 2,
                "effective_at": 1000,
                "object": "submission_batch",
                "op": "rename_column",
                "column": "practice_type",
                "new_name": "practice_kind",
            },
            {
                "change_id": "CHG-000004",
                "seq": 4,
                "generation_id": "G002",
                "generation_seq": 2,
                "effective_at": 1000,
                "object": "submission_batch",
                "op": "drop_column",
                "column": "legacy_channel",
            },
        ],
    )
    write_jsonl(
        directory / "提交记录.jsonl",
        [
            {
                "submission_id": "SUB-0000001",
                "batch_no": "B00001",
                "batch_seq": 1,
                "event_time": 500,
                "region_code": "NORTH",
                "practice_type": "SPEAKING",
                "level_code": "A1",
                "answer_count": 10,
                "practice_seconds": 100,
                "score_value": 90,
                "bonus_points": 0,
                "legacy_channel": "APP",
                "difficulty_tier": "A",
                "proficiency_level": 3,
                "speaking_score": 80,
                "new_metric": 100,
            },
            {
                "submission_id": "SUB-0000002",
                "batch_no": "B00001",
                "batch_seq": 1,
                "event_time": 600,
                "region_code": "NORTH",
                "practice_type": "LISTENING",
                "level_code": "A2",
                "answer_count": 20,
                "practice_seconds": 200,
                "score_value": 80,
                "bonus_points": 5,
                "legacy_channel": "WEB",
                "difficulty_tier": "B",
                "proficiency_level": 4,
                "speaking_score": 70,
                "new_metric": 200,
            },
            {
                "submission_id": "SUB-0000003",
                "batch_no": "B00001",
                "batch_seq": 1,
                "event_time": 700,
                "region_code": "SOUTH",
                "practice_type": "SPEAKING",
                "level_code": "B1",
                "answer_count": 0,
                "practice_seconds": 0,
                "score_value": 0,
                "bonus_points": 0,
                "legacy_channel": "APP",
                "difficulty_tier": "C",
                "proficiency_level": 1,
                "speaking_score": 0,
                "new_metric": 0,
            },
            {
                "submission_id": "SUB-0000004",
                "batch_no": "B00002",
                "batch_seq": 2,
                "event_time": 1200,
                "region_code": "NORTH",
                "practice_type": "SPEAKING",
                "level_code": "C1",
                "answer_count": 5,
                "practice_seconds": 50,
                "score_value": 70,
                "bonus_points": 2,
                "legacy_channel": "APP",
                "difficulty_tier": "A",
                "proficiency_level": 2,
                "speaking_score": 60,
                "new_metric": 50,
            },
        ],
    )
    write_jsonl(
        directory / "处理队列条目.jsonl",
        [
            {"queue_id": "QUE-000001", "submission_id": "SUB-0000001", "batch_no": "B00001", "enqueued_at": 510, "processed_at": 600, "status": "PROCESSED", "worker_id": "W-001", "item_count": 2, "wait_seconds": 90, "priority_level": "P1", "correspondence_ok": 1},
            {"queue_id": "QUE-000002", "submission_id": "SUB-0000002", "batch_no": "B00001", "enqueued_at": 610, "processed_at": 700, "status": "PROCESSED", "worker_id": "W-002", "item_count": 3, "wait_seconds": 90, "priority_level": "P2", "correspondence_ok": 1},
            {"queue_id": "QUE-000003", "submission_id": "SUB-0000003", "batch_no": "B00001", "enqueued_at": 710, "processed_at": 800, "status": "PROCESSED", "worker_id": "W-001", "item_count": 1, "wait_seconds": 90, "priority_level": "P3", "correspondence_ok": 1},
            {"queue_id": "QUE-000004", "submission_id": "SUB-0000004", "batch_no": "B00002", "enqueued_at": 1210, "processed_at": None, "status": "FAILED", "worker_id": "W-003", "item_count": 1, "wait_seconds": 120, "priority_level": "P0", "correspondence_ok": 0},
            {"queue_id": "QUE-000005", "submission_id": "SUB-99999999", "batch_no": "B00009", "enqueued_at": 900, "processed_at": 1000, "status": "PROCESSED", "worker_id": "W-004", "item_count": 9, "wait_seconds": 100, "priority_level": "P1", "correspondence_ok": 0},
        ],
    )
    queries = [
        {
            "query_id": "Q-FUTURE-ADD",
            "accepted_at": 500,
            "object": "submission_batch",
            "group_by": ["region_code"],
            "aggregations": [{"function": "COUNT", "column": "*", "alias": "record_count"}, {"function": "SUM", "column": "new_metric", "alias": "new_sum"}],
        },
        {
            "query_id": "Q-BOUNDARY-NEW",
            "accepted_at": 1000,
            "object": "submission_batch",
            "group_by": ["region_code"],
            "aggregations": [
                {"function": "COUNT", "column": "*", "alias": "record_count"},
                {"function": "SUM", "column": "new_metric", "alias": "new_sum"},
                {"function": "SUM", "column": "bonus_points", "alias": "bonus_sum"},
            ],
            "order_by": [{"column": "region_code", "direction": "asc"}],
        },
        {
            "query_id": "Q-OLD-RENAME",
            "accepted_at": 1000,
            "object": "submission_batch",
            "group_by": ["practice_type"],
            "aggregations": [{"function": "COUNT", "column": "*", "alias": "record_count"}],
        },
        {
            "query_id": "Q-NEW-RENAME",
            "accepted_at": 1000,
            "object": "submission_batch",
            "group_by": ["practice_kind"],
            "aggregations": [{"function": "COUNT", "column": "*", "alias": "record_count"}],
            "order_by": [{"column": "practice_kind", "direction": "asc"}],
        },
        {
            "query_id": "Q-DROPPED",
            "accepted_at": 1000,
            "object": "submission_batch",
            "group_by": ["legacy_channel"],
            "aggregations": [{"function": "COUNT", "column": "*", "alias": "record_count"}],
        },
        {
            "query_id": "Q-EMPTY",
            "accepted_at": 1000,
            "object": "submission_batch",
            "group_by": ["region_code"],
            "aggregations": [{"function": "COUNT", "column": "*", "alias": "record_count"}],
            "filters": [{"column": "region_code", "op": "=", "value": "NO_SUCH_REGION"}],
        },
    ]
    write_jsonl(directory / "查询请求清单.jsonl", queries)


class MinimalContractTests(unittest.TestCase):
    def test_boundary_tie_rename_drop_join_zero_and_empty(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            input_dir = Path(temporary) / "input"
            output_dir = Path(temporary) / "output"
            input_dir.mkdir()
            build_minimal_dataset(input_dir)
            metrics = run_pipeline(input_dir, output_dir)
            report = verify_output(output_dir, input_dir, reference_sample=0)
            self.assertTrue(report["ok"], json.dumps(report["failed_checks"], ensure_ascii=False, indent=2))
            self.assertTrue(metrics["all_three_resource_combinations_ok"])

            decisions = {}
            for line in (output_dir / "adjudications.jsonl").read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                decisions[record["query_id"]] = record

            self.assertEqual(decisions["Q-FUTURE-ADD"]["bound_generation_seq"], 1)
            self.assertEqual(decisions["Q-FUTURE-ADD"]["status"], "rejected")
            self.assertEqual(decisions["Q-FUTURE-ADD"]["decision_category"], "E_COLUMN_NOT_YET_ADDED")
            self.assertEqual(decisions["Q-FUTURE-ADD"]["blocking_change_id"], "CHG-000002")

            for query_id, category, change_id in [
                ("Q-OLD-RENAME", "E_COLUMN_RENAMED_OLD_NAME", "CHG-000003"),
                ("Q-DROPPED", "E_COLUMN_DROPPED", "CHG-000004"),
            ]:
                self.assertEqual(decisions[query_id]["bound_generation_seq"], 2)
                self.assertEqual(decisions[query_id]["status"], "rejected")
                self.assertEqual(decisions[query_id]["decision_category"], category)
                self.assertEqual(decisions[query_id]["blocking_change_id"], change_id)

            self.assertEqual(decisions["Q-BOUNDARY-NEW"]["status"], "executable")
            self.assertEqual(decisions["Q-NEW-RENAME"]["status"], "executable")
            self.assertEqual(decisions["Q-EMPTY"]["status"], "executable")

            results = {}
            for line in (output_dir / "query_results.jsonl").read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                results[record["query_id"]] = record["group_rows"]

            boundary = {row["region_code"]: row for row in results["Q-BOUNDARY-NEW"]}
            self.assertEqual(set(boundary), {"NORTH", "SOUTH"})
            self.assertEqual(boundary["NORTH"]["record_count"], 2)
            self.assertEqual(boundary["NORTH"]["new_sum"], 300)
            self.assertEqual(boundary["NORTH"]["bonus_sum"], 5)
            self.assertEqual(boundary["SOUTH"]["record_count"], 1)
            self.assertEqual(boundary["SOUTH"]["new_sum"], 0)
            self.assertEqual(boundary["SOUTH"]["bonus_sum"], 0)

            renamed_groups = {row["practice_kind"]: row["record_count"] for row in results["Q-NEW-RENAME"]}
            self.assertEqual(renamed_groups, {"SPEAKING": 2, "LISTENING": 1})
            self.assertEqual(results["Q-EMPTY"], [])

            account = json.loads((output_dir / "impact_account.json").read_text(encoding="utf-8"))
            ledger_rows = [
                json.loads(line)
                for line in (output_dir / "change_impact.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            by_change = {row["change_id"]: row for row in ledger_rows}
            self.assertEqual(by_change["CHG-000002"]["blocked_request_count"], 1)
            self.assertEqual(by_change["CHG-000003"]["blocked_request_count"], 1)
            self.assertEqual(by_change["CHG-000004"]["blocked_request_count"], 1)
            self.assertEqual(account["total_blocked_requests"], 3)


if __name__ == "__main__":
    unittest.main()
