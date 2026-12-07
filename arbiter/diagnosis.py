"""非循环批次的就绪/阻塞判定与根因反向追溯。"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from .model import BlockedDependency, DependencyGraph, RootCause


def _candidate_versions(graph: DependencyGraph, artifact: str) -> Tuple[str, ...]:
    versions = {
        str(producer.version)
        for _, producer in graph.producers.get(artifact, [])
    }
    return tuple(sorted(versions))


def evaluate_dependencies(
    graph: DependencyGraph,
    batch_id: str,
    merged_set: Set[str],
    cyclic_set: Set[str],
) -> List[BlockedDependency]:
    """返回批次当前未满足的依赖明细；空列表表示就绪。

    阻塞类型：

    * ``artifact_missing``：没有任何批次产出该制品，或产出者在本次合并中
      均未能完成（处于循环/阻塞中）；
    * ``version_mismatch``：存在产出者，但其版本均不落入声明的版本范围。
    """
    manifest = graph.batches[batch_id]
    blocked: List[BlockedDependency] = []
    for dependency in manifest.depends_on:
        artifact = dependency.artifact
        edges = [edge for edge in graph.incoming.get(batch_id, []) if edge.artifact == artifact]
        candidate_versions = _candidate_versions(graph, artifact)
        if not edges:
            blocked.append(
                BlockedDependency(
                    artifact=artifact,
                    required_range=str(dependency.version_range),
                    block_type="artifact_missing",
                    detail=f"没有任何批次声明产出制品 {artifact}",
                    candidate_versions=candidate_versions,
                )
            )
            continue

        satisfying = [edge for edge in edges if edge.satisfies]
        if not satisfying:
            blocked.append(
                BlockedDependency(
                    artifact=artifact,
                    required_range=str(dependency.version_range),
                    block_type="version_mismatch",
                    detail=(
                        f"制品 {artifact} 的产出版本 {candidate_versions} 均不满足 "
                        f"版本范围 {dependency.version_range}"
                    ),
                    candidate_versions=candidate_versions,
                )
            )
            continue

        merged_satisfiers = sorted(edge.src for edge in satisfying if edge.src in merged_set)
        if not merged_satisfiers:
            pending = sorted(
                edge.src
                for edge in satisfying
                if edge.src not in merged_set
            )
            reason = "处于循环依赖" if all(node in cyclic_set for node in pending) else "尚未完成合并"
            blocked.append(
                BlockedDependency(
                    artifact=artifact,
                    required_range=str(dependency.version_range),
                    block_type="artifact_missing",
                    detail=(
                        f"制品 {artifact} 的合格产出者 {pending} {reason}，"
                        f"本次合并中无可用产出"
                    ),
                    candidate_versions=candidate_versions,
                )
            )
    blocked.sort(key=lambda item: item.artifact)
    return blocked


def diagnose(
    graph: DependencyGraph,
    cyclic_set: Set[str],
    merged_set: Set[str],
) -> Dict[str, dict]:
    """对全部批次给出最终状态：``merged`` / ``blocked`` / ``cyclic``。"""
    report: Dict[str, dict] = {}
    for batch_id in sorted(graph.batches):
        if batch_id in cyclic_set:
            report[batch_id] = {"status": "cyclic", "blocked": []}
            continue
        if batch_id in merged_set:
            report[batch_id] = {"status": "merged", "blocked": []}
            continue
        blocked = evaluate_dependencies(graph, batch_id, merged_set, cyclic_set)
        report[batch_id] = {
            "status": "blocked",
            "blocked": [
                {
                    "artifact": item.artifact,
                    "required_range": item.required_range,
                    "block_type": item.block_type,
                    "detail": item.detail,
                    "candidate_versions": list(item.candidate_versions),
                }
                for item in blocked
            ],
        }
    return report


def trace_root_causes(
    graph: DependencyGraph,
    diagnosis_report: Dict[str, dict],
    cyclic_set: Set[str],
    merged_set: Set[str],
) -> List[RootCause]:
    """沿依赖边反向追溯每个阻塞批次的首个非传递性根因节点。"""
    blocked_map: Dict[str, List[BlockedDependency]] = {}
    for batch_id, info in diagnosis_report.items():
        if info["status"] != "blocked":
            continue
        blocked_map[batch_id] = [
            BlockedDependency(
                artifact=item["artifact"],
                required_range=item["required_range"],
                block_type=item["block_type"],
                detail=item["detail"],
                candidate_versions=tuple(item["candidate_versions"]),
            )
            for item in info["blocked"]
        ]

    causes: List[RootCause] = []
    for batch_id in sorted(blocked_map):
        for blocked_dep in blocked_map[batch_id]:
            causes.append(
                _trace_one(graph, batch_id, blocked_dep, blocked_map, cyclic_set, merged_set)
            )
    return causes


def _incoming_edges_for(graph: DependencyGraph, batch_id: str, artifact: str):
    return [edge for edge in graph.incoming.get(batch_id, []) if edge.artifact == artifact]


def _trace_one(
    graph: DependencyGraph,
    start_batch: str,
    first_dep: BlockedDependency,
    blocked_map: Dict[str, List[BlockedDependency]],
    cyclic_set: Set[str],
    merged_set: Set[str],
) -> RootCause:
    path: List[str] = [start_batch]
    path_artifacts: List[str] = []
    current = start_batch
    current_dep = first_dep
    root_kind = "stuck"

    while True:
        if current in cyclic_set:
            root_kind = "cyclic"
            break

        edges = _incoming_edges_for(graph, current, current_dep.artifact)
        if not edges:
            # 声明该依赖制品但找不到任何产出者：当前批次即根因终点。
            root_kind = "missing_leaf"
            break

        if current_dep.block_type == "version_mismatch":
            candidates = sorted(
                (edge.src for edge in edges if not edge.satisfies),
            )
        else:
            candidates = sorted(
                edge.src for edge in edges if edge.src not in merged_set
            ) or sorted(edge.src for edge in edges)
        next_node = candidates[0]
        path.append(next_node)
        path_artifacts.append(current_dep.artifact)

        if next_node in cyclic_set:
            root_kind = "cyclic"
            break
        if next_node in merged_set:
            root_kind = "version_mismatch_producer"
            break

        upstream_blocked = blocked_map.get(next_node)
        if not upstream_blocked:
            root_kind = "stuck"
            break
        current = next_node
        current_dep = upstream_blocked[0]

    return RootCause(
        batch_id=start_batch,
        artifact=first_dep.artifact,
        block_type=first_dep.block_type,
        path=tuple(path),
        path_artifacts=tuple(path_artifacts),
        root_node=path[-1],
        root_kind=root_kind,
        required_range=first_dep.required_range,
        candidate_versions=first_dep.candidate_versions,
    )
