"""事务等待图（wait-for graph）、死锁环枚举与优先级受害选择。"""

from __future__ import annotations

from typing import Any


def build_adjacency(
    edges: list[dict[str, Any]],
) -> dict[str, list[tuple[str, str]]]:
    """从等待边记录构造邻接表：``from_txn -> [(to_txn, resource), ...]``。"""
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        adjacency.setdefault(edge["from_txn"], []).append(
            (edge["to_txn"], edge["resource"])
        )
    for node in adjacency:
        adjacency[node].sort(key=lambda item: (item[0], item[1]))
    return adjacency


def find_cycles(adjacency: dict[str, list[tuple[str, str]]]) -> list[dict[str, Any]]:
    """枚举等待图中的全部简单有向环。

    每个环只枚举一次：以环上字典序最小的事务为起点，DFS 只走向
    ``txn_id >= start`` 的节点，回到起点即得到环。环结构按边集去重。

    返回环列表，环上事务序列从最小节点开始、沿等待方向排列；
    每条边携带造成等待的行资源标识。
    """
    cycles: list[dict[str, Any]] = []
    seen_edge_sets: set[frozenset[tuple[str, str, str]]] = set()

    def dfs(
        start: str,
        node: str,
        path: list[str],
        edge_resources: list[str],
    ) -> None:
        for next_txn, resource in adjacency.get(node, []):
            if next_txn == start and len(path) >= 2:
                edge_records = [
                    {
                        "from_txn": path[index],
                        "to_txn": path[index + 1],
                        "resource": edge_resources[index],
                    }
                    for index in range(len(path) - 1)
                ]
                edge_records.append(
                    {"from_txn": node, "to_txn": start, "resource": resource}
                )
                edge_set = frozenset(
                    (edge["from_txn"], edge["to_txn"], edge["resource"])
                    for edge in edge_records
                )
                if edge_set not in seen_edge_sets:
                    seen_edge_sets.add(edge_set)
                    cycles.append(
                        {
                            "txns": list(path),
                            "resources": [edge["resource"] for edge in edge_records],
                            "edges": edge_records,
                        }
                    )
                continue

            if next_txn in path or next_txn < start:
                continue
            path.append(next_txn)
            edge_resources.append(resource)
            dfs(start, next_txn, path, edge_resources)
            path.pop()
            edge_resources.pop()

    for start in sorted(adjacency.keys()):
        dfs(start, start, [start], [])

    cycles.sort(key=lambda cycle: (cycle["txns"][0], len(cycle["txns"]), cycle["resources"]))
    for index, cycle in enumerate(cycles, start=1):
        cycle["cycle_id"] = f"C{index}"
    return cycles


def select_victims(
    cycles: list[dict[str, Any]],
    priorities: dict[str, int],
    policy: str = "lowest_priority_then_txn_id",
) -> list[dict[str, Any]]:
    """为每个死锁环选择一个强制回滚受害者。

    策略 ``lowest_priority_then_txn_id``：环内 priority 数值最小者
    （优先级最低）优先回滚，同优先级取 txn_id 字典序最小。
    受害者一定是环上事务；环外事务不会被选中。
    """
    if policy != "lowest_priority_then_txn_id":
        raise ValueError(f"不支持的受害者选择策略: {policy}")

    selections: list[dict[str, Any]] = []
    for cycle in cycles:
        victim = min(
            cycle["txns"],
            key=lambda txn_id: (int(priorities.get(txn_id, 0)), txn_id),
        )
        selections.append(
            {
                "cycle_id": cycle["cycle_id"],
                "txn_id": victim,
                "priority": int(priorities.get(victim, 0)),
                "rule": "环内优先级数值最小，同优先级取 txn_id 字典序最小",
            }
        )
    return selections


def rollback_set_from_plan(plan: list[dict[str, Any]]) -> list[str]:
    return sorted({entry["txn_id"] for entry in plan})


def assert_rollback_subset_of_cycles(
    rollback_set: list[str], cycles: list[dict[str, Any]]
) -> bool:
    cycle_members = {txn for cycle in cycles for txn in cycle["txns"]}
    return set(rollback_set) <= cycle_members
