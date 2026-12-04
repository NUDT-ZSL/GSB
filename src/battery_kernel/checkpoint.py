"""检查点持久化记录的续训前校验。

续训必须先证明检查点与当前分片清单/配置/脚本严格对应，才允许推进位点；
任何缺失或不匹配都抛出带业务码的 :class:`BusinessError`。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import CHECKPOINT_SCHEMA
from .codes import (
    BusinessError,
    CKPT_BAD_JSON,
    CKPT_BUCKET_STATE_INVALID,
    CKPT_CURSOR_OUT_OF_RANGE,
    CKPT_CURSOR_ORDER_GAP,
    CKPT_CONFIG_HASH_MISMATCH,
    CKPT_HEAP_INVALID,
    CKPT_MANIFEST_HASH_MISMATCH,
    CKPT_NOT_FOUND,
    CKPT_QUEUE_REF_INVALID,
    CKPT_RECORD_MISSING,
    CKPT_SCENARIO_MISMATCH,
    CKPT_SCHEMA_VERSION,
    CKPT_SCRIPT_HASH_MISMATCH,
    CKPT_SEED_MISMATCH,
    CKPT_WATER_MISMATCH,
)
from .workspace import ScenarioBundle, read_json

REQUIRED_SECTIONS = [
    "schema", "scenario", "seed", "file_hashes", "queue_water", "consume_cursor", "reader",
    "queues", "movers", "checkout", "step_runtime", "step_records", "buckets",
    "comm", "bp", "heap",
]

KNOWN_EVENTS = {
    "STEP_START", "FORWARD_DONE", "BACKWARD_DONE", "BUCKET_READY",
    "COMM_BUCKET_DONE", "COMM_ENGINE_FREE", "OPTIMIZER_DONE",
    "READ_COMPLETE", "MOVE_COMPLETE",
}


def load_checkpoint_file(path: str | Path, bundle: ScenarioBundle) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise BusinessError(CKPT_NOT_FOUND, f"检查点文件不存在: {path}", {"path": str(path)})
    try:
        snapshot = read_json(path)
    except (json.JSONDecodeError, OSError) as exc:
        raise BusinessError(CKPT_BAD_JSON, f"检查点无法解析为 JSON: {exc}",
                            {"path": str(path)}) from exc
    return validate_checkpoint(snapshot, bundle)


def validate_checkpoint(snapshot: Any, bundle: ScenarioBundle) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise BusinessError(CKPT_BAD_JSON, "检查点根记录不是 JSON 对象")
    missing = [key for key in REQUIRED_SECTIONS if key not in snapshot]
    if missing:
        raise BusinessError(CKPT_RECORD_MISSING, f"检查点缺少必要状态段: {missing}",
                            {"missing": missing})
    if snapshot.get("schema") != CHECKPOINT_SCHEMA:
        raise BusinessError(CKPT_SCHEMA_VERSION,
                            f"检查点 schema 为 {snapshot.get('schema')}，期望 {CHECKPOINT_SCHEMA}")
    if snapshot.get("scenario") != bundle.name:
        raise BusinessError(CKPT_SCENARIO_MISMATCH,
                            f"检查点场景 '{snapshot.get('scenario')}' 与当前场景 '{bundle.name}' 不一致")
    if int(snapshot.get("seed", -1)) != int(bundle.manifest["seed"]):
        raise BusinessError(CKPT_SEED_MISMATCH,
                            f"检查点种子 {snapshot.get('seed')} 与清单种子 {bundle.manifest['seed']} 不一致")

    hashes = bundle.file_hashes()
    recorded = snapshot.get("file_hashes", {})
    hash_codes = {
        "manifest_sha256": CKPT_MANIFEST_HASH_MISMATCH,
        "config_sha256": CKPT_CONFIG_HASH_MISMATCH,
        "script_sha256": CKPT_SCRIPT_HASH_MISMATCH,
    }
    for key, code in hash_codes.items():
        if recorded.get(key) != hashes[key]:
            raise BusinessError(
                code,
                f"检查点记录的 {key}={recorded.get(key)} 与工作区文件哈希 {hashes[key]} 不一致",
                {"recorded": recorded.get(key), "actual": hashes[key]},
            )

    total = int(bundle.manifest["total_samples"])
    cursor = int(snapshot["consume_cursor"])
    if not (0 <= cursor <= total):
        raise BusinessError(CKPT_CURSOR_OUT_OF_RANGE,
                            f"消费位点 {cursor} 超出 [0, {total}]")
    reader = snapshot["reader"]
    reader_next = int(reader["next_index"])
    if not (0 <= reader_next <= total) or reader_next < cursor:
        raise BusinessError(CKPT_CURSOR_OUT_OF_RANGE,
                            f"读取位点 {reader_next} 与消费位点 {cursor} 的关系非法")

    sample_index = {int(item["order_index"]): item for item in bundle.manifest["sample_index"]}
    queue_names = [q["name"] for q in bundle.manifest["queues"]]
    queues = snapshot["queues"]
    if set(queues) != set(queue_names):
        raise BusinessError(CKPT_WATER_MISMATCH,
                            f"检查点队列集合 {sorted(queues)} 与清单声明 {queue_names} 不一致")
    recorded_water = snapshot.get("queue_water")
    if not isinstance(recorded_water, dict) or set(recorded_water) != set(queue_names):
        raise BusinessError(CKPT_WATER_MISMATCH, "检查点 queue_water 段缺失或队列集合不一致")

    all_refs: list[dict[str, Any]] = []
    water_counts: dict[str, int] = {}
    for name in queue_names:
        refs = queues[name]
        if not isinstance(refs, list):
            raise BusinessError(CKPT_WATER_MISMATCH, f"队列 {name} 的水位记录不是列表")
        water_counts[name] = len(refs)
        if int(recorded_water[name]) != water_counts[name]:
            raise BusinessError(
                CKPT_WATER_MISMATCH,
                f"队列 {name} 持久化水位 {recorded_water[name]} 与引用数量 {water_counts[name]} 不一致",
            )
        for ref in refs:
            _validate_ref(ref, sample_index, name)
            all_refs.append(ref)
    for ref in snapshot.get("movers", []) or []:
        if ref is not None:
            _validate_ref(ref, sample_index, "mover")
            all_refs.append(ref)
    for step_key, refs in snapshot.get("checkout", {}).items():
        for ref in refs:
            _validate_ref(ref, sample_index, f"checkout:{step_key}")
            all_refs.append(ref)

    # 消费位点连续性：checkout 中在途样本必须正好是 cursor 之前最近的若干个
    checkout_refs = [ref for refs in snapshot.get("checkout", {}).values() for ref in refs]
    if checkout_refs:
        indices = sorted(int(ref["order_index"]) for ref in checkout_refs)
        if indices != list(range(cursor - len(indices), cursor)):
            raise BusinessError(
                CKPT_CURSOR_ORDER_GAP,
                f"在途消费样本位点 {indices} 与 consume_cursor={cursor} 不构成连续前缀",
            )

    _validate_step_runtime(snapshot, bundle, cursor)
    _validate_buckets(snapshot, bundle)
    _validate_heap(snapshot)
    _validate_bp(snapshot)
    return snapshot


def _validate_ref(ref: Any, sample_index: dict[int, dict], where: str) -> None:
    if not isinstance(ref, dict):
        raise BusinessError(CKPT_QUEUE_REF_INVALID, f"{where} 中的样本引用不是对象")
    try:
        order_index = int(ref["order_index"])
    except (KeyError, TypeError, ValueError) as exc:
        raise BusinessError(CKPT_QUEUE_REF_INVALID, f"{where} 引用缺少 order_index") from exc
    meta = sample_index.get(order_index)
    if meta is None:
        raise BusinessError(CKPT_QUEUE_REF_INVALID,
                             f"{where} 引用的 order_index={order_index} 不在分片清单中")
    for field in ("sample_id", "shard_id", "local_index", "nbytes"):
        if ref.get(field) != meta[field]:
            raise BusinessError(
                CKPT_QUEUE_REF_INVALID,
                f"{where} 样本 {order_index} 的字段 {field}={ref.get(field)} "
                f"与清单 {meta[field]} 不匹配",
                {"order_index": order_index, "field": field,
                 "checkpoint": ref.get(field), "manifest": meta[field]},
            )


def _validate_step_runtime(snapshot: dict, bundle: ScenarioBundle, cursor: int) -> None:
    script_steps = {int(s["step_index"]): s for s in bundle.script["steps"]}
    runtime = snapshot["step_runtime"]
    if not isinstance(runtime, list) or len(runtime) != len(script_steps):
        raise BusinessError(CKPT_RECORD_MISSING, "step_runtime 与事件脚本步数不一致")
    for data in runtime:
        step_index = int(data["step_index"])
        spec = script_steps.get(step_index)
        if spec is None:
            raise BusinessError(CKPT_RECORD_MISSING, f"检查点包含脚本中不存在的 step {step_index}")
        refs = data.get("consumed_refs", [])
        expected = list(spec["sample_order_indices"])
        actual = [int(r["order_index"]) for r in refs]
        if actual and actual != expected:
            raise BusinessError(CKPT_CURSOR_ORDER_GAP,
                                f"step {step_index} 已消费引用 {actual} 与脚本切片 {expected} 不符")
        if data.get("finalized") and step_index < len(script_steps):
            pass
    records = snapshot.get("step_records", [])
    for record in records:
        if int(record["step_index"]) not in script_steps:
            raise BusinessError(CKPT_RECORD_MISSING,
                                f"step_records 包含未知步骤 {record.get('step_index')}")
    if cursor == 0 and records and int(records[-1]["step_index"]) != 0:
        raise BusinessError(CKPT_CURSOR_ORDER_GAP, "消费位点为 0 但存在已完成步账目")


def _validate_buckets(snapshot: dict, bundle: ScenarioBundle) -> None:
    expected: dict[str, dict] = {}
    for step in bundle.script["steps"]:
        for bucket in step["buckets"]:
            key = f"{step['step_index']}::{bucket['bucket_id']}"
            partition = next(b for b in bundle.manifest["gradient_buckets"]
                             if b["bucket_id"] == bucket["bucket_id"])
            expected[key] = {"step": int(step["step_index"]),
                             "bucket_id": bucket["bucket_id"],
                             "params_bytes": int(partition["params_bytes"])}
    states = snapshot["buckets"]
    if not isinstance(states, list) or len(states) != len(expected):
        raise BusinessError(CKPT_BUCKET_STATE_INVALID,
                            f"桶状态数量 {len(states) if isinstance(states, list) else '?'} "
                            f"与桶划分 {len(expected)} 不一致")
    seen = set()
    for state in states:
        key = state.get("key") or f"{state.get('step_index')}::{state.get('bucket_id')}"
        if key not in expected or key in seen:
            raise BusinessError(CKPT_BUCKET_STATE_INVALID, f"非法或重复桶状态: {key}")
        seen.add(key)
        if int(state["params_bytes"]) != expected[key]["params_bytes"]:
            raise BusinessError(CKPT_BUCKET_STATE_INVALID, f"桶 {key} 字节数与清单划分不一致")
        status = state.get("comm_status")
        if status not in {"pending", "queued", "running", "done"}:
            raise BusinessError(CKPT_BUCKET_STATE_INVALID, f"桶 {key} 非法通信状态 {status}")
        if state.get("ready"):
            if state.get("ready_at_us") is None:
                raise BusinessError(CKPT_BUCKET_STATE_INVALID, f"桶 {key} 标记就绪但缺少就绪时刻")
            if status in {"running", "done"}:
                start = state.get("comm_start_us")
                if start is None or start < int(state["ready_at_us"]):
                    raise BusinessError(CKPT_BUCKET_STATE_INVALID,
                                        f"桶 {key} 通信早于就绪时刻，违反未就绪不得发送")
        if status == "done" and state.get("comm_end_us") is None:
            raise BusinessError(CKPT_BUCKET_STATE_INVALID, f"桶 {key} 已完成但缺少通信结束时刻")


def _validate_heap(snapshot: dict) -> None:
    heap = snapshot["heap"]
    if not isinstance(heap, list):
        raise BusinessError(CKPT_HEAP_INVALID, "事件堆不是列表")
    for event in heap:
        if not isinstance(event, list) or len(event) != 4:
            raise BusinessError(CKPT_HEAP_INVALID, f"非法堆事件: {event!r}")
        time_us, seq, kind, payload = event
        if not isinstance(time_us, int) or not isinstance(seq, int) or \
           not isinstance(kind, str) or not isinstance(payload, dict):
            raise BusinessError(CKPT_HEAP_INVALID, f"堆事件字段类型非法: {event!r}")
        if kind not in KNOWN_EVENTS:
            raise BusinessError(CKPT_HEAP_INVALID, f"堆中存在未知事件类型 {kind}")


def _validate_bp(snapshot: dict) -> None:
    bp = snapshot["bp"]
    if not isinstance(bp, dict) or not isinstance(bp.get("events"), list):
        raise BusinessError(CKPT_RECORD_MISSING, "背压状态段非法")
    if bp.get("active"):
        pause = bp.get("pause")
        if not isinstance(pause, dict) or pause.get("pause_id") is None:
            raise BusinessError(CKPT_RECORD_MISSING, "背压激活但缺少暂停记录")
