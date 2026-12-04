"""逐训练步账目 enrichment：重叠占比、命中率、空等归因、瓶颈摘要与重放比对。"""
from __future__ import annotations

import json
from typing import Any


CAUSE_QUEUE = "queue_insufficient"
CAUSE_BACKPRESSURE = "backpressure_recovery_late"
CAUSE_COMM = "comm_not_overlapped"
CAUSE_NONE = "none"

CAUSE_LABELS_CN = {
    CAUSE_QUEUE: "队列不足",
    CAUSE_BACKPRESSURE: "背压未及时恢复",
    CAUSE_COMM: "通信未重叠",
    CAUSE_NONE: "无空等",
}


def _intersection_len(start_a: int, end_a: int, start_b: int, end_b: int) -> int:
    return max(0, min(end_a, end_b) - max(start_a, start_b))


def bp_overlap_for_window(bp_events: list[dict[str, Any]],
                          window_start: int, window_end: int) -> int:
    """样本等待窗口与所有背压暂停区间的交集时长（微秒）。"""
    total = 0
    for event in bp_events:
        pause_start = int(event["pause_t_us"])
        pause_end = event.get("resume_t_us")
        pause_end = int(pause_end) if pause_end is not None else 10**18
        total += _intersection_len(window_start, window_end, pause_start, pause_end)
    return total


def enrich_step_records(records: list[dict[str, Any]],
                        bp_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """在引擎原始步记录上补充重叠账目与归因，返回新列表。"""
    enriched: list[dict[str, Any]] = []
    for record in records:
        row = dict(record)
        step_no = int(row["step_index"]) + 1
        row["step_no"] = step_no

        bw_start, bw_end = (int(v) for v in row["backward_interval"])
        overlap_us = 0
        comm_total_us = 0
        comm_timeline: list[dict[str, Any]] = []
        for bucket in row["buckets"]:
            c_start = int(bucket["comm_start_us"])
            c_end = int(bucket["comm_end_us"])
            duration = int(bucket["comm_duration_us"])
            overlap = _intersection_len(c_start, c_end, bw_start, bw_end)
            overlap_us += overlap
            comm_total_us += duration
            comm_timeline.append({
                "bucket_id": bucket["bucket_id"],
                "batch_id": bucket["batch_id"],
                "ready_at_us": bucket["ready_at_us"],
                "comm_start_us": c_start,
                "comm_end_us": c_end,
                "duration_us": duration,
                "overlap_with_backward_us": overlap,
                "overlap_ratio_for_bucket": (overlap / duration) if duration else 0.0,
                "sent_after_ready": c_start >= int(bucket["ready_at_us"]),
            })
        backward_duration = max(1, bw_end - bw_start)
        row["comm_timeline"] = comm_timeline
        row["comm_total_us"] = comm_total_us
        row["overlap_with_backward_us"] = overlap_us
        row["overlap_ratio_vs_comm"] = (overlap_us / comm_total_us) if comm_total_us else 0.0
        row["overlap_ratio_vs_backward"] = overlap_us / backward_duration
        row["backward_duration_us"] = bw_end - bw_start

        wait_start = int(row["planned_start_us"])
        wait_end = int(row["consume_time_us"])
        row["bp_overlap_sample_wait_us"] = bp_overlap_for_window(
            bp_events, wait_start, wait_end) if int(row["sample_wait_us"]) > 0 else 0

        sample_wait = int(row["sample_wait_us"])
        comm_wait = int(row["comm_join_wait_us"])
        if sample_wait > 0 and row["bp_overlap_sample_wait_us"] > 0:
            cause = CAUSE_BACKPRESSURE
        elif sample_wait > 0:
            cause = CAUSE_QUEUE
        elif comm_wait > 0:
            cause = CAUSE_COMM
        else:
            cause = CAUSE_NONE
        row["attribution"] = cause
        row["attribution_cn"] = CAUSE_LABELS_CN[cause]
        row["idle_wait_us"] = sample_wait + comm_wait
        enriched.append(row)
    return enriched


def build_bottleneck_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {CAUSE_QUEUE: 0, CAUSE_BACKPRESSURE: 0, CAUSE_COMM: 0, CAUSE_NONE: 0}
    step_lists: dict[str, list[dict[str, Any]]] = {code: [] for code in counts}
    total_idle = 0
    for row in records:
        cause = row["attribution"]
        counts[cause] += 1
        total_idle += int(row["idle_wait_us"])
        if cause != CAUSE_NONE:
            step_lists[cause].append({
                "step_no": row["step_no"],
                "step_index": row["step_index"],
                "step_id": row["step_id"],
                "idle_wait_us": int(row["idle_wait_us"]),
                "sample_wait_us": int(row["sample_wait_us"]),
                "comm_join_wait_us": int(row["comm_join_wait_us"]),
                "bp_overlap_sample_wait_us": int(row.get("bp_overlap_sample_wait_us", 0)),
                "attribution_cn": row["attribution_cn"],
            })
    return {
        "policy": (
            "样本等待窗口与背压暂停区间相交 -> 背压未及时恢复；"
            "否则样本等待 -> 队列不足；无样本等待但通信汇合等待 -> 通信未重叠；"
            "其余为无空等。每个空等步仅归因一类。"
        ),
        "idle_step_count": sum(1 for row in records if int(row["idle_wait_us"]) > 0),
        "total_idle_wait_us": total_idle,
        "attribution_counts": counts,
        "attribution_counts_cn": {CAUSE_LABELS_CN[k]: v for k, v in counts.items()},
        "bottleneck_steps": step_lists,
        "step_numbers_by_cause": {
            CAUSE_QUEUE: [item["step_no"] for item in step_lists[CAUSE_QUEUE]],
            CAUSE_BACKPRESSURE: [item["step_no"] for item in step_lists[CAUSE_BACKPRESSURE]],
            CAUSE_COMM: [item["step_no"] for item in step_lists[CAUSE_COMM]],
        },
    }


def build_timeline(records: list[dict[str, Any]]) -> dict[str, Any]:
    steps = []
    for row in records:
        f_start, f_end = (int(v) for v in row["forward_interval"])
        b_start, b_end = (int(v) for v in row["backward_interval"])
        steps.append({
            "step_no": row["step_no"],
            "step_id": row["step_id"],
            "accum": {"group": row["accum_group"], "pos": row["accum_pos"],
                      "size": row["accum_size"]},
            "planned_start_us": row["planned_start_us"],
            "consume_time_us": row["consume_time_us"],
            "step_end_us": row["step_end_us"],
            "sample_wait_interval_us": [row["planned_start_us"], row["consume_time_us"]],
            "forward_interval_us": [f_start, f_end],
            "backward_interval_us": [b_start, b_end],
            "comm_join_wait_interval_us": [b_end, row["comm_join_end_us"]],
            "comm_intervals": row["comm_timeline"],
            "overlap_with_backward_us": row["overlap_with_backward_us"],
            "comm_total_us": row["comm_total_us"],
            "overlap_ratio_vs_comm": row["overlap_ratio_vs_comm"],
            "overlap_ratio_vs_backward": row["overlap_ratio_vs_backward"],
            "attribution": row["attribution"],
        })
    return {"time_unit": "us", "overlap_definition":
            "桶通信区间与本步反向计算区间的半开交集长度之和 / 桶通信总时长",
            "steps": steps}


def build_run_summary(*, scenario: str, seed: int, records: list[dict[str, Any]],
                      trace: list[dict[str, Any]], bp_events: list[dict[str, Any]],
                      consume_cursor: int, total_samples: int,
                      max_allocated_bytes: int, budget_bytes: int) -> dict[str, Any]:
    consumed_sequence = [
        ref["sample_id"] for row in records for ref in row["consumed_samples"]
    ]
    enqueue_count = sum(1 for e in trace if e["event"] == "enqueue")
    dequeue_count = sum(1 for e in trace if e["event"] == "dequeue")
    ready_count = sum(1 for e in trace if e["event"] == "bucket_ready")
    comm_done_count = sum(1 for e in trace if e["event"] == "comm_done")
    pause_count = sum(1 for e in bp_events)
    resumed_count = sum(1 for e in bp_events if e.get("resume_t_us") is not None)
    return {
        "scenario": scenario,
        "seed": seed,
        "step_count": len(records),
        "total_samples": total_samples,
        "consume_cursor": consume_cursor,
        "consumed_sequence_length": len(consumed_sequence),
        "consumed_sequence": consumed_sequence,
        "events": {
            "enqueue": enqueue_count,
            "dequeue": dequeue_count,
            "bucket_ready": ready_count,
            "comm_done": comm_done_count,
            "backpressure_pause": pause_count,
            "backpressure_resume": resumed_count,
            "trace_total": len(trace),
        },
        "memory": {
            "budget_bytes": budget_bytes,
            "max_allocated_bytes": max_allocated_bytes,
            "never_exceed_budget": max_allocated_bytes <= budget_bytes,
        },
        "sequence_integrity": {
            "consumed_matches_order_prefix": consume_cursor == total_samples,
            "no_duplicate_consume": len(set(consumed_sequence)) == len(consumed_sequence),
        },
        "mean_prefetch_hit_rate": (
            sum(r["prefetch_hit_rate"] for r in records) / len(records) if records else 0.0
        ),
        "total_idle_wait_us": sum(int(r["idle_wait_us"]) for r in records),
        "mean_overlap_ratio_vs_comm": (
            sum(r["overlap_ratio_vs_comm"] for r in records) / len(records) if records else 0.0
        ),
    }


def normalize_trace_record(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key != "seq"}


def compare_trace_streams(first: list[dict[str, Any]],
                          second: list[dict[str, Any]]) -> dict[str, Any]:
    """逐条比较域事件序列，返回首个偏离位置与事件类型。"""
    norm_first = [normalize_trace_record(r) for r in first]
    norm_second = [normalize_trace_record(r) for r in second]

    def canonical(record: dict[str, Any]) -> str:
        return json.dumps(record, sort_keys=True, ensure_ascii=False, default=str)

    common = min(len(norm_first), len(norm_second))
    for index in range(common):
        if canonical(norm_first[index]) != canonical(norm_second[index]):
            a = norm_first[index]
            b = norm_second[index]
            return {
                "match": False,
                "first_deviation_index": index,
                "event_type": a.get("event") or b.get("event"),
                "step_index": a.get("step", b.get("step")),
                "first_record": a,
                "second_record": b,
                "reason": "event_record_mismatch",
            }
    if len(norm_first) != len(norm_second):
        longer = norm_first if len(norm_first) > len(norm_second) else norm_second
        tail = longer[common] if common < len(longer) else None
        return {
            "match": False,
            "first_deviation_index": common,
            "event_type": tail.get("event") if tail else None,
            "step_index": tail.get("step") if tail else None,
            "first_record": norm_first[common] if len(norm_first) > common else None,
            "second_record": norm_second[common] if len(norm_second) > common else None,
            "reason": "event_length_mismatch",
            "lengths": [len(norm_first), len(norm_second)],
        }
    return {"match": True, "compared_events": common, "first_deviation_index": None}


def compare_step_records(first: list[dict[str, Any]],
                         second: list[dict[str, Any]]) -> dict[str, Any]:
    """逐训练步比较 enriched 账目，定位首个偏离步与字段。"""
    by_index_a = {int(r["step_index"]): r for r in first}
    by_index_b = {int(r["step_index"]): r for r in second}
    indices = sorted(set(by_index_a) | set(by_index_b))
    for step_index in indices:
        a = by_index_a.get(step_index)
        b = by_index_b.get(step_index)
        if a is None or b is None:
            return {"match": False, "first_step_index": step_index,
                    "first_step_no": step_index + 1, "field": "presence",
                    "expected": a is not None, "actual": b is not None}
        if json.dumps(a, sort_keys=True, ensure_ascii=False, default=str) != \
           json.dumps(b, sort_keys=True, ensure_ascii=False, default=str):
            differing = _first_diff_field(a, b)
            return {"match": False, "first_step_index": step_index,
                    "first_step_no": step_index + 1, "field": differing,
                    "expected": a.get(differing) if differing else a,
                    "actual": b.get(differing) if differing else b}
    return {"match": True, "compared_steps": len(indices), "first_step_index": None}


def _first_diff_field(a: dict[str, Any], b: dict[str, Any], prefix: str = "") -> str:
    for key in sorted(set(a) | set(b)):
        path = f"{prefix}{key}"
        va, vb = a.get(key), b.get(key)
        if isinstance(va, dict) and isinstance(vb, dict):
            sub = _first_diff_field(va, vb, f"{path}.")
            if sub:
                return sub
        elif va != vb:
            return path
    return ""


def compare_full_runs(first_trace: list[dict[str, Any]], first_records: list[dict[str, Any]],
                      second_trace: list[dict[str, Any]], second_records: list[dict[str, Any]],
                      first_bp: list[dict[str, Any]] | None = None,
                      second_bp: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    trace_diff = compare_trace_streams(first_trace, second_trace)
    record_diff = compare_step_records(first_records, second_records)
    bp_diff = None
    if first_bp is not None and second_bp is not None:
        bp_diff = compare_trace_streams(
            [{"event": "bp", **e} for e in first_bp],
            [{"event": "bp", **e} for e in second_bp],
        )
    match = bool(trace_diff["match"] and record_diff["match"] and
                 (bp_diff is None or bp_diff["match"]))
    deviation_step = None
    event_type = None
    if not record_diff["match"]:
        deviation_step = record_diff.get("first_step_no")
    if not trace_diff["match"]:
        event_type = trace_diff.get("event_type")
        if deviation_step is None:
            deviation_step = trace_diff.get("step_index")
            if isinstance(deviation_step, int):
                deviation_step += 1
    return {
        "match": match,
        "trace_comparison": trace_diff,
        "step_account_comparison": record_diff,
        "backpressure_comparison": bp_diff,
        "first_deviation": {
            "step_no": deviation_step,
            "event_type": event_type,
            "record_field": record_diff.get("field") if not record_diff["match"] else None,
        },
    }


def bucket_comm_order(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按通信实际调度/完成顺序抽取桶序列（用于中断续训与不中断运行逐桶核对）。"""
    order = []
    for event in trace:
        if event["event"] == "comm_scheduled":
            order.append({
                "step": event["step"], "bucket_id": event["bucket_id"],
                "batch_id": event["batch_id"],
                "interval_start_us": event["interval_start_us"],
                "interval_end_us": event["interval_end_us"],
            })
    return order


def consumed_sample_sequence(records: list[dict[str, Any]]) -> list[str]:
    return [ref["sample_id"] for row in sorted(records, key=lambda r: r["step_index"])
            for ref in row["consumed_samples"]]
