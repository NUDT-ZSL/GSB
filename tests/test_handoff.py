"""内核单元测试：覆盖去重、无效动作、校验回滚、两类部分提交、序号审计与恢复。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from handoff.audit import audit_publish_sequences, renumber_published
from handoff.generator import (
    SLOT_EVENT_CRASH,
    SLOT_INVALID,
    SLOT_STAGE_CRASH,
    SLOT_STALE,
    SLOT_STATE_CRASH,
    SLOT_SEQUENCE,
    SLOT_DUPLICATE,
    _aid,
    default_injections,
    write_workspace,
)
from handoff.kernel import HandoffKernel, TxnInjectedError
from handoff.loader import build_actions, load_injections, load_ledger
from handoff.models import (
    FAILURE_SEQ_DUP,
    FAILURE_SEQ_GAP,
    STAGE_EVENT_PUBLISH,
    STAGE_STAGE,
    VERDICT_COMMITTED,
    VERDICT_INVALID,
    VERDICT_ROLLED_BACK,
)
from handoff.recovery import recover
from handoff.reports import build_all_reports, sample_history
from handoff.runner import run
from handoff.storage import connect


class HandoffTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="handoff-test-")
        self.input_dir = os.path.join(self.tmp, "input")
        self.db_path = os.path.join(self.tmp, "handoff.db")
        self.report_dir = os.path.join(self.tmp, "reports")
        write_workspace(self.input_dir)
        self._load()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _load(self):
        self.container_state, self.sample_loc = load_ledger(
            os.path.join(self.input_dir, "ledger.json"))
        self.injections = load_injections(
            os.path.join(self.input_dir, "injections.json"))
        self.actions = build_actions(
            os.path.join(self.input_dir, "actions.json"),
            set(self.container_state))
        self.action_by_id = {a.action_id: a for a in self.actions}

    def kernel(self, suppress_injections: bool = True):
        from handoff.models import Injection
        soft = {}
        for (aid, stage), injection in self.injections.items():
            if injection.failure_type == "CRASH":
                soft[(aid, stage)] = Injection(
                    action_id=aid, stage=stage, failure_type="ERROR")
            else:
                soft[(aid, stage)] = injection
        kernel = HandoffKernel(self.db_path, soft,
                             self.container_state, self.sample_loc,
                             terminator=lambda code: (_ for _ in ()).throw(
                                 SystemExit(code)))
        # 普通内核不再引爆注入；注入行为由专门的部分提交/错误用例覆盖
        if suppress_injections:
            for (aid, stage) in soft:
                kernel.conn.execute(
                    "INSERT OR IGNORE INTO injection_fired"
                    "(action_id, stage, fired_at) VALUES (?, ?, ?)",
                    (aid, stage, "suppressed"))
            kernel.conn.commit()
        return kernel

    def _hard_exit(self, db_path: str, target_action_id: str) -> int:
        """在独立子进程中重放前置动作并在目标注入点硬退出。"""
        script = (
            "import sys\n"
            "from handoff.kernel import HandoffKernel\n"
            "from handoff.loader import build_actions, load_injections,"
            " load_ledger\n"
            "db, inp, target = sys.argv[1], sys.argv[2], sys.argv[3]\n"
            "cs, sl = load_ledger(inp + '/ledger.json')\n"
            "inj = load_injections(inp + '/injections.json')\n"
            "acts = build_actions(inp + '/actions.json', set(cs))\n"
            "k = HandoffKernel(db, inj, cs, sl)\n"
            "real = k._fire_failure\n"
            "def _silent(injection, aid):\n"
            "    k._mark_fired(injection)\n"
            "    k._log(aid, injection.stage, 'INJECTION_SUPPRESSED',"
            " {'failure_type': injection.failure_type})\n"
            "    k.conn.commit()\n"
            "k._fire_failure = _silent\n"
            "for a in acts:\n"
            "    if a.action_id == target:\n"
            "        break\n"
            "    if a.action_id in k.finalized_ids():\n"
            "        continue\n"
            "    if not a.valid:\n"
            "        k.mark_invalid(a); continue\n"
            "    k.stage_action(a)\n"
            "    ok, reason = k.validate_staging(a.action_id)\n"
            "    if not ok:\n"
            "        k.rollback_action(a.action_id, 'VALIDATE', reason)"
            " ; continue\n"
            "    k.commit_action(a.action_id)\n"
            "k._fire_failure = real\n"
            "k.stage_action(a)\n"
            "ok, reason = k.validate_staging(target)\n"
            "assert ok, reason\n"
            "k.commit_action(target)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script, db_path,
             self.input_dir, target_action_id],
            capture_output=True, text=True,
            env={**os.environ, "PYTHONPATH": os.getcwd()})
        if proc.returncode not in (143,):
            raise AssertionError(
                f"子进程未按预期硬退出: rc={proc.returncode}\n"
                f"stdout={proc.stdout}\nstderr={proc.stderr}")
        return proc.returncode

    def replay_until(self, kernel: HandoffKernel,
                     target_action_id: str,
                     fire_injections: bool = False) -> None:
        """按动作顺序处理目标动作之前的全部动作，重建真实样本归属。"""
        original = kernel._fire_failure
        if not fire_injections:
            kernel._fire_failure = lambda injection, aid: None
        for action in self.actions:
            if action.action_id == target_action_id:
                kernel._fire_failure = original
                return
            if action.action_id in kernel.finalized_ids():
                continue
            if not action.valid:
                kernel.mark_invalid(action)
                continue
            kernel.stage_action(action)
            ok, reason = kernel.validate_staging(action.action_id)
            if not ok:
                kernel.rollback_action(action.action_id, "VALIDATE", reason)
                continue
            kernel.commit_action(action.action_id)
        kernel._fire_failure = original
        raise AssertionError(f"未找到目标动作 {target_action_id}")

    def kernel_without_hard_exit(self):
        """全量管线测试内核：CRASH 软化为 ERROR 且全部注入预置已触发。"""
        return self.kernel(suppress_injections=True)


class LoaderTests(HandoffTestBase):
    def test_invalid_action_marked_with_reason(self):
        action = self.action_by_id[_aid(SLOT_INVALID)]
        self.assertFalse(action.valid)
        self.assertIn("C99", action.invalid_reason)

    def test_duplicate_declaration_keeps_last_intent(self):
        action = self.action_by_id[_aid(SLOT_DUPLICATE)]
        dropped = [d for d in action.declarations if d.dropped]
        surviving = action.surviving()
        self.assertEqual(len(dropped), 1)
        self.assertEqual(len(surviving), 1)
        self.assertEqual(len(action.participant_containers), 1)
        self.assertIn("最后一次意图", dropped[0].drop_reason)

    def test_deterministic_generation(self):
        again = os.path.join(self.tmp, "again")
        write_workspace(again)
        for name in ("actions.json", "ledger.json", "injections.json"):
            with open(os.path.join(self.input_dir, name)) as f1, \
                    open(os.path.join(again, name)) as f2:
                self.assertEqual(f1.read(), f2.read())


class ValidationTests(HandoffTestBase):
    def test_stale_ownership_rolls_back(self):
        kernel = self.kernel()
        action = self.action_by_id[_aid(SLOT_STALE)]
        self.replay_until(kernel, action.action_id)
        kernel.stage_action(action)
        ok, reason = kernel.validate_staging(action.action_id)
        self.assertFalse(ok)
        kernel.rollback_action(action.action_id, "VALIDATE", reason)
        status = kernel.conn.execute(
            "SELECT verdict FROM action_status WHERE action_id=?",
            (action.action_id,)).fetchone()
        self.assertEqual(status["verdict"], VERDICT_ROLLED_BACK)
        kernel.close()


class PartialCommitTests(HandoffTestBase):
    def _run_one_action(self, kernel, action):
        self.replay_until(kernel, action.action_id)
        kernel.stage_action(action)
        ok, reason = kernel.validate_staging(action.action_id)
        self.assertTrue(ok, reason)
        kernel.commit_action(action.action_id)

    def test_state_only_partial_commit_repaired_by_republish(self):
        action = self.action_by_id[_aid(SLOT_STATE_CRASH)]
        db_path = os.path.join(self.tmp, "state-only.db")
        self._hard_exit(db_path, action.action_id)
        # 进程视角已死亡；新进程重新打开数据库做恢复
        conn = connect(db_path)
        state_count = conn.execute(
            "SELECT COUNT(*) AS n FROM state_commits WHERE action_id=?",
            (action.action_id,)).fetchone()["n"]
        event_count = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE action_id=?",
            (action.action_id,)).fetchone()["n"]
        self.assertGreater(state_count, 0)
        self.assertEqual(event_count, 0)
        summary = recover(conn)
        self.assertEqual(
            summary["partial_before_repair"][0]["kind"], "STATE_ONLY")
        self.assertEqual(
            summary["repairs"][0]["repair"], "REPUBLISH_EVENT")
        self.assertEqual(summary["partial_after_repair"], [])
        verdict = conn.execute(
            "SELECT verdict FROM action_status WHERE action_id=?",
            (action.action_id,)).fetchone()
        self.assertEqual(verdict["verdict"], VERDICT_COMMITTED)
        conn.close()

    def test_event_only_partial_commit_repaired_by_rollback(self):
        action = self.action_by_id[_aid(SLOT_EVENT_CRASH)]
        db_path = os.path.join(self.tmp, "event-only.db")
        self._hard_exit(db_path, action.action_id)
        conn = connect(db_path)
        summary = recover(conn)
        self.assertEqual(
            summary["partial_before_repair"][0]["kind"], "EVENT_ONLY")
        self.assertEqual(
            summary["repairs"][0]["repair"], "ROLLBACK_STATE")
        self.assertEqual(summary["partial_after_repair"], [])
        voided = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE status='VOIDED'"
        ).fetchone()["n"]
        self.assertGreater(voided, 0)
        verdict = conn.execute(
            "SELECT verdict FROM action_status WHERE action_id=?",
            (action.action_id,)).fetchone()
        self.assertEqual(verdict["verdict"], VERDICT_ROLLED_BACK)
        conn.close()

    def test_staging_residual_cleared_then_resume(self):
        action = self.action_by_id[_aid(SLOT_STAGE_CRASH)]
        db_path = os.path.join(self.tmp, "staging.db")
        self._hard_exit(db_path, action.action_id)
        conn = connect(db_path)
        residual = conn.execute(
            "SELECT COUNT(*) AS n FROM staging").fetchone()["n"]
        self.assertGreater(residual, 0)
        summary = recover(conn)
        self.assertEqual(
            summary["partial_before_repair"][0]["kind"],
            "STAGING_RESIDUAL")
        self.assertEqual(summary["resume_actions"], [action.action_id])
        conn.close()


class SequenceAuditTests(HandoffTestBase):
    def test_gap_detection_and_renumber(self):
        kernel = self.kernel()
        action = self.action_by_id[_aid(SLOT_SEQUENCE)]
        self.replay_until(kernel, action.action_id)
        kernel.stage_action(action)
        ok, reason = kernel.validate_staging(action.action_id)
        self.assertTrue(ok, reason)
        kernel.commit_action(action.action_id)
        findings = audit_publish_sequences(kernel.conn)
        kinds = {item["kind"] for item in findings}
        self.assertIn("GAP", kinds)
        sequences = renumber_published(kernel.conn, action.action_id)
        self.assertEqual(sequences, list(range(1, len(sequences) + 1)))
        open_items = kernel.conn.execute(
            "SELECT COUNT(*) AS n FROM audit_findings WHERE status='OPEN'"
        ).fetchone()["n"]
        self.assertEqual(open_items, 0)
        kernel.close()

    def test_dup_detection_with_synthetic_injection(self):
        injections = dict(self.injections)
        key = (_aid(SLOT_SEQUENCE), STAGE_EVENT_PUBLISH)
        from handoff.models import Injection
        injections[key] = Injection(
            action_id=_aid(SLOT_SEQUENCE),
            stage=STAGE_EVENT_PUBLISH,
            failure_type=FAILURE_SEQ_DUP)
        kernel = HandoffKernel(self.db_path, injections,
                               self.container_state, self.sample_loc)
        action = self.action_by_id[_aid(SLOT_SEQUENCE)]
        self.replay_until(kernel, action.action_id)
        kernel.stage_action(action)
        kernel.validate_staging(action.action_id)
        kernel.commit_action(action.action_id)
        findings = audit_publish_sequences(kernel.conn)
        self.assertIn("DUP", {item["kind"] for item in findings})
        kernel.close()


class FullRunTests(HandoffTestBase):
    def _suppress_error_injections(self, kernel):
        for (aid, stage), injection in self.injections.items():
            if injection.failure_type == "ERROR":
                kernel.conn.execute(
                    "INSERT OR IGNORE INTO injection_fired"
                    "(action_id, stage, fired_at) VALUES (?, ?, ?)",
                    (aid, stage, "suppressed"))
        kernel.conn.commit()

    def test_full_pipeline_and_reports_consistent(self):
        kernel = self.kernel_without_hard_exit()
        self._suppress_error_injections(kernel)
        summary = run(self.db_path, self.actions, kernel, self.report_dir)
        kernel.close()
        with open(os.path.join(self.report_dir, "master_ledger.json")) as f:
            master = json.load(f)
        self.assertTrue(master["consistent"])
        self.assertEqual(master["partial_commit_open"], [])
        self.assertEqual(
            master["state_commit_total"],
            master["published_event_total"])
        # 错误注入动作首次失败后由同进程内裁决回滚（注入仅一次）
        with open(os.path.join(self.report_dir, "action_ledger.json")) as f:
            ledger = json.load(f)
        verdicts = {row["action_id"]: row["verdict"]
                    for row in ledger["actions"]}
        self.assertEqual(verdicts[_aid(SLOT_INVALID)], VERDICT_INVALID)
        self.assertEqual(verdicts[_aid(SLOT_STALE)], VERDICT_ROLLED_BACK)

    def test_error_injection_does_not_corrupt_and_retry_commits(self):
        kernel = self.kernel(suppress_injections=False)
        from handoff.models import Injection
        error_action = next(
            a for a in self.actions
            if (a.action_id, STAGE_STAGE) in self.injections
            and self.injections[(a.action_id, STAGE_STAGE)].failure_type
            == "ERROR")
        self.replay_until(kernel, error_action.action_id)
        with self.assertRaises(TxnInjectedError):
            kernel.stage_action(error_action)
        # 注入只触发一次：重新暂存、校验并提交
        kernel.stage_action(error_action)
        ok, reason = kernel.validate_staging(error_action.action_id)
        self.assertTrue(ok, reason)
        kernel.commit_action(error_action.action_id)
        status = kernel.conn.execute(
            "SELECT verdict FROM action_status WHERE action_id=?",
            (error_action.action_id,)).fetchone()
        self.assertEqual(status["verdict"], VERDICT_COMMITTED)
        kernel.close()

    def test_sample_query_history(self):
        kernel = self.kernel()
        self._suppress_error_injections(kernel)
        run(self.db_path, self.actions, kernel, self.report_dir)
        conn = kernel.conn
        history = sample_history(conn, "S01")
        self.assertEqual(
            history["current_container"],
            conn.execute(
                "SELECT container_id FROM samples WHERE barcode='S01'"
            ).fetchone()["container_id"])
        self.assertIsInstance(history["handoff_path"], list)
        kernel.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

