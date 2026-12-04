"""交接提交内核：两阶段提交、失败注入与事务日志。"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
from datetime import datetime, timezone

from .models import (
    CRASH_FAILURES,
    EVENT_TYPE_TRANSFER,
    FAILURE_CRASH,
    FAILURE_ERROR,
    FAILURE_SEQ_DUP,
    FAILURE_SEQ_GAP,
    SEQUENCE_FAILURES,
    STAGE_COMMIT,
    STAGE_EVENT_PUBLISH,
    STAGE_STAGE,
    STAGE_STATE_COMMIT,
    VERDICT_COMMITTED,
    VERDICT_INVALID,
    VERDICT_ROLLED_BACK,
    BuiltAction,
    Declaration,
    Injection,
)
from .storage import connect


class TxnInjectedError(RuntimeError):
    """按注入配置制造的可恢复失败（ERROR 型）。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class HandoffKernel:
    def __init__(self, db_path: str,
                 injections: dict[tuple[str, str], Injection],
                 container_state: dict[str, str],
                 sample_loc: dict[str, str],
                 terminator=None):
        self.db_path = db_path
        self.conn = connect(db_path)
        self.injections = injections
        self.container_state = dict(container_state)
        self.sample_loc = dict(sample_loc)
        # 生产环境用 os._exit 模拟终止信号；测试可注入抛出异常的替身
        self._terminate = terminator or (
            lambda code: os._exit(code))
        self._bootstrap()

    # ---- 基础工具 ----
    def _bootstrap(self) -> None:
        if self.conn.execute("SELECT 1 FROM containers LIMIT 1").fetchone():
            return
        with self.conn:
            for cid, state in self.container_state.items():
                self.conn.execute(
                    "INSERT INTO containers(container_id, state, initial_state)"
                    " VALUES (?, ?, ?)", (cid, state, state))
            for barcode, cid in self.sample_loc.items():
                self.conn.execute(
                    "INSERT INTO samples(barcode, container_id,"
                    " initial_container_id) VALUES (?, ?, ?)",
                    (barcode, cid, cid))

    def _log(self, action_id: str, phase: str, outcome: str,
             detail: dict | str) -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, sort_keys=True)
        self.conn.execute(
            "INSERT INTO txn_log(action_id, phase, outcome, detail,"
            " created_at) VALUES (?, ?, ?, ?, ?)",
            (action_id, phase, outcome, detail, utc_now()))

    def _injection_for(self, action_id: str, stage: str) -> Injection | None:
        return self.injections.get((action_id, stage))

    def _already_fired(self, action_id: str, stage: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM injection_fired WHERE action_id=? AND stage=?",
            (action_id, stage)).fetchone()
        return row is not None

    def _mark_fired(self, injection: Injection) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO injection_fired(action_id, stage, fired_at)"
            " VALUES (?, ?, ?)",
            (injection.action_id, injection.stage, utc_now()))
        self.conn.commit()

    def _fire_failure(self, injection: Injection, action_id: str) -> None:
        """按失败类型制造中断；持久化触发记录后再引爆，恢复时不会重复引爆。"""
        self._mark_fired(injection)
        self._log(action_id, injection.stage, "INJECTION_FIRED",
                  {"failure_type": injection.failure_type})
        self.conn.commit()
        if injection.failure_type == FAILURE_CRASH:
            # 模拟被终止信号杀死：不清理任何资源、不做收尾提交
            self._terminate(128 + signal.SIGTERM)
        if injection.failure_type == FAILURE_ERROR:
            raise TxnInjectedError(
                f"动作 {action_id} 在阶段 {injection.stage} "
                f"注入失败 {injection.failure_type}")

    def _set_verdict(self, action_id: str, verdict: str,
                     reason: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO action_status(action_id, verdict, reason,"
            " finalized, updated_at) VALUES (?, ?, ?, 1, ?)"
            " ON CONFLICT(action_id) DO UPDATE SET verdict=excluded.verdict,"
            " reason=excluded.reason, finalized=1,"
            " updated_at=excluded.updated_at",
            (action_id, verdict, reason, utc_now()))

    def finalized_ids(self) -> set[str]:
        rows = self.conn.execute(
            "SELECT action_id FROM action_status WHERE finalized=1").fetchall()
        return {row["action_id"] for row in rows}

    def close(self) -> None:
        self.conn.close()

    # ---- 第一阶段：暂存 ----
    def stage_action(self, action: BuiltAction) -> list[sqlite3.Row]:
        injection = self._injection_for(action.action_id, STAGE_STAGE)
        if injection and injection.failure_type in CRASH_FAILURES \
                and not self._already_fired(action.action_id, STAGE_STAGE):
            surviving = action.surviving()
            # 先落一半暂存内容，制造可观测的暂存区残留
            half = max(1, len(surviving) // 2)
            with self.conn:
                self._write_staging(action, surviving[:half])
                self._log(action.action_id, STAGE_STAGE, "STAGING_PARTIAL",
                          {"written": half, "total": len(surviving)})
            self._fire_failure(injection, action.action_id)

        with self.conn:
            self.conn.execute("DELETE FROM staging WHERE action_id=?",
                              (action.action_id,))
            self._write_staging(action, action.surviving())
            self._log(action.action_id, STAGE_STAGE, "STAGED",
                      {"declarations": len(action.surviving()),
                       "participants": action.participant_containers})
        return self.conn.execute(
            "SELECT * FROM staging WHERE action_id=? ORDER BY event_index",
            (action.action_id,)).fetchall()

    def _write_staging(self, action: BuiltAction,
                       declarations: list[Declaration]) -> None:
        for event_index, decl in enumerate(declarations):
            self.conn.execute(
                "INSERT INTO staging(action_id, event_index, decl_seq,"
                " container_id, target_state, barcode, from_container,"
                " to_container, event_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (action.action_id, event_index, decl.seq,
                 decl.container_id, decl.target_state, decl.barcode,
                 decl.from_container, decl.to_container, decl.event_type))

    # ---- 第二阶段前校验 ----
    def validate_staging(self, action_id: str) -> tuple[bool, str]:
        rows = self.conn.execute(
            "SELECT * FROM staging WHERE action_id=? ORDER BY event_index",
            (action_id,)).fetchall()
        seen_barcodes: set[str] = set()
        for row in rows:
            if row["event_type"] != EVENT_TYPE_TRANSFER:
                continue
            barcode = row["barcode"]
            current = self.conn.execute(
                "SELECT container_id FROM samples WHERE barcode=?",
                (barcode,)).fetchone()
            if current is None:
                return False, f"样本条码 {barcode} 不在样本台账中"
            if current["container_id"] != row["from_container"]:
                return False, (
                    f"样本 {barcode} 当前归属 {current['container_id']}，"
                    f"与声明来源容器 {row['from_container']} 不一致，"
                    "目标容器当前归属校验失败")
            if barcode in seen_barcodes:
                return False, f"动作内样本 {barcode} 被重复交接"
            seen_barcodes.add(barcode)
        return True, "暂存区样本条码与目标容器当前归属校验通过"

    # ---- 第二阶段：统一提交（状态 + 事件同一提交点） ----
    def commit_action(self, action_id: str) -> None:
        staged = self.conn.execute(
            "SELECT * FROM staging WHERE action_id=? ORDER BY event_index",
            (action_id,)).fetchall()

        state_injection = self._injection_for(action_id, STAGE_STATE_COMMIT)
        if (state_injection and state_injection.failure_type in CRASH_FAILURES
                and not self._already_fired(action_id, STAGE_STATE_COMMIT)):
            # 仅落状态提交并独立提交，事件未发布 -> STATE_ONLY 部分提交
            with self.conn:
                self._apply_state_rows(action_id, staged)
                self._log(action_id, STAGE_STATE_COMMIT, "STATE_COMMITTED",
                          {"state_rows": len(staged), "events": 0})
            self._fire_failure(state_injection, action_id)

        event_injection = self._injection_for(action_id, STAGE_EVENT_PUBLISH)
        if (event_injection and event_injection.failure_type in CRASH_FAILURES
                and not self._already_fired(action_id, STAGE_EVENT_PUBLISH)):
            # 仅发布事件并独立提交，状态未提交 -> EVENT_ONLY 部分提交
            sequences = self._assign_sequences(action_id, len(staged), None)
            with self.conn:
                self._publish_event_rows(action_id, staged, sequences)
                self._log(action_id, STAGE_EVENT_PUBLISH, "EVENTS_PUBLISHED",
                          {"event_rows": len(staged), "state_rows": 0})
            self._fire_failure(event_injection, action_id)

        seq_failure: str | None = None
        if event_injection and event_injection.failure_type in SEQUENCE_FAILURES:
            seq_failure = event_injection.failure_type

        # 正常路径：状态变更、事件发布、暂存清理在同一个 sqlite 提交点原子生效
        sequences = self._assign_sequences(action_id, len(staged), seq_failure)
        with self.conn:
            self._apply_state_rows(action_id, staged)
            self._publish_event_rows(action_id, staged, sequences)
            self.conn.execute("DELETE FROM staging WHERE action_id=?",
                              (action_id,))
            self._log(action_id, STAGE_COMMIT, "ATOMIC_COMMIT",
                      {"state_rows": len(staged),
                       "event_rows": len(staged),
                       "sequences": sequences})
            self._set_verdict(action_id, VERDICT_COMMITTED,
                              "状态变更与交接事件在同一提交点原子生效")
            if seq_failure:
                self._log(action_id, STAGE_EVENT_PUBLISH,
                          "SEQUENCE_INJECTION",
                          {"failure_type": seq_failure, "sequences": sequences})

    def _assign_sequences(self, action_id: str, count: int,
                          seq_failure: str | None) -> list[int]:
        if count <= 0:
            return []
        base = self.conn.execute(
            "SELECT COALESCE(MAX(publish_seq), 0) FROM events"
            " WHERE action_id=? AND status='PUBLISHED'",
            (action_id,)).fetchone()[0]
        sequences = [base + index + 1 for index in range(count)]
        if seq_failure == FAILURE_SEQ_GAP and count >= 2:
            sequences = [seq + 1 for seq in sequences]  # 整体后移 -> 跳号
        elif seq_failure == FAILURE_SEQ_DUP and count >= 2:
            sequences[-1] = sequences[-2]                 # 末位重号
        return sequences

    def _apply_state_rows(self, action_id: str, rows: list[sqlite3.Row]) -> None:
        for row in rows:
            self.conn.execute(
                "INSERT INTO state_commits(action_id, event_index,"
                " container_id, target_state, barcode, from_container,"
                " to_container) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (action_id, row["event_index"], row["container_id"],
                 row["target_state"], row["barcode"], row["from_container"],
                 row["to_container"]))
            self.conn.execute(
                "UPDATE containers SET state=? WHERE container_id=?",
                (row["target_state"], row["container_id"]))
            if row["event_type"] == EVENT_TYPE_TRANSFER:
                self.conn.execute(
                    "UPDATE samples SET container_id=? WHERE barcode=?",
                    (row["to_container"], row["barcode"]))

    def _publish_event_rows(self, action_id: str, rows: list[sqlite3.Row],
                            sequences: list[int]) -> None:
        for row, publish_seq in zip(rows, sequences):
            self.conn.execute(
                "INSERT INTO events(action_id, publish_seq, event_index,"
                " event_type, barcode, from_container, to_container,"
                " target_state, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (action_id, publish_seq, row["event_index"], row["event_type"],
                 row["barcode"], row["from_container"], row["to_container"],
                 row["target_state"], "PUBLISHED"))

    def rollback_action(self, action_id: str, stage: str, reason: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM staging WHERE action_id=?",
                              (action_id,))
            self._log(action_id, stage, "ROLLBACK", {"reason": reason})
            self._set_verdict(action_id, VERDICT_ROLLED_BACK, reason)

    def mark_invalid(self, action: BuiltAction) -> None:
        with self.conn:
            self._log(action.action_id, "BUILD", "INVALID",
                      {"reason": action.invalid_reason})
            self._set_verdict(action.action_id, VERDICT_INVALID,
                              action.invalid_reason)

