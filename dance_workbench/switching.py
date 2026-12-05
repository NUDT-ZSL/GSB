from __future__ import annotations

from itertools import product
from typing import Any

from .geometry import composition_fit


def build_timeline_segments(cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """以舞谱换位节点为候选边界，切出成片时间线上的段。

    超出成片总时长的节点（如 N08@45000 > 42000）被时长约束排除。
    """
    duration = int(cfg["timeline"]["program_duration_ms"])
    nodes = sorted(
        (node for node in cfg["nodes"] if int(node["time_ms"]) <= duration),
        key=lambda node: int(node["time_ms"]),
    )
    boundaries = [0] + [int(node["time_ms"]) for node in nodes] + [duration]
    segments: list[dict[str, Any]] = []
    for index in range(len(boundaries) - 1):
        start_ms = boundaries[index]
        end_ms = boundaries[index + 1]
        if index == 0:
            formation_id = cfg["opening"]["formation"]
            focus_queue = cfg["opening"]["focus_queue"]
            left_node_id = None
        else:
            left_node = nodes[index - 1]
            formation_id = left_node["formation"]
            focus_queue = left_node["focus_queue"]
            left_node_id = left_node["id"]
        segments.append(
            {
                "segment_id": f"SEG-{index:02d}",
                "index": index,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "duration_ms": end_ms - start_ms,
                "left_node_id": left_node_id,
                "left_node_time_ms": start_ms if index >= 1 else None,
                "formation_id": formation_id,
                "focus_queue": focus_queue,
            }
        )
    return segments, nodes


def build_cost_matrix(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
    segments: list[dict[str, Any]],
    effective_offsets: dict[str, int],
    camera_durations: dict[str, int],
) -> tuple[dict[str, dict[str, float | None]], dict[str, dict[str, float]], dict[str, dict[str, bool]]]:
    """计算每段每机位的构图适配分、覆盖可行性与段成本。

    段成本 = 1 - 构图适配分；机位录制窗口不能完整覆盖段时该格不可行。
    遮挡不进入切换成本（遮挡由 conflicts 层独立审计并给替代建议）。
    """
    keyframes = {kf["formation_id"]: kf for kf in formations_doc["keyframes"]}
    camera_cfgs = cfg["cameras"]
    cost_matrix: dict[str, dict[str, float | None]] = {}
    fit_matrix: dict[str, dict[str, float]] = {}
    coverage_matrix: dict[str, dict[str, bool]] = {}

    for segment in segments:
        seg_id = segment["segment_id"]
        keyframe = keyframes[segment["formation_id"]]
        cost_matrix[seg_id] = {}
        fit_matrix[seg_id] = {}
        coverage_matrix[seg_id] = {}
        for cam_cfg in camera_cfgs:
            cam_id = cam_cfg["id"]
            offset_ms = int(effective_offsets[cam_id])
            duration_ms = int(camera_durations[cam_id])
            window_start = offset_ms
            window_end = offset_ms + duration_ms
            covered = segment["start_ms"] >= window_start and segment["end_ms"] <= window_end
            placement = keyframe["placements"].get(segment["focus_queue"])
            if placement and placement.get("actors"):
                fit = composition_fit(
                    cfg, cam_cfg, placement["actors"], float(placement.get("orientation_deg", 0.0))
                )
            else:
                fit = 0.0
            fit_matrix[seg_id][cam_id] = fit
            coverage_matrix[seg_id][cam_id] = covered
            cost_matrix[seg_id][cam_id] = None if not covered else round(1.0 - fit, 6)
    return cost_matrix, fit_matrix, coverage_matrix


def _build_switch_records(
    segments: list[dict[str, Any]],
    choices: list[str],
    camera_order: list[str],
) -> list[dict[str, Any]]:
    switches: list[dict[str, Any]] = []
    for index in range(1, len(segments)):
        prev_cam = choices[index - 1]
        next_cam = choices[index]
        if prev_cam == next_cam:
            continue
        segment = segments[index]
        node_id = segment["left_node_id"]
        switch_id = f"SW-{node_id}"
        switches.append(
            {
                "switch_id": switch_id,
                "node_id": node_id,
                "trigger_node_label": None,
                "switch_time_ms": int(segment["start_ms"]),
                "prev_camera_id": prev_cam,
                "next_camera_id": next_cam,
                "prev_camera_name": None,
                "next_camera_name": None,
                "segment_before_id": segments[index - 1]["segment_id"],
                "segment_after_id": segment["segment_id"],
            }
        )
    return switches


def evaluate_plan_constraints(
    cfg: dict[str, Any],
    segments: list[dict[str, Any]],
    choices: list[str],
    switches: list[dict[str, Any]],
    coverage_matrix: dict[str, dict[str, bool]],
) -> dict[str, Any]:
    min_interval = int(cfg["timeline"]["min_switch_interval_ms"])
    program_duration = int(cfg["timeline"]["program_duration_ms"])
    violations: list[dict[str, Any]] = []

    for seg, cam in zip(segments, choices):
        if not coverage_matrix[seg["segment_id"]].get(cam, False):
            violations.append(
                {
                    "type": "camera_not_covering_segment",
                    "segment_id": seg["segment_id"],
                    "camera_id": cam,
                    "start_ms": seg["start_ms"],
                    "end_ms": seg["end_ms"],
                }
            )
        if seg["end_ms"] > program_duration or seg["start_ms"] < 0:
            violations.append(
                {"type": "segment_outside_program", "segment_id": seg["segment_id"]}
            )

    ordered = sorted(switches, key=lambda sw: sw["switch_time_ms"])
    for earlier, later in zip(ordered, ordered[1:]):
        gap = int(later["switch_time_ms"]) - int(earlier["switch_time_ms"])
        if gap < min_interval:
            violations.append(
                {
                    "type": "switch_interval_too_short",
                    "switch_ids": [earlier["switch_id"], later["switch_id"]],
                    "times_ms": [earlier["switch_time_ms"], later["switch_time_ms"]],
                    "gap_ms": gap,
                    "min_interval_ms": min_interval,
                }
            )
    for sw in switches:
        if not (0 <= int(sw["switch_time_ms"]) <= program_duration):
            violations.append({"type": "switch_outside_program", "switch_id": sw["switch_id"]})
    return {
        "min_switch_interval_ms": min_interval,
        "program_duration_ms": program_duration,
        "violation_count": len(violations),
        "violations": violations,
        "constraints_satisfied": len(violations) == 0,
    }


def plan_objective(
    cfg: dict[str, Any],
    segments: list[dict[str, Any]],
    choices: list[str],
    switches: list[dict[str, Any]],
    cost_matrix: dict[str, dict[str, float | None]],
) -> dict[str, float]:
    switch_penalty = float(cfg["timeline"]["switch_penalty"])
    segment_cost_total = 0.0
    for seg, cam in zip(segments, choices):
        value = cost_matrix[seg["segment_id"]][cam]
        segment_cost_total += float(value if value is not None else 1e6)
    switch_cost_total = switch_penalty * len(switches)
    return {
        "segment_cost_total": round(segment_cost_total, 6),
        "switch_cost_total": round(switch_cost_total, 6),
        "switch_count": len(switches),
        "switch_penalty_each": switch_penalty,
        "objective_value": round(segment_cost_total + switch_cost_total, 6),
    }


def solve_switch_plan(
    cfg: dict[str, Any],
    segments: list[dict[str, Any]],
    cost_matrix: dict[str, dict[str, float | None]],
    fit_matrix: dict[str, dict[str, float]],
    coverage_matrix: dict[str, dict[str, bool]],
) -> dict[str, Any]:
    """带最小切换间隔与成片时长约束的 DP 精确求解，返回最优机位方案。"""
    camera_order = [cam["id"] for cam in cfg["cameras"]]
    min_interval = int(cfg["timeline"]["min_switch_interval_ms"])
    switch_penalty = float(cfg["timeline"]["switch_penalty"])

    # 状态: (当前机位下标, 上一次切换时刻ms 或 -1) -> (成本, 机位下标路径)
    dp: dict[tuple[int, int], tuple[float, tuple[int, ...]]] = {}
    first_segment = segments[0]
    for cam_index, cam_id in enumerate(camera_order):
        cost = cost_matrix[first_segment["segment_id"]][cam_id]
        if cost is None:
            continue
        dp[(cam_index, -1)] = (float(cost), (cam_index,))

    for seg_index in range(1, len(segments)):
        segment = segments[seg_index]
        boundary_time = int(segment["start_ms"])
        next_dp: dict[tuple[int, int], tuple[float, tuple[int, ...]]] = {}
        for (prev_cam_index, last_switch_ms), (prev_cost, prev_path) in dp.items():
            prev_cam_id = camera_order[prev_cam_index]
            for cam_index, cam_id in enumerate(camera_order):
                cell_cost = cost_matrix[segment["segment_id"]][cam_id]
                if cell_cost is None:
                    continue
                added = float(cell_cost)
                new_last = last_switch_ms
                if cam_index != prev_cam_index:
                    if last_switch_ms != -1 and boundary_time - last_switch_ms < min_interval:
                        continue
                    added += switch_penalty
                    new_last = boundary_time
                state = (cam_index, new_last)
                candidate = (prev_cost + added, prev_path + (cam_index,))
                existing = next_dp.get(state)
                if existing is None or (candidate[0], candidate[1]) < (existing[0], existing[1]):
                    next_dp[state] = candidate
        dp = next_dp

    if not dp:
        raise RuntimeError("切换裁决无解：没有任何机位组合满足覆盖约束")
    best_state = min(dp.keys(), key=lambda state: (dp[state][0], dp[state][1]))
    best_cost, best_path = dp[best_state]
    choices = [camera_order[index] for index in best_path]
    switches = _build_switch_records(segments, choices, camera_order)
    name_by_id = {cam["id"]: cam.get("name", cam["id"]) for cam in cfg["cameras"]}
    label_by_node = {node["id"]: node.get("label", node["id"]) for node in cfg.get("nodes", [])}
    for sw in switches:
        sw["prev_camera_name"] = name_by_id[sw["prev_camera_id"]]
        sw["next_camera_name"] = name_by_id[sw["next_camera_id"]]
        sw["trigger_node_label"] = label_by_node.get(sw["node_id"])

    segment_records = []
    for seg, cam_id in zip(segments, choices):
        segment_records.append(
            {
                "segment_id": seg["segment_id"],
                "start_ms": seg["start_ms"],
                "end_ms": seg["end_ms"],
                "left_node_id": seg["left_node_id"],
                "focus_queue": seg.get("focus_queue"),
                "camera_id": cam_id,
                "camera_name": name_by_id[cam_id],
                "fit_score": fit_matrix[seg["segment_id"]][cam_id],
                "cost": cost_matrix[seg["segment_id"]][cam_id],
                "covered": coverage_matrix[seg["segment_id"]][cam_id],
            }
        )

    constraints = evaluate_plan_constraints(cfg, segments, choices, switches, coverage_matrix)
    objective = plan_objective(cfg, segments, choices, switches, cost_matrix)
    objective["dp_best_total"] = round(float(best_cost), 6)

    return {
        "schema": "dance-workbench/switch-plan/v1",
        "solver": "constrained_dp_exact",
        "camera_order": camera_order,
        "segments": segment_records,
        "switch_list": switches,
        "constraints": constraints,
        "objective": objective,
    }


def brute_force_optimum(
    cfg: dict[str, Any],
    segments: list[dict[str, Any]],
    cost_matrix: dict[str, dict[str, float | None]],
) -> dict[str, Any]:
    """独立的穷举基准（3 机位 × 8 段 = 6561 种），用于核对 DP 最优值。"""
    camera_order = [cam["id"] for cam in cfg["cameras"]]
    min_interval = int(cfg["timeline"]["min_switch_interval_ms"])
    switch_penalty = float(cfg["timeline"]["switch_penalty"])
    best: tuple[float, tuple[str, ...]] | None = None
    for combo in product(camera_order, repeat=len(segments)):
        total = 0.0
        feasible = True
        for seg, cam_id in zip(segments, combo):
            cell = cost_matrix[seg["segment_id"]][cam_id]
            if cell is None:
                feasible = False
                break
            total += float(cell)
        if not feasible:
            continue
        last_switch = -1
        for index in range(1, len(segments)):
            if combo[index] != combo[index - 1]:
                t = int(segments[index]["start_ms"])
                if last_switch != -1 and t - last_switch < min_interval:
                    feasible = False
                    break
                total += switch_penalty
                last_switch = t
        if not feasible:
            continue
        candidate = (round(total, 9), combo)
        if best is None or candidate < best:
            best = candidate
    if best is None:
        return {"best_objective": None, "best_choices": None}
    return {"best_objective": best[0], "best_choices": list(best[1])}
