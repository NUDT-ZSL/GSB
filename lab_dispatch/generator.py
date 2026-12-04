import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import constants as C
from .config import resolve_path
from .events import sorted_events, write_jsonl
from .ownership import OwnershipEngine
from .tasks import Task, TaskManifest, build_idempotency_key, load_task_manifest


@dataclass
class GenerationResult:
    events_path: Path
    truth_path: Path | None
    event_count: int
    request_count: int
    receipt_count: int
    switch_case_count: int
    seed: int


def _find_task(manifest: TaskManifest, shard_key: str, task_id: str) -> Task:
    task = manifest.lookup(shard_key, task_id)
    if task is None:
        raise ValueError(f"生成器引用了任务清单中不存在的任务: {shard_key}/{task_id}")
    return task


def _expected_request(
    *,
    decision: str,
    idem_result: str = C.IDEM_NEW,
    exec_status: str = "pending",
    **fields: Any,
) -> dict[str, Any]:
    expected: dict[str, Any] = {
        "expected_decision": decision,
        "expected_idem_result": idem_result,
        "expected_exec_status": exec_status,
    }
    expected.update(fields)
    return expected


def generate_events(
    config: dict[str, Any],
    events_path: str | Path | None = None,
    truth_path: str | Path | None = None,
) -> GenerationResult:
    generator_config = config.get("generator")
    if not isinstance(generator_config, dict):
        raise ValueError("配置缺少 generator 参数段")

    seed = int(config.get("seed", 0))
    rng = random.Random(seed)
    observation = config.get("observation", {})
    observation_start = int(observation.get("start", 0))
    observation_end = int(observation.get("end", 2400))
    boundary = str(config.get("kernel", {}).get("interval_boundary", "half_open"))

    tasks_path = resolve_path(config, "tasks")
    manifest = load_task_manifest(tasks_path)
    output_events_path = resolve_path(config, "events", events_path)
    output_truth_path = resolve_path(config, "truth", truth_path) if truth_path is not False else None
    if truth_path is None and "truth" not in config.get("paths", {}):
        output_truth_path = None

    events: list[dict[str, Any]] = []
    truth_rows: list[dict[str, Any]] = []

    def add_event(event: dict[str, Any]) -> dict[str, Any]:
        events.append(event)
        return event

    def add_request(
        *,
        request_id: str,
        time: int,
        shard_key: str,
        task_id: str,
        exec_seq: int,
        node_id: str,
        expected: dict[str, Any],
    ) -> str:
        task = _find_task(manifest, shard_key, task_id)
        key = build_idempotency_key(task.idempotency_prefix, task_id, exec_seq)
        add_event(
            {
                "event_id": f"EVT-{request_id}",
                "time": int(time),
                "type": C.EVENT_REQUEST,
                "request_id": request_id,
                "task_id": task_id,
                "shard_key": shard_key,
                "exec_seq": int(exec_seq),
                "node_id": node_id,
                "expected": expected,
            }
        )
        truth_rows.append(
            {
                "request_id": request_id,
                "time": int(time),
                "shard_key": shard_key,
                "task_id": task_id,
                "exec_seq": int(exec_seq),
                "node_id": node_id,
                "idempotency_key": key,
                "expected": expected,
            }
        )
        return key

    def add_receipt(
        *,
        receipt_id: str,
        request_id: str,
        time: int,
        receipt_no: str,
        node_id: str,
        status: str = C.SUCCESS,
    ) -> None:
        add_event(
            {
                "event_id": f"EVT-{receipt_id}",
                "time": int(time),
                "type": C.EVENT_RECEIPT,
                "receipt_id": receipt_id,
                "request_id": request_id,
                "receipt_no": receipt_no,
                "status": status,
                "node_id": node_id,
            }
        )

    node_configs = {str(item["node_id"]): item for item in generator_config.get("nodes", [])}
    lifecycle_by_node = {
        str(item["node_id"]): item
        for item in generator_config.get("lifecycle", [])
    }

    for node_id in sorted(node_configs):
        node = node_configs[node_id]
        lifecycle = lifecycle_by_node.get(node_id, {})
        priority = int(node["priority"])
        supports = [str(item) for item in node.get("supports", [])]
        up_time = int(lifecycle.get("up_time", 0))
        add_event(
            {
                "event_id": f"EVT-NODE-{node_id}-UP-{up_time}",
                "time": up_time,
                "type": C.EVENT_NODE_UP,
                "node_id": node_id,
                "priority": priority,
                "supports": supports,
                "reason": "generator deterministic node up",
            }
        )
        if "down_time" in lifecycle:
            down_time = int(lifecycle["down_time"])
            add_event(
                {
                    "event_id": f"EVT-NODE-{node_id}-DOWN-{down_time}",
                    "time": down_time,
                    "type": C.EVENT_NODE_DOWN,
                    "node_id": node_id,
                    "supports": supports,
                    "reason": "generator deterministic node down",
                }
            )
        if "up_again_time" in lifecycle:
            up_again_time = int(lifecycle["up_again_time"])
            add_event(
                {
                    "event_id": f"EVT-NODE-{node_id}-UP-{up_again_time}",
                    "time": up_again_time,
                    "type": C.EVENT_NODE_UP,
                    "node_id": node_id,
                    "priority": priority,
                    "supports": supports,
                    "reason": "generator deterministic node reconnect",
                }
            )

    for lease in generator_config.get("leases", []):
        shard_key = str(lease["shard_key"])
        node_id = str(lease["node_id"])
        generation = int(lease["generation"])
        start_time = int(lease["start_time"])
        end_time = int(lease["end_time"])
        lease_id = f"LEASE-{shard_key}-{node_id}-G{generation}"
        add_event(
            {
                "event_id": f"EVT-{lease_id}-{start_time}",
                "time": start_time,
                "type": C.EVENT_LEASE,
                "lease_id": lease_id,
                "action": "grant" if generation == 1 else "renew",
                "shard_key": shard_key,
                "node_id": node_id,
                "generation": generation,
                "start_time": start_time,
                "end_time": end_time,
                "reason": "generator deterministic lease event",
            }
        )

    ownership_engine = OwnershipEngine(events, boundary)

    execution_records: dict[str, dict[str, Any]] = {}
    for case in generator_config.get("execution_cases", []):
        request_id = str(case["request_id"])
        shard_key = str(case["shard_key"])
        task_id = str(case["task_id"])
        exec_seq = int(case["exec_seq"])
        node_id = str(case["node_id"])
        request_time = int(case["time"])
        delay = int(case.get("receipt_delay", 1))
        receipt_id = str(case["receipt_id"])
        receipt_no = str(case.get("receipt_no", receipt_id))
        key = add_request(
            request_id=request_id,
            time=request_time,
            shard_key=shard_key,
            task_id=task_id,
            exec_seq=exec_seq,
            node_id=node_id,
            expected=_expected_request(
                decision=C.DECISION_ADMITTED,
                exec_status=C.SUCCESS,
                expected_owner_node=node_id,
                case_id=str(case.get("case_id", "")),
            ),
        )
        add_receipt(
            receipt_id=receipt_id,
            request_id=request_id,
            time=request_time + delay,
            receipt_no=receipt_no,
            node_id=node_id,
        )
        execution_records[str(case["case_id"])] = {
            "request_id": request_id,
            "receipt_id": receipt_id,
            "receipt_no": receipt_no,
            "key": key,
            "node_id": node_id,
            "time": request_time,
            "shard_key": shard_key,
            "task_id": task_id,
            "exec_seq": exec_seq,
        }

    switch_case_count = 0
    for case in generator_config.get("switch_cases", []):
        switch_case_count += 1
        shard_key = str(case["shard_key"])
        task_id = str(case["task_id"])
        exec_seq = int(case["exec_seq"])
        old_node = str(case["old_node"])
        new_node = str(case["new_node"])
        window_start = int(case["window_start"])
        window_end = int(case["window_end"])
        new_request_id = str(case["new_request_id"])
        old_request_id = str(case["old_request_id"])
        new_time = int(case["new_time"])
        old_time = int(case["old_time"])
        delay = int(case.get("receipt_delay", 1))
        receipt_id = str(case["receipt_id"])
        receipt_no = str(case.get("receipt_no", receipt_id))

        add_request(
            request_id=new_request_id,
            time=new_time,
            shard_key=shard_key,
            task_id=task_id,
            exec_seq=exec_seq,
            node_id=new_node,
            expected=_expected_request(
                decision=C.DECISION_ADMITTED,
                exec_status=C.SUCCESS,
                expected_owner_node=new_node,
                case_id=str(case.get("case_id", "")),
                arbitration="switch_window_winner",
                switch_window_start=window_start,
                switch_window_end=window_end,
                winner_request_id=new_request_id,
                winner_node_id=new_node,
            ),
        )
        add_request(
            request_id=old_request_id,
            time=old_time,
            shard_key=shard_key,
            task_id=task_id,
            exec_seq=exec_seq,
            node_id=old_node,
            expected=_expected_request(
                decision=C.DECISION_SWITCH_LOSER,
                exec_status="blocked",
                expected_owner_node=new_node,
                case_id=str(case.get("case_id", "")),
                arbitration="switch_window_loser",
                switch_window_start=window_start,
                switch_window_end=window_end,
                winner_request_id=new_request_id,
                winner_node_id=new_node,
                expected_reason_code=C.REASON_SWITCH_LOSER,
            ),
        )
        add_receipt(
            receipt_id=receipt_id,
            request_id=new_request_id,
            time=new_time + delay,
            receipt_no=receipt_no,
            node_id=new_node,
        )

    for case in generator_config.get("duplicate_cases", []):
        source = execution_records[str(case["source_case_id"])]
        add_request(
            request_id=str(case["request_id"]),
            time=int(case["time"]),
            shard_key=str(case["shard_key"]),
            task_id=str(case["task_id"]),
            exec_seq=int(case["exec_seq"]),
            node_id=str(case["node_id"]),
            expected=_expected_request(
                decision=C.DECISION_DUPLICATE,
                idem_result=C.IDEM_DUPLICATE,
                exec_status="blocked",
                expected_reason_code=C.REASON_DUPLICATE_EXECUTED,
                first_execution={
                    "request_id": source["request_id"],
                    "node_id": source["node_id"],
                    "time": source["time"],
                    "receipt_no": source["receipt_no"],
                },
                case_id=str(case.get("case_id", "")),
            ),
        )

    for case in generator_config.get("stale_cases", []):
        add_request(
            request_id=str(case["request_id"]),
            time=int(case["time"]),
            shard_key=str(case["shard_key"]),
            task_id=str(case["task_id"]),
            exec_seq=int(case["exec_seq"]),
            node_id=str(case["node_id"]),
            expected=_expected_request(
                decision=C.DECISION_OWNERSHIP_REJECTED,
                exec_status="blocked",
                expected_reason_code=str(case.get("expected_reason_code", C.REASON_NOT_CURRENT_OWNER)),
                case_id=str(case.get("case_id", "")),
            ),
        )

    for case in generator_config.get("gap_cases", []):
        add_request(
            request_id=str(case["request_id"]),
            time=int(case["time"]),
            shard_key=str(case["shard_key"]),
            task_id=str(case["task_id"]),
            exec_seq=int(case["exec_seq"]),
            node_id=str(case["node_id"]),
            expected=_expected_request(
                decision=C.DECISION_OWNERSHIP_REJECTED,
                exec_status="blocked",
                expected_reason_code=str(case.get("expected_reason_code", C.REASON_UNOWNED_LEASE_EXPIRED)),
                case_id=str(case.get("case_id", "")),
            ),
        )

    for case in generator_config.get("dead_cases", []):
        add_request(
            request_id=str(case["request_id"]),
            time=int(case["time"]),
            shard_key=str(case["shard_key"]),
            task_id=str(case["task_id"]),
            exec_seq=int(case["exec_seq"]),
            node_id=str(case["node_id"]),
            expected=_expected_request(
                decision=C.DECISION_OWNERSHIP_REJECTED,
                exec_status="blocked",
                expected_reason_code=str(case.get("expected_reason_code", C.REASON_NODE_DOWN)),
                case_id=str(case.get("case_id", "")),
            ),
        )

    routine_records: list[dict[str, Any]] = []
    routine_count = int(generator_config.get("routine_request_count", 0))
    delay_min = int(generator_config.get("receipt_delay_min", 1))
    delay_max = int(generator_config.get("receipt_delay_max", delay_min))
    shard_keys = sorted(manifest.by_shard().keys())

    for routine_index in range(routine_count):
        shard_key = rng.choice(shard_keys)
        tasks_in_shard = manifest.by_shard()[shard_key]
        chosen_time = None
        owner_node = None
        for _attempt in range(300):
            candidate_time = rng.randint(observation_start + 1, max(observation_start + 2, observation_end - 240))
            evaluation = ownership_engine.evaluate(shard_key, candidate_time)
            if evaluation.state == "primary" and evaluation.owner is not None:
                chosen_time = candidate_time
                owner_node = evaluation.owner.node_id
                break
        if chosen_time is None or owner_node is None:
            raise RuntimeError(f"种子 {seed} 无法为分片 {shard_key} 找到常规请求安全时刻")

        task = rng.choice(tasks_in_shard)
        exec_seq = 300000 + routine_index
        delay = rng.randint(delay_min, delay_max)
        request_id = f"REQ-ROUTINE-{routine_index + 1:04d}"
        receipt_id = f"RCP-ROUTINE-{routine_index + 1:04d}"
        receipt_no = f"RCPT-ROUTINE-{routine_index + 1:05d}"
        add_request(
            request_id=request_id,
            time=chosen_time,
            shard_key=shard_key,
            task_id=task.task_id,
            exec_seq=exec_seq,
            node_id=owner_node,
            expected=_expected_request(
                decision=C.DECISION_ADMITTED,
                exec_status=C.SUCCESS,
                expected_owner_node=owner_node,
                generation_source="seeded_routine",
            ),
        )
        add_receipt(
            receipt_id=receipt_id,
            request_id=request_id,
            time=chosen_time + delay,
            receipt_no=receipt_no,
            node_id=owner_node,
        )
        routine_records.append(
            {
                "request_id": request_id,
                "receipt_id": receipt_id,
                "receipt_no": receipt_no,
                "key": build_idempotency_key(task.idempotency_prefix, task.task_id, exec_seq),
                "node_id": owner_node,
                "time": chosen_time,
                "shard_key": shard_key,
                "task_id": task.task_id,
                "exec_seq": exec_seq,
            }
        )

    routine_duplicate_count = int(generator_config.get("routine_duplicate_count", 0))
    if routine_duplicate_count and routine_records:
        chosen_sources = rng.sample(
            routine_records,
            min(routine_duplicate_count, len(routine_records)),
        )
        for duplicate_index, source in enumerate(chosen_sources, start=1):
            duplicate_time = source["time"] + rng.randint(30, 180)
            add_request(
                request_id=f"REQ-ROUTINE-DUP-{duplicate_index:04d}",
                time=duplicate_time,
                shard_key=source["shard_key"],
                task_id=source["task_id"],
                exec_seq=source["exec_seq"],
                node_id=source["node_id"],
                expected=_expected_request(
                    decision=C.DECISION_DUPLICATE,
                    idem_result=C.IDEM_DUPLICATE,
                    exec_status="blocked",
                    expected_reason_code=C.REASON_DUPLICATE_EXECUTED,
                    first_execution={
                        "request_id": source["request_id"],
                        "node_id": source["node_id"],
                        "time": source["time"],
                        "receipt_no": source["receipt_no"],
                    },
                    generation_source="seeded_routine_duplicate",
                ),
            )

    ordered_events = sorted_events(events)
    seq_by_request: dict[str, int] = {}
    request_count = 0
    receipt_count = 0
    for sequence, event in enumerate(ordered_events, start=1):
        event["seq"] = sequence
        if event.get("type") == C.EVENT_REQUEST:
            request_count += 1
            seq_by_request[str(event["request_id"])] = sequence
        elif event.get("type") == C.EVENT_RECEIPT:
            receipt_count += 1

    output_events_path.parent.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_events_path, ordered_events)

    if output_truth_path is not None:
        ordered_truth = sorted(
            truth_rows,
            key=lambda row: seq_by_request.get(row["request_id"], 10**9),
        )
        for row in ordered_truth:
            row["seq"] = seq_by_request.get(row["request_id"])
        write_jsonl(output_truth_path, ordered_truth)

    return GenerationResult(
        events_path=output_events_path,
        truth_path=output_truth_path,
        event_count=len(ordered_events),
        request_count=request_count,
        receipt_count=receipt_count,
        switch_case_count=switch_case_count,
        seed=seed,
    )
