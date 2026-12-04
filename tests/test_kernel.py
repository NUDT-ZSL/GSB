"""Acceptance tests for the gate savepoint adjudication kernel.

Covers the eight business requirements: savepoint planning / E_SAVEPOINT
rejection, ordered execution with version provenance, reverse undo with
double-modification restore, savepoint-scoped lock release, three-view diffs,
two consecutive rollbacks, adjudication branches and deterministic
reference cross-checks / drift marking.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gatekernel.case import load_case, load_script_file  # noqa: E402
from gatekernel.engine import GateKernel  # noqa: E402
from gatekernel.errors import GateKernelError, SavepointError  # noqa: E402
from gatekernel.script import build_plan, compare_scripts  # noqa: E402
from gatekernel.verify import run_determinism, verify_case  # noqa: E402

MAIN_CASE = ROOT / "samples" / "gate_shift_case.json"
CONFLICT_CASE = ROOT / "samples" / "gate_conflict_case.json"
MODIFIED_CASE = ROOT / "samples" / "gate_shift_modified_case.json"
BAD_ROLLBACK_CASE = ROOT / "samples" / "gate_bad_rollback_case.json"
BAD_NESTING_CASE = ROOT / "samples" / "gate_bad_nesting_case.json"
MAIN_SCRIPT = ROOT / "samples" / "gate_release_script.json"
MODIFIED_SCRIPT = ROOT / "samples" / "modified" / "gate_release_script_shifted.json"


def run_kernel(case_path: Path, tmp: Path, name: str = "k") -> dict:
    case = load_case(case_path)
    kernel = GateKernel(case, tmp / f"{name}.db")
    try:
        return kernel.run()
    finally:
        kernel.close()


class TestSavepointPlan(unittest.TestCase):
    def test_main_stack_structure(self) -> None:
        plan = build_plan(load_script_file(MAIN_SCRIPT))
        by_name = {sp["name"]: sp for sp in plan["savepoints"]}
        self.assertEqual(plan["validation"], "OK")
        self.assertEqual(len(plan["savepoints"]), 5)

        outer = by_name["sp_batch"]
        self.assertIsNone(outer["parent"])
        self.assertEqual(outer["kind"], "outer")
        self.assertIsNone(outer["team"])
        self.assertEqual((outer["start_offset"], outer["end_offset"]), (1, 38))

        team_a = by_name["sp_team_a"]
        self.assertEqual(team_a["parent"], "sp_batch")
        self.assertEqual(team_a["team"], "TEAM_A")
        self.assertEqual((team_a["start_offset"], team_a["end_offset"]), (4, 14))

        team_b = by_name["sp_team_b"]
        self.assertEqual(team_b["parent"], "sp_batch")
        self.assertEqual(team_b["team"], "TEAM_B")
        self.assertEqual((team_b["start_offset"], team_b["end_offset"]), (15, 26))

        doc = by_name["sp_b_doccheck"]
        self.assertEqual(doc["parent"], "sp_team_b")
        self.assertEqual(doc["kind"], "checkpoint")
        self.assertIn(doc["instance"], team_b["children"])

        team_c = by_name["sp_team_c"]
        self.assertEqual(team_c["parent"], "sp_batch")
        self.assertEqual((team_c["start_offset"], team_c["end_offset"]), (27, 36))

        markers = {a["marker"]: a["step_id"] for a in plan["failure_annotations"]}
        self.assertEqual(markers, {"FAIL-B-CERT": "ST-25", "FAIL-C-CERT": "ST-35"})

        # Tree roots contain the outer savepoint with nested team nodes.
        self.assertEqual(len(plan["tree"]), 1)
        self.assertEqual(plan["tree"][0]["name"], "sp_batch")
        tree_names = {node["name"] for node in plan["tree"][0]["child_savepoints"]}
        self.assertEqual(tree_names, {"sp_team_a", "sp_team_b", "sp_team_c"})
        b_node = next(n for n in plan["tree"][0]["child_savepoints"] if n["name"] == "sp_team_b")
        self.assertEqual([c["name"] for c in b_node["child_savepoints"]], ["sp_b_doccheck"])

    def test_bad_rollback_target_rejected_e_savepoint(self) -> None:
        case = load_case(BAD_ROLLBACK_CASE)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(GateKernelError) as ctx:
                GateKernel(case, Path(tmp) / "bad.db")
        self.assertEqual(ctx.exception.code, "E_SAVEPOINT")
        self.assertEqual(ctx.exception.details["reason"], "ROLLBACK_TARGET_NOT_FOUND")
        self.assertTrue(ctx.exception.details["stack_unchanged"])
        with self.assertRaises(SavepointError):
            build_plan(case.script)

    def test_duplicate_active_savepoint_rejected(self) -> None:
        case = load_case(BAD_NESTING_CASE)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(GateKernelError) as ctx:
                GateKernel(case, Path(tmp) / "bad2.db")
        self.assertEqual(ctx.exception.code, "E_SAVEPOINT")
        self.assertEqual(ctx.exception.details["reason"], "SAVEPOINT_DUPLICATE")

    def test_unknown_release_and_bad_parent(self) -> None:
        with self.assertRaises(SavepointError) as ctx:
            build_plan({"steps": [
                {"id": "1", "op": "savepoint", "name": "sp_batch", "kind": "outer"},
                {"id": "2", "op": "release", "name": "sp_ghost"},
            ]})
        self.assertEqual(ctx.exception.code, "E_SAVEPOINT")
        self.assertEqual(ctx.exception.details["reason"], "SAVEPOINT_NOT_FOUND")

        with self.assertRaises(SavepointError) as ctx2:
            build_plan({"steps": [
                {"id": "1", "op": "savepoint", "name": "sp_batch", "kind": "outer"},
                {"id": "2", "op": "savepoint", "name": "sp_a", "kind": "team",
                 "team": "T", "parent": "sp_wrong"},
            ]})
        self.assertEqual(ctx2.exception.details["reason"], "ILLEGAL_NESTING")

    def test_runtime_bad_rollback_keeps_stack_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case = load_case(MAIN_CASE)
            kernel = GateKernel(case, Path(tmp) / "rt.db")
            try:
                kernel._create_savepoint({"id": "X1", "offset": 1, "op": "savepoint",
                                          "name": "sp_manual"})
                before_stack = [f["name"] for f in kernel._stack]
                with self.assertRaises(SavepointError) as ctx:
                    kernel.rollback_to("sp_missing", trigger="test", rollback_seq=1,
                                       step_id="X9", offset=99)
                self.assertEqual(ctx.exception.code, "E_SAVEPOINT")
                self.assertEqual([f["name"] for f in kernel._stack], before_stack)
                self.assertEqual(kernel.journal, [])
                self.assertEqual(kernel.lock_mgr.our_locks, {})
            finally:
                kernel.close()


class TestMainTwoRollbacks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.record = run_kernel(MAIN_CASE, cls.tmp, "main")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_final_decision_commit(self) -> None:
        self.assertEqual(self.record["outcome"]["decision"], "COMMIT")
        self.assertEqual(self.record["outcome"]["reason_code"], "EXPLICIT_COMMIT")

    def test_final_row_versions_and_preservation(self) -> None:
        appts = {row["appointment_id"]: row for row in
                 self.record["row_versions"]["final_tables"]["appointment"]}
        # Team A new rows and double-updated seed row survive with versions.
        self.assertIn("AP-A-1001", appts)
        self.assertIn("AP-A-1002", appts)
        seed_a = appts["AP-SEED-2001"]
        self.assertEqual(seed_a["row_version"], 5)
        self.assertEqual(seed_a["last_sp"], "sp_team_a")
        self.assertEqual(seed_a["appointment_status"], "READY_RELEASE")
        self.assertEqual(seed_a["seal_no"], "SL-A-8821")
        # B/C inserted rows are gone.
        for gone in ("AP-B-3001", "AP-B-3002", "AP-C-4001", "AP-C-4002"):
            self.assertNotIn(gone, appts)
        # Seed rows of rolled-back teams restored to savepoint baseline.
        seed_b = appts["AP-SEED-2002"]
        self.assertEqual((seed_b["row_version"], seed_b["last_sp"],
                          seed_b["appointment_status"]), (2, "seed", "BOOKED"))
        seed_c = appts["AP-SEED-2003"]
        self.assertEqual((seed_c["row_version"], seed_c["last_sp"],
                          seed_c["appointment_status"]), (1, "seed", "BOOKED"))
        # Outer batch row survives and gets the tail update.
        batches = {row["batch_id"]: row for row in
                   self.record["row_versions"]["final_tables"]["shift_batch"]}
        batch = batches["BATCH-20261205-SHIFT2"]
        self.assertEqual(batch["row_version"], 2)
        self.assertEqual(batch["status"], "RELEASED_PARTIAL")
        self.assertEqual(batch["verified_teams"], "TEAM_A")

    def test_two_rollback_scopes_are_disjoint_and_ordered(self) -> None:
        rbs = self.record["rollbacks"]
        self.assertEqual(len(rbs), 2)
        rb_b, rb_c = rbs
        self.assertEqual(rb_b["target_savepoint"], "sp_team_b")
        self.assertEqual(rb_c["target_savepoint"], "sp_team_c")
        self.assertEqual(rb_b["scope"]["step_ids"],
                         ["ST-20", "ST-21", "ST-22", "ST-23", "ST-24"])
        self.assertEqual(rb_c["scope"]["step_ids"],
                         ["ST-30", "ST-31", "ST-32", "ST-33", "ST-34"])
        # Reverse undo order: highest offset first.
        self.assertEqual([item["offset"] for item in rb_b["undo"]["reversed_statements"]],
                         [24, 23, 22, 21, 20])
        self.assertEqual([item["offset"] for item in rb_c["undo"]["reversed_statements"]],
                         [34, 33, 32, 31, 30])
        # Second rollback must not touch statements already handled.
        self.assertEqual(set(rb_c["scope"]["step_ids"]) &
                         set(rb_b["scope"]["step_ids"]), set())
        self.assertIn(20, rb_c["scope"]["already_undone_offsets"])
        self.assertEqual(sorted(rb_c["scope"]["already_undone_offsets"]),
                         [20, 21, 22, 23, 24])

    def test_double_modified_row_restored_to_baseline(self) -> None:
        rb_b = self.record["rollbacks"][0]
        by_offset = {item["offset"]: item for item in rb_b["undo"]["reversed_statements"]}
        self.assertTrue(by_offset[24]["double_modified"])
        self.assertEqual((by_offset[24]["version_from"], by_offset[24]["version_to"]), (4, 3))
        self.assertTrue(by_offset[23]["double_modified"])
        self.assertEqual((by_offset[23]["version_from"], by_offset[23]["version_to"]), (3, 2))
        chains = rb_b["undo"]["double_modified_rows"]
        self.assertEqual(len(chains), 1)
        chain = chains[0]["mutation_chain_in_execution_order"]
        self.assertEqual([(hop["step_id"], hop["version_before"], hop["version_after"])
                          for hop in chain],
                         [("ST-23", 2, 3), ("ST-24", 3, 4)])
        self.assertTrue(rb_b["undo"]["baseline_restore_ok"])
        seed_check = next(c for c in rb_b["undo"]["baseline_checks"]
                          if c["pk_key"] == json.dumps(["AP-SEED-2002"]))
        self.assertTrue(seed_check["match"])
        self.assertEqual((seed_check["expected_version"], seed_check["actual_version"]), (2, 2))

    def test_lock_release_and_retain_lists(self) -> None:
        rb_b = self.record["rollbacks"][0]
        released = {l["lock_id"]: l for l in rb_b["locks"]["released"]}
        self.assertEqual(set(released), {"LK-B-LANE-03", "LK-B-YARD-B01", "LK-B-CERTDOC"})
        # Descendant savepoint lock is released with the ancestor team rollback.
        self.assertEqual(released["LK-B-CERTDOC"]["owner_savepoint"], "sp_b_doccheck")
        self.assertEqual(released["LK-B-LANE-03"]["owner_savepoint"], "sp_team_b")
        retained_ids = {l["lock_id"] for l in rb_b["locks"]["retained"]}
        self.assertEqual(retained_ids, {
            "LK-BATCH-QUEUE", "LK-A-LANE-02", "LK-A-YARD-A03", "LK-A-TRUCK-T1001"})
        for lock in rb_b["locks"]["released"] + rb_b["locks"]["retained"]:
            self.assertTrue(lock["resource_key"] and lock["owner_savepoint"])

        rb_c = self.record["rollbacks"][1]
        self.assertEqual({l["lock_id"] for l in rb_c["locks"]["released"]},
                         {"LK-C-LANE-05", "LK-C-YARD-C02"})
        retained_after_c = {l["lock_id"] for l in rb_c["locks"]["retained"]}
        self.assertEqual(retained_after_c, {
            "LK-BATCH-QUEUE", "LK-A-LANE-02", "LK-A-YARD-A03", "LK-A-TRUCK-T1001"})

        # Queued external requests were granted after the releases.
        granted = {g["request_id"] for g in rb_b["locks"]["queue_granted"]}
        self.assertIn("CC-01", granted)
        granted_c = {g["request_id"] for g in rb_c["locks"]["queue_granted"]}
        self.assertIn("CC-03", granted_c)
        self.assertEqual(self.record["locks"]["waiting"], [])
        ext = {(e["session"], e["resource_key"]) for e in self.record["locks"]["external_holders"]}
        self.assertIn(("OBS-LANE-B", "GATE_LANE:LANE-03"), ext)
        self.assertIn(("OBS-LANE-C", "GATE_LANE:LANE-05"), ext)

    def test_session_view_diffs(self) -> None:
        diff_b = self.record["session_views"]["rollback_diffs"][0]["compact_diff"]
        for view in ("v_gate_view", "v_yard_view", "v_truck_view"):
            keys = diff_b[view]["disappeared"]
            self.assertIn("appointment:AP-B-3001", keys)
            self.assertIn("appointment:AP-B-3002", keys)
            restored = {item["key"]: item for item in diff_b[view]["restored"]}
            self.assertIn("appointment:AP-SEED-2002", restored)
            self.assertEqual(
                (restored["appointment:AP-SEED-2002"]["version_before"],
                 restored["appointment:AP-SEED-2002"]["version_after"]),
                (4, 2))

        diff_c = self.record["session_views"]["rollback_diffs"][1]["compact_diff"]
        for view in ("v_gate_view", "v_yard_view", "v_truck_view"):
            self.assertIn("appointment:AP-C-4001", diff_c[view]["disappeared"])
            restored = {item["key"]: item for item in diff_c[view]["restored"]}
            self.assertEqual(
                (restored["appointment:AP-SEED-2003"]["version_before"],
                 restored["appointment:AP-SEED-2003"]["version_after"]),
                (2, 1))

        # Full final views expose the retained Team A rows across all three views.
        final_views = self.record["session_views"]["final"]
        for view in ("v_gate_view", "v_yard_view", "v_truck_view"):
            ids = {row["appointment_id"] for row in final_views[view]}
            self.assertIn("AP-A-1001", ids)
            self.assertNotIn("AP-B-3001", ids)

    def test_adjudications_continue(self) -> None:
        self.assertEqual([(a["rollback_seq"], a["decision"]) for a in self.record["adjudications"]],
                         [(1, "CONTINUE_COMMIT"), (2, "CONTINUE_COMMIT")])

    def test_failure_records_carry_offset_target_reason(self) -> None:
        failures = {f["failure_id"]: f for f in self.record["failures"]}
        self.assertEqual(failures["FAIL-B-CERT"]["offset"], 25)
        self.assertEqual(failures["FAIL-B-CERT"]["target_savepoint"], "sp_team_b")
        self.assertIn("CERT_VALIDATION_FAILED", failures["FAIL-B-CERT"]["error_code"])
        self.assertEqual(failures["FAIL-C-CERT"]["offset"], 35)
        self.assertEqual(failures["FAIL-C-CERT"]["target_savepoint"], "sp_team_c")
        statuses = {s["step_id"]: s["status"] for s in self.record["execution_trace"]["step_log"]}
        self.assertEqual(statuses["ST-25"], "FAILED")
        self.assertEqual(statuses["ST-35"], "FAILED")
        self.assertEqual(statuses["ST-39"], "TERMINAL")


class TestConflictAdjudication(unittest.TestCase):
    def test_lock_conflict_forces_full_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = run_kernel(CONFLICT_CASE, Path(tmp), "conflict")
        outcome = record["outcome"]
        self.assertEqual(outcome["decision"], "ROLLBACK_ALL")
        self.assertEqual(outcome["reason_code"], "UNRESOLVED_LOCK_CONFLICT")

        verdict = record["adjudications"][0]
        conflict_evidence = next(e for e in verdict["evidence"] if e["check"] == "lock_conflict_free")
        self.assertFalse(conflict_evidence["passed"])
        unresolved = conflict_evidence["unresolved_requests"]
        self.assertEqual(unresolved[0]["session"], "OBS-LANE-CTRL")
        self.assertEqual(unresolved[0]["resource_key"], "GATE_LANE:LANE-01")
        conflicting_lock = unresolved[0]["conflicts"][0]
        self.assertEqual(conflicting_lock["lock_id"], "LK-OUTER-LANE-01")
        self.assertEqual(conflicting_lock["held_mode"], "X")

        rb = record["rollbacks"][0]
        self.assertEqual({l["lock_id"] for l in rb["locks"]["released"]}, {"LK-B-LANE-02"})
        self.assertIn("CX-02", {g["request_id"] for g in rb["locks"]["queue_granted"]})

        # Full rollback compensates the outer batch insert and releases outer lock.
        compensated = {(c["step_id"], c["action"]) for c in outcome["compensated_statements"]}
        self.assertIn(("CT-03", "DELETE_INSERTED_ROW"), compensated)
        self.assertIn("LK-OUTER-LANE-01", outcome["released_all_lock_ids"])

        # Materialized database is back to seed state only.
        appts = record["row_versions"]["final_tables"]["appointment"]
        self.assertEqual({row["appointment_id"] for row in appts},
                         {"AP-SEED-2001", "AP-SEED-2002", "AP-SEED-2003"})
        self.assertEqual(record["row_versions"]["final_tables"]["shift_batch"], [])
        statuses = {s["step_id"]: s["status"] for s in record["execution_trace"]["step_log"]}
        self.assertEqual(statuses["CT-10"], "SKIPPED")
        self.assertEqual(statuses["CT-13"], "SKIPPED")


class TestDeterminismAndReference(unittest.TestCase):
    def test_double_run_determinism_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case = load_case(MAIN_CASE)
            report = run_determinism(case, Path(tmp))
        self.assertTrue(report["identical"])
        self.assertEqual(report["runs"][0]["fingerprint"], report["runs"][1]["fingerprint"])
        self.assertEqual(report["lock_release_lists_a"], report["lock_release_lists_b"])
        self.assertEqual(report["verdicts_a"], report["verdicts_b"])
        self.assertEqual(report["runs"][0]["outcome"], "COMMIT")

    def test_independent_reference_matches_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            record = run_kernel(MAIN_CASE, tmp_path, "ref-main")
            case = load_case(MAIN_CASE)
            verification = verify_case(case, MAIN_CASE, record, tmp_path / "verify")
        self.assertEqual(verification["status"], "PASS",
                         msg=json.dumps([c for c in verification["checks"] if c["status"] != "PASS"],
                                        ensure_ascii=False, indent=2, default=str)[:3000])
        self.assertEqual(verification["failed"], 0)

    def test_independent_reference_matches_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            record = run_kernel(CONFLICT_CASE, tmp_path, "ref-conf")
            case = load_case(CONFLICT_CASE)
            verification = verify_case(case, CONFLICT_CASE, record, tmp_path / "verify")
        self.assertEqual(verification["status"], "PASS",
                         msg=json.dumps([c for c in verification["checks"] if c["status"] != "PASS"],
                                        ensure_ascii=False, indent=2, default=str)[:3000])

    def test_cli_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outdir = Path(tmp) / "cli-demo"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "run",
                 "--case", str(MAIN_CASE), "--outdir", str(outdir)],
                cwd=str(ROOT), capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr[-2000:] + proc.stdout[-2000:])
            verification = json.loads((outdir / "verification.json").read_text(encoding="utf-8"))
            self.assertEqual(verification["status"], "PASS")
            determinism = json.loads((outdir / "determinism.json").read_text(encoding="utf-8"))
            self.assertTrue(determinism["identical"])
            for name in ("run_record.json", "savepoint_stack.json", "execution_trace.json",
                         "session_views.json", "lock_ledger.json", "row_versions.json",
                         "adjudication.json", "run_report.md", "gate_kernel.db"):
                self.assertTrue((outdir / name).exists(), msg=name)

    def test_cli_rejects_bad_case_with_e_savepoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outdir = Path(tmp) / "bad"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "run",
                 "--case", str(BAD_ROLLBACK_CASE), "--outdir", str(outdir)],
                cwd=str(ROOT), capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 2)
            rejection = json.loads((outdir / "rejection.json").read_text(encoding="utf-8"))
            self.assertEqual(rejection["status"], "REJECTED")
            self.assertEqual(rejection["error"]["code"], "E_SAVEPOINT")


class TestDrift(unittest.TestCase):
    def test_drift_marks_ownership_intervals(self) -> None:
        drift = compare_scripts(load_script_file(MAIN_SCRIPT), load_script_file(MODIFIED_SCRIPT))
        self.assertFalse(drift["identical"])
        marker_ids = [m["marker_id"] for m in drift["trace_markers"]]
        self.assertIn("DRIFT-I02", marker_ids)
        b_marker = next(m for m in drift["trace_markers"] if "ST-15" in m["step_ids"])
        self.assertEqual(b_marker["base_interval"], {"from_offset": 15, "to_offset": 17})
        self.assertIn("TEAM_B -> TEAM_B_SHIFT",
                      json.dumps(b_marker["summary"], ensure_ascii=False))

    def test_modified_case_run_carries_drift_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = run_kernel(MODIFIED_CASE, Path(tmp), "modified")
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        markers = record["execution_trace"]["drift_markers"]
        self.assertTrue(markers)
        marked = {s["step_id"]: s.get("drift_mark", {}).get("marker_id")
                  for s in record["execution_trace"]["step_log"] if s.get("drift_mark")}
        self.assertEqual(marked["ST-15"], "DRIFT-I02")
        self.assertEqual(marked["ST-20"], "DRIFT-I03")
        self.assertTrue(record["script_drift"]["affected_intervals"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
