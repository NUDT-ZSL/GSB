"""回滚剧本按依赖顺序逐步模拟 + 回滚后照度与变更前基准比对。"""

from __future__ import annotations

from collections import deque
from typing import Any

from .physics import build_version_ratio_index, channel_active_at, predicted_lux
from .rules import TOL_BREACH, TOL_OK, classify_tolerance, round6

RB_CONFIRMED = "rollback_confirmed"
RB_FAILED_TIMEOUT = "rollback_failed_timeout"
RB_FAILED_MISSING = "rollback_failed_channel_missing"
RB_PENDING = "rollback_pending"


def execution_order(script: dict[str, Any]) -> list[dict[str, Any]]:
    steps = sorted(script["steps"], key=lambda s: int(s["step_no"]))
    by_id = {s["step_id"]: s for s in steps}
    indegree = {sid: len(s.get("depends_on", [])) for sid, s in by_id.items()}
    ready = sorted((s["step_id"] for s in steps if indegree[s["step_id"]] == 0),
                    key=lambda sid: int(by_id[sid]["step_no"]))
    order: list[dict[str, Any]] = []
    queue = deque(ready)
    while queue:
        sid = queue.popleft()
        order.append(by_id[sid])
        for step in steps:
            if sid in step.get("depends_on", []):
                indegree[step["step_id"]] -= 1
                if indegree[step["step_id"]] == 0:
                    queue.append(step["step_id"])
        # 保持同层按 step_no 稳定
        queue = deque(sorted(queue, key=lambda s: int(by_id[s]["step_no"])))
    if len(order) != len(steps):  # 环已在装载校验拦截
        order = steps
    return order


def _forward_effective_version(data: dict[str, Any], tid: str, cid: str | None, horizon: int) -> str | None:
    best_tick = -1
    version = None
    for event in data["events"]["events"]:
        if event["type"] != "terminal_confirm" or event.get("phase", "forward") != "forward":
            continue
        if event.get("terminal_id") != tid or event.get("result") != "applied":
            continue
        if event.get("channel_id") != cid:
            continue
        t = int(event["time"])
        if t <= horizon and t > best_tick:
            best_tick = t
            version = event.get("config_version")
    return version


def _find_rollback_confirm(data: dict[str, Any], tid: str, cid: str | None, version: str,
                           at_tick: int, deadline: int) -> dict[str, Any] | None:
    candidates = []
    for event in data["events"]["events"]:
        if event["type"] != "terminal_confirm" or event.get("phase") != "rollback":
            continue
        if event.get("terminal_id") != tid or event.get("result") != "applied":
            continue
        if event.get("config_version") != version:
            continue
        if event.get("channel_id") != cid:
            continue
        t = int(event["time"])
        if at_tick <= t <= deadline:
            candidates.append(event)
    return min(candidates, key=lambda e: int(e["time"])) if candidates else None


def simulate_rollback(data: dict[str, Any], impact: dict[str, Any]) -> dict[str, Any]:
    policy = data["change"]["policy"]
    rb_policy = policy["rollback"]
    rb_timeout = int(rb_policy["confirm_timeout_ticks"])
    rb_horizon = int(rb_policy["horizon_tick"])
    tolerance = float(rb_policy["tolerance_ratio"])
    alert_ratio = float(rb_policy["step_alert_ratio"])
    state_horizon = int(policy["state_horizon_tick"])

    version_index = build_version_ratio_index(data)
    channels_by_id = {c["channel_id"]: c for c in data["channels"]["channels"]}
    baseline_lux_by_exhibit = {
        item["exhibit_id"]: float(item["baseline_lux"])
        for item in data["baseline"]["exhibits"]
    }
    deps_by_exhibit: dict[str, list[dict[str, Any]]] = {}
    for dep in data["topology"]["exhibit_dependencies"]:
        deps_by_exhibit.setdefault(dep["exhibit_id"], []).append(dep)
    affected_exhibit_ids = [e["exhibit_id"] for e in impact["exhibit_impacts"] if e["affected"]]

    # 初始化每条展项绑定的当前生效版本（前向推演结束时）
    effective_version: dict[tuple[str, str], str] = {}
    for eid, deps in deps_by_exhibit.items():
        for dep in deps:
            key = (dep["terminal_id"], dep["channel_id"])
            if key in effective_version:
                continue
            current = _forward_effective_version(data, dep["terminal_id"], dep["channel_id"], state_horizon)
            if current is None:
                channel = channels_by_id[dep["channel_id"]]
                current = channel.get("baseline_version")
            effective_version[key] = current

    def effective_ratio(key: tuple[str, str]) -> float:
        version = effective_version.get(key)
        return float(version_index.get((key[1], version), 1.0)) if version is not None else 1.0

    def exhibit_conclusion(eid: str) -> dict[str, Any]:
        deps = deps_by_exhibit.get(eid, [])
        ratios = {key: effective_ratio(key) for key in {(d["terminal_id"], d["channel_id"]) for d in deps}}
        lux = predicted_lux(baseline_lux_by_exhibit[eid], deps, ratios)
        design = next(e["design_lux"] for e in data["exhibits"]["exhibits"] if e["exhibit_id"] == eid)
        rel_design = (lux - design) / design
        rel_baseline = (lux - baseline_lux_by_exhibit[eid]) / baseline_lux_by_exhibit[eid]
        status = "alert" if abs(rel_design) > alert_ratio else "ok"
        return {
            "exhibit_id": eid,
            "predicted_lux": round6(lux),
            "design_lux": round6(float(design)),
            "baseline_lux": round6(baseline_lux_by_exhibit[eid]),
            "rel_deviation_vs_design": round6(rel_design),
            "rel_deviation_vs_baseline": round6(rel_baseline),
            "illuminance_status": status,
        }

    steps_out: list[dict[str, Any]] = []
    terminal_flags: dict[str, dict[str, Any]] = {}
    failed_step_ids: list[str] = []

    for exec_index, step in enumerate(execution_order(data["change"]["rollback_script"]), start=1):
        at_tick = int(step["at_tick"])
        deadline = at_tick + rb_timeout
        propagation_results: list[dict[str, Any]] = []
        state_changes: list[dict[str, Any]] = []
        step_failed = False

        for binding in step["bindings"]:
            tid = binding["terminal_id"]
            cid = binding.get("channel_id")
            restore_version = binding["restore_version"]
            key = (tid, cid) if cid is not None else None
            before_version = effective_version.get(key) if key else binding.get("baseline_version")

            channel_ok = True
            if cid is not None:
                channel_ok = channel_active_at(channels_by_id[cid], at_tick)

            if cid is not None and not channel_ok:
                result = RB_FAILED_MISSING
                reason_code = "FAIL_CHANNEL_MISSING"
                decision_tick = at_tick
                confirm_tick = None
                step_failed = True
                terminal_flags[tid] = {"rollback_state": RB_FAILED_MISSING, "reason_code": reason_code}
            else:
                event = _find_rollback_confirm(data, tid, cid, restore_version, at_tick, min(deadline, rb_horizon))
                if event is not None:
                    result = RB_CONFIRMED
                    reason_code = "ROLLBACK_CONFIRMED"
                    confirm_tick = int(event["time"])
                    decision_tick = confirm_tick
                    if key is not None:
                        effective_version[key] = restore_version
                    step_flag = terminal_flags.setdefault(tid, {"rollback_state": RB_CONFIRMED, "reason_code": reason_code})
                    if step_flag["rollback_state"] != RB_FAILED_TIMEOUT:
                        step_flag.update({"rollback_state": RB_CONFIRMED, "reason_code": reason_code})
                elif deadline > rb_horizon:
                    result = RB_PENDING
                    reason_code = "ROLLBACK_PENDING"
                    decision_tick = rb_horizon
                    confirm_tick = None
                else:
                    result = RB_FAILED_TIMEOUT
                    reason_code = "ROLLBACK_CONFIRM_TIMEOUT"
                    decision_tick = deadline
                    confirm_tick = None
                    step_failed = True
                    terminal_flags[tid] = {"rollback_state": RB_FAILED_TIMEOUT, "reason_code": reason_code}

            propagation_results.append({
                "terminal_id": tid,
                "channel_id": cid,
                "restore_version": restore_version,
                "before_version": before_version,
                "after_version": restore_version if result == RB_CONFIRMED else before_version,
                "propagation_result": result,
                "reason_code": reason_code,
                "decision_tick": decision_tick,
                "confirmation_tick": confirm_tick,
            })
            state_changes.append({
                "scope": "binding",
                "terminal_id": tid,
                "channel_id": cid,
                "field": "config_version",
                "before": before_version,
                "after": restore_version if result == RB_CONFIRMED else before_version,
                "tick": decision_tick,
                "change": "restored" if result == RB_CONFIRMED else "unchanged_after_failure",
            })
            state_changes.append({
                "scope": "terminal_propagation",
                "terminal_id": tid,
                "channel_id": cid,
                "field": "rollback_propagation_state",
                "before": "forward_evaluated",
                "after": result,
                "tick": decision_tick,
            })

        exhibit_checks = [exhibit_conclusion(eid) for eid in affected_exhibit_ids]
        if step_failed:
            failed_step_ids.append(step["step_id"])

        steps_out.append({
            "execution_order": exec_index,
            "step_no": int(step["step_no"]),
            "step_id": step["step_id"],
            "title": step.get("title", step["step_id"]),
            "at_tick": at_tick,
            "depends_on": list(step.get("depends_on", [])),
            "dependency_satisfied_by_order": True,
            "propagation_results": propagation_results,
            "state_changes": state_changes,
            "exhibit_illuminance_checks": exhibit_checks,
            "step_result": "failed" if step_failed else "ok",
        })

    # 最终版本清单（仅通道绑定）
    final_versions = [
        {"terminal_id": tid, "channel_id": cid, "version": version,
         "ratio": round6(version_index.get((cid, version), 1.0))}
        for (tid, cid), version in sorted(effective_version.items())
    ]

    # 与变更前基准快照逐展项比对
    comparison_rows: list[dict[str, Any]] = []
    exhibit_ids_ordered = [e["exhibit_id"] for e in data["exhibits"]["exhibits"]]
    for eid in exhibit_ids_ordered:
        deps = deps_by_exhibit.get(eid, [])
        ratios = {(d["terminal_id"], d["channel_id"]): effective_ratio((d["terminal_id"], d["channel_id"])) for d in deps}
        post_lux = predicted_lux(baseline_lux_by_exhibit[eid], deps, ratios)
        baseline_lux = baseline_lux_by_exhibit[eid]
        diff_lux = post_lux - baseline_lux
        diff_ratio = diff_lux / baseline_lux
        status = classify_tolerance(diff_ratio, tolerance)

        root_terminal = None
        root_channel = None
        root_contribution = 0.0
        for dep in deps:
            eff = ratios[(dep["terminal_id"], dep["channel_id"])]
            contrib = float(dep["weight"]) * (eff - 1.0)
            if abs(contrib) > abs(root_contribution):
                root_contribution = contrib
                root_terminal = dep["terminal_id"]
                root_channel = dep["channel_id"]

        impact_ex = next((e for e in impact["exhibit_impacts"] if e["exhibit_id"] == eid), None)
        paths = impact_ex["propagation_paths"] if impact_ex else []
        comparison_rows.append({
            "exhibit_id": eid,
            "baseline_lux": round6(baseline_lux),
            "post_rollback_lux": round6(post_lux),
            "diff_lux": round6(diff_lux),
            "diff_ratio": round6(diff_ratio),
            "tolerance_ratio": tolerance,
            "tolerance_status": status,
            "root_terminal_id": root_terminal if abs(diff_ratio) > 1e-9 else None,
            "root_channel_id": root_channel if abs(diff_ratio) > 1e-9 else None,
            "root_contribution_ratio": round6(root_contribution),
            "propagation_paths": paths,
        })

    nonzero = [r for r in comparison_rows if abs(r["diff_ratio"]) > 1e-9]
    intolerable = [r for r in comparison_rows if r["tolerance_status"] == TOL_BREACH]
    tolerable = [r for r in comparison_rows if r["tolerance_status"] == TOL_OK and abs(r["diff_ratio"]) > 1e-9]
    first_difference = nonzero[0] if nonzero else None
    first_intolerable = intolerable[0] if intolerable else None

    summary = {
        "step_count": len(steps_out),
        "failed_step_count": len(failed_step_ids),
        "failed_step_ids": failed_step_ids,
        "comparison_total": len(comparison_rows),
        "zero_diff_count": len(comparison_rows) - len(nonzero),
        "tolerable_count": len(tolerable),
        "intolerable_count": len(intolerable),
        "fully_recovered": not intolerable and not failed_step_ids,
    }

    return {
        "script_id": data["change"]["rollback_script"].get("script_id", "rollback_script"),
        "steps": steps_out,
        "final_versions": final_versions,
        "terminal_flags": terminal_flags,
        "comparison": {
            "baseline_source": "baseline_snapshot.json (同一生成器无变更注入独立推演)",
            "exhibits": comparison_rows,
            "first_difference": _brief_diff(first_difference),
            "first_intolerable": _brief_diff(first_intolerable),
            "counts": {
                "nonzero": len(nonzero),
                "tolerable": len(tolerable),
                "intolerable": len(intolerable),
            },
        },
        "summary": summary,
    }


def _brief_diff(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "exhibit_id": row["exhibit_id"],
        "diff_ratio": row["diff_ratio"],
        "tolerance_status": row["tolerance_status"],
        "root_terminal_id": row["root_terminal_id"],
        "root_channel_id": row["root_channel_id"],
        "propagation_paths": row["propagation_paths"],
    }
