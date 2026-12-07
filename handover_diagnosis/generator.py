"""Deterministic sample handover stream generator.

The logical clock is the position in the generated event stream.  Seeded
randomness only varies non-semantic QC scores; the required commit/rollback,
snapshot and lock archetypes are part of the fixed skeleton.
"""

from __future__ import annotations

import random
from typing import Any

from . import SCHEMA_VERSION

DEFAULT_SEED = 20261208
DEFAULT_BATCH_ID = "BATCH-QC-20261208"
STALE_SNAPSHOT_VERSION = 2


class ScenarioBuilder:
    def __init__(self, seed: int, batch_id: str) -> None:
        self.seed = seed
        self.batch_id = batch_id
        self.rng = random.Random(seed)
        self.events: list[dict[str, Any]] = []
        self.committed_count = 0

    def event(self, event_type: str, **payload: Any) -> dict[str, Any]:
        event: dict[str, Any] = {"seq": len(self.events) + 1, "type": event_type}
        event.update(payload)
        self.events.append(event)
        return event

    def begin(
        self,
        txn_id: str,
        isolation: str,
        priority: str,
        priority_rank: int | None = None,
    ) -> dict[str, Any]:
        ranks = {"P1": 1, "P2": 2, "P3": 3}
        return self.event(
            "begin",
            txn_id=txn_id,
            isolation=isolation,
            priority=priority,
            priority_rank=priority_rank or ranks[priority],
        )

    def write(
        self,
        txn_id: str,
        op_id: str,
        barcode: str,
        change_type: str,
        row: dict[str, Any],
    ) -> dict[str, Any]:
        qc_score = self.rng.randint(70, 99)
        return self.event(
            "write",
            op_id=op_id,
            txn_id=txn_id,
            barcode=barcode,
            batch_id=self.batch_id,
            change_type=change_type,
            qc_score=qc_score,
            row=row,
        )

    def commit(self, txn_id: str) -> dict[str, Any]:
        self.committed_count += 1
        return self.event(
            "commit",
            txn_id=txn_id,
            commit_order=self.committed_count,
        )

    def rollback(self, txn_id: str) -> dict[str, Any]:
        return self.event("rollback", txn_id=txn_id)

    def read_request(
        self,
        request_id: str,
        session_id: str,
        isolation: str,
        snapshot_version: int,
        metric: str = "submitted_count",
    ) -> dict[str, Any]:
        return self.event(
            "read_request",
            request_id=request_id,
            session_id=session_id,
            batch_id=self.batch_id,
            isolation=isolation,
            declared_snapshot_version=snapshot_version,
            metric=metric,
        )

    def lock_wait(
        self,
        wait_id: str,
        waiting_txn_id: str,
        holder_txn_id: str,
        barcode: str,
        op_id: str,
        requested_change: str,
        requested_row: dict[str, Any],
    ) -> dict[str, Any]:
        return self.event(
            "lock_wait",
            wait_id=wait_id,
            waiting_txn_id=waiting_txn_id,
            holder_txn_id=holder_txn_id,
            barcode=barcode,
            op_id=op_id,
            requested_change=requested_change,
            requested_row=requested_row,
        )


def build_scenario(seed: int = DEFAULT_SEED, batch_id: str = DEFAULT_BATCH_ID) -> dict[str, Any]:
    """Build the complete deterministic diagnosis scenario."""
    builder = ScenarioBuilder(seed=seed, batch_id=batch_id)

    # Commit-order prefix SV1/SV2/SV3 establishes the stable baseline.
    builder.begin("T-BASE-01", "repeatable_read", "P2")
    builder.write(
        "T-BASE-01", "OP-BASE-01-01", "BC-HO-001", "insert",
        {"sample_name": "质控样本-001", "handover_status": "待交接",
         "qc_result": "待检", "receiver": None, "batch_slot": "A-01"},
    )
    builder.write(
        "T-BASE-01", "OP-BASE-01-02", "BC-HO-002", "insert",
        {"sample_name": "质控样本-002", "handover_status": "待交接",
         "qc_result": "待检", "receiver": None, "batch_slot": "A-02"},
    )
    builder.write(
        "T-BASE-01", "OP-BASE-01-03", "BC-HO-006", "insert",
        {"sample_name": "质控样本-006", "handover_status": "已提交交接",
         "qc_result": "合格", "receiver": "管理员周", "batch_slot": "B-06"},
    )
    builder.commit("T-BASE-01")

    builder.begin("T-BASE-02", "read_committed", "P1")
    builder.write(
        "T-BASE-02", "OP-BASE-02-01", "BC-HO-007", "insert",
        {"sample_name": "质控样本-007", "handover_status": "交接中",
         "qc_result": "待检", "receiver": "交接员陈", "batch_slot": "B-07"},
    )
    builder.write(
        "T-BASE-02", "OP-BASE-02-02", "BC-HO-006", "update",
        {"qc_result": "合格", "qc_reviewer": "质检员林"},
    )
    builder.write(
        "T-BASE-02", "OP-BASE-02-03", "BC-HO-008", "insert",
        {"sample_name": "质控样本-008", "handover_status": "待交接",
         "qc_result": "待检", "receiver": None, "batch_slot": "C-08"},
    )
    builder.commit("T-BASE-02")

    builder.begin("T-UPDATE-03", "repeatable_read", "P2")
    builder.write(
        "T-UPDATE-03", "OP-UPDATE-03-01", "BC-HO-002", "update",
        {"handover_status": "交接中", "handler": "交接员陈"},
    )
    builder.write(
        "T-UPDATE-03", "OP-UPDATE-03-02", "BC-HO-009", "insert",
        {"sample_name": "质控样本-009", "handover_status": "待交接",
         "qc_result": "待检", "receiver": None, "batch_slot": "C-09"},
    )
    builder.commit("T-UPDATE-03")

    # The two consecutive summary queries straddle this commit boundary.
    builder.begin("T-DUP-SUBMIT", "read_committed", "P1")
    builder.write(
        "T-DUP-SUBMIT", "OP-DUP-01", "BC-HO-001", "update",
        {"handover_status": "已提交交接", "qc_result": "合格",
         "receiver": "管理员甲", "submission_slot": "高峰批次-01"},
    )
    builder.write(
        "T-DUP-SUBMIT", "OP-DUP-02", "BC-HO-010", "insert",
        {"sample_name": "质控样本-010", "handover_status": "交接中",
         "qc_result": "待检", "receiver": "交接员赵", "batch_slot": "D-10"},
    )
    builder.read_request(
        "Q-SUMMARY-BEFORE", "R-SUMMARY-1", "read_committed",
        builder.committed_count,
    )
    builder.commit("T-DUP-SUBMIT")
    builder.read_request(
        "Q-SUMMARY-AFTER", "R-SUMMARY-2", "read_committed",
        builder.committed_count,
    )

    # Rolled-back insert is visible as a candidate but never enters replay.
    builder.begin("T-ROLLBACK-INSERT", "read_committed", "P3")
    builder.write(
        "T-ROLLBACK-INSERT", "OP-RB-INS-01", "BC-HO-003", "insert",
        {"sample_name": "质控样本-003", "handover_status": "已提交交接",
         "qc_result": "异常", "receiver": "补录员孙", "batch_slot": "X-03"},
    )
    builder.write(
        "T-ROLLBACK-INSERT", "OP-RB-INS-02", "BC-HO-004", "insert",
        {"sample_name": "质控样本-004", "handover_status": "交接中",
         "qc_result": "待检", "receiver": "补录员孙", "batch_slot": "X-04"},
    )
    builder.rollback("T-ROLLBACK-INSERT")
    builder.read_request(
        "Q-ROLLBACK-INSERT", "R-ROLLBACK-INSERT", "read_committed",
        builder.committed_count,
    )

    # Rolled-back update targets an already committed barcode.
    builder.begin("T-ROLLBACK-UPDATE", "repeatable_read", "P2")
    builder.write(
        "T-ROLLBACK-UPDATE", "OP-RB-UPD-01", "BC-HO-002", "update",
        {"handover_status": "已提交交接", "receiver": "未授权补录"},
    )
    builder.rollback("T-ROLLBACK-UPDATE")
    builder.read_request(
        "Q-ROLLBACK-UPDATE", "R-ROLLBACK-UPDATE", "repeatable_read",
        builder.committed_count,
    )

    # Newer committed versions are invisible to the pinned SV2 repeatable read.
    builder.begin("T-LATE-COMMIT-A", "read_committed", "P2")
    builder.write(
        "T-LATE-COMMIT-A", "OP-LATE-A-01", "BC-HO-002", "update",
        {"handover_status": "已提交交接", "qc_result": "合格", "receiver": "管理员乙"},
    )
    builder.write(
        "T-LATE-COMMIT-A", "OP-LATE-A-02", "BC-HO-007", "update",
        {"handover_status": "已提交交接", "qc_result": "合格", "receiver": "管理员乙"},
    )
    builder.write(
        "T-LATE-COMMIT-A", "OP-LATE-A-03", "BC-HO-011", "insert",
        {"sample_name": "质控样本-011", "handover_status": "待交接",
         "qc_result": "待检", "receiver": None, "batch_slot": "E-11"},
    )
    builder.commit("T-LATE-COMMIT-A")

    builder.begin("T-LATE-COMMIT-B", "repeatable_read", "P1")
    builder.write(
        "T-LATE-COMMIT-B", "OP-LATE-B-01", "BC-HO-008", "update",
        {"handover_status": "交接中", "handler": "交接员陈"},
    )
    builder.write(
        "T-LATE-COMMIT-B", "OP-LATE-B-02", "BC-HO-009", "update",
        {"handover_status": "已提交交接", "qc_result": "合格", "receiver": "管理员丙"},
    )
    builder.write(
        "T-LATE-COMMIT-B", "OP-LATE-B-03", "BC-HO-010", "delete",
        {"delete_reason": "重复条码撤销"},
    )
    builder.commit("T-LATE-COMMIT-B")

    builder.begin("T-LATE-COMMIT-C", "read_committed", "P3")
    builder.write(
        "T-LATE-COMMIT-C", "OP-LATE-C-01", "BC-HO-001", "update",
        {"qc_result": "合格", "review_note": "高峰复核通过"},
    )
    builder.commit("T-LATE-COMMIT-C")

    builder.read_request(
        "Q-RR-STALE-SV2", "R-RR-STALE", "repeatable_read",
        STALE_SNAPSHOT_VERSION,
    )
    builder.read_request(
        "Q-CURRENT-FINAL", "R-CURRENT", "read_committed",
        builder.committed_count,
    )

    # Write-write conflict cycle: A -> B -> C -> A.
    builder.begin("T-CYC-A", "repeatable_read", "P1")
    builder.write(
        "T-CYC-A", "OP-CYC-A-01", "BC-CYC-A", "insert",
        {"sample_name": "环样本-A", "handover_status": "交接中", "lock_group": "cycle"},
    )
    builder.begin("T-CYC-B", "read_committed", "P3")
    builder.write(
        "T-CYC-B", "OP-CYC-B-01", "BC-CYC-B", "insert",
        {"sample_name": "环样本-B", "handover_status": "交接中", "lock_group": "cycle"},
    )
    builder.begin("T-CYC-C", "repeatable_read", "P2")
    builder.write(
        "T-CYC-C", "OP-CYC-C-01", "BC-CYC-C", "insert",
        {"sample_name": "环样本-C", "handover_status": "交接中", "lock_group": "cycle"},
    )
    builder.lock_wait(
        "LW-CYC-A-B", "T-CYC-A", "T-CYC-B", "BC-CYC-B",
        "OP-CYC-A-02", "update", {"handover_status": "已提交交接"},
    )
    builder.lock_wait(
        "LW-CYC-B-C", "T-CYC-B", "T-CYC-C", "BC-CYC-C",
        "OP-CYC-B-02", "update", {"handover_status": "已提交交接"},
    )
    builder.lock_wait(
        "LW-CYC-C-A", "T-CYC-C", "T-CYC-A", "BC-CYC-A",
        "OP-CYC-C-02", "update", {"handover_status": "已提交交接"},
    )

    # Acyclic chain: LEAF -> MID -> ROOT.
    builder.begin("T-CHAIN-ROOT", "repeatable_read", "P1")
    builder.write(
        "T-CHAIN-ROOT", "OP-CHAIN-ROOT-01", "BC-LK-ROOT", "insert",
        {"sample_name": "长持锁根样本", "handover_status": "交接中", "lock_group": "chain"},
    )
    builder.begin("T-CHAIN-MID", "read_committed", "P2")
    builder.write(
        "T-CHAIN-MID", "OP-CHAIN-MID-01", "BC-LK-MID", "insert",
        {"sample_name": "链中样本", "handover_status": "交接中", "lock_group": "chain"},
    )
    builder.lock_wait(
        "LW-CHAIN-MID-ROOT", "T-CHAIN-MID", "T-CHAIN-ROOT", "BC-LK-ROOT",
        "OP-CHAIN-MID-02", "update", {"handover_status": "已提交交接"},
    )
    builder.begin("T-CHAIN-LEAF", "read_committed", "P3")
    builder.write(
        "T-CHAIN-LEAF", "OP-CHAIN-LEAF-01", "BC-LK-LEAF", "insert",
        {"sample_name": "链尾样本", "handover_status": "待交接", "lock_group": "chain"},
    )
    builder.lock_wait(
        "LW-CHAIN-LEAF-MID", "T-CHAIN-LEAF", "T-CHAIN-MID", "BC-LK-MID",
        "OP-CHAIN-LEAF-02", "update", {"handover_status": "已提交交接"},
    )

    # A short wait that remains below the logical-time timeout threshold.
    builder.begin("T-SHORT-HOLDER", "read_committed", "P2")
    builder.write(
        "T-SHORT-HOLDER", "OP-SHORT-H-01", "BC-LK-SHORT", "insert",
        {"sample_name": "短等待持有样本", "handover_status": "交接中", "lock_group": "short"},
    )
    builder.begin("T-SHORT-WAITER", "read_committed", "P2")
    builder.write(
        "T-SHORT-WAITER", "OP-SHORT-W-01", "BC-LK-WAIT-OWN", "insert",
        {"sample_name": "短等待事务自有样本", "handover_status": "待交接", "lock_group": "short"},
    )
    builder.lock_wait(
        "LW-SHORT-WAIT", "T-SHORT-WAITER", "T-SHORT-HOLDER", "BC-LK-SHORT",
        "OP-SHORT-W-02", "update", {"handover_status": "已提交交接"},
    )

    builder.read_request(
        "Q-LOCK-PEAK", "R-LOCK-PEAK", "read_committed",
        builder.committed_count,
    )
    builder.read_request(
        "Q-LOCK-RECHECK", "R-LOCK-RECHECK", "read_committed",
        builder.committed_count,
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "generator": "handover_diagnosis.generator.build_scenario",
        "seed": seed,
        "batch_id": batch_id,
        "clock_kind": "logical_event_sequence",
        "snapshot_semantics": "SV<n> is the commit-order prefix containing the first n committed transactions; SV0 is empty initial state.",
        "events": builder.events,
    }
