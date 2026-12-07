"""按合并顺序把批次产出并入统一巡检制品。"""

from __future__ import annotations

from collections import OrderedDict
from typing import Dict, List, Set, Tuple

from .model import ArtifactDecl, DependencyGraph, MergedArtifact
from .versioning import Version, VersionRange, latest_satisfying


def merge_artifacts(
    graph: DependencyGraph,
    merged_order: List[str],
) -> List[MergedArtifact]:
    """按合并顺序生成统一制品清单。

    规则：

    * 同一制品被多个批次以相同版本产出时只保留一份，登记全部来源批次；
    * 不同版本产出时，在所有已合并消费批次的版本范围交集内取最新版本；
    * 交集为空（无版本同时满足所有消费方）记为未解决版本冲突，回退取
      全局最新版本并登记冲突明细。
    """
    merged_set: Set[str] = set(merged_order)

    # 保持制品首次出现顺序，保证重跑逐字段一致。
    declarations: "OrderedDict[str, List[Tuple[str, ArtifactDecl]]]" = OrderedDict()
    for batch_id in merged_order:
        for artifact in graph.batches[batch_id].produces:
            declarations.setdefault(artifact.name, []).append((batch_id, artifact))

    result: List[MergedArtifact] = []
    for name, items in declarations.items():
        categories = sorted({artifact.category for _, artifact in items})
        category = categories[0]
        versions = sorted({artifact.version for _, artifact in items})

        consumers = sorted(
            batch_id
            for batch_id in merged_order
            if any(dep.artifact == name for dep in graph.batches[batch_id].depends_on)
        )
        ranges: List[VersionRange] = [
            dep.version_range
            for batch_id in consumers
            for dep in graph.batches[batch_id].depends_on
            if dep.artifact == name
        ]

        chosen, conflict, conflict_detail = _select_version(name, versions, ranges)

        # 同一版本重复上传只保留一份 payload/checksum，但来源批次全部登记。
        source_batches = sorted(batch_id for batch_id, artifact in items)
        same_version_items = [
            (batch_id, artifact) for batch_id, artifact in items if artifact.version == chosen
        ]
        payloads = list(dict.fromkeys(artifact.payload for _, artifact in same_version_items))
        checksums = list(dict.fromkeys(artifact.checksum for _, artifact in same_version_items))

        result.append(
            MergedArtifact(
                name=name,
                category=category,
                final_version=str(chosen),
                source_batches=tuple(source_batches),
                candidate_versions=tuple(str(version) for version in versions),
                payloads=tuple(payloads),
                checksums=tuple(checksums),
                conflict=conflict,
                conflict_detail=conflict_detail,
                consumers=tuple(consumers),
            )
        )
    return result


def _select_version(
    name: str,
    versions: List[Version],
    ranges: List[VersionRange],
) -> Tuple[Version, bool, str | None]:
    intersection = [
        version
        for version in versions
        if all(version_range.satisfies(version) for version_range in ranges)
    ]
    if intersection:
        return max(intersection), False, None

    fallback = max(versions)
    range_text = ", ".join(str(version_range) for version_range in ranges) or "(无消费方约束)"
    detail = (
        f"制品 {name} 不存在同时满足全部消费方版本范围（{range_text}）的产出版本，"
        f"候选版本 {[str(version) for version in versions]}，回退选择最新版本 {fallback}"
    )
    return fallback, True, detail


def artifact_map(merged: List[MergedArtifact]) -> Dict[str, MergedArtifact]:
    return {artifact.name: artifact for artifact in merged}
