"""Logical-time repair runner and commit-point orchestration."""

from __future__ import annotations

from typing import Any

from . import GracefulInterrupt
from .checkpoint import CheckpointStore
from .control import StopController
from .analysis import classify_lag_ratio
from .errors import (
    E_BUDGET_INVALID,
    E_DIGEST_LENGTH_INVALID,
    E_INPUT_JSON_INVALID,
    E_MANIFEST_DUPLICATE_SHARD,
    E_TERMINAL_REFERENCE_INVALID,
    BusinessError,
)
from .ledger import BudgetLedger
from .model import InputBundle, RepairEvent, Shard, Terminal
from .planner import PlannedBatch, Planner
from .repository import BatchCommit, Repository
from .transport import (
    OUTCOME_DIGEST_MISMATCH,
    OUTCOME_MISSING,
    OUTCOME_REPAIRED,
    TransportOracle,
)


class Runner:
    def __init__(
        self,
        bundle: InputBundle,
        repository: Repository,
        checkpoint: CheckpointStore,
        controller: StopController | None = None,
        *,
        shard_delay: float = 0.0,
        max_batches: int | None = None,
    ) -> None:
        self.bundle = bundle
        self.repo = repository
        self.checkpoint = checkpoint
        self.controller = controller or StopController()
        self.shard_delay = max(0.0, shard_delay)
        self.max_batches = max_batches
        self.planner = Planner(bundle.policy)
        self.oracle = TransportOracle(bundle.faults)
        self.ledger: BudgetLedger = repository.rebuild_ledger()
        self.applied_events = repository.applied_event_seqs()
        self.clock = float(repository.global_state()["logical_clock"])
        self.status = "RUNNING"
        self.block_reason: str | None = None
        self.block_details: dict[str, Any] = {}
        self.wait_records: list[dict[str, Any]] = []
        self.event_effects: list[dict[str, Any]] = []
        self.batch_reports: list[dict[str, Any]] = []
        self.committed_batches = int(repository.last_committed_batch_seq())

    def checkpoint_data(self, *, completed: bool) -> dict[str, Any]:
        return {
            "run_id": self.repo.get_meta("run_id", ""),
            "input_fingerprint": self.bundle.fingerprint,
            "last_committed_batch_seq": self.repo.last_committed_batch_seq(),
            "last_batch_id": self.repo.global_state()["last_batch_id"],
            "logical_clock": self.clock,
            "run_status": self.status,
            "completed": completed,
            "ledger_totals": self.ledger.totals(),
            "applied_event_seqs": sorted(self.applied_events),
        }

    def write_checkpoint(self, *, completed: bool = False) -> None:
        self.checkpoint.write(self.checkpoint_data(completed=completed))

    def _count_unresolved(self) -> int:
        row = self.repo.conn.execute(
            "SELECT COUNT(*) AS count FROM shards WHERE is_lagging=1 AND status != 'REPAIRED'"
        ).fetchone()
        return int(row["count"])

    def _next_unapplied_event_time(self) -> float | None:
        times = [
            event.logical_time
            for event in self.bundle.events
            if event.event_seq not in self.applied_events and event.logical_time > self.clock + 1e-9
        ]
        return min(times) if times else None

    def _apply_event(self, event: RepairEvent) -> None:
        terminal_map = {terminal["terminal_id"]: terminal for terminal in self.repo.list_terminals()}
        online: bool | None = None
        budget_entry = None
        added_terminal: dict[str, Any] | None = None
        added_shards: list[dict[str, Any]] | None = None

        if event.type in {"terminal_online", "terminal_offline"}:
            if event.terminal_id not in terminal_map:
                raise BusinessError(
                    E_INPUT_JSON_INVALID,
                    f"事件 {event.event_seq} 引用未知终端 {event.terminal_id}",
                    details={"event_seq": event.event_seq, "terminal_id": event.terminal_id},
                )
            online = event.type == "terminal_online"
            effect = (
                f"终端 {event.terminal_id} 状态切换为 {'在线/新接入' if online else '离线'}；"
                "当前已冻结批次账目不回溯，变更从下一批次边界起参与规划。"
            )
        elif event.type == "budget_append":
            amount = event.amount
            if amount is None:
                amount = event.payload.get("amount")
            if amount is None:
                raise BusinessError(E_BUDGET_INVALID, f"预算追加事件 {event.event_seq} 缺少 amount")
            amount = int(amount)
            budget_entry = self.ledger.append_budget(
                amount,
                event.logical_time,
                f"event_seq={event.event_seq}:budget_append",
            )
            effect = f"源站读取预算追加 {amount} 字节；既有冻结/消耗账目保持不变，新上限为 {self.ledger.cap}。"
        elif event.type == "terminal_added":
            terminal_data = event.payload.get("terminal")
            raw_shards = event.payload.get("shards", [])
            if not isinstance(terminal_data, dict) or not isinstance(raw_shards, list):
                raise BusinessError(
                    E_INPUT_JSON_INVALID,
                    f"terminal_added 事件 {event.event_seq} 必须包含 terminal 对象和 shards 数组",
                    details={"event_seq": event.event_seq},
                )
            terminal_id = str(terminal_data.get("terminal_id", ""))
            if not terminal_id or terminal_id in terminal_map:
                raise BusinessError(
                    E_TERMINAL_REFERENCE_INVALID,
                    f"terminal_added 事件 {event.event_seq} 的终端标识非法或已存在: {terminal_id}",
                    details={"event_seq": event.event_seq, "terminal_id": terminal_id},
                )
            last_commit_seq = int(terminal_data.get("last_commit_seq", 0))
            urgency_weight = int(terminal_data.get("urgency_weight", 0))
            held_shards = list(terminal_data.get("held_shards", []))
            source_id = str(terminal_data.get("source_id", "CENTRAL"))
            is_online = bool(terminal_data.get("online", True))
            existing_shard_ids = {str(shard["shard_id"]) for shard in self.repo.list_shards()}
            event_shard_rows: list[dict[str, Any]] = []
            lag_count = 0
            lag_bytes = 0
            for raw_shard in raw_shards:
                if not isinstance(raw_shard, dict):
                    raise BusinessError(E_INPUT_JSON_INVALID, f"事件 {event.event_seq} 包含非法分片记录")
                shard_id = str(raw_shard.get("shard_id", ""))
                if not shard_id or shard_id in existing_shard_ids:
                    raise BusinessError(
                        E_MANIFEST_DUPLICATE_SHARD,
                        f"新接入事件包含重复或已存在分片标识 {shard_id}",
                        details={"event_seq": event.event_seq, "shard_id": shard_id},
                    )
                bytes_size = int(raw_shard.get("bytes", 0))
                commit_seq = int(raw_shard.get("commit_seq", 0))
                digest = str(raw_shard.get("digest", ""))
                if bytes_size <= 0 or commit_seq < 0 or len(digest) != self.bundle.policy.digest_length:
                    raise BusinessError(
                        E_DIGEST_LENGTH_INVALID if len(digest) != self.bundle.policy.digest_length else E_INPUT_JSON_INVALID,
                        f"新接入分片 {shard_id} 的字节数、序号或摘要非法",
                        details={"event_seq": event.event_seq, "shard_id": shard_id},
                    )
                is_lagging = commit_seq > last_commit_seq
                if is_lagging:
                    lag_count += 1
                    lag_bytes += bytes_size
                event_shard_rows.append(
                    {
                        "shard_id": shard_id,
                        "terminal_id": terminal_id,
                        "category": str(raw_shard.get("category", "unknown")),
                        "bytes": bytes_size,
                        "expected_digest": digest.lower(),
                        "commit_seq": commit_seq,
                        "is_lagging": 1 if is_lagging else 0,
                        "status": "PENDING" if is_lagging else "CURRENT",
                    }
                )
            ratio = lag_count / len(event_shard_rows) if event_shard_rows else 0.0
            level, level_rank = classify_lag_ratio(ratio)
            added_terminal = {
                "terminal_id": terminal_id,
                "name": str(terminal_data.get("name", terminal_id)),
                "urgency_weight": urgency_weight,
                "last_commit_seq": last_commit_seq,
                "initial_last_commit_seq": last_commit_seq,
                "held_shards": held_shards,
                "source_id": source_id,
                "online": is_online,
                "initial_online": is_online,
                "lag_count_initial": lag_count,
                "lag_ratio_initial": ratio,
                "lag_level": level,
            }
            added_shards = event_shard_rows
            effect = (
                f"新终端 {terminal_id} 在逻辑时刻 {event.logical_time} 的批次边界接入；"
                f"登记 {len(event_shard_rows)} 个分片，其中落后 {lag_count} 个 / {lag_bytes} 字节，等级 {level}。"
            )
        else:
            raise BusinessError(
                E_INPUT_JSON_INVALID,
                f"运行循环不支持的事件类型 {event.type}",
                details={"event_seq": event.event_seq, "type": event.type},
            )

        applied_batch_seq = self.repo.last_committed_batch_seq()
        self.repo.apply_boundary_event(
            event,
            online=online,
            budget_entry=budget_entry,
            budget_cap=self.ledger.cap,
            applied_batch_seq=applied_batch_seq,
            applied_logical_time=event.logical_time,
            logical_clock=self.clock,
            detail=effect,
            run_id=self.repo.get_meta("run_id", ""),
            added_terminal=added_terminal,
            added_shards=added_shards,
        )
        if added_terminal is not None and added_shards is not None:
            self.bundle.terminals.append(
                Terminal(
                    terminal_id=added_terminal["terminal_id"],
                    name=added_terminal["name"],
                    urgency_weight=added_terminal["urgency_weight"],
                    last_commit_seq=added_terminal["last_commit_seq"],
                    held_shards=list(added_terminal["held_shards"]),
                    source_id=added_terminal["source_id"],
                    online=added_terminal["online"],
                )
            )
            for shard_row in added_shards:
                self.bundle.shards.append(
                    Shard(
                        shard_id=shard_row["shard_id"],
                        terminal_id=shard_row["terminal_id"],
                        category=shard_row["category"],
                        bytes=shard_row["bytes"],
                        digest=shard_row["expected_digest"],
                        commit_seq=shard_row["commit_seq"],
                    )
                )
        self.applied_events.add(event.event_seq)
        self.event_effects.append(
            {
                "event_seq": event.event_seq,
                "logical_time": event.logical_time,
                "type": event.type,
                "terminal_id": event.terminal_id,
                "amount": event.amount,
                "applied_after_batch_seq": applied_batch_seq,
                "effect": effect,
            }
        )

    def _apply_due_events(self, clock: float) -> None:
        for event in self.bundle.events:
            if event.event_seq in self.applied_events:
                continue
            if event.logical_time > clock + 1e-9:
                continue
            self._apply_event(event)

    def _compute_terminal_cursors(self, batch: PlannedBatch, status_after: dict[str, str]) -> list[dict[str, Any]]:
        all_shards = self.repo.list_shards()
        terminals = {terminal["terminal_id"]: terminal for terminal in self.repo.list_terminals()}
        updates: list[dict[str, Any]] = []
        for terminal_id in batch.terminal_ids:
            terminal = terminals[terminal_id]
            cursor = int(terminal["initial_last_commit_seq"])
            terminal_shards = sorted(
                [shard for shard in all_shards if shard["terminal_id"] == terminal_id],
                key=lambda shard: (int(shard["commit_seq"]), str(shard["shard_id"])),
            )
            for shard in terminal_shards:
                commit_seq = int(shard["commit_seq"])
                if commit_seq <= cursor:
                    continue
                status = status_after.get(str(shard["shard_id"]), str(shard["status"]))
                if status == OUTCOME_REPAIRED:
                    cursor = commit_seq
                else:
                    break
            updates.append(
                {
                    "terminal_id": terminal_id,
                    "last_commit_seq": cursor,
                    "updated_batch_seq": batch.batch_seq,
                }
            )
        return updates

    def _execute_and_commit(self, batch: PlannedBatch) -> dict[str, Any]:
        shard_rows = {str(shard["shard_id"]): shard for shard in self.repo.list_shards()}
        results: list[dict[str, Any]] = []
        shard_updates: list[dict[str, Any]] = []
        status_after: dict[str, str] = {}

        for item in batch.items:
            self.controller.check()
            shard_id = str(item["shard_id"])
            current = shard_rows[shard_id]
            attempt = int(current["attempts"]) + 1
            transfer = self.oracle.receive(current, attempt)
            result = {
                "batch_id": batch.batch_id,
                "batch_seq": batch.batch_seq,
                "shard_id": shard_id,
                "terminal_id": str(item["terminal_id"]),
                "attempt": attempt,
                "outcome": transfer.outcome,
                "expected_digest": str(current["expected_digest"]),
                "observed_digest": transfer.observed_digest,
                "detail": transfer.detail,
                "error_code": transfer.error_code,
            }
            results.append(result)

            if transfer.outcome == OUTCOME_REPAIRED:
                status = "REPAIRED"
                observed = transfer.observed_digest
                error_code = None
                repaired_batch_seq: int | None = batch.batch_seq
            elif transfer.outcome == OUTCOME_DIGEST_MISMATCH:
                status = "DIGEST_MISMATCH"
                observed = transfer.observed_digest
                error_code = transfer.error_code
                repaired_batch_seq = None
            else:
                status = "MISSING"
                observed = None
                error_code = transfer.error_code
                repaired_batch_seq = None

            shard_updates.append(
                {
                    "shard_id": shard_id,
                    "status": status,
                    "attempts": attempt,
                    "observed_digest": observed,
                    "last_batch_id": batch.batch_id,
                    "last_error_code": error_code,
                    "repaired_batch_seq": repaired_batch_seq,
                    "updated_batch_seq": batch.batch_seq,
                }
            )
            status_after[shard_id] = status
            self.controller.sleep(self.shard_delay)

        terminal_updates = self._compute_terminal_cursors(batch, status_after)
        freeze_entry = self.ledger.freeze(
            batch.batch_id,
            batch.bandwidth_bytes,
            batch.logical_start,
            "batch_read_freeze_by_shard_bytes",
        )
        release_entry, settle_entry = self.ledger.complete_freeze(
            batch.batch_id,
            batch.bandwidth_bytes,
            batch.logical_end,
            "source_read_completed_and_quota_settled",
        )
        ledger_entries = [freeze_entry, release_entry, settle_entry]

        success_results = [result for result in results if result["outcome"] == OUTCOME_REPAIRED]
        mismatch_results = [result for result in results if result["outcome"] == OUTCOME_DIGEST_MISMATCH]
        missing_results = [result for result in results if result["outcome"] == OUTCOME_MISSING]
        result_summary = {
            "success_count": len(success_results),
            "digest_mismatch_count": len(mismatch_results),
            "missing_count": len(missing_results),
            "success_shard_ids": [result["shard_id"] for result in success_results],
            "digest_mismatch": [
                {
                    "shard_id": result["shard_id"],
                    "terminal_id": result["terminal_id"],
                    "attempt": result["attempt"],
                    "expected_digest": result["expected_digest"],
                    "observed_digest": result["observed_digest"],
                    "detail": result["detail"],
                }
                for result in mismatch_results
            ],
            "missing": [
                {
                    "shard_id": result["shard_id"],
                    "terminal_id": result["terminal_id"],
                    "attempt": result["attempt"],
                    "detail": result["detail"],
                }
                for result in missing_results
            ],
            "retry_eligible_shard_ids": [
                result["shard_id"]
                for result in results
                if result["outcome"] != OUTCOME_REPAIRED
            ],
        }

        batch_record = {
            "batch_id": batch.batch_id,
            "batch_seq": batch.batch_seq,
            "status": "COMMITTED",
            "logical_start": batch.logical_start,
            "logical_end": batch.logical_end,
            "terminal_ids": batch.terminal_ids,
            "shard_ids": [str(item["shard_id"]) for item in batch.items],
            "bandwidth_requested_bytes": batch.bandwidth_requested_bytes,
            "bandwidth_bytes": batch.bandwidth_bytes,
            "budget_split": batch.budget_split,
            "rate_limit_bps": batch.rate_limit_bps,
            "terminal_rates_bps": batch.terminal_rates_bps,
            "decision": batch.decision,
            "result_summary": result_summary,
            "freeze_amount": batch.bandwidth_bytes,
            "release_amount": batch.bandwidth_bytes,
            "committed_at_logical": batch.logical_end,
        }
        commit = BatchCommit(
            batch=batch_record,
            shard_updates=shard_updates,
            terminal_updates=terminal_updates,
            results=results,
            ledger_entries=ledger_entries,
            global_seq=batch.batch_seq,
            logical_clock=batch.logical_end,
        )
        self.repo.commit_batch(commit)

        report = {
            **batch_record,
            "results": results,
            "ledger_entries": [entry.to_dict() for entry in ledger_entries],
            "terminal_cursor_after": {update["terminal_id"]: update["last_commit_seq"] for update in terminal_updates},
        }
        self.batch_reports.append(report)
        return report

    def run(self) -> "Runner":
        if self.repo.global_state()["run_status"] == "COMPLETED" and self.checkpoint.exists():
            self.status = "COMPLETED"
            self.clock = float(self.repo.global_state()["logical_clock"])
            return self

        while True:
            self.controller.check()
            self._apply_due_events(self.clock)
            outcome = self.planner.plan_next(self.repo, self.ledger, self.clock)

            if outcome.batch is None:
                if self._count_unresolved() == 0:
                    self.status = "COMPLETED"
                    break
                next_time = self._next_unapplied_event_time()
                if next_time is not None and next_time > self.clock + 1e-9:
                    self.wait_records.append(
                        {
                            "logical_clock_before": self.clock,
                            "advanced_to_logical_time": next_time,
                            "reason": outcome.reason,
                            "details": outcome.details,
                        }
                    )
                    self.clock = next_time
                    continue
                self.status = "INCOMPLETE"
                self.block_reason = outcome.reason
                self.block_details = outcome.details
                break

            batch_report = self._execute_and_commit(outcome.batch)
            self.committed_batches += 1
            self.clock = float(batch_report["logical_end"])
            self.write_checkpoint(completed=False)

            if self.max_batches is not None and self.committed_batches >= self.max_batches:
                self.status = "MAX_BATCHES"
                break

        if self.status == "COMPLETED":
            self.repo.mark_completed("COMPLETED")
            self.write_checkpoint(completed=True)
        elif self.status == "INCOMPLETE":
            self.repo.mark_completed("HOLD")
            self.write_checkpoint(completed=False)
        return self
