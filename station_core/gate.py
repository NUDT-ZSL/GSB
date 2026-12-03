"""沿依赖声明收集存储/鉴权实例健康等级，执行启动门禁与交接调度。"""

from __future__ import annotations

from typing import Any

from .config import ThresholdConfig
from .model import GRADE_RANK, GRADE_LABEL_CN
from .grading import latest_grade_at
from .timeutil import to_epoch_seconds, to_iso_cst


def _dep_kind(instance_id: str, instance_index: dict[str, dict[str, Any]]) -> str:
    return instance_index.get(instance_id, {}).get("kind", "unknown")


def _ready_time_for_dep(series: list[dict[str, Any]], start_time: int,
                         required_rank: int) -> tuple[int | None, dict[str, Any] | None]:
    """返回依赖在拉起时刻之后首次达到门禁等级的逻辑时刻。

    若拉起时刻当刻（或之前最近一个观测）已达标，则视为拉起即就绪（ready=start）。
    """
    at_start = latest_grade_at(series, start_time)
    if at_start is not None and at_start["grade_rank"] >= required_rank:
        return start_time, at_start
    for point in series:
        if point["eval_time"] >= start_time and point["grade_rank"] >= required_rank:
            return point["eval_time"], point
    return None, at_start


def evaluate_gates(sample: dict[str, Any], grade_series: dict[str, list[dict[str, Any]]],
                   config: ThresholdConfig) -> list[dict[str, Any]]:
    instance_index = {inst["instance_id"]: inst for inst in sample["instances"]}
    required_grade = config.gate.required_grade
    required_rank = GRADE_RANK[required_grade]
    wait_seconds = int(config.gate.wait_seconds)

    horizon_end = max(
        (points[-1]["eval_time"] for points in grade_series.values() if points),
        default=int(sample["base_time"]),
    )
    eval_now = config.gate.eval_time or horizon_end

    decisions: list[dict[str, Any]] = []
    for decl in sample["dependencies"]:
        receiver_id = decl["receiver"]
        receiver = instance_index[receiver_id]
        start_time = receiver.get("start_time")
        if start_time is None:
            continue
        start_time = int(start_time)
        deadline = start_time + wait_seconds

        dep_results: list[dict[str, Any]] = []
        blocking: list[dict[str, Any]] = []
        ready_times: list[int] = []

        for dep_id in decl["depends_on"]:
            series = grade_series.get(dep_id, [])
            grade_at_start = latest_grade_at(series, start_time)
            grade_at_eval = latest_grade_at(series, eval_now)
            ready_time, ready_point = _ready_time_for_dep(series, start_time, required_rank)
            ready_by_deadline = ready_time is not None and ready_time <= deadline
            if ready_by_deadline and ready_time is not None:
                ready_times.append(ready_time)
            else:
                blocking.append({
                    "dep_id": dep_id,
                    "dep_kind": _dep_kind(dep_id, instance_index),
                    "grade_at_deadline": _grade_at_deadline(series, deadline),
                })

            dep_results.append({
                "dep_id": dep_id,
                "dep_kind": _dep_kind(dep_id, instance_index),
                "required_grade": required_grade,
                "grade_at_start": grade_at_start["grade"] if grade_at_start else None,
                "grade_at_start_cn": GRADE_LABEL_CN.get(grade_at_start["grade"], "无观测")
                if grade_at_start else "无观测",
                "grade_at_eval": grade_at_eval["grade"] if grade_at_eval else None,
                "grade_at_eval_cn": GRADE_LABEL_CN.get(grade_at_eval["grade"], "无观测")
                if grade_at_eval else "无观测",
                "ready_time": ready_time,
                "ready_iso": to_iso_cst(ready_time) if ready_time is not None else None,
                "ready_point_grade": ready_point["grade"] if ready_point else None,
                "ready_by_deadline": bool(ready_by_deadline),
                "waited_seconds": (ready_time - start_time) if ready_time is not None else None,
                "status": "ready" if ready_by_deadline else "not_ready",
            })

        self_series = grade_series.get(receiver_id, [])
        self_grade_at_eval = latest_grade_at(self_series, eval_now)

        all_ready = not blocking
        if all_ready:
            verdict = "released"
            released_at = max(ready_times) if ready_times else start_time
            reasons = [
                f"全部 {len(dep_results)} 个依赖（存储/鉴权）等级均不低于门禁等级 "
                f"{GRADE_LABEL_CN[required_grade]}，且在等待时限 {wait_seconds}s 内达成；"
                f"最后就绪时刻 {to_iso_cst(released_at)}，准予启动放行。"
            ]
            wait_remaining = None
            release_margin = deadline - released_at
        else:
            verdict = "blocked"
            released_at = None
            release_margin = None
            wait_remaining = max(0, deadline - eval_now)
            reasons = _build_block_reasons(blocking, dep_results, required_grade,
                                           deadline, eval_now, wait_remaining, wait_seconds)

        decisions.append({
            "instance_id": receiver_id,
            "instance_name": receiver.get("name", receiver_id),
            "kind": "receiver",
            "started_at": start_time,
            "started_iso": to_iso_cst(start_time),
            "gate_required_grade": required_grade,
            "gate_required_grade_cn": GRADE_LABEL_CN[required_grade],
            "wait_budget_seconds": wait_seconds,
            "gate_eval_time": eval_now,
            "gate_eval_iso": to_iso_cst(eval_now),
            "deadline": deadline,
            "deadline_iso": to_iso_cst(deadline),
            "verdict": verdict,
            "verdict_cn": "放行" if verdict == "released" else "拦截",
            "released_at": released_at,
            "released_iso": to_iso_cst(released_at) if released_at is not None else None,
            "wait_remaining_seconds": wait_remaining,
            "release_margin_seconds": release_margin,
            "dependencies": dep_results,
            "blocking_dependencies": [b["dep_id"] for b in blocking],
            "reasons": reasons,
            "self_grade_at_eval": self_grade_at_eval["grade"] if self_grade_at_eval else None,
            "self_grade_at_eval_cn": GRADE_LABEL_CN.get(
                self_grade_at_eval["grade"], "无观测") if self_grade_at_eval else "无观测",
        })

    return decisions


def _grade_at_deadline(series: list[dict[str, Any]], deadline: int) -> str | None:
    point = latest_grade_at(series, deadline)
    return point["grade"] if point else None


def _build_block_reasons(blocking: list[dict[str, Any]], dep_results: list[dict[str, Any]],
                         required_grade: str, deadline: int, eval_now: int,
                         wait_remaining: int, wait_seconds: int) -> list[str]:
    reasons: list[str] = []
    expired = eval_now >= deadline
    for blocker in blocking:
        dep_id = blocker["dep_id"]
        kind_cn = "存储实例" if blocker["dep_kind"] == "storage" else (
            "鉴权实例" if blocker["dep_kind"] == "auth" else "依赖实例")
        dep = next(d for d in dep_results if d["dep_id"] == dep_id)
        grade_at_deadline = blocker["grade_at_deadline"]
        grade_text = GRADE_LABEL_CN.get(grade_at_deadline, "无观测") if grade_at_deadline else "无观测"
        if dep["ready_time"] is not None and dep["ready_time"] > deadline:
            reasons.append(
                f"依赖 {dep_id}（{kind_cn}）在门禁等待时限 {wait_seconds}s 内未达成："
                f"首次达到 {GRADE_LABEL_CN[required_grade]} 的时刻为 "
                f"{dep['ready_iso']}，晚于截止 {to_iso_cst(deadline)}；"
                f"截止时刻其等级为 {grade_text}，超时拦截。"
            )
        elif expired:
            reasons.append(
                f"依赖 {dep_id}（{kind_cn}）等待至截止 {to_iso_cst(deadline)} "
                f"仍未达到门禁等级 {GRADE_LABEL_CN[required_grade]}（截止时等级：{grade_text}），"
                f"门禁等待时限已耗尽，拦截启动。"
            )
        else:
            reasons.append(
                f"依赖 {dep_id}（{kind_cn}）当前等级为 "
                f"{GRADE_LABEL_CN.get(dep['grade_at_eval'], '无观测')}，"
                f"尚未达到门禁等级 {GRADE_LABEL_CN[required_grade]}；"
                f"距等待截止 {to_iso_cst(deadline)} 还剩 {wait_remaining}s，暂不放行。"
            )
    if not reasons:
        reasons.append("依赖未全部满足门禁等级，拦截启动。")
    return reasons


def schedule_handover_requests(sample: dict[str, Any],
                               decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按提交顺序组织交接请求，给出调度/排队/拦截结论。"""
    gate_by_id = {d["instance_id"]: d for d in decisions}
    parsed: list[dict[str, Any]] = []
    for raw in sample["requests"]:
        submit_time = to_epoch_seconds(raw["submit_time"])
        parsed.append({**raw, "submit_time_epoch": submit_time})
    parsed.sort(key=lambda r: (r["submit_time_epoch"], r["request_id"]))

    results: list[dict[str, Any]] = []
    for seq, req in enumerate(parsed, start=1):
        target = req["target_instance"]
        gate = gate_by_id.get(target)
        base = {
            "seq": seq,
            "request_id": req["request_id"],
            "submit_time": req["submit_time_epoch"],
            "submit_iso": to_iso_cst(req["submit_time_epoch"]),
            "target_instance": target,
            "project_id": req["project_id"],
            "packages": req.get("packages"),
        }
        if gate is None:
            results.append({
                **base, "conclusion": "invalid_target", "conclusion_cn": "目标实例不存在",
                "assigned_instance": None, "dispatch_at": None, "queue_until": None,
                "queue_wait_seconds": None, "wait_remaining_at_submit": None,
                "gate_verdict": None, "reason": f"交接请求目标 {target} 不在接收实例声明中。",
            })
            continue

        if gate["verdict"] == "released":
            released_at = gate["released_at"]
            if req["submit_time_epoch"] < released_at:
                results.append({
                    **base,
                    "conclusion": "queued", "conclusion_cn": "排队等待依赖就绪",
                    "assigned_instance": target,
                    "dispatch_at": released_at,
                    "queue_until": released_at,
                    "queue_until_iso": to_iso_cst(released_at),
                    "queue_wait_seconds": released_at - req["submit_time_epoch"],
                    "wait_remaining_at_submit": None,
                    "gate_verdict": "released",
                    "released_iso": gate["released_iso"],
                    "reason": (
                        f"提交时刻 {base['submit_iso']} 早于依赖就绪/放行时刻 "
                        f"{gate['released_iso']}，请求按提交顺序进入 {target} 的交接队列，"
                        f"将于放行时刻调度，排队 {released_at - req['submit_time_epoch']}s，不丢包。"
                    ),
                })
            else:
                results.append({
                    **base,
                    "conclusion": "scheduled", "conclusion_cn": "即时调度",
                    "assigned_instance": target,
                    "dispatch_at": req["submit_time_epoch"],
                    "dispatch_iso": base["submit_iso"],
                    "queue_until": None, "queue_wait_seconds": 0,
                    "wait_remaining_at_submit": None,
                    "gate_verdict": "released",
                    "reason": "目标接收实例门禁已放行且依赖就绪，按提交顺序纳入可调度集合并即时交接。",
                })
        else:
            remaining_at_submit = max(0, gate["deadline"] - req["submit_time_epoch"])
            results.append({
                **base,
                "conclusion": "blocked", "conclusion_cn": "拦截（接收实例未放行）",
                "assigned_instance": None,
                "dispatch_at": None, "queue_until": None,
                "queue_wait_seconds": None,
                "wait_remaining_at_submit": remaining_at_submit,
                "wait_remaining_at_submit_iso": to_iso_cst(gate["deadline"]),
                "gate_verdict": "blocked",
                "reason": "；".join(gate["reasons"]),
            })
    return results


def summarize_scheduling(requests: list[dict[str, Any]],
                          decisions: list[dict[str, Any]]) -> dict[str, Any]:
    released = [d["instance_id"] for d in decisions if d["verdict"] == "released"]
    blocked = [d["instance_id"] for d in decisions if d["verdict"] == "blocked"]
    counts = {"scheduled": 0, "queued": 0, "blocked": 0, "invalid_target": 0}
    for req in requests:
        counts[req["conclusion"]] = counts.get(req["conclusion"], 0) + 1
    return {
        "schedulable_instances": released,
        "released_instances": released,
        "blocked_instances": blocked,
        "request_conclusion_counts": counts,
        "total_requests": len(requests),
    }
