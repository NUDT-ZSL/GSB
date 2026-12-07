"""独立全量合并器：以另一套过程式实现复核主内核的合并顺序与提升裁决。

该模块刻意不导入 :mod:`arbiter.scheduler` / :mod:`arbiter.merger` /
:mod:`arbiter.promotion`，仅复用解析器与版本比较原语，独立重写就绪判定、
加权调度、版本择优与提升条件，作为验收时的交叉核对基准。
"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from arbiter.parser import load_manifests, load_rules
from arbiter.versioning import Version, VersionRange


def _producer_index(manifests) -> Dict[str, List[Tuple[str, str, Version]]]:
    index: Dict[str, List[Tuple[str, str, Version]]] = {}
    for batch_id in sorted(manifests):
        for artifact in manifests[batch_id].produces:
            index.setdefault(artifact.name, []).append(
                (batch_id, artifact.category, artifact.version)
            )
    return index


def _predecessors(manifests, producer_index) -> Dict[str, Set[str]]:
    result: Dict[str, Set[str]] = {batch_id: set() for batch_id in manifests}
    for batch_id, manifest in manifests.items():
        for dependency in manifest.depends_on:
            for src, _, _ in producer_index.get(dependency.artifact, []):
                result[batch_id].add(src)
    return result


def _find_cycles(manifests, predecessors) -> Set[str]:
    """独立实现的 SCC：Kosaraju 两遍 DFS（与主内核的 Tarjan 不同）。"""
    successors: Dict[str, List[str]] = {batch_id: [] for batch_id in manifests}
    for dst, preds in predecessors.items():
        for src in preds:
            successors[src].append(dst)

    visited: Set[str] = set()
    finish_order: List[str] = []

    def dfs_forward(node: str) -> None:
        stack = [(node, iter(sorted(successors[node])))]
        visited.add(node)
        while stack:
            current, iterator = stack[-1]
            advanced = False
            for neighbor in iterator:
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append((neighbor, iter(sorted(successors[neighbor]))))
                    advanced = True
                    break
            if not advanced:
                finish_order.append(current)
                stack.pop()

    for batch_id in sorted(manifests):
        if batch_id not in visited:
            dfs_forward(batch_id)

    reversed_adj: Dict[str, List[str]] = {batch_id: [] for batch_id in manifests}
    for src, neighbors in successors.items():
        for dst in neighbors:
            reversed_adj[dst].append(src)

    cyclic: Set[str] = set()
    seen: Set[str] = set()
    for node in reversed(finish_order):
        if node in seen:
            continue
        stack = [node]
        component: Set[str] = set()
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            component.add(current)
            stack.extend(reversed_adj[current])
        if len(component) > 1 or node in predecessors[node]:
            cyclic.update(component)
    return cyclic


def _is_ready(batch_id, manifests, producer_index, merged, cyclic) -> bool:
    for dependency in manifests[batch_id].depends_on:
        producers = producer_index.get(dependency.artifact, [])
        ok = any(
            src in merged and dependency.version_range.satisfies(version)
            for src, _, version in producers
        )
        if not ok:
            return False
    return True


def reference_run(input_dir: str, rules_dir: str) -> dict:
    """执行独立全量合并，返回合并顺序、统一制品与提升裁决。"""
    manifests, _, _ = load_manifests(input_dir)
    rules = load_rules(rules_dir)
    weights = rules.get("score_weights", {})
    producer_index = _producer_index(manifests)
    predecessors = _predecessors(manifests, producer_index)
    cyclic = _find_cycles(manifests, predecessors)

    merged: List[str] = []
    merged_set: Set[str] = set()
    completion: Dict[str, int] = {}
    first_ready: Dict[str, int] = {}
    order: List[dict] = []
    clock = 0
    round_index = 0

    while True:
        ready = [
            batch_id
            for batch_id in sorted(manifests)
            if batch_id not in merged_set
            and batch_id not in cyclic
            and _is_ready(batch_id, manifests, producer_index, merged_set, cyclic)
        ]
        if not ready:
            break
        for batch_id in ready:
            first_ready.setdefault(batch_id, round_index)

        ranked: List[Tuple[float, int, str]] = []
        details: Dict[str, dict] = {}
        for batch_id in ready:
            completed_preds = [node for node in predecessors[batch_id] if node in completion]
            ready_time = max((completion[node] for node in completed_preds), default=0)
            waited = round_index - first_ready[batch_id]
            priority = manifests[batch_id].terminal_priority
            score = (
                weights.get("ready_time", 0) * ready_time
                + weights.get("terminal_priority", 0) * priority
                + weights.get("waited_rounds", 0) * waited
            )
            ranked.append((round(score, 10), -priority, batch_id))
            details[batch_id] = {
                "ready_time": ready_time,
                "waited_rounds": waited,
                "priority": priority,
                "score": round(score, 10),
            }
        ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
        chosen = ranked[0][2]
        round_index += 1
        clock += 1
        completion[chosen] = clock
        merged.append(chosen)
        merged_set.add(chosen)
        order.append({"round": round_index, "batch_id": chosen, **details[chosen]})

    # 独立的制品合并与版本择优。
    artifacts: Dict[str, dict] = {}
    for batch_id in merged:
        for artifact in manifests[batch_id].produces:
            bucket = artifacts.setdefault(
                artifact.name,
                {
                    "category": artifact.category,
                    "versions": set(),
                    "sources": set(),
                    "ranges": [],
                    "consumers": set(),
                },
            )
            bucket["versions"].add(artifact.version)
            bucket["sources"].add(batch_id)
    for batch_id in merged:
        for dependency in manifests[batch_id].depends_on:
            if dependency.artifact in artifacts:
                artifacts[dependency.artifact]["ranges"].append(dependency.version_range)
                artifacts[dependency.artifact]["consumers"].add(batch_id)

    unified: Dict[str, dict] = {}
    for name, bucket in artifacts.items():
        feasible = [
            version
            for version in bucket["versions"]
            if all(version_range.satisfies(version) for version_range in bucket["ranges"])
        ]
        if feasible:
            chosen_version = max(feasible)
            conflict = False
        else:
            chosen_version = max(bucket["versions"])
            conflict = True
        unified[name] = {
            "category": bucket["category"],
            "final_version": str(chosen_version),
            "source_batches": sorted(bucket["sources"]),
            "conflict": conflict,
            "consumers": sorted(bucket["consumers"]),
        }

    # 独立的提升裁决。
    min_versions = {
        rule["category"]: (rule["rule_id"], Version.parse(rule["min_version"]))
        for rule in rules["promotion_rules"]
    }
    promotions: Dict[str, dict] = {}
    for name, item in unified.items():
        declared = [
            batch_id
            for batch_id, manifest in manifests.items()
            if any(dep.artifact == name for dep in manifest.depends_on)
        ]
        all_consumed = all(batch_id in merged_set for batch_id in declared) and set(declared) == set(
            item["consumers"]
        )
        rule = min_versions.get(item["category"])
        version_ok = bool(rule and Version.parse(item["final_version"]) >= rule[1])
        promoted = all_consumed and not item["conflict"] and version_ok
        promotions[name] = {
            "promoted": promoted,
            "rule_id": rule[0] if promoted else None,
            "final_version": item["final_version"],
        }

    return {
        "cyclic_batches": sorted(cyclic),
        "merged_order": merged,
        "rounds": order,
        "unified_artifacts": unified,
        "promotions": promotions,
    }
