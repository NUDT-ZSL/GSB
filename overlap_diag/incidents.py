from __future__ import annotations

from typing import Any

from .errors import BusinessError
from .simulator import (
    BANDWIDTH_INSUFFICIENT,
    BUCKET_NOT_READY,
    STARTUP_OVERHEAD,
    WAIT_CLASSES,
    simulate,
)
from .util import rounded
from .validation import PreparedInputs


def build_injection(
    *,
    bandwidth_steps: list[int],
    bandwidth_factor: float,
    startup_steps: list[int],
    startup_factor: float,
) -> list[dict[str, Any]]:
    incidents = []
    for step in sorted(set(bandwidth_steps)):
        if step < 1:
            raise BusinessError(
                "E_INVALID_NUMBER",
                "bandwidth injection step must be positive",
                affected_steps=[step],
            )
        if bandwidth_factor <= 0:
            raise BusinessError(
                "E_INVALID_NUMBER",
                "bandwidth factor must be positive",
            )
        incidents.append(
            {
                "step": step,
                "kind": "bandwidth_drop",
                "factor": bandwidth_factor,
                "note": "injected bandwidth collapse",
            }
        )
    for step in sorted(set(startup_steps)):
        if step < 1:
            raise BusinessError(
                "E_INVALID_NUMBER",
                "startup injection step must be positive",
                affected_steps=[step],
            )
        if startup_factor <= 0:
            raise BusinessError(
                "E_INVALID_NUMBER",
                "startup factor must be positive",
            )
        incidents.append(
            {
                "step": step,
                "kind": "startup_spike",
                "factor": startup_factor,
                "note": "injected all-reduce launch spike",
            }
        )
    if not incidents:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "at least one injection step/factor is required",
        )
    return incidents


def _step_map(simulation: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(step["step"]): step for step in simulation["steps"]}


def _bucket_map(step: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(bucket["bucket_id"]): bucket for bucket in step["jobs"]}


def _dominant(wait_by_class: dict[str, float]) -> tuple[str, float]:
    best_class = "none"
    best_value = 0.0
    for wait_class in WAIT_CLASSES:
        value = float(wait_by_class.get(wait_class, 0.0))
        if value > best_value:
            best_value = value
            best_class = wait_class
    return best_class, best_value


def _class_delta(
    before: dict[str, float], after: dict[str, float]
) -> dict[str, float]:
    return {
        name: rounded(float(after.get(name, 0.0)) - float(before.get(name, 0.0)))
        for name in WAIT_CLASSES
    }


def inject_incidents(
    prepared: PreparedInputs,
    *,
    bandwidth_steps: list[int],
    bandwidth_factor: float,
    startup_steps: list[int],
    startup_factor: float,
    startup_share_threshold: float = 0.35,
) -> dict[str, Any]:
    incidents = build_injection(
        bandwidth_steps=bandwidth_steps,
        bandwidth_factor=bandwidth_factor,
        startup_steps=startup_steps,
        startup_factor=startup_factor,
    )
    baseline = simulate(
        prepared,
        scenario="baseline",
        startup_share_threshold=startup_share_threshold,
    )
    injected = simulate(
        prepared,
        scenario="injected",
        extra_incidents=incidents,
        startup_share_threshold=startup_share_threshold,
    )
    base_steps = _step_map(baseline)
    injected_steps = _step_map(injected)
    affected_steps = sorted(
        {
            int(incident["step"])
            for incident in incidents
        }
    )

    step_records = []
    changed_attributions = []
    aggregate_added_by_class = {name: 0.0 for name in WAIT_CLASSES}
    for step_number in affected_steps:
        before = base_steps[step_number]
        after = injected_steps[step_number]
        added_by_class = {
            name: rounded(
                float(after["wait_by_class_us"].get(name, 0.0))
                - float(before["wait_by_class_us"].get(name, 0.0))
            )
            for name in WAIT_CLASSES
        }
        for name, value in added_by_class.items():
            aggregate_added_by_class[name] += value

        before_buckets = _bucket_map(before)
        after_buckets = _bucket_map(after)
        for bucket_id in sorted(after_buckets):
            before_bucket = before_buckets[bucket_id]
            after_bucket = after_buckets[bucket_id]
            before_dominant, before_dominant_us = _dominant(
                before_bucket["wait_by_class_us"]
            )
            after_dominant, after_dominant_us = _dominant(
                after_bucket["wait_by_class_us"]
            )
            class_delta = _class_delta(
                before_bucket["wait_by_class_us"],
                after_bucket["wait_by_class_us"],
            )
            dominant_changed = before_dominant != after_dominant
            class_added = any(value > 0 for value in class_delta.values())
            if not dominant_changed and not class_added:
                continue
            changed_attributions.append(
                {
                    "step": step_number,
                    "bucket_id": bucket_id,
                    "before_dominant_class": before_dominant,
                    "before_dominant_us": rounded(before_dominant_us),
                    "after_dominant_class": after_dominant,
                    "after_dominant_us": rounded(after_dominant_us),
                    "dominant_class_changed": dominant_changed,
                    "wait_by_class_delta_us": class_delta,
                    "before_wait_by_class_us": before_bucket["wait_by_class_us"],
                    "after_wait_by_class_us": after_bucket["wait_by_class_us"],
                    "before_startup_share": before_bucket["startup_share"],
                    "after_startup_share": after_bucket["startup_share"],
                    "comm_start_us": after_bucket["comm_start_us"],
                    "comm_end_us": after_bucket["comm_end_us"],
                }
            )

        step_records.append(
            {
                "step": step_number,
                "before_step_us": before["step_us"],
                "after_step_us": after["step_us"],
                "added_step_us": rounded(
                    float(after["step_us"]) - float(before["step_us"])
                ),
                "before_gpu_tail_wait_us": before["gpu_tail_wait_us"],
                "after_gpu_tail_wait_us": after["gpu_tail_wait_us"],
                "added_gpu_tail_wait_us": rounded(
                    float(after["gpu_tail_wait_us"])
                    - float(before["gpu_tail_wait_us"])
                ),
                "before_comm_idle_wait_us": before["comm_idle_wait_us"],
                "after_comm_idle_wait_us": after["comm_idle_wait_us"],
                "added_comm_idle_wait_us": rounded(
                    float(after["comm_idle_wait_us"])
                    - float(before["comm_idle_wait_us"])
                ),
                "added_communication_wait_us": rounded(
                    float(after["communication_wait_us"])
                    - float(before["communication_wait_us"])
                ),
                "added_wait_by_class_us": added_by_class,
                "before_hardware": before["hardware"],
                "after_hardware": after["hardware"],
            }
        )

    startup_added = aggregate_added_by_class[STARTUP_OVERHEAD]
    bandwidth_added = aggregate_added_by_class[BANDWIDTH_INSUFFICIENT]
    idle_added = aggregate_added_by_class[BUCKET_NOT_READY]
    min_bucket_elements = min(
        int(bucket["grad_elements"])
        for step in injected["steps"]
        for bucket in step["jobs"]
    )
    high_startup_buckets = sum(
        1
        for step in injected["steps"]
        for bucket in step["jobs"]
        if float(bucket["startup_share"]) >= startup_share_threshold
    )
    high_startup_bucket_ids = sorted(
        {
            int(bucket["bucket_id"])
            for step in injected["steps"]
            for bucket in step["jobs"]
            if float(bucket["startup_share"]) >= startup_share_threshold
        }
    )
    startup_added_positive = max(0.0, startup_added)
    bandwidth_added_positive = max(0.0, bandwidth_added)

    if startup_added > max(bandwidth_added, 0.0) and startup_added > 0:
        primary = "small_bucket_startup"
    elif bandwidth_added > max(startup_added, 0.0) and bandwidth_added > 0:
        primary = "bandwidth_not_recovered"
    elif startup_added > 0 and bandwidth_added > 0:
        primary = "mixed"
    elif bandwidth_added > 0:
        primary = "bandwidth_not_recovered"
    elif startup_added > 0:
        primary = "small_bucket_startup"
    else:
        primary = "readiness_shift"

    if primary == "bandwidth_not_recovered":
        verdict = (
            "新增空等主要由带宽骤降后的未恢复带宽造成；"
            f"带宽类新增等待 {bandwidth_added_positive:.3f} us，"
            f"启动类净变化 {startup_added:+.3f} us。"
        )
    elif primary == "small_bucket_startup":
        verdict = (
            "新增空等主要由桶容量过小/启动开销放大造成；"
            f"启动类新增等待 {startup_added_positive:.3f} us，"
            f"带宽类新增等待 {bandwidth_added_positive:.3f} us，"
            f"{high_startup_buckets} 个桶-步实例（{len(high_startup_bucket_ids)} 个桶号）的启动占比达到 "
            f"{startup_share_threshold:.0%} 阈值。"
        )
    elif primary == "mixed":
        verdict = (
            "带宽不足与桶容量过小同时贡献空等；"
            f"带宽类 {bandwidth_added_positive:.3f} us，启动类 {startup_added_positive:.3f} us。"
        )
    else:
        verdict = (
            "空等类别变化主要来自桶就绪顺序移动，"
            f"桶未就绪类新增 {idle_added:.3f} us。"
        )

    bottlenecks = []
    if bandwidth_added > 0:
        bottlenecks.append(
            {
                "class": "bandwidth_not_recovered",
                "added_wait_us": rounded(bandwidth_added),
                "explanation": (
                    "带宽恢复不及时：传输时段被拉长，已就绪桶也无法及时排空。"
                ),
            }
        )
    if startup_added > 0:
        bottlenecks.append(
            {
                "class": "bucket_capacity_too_small",
                "added_wait_us": rounded(startup_added),
                "explanation": (
                    "桶容量过小：all-reduce 启动次数多，单桶有效载荷不足以摊薄启动成本。"
                ),
                "high_startup_share_buckets": high_startup_buckets,
                "high_startup_share_bucket_ids": high_startup_bucket_ids,
                "min_bucket_elements": min_bucket_elements,
            }
        )
    if not bottlenecks:
        bottlenecks.append(
            {
                "class": "bucket_readiness_shift",
                "added_wait_us": rounded(idle_added),
                "explanation": "注入只改变了桶就绪间隙，没有形成新的带宽或启动主瓶颈。",
            }
        )

    baseline_wait = float(baseline["summary"]["communication_wait_us"])
    injected_wait = float(injected["summary"]["communication_wait_us"])
    return {
        "ok": True,
        "scheme_id": prepared.scheme_id,
        "scheme_digest": prepared.scheme_digest,
        "events_digest": prepared.events_digest,
        "incidents": incidents,
        "affected_steps": affected_steps,
        "step_records": step_records,
        "changed_attributions": changed_attributions,
        "aggregate_added_wait_by_class_us": {
            name: rounded(value) for name, value in aggregate_added_by_class.items()
        },
        "baseline": {
            "summary": baseline["summary"],
            "steps": [
                base_steps[step_number] for step_number in affected_steps
            ],
        },
        "injected": {
            "summary": injected["summary"],
            "steps": [
                injected_steps[step_number] for step_number in affected_steps
            ],
        },
        "baseline_communication_wait_us": rounded(baseline_wait),
        "injected_communication_wait_us": rounded(injected_wait),
        "added_communication_wait_us": rounded(injected_wait - baseline_wait),
        "primary_bottleneck": primary,
        "bottlenecks": bottlenecks,
        "verdict": verdict,
    }

