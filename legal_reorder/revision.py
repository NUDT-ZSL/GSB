"""单句修订：依赖闭包筛选、局部重算、与全量重算逐句比对。"""

from __future__ import annotations

from .errors import RevisionTargetError
from .graph import build_graph
from .models import Edge, Sentence
from .pipeline import run_pipeline
from .preprocess import build_sentences
from .review import build_review_list
from .reorder import GraphResult, solve
from .scoring import confidence_report


def apply_revision(
    fragment_path: str,
    term_path: str,
    citation_path: str | None,
    target_sent_id: str,
    revision: dict,
    *,
    strict_terms: bool = False,
) -> dict:
    baseline = run_pipeline(
        fragment_path, term_path, citation_path, strict_terms=strict_terms
    )
    fragment_data = baseline["_fragment_data"]
    surface_index = baseline["_surface_index"]
    citations = baseline["_citations"]

    fragment = next(
        (item for item in fragment_data["fragments"] if str(item["sent_id"]) == target_sent_id),
        None,
    )
    if fragment is None:
        raise RevisionTargetError(
            f"修订目标句 {target_sent_id} 不存在",
            hint="使用 evidence 子命令确认有效句子编号",
        )

    if "text" in revision:
        new_text = revision["text"]
        if not isinstance(new_text, str) or not new_text.strip():
            raise RevisionTargetError(
                "修订后的句子文本不能为空", hint="text 字段必须是非空字符串"
            )
        fragment["text"] = new_text
    if "item_no" in revision:
        fragment["item_no"] = revision["item_no"]

    revised_sentences = build_sentences(
        fragment_data, surface_index, strict_terms=strict_terms
    )
    if revision.get("anchors"):
        _apply_anchor_overrides(revised_sentences, target_sent_id, revision["anchors"])

    full_graph = build_graph(revised_sentences, citations)
    full_solution = solve(full_graph)
    full_confidence, full_coherence = confidence_report(
        full_graph, full_solution["order"]
    )

    closure = _dependency_closure(baseline, target_sent_id)
    closure_ids = set(closure)
    local_sentences = [
        sentence
        for sentence in revised_sentences
        if sentence.sent_id in closure_ids
    ]
    local_graph = _subgraph(full_graph, local_sentences)
    local_solution = solve(local_graph)
    local_confidence, local_coherence = confidence_report(
        local_graph, local_solution["order"]
    )

    merged_order = _merge_order(
        full_solution["order"], local_solution["order"], closure_ids
    )
    merged_confidence, merged_coherence = confidence_report(
        full_graph, merged_order
    )
    first_divergence = _first_divergence(merged_order, full_solution["order"])

    affected_edges = sorted(
        {
            f"{edge.source}->{edge.target}"
            for edge in full_graph.edges
            if edge.source in closure_ids or edge.target in closure_ids
        }
    )
    reviews = build_review_list(full_graph, full_solution["order"])

    return {
        "target_sentence": target_sent_id,
        "revision": revision,
        "dependency_closure": closure,
        "affected_edges": affected_edges,
        "local": {
            "order": local_solution["order"],
            "total_weight": local_solution["total_weight"],
            "coherence": local_coherence,
            "confidence": local_confidence,
        },
        "full_recompute": {
            "order": full_solution["order"],
            "total_weight": full_solution["total_weight"],
            "coherence": full_coherence,
            "confidence": full_confidence,
        },
        "merged_order": merged_order,
        "merged_coherence": merged_coherence,
        "consistent": first_divergence is None,
        "first_divergence": first_divergence,
        "review_list": [item.to_dict() for item in reviews],
        "version_id": fragment_data["version_id"],
        "content_hash": baseline["content_hash"],
        "_graph": full_graph,
        "_reorder": full_solution,
        "_confidence": full_confidence,
        "_coherence": full_coherence,
        "_reviews": reviews,
    }


def _apply_anchor_overrides(
    sentences: list[Sentence], target_sent_id: str, overrides: list[dict]
) -> None:
    target = next(
        (sentence for sentence in sentences if sentence.sent_id == target_sent_id),
        None,
    )
    if target is None:
        raise RevisionTargetError(
            f"锚点修订目标句 {target_sent_id} 不存在",
            hint="锚点覆盖仅支持已存在的句子",
        )
    by_id = {anchor.anchor_id: anchor for anchor in target.anchors}
    for override in overrides:
        anchor_id = override.get("anchor_id")
        anchor = by_id.get(anchor_id)
        if anchor is None:
            raise RevisionTargetError(
                f"句子 {target_sent_id} 不存在锚点 {anchor_id}",
                hint="锚点编号可在句子表示的 anchors 字段中查看",
            )
        if "target_item" in override:
            anchor.target_item = override["target_item"]
        if "resolved_sentence" in override:
            anchor.resolved_sentence = override["resolved_sentence"]
            anchor.reliable = override.get(
                "reliable", anchor.resolved_sentence is not None
            )


def _dependency_closure(baseline: dict, target_sent_id: str) -> list[str]:
    """句子—线索—衔接边依赖闭包。

    仅沿三类语义线索（回指/连接词/术语共享）传播；结构骨架是确定性的
    全局位次先验，不随单句内容修订变化，故不参与闭包扩散，保证局部
    重算真正限定在受语义影响的子集内。
    """

    closure = {target_sent_id}
    for clue in baseline["clues"]:
        if clue["clue_type"] == "structural":
            continue
        if clue["source"] == target_sent_id or clue["target"] == target_sent_id:
            closure.add(clue["source"])
            closure.add(clue["target"])
    ordered = [
        sentence["sent_id"]
        for sentence in baseline["sentences"]
        if sentence["sent_id"] in closure
    ]
    return ordered
def _subgraph(graph, local_sentences: list[Sentence]) -> GraphResult:
    """从全量图中裁剪出闭包子图，边与权重保持同一套计算口径。"""

    local_ids = {sentence.sent_id for sentence in local_sentences}
    local_clues = [
        clue
        for clue in graph.clues
        if clue.source in local_ids and clue.target in local_ids
    ]
    local_edges = [
        Edge(
            source=edge.source,
            target=edge.target,
            weight=edge.weight,
            clue_ids=[
                clue_id
                for clue_id in edge.clue_ids
                if any(clue.clue_id == clue_id for clue in local_clues)
            ],
            cross_item=edge.cross_item,
            weak=edge.weak,
        )
        for edge in graph.edges
        if edge.source in local_ids and edge.target in local_ids
    ]
    local_edges = [edge for edge in local_edges if edge.clue_ids]
    return GraphResult(
        sentences=local_sentences,
        clues=local_clues,
        edges=local_edges,
        edge_map={(edge.source, edge.target): edge for edge in local_edges},
        unresolved_anchors=[
            anchor
            for anchor in graph.unresolved_anchors
            if any(sentence.sent_id == anchor.anchor_id.split("#", 1)[0]
                   for sentence in local_sentences)
        ],
    )


def _merge_order(
    full_order: list[str], local_order: list[str], closure_ids: set[str]
) -> list[str]:
    """以全量序列为骨架，用闭包局部次序替换其中的闭包片段。"""

    if not closure_ids:
        return list(full_order)
    first_closure = min(
        full_order.index(sent_id)
        for sent_id in full_order
        if sent_id in closure_ids
    )
    prefix = full_order[:first_closure]
    suffix = [
        sent_id
        for sent_id in full_order[first_closure:]
        if sent_id not in closure_ids
    ]
    return prefix + list(local_order) + suffix


def _first_divergence(left: list[str], right: list[str]) -> dict | None:
    for index, (left_id, right_id) in enumerate(zip(left, right)):
        if left_id != right_id:
            return {
                "position": index,
                "local_order_sentence": left_id,
                "full_recompute_sentence": right_id,
            }
    if len(left) != len(right):
        return {
            "position": min(len(left), len(right)),
            "local_order_sentence": None,
            "full_recompute_sentence": None,
        }
    return None
