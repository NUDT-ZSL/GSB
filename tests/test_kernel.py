from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from handover_diagnosis.acceptance import all_checks_passed
from handover_diagnosis.config import load_config
from handover_diagnosis.engine import run_diagnosis
from handover_diagnosis.generator import build_scenario
from handover_diagnosis.jsonutils import canonical_json, read_json
from handover_diagnosis.persistence import (
    load_latest_run,
    save_diagnosis,
    verify_relational_roundtrip,
)


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_byte_identical(self) -> None:
        first = build_scenario(seed=20261208)
        second = build_scenario(seed=20261208)
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertEqual([event["seq"] for event in first["events"]], list(range(1, len(first["events"]) + 1)))

    def test_fixed_skeleton_contains_required_archetypes(self) -> None:
        scenario = build_scenario(seed=20261208)
        text = canonical_json(scenario)
        for required in [
            "Q-SUMMARY-BEFORE",
            "Q-SUMMARY-AFTER",
            "Q-ROLLBACK-INSERT",
            "Q-ROLLBACK-UPDATE",
            "Q-RR-STALE-SV2",
            "T-CYC-A",
            "T-CYC-B",
            "T-CYC-C",
            "T-CHAIN-LEAF",
            "T-CHAIN-MID",
            "T-CHAIN-ROOT",
        ]:
            self.assertIn(required, text)

    def test_other_seed_keeps_same_required_event_count(self) -> None:
        default = build_scenario(seed=20261208)
        other = build_scenario(seed=999)
        self.assertEqual(len(default["events"]), len(other["events"]))
        self.assertNotEqual(canonical_json(default), canonical_json(other))


class DiagnosisKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config(PROJECT_ROOT / "data" / "handover_config.json")
        cls.stream = read_json(PROJECT_ROOT / "data" / "sample_handover_stream.json")
        cls.result = run_diagnosis(cls.stream, cls.config)

    def test_all_builtin_acceptance_checks_pass(self) -> None:
        self.assertTrue(all_checks_passed(self.result["acceptance_checks"]))
        failed = [check for check in self.result["acceptance_checks"] if not check["passed"]]
        self.assertEqual(failed, [])

    def test_duplicate_summary_is_bound_to_snapshot_commit_boundary(self) -> None:
        investigation = self.result["duplicate_investigation"]
        self.assertTrue(investigation["available"])
        self.assertEqual((investigation["before_value"], investigation["after_value"]), (1, 2))
        self.assertEqual(investigation["first_diff_barcode"], "BC-HO-001")
        self.assertEqual((investigation["before_snapshot_version"], investigation["after_snapshot_version"]), (3, 4))

    def test_visibility_reason_samples(self) -> None:
        reads = {read["request_id"]: read for read in self.result["read_results"]}

        def reason(request_id: str, barcode: str) -> str:
            check = next(item for item in reads[request_id]["row_checks"] if item["barcode"] == barcode)
            return check["reason_code"]

        self.assertEqual(reason("Q-SUMMARY-BEFORE", "BC-HO-001"), "uncommitted_write")
        self.assertEqual(reason("Q-ROLLBACK-INSERT", "BC-HO-003"), "rolled_back_write")
        self.assertEqual(reason("Q-ROLLBACK-UPDATE", "BC-HO-002"), "rolled_back_write")
        self.assertEqual(reason("Q-RR-STALE-SV2", "BC-HO-002"), "snapshot_too_old")
        self.assertTrue(all(item["snapshot_replay_match"] for item in self.result["reconciliations"]))

    def test_lock_cycle_chain_and_decisions(self) -> None:
        lock = self.result["lock_graph"]
        cycle = lock["cycles"][0]
        self.assertEqual(cycle["path"], ["T-CYC-A", "T-CYC-B", "T-CYC-C", "T-CYC-A"])
        self.assertEqual(cycle["victim_txn_id"], "T-CYC-B")

        leaf_chain = next(chain for chain in lock["wait_chains"] if chain["blocked_txn_id"] == "T-CHAIN-LEAF")
        self.assertEqual(leaf_chain["path"], ["T-CHAIN-LEAF", "T-CHAIN-MID", "T-CHAIN-ROOT"])
        self.assertEqual(leaf_chain["first_holder_id"], "T-CHAIN-MID")
        self.assertEqual(leaf_chain["root_holder_id"], "T-CHAIN-ROOT")
        self.assertTrue(all(holder["hold_duration"] >= 0 for holder in leaf_chain["holders"]))

        decisions = {decision["txn_id"]: decision["action"] for decision in lock["decisions"]}
        self.assertEqual(decisions["T-CYC-B"], "rollback_transaction")
        self.assertEqual(decisions["T-CHAIN-LEAF"], "rollback_transaction")
        self.assertEqual(decisions["T-CHAIN-MID"], "abort_statement")
        self.assertEqual(decisions["T-SHORT-WAITER"], "continue_wait")

    def test_logical_clock_has_no_wall_clock_fields(self) -> None:
        timeline_text = canonical_json(self.result["timeline"])
        self.assertNotIn("wall_clock", timeline_text)
        self.assertNotIn("datetime", timeline_text)
        self.assertEqual(self.result["meta"]["clock_kind"], "logical_event_sequence")


class PersistenceTests(unittest.TestCase):
    def test_sqlite_save_load_and_itemwise_roundtrip(self) -> None:
        config = load_config(PROJECT_ROOT / "data" / "handover_config.json")
        stream = build_scenario(seed=config["seed"], batch_id=config["batch_id"])
        result = run_diagnosis(stream, config)
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "diagnosis.db"
            run_id = save_diagnosis(db_path, result)
            self.assertEqual(run_id, result["meta"]["run_id"])

            reloaded = load_latest_run(db_path)
            self.assertIsNotNone(reloaded)
            self.assertEqual(canonical_json(reloaded), canonical_json(result))

            roundtrip = verify_relational_roundtrip(db_path, result)
            self.assertTrue(roundtrip["ok"], msg=json.dumps(roundtrip["mismatches"], ensure_ascii=False))
            self.assertEqual(roundtrip["decision_count"], len(result["lock_graph"]["decisions"]))
            self.assertEqual(
                roundtrip["visibility_detail_count"],
                sum(len(read["row_checks"]) for read in result["read_results"]),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
