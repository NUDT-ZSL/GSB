from __future__ import annotations

from typing import Any

from .errors import BusinessError
from .simulator import simulate
from .util import rounded
from .validation import validate_inputs


def _bucket_capacity(bucket: Any, prepared: Any) -> int:
    layer_map = {
        layer.layer_id: layer for layer in prepared.steps[0].layers
    }
    return sum(
        layer_map[layer_id].grad_elements for layer_id in bucket.layers
    )


def _table_row(simulation: dict[str, Any], prepared: Any) -> dict[str, Any]:
    summary = simulation["summary"]
    capacities = [
        _bucket_capacity(bucket, prepared) for bucket in prepared.buckets
    ]
    return {
        "scheme_id": prepared.scheme_id,
        "scheme_digest": prepared.scheme_digest,
        "bucket_count": len(prepared.buckets),
        "min_bucket_elements": min(capacities),
        "max_bucket_elements": max(capacities),
        "avg_bucket_elements": rounded(sum(capacities) / len(capacities)),
        "overlap_ratio": summary["overlap_ratio"],
        "avg_step_us": summary["avg_step_us"],
        "step_total_us": summary["step_total_us"],
        "communication_wait_us": summary["communication_wait_us"],
        "gpu_tail_wait_us": summary["gpu_tail_wait_us"],
        "comm_idle_wait_us": summary["comm_idle_wait_us"],
        "communication_busy_us": summary["communication_busy_us"],
        "communication_batches": summary["communication_batches"],
        "communication_launches": summary["communication_launches"],
        "wait_by_class_us": summary["wait_by_class_us"],
        "dominant_wait_class": summary["dominant_wait_class"],
    }


def evaluate_schemes(
    events: dict[str, Any],
    schemes: list[dict[str, Any]],
    *,
    scenario: str = "baseline",
    startup_share_threshold: float = 0.35,
) -> dict[str, Any]:
    if not schemes:
        raise BusinessError("E_SCHEME", "no bucket schemes were supplied")

    simulations = {}
    rows = []
    validation_failures = []
    for scheme in schemes:
        validation = validate_inputs(events, scheme)
        if not validation.ok or validation.prepared is None:
            validation_failures.append(validation.as_dict())
            continue
        prepared = validation.prepared
        simulation = simulate(
            prepared,
            scenario=scenario,
            startup_share_threshold=startup_share_threshold,
        )
        simulations[prepared.scheme_id] = simulation
        rows.append(_table_row(simulation, prepared))

    if validation_failures:
        first_failure = validation_failures[0]
        first_error = first_failure["errors"][0]
        raise BusinessError(
            first_error["code"],
            "one or more bucket schemes failed validation; no comparison was produced",
            affected_buckets=first_error["affected"]["buckets"],
            affected_steps=first_error["affected"]["steps"],
            details={
                "validation_failures": validation_failures,
            },
        )

    rows.sort(
        key=lambda row: (
            -float(row["overlap_ratio"]),
            float(row["avg_step_us"]),
            int(row["bucket_count"]),
            row["scheme_id"],
        )
    )
    best = rows[0]
    runner_up = rows[1] if len(rows) > 1 else None
    per_layer = next((row for row in rows if row["bucket_count"] == max(r["bucket_count"] for r in rows)), None)
    single = next((row for row in rows if row["bucket_count"] == min(r["bucket_count"] for r in rows)), None)

    tradeoff_notes = []
    if runner_up is not None:
        overlap_delta = float(best["overlap_ratio"]) - float(runner_up["overlap_ratio"])
        step_delta = float(best["avg_step_us"]) - float(runner_up["avg_step_us"])
        if overlap_delta > 0:
            tradeoff_notes.append(
                (
                    f"重叠占比领先 {runner_up['scheme_id']} "
                    f"{overlap_delta:.4f}；平均单步代价 {step_delta:+.3f} us。"
                )
            )
        elif step_delta < 0:
            tradeoff_notes.append(
                (
                    f"重叠占比与 {runner_up['scheme_id']} 相同，"
                    f"平均单步少 {abs(step_delta):.3f} us。"
                )
            )
    if per_layer is not None and per_layer["scheme_id"] != best["scheme_id"]:
        tradeoff_notes.append(
            (
                f"逐层一桶为 {per_layer['bucket_count']} 个批，通信启动次数 "
                f"{per_layer['communication_launches']}；其重叠占比 "
                f"{per_layer['overlap_ratio']:.4f}，平均单步 "
                f"{per_layer['avg_step_us']:.3f} us。"
            )
        )
    if single is not None and single["scheme_id"] != best["scheme_id"]:
        tradeoff_notes.append(
            (
                f"单桶容量 {single['max_bucket_elements']} 元素，"
                "只能等最后一个反向层结束，尾等待由带宽和整桶传输主导。"
            )
        )

    buckets = int(best["bucket_count"])
    if buckets == 1:
        bucket_reason = "单桶把启动开销压到最低，但没有可提前发射的已就绪桶"
    elif buckets == max(row["bucket_count"] for row in rows):
        bucket_reason = "逐层桶让通信最早开始，但每次 all-reduce 都要重复启动开销"
    else:
        bucket_reason = (
            f"{buckets} 个桶把容量切到 "
            f"{best['min_bucket_elements']}..{best['max_bucket_elements']} 元素，"
            "在就绪提前量与启动次数之间取得当前最优平衡"
        )

    recommendation = {
        "scheme_id": best["scheme_id"],
        "scheme_digest": best["scheme_digest"],
        "criteria": "overlap_ratio first, avg_step_us second, bucket_count third",
        "bucket_count": best["bucket_count"],
        "overlap_ratio": best["overlap_ratio"],
        "avg_step_us": best["avg_step_us"],
        "communication_batches": best["communication_batches"],
        "reason": (
            f"{best['scheme_id']} 的可归因重叠占比最高（"
            f"{best['overlap_ratio']:.4f}）；{bucket_reason}。"
        ),
        "tradeoffs": tradeoff_notes,
        "runner_up": runner_up["scheme_id"] if runner_up else None,
    }

    return {
        "ok": True,
        "scenario": scenario,
        "startup_share_threshold": startup_share_threshold,
        "events_digest": validate_inputs(events, schemes[0]).prepared.events_digest,
        "comparison": rows,
        "recommendation": recommendation,
        "simulations": simulations,
    }

