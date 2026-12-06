"""外键依赖图：表级拓扑序、循环外键组说明，以及行级循环引用检测。"""

from __future__ import annotations

import sys
from graphlib import TopologicalSorter
from typing import Any

from .schema_loader import all_foreign_keys, primary_key, table_map

sys.setrecursionlimit(10000)


# ---------------------------------------------------------------------------
# 表级依赖图
# ---------------------------------------------------------------------------

def build_table_edges(schema: dict[str, Any]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for fk in all_foreign_keys(schema):
        edges.append(
            {
                "edge_id": f"E-{len(edges) + 1:02d}",
                "from_table": fk["source_table"],
                "to_table": fk["references"]["table"],
                "constraint": fk["name"],
                "source_columns": fk["columns"],
                "referenced_columns": fk["references"]["columns"],
                "timing": fk.get("timing", "IMMEDIATE"),
                "self_reference": bool(fk.get("self_reference")),
                "reverse_lookup": bool(fk.get("reverse_lookup")),
                "field_path": (
                    f"{fk['source_table']}.{fk['columns'][0]} -> "
                    f"{fk['references']['table']}.{fk['references']['columns'][0]}"
                ),
            }
        )
    return edges


def tarjan_scc(nodes: list[Any], adjacency: dict[Any, list[Any]]) -> list[list[Any]]:
    index: dict[Any, int] = {}
    low: dict[Any, int] = {}
    stack: list[Any] = []
    on_stack: set[Any] = set()
    counter = [0]
    components: list[list[Any]] = []

    def strong_connect(node: Any) -> None:
        index[node] = counter[0]
        low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in adjacency.get(node, []):
            if neighbor not in index:
                strong_connect(neighbor)
                low[node] = min(low[node], low[neighbor])
            elif neighbor in on_stack:
                low[node] = min(low[node], index[neighbor])
        if low[node] == index[node]:
            component: list[Any] = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node:
                    break
            components.append(component)

    for node in sorted(nodes, key=lambda item: str(item)):
        if node not in index:
            strong_connect(node)
    return components


def build_schema_graph_report(schema: dict[str, Any]) -> dict[str, Any]:
    tables = [table["name"] for table in schema["tables"]]
    edges = build_table_edges(schema)

    adjacency: dict[str, list[str]] = {name: [] for name in tables}
    for edge in edges:
        adjacency[edge["from_table"]].append(edge["to_table"])

    sccs = tarjan_scc(tables, adjacency)
    scc_id_of: dict[str, str] = {}
    scc_groups: list[dict[str, Any]] = []
    for idx, members in enumerate(sccs, start=1):
        members_sorted = sorted(members)
        group_id = f"SCC-{idx:02d}"
        for member in members_sorted:
            scc_id_of[member] = group_id
        internal_edges = [
            edge for edge in edges
            if scc_id_of.get(edge["from_table"]) == group_id
            and scc_id_of.get(edge["to_table"]) == group_id
        ]
        is_cyclic = len(members_sorted) > 1 or any(
            edge["from_table"] == edge["to_table"] for edge in internal_edges
        )
        scc_groups.append(
            {
                "group_id": group_id,
                "tables": members_sorted,
                "kind": "cyclic_dependency_group" if is_cyclic else "acyclic_singleton",
                "internal_field_paths": sorted({edge["field_path"] for edge in internal_edges}),
                "internal_constraints": sorted({edge["constraint"] for edge in internal_edges}),
            }
        )

    # 缩点后的 DAG：边方向 owner 组 -> 被引用组（owner 依赖 target）。
    condensed_adj: dict[str, set[str]] = {group["group_id"]: set() for group in scc_groups}
    for edge in edges:
        owner_group = scc_id_of[edge["from_table"]]
        target_group = scc_id_of[edge["to_table"]]
        if owner_group != target_group:
            condensed_adj[owner_group].add(target_group)

    sorter = TopologicalSorter()
    for group in scc_groups:
        sorter.add(group["group_id"])
    for owner_group, targets in condensed_adj.items():
        for target_group in sorted(targets):
            sorter.add(owner_group, target_group)
    ordered_group_ids = list(sorter.static_order())
    group_by_id = {group["group_id"]: group for group in scc_groups}

    topological_order = []
    flat_table_order: list[str] = []
    for group_id in ordered_group_ids:
        group = group_by_id[group_id]
        topological_order.append(
            {
                "group_id": group_id,
                "tables": group["tables"],
                "kind": group["kind"],
                "depends_on_groups": sorted(
                    target for target in condensed_adj[group_id]
                ),
            }
        )
        flat_table_order.extend(group["tables"])

    cyclic_groups = [group for group in scc_groups if group["kind"] == "cyclic_dependency_group"]
    handling_plan = build_cycle_handling_plan(cyclic_groups)

    return {
        "schema_name": schema["schema_name"],
        "constraint_catalog": [
            {
                "table": table["name"],
                "label": table.get("label", table["name"]),
                "primary_key": table["primary_key"],
                "unique_constraints": [
                    {
                        "name": uc["name"],
                        "columns": uc["columns"],
                        "timing": uc.get("timing", "IMMEDIATE"),
                        "field_path": f"{table['name']}.({'+'.join(uc['columns'])})",
                    }
                    for uc in table.get("unique_constraints", [])
                ],
                "foreign_keys": [
                    {
                        "name": fk["name"],
                        "columns": fk["columns"],
                        "references_table": fk["references"]["table"],
                        "references_columns": fk["references"]["columns"],
                        "timing": fk.get("timing", "IMMEDIATE"),
                        "field_path": (
                            f"{table['name']}.{fk['columns'][0]} -> "
                            f"{fk['references']['table']}.{fk['references']['columns'][0]}"
                        ),
                    }
                    for fk in table.get("foreign_keys", [])
                ],
            }
            for table in schema["tables"]
        ],
        "tables": [
            {
                "name": table["name"],
                "label": table.get("label", table["name"]),
                "primary_key": table["primary_key"],
            }
            for table in schema["tables"]
        ],
        "edges": edges,
        "scc_groups": scc_groups,
        "topological_order": topological_order,
        "flat_table_order": flat_table_order,
        "cyclic_groups": cyclic_groups,
        "commit_time_validation_order": handling_plan,
        "topo_rule": (
            "拓扑序按外键 owner -> referenced 方向建边，TopologicalSorter 先产出被引用表组；"
            "循环依赖被 Tarjan 缩为 SCC 组，组内不强行排序，提交前作为一个整体统一校验。"
        ),
    }


def build_cycle_handling_plan(cyclic_groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps = [
        "所有事件在同一事务内按语句序号依次执行，每条事件使用独立 SAVEPOINT。",
        "声明为 IMMEDIATE 的唯一约束与外键在语句后立即检查；失败则 ROLLBACK TO SAVEPOINT 中止该事件，其余事件继续。",
        "声明为 DEFERRED 的外键/唯一约束在语句后不检查，仅登记该语句影响的待校验键集合与语句序号。",
        "全部语句完成后，对最终候选表状态执行一次全量延迟校验（覆盖所有待校验键及其交互）。",
        "对循环外键组按 SCC 整体处理：同时扫描组内全部边，而不是按插入顺序逐条满足；行级环以环上成员与字段路径输出。",
        "依据冲突的部件族隔离范围裁决：可隔离单族且无跨族引用则删除该族暂存行后重校验并提交其余族；否则整体 ROLLBACK，不消耗版本号。",
        "部分提交后对保留集合再次执行统一校验，确认提交行无悬空引用、无硬循环、无唯一冲突，再 COMMIT 并递增版本号。",
    ]
    plan: list[dict[str, Any]] = []
    for group in cyclic_groups:
        plan.append(
            {
                "group_id": group["group_id"],
                "tables": group["tables"],
                "field_paths": group["internal_field_paths"],
                "order_explanation": (
                    f"循环组 {group['group_id']} 包含表 {', '.join(group['tables'])} 与字段路径 "
                    f"{'; '.join(group['internal_field_paths'])}。由于 parts.primary_fitment_id 与 "
                    "fitments.part_id 互相指向、fitments.related_fitment_id 存在自引用链，"
                    "组内不存在合法的逐语句满足顺序；处理顺序为：先完成全部写入 → 提交前对组内所有边"
                    "做集合级引用校验与 SCC 环枚举 → 按族隔离裁决 → （部分提交时）移除冲突族后重扫该组 → 提交。"
                ),
                "steps": steps,
            }
        )
    if not cyclic_groups:
        plan.append(
            {
                "group_id": None,
                "tables": [],
                "field_paths": [],
                "order_explanation": "表级外键图无循环 SCC，可直接按拓扑序在提交前统一校验。",
                "steps": steps,
            }
        )
    return plan


def render_dependency_order_markdown(graph_report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 外键依赖图与拓扑校验顺序")
    lines.append("")
    lines.append(f"Schema：`{graph_report['schema_name']}`")
    lines.append("")
    lines.append("## 0. 表定义与约束声明解析")
    lines.append("")
    lines.append("| 表 | 主键 | 唯一约束（时机） | 外键引用方向（时机） |")
    lines.append("| --- | --- | --- | --- |")
    for catalog in graph_report.get("constraint_catalog", []):
        pk = ", ".join(f"`{col}`" for col in catalog["primary_key"])
        uniques = "<br>".join(
            f"`{uc['name']}` {uc['columns']} [{uc['timing']}]"
            for uc in catalog["unique_constraints"]
        ) or "—"
        fks = "<br>".join(
            f"`{fk['name']}` `{fk['field_path']}` [{fk['timing']}]"
            for fk in catalog["foreign_keys"]
        ) or "—"
        lines.append(f"| `{catalog['table']}` | {pk} | {uniques} | {fks} |")
    lines.append("")
    lines.append("## 1. 外键边（引用方向）")
    lines.append("")
    lines.append("| 约束 | 方向（owner → referenced） | 检查时机 | 标记 |")
    lines.append("| --- | --- | --- | --- |")
    for edge in graph_report["edges"]:
        flags = []
        if edge["self_reference"]:
            flags.append("自引用")
        if edge["reverse_lookup"]:
            flags.append("反查字段")
        lines.append(
            f"| `{edge['constraint']}` | `{edge['field_path']}` | {edge['timing']} | "
            f"{'、'.join(flags) if flags else '—'} |"
        )
    lines.append("")
    lines.append("## 2. 拓扑序（被引用表组在前）")
    lines.append("")
    for position, group in enumerate(graph_report["topological_order"], start=1):
        kind = "循环 SCC 组（提交前整体校验）" if group["kind"] == "cyclic_dependency_group" else "普通表组"
        deps = f"，依赖组 {', '.join(group['depends_on_groups'])}" if group["depends_on_groups"] else ""
        lines.append(f"{position}. `{group['group_id']}`：{', '.join(f'`{t}`' for t in group['tables'])} — {kind}{deps}")
    lines.append("")
    lines.append(f"扁平表顺序：`{' → '.join(graph_report['flat_table_order'])}`")
    lines.append("")
    lines.append("## 3. 循环/自引用外键组的提交前处理顺序")
    lines.append("")
    for plan in graph_report["commit_time_validation_order"]:
        if plan.get("group_id"):
            lines.append(f"### {plan['group_id']}：{', '.join(plan['tables'])}")
            lines.append("")
            lines.append(plan["order_explanation"])
            lines.append("")
        for idx, step in enumerate(plan["steps"], start=1):
            lines.append(f"{idx}. {step}")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 行级循环引用检测
# ---------------------------------------------------------------------------

CANONICAL_REVERSE_PAIR_CONSTRAINTS = {
    "fk_parts_primary_fitment",
    "fk_fitments_part",
}


def _edge_map(edge_records: list[dict[str, Any]]) -> dict[tuple[Any, Any], list[dict[str, Any]]]:
    mapping: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for edge in edge_records:
        mapping.setdefault((edge["src"], edge["dst"]), []).append(edge)
    for edges in mapping.values():
        edges.sort(key=lambda edge: edge["field_path"])
    return mapping


def _find_simple_cycles(
    component: set[Any],
    adjacency_with_edges: dict[Any, list[tuple[Any, dict[str, Any]]]],
    max_cycles: int = 12,
) -> list[tuple[Any, ...]]:
    cycles: set[tuple[Any, ...]] = set()
    ordered_starts = sorted(component, key=lambda node: (node[0], str(node[1])))
    for start in ordered_starts:
        stack: list[tuple[Any, tuple[Any, ...], set[Any]]] = [(start, (start,), {start})]
        explored = 0
        while stack:
            node, path, visited = stack.pop()
            for neighbor, _edge in adjacency_with_edges.get(node, []):
                if neighbor not in component:
                    continue
                if neighbor == start and len(path) >= 1:
                    body = path
                    rotations = [body[offset:] + body[:offset] for offset in range(len(body))]
                    normalized = min(rotations, key=lambda cycle: [(item[0], str(item[1])) for item in cycle])
                    cycles.add(normalized)
                elif neighbor in visited:
                    continue
                else:
                    explored += 1
                    if explored > 5000:
                        return sorted(cycles, key=lambda cycle: [(n[0], str(n[1])) for n in cycle])[:max_cycles]
                    stack.append((neighbor, path + (neighbor,), visited | {neighbor}))
    return sorted(cycles, key=lambda cycle: [(node[0], str(node[1])) for node in cycle])[:max_cycles]


def detect_row_cycles(
    snapshot: dict[str, Any],
    schema: dict[str, Any],
) -> list[dict[str, Any]]:
    table_defs = table_map(schema)
    row_index: dict[tuple[str, Any], dict[str, Any]] = {}
    nodes: list[tuple[str, Any]] = []
    for table_name, table in table_defs.items():
        pk = primary_key(table)
        for row in snapshot["tables"][table_name]["rows"]:
            node = (table_name, row[pk])
            nodes.append(node)
            row_index[node] = row

    edge_records: list[dict[str, Any]] = []
    adjacency: dict[Any, list[Any]] = {node: [] for node in nodes}
    adjacency_with_edges: dict[Any, list[tuple[Any, dict[str, Any]]]] = {node: [] for node in nodes}

    for fk in all_foreign_keys(schema):
        source_table = fk["source_table"]
        target_table = fk["references"]["table"]
        source_col = fk["columns"][0]
        target_col = fk["references"]["columns"][0]
        source_pk = primary_key(table_defs[source_table])
        for row in snapshot["tables"][source_table]["rows"]:
            value = row.get(source_col)
            if value is None:
                continue
            src = (source_table, row[source_pk])
            dst = (target_table, value)
            edge = {
                "src": src,
                "dst": dst,
                "field_path": f"{source_table}.{source_col} -> {target_table}.{target_col}",
                "constraint": fk["name"],
                "timing": fk.get("timing", "IMMEDIATE"),
            }
            edge_records.append(edge)
            if dst in row_index:
                adjacency[src].append(dst)
                adjacency_with_edges[src].append((dst, edge))

    for node in adjacency_with_edges:
        adjacency_with_edges[node].sort(key=lambda item: (item[0][0], str(item[0][1]), item[1]["field_path"]))

    components = tarjan_scc(nodes, adjacency)
    edge_map = _edge_map(edge_records)
    groups: list[dict[str, Any]] = []

    for component in components:
        component_set = set(component)
        internal_edges = [
            edge for edge in edge_records
            if edge["src"] in component_set and edge["dst"] in component_set
        ]
        has_self_loop = any(edge["src"] == edge["dst"] for edge in internal_edges)
        if len(component) == 1 and not has_self_loop:
            continue

        cycles = _find_simple_cycles(component_set, adjacency_with_edges)
        representative_cycles: list[dict[str, Any]] = []
        for cycle_nodes in cycles:
            paths: list[str] = []
            for idx, current in enumerate(cycle_nodes):
                nxt = cycle_nodes[(idx + 1) % len(cycle_nodes)]
                candidates = edge_map.get((current, nxt), [])
                paths.append(candidates[0]["field_path"] if candidates else "?")
            representative_cycles.append(
                {
                    "nodes": [{"table": table_name, "record_id": record_id} for table_name, record_id in cycle_nodes],
                    "field_paths": paths,
                }
            )

        constraint_names = {edge["constraint"] for edge in internal_edges}
        field_paths = sorted({edge["field_path"] for edge in internal_edges})
        member_entries = []
        families: set[str] = set()
        for table_name, record_id in sorted(component, key=lambda node: (node[0], str(node[1]))):
            row = row_index[(table_name, record_id)]
            family_id = row.get("family_id") or ("SHARED_CATALOG" if table_name == "catalog_versions" else "UNATTRIBUTED")
            families.add(family_id)
            member_entries.append(
                {"table": table_name, "record_id": record_id, "family_id": family_id}
            )

        is_adaptation_chain_loop = "fk_fitments_related" in constraint_names
        is_canonical_pair = (
            len(component) == 2
            and constraint_names == CANONICAL_REVERSE_PAIR_CONSTRAINTS
            and not has_self_loop
        )
        if is_adaptation_chain_loop:
            cycle_type = "adaptation_chain_loop"
            conflict = True
            reason = "环中包含 fitments.related_fitment_id 自引用适配链，属于循环适配链冲突。"
        elif is_canonical_pair:
            cycle_type = "canonical_reverse_pair"
            conflict = False
            reason = "部件反查字段与适配关系 part_id 构成的标准双向回指对，引用双方均存在且一致，按健康反查链接处理。"
        else:
            cycle_type = "reference_cycle"
            conflict = True
            reason = "行级外键图中存在多节点循环引用，提交前需裁决隔离或回滚。"

        groups.append(
            {
                "sort_key": "|".join(field_paths),
                "cycle_type": cycle_type,
                "is_conflict": conflict,
                "reason": reason,
                "families": sorted(families),
                "members": member_entries,
                "field_paths": field_paths,
                "constraints": sorted(constraint_names),
                "representative_cycles": representative_cycles,
            }
        )

    groups.sort(key=lambda group: (group["sort_key"], group["cycle_type"]))
    for index, group in enumerate(groups, start=1):
        group["cycle_id"] = f"CYC-{index:03d}"
        group.pop("sort_key", None)
    return groups
