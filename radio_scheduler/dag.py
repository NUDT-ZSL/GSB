"""分片依赖 DAG 构建、循环依赖检测与拓扑分层。"""

from .constants import STATUS_BLOCKED


def build_dag(shards):
    """构建依赖 DAG。

    - 自依赖与成环分片（含其强连通分量）标记为 cyclic，不纳入可调度序列；
    - 依赖缺失或依赖了非法分片的分片标记为 blocked，同样不可调度；
    - 其余分片按 Kahn 算法做拓扑分层，同层内按标识排序保证确定性。
    """
    nodes = {shard["shard_id"]: dict(shard) for shard in shards}
    warnings = []

    deps = {sid: set() for sid in nodes}
    children = {sid: set() for sid in nodes}
    missing = set()
    for sid, node in nodes.items():
        for dep in node.get("deps", []):
            if dep == sid:
                warnings.append(
                    {"type": "self_dependency", "shard_id": sid, "detail": f"分片 {sid} 依赖自身"}
                )
            if dep not in nodes:
                missing.add((sid, dep))
                continue
            deps[sid].add(dep)
            children[dep].add(sid)

    for sid, dep in sorted(missing):
        warnings.append(
            {
                "type": "missing_dependency",
                "shard_id": sid,
                "detail": f"分片 {sid} 依赖的 {dep} 不存在",
            }
        )

    cyclic = set()
    # 三色 DFS：灰节点栈内回边即环，并回收整个强连通成员。
    color = {sid: "white" for sid in nodes}
    for root in sorted(nodes):
        if color[root] != "white":
            continue
        stack = [(root, iter(sorted(deps[root])))]
        color[root] = "gray"
        path = [root]
        while stack:
            sid, iterator = stack[-1]
            advanced = False
            for dep in iterator:
                if color[dep] == "gray":
                    cycle_start = path.index(dep)
                    members = set(path[cycle_start:])
                    new_members = members - cyclic
                    cyclic.update(members)
                    for member in sorted(new_members):
                        warnings.append(
                            {
                                "type": "cyclic_dependency",
                                "shard_id": member,
                                "detail": f"分片 {member} 处于循环依赖 {sorted(members)} 中",
                            }
                        )
                elif color[dep] == "white":
                    color[dep] = "gray"
                    path.append(dep)
                    stack.append((dep, iter(sorted(deps[dep]))))
                    advanced = True
                    break
            if not advanced:
                color[sid] = "black"
                stack.pop()
                if path and path[-1] == sid:
                    path.pop()

    blocked = set()
    changed = True
    while changed:
        changed = False
        for sid in nodes:
            if sid in cyclic or sid in blocked:
                continue
            bad_dep = any(
                dep in cyclic or dep in blocked or dep not in nodes for dep in deps[sid]
            )
            if bad_dep:
                blocked.add(sid)
                changed = True

    schedulable = [sid for sid in nodes if sid not in cyclic and sid not in blocked]
    indegree = {sid: len([dep for dep in deps[sid] if dep in schedulable]) for sid in schedulable}
    layers = []
    remaining = set(schedulable)
    while remaining:
        ready = sorted(sid for sid in remaining if indegree[sid] == 0)
        if not ready:
            # 理论上不可达（环已被剔除），保守保护。
            break
        layers.append(ready)
        for sid in ready:
            remaining.remove(sid)
            for child in children[sid]:
                if child in remaining:
                    indegree[child] -= 1

    topo_order = [sid for layer in layers for sid in layer]
    status = {}
    for sid in nodes:
        if sid in cyclic:
            status[sid] = "cyclic"
        elif sid in blocked:
            status[sid] = STATUS_BLOCKED
        else:
            status[sid] = "schedulable"

    return {
        "nodes": nodes,
        "deps": {sid: sorted(dep_set) for sid, dep_set in deps.items()},
        "children": {sid: sorted(child_set) for sid, child_set in children.items()},
        "cyclic": sorted(cyclic),
        "blocked": sorted(blocked),
        "layers": layers,
        "topo_order": topo_order,
        "status": status,
        "warnings": warnings,
    }
