"""恢复步骤依赖图（业务要求 3）。

检测前置引用未知步骤、自依赖与依赖成环；合法图做拓扑排序。
"""
from __future__ import annotations


def _find_cycle(deps):
    """DFS 定位一条成环路径，返回步骤编号列表（含回边终点）或 None。"""
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {k: WHITE for k in deps}
    stack = []

    def dfs(u):
        color[u] = GRAY
        stack.append(u)
        for v in sorted(deps[u]):
            if color.get(v) == GRAY:
                return stack[stack.index(v):] + [v]
            if color.get(v) == WHITE:
                found = dfs(v)
                if found:
                    return found
        stack.pop()
        color[u] = BLACK
        return None

    for u in sorted(deps):
        if color[u] == WHITE:
            found = dfs(u)
            if found:
                return found
    return None


def build_and_sort(steps):
    """建图并拓扑排序，返回 (步骤序列, 错误清单)；有错误时序列为 None。"""
    errors = []
    ids = [s["step_id"] for s in steps]
    idset = set(ids)
    deps = {}
    for step in steps:
        sid = step["step_id"]
        for dep in step.get("depends_on", []):
            if dep == sid:
                errors.append(f"步骤 {sid}: 自依赖")
            elif dep not in idset:
                errors.append(f"步骤 {sid}: 前置步骤 {dep} 未知")
        deps[sid] = sorted({d for d in step.get("depends_on", []) if d in idset and d != sid})

    cycle = _find_cycle(deps)
    if cycle:
        errors.append("依赖成环: " + " -> ".join(cycle))
    if errors:
        return None, sorted(errors)

    # Kahn：每轮取就绪步骤中编号最小者，保证确定性
    order = []
    done = set()
    remaining = dict(deps)
    while remaining:
        ready = sorted(sid for sid, d in remaining.items() if all(x in done for x in d))
        if not ready:
            return None, ["依赖图无法完成拓扑排序"]
        sid = ready[0]
        order.append(sid)
        done.add(sid)
        del remaining[sid]
    return order, []
