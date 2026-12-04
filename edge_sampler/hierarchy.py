"""链路层级上下游依赖构建与采样率冲突仲裁（E_ARB）。"""

from __future__ import annotations

from typing import Any

from .constants import (
    E_ARB,
    EVENT_TYPES,
    ARB_DOWNSTREAM_INHERITS,
    ARB_UNRESOLVED,
)


def find_parent_cycles(parent_map: dict[str, str | None]) -> list[list[str]]:
    """在“每站点至多一个父引用”的图中找出所有有向环（去重，保持确定性顺序）。"""
    cycles: list[list[str]] = []
    seen_cycles: list[frozenset[str]] = []
    for start in sorted(parent_map):
        position: dict[str, int] = {}
        path: list[str] = []
        node: str | None = start
        while node is not None and node in parent_map:
            if node in position:
                cycle = path[position[node]:]
                key = frozenset(cycle)
                if key not in seen_cycles:
                    seen_cycles.append(key)
                    cycles.append(cycle)
                break
            position[node] = len(path)
            path.append(node)
            node = parent_map[node]
    cycles.sort(key=lambda cyc: (len(cyc), cyc))
    return cycles


def build_hierarchy_and_arbitrate(
    sites: dict[str, dict[str, Any]],
    allocations: dict[str, dict[str, Any]],
    cells: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """构建层级森林并自上而下仲裁采样率冲突。

    仲裁规则（任务指定）：当下游对某事件类型的分层诉求比上游当前粒度更细、且下游
    预算紧张时，下游继承上游的层级粒度（``k_final_child = k_parent``）。环或缺少
    上游粒度时无法仲裁，产出 E_ARB 并附双方诉求。
    """
    arb_cfg = config.get("arbitration", {})
    enabled = bool(arb_cfg.get("enabled", True))

    parent_map: dict[str, str | None] = {
        sid: (rec.get("parent_id") if rec.get("parent_id") in sites else None)
        for sid, rec in sites.items()
    }
    cycles = find_parent_cycles(parent_map)
    cycle_nodes = {node for cycle in cycles for node in cycle}

    findings: list[dict[str, Any]] = []
    for cycle in cycles:
        demands = {}
        for sid in cycle:
            allocation = allocations.get(sid, {})
            demands[sid] = {
                t: {
                    "desired_stride": allocation.get("cells", {}).get(t, {}).get("desired_stride"),
                    "allocated_stride": allocation.get("cells", {}).get(t, {}).get("allocated_stride"),
                    "error_density": allocation.get("cells", {}).get(t, {}).get("error_density"),
                }
                for t in EVENT_TYPES
            }
        findings.append(
            {
                "code": E_ARB,
                "severity": "error",
                "kind": "HIERARCHY_CYCLE",
                "sites": cycle,
                "direction": ARB_UNRESOLVED,
                "message": f"链路层级存在环 {' ↔ '.join(cycle)}，无法确定上下游仲裁方向",
                "details": {"both_demands": demands},
            }
        )

    cell_count = {(c["site_id"], c["type"]): int(c["event_count"]) for c in cells}

    # 最终采样率先取预算分配结果
    final_strides: dict[str, int] = {}
    for sid, allocation in allocations.items():
        for t, decision in allocation.get("cells", {}).items():
            final_strides[f"{sid}|{t}"] = int(decision["allocated_stride"])

    arbitrations: list[dict[str, Any]] = []
    inheritance: dict[str, dict[str, Any]] = {}

    children_map: dict[str, list[str]] = {sid: [] for sid in sites}
    edges: list[dict[str, str]] = []
    for sid in sorted(sites):
        parent = parent_map[sid]
        if parent is not None and parent in sites and sid not in cycle_nodes and parent not in cycle_nodes:
            children_map[parent].append(sid)
            edges.append({"parent_id": parent, "child_id": sid})

    # 自上而下：按登记层级排序，同层按站点编号，保证父先于子处理。
    ordered = sorted(sites, key=lambda sid: (int(sites[sid].get("level", 0)), sid))

    if enabled:
        for child in ordered:
            if child in cycle_nodes:
                continue
            parent = parent_map[child]
            if parent is None or parent in cycle_nodes or parent not in sites:
                continue
            child_alloc = allocations.get(child, {})
            child_budget_constrained = bool(
                child_alloc.get("hard_insufficient")
                or any(d.get("budget_downgraded") for d in child_alloc.get("cells", {}).values())
            )
            for event_type in EVENT_TYPES:
                key_child = f"{child}|{event_type}"
                key_parent = f"{parent}|{event_type}"
                if cell_count.get((child, event_type), 0) <= 0:
                    continue
                child_decision = child_alloc.get("cells", {}).get(event_type, {})
                k_demand = int(child_decision.get("desired_stride", final_strides[key_child]))
                k_child_alloc = int(child_decision.get("allocated_stride", final_strides[key_child]))
                k_parent = final_strides.get(key_parent)
                if k_parent is None:
                    findings.append(
                        {
                            "code": E_ARB,
                            "severity": "error",
                            "kind": "NO_UPSTREAM_GRANULARITY",
                            "site_id": child,
                            "type": event_type,
                            "upstream_site_id": parent,
                            "direction": ARB_UNRESOLVED,
                            "message": f"下游 {child} 类型 {event_type} 需要 k={k_demand} 的粒度，"
                            f"但上游 {parent} 无对应采样粒度，无法继承仲裁",
                            "details": {
                                "child_demand_stride": k_demand,
                                "child_allocated_stride": k_child_alloc,
                                "upstream_stride": None,
                            },
                        }
                    )
                    continue
                # 冲突：下游分层诉求比上游当前粒度更细（k 更小）。
                if k_demand < k_parent:
                    record = {
                        "code": "ARB_CONFLICT",
                        "site_id": child,
                        "type": event_type,
                        "upstream_site_id": parent,
                        "child_demand_stride": k_demand,
                        "child_allocated_stride": k_child_alloc,
                        "upstream_stride": int(k_parent),
                        "budget_constrained": child_budget_constrained,
                        "direction": ARB_DOWNSTREAM_INHERITS,
                        "inherited_from": parent,
                        "resolved_stride": int(k_parent),
                        "message": f"站点 {child} 的 {event_type} 诉求 k={k_demand} 细于上游 "
                        f"{parent} 的 k={k_parent}，按规则下游继承上游粒度，"
                        f"最终 k={k_parent}",
                    }
                    arbitrations.append(record)
                    final_strides[key_child] = int(k_parent)
                    inheritance[key_child] = record

    hierarchy_view = {
        "roots": [sid for sid in sorted(sites) if parent_map[sid] is None],
        "edges": sorted(edges, key=lambda e: (e["parent_id"], e["child_id"])),
        "children": {parent: sorted(children) for parent, children in sorted(children_map.items())},
        "cycles": cycles,
    }
    return {
        "hierarchy": hierarchy_view,
        "arbitrations": arbitrations,
        "arb_findings": findings,
        "final_strides": final_strides,
        "inheritance": inheritance,
    }
