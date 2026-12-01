from __future__ import annotations

from collections import defaultdict
from typing import Any

from .models import Clause, Document, RelationCandidate, TopicResolution


def apply_effective_intervals(
    documents: list[Document],
    clauses: list[Clause],
    relations: list[RelationCandidate],
) -> list[str]:
    """根据已确认关系截断被修改/替代条款的有效区间。

    区间采用左闭右开表示：[effective_start, effective_end)。明确替代发生时，
    被替代条款的结束日等于替代条款的生效日。
    """

    warnings: list[str] = []
    document_by_id = {document.doc_id: document for document in documents}
    clause_by_id = {clause.clause_id: clause for clause in clauses}
    cutoff: dict[str, str] = {}
    cutters: dict[str, list[str]] = defaultdict(list)

    for relation in relations:
        if relation.status != "confirmed" or relation.relation_type not in {"modify", "replace"}:
            continue
        source = clause_by_id.get(relation.source_clause_id or "")
        target = clause_by_id.get(relation.target_clause_id or "")
        if source is None or target is None:
            warnings.append(
                f"关系 {relation.relation_id} 端点未落实为条款实体，未用于生效区间消解"
            )
            continue
        source_doc = document_by_id.get(source.doc_id)
        if source.effective_start is None:
            warnings.append(
                f"{source.clause_id} 缺少生效起点，关系 {relation.relation_id} 无法确定替代日期"
            )
            continue
        if target.effective_start is None:
            warnings.append(
                f"{target.clause_id} 缺少生效起点，关系 {relation.relation_id} 无法确定被替代区间"
            )
            continue
        if source.effective_start <= target.effective_start:
            # 同一文件内条款在同一日生效时，被修改条款从该日起即由修改条款接替。
            relation_end = target.effective_start
            if source.effective_start < target.effective_start:
                warnings.append(
                    f"{source.clause_id} 的生效日早于被修改条款 {target.clause_id}，"
                    "该关系日期顺序异常，已保留为待人工核对信息"
                )
        else:
            relation_end = source.effective_start
        previous = cutoff.get(target.clause_id)
        if previous is None or relation_end < previous:
            cutoff[target.clause_id] = relation_end
        cutters[target.clause_id].append(source.clause_id)
        if source_doc is None:
            warnings.append(f"关系 {relation.relation_id} 的来源文档不存在")

    for clause in clauses:
        if clause.clause_id not in cutoff:
            continue
        end = cutoff[clause.clause_id]
        if clause.effective_end is None or end < clause.effective_end:
            clause.effective_end = end
        clause.superseded_by = sorted(set(cutters[clause.clause_id]))
    return warnings


def is_active(clause: Clause, as_of: str) -> bool:
    if clause.effective_start is None:
        return False
    if clause.effective_start > as_of:
        return False
    if clause.effective_end is not None and as_of >= clause.effective_end:
        return False
    return True


def _rank_clause(clause: Clause, document: Document) -> tuple[Any, ...]:
    return (
        clause.effective_start or "0000-00-00",
        document.version_key,
    )


def _additive_components(
    active: list[Clause], relations: list[RelationCandidate]
) -> list[set[str]]:
    active_ids = {clause.clause_id for clause in active}
    parent = {clause_id: clause_id for clause_id in active_ids}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for relation in relations:
        if relation.status != "confirmed" or relation.relation_type != "supplement":
            continue
        if relation.source_clause_id in active_ids and relation.target_clause_id in active_ids:
            union(relation.source_clause_id, relation.target_clause_id)

    components: dict[str, set[str]] = defaultdict(set)
    for clause_id in active_ids:
        components[find(clause_id)].add(clause_id)
    return list(components.values())


def resolve_versions(
    documents: list[Document],
    clauses: list[Clause],
    relations: list[RelationCandidate],
    as_of: str,
) -> dict[str, TopicResolution]:
    document_by_id = {document.doc_id: document for document in documents}
    by_topic: dict[str, list[Clause]] = defaultdict(list)
    for clause in clauses:
        if clause.topic == "unclassified":
            continue
        by_topic[clause.topic].append(clause)

    resolutions: dict[str, TopicResolution] = {}
    for topic in sorted(by_topic):
        topic_clauses = by_topic[topic]
        active = [clause for clause in topic_clauses if is_active(clause, as_of)]
        active_ids = [clause.clause_id for clause in active]
        if not active:
            resolutions[topic] = TopicResolution(
                topic=topic,
                active_clause_ids=[],
                current_clause_ids=[],
                status="none",
                reason=f"查询时点 {as_of} 没有生效条款",
            )
            continue
        if len(active) == 1:
            resolutions[topic] = TopicResolution(
                topic=topic,
                active_clause_ids=active_ids,
                current_clause_ids=[active[0].clause_id],
                status="resolved",
                reason="查询时点仅有一条生效条款",
            )
            continue

        components = _additive_components(active, relations)
        if len(components) == 1:
            resolutions[topic] = TopicResolution(
                topic=topic,
                active_clause_ids=active_ids,
                current_clause_ids=sorted(active_ids),
                status="multiple_current_additive",
                reason="生效条款之间存在已确认的补充关系，按补充条款并存处理",
            )
            continue

        ranked = sorted(
            active,
            key=lambda clause: (
                _rank_clause(clause, document_by_id[clause.doc_id]),
                clause.clause_id,
            ),
            reverse=True,
        )
        top_rank = _rank_clause(ranked[0], document_by_id[ranked[0].doc_id])
        top = [
            clause
            for clause in ranked
            if _rank_clause(clause, document_by_id[clause.doc_id]) == top_rank
        ]
        if len(top) == 1:
            resolutions[topic] = TopicResolution(
                topic=topic,
                active_clause_ids=sorted(active_ids),
                current_clause_ids=[top[0].clause_id],
                status="resolved_by_recency",
                reason=(
                    "存在区间重叠；按生效日和文档版本序选定最新条款，"
                    "重叠事实保留供复核"
                ),
            )
        else:
            resolutions[topic] = TopicResolution(
                topic=topic,
                active_clause_ids=sorted(active_ids),
                current_clause_ids=sorted(clause.clause_id for clause in top),
                status="ambiguous",
                reason="生效区间重叠且生效日、版本序均无法区分先后，输出全部候选",
                ambiguous=True,
            )
    return resolutions


def annotate_clause_statuses(
    clauses: list[Clause],
    resolutions: dict[str, TopicResolution],
    as_of: str,
) -> None:
    for clause in clauses:
        if clause.effective_start is None:
            clause.version_status = "undetermined"
            clause.version_status_reason = "缺少生效起点，无法判定现行有效版本"
            continue
        if as_of < clause.effective_start:
            clause.version_status = "not_yet_effective"
            clause.version_status_reason = f"生效日为 {clause.effective_start}，晚于查询时点"
            continue
        if clause.effective_end is not None and as_of >= clause.effective_end:
            clause.version_status = "superseded"
            replacement = "、".join(clause.superseded_by) if clause.superseded_by else "后续条款"
            clause.version_status_reason = (
                f"自 {clause.effective_end} 起不再生效，由 {replacement} 接替"
            )
            continue
        resolution = resolutions.get(clause.topic)
        if resolution is None:
            clause.version_status = "active_unresolved_topic"
            clause.version_status_reason = "条款主题未形成版本消解结果"
        elif clause.clause_id in resolution.current_clause_ids:
            if resolution.ambiguous:
                clause.version_status = "ambiguous_candidate"
                clause.version_status_reason = resolution.reason
            else:
                clause.version_status = "current"
                clause.version_status_reason = resolution.reason
        else:
            clause.version_status = "shadowed_by_version"
            clause.version_status_reason = resolution.reason
