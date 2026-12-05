"""隧道巡检推进内核的标准库 unittest 套件。"""

from __future__ import annotations

import io
import json
import contextlib
import tempfile
import unittest
from pathlib import Path

from tunnel_kernel.cli import main
from tunnel_kernel.engine import run_kernel
from tunnel_kernel.generator import generate_dataset
from tunnel_kernel.parser import parse_dataset
from tunnel_kernel.pipeline import build_run
from tunnel_kernel.verify import check_bundle, run_acceptance


def _raw_with(manifest=None, signs=None, receipts=None, supplements=None):
    return {
        "format": "test/v1",
        "meta": {"seed": 1, "batch_count": 1, "timeout_limit": 80},
        "manifest_records": manifest if manifest is not None else [
            {
                "manifest_id": "MAN-T1",
                "terminal_id": "T-01",
                "batch_no": "B001",
                "batch_title": "测试批次",
                "created_logical_time": 0,
                "handover_point": "HD-01",
                "materials": [],
                "depends_on": [],
            }
        ],
        "sign_records": signs or [],
        "receipt_records": receipts or [],
        "supplement_records": supplements or [],
        "dependency_edges": [],
    }


def _sign(event_id="SIGN-1", t=10, terminal="T-01", batch="B001", **extra):
    record = {
        "event_id": event_id,
        "event_type": "handover_sign",
        "terminal_id": terminal,
        "batch_no": batch,
        "logical_time": t,
        "signer": "测试资料员",
        "handover_point": "HD-01",
    }
    record.update(extra)
    return record


def _receipt(event_id="RCPT-1", t=20, terminal="T-01", batch="B001", tx="TX-1", **extra):
    record = {
        "event_id": event_id,
        "event_type": "upload_commit",
        "terminal_id": terminal,
        "batch_no": batch,
        "logical_time": t,
        "transaction_id": tx,
        "commit_status": "COMMITTED",
    }
    record.update(extra)
    return record


class GeneratorTruthTests(unittest.TestCase):
    def test_four_canonical_configs_all_truth_checks_pass(self):
        for seed, batches, limit in [(20261206, 4, 80), (20261206, 12, 80), (7, 12, 120), (101, 6, 60)]:
            with self.subTest(seed=seed, batches=batches):
                bundle = build_run(seed, batches, limit)
                failures = [check for check in check_bundle(bundle) if not check.ok]
                self.assertEqual(failures, [], msg="; ".join(f"{c.name}: {c.detail}" for c in failures))

    def test_seed_reproducibility(self):
        first = generate_dataset(20261206, 12, 80)
        second = generate_dataset(20261206, 12, 80)
        self.assertEqual(
            json.dumps(first.raw, sort_keys=True, ensure_ascii=False, default=str),
            json.dumps(second.raw, sort_keys=True, ensure_ascii=False, default=str),
        )
        self.assertEqual(first.truth, second.truth)

    def test_different_seed_changes_content(self):
        first = generate_dataset(1, 4, 80).raw
        second = generate_dataset(2, 4, 80).raw
        self.assertNotEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )

    def test_acceptance_suite_passes(self):
        ok, text = run_acceptance()
        self.assertTrue(ok, msg=text)
        self.assertIn("全部通过", text)


class ParserValidationTests(unittest.TestCase):
    def test_valid_events_establish_two_conditions(self):
        raw = _raw_with(signs=[_sign(t=10)], receipts=[_receipt(t=20)])
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections, [])
        result = run_kernel(ds, timeout_limit=100, horizon=30)
        state = result.states["T-01/B001"]
        self.assertTrue(state.handover.satisfied)
        self.assertTrue(state.commit.satisfied)
        self.assertEqual(state.ready_logical_time, 20)

    def test_missing_receipt_transaction_rejected(self):
        raw = _raw_with(receipts=[_receipt(t=20, tx=None)])
        ds = parse_dataset(raw)
        self.assertEqual(len(ds.rejections), 1)
        self.assertEqual(ds.rejections[0].reason_code, "MISSING_REQUIRED_FIELD")
        self.assertEqual(ds.receipt_events, [])

    def test_unknown_batch_rejected_and_isolated(self):
        raw = _raw_with(
            signs=[_sign(t=10)],
            receipts=[_receipt(event_id="RCPT-X", t=20, terminal="T-09", batch="B999")],
        )
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections[0].reason_code, "UNKNOWN_BATCH_OWNERSHIP")
        result = run_kernel(ds, timeout_limit=100, horizon=30)
        state = result.states["T-01/B001"]
        self.assertTrue(state.handover.satisfied)
        self.assertFalse(state.commit.satisfied)

    def test_terminal_batch_mismatch_rejected(self):
        raw = _raw_with(signs=[_sign(t=10, terminal="T-09")])
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections[0].reason_code, "TERMINAL_BATCH_MISMATCH")

    def test_duplicate_event_id_rejected(self):
        raw = _raw_with(
            signs=[_sign(event_id="DUP", t=10)],
            receipts=[_receipt(event_id="DUP", t=20)],
        )
        ds = parse_dataset(raw)
        codes = {rej.reason_code for rej in ds.rejections}
        self.assertIn("DUPLICATE_EVENT_ID", codes)
        self.assertEqual(len(ds.sign_events), 1)
        self.assertEqual(len(ds.receipt_events), 0)

    def test_duplicate_logical_time_same_channel_rejected(self):
        raw = _raw_with(receipts=[_receipt(t=20), _receipt(event_id="RCPT-2", t=20)])
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections[0].reason_code, "DUPLICATE_LOGICAL_TIME")
        self.assertEqual(len(ds.receipt_events), 1)

    def test_non_monotonic_logical_time_rejected(self):
        raw = _raw_with(signs=[_sign(t=20), _sign(event_id="SIGN-2", t=15)])
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections[0].reason_code, "NON_MONOTONIC_LOGICAL_TIME")

    def test_invalid_logical_time_rejected(self):
        raw = _raw_with(receipts=[_receipt(t="K12+300")])
        ds = parse_dataset(raw)
        self.assertEqual(ds.rejections[0].reason_code, "INVALID_LOGICAL_TIME")

    def test_duplicate_manifest_rejected(self):
        manifest = _raw_with()["manifest_records"][0]
        raw = _raw_with(manifest=[manifest, dict(manifest, manifest_id="MAN-DUP")])
        ds = parse_dataset(raw)
        self.assertEqual(len(ds.manifests), 1)
        self.assertEqual(ds.rejections[0].reason_code, "DUPLICATE_MANIFEST")


class KernelSemanticsTests(unittest.TestCase):
    def test_tie_handover_priority(self):
        raw = _raw_with(signs=[_sign(t=50)], receipts=[_receipt(t=50)])
        ds = parse_dataset(raw)
        result = run_kernel(ds, timeout_limit=1000, horizon=60)
        state = result.states["T-01/B001"]
        self.assertTrue(state.tie_adjudicated)
        business = [step for step in state.trajectory if step.signal_kind in {"SIGN", "RECEIPT"}]
        self.assertEqual([step.signal_kind for step in business], ["SIGN", "RECEIPT"])
        self.assertIn("交接签署优先", business[0].tie_adjudication)
        self.assertEqual(state.ready_logical_time, 50)

    def test_timeout_uses_logical_difference(self):
        raw = _raw_with(signs=[_sign(t=1)])
        ds = parse_dataset(raw)
        result = run_kernel(ds, timeout_limit=5, horizon=20)
        state = result.states["T-01/B001"]
        self.assertTrue(state.timeout)
        self.assertEqual(state.timeout_due_time, 6)
        self.assertEqual(state.timeout_observed_time, 20)
        self.assertEqual(state.timeout_missing, ["UPLOAD_COMMIT"])
        self.assertEqual(state.review_status, "TIMEOUT_SUSPENDED")

    def test_first_suspend_time_kept_and_categories_accumulated(self):
        supplement = {
            "supplement_id": "SUP-1",
            "terminal_id": "T-01",
            "batch_no": "B001",
            "logical_time": 40,
            "source_party": "补传通道",
            "updated_resource_ids": [],
            "items": [],
        }
        raw = _raw_with(signs=[_sign(t=10)], supplements=[supplement])
        ds = parse_dataset(raw)
        result = run_kernel(ds, timeout_limit=1000, horizon=50)
        state = result.states["T-01/B001"]
        self.assertEqual(state.first_suspend_logical_time, 0)
        self.assertEqual(state.current_waiting, ["UPLOAD_COMMIT"])
        self.assertEqual(state.waiting_history, ["HANDOVER_SIGN", "UPLOAD_COMMIT"])
        self.assertEqual(state.supplement_count, 1)
        self.assertTrue(any(step.signal_kind == "SUPPLEMENT" for step in state.trajectory))

    def test_independent_conditions_no_presumption(self):
        raw = _raw_with(signs=[_sign(t=10)])
        ds = parse_dataset(raw)
        result = run_kernel(ds, timeout_limit=1000, horizon=20)
        state = result.states["T-01/B001"]
        self.assertTrue(state.handover.satisfied)
        self.assertFalse(state.commit.satisfied)
        self.assertIsNone(state.commit.event_id)
        self.assertIsNone(state.ready_logical_time)


class RepushConsistencyTests(unittest.TestCase):
    def test_closure_and_local_full_equality_on_default_dataset(self):
        bundle = build_run(20261206, 12, 80)
        repush = bundle.repush
        self.assertEqual(
            set(repush.affected_uids),
            {
                "T-03/B004", "T-03/B005", "T-04/B006", "T-04/B007",
                "T-02/B008", "T-02/B009", "T-03/B010",
            },
        )
        self.assertEqual(repush.local_full_diffs, [])
        self.assertEqual(repush.unaffected_pre_post_diffs, [])
        self.assertEqual(repush.unaffected_full_diffs, [])
        self.assertTrue(repush.consistent)

    def test_local_repush_does_not_touch_unaffected(self):
        bundle = build_run(20261206, 4, 80)
        repush = bundle.repush
        self.assertEqual(repush.affected_uids, ["T-03/B004"])
        self.assertEqual(set(repush.unaffected_uids), {"T-01/B001", "T-01/B002", "T-02/B003"})
        for uid in repush.unaffected_uids:
            self.assertEqual(
                repush.pre_local_snapshots[uid],
                repush.full.state_snapshots()[uid],
            )


class CliTests(unittest.TestCase):
    def test_cli_text_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.txt"
            code = main(["--seed", "20261206", "--batches", "4", "--timeout", "80", "-o", str(output)])
            self.assertEqual(code, 0)
            text = output.read_text(encoding="utf-8")
            self.assertIn("隧道巡检班组", text)
            self.assertIn("一致性结论: CONSISTENT", text)
            self.assertIn("可开始复核队列", text)
            self.assertIn("[PASS] 样本④超时后补传补齐", text)

    def test_cli_json_stdout(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["--seed", "20261206", "--batches", "4", "--timeout", "80", "--format", "json"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertTrue(report["summary"]["repush_consistent"])
        self.assertTrue(all(check["ok"] for check in report["truth_checks"]))

    def test_cli_verify_entry(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["--verify"])
        self.assertEqual(code, 0)
        self.assertIn("全部通过", buffer.getvalue())

    def test_cli_rejects_small_batch_count(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["--batches", "2"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
