"""trace 比对：主流程 vs 独立参考排队器、增量合并 vs 全量重算。

比对维度（逐任务逐时刻）：
- 检查点逻辑时刻集合；
- 每个检查点的全局队列顺序；
- 每个任务在每个裁决时刻的 decision / queue_position / instrument /
  waited / priority_level / rank_key；
- 每个检查点各预约窗口配额余额（limit/used/held/remaining）；
- 全局准入顺序 ``(task_id, time, instrument)``。

发现不一致时按处理顺序定位首个差异：检查点序号、逻辑时刻、触发事件序号、
任务标识、字段与期望值/实际值。
"""

from __future__ import annotations

from typing import Any


RECORD_FIELDS = ("decision", "queue_position", "instrument_id", "waited",
                 "priority_level", "rank_key")
BALANCE_FIELDS = ("limit_min", "used_min", "held_min", "remaining_min")


def _checkpoint_event_seq(trace: dict[str, Any], time: int) -> int | None:
    for cp in trace.get("checkpoints", []):
        if cp.get("time") == time:
            seqs = cp.get("trigger_seqs") or []
            return seqs[0] if seqs else None
    return None


def compare_traces(a: dict[str, Any], b: dict[str, Any],
                   label_a: str = "main", label_b: str = "oracle") -> dict[str, Any]:
    """比较两个同构 trace view，返回结构化比对报告。"""
    mismatches: list[dict[str, Any]] = []
    compared_points = 0
    first_diff: dict[str, Any] | None = None

    def add(dim: str, field: str, time: int | None, cp_index: int | None,
            task_id: str | None, expected: Any, actual: Any, detail: str) -> None:
        nonlocal first_diff
        item = {
            "dimension": dim, "field": field, "time": time,
            "checkpoint_index": cp_index,
            "event_seq": _checkpoint_event_seq(a, time) if time is not None else None,
            "task_id": task_id, "expected": expected, "actual": actual,
            "label_a": label_a, "label_b": label_b, "detail": detail,
        }
        mismatches.append(item)
        if first_diff is None:
            first_diff = item

    times_a = list(a.get("checkpoint_times", []))
    times_b = list(b.get("checkpoint_times", []))
    if times_a != times_b:
        earliest = next((i for i, (x, y) in enumerate(zip(times_a, times_b)) if x != y),
                        min(len(times_a), len(times_b)))
        ta = times_a[earliest] if earliest < len(times_a) else None
        add("checkpoint_time", "checkpoint_times", ta, earliest, None,
            times_a[earliest:earliest + 5], times_b[earliest:earliest + 5],
            f"检查点时刻序列不一致（{label_a} 共 {len(times_a)}，{label_b} 共 {len(times_b)}）")

    common_times = [t for t in times_a if t in set(times_b)]
    time_to_cp_index_a = {t: i for i, t in enumerate(times_a)}

    # 1) 队列顺序
    queue_a = a.get("queue_at", {})
    queue_b = b.get("queue_at", {})
    for t in common_times:
        qa = queue_a.get(t, [])
        qb = queue_b.get(t, [])
        compared_points += 1
        if qa != qb:
            cp_index = time_to_cp_index_a.get(t)
            for pos, (x, y) in enumerate(zip(qa, qb), start=1):
                if x != y:
                    add("queue_order", f"position_{pos}", t, cp_index, x, y, x,
                        f"t={t} 队列第 {pos} 位不一致：{label_a}={x} vs {label_b}={y}")
                    break
            else:
                add("queue_order", "length", t, time_to_cp_index_a.get(t), None, qa, qb,
                    f"t={t} 队列长度不一致")

    # 2) 逐任务逐裁决时刻记录
    recs_a = a.get("records_by_task", {})
    recs_b = b.get("records_by_task", {})
    all_tasks = sorted(set(recs_a) | set(recs_b))
    per_task: list[dict[str, Any]] = []
    for task_id in all_tasks:
        map_a = {r["time"]: r for r in recs_a.get(task_id, [])}
        map_b = {r["time"]: r for r in recs_b.get(task_id, [])}
        task_mismatch_count = 0
        for t in sorted(set(map_a) | set(map_b)):
            ra = map_a.get(t)
            rb = map_b.get(t)
            compared_points += 1
            cp_index = time_to_cp_index_a.get(t)
            if ra is None or rb is None:
                task_mismatch_count += 1
                add("task_record", "presence", t, cp_index, task_id,
                    "present" if ra else "missing", "present" if rb else "missing",
                    f"任务 {task_id} 在 t={t} 的裁决记录缺失")
                continue
            for field in RECORD_FIELDS:
                va = ra.get(field)
                vb = rb.get(field)
                if va != vb:
                    task_mismatch_count += 1
                    add("task_record", field, t, cp_index, task_id, va, vb,
                        f"任务 {task_id} t={t} 字段 {field} 不一致：{va!r} vs {vb!r}")
        fa = a.get("task_final", {}).get(task_id, {})
        fb = b.get("task_final", {}).get(task_id, {})
        for field in ("status", "admit_time", "instrument_id", "wait_min", "end_time"):
            if fa.get(field) != fb.get(field):
                task_mismatch_count += 1
                add("task_final", field, fa.get("admit_time"), None, task_id,
                    fa.get(field), fb.get(field),
                    f"任务 {task_id} 终态字段 {field} 不一致")
        per_task.append({
            "task_id": task_id,
            "conclusion": "一致" if task_mismatch_count == 0 else "差异",
            "mismatch_count": task_mismatch_count,
            "main_admit_time": fa.get("admit_time"),
            "ref_admit_time": fb.get("admit_time"),
            "main_instrument": fa.get("instrument_id"),
            "ref_instrument": fb.get("instrument_id"),
            "main_wait_min": fa.get("wait_min"),
            "ref_wait_min": fb.get("wait_min"),
            "main_status": fa.get("status"),
            "ref_status": fb.get("status"),
        })

    # 3) 配额账目余额
    bal_a = a.get("balances", {})
    bal_b = b.get("balances", {})
    for t in common_times:
        ba = bal_a.get(t, {})
        bb = bal_b.get(t, {})
        for key in sorted(set(ba) | set(bb)):
            xa = ba.get(key, {})
            xb = bb.get(key, {})
            for field in BALANCE_FIELDS:
                if xa.get(field) != xb.get(field):
                    add("quota_balance", f"{key}.{field}", t, time_to_cp_index_a.get(t), None,
                        xa.get(field), xb.get(field),
                        f"配额账户 {key} 在 t={t} 的 {field} 不一致")

    # 4) 全局准入顺序
    order_a = [(item["task_id"], item["time"], item["instrument_id"])
               for item in a.get("admission_order", [])]
    order_b = [(item["task_id"], item["time"], item["instrument_id"])
               for item in b.get("admission_order", [])]
    if order_a != order_b:
        for idx, (x, y) in enumerate(zip(order_a, order_b)):
            if x != y:
                add("admission_order", f"admit_seq_{idx + 1}", x[1], None, x[0], x, y,
                    f"第 {idx + 1} 个准入位置不一致：{label_a}={x} vs {label_b}={y}")
                break
        else:
            add("admission_order", "length", None, None, None, len(order_a), len(order_b),
                "准入任务数量不一致")

    matched = not mismatches
    return {
        "matched": matched,
        "compared_points": compared_points,
        "mismatch_count": len(mismatches),
        "first_diff": first_diff,
        "mismatches": mismatches[:50],
        "per_task": per_task,
        "checkpoint_count_a": len(times_a),
        "checkpoint_count_b": len(times_b),
        "task_count_a": len(recs_a),
        "task_count_b": len(recs_b),
    }


def fault_inject_trace(trace: dict[str, Any], task_id: str, time: int,
                       field: str = "queue_position", new_value: Any = 999) -> dict[str, Any]:
    """复制 trace 并注入一处差异，用于验证首差异定位能力（自检用）。"""
    import copy

    mutated = copy.deepcopy(trace)
    for rec in mutated["records_by_task"].get(task_id, []):
        if rec["time"] == time:
            rec[field] = new_value
            break
    return mutated
