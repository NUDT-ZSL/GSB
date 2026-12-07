"""Stage 分区重切、任务依赖 DAG 与分片失败重试账目。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


PROCESS_STAGES = ("normalize", "cascade", "aggregate")


class LedgerSink(Protocol):
    def record_attempt(self, **kwargs: Any) -> None: ...

    def record_retry_round(self, **kwargs: Any) -> None: ...

    def upsert_shard_result(self, **kwargs: Any) -> None: ...

    def load_successful_tasks(self, job_id: str, partition_count: int) -> set[str]: ...


@dataclass
class InventoryItem:
    block_id: str
    train_id: str
    stage: str
    row_count: int

    @classmethod
    def from_block(cls, block: Any) -> "InventoryItem":
        return cls(
            block_id=block.block_id,
            train_id=block.train_id,
            stage=block.stage,
            row_count=block.n,
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "InventoryItem":
        return cls(
            block_id=raw["block_id"],
            train_id=raw["train_id"],
            stage=raw["stage"],
            row_count=int(raw.get("row_count", 0)),
        )

    def key(self) -> tuple[str, str]:
        return self.train_id, self.stage


@dataclass
class ShardPlan:
    partition: int
    items: list[InventoryItem]

    @property
    def block_ids(self) -> list[str]:
        return [item.block_id for item in self.items]

    @property
    def row_count(self) -> int:
        return sum(item.row_count for item in self.items)

    def key_range(self) -> list[str]:
        if not self.items:
            return ["", ""]
        keys = sorted(f"{item.train_id}|{item.stage}" for item in self.items)
        return [keys[0], keys[-1]]

    def range_label(self) -> str:
        first, last = self.key_range()
        return f"p{self.partition:02d} [{first} .. {last}] blocks={len(self.items)} rows={self.row_count}"

    def to_dict(self) -> dict[str, Any]:
        first, last = self.key_range()
        return {
            "partition": self.partition,
            "block_ids": self.block_ids,
            "keys": [list(item.key()) for item in self.items],
            "row_count": self.row_count,
            "key_from": first,
            "key_to": last,
            "range_label": self.range_label(),
        }


@dataclass
class StagePlan:
    job_id: str
    partition_count: int
    shards: list[ShardPlan]
    tasks: list[dict[str, Any]] = field(default_factory=list)
    edges: list[list[str]] = field(default_factory=list)

    def shard_by_partition(self, partition: int) -> ShardPlan:
        return self.shards[partition]

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "partition_count": self.partition_count,
            "shards": [shard.to_dict() for shard in self.shards],
            "tasks": self.tasks,
            "edges": self.edges,
        }


def build_stage_plan(job_id: str, inventory: list[InventoryItem], partition_count: int) -> StagePlan:
    """按分区数重新切分 Stage：按 (列车, 阶段, 块) 排序后做行数均衡连续切分。"""
    p = max(1, int(partition_count))
    ordered = sorted(inventory, key=lambda item: (item.train_id, item.stage, item.block_id))
    total_rows = sum(item.row_count for item in ordered)
    target = total_rows / p if p else 0.0

    buckets: list[list[InventoryItem]] = [[] for _ in range(p)]
    current = 0
    current_rows = 0
    for item in ordered:
        if current < p - 1 and buckets[current] and current_rows + item.row_count > target:
            current += 1
            current_rows = 0
        buckets[current].append(item)
        current_rows += item.row_count

    shards = [ShardPlan(partition=index, items=buckets[index]) for index in range(p)]
    plan = StagePlan(job_id=job_id, partition_count=p, shards=shards)

    tasks: list[dict[str, Any]] = []
    edges: list[list[str]] = []
    for stage in PROCESS_STAGES:
        for shard in shards:
            task_id = f"{stage}#p{shard.partition:02d}"
            tasks.append(
                {
                    "task_id": task_id,
                    "stage": stage,
                    "partition": shard.partition,
                    "shard_range": shard.to_dict(),
                }
            )
    reduce_task = {"task_id": "reduce#p00", "stage": "reduce", "partition": 0, "shard_range": None}
    tasks.append(reduce_task)

    for shard in shards:
        partition = shard.partition
        previous = None
        for stage in PROCESS_STAGES:
            task_id = f"{stage}#p{partition:02d}"
            if previous is not None:
                edges.append([previous, task_id])
            previous = task_id
    for shard in shards:
        edges.append([f"aggregate#p{shard.partition:02d}", "reduce#p00"])

    plan.tasks = tasks
    plan.edges = edges
    return plan


def parse_failure_events(
    raw_events: list[dict[str, Any]], partition_count: int
) -> tuple[dict[tuple[str, int], set[int]], dict[tuple[str, int], str]]:
    """把配置中的失败事件展开为 ``(stage, partition) -> 会失败的尝试号集合``。"""
    fail_at: dict[tuple[str, int], set[int]] = {}
    reasons: dict[tuple[str, int], str] = {}
    for event in raw_events or []:
        plan_pc = event.get("plan_partition_count")
        if plan_pc is not None and int(plan_pc) != int(partition_count):
            continue
        stage = str(event.get("stage", "cascade"))
        partitions: list[int] = []
        if event.get("partition") is not None:
            partitions.append(int(event["partition"]))
        partitions.extend(int(value) for value in event.get("partitions", []))
        range_spec = event.get("partition_range")
        if range_spec:
            start, end = int(range_spec[0]), int(range_spec[1])
            partitions.extend(range(start, end + 1))
        fail_attempt = int(event.get("fail_attempt", 1))
        reason = str(event.get("reason", "分片执行失败"))
        for partition in dict.fromkeys(partitions):
            key = (stage, partition)
            fail_at.setdefault(key, set()).add(fail_attempt)
            reasons[key] = reason
    return fail_at, reasons


def expected_schedule_oracle(scheduling_config: dict[str, Any]) -> dict[str, Any]:
    """生成器内嵌的调度预期：每个分区数计划的首轮失败分片与逐轮重试范围。"""
    raw_events = scheduling_config.get("failure_events", [])
    partition_counts = scheduling_config.get("partition_counts", [scheduling_config.get("partition_count", 8)])
    plans: list[dict[str, Any]] = []
    for p_value in partition_counts:
        p_count = int(p_value)
        fail_at, _ = parse_failure_events(raw_events, p_count)
        first_failed = sorted(
            partition for (stage, partition), attempts in fail_at.items() if 1 in attempts
        )
        max_attempt = max((attempt for attempts in fail_at.values() for attempt in attempts), default=0)
        rounds: list[dict[str, Any]] = []
        retries_by_task: dict[str, int] = {}
        for round_index in range(1, max_attempt + 1):
            partitions = sorted(
                partition
                for (stage, partition), attempts in fail_at.items()
                if round_index in attempts
            )
            if not partitions:
                continue
            task_ids = [f"cascade#p{partition:02d}" for partition in partitions]
            rounds.append(
                {
                    "round": len(rounds) + 1,
                    "failed_attempt": round_index,
                    "retry_attempt": round_index + 1,
                    "task_ids": task_ids,
                    "partitions": partitions,
                }
            )
            for (stage, partition), attempts in fail_at.items():
                if round_index in attempts:
                    retries_by_task[f"{stage}#p{partition:02d}"] = (
                        retries_by_task.get(f"{stage}#p{partition:02d}", 0) + 1
                    )
        plans.append(
            {
                "partition_count": p_count,
                "first_attempt_failed_partitions": first_failed,
                "retry_rounds": rounds,
                "retries_per_task": dict(sorted(retries_by_task.items())),
            }
        )
    return {"partition_counts": [int(p) for p in partition_counts], "plans": plans}


@dataclass
class AttemptRecord:
    task_id: str
    stage: str
    partition: int
    attempt: int
    status: str
    seq: int
    reason: str | None = None
    covered_block_ids: list[str] = field(default_factory=list)
    range_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "stage": self.stage,
            "partition": self.partition,
            "attempt": self.attempt,
            "status": self.status,
            "seq": self.seq,
            "reason": self.reason,
            "covered_block_ids": self.covered_block_ids,
            "range_label": self.range_label,
        }


@dataclass
class RetryRound:
    round: int
    retry_attempt: int
    task_ids: list[str]
    partitions: list[int]
    range_labels: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": self.round,
            "retry_attempt": self.retry_attempt,
            "task_ids": self.task_ids,
            "partitions": self.partitions,
            "range_labels": self.range_labels,
        }


@dataclass
class ScheduleReport:
    job_id: str
    partition_count: int
    plan: StagePlan
    attempts: list[AttemptRecord]
    retry_rounds: list[RetryRound]
    retries_per_task: dict[str, int]
    reused_tasks: list[str]
    final_status: str
    max_retries: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "partition_count": self.partition_count,
            "plan": self.plan.to_dict(),
            "attempts": [attempt.to_dict() for attempt in self.attempts],
            "retry_rounds": [round_.to_dict() for round_ in self.retry_rounds],
            "retries_per_task": self.retries_per_task,
            "reused_tasks": self.reused_tasks,
            "final_status": self.final_status,
            "max_retries": self.max_retries,
            "retry_partition_trace": [
                {"round": round_.round, "partitions": round_.partitions}
                for round_ in self.retry_rounds
            ],
        }


def run_plan(
    plan: StagePlan,
    raw_events: list[dict[str, Any]],
    *,
    max_retries: int = 3,
    ledger: LedgerSink | None = None,
    run_id: str = "",
    resume: bool = False,
    shard_summary: dict[tuple[int, str], dict[str, Any]] | None = None,
) -> ScheduleReport:
    """执行一个分区计划；失败事件只影响指定分片任务，重试只重排受影响分片。"""
    fail_at, reasons = parse_failure_events(raw_events, plan.partition_count)
    shard_summary = shard_summary or {}

    reused: set[str] = set()
    if resume and ledger is not None:
        reused = ledger.load_successful_tasks(plan.job_id, plan.partition_count)

    attempts: list[AttemptRecord] = []
    failed_records: list[AttemptRecord] = []
    seq = 0
    final_status = "success"

    for task in plan.tasks:
        task_id = task["task_id"]
        stage = task["stage"]
        partition = int(task["partition"])
        shard = plan.shard_by_partition(partition) if stage != "reduce" else None
        covered = shard.block_ids if shard is not None else [item.block_id for shard in plan.shards for item in shard.items]
        range_label = shard.range_label() if shard is not None else "reduce: 全分区汇总"

        if task_id in reused:
            attempts.append(
                AttemptRecord(
                    task_id=task_id,
                    stage=stage,
                    partition=partition,
                    attempt=0,
                    status="reused",
                    seq=seq,
                    reason="断点续跑：已完成分片结果保留，跳过执行",
                    covered_block_ids=covered,
                    range_label=range_label,
                )
            )
            continue

        attempt = 1
        while True:
            seq += 1
            will_fail = attempt in fail_at.get((stage, partition), set())
            if will_fail:
                record = AttemptRecord(
                    task_id=task_id,
                    stage=stage,
                    partition=partition,
                    attempt=attempt,
                    status="failed",
                    seq=seq,
                    reason=reasons.get((stage, partition), "分片执行失败"),
                    covered_block_ids=covered,
                    range_label=range_label,
                )
                attempts.append(record)
                failed_records.append(record)
                if ledger is not None:
                    ledger.record_attempt(
                        run_id=run_id,
                        job_id=plan.job_id,
                        partition_count=plan.partition_count,
                        task_id=task_id,
                        stage=stage,
                        partition=partition,
                        attempt=attempt,
                        status="failed",
                        reason=record.reason,
                        seq=seq,
                        covered_block_ids=covered,
                        range_label=range_label,
                    )
                if attempt > max_retries:
                    final_status = "failed"
                    break
                attempt += 1
                continue

            record = AttemptRecord(
                task_id=task_id,
                stage=stage,
                partition=partition,
                attempt=attempt,
                status="success",
                seq=seq,
                covered_block_ids=covered,
                range_label=range_label,
            )
            attempts.append(record)
            if ledger is not None:
                ledger.record_attempt(
                    run_id=run_id,
                    job_id=plan.job_id,
                    partition_count=plan.partition_count,
                    task_id=task_id,
                    stage=stage,
                    partition=partition,
                    attempt=attempt,
                    status="success",
                    reason=None,
                    seq=seq,
                    covered_block_ids=covered,
                    range_label=range_label,
                )
                if stage in PROCESS_STAGES:
                    summary = shard_summary.get((partition, stage), {})
                    ledger.upsert_shard_result(
                        run_id=run_id,
                        job_id=plan.job_id,
                        partition_count=plan.partition_count,
                        stage=stage,
                        partition=partition,
                        block_ids=covered,
                        summary=summary,
                    )
            break
        if final_status == "failed":
            break

    rounds_by_attempt: dict[int, list[AttemptRecord]] = {}
    for record in failed_records:
        rounds_by_attempt.setdefault(record.attempt, []).append(record)
    retry_rounds: list[RetryRound] = []
    for round_index, failed_attempt in enumerate(sorted(rounds_by_attempt), start=1):
        records = rounds_by_attempt[failed_attempt]
        partitions = sorted({record.partition for record in records})
        task_ids = sorted({record.task_id for record in records})
        labels = [plan.shard_by_partition(partition).range_label() for partition in partitions]
        retry_rounds.append(
            RetryRound(
                round=round_index,
                retry_attempt=failed_attempt + 1,
                task_ids=task_ids,
                partitions=partitions,
                range_labels=labels,
            )
        )
        if ledger is not None:
            ledger.record_retry_round(
                run_id=run_id,
                job_id=plan.job_id,
                partition_count=plan.partition_count,
                round=round_index,
                retry_attempt=failed_attempt + 1,
                task_ids=task_ids,
                partitions=partitions,
                range_labels=labels,
            )

    retries_per_task: dict[str, int] = {}
    for record in failed_records:
        retries_per_task[record.task_id] = retries_per_task.get(record.task_id, 0) + 1

    return ScheduleReport(
        job_id=plan.job_id,
        partition_count=plan.partition_count,
        plan=plan,
        attempts=attempts,
        retry_rounds=retry_rounds,
        retries_per_task=dict(sorted(retries_per_task.items())),
        reused_tasks=sorted(reused),
        final_status=final_status,
        max_retries=max_retries,
    )


def run_scheduling(
    config_scheduling: dict[str, Any],
    inventory: list[InventoryItem],
    *,
    job_id: str,
    ledger: LedgerSink | None = None,
    run_id: str = "",
    resume: bool = False,
    shard_summary: dict[tuple[int, str], dict[str, Any]] | None = None,
) -> list[ScheduleReport]:
    """按配置中的分区数序列逐个重新切分 Stage 并执行（含失败重试）。"""
    partition_counts = config_scheduling.get(
        "partition_counts", [config_scheduling.get("partition_count", 8)]
    )
    raw_events = config_scheduling.get("failure_events", [])
    max_retries = int(config_scheduling.get("max_retries", 3))
    reports: list[ScheduleReport] = []
    for plan_seq, p_value in enumerate(partition_counts):
        plan = build_stage_plan(job_id, inventory, int(p_value))
        if ledger is not None:
            ledger.record_plan(
                run_id=run_id,
                job_id=job_id,
                partition_count=int(p_value),
                plan_seq=plan_seq,
                plan_dict=plan.to_dict(),
            )
        reports.append(
            run_plan(
                plan,
                raw_events,
                max_retries=max_retries,
                ledger=ledger,
                run_id=run_id,
                resume=resume,
                shard_summary=shard_summary,
            )
        )
    return reports
