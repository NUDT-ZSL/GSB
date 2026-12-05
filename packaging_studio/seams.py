from __future__ import annotations

from typing import Any

import numpy as np

from .config import KernelConfig
from .geometry import GeometryResult


def _path_validation(path: list[list[int]], orientation: str,
                    face_mask: np.ndarray, blocked_mask: np.ndarray,
                    transition: int) -> dict[str, Any]:
    violations = 0
    protection_hits = 0
    mask_hits = 0
    for x, y in path:
        if not (0 <= y < face_mask.shape[0] and 0 <= x < face_mask.shape[1]):
            mask_hits += 1
            continue
        if not face_mask[y, x]:
            mask_hits += 1
        if blocked_mask[y, x]:
            protection_hits += 1
    for i in range(1, len(path)):
        x0, y0 = path[i - 1]
        x1, y1 = path[i]
        if orientation == "vertical":
            if y1 != y0 + 1 or abs(x1 - x0) > transition:
                violations += 1
        else:
            if x1 != x0 + 1 or abs(y1 - y0) > transition:
                violations += 1
    return {
        "length_nodes": len(path),
        "mask_violations": int(mask_hits),
        "protection_crossings": int(protection_hits),
        "transition_violations": int(violations),
        "valid": bool(mask_hits == 0 and protection_hits == 0 and violations == 0 and path),
    }


def find_dp_seam(panel_id: str, orientation: str, face_mask: np.ndarray,
                 cost: np.ndarray, blocked_mask: np.ndarray,
                 config: KernelConfig) -> dict[str, Any]:
    """Find a minimum-cost 8-connected seam.

    Vertical seam: one x per row, traverses top -> bottom.
    Horizontal seam: one y per column, traverses left -> right.
    blocked_mask is hard forbidden (protection plus any caller override).
    """
    if orientation not in {"vertical", "horizontal"}:
        raise ValueError(f"Unsupported seam orientation: {orientation}")
    if cost.shape != face_mask.shape or blocked_mask.shape != face_mask.shape:
        raise ValueError("cost/blocked masks must match face mask shape")

    allowed = face_mask & ~blocked_mask
    if not np.any(allowed):
        return _failed_result(panel_id, orientation, "no_allowed_pixels",
                              "Face mask has no pixels outside the blocked/protection mask.",
                              None)

    ys, xs = np.nonzero(face_mask)
    if orientation == "vertical":
        start_axis_values = np.arange(int(ys.min()), int(ys.max()) + 1)
        state_values = np.arange(int(xs.min()), int(xs.max()) + 1)
        axis_name, state_name = "y", "x"
    else:
        start_axis_values = np.arange(int(xs.min()), int(xs.max()) + 1)
        state_values = np.arange(int(ys.min()), int(ys.max()) + 1)
        axis_name, state_name = "x", "y"

    state_index = {int(value): i for i, value in enumerate(state_values)}
    n_axis = len(start_axis_values)
    n_state = len(state_values)
    dp = np.full((n_axis, n_state), np.inf, dtype=np.float64)
    parent = np.full((n_axis, n_state), -1, dtype=np.int64)
    trace_cost = np.zeros((n_axis, n_state), dtype=np.float64)

    def coordinate(axis_value: int, state_value: int) -> tuple[int, int]:
        if orientation == "vertical":
            return [int(state_value), int(axis_value)]
        return [int(axis_value), int(state_value)]

    first_axis = int(start_axis_values[0])
    for state_value in state_values:
        x, y = coordinate(first_axis, int(state_value))
        if allowed[y, x]:
            si = state_index[int(state_value)]
            dp[0, si] = float(cost[y, x])
            trace_cost[0, si] = float(cost[y, x])

    reachable_rows: list[int] = []
    for ai in range(1, n_axis):
        axis_value = int(start_axis_values[ai])
        prev_axis_value = int(start_axis_values[ai - 1])
        reachable_rows.append(int(np.count_nonzero(np.isfinite(dp[ai - 1]))))
        for state_value in state_values:
            x, y = coordinate(axis_value, int(state_value))
            if not allowed[y, x]:
                continue
            si = state_index[int(state_value)]
            best_previous = -1
            best_cost = np.inf
            for delta in range(-config.seam_transition, config.seam_transition + 1):
                previous_state = int(state_value) + delta
                if previous_state not in state_index:
                    continue
                pi = state_index[previous_state]
                if not np.isfinite(dp[ai - 1, pi]):
                    continue
                transition_penalty = config.seam_transition_penalty * abs(delta)
                candidate = dp[ai - 1, pi] + float(cost[y, x]) + transition_penalty
                if candidate < best_cost:
                    best_cost = candidate
                    best_previous = pi
            if best_previous >= 0:
                dp[ai, si] = best_cost
                parent[ai, si] = best_previous
                trace_cost[ai, si] = float(cost[y, x])

    last_ai = n_axis - 1
    if not np.any(np.isfinite(dp[last_ai])):
        blocked_bottleneck = _locate_bottleneck(
            orientation, start_axis_values, state_values, allowed, face_mask, blocked_mask
        )
        first_unreachable = next((i for i, count in enumerate(reachable_rows) if count == 0), None)
        location = {
            "axis": axis_name,
            "state": state_name,
            "first_unreachable_axis_index": first_unreachable,
            "first_unreachable_coordinate": (
                None if first_unreachable is None else int(start_axis_values[first_unreachable + 1])
            ),
            "range": [int(start_axis_values[0]), int(start_axis_values[-1])],
            "bottlenecks": blocked_bottleneck,
        }
        reason = (
            f"{orientation} DP seam for panel {panel_id} cannot connect "
            f"{axis_name}={start_axis_values[0]} to {axis_name}={start_axis_values[-1]}; "
            "protection/mask barrier disconnects the search graph."
        )
        return _failed_result(panel_id, orientation, "disconnected_path", reason, location)

    end_si = int(np.argmin(dp[last_ai]))
    if not np.isfinite(dp[last_ai, end_si]):
        return _failed_result(panel_id, orientation, "no_end_state",
                              "No finite terminal DP state.", None)

    reversed_states: list[int] = []
    current_si = end_si
    for ai in range(last_ai, -1, -1):
        reversed_states.append(int(state_values[current_si]))
        if ai > 0:
            current_si = int(parent[ai, current_si])
            if current_si < 0:
                return _failed_result(panel_id, orientation, "broken_parent",
                                      "DP backtracking lost parent link.", None)
    state_path = list(reversed(reversed_states))
    path = [coordinate(int(start_axis_values[ai]), state_path[ai]) for ai in range(n_axis)]

    cost_trace = []
    cumulative = 0.0
    node_cumulative = 0.0
    transition_cumulative = 0.0
    for index, ((x, y), axis_value, state_value) in enumerate(
            zip(path, start_axis_values, state_path)):
        node_cost = float(cost[y, x])
        node_cumulative += node_cost
        transition_cost = 0.0 if index == 0 else config.seam_transition_penalty * abs(
            state_path[index] - state_path[index - 1]
        )
        transition_cumulative += transition_cost
        cumulative = node_cumulative + transition_cumulative
        cost_trace.append({
            "index": index,
            "coordinate": [int(x), int(y)],
            "node_cost": round(node_cost, 9),
            "transition_cost": round(transition_cost, 9),
            "node_cumulative_cost": round(node_cumulative, 9),
            "cumulative_cost": round(cumulative, 9),
        })

    validation = _path_validation(path, orientation, face_mask, blocked_mask,
                                   config.seam_transition)
    total_cost = float(dp[last_ai, end_si])
    node_total = float(sum(item["node_cost"] for item in cost_trace))
    transition_total = float(sum(item["transition_cost"] for item in cost_trace))
    result = {
        "panel_id": panel_id,
        "orientation": orientation,
        "status": "ok" if validation["valid"] else "invalid",
        "path": path,
        "cost_trace": cost_trace,
        "total_cost": round(total_cost, 9),
        "node_cost_total": round(node_total, 9),
        "transition_cost_total": round(transition_total, 9),
        "average_node_cost": round(total_cost / max(1, len(path)), 9),
        "start": path[0],
        "end": path[-1],
        "validation": validation,
        "failure": None,
    }
    if not validation["valid"]:
        result["status"] = "failed"
        result["failure"] = {
            "code": "validation_failed",
            "reason": "Backtracked path violates mask, protection or transition constraints.",
            "location": validation,
        }
    return result


def _locate_bottleneck(orientation: str, axis_values: np.ndarray, state_values: np.ndarray,
                       allowed: np.ndarray, face_mask: np.ndarray,
                       blocked_mask: np.ndarray) -> list[dict[str, Any]]:
    bottlenecks = []
    for axis_value in axis_values:
        if orientation == "vertical":
            y = int(axis_value)
            row_states = state_values
            coords = [(int(x), y) for x in row_states]
        else:
            x = int(axis_value)
            row_states = state_values
            coords = [(x, int(y)) for y in row_states]
        blocked_coords = []
        protected_coords = []
        for x, y in coords:
            if not (0 <= y < allowed.shape[0] and 0 <= x < allowed.shape[1]):
                continue
            if not face_mask[y, x]:
                blocked_coords.append([x, y])
            elif blocked_mask[y, x]:
                protected_coords.append([x, y])
        if protected_coords:
            bottlenecks.append({
                "axis_coordinate": int(axis_value),
                "protected_cells": protected_coords[:200],
                "protected_cell_count": len(protected_coords),
            })
        if len(bottlenecks) >= 8:
            break
    return bottlenecks


def _failed_result(panel_id: str, orientation: str, code: str,
                   reason: str, location: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "panel_id": panel_id,
        "orientation": orientation,
        "status": "failed",
        "path": [],
        "cost_trace": [],
        "total_cost": None,
        "average_node_cost": None,
        "start": None,
        "end": None,
        "validation": {"valid": False},
        "failure": {"code": code, "reason": reason, "location": location},
    }


def compute_panel_seams(spec: dict[str, Any], geometry: GeometryResult,
                        saliency_result: Any, config: KernelConfig,
                        extra_blocked: np.ndarray | None = None) -> dict[str, Any]:
    blocked = geometry.protection_mask.copy()
    if extra_blocked is not None:
        blocked |= np.asarray(extra_blocked, dtype=bool)
    seams: dict[str, Any] = {}
    for panel in spec["panels"]:
        record = compute_panel_seam_record(
            spec, geometry, saliency_result, panel, config, blocked
        )
        seams[str(panel["id"])] = record
    return {
        "seams_by_panel": seams,
        "all_successful": all(
            item["vertical"]["status"] == "ok" and item["horizontal"]["status"] == "ok"
            for item in seams.values()
        ),
        "protection_mask_used": "union of all annotation polygons",
    }


def compute_panel_seam_record(spec: dict[str, Any], geometry: GeometryResult,
                              saliency_result: Any, panel: dict[str, Any],
                              config: KernelConfig, blocked: np.ndarray) -> dict[str, Any]:
    pid = str(panel["id"])
    face_mask = geometry.panel_masks[pid]
    vertical = find_dp_seam(pid, "vertical", face_mask,
                            saliency_result.seam_cost, blocked, config)
    horizontal = find_dp_seam(pid, "horizontal", face_mask,
                              saliency_result.seam_cost, blocked, config)
    fold_id = panel.get("reference_fold_id")
    fold = next((f for f in spec["fold_lines"] if str(f["id"]) == str(fold_id)), None)
    primary_orientation = "vertical"
    if fold is not None:
        dx = float(fold["points"][-1][0]) - float(fold["points"][0][0])
        dy = float(fold["points"][-1][1]) - float(fold["points"][0][1])
        primary_orientation = "vertical" if abs(dy) >= abs(dx) else "horizontal"
    return {
        "panel_id": pid,
        "primary_orientation": primary_orientation,
        "primary_seam_id": f"{pid}:{primary_orientation}",
        "vertical": vertical,
        "horizontal": horizontal,
        "selected": vertical if primary_orientation == "vertical" else horizontal,
    }
