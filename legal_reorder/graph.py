"""候选衔接图：回指解析、连接词与术语共享三类线索及加权边。"""

from __future__ import annotations

from dataclasses import dataclass

from .config import (
    ANAPHORA_WINDOW,
    CONNECTIVE_FORMS,
    PENALTY_GLOBAL_REVERSE,
    RELIABILITY_CROSS_ITEM,
    RELIABILITY_RESOLVED,
    WEIGHT_INTRA_ITEM,
    WEIGHT_ANAPHORA,
    WEIGHT_CONNECTIVE,
    WEIGHT_GLOBAL_ORDER,
    WEIGHT_ITEM_ORDER,
    WEIGHT_REVISION_MARK,
    WEIGHT_SHARED_TERM,
)
from .models import Anchor, Clue, Edge, Sentence


@dataclass
class GraphResult:
    sentences: list[Sentence]
    clues: list[Clue]
    edges: list[Edge]
    edge_map: dict[tuple[str, str], Edge]
    unresolved_anchors: list[Anchor]


def _index_by_item(sentences: list[Sentence]) -> dict[int, list[Sentence]]:
    grouped: dict[int, list[Sentence]] = {}
    for sentence in sentences:
        if sentence.item_no is not None:
            grouped.setdefault(sentence.item_no, []).append(sentence)
    return grouped


def resolve_anaphora(sentences: list[Sentence]) -> list[Anchor]:
    """在候选窗口内解析回指先行语，原地回填锚点状态。

    规则：
    - 仅在输入顺序上位于当前句之前、同条项、窗口范围内选先行语；
    - 跨条项命中只标记为不可靠（折扣），不允许成为强边；
    - 无先行语则保留未解析状态并交给复核清单。
    """

    by_item = _index_by_item(sentences)
    unresolved: list[Anchor] = []
    for position, sentence in enumerate(sentences):
        for anchor in sentence.anchors:
            candidates = _window_candidates(
                sentences, position, by_item, anchor, sentence
            )
            if not candidates:
                anchor.resolved_sentence = None
                anchor.reliable = False
                unresolved.append(anchor)
                continue
            antecedent, same_item = candidates[0]
            anchor.resolved_sentence = antecedent.sent_id
            anchor.reliable = same_item
            if not same_item:
                unresolved.append(anchor)
    return unresolved


def _window_candidates(
    sentences: list[Sentence],
    position: int,
    by_item: dict[int, list[Sentence]],
    anchor: Anchor,
    host: Sentence,
) -> list[tuple[Sentence, bool]]:
    window = sentences[:position]
    target_item = anchor.target_item
    host_item = host.item_no
    same_item: list[Sentence] = []
    cross_item: list[Sentence] = []
    allow_cross = anchor.kind in (
        "demonstrative_item",
        "demonstrative_para",
        "prev_item",
    )
    for candidate in reversed(window):
        wanted_item = target_item if target_item is not None else host_item
        if candidate.item_no == wanted_item:
            same_item.append(candidate)
        elif allow_cross:
            cross_item.append(candidate)
    result = [(sentence, True) for sentence in same_item]
    if same_item:
        return result
    if not allow_cross:
        return []
    if anchor.kind in ("demonstrative_item", "demonstrative_para"):
        # 指示回指优先绑定同条项先行语；若前向窗口内尚无同条项句，
        # 在全文同条项句中选取，不跨条项，避免不可靠强边
        same_item_anywhere = [
            candidate
            for candidate in sentences
            if candidate.item_no == host_item
            and candidate.sent_id != host.sent_id
        ]
        if same_item_anywhere:
            host_seq = _sentence_seq(host.sent_id)
            prior = [
                member
                for member in same_item_anywhere
                if _sentence_seq(member.sent_id) < host_seq
            ]
            nearest = (
                max(prior, key=lambda member: _sentence_seq(member.sent_id))
                if prior
                else min(
                    same_item_anywhere,
                    key=lambda member: _sentence_seq(member.sent_id),
                )
            )
            return [(nearest, True)]
    # 跨条项回退仅在同条项窗口内没有先行语时启用，并施加可靠性折扣
    cross_item = cross_item[:ANAPHORA_WINDOW]
    result.extend((sentence, False) for sentence in cross_item)
    return result


def build_graph(
    sentences: list[Sentence],
    citations: list[dict] | None = None,
) -> GraphResult:
    """生成全部线索并聚合为加权有向候选衔接图。"""

    citations = citations or []
    unresolved = resolve_anaphora(sentences)
    clues: list[Clue] = []
    clue_counter = 0

    def next_id(prefix: str) -> str:
        nonlocal clue_counter
        clue_counter += 1
        return f"C{clue_counter:03d}-{prefix}"

    # 1) 指代回指线索（先行语 -> 回指句）
    for sentence in sentences:
        for anchor in sentence.anchors:
            if anchor.resolved_sentence is None:
                continue
            same_item = anchor.reliable
            reliability = (
                RELIABILITY_RESOLVED if same_item else RELIABILITY_CROSS_ITEM
            )
            weight = WEIGHT_ANAPHORA * reliability
            clue = Clue(
                clue_id=next_id("ANA"),
                clue_type="anaphora",
                source=anchor.resolved_sentence,
                target=sentence.sent_id,
                evidence=(
                    f"{sentence.sent_id} 中引用缩写“{anchor.surface}”"
                    f"→ 先行语 {anchor.resolved_sentence}"
                    + ("" if same_item else "（跨条项，可靠性折扣）")
                ),
                detail={
                    "anchor_id": anchor.anchor_id,
                    "anchor_kind": anchor.kind,
                    "target_item": anchor.target_item,
                    "cross_item": not same_item,
                },
                reliability=reliability,
                weight=weight,
            )
            clues.append(clue)

    # 2) 连接词线索：同条项内前一句 -> 当前句（连接词可在句中任意位置）
    by_item = _index_by_item(sentences)
    for sentence in sentences:
        surfaces = [
            token.surface
            for token in sentence.tokens
            if token.surface in CONNECTIVE_FORMS
        ]
        if not surfaces:
            continue
        group = (
            sorted(
                by_item.get(sentence.item_no, []),
                key=lambda member: _sentence_seq(member.sent_id),
            )
            if sentence.item_no is not None
            else sorted(sentences, key=lambda member: _sentence_seq(member.sent_id))
        )
        index_in_group = next(
            (idx for idx, member in enumerate(group) if member.sent_id == sentence.sent_id),
            None,
        )
        if index_in_group in (None, 0):
            continue
        predecessor = group[index_in_group - 1]
        surface = surfaces[0]
        connective_type = CONNECTIVE_FORMS[surface]
        clue = Clue(
            clue_id=next_id("CON"),
            clue_type="connective",
            source=predecessor.sent_id,
            target=sentence.sent_id,
            evidence=f"{sentence.sent_id} 句首连接词“{surface}”承接 {predecessor.sent_id}",
            detail={
                "surface": surface,
                "connective_type": connective_type,
            },
            reliability=RELIABILITY_RESOLVED,
            weight=WEIGHT_CONNECTIVE,
        )
        clues.append(clue)

    # 3) 术语共享线索：同条项内共现句对建立双向候选（无向亲和），
    #    共享术语本身不预设论证方向，方向性交给回指与连接词
    term_owners: dict[str, list[str]] = {}
    for sentence in sentences:
        for term in sentence.terms:
            term_owners.setdefault(term, []).append(sentence.sent_id)
    item_of = {sentence.sent_id: sentence.item_no for sentence in sentences}
    emitted: set[tuple[str, str, str]] = set()
    for term, owners in term_owners.items():
        for source_id, target_id in _cooccurrence_pairs(owners, item_of):
            for forward, backward in (
                (source_id, target_id),
                (target_id, source_id),
            ):
                key = (term, forward, backward)
                if key in emitted:
                    continue
                emitted.add(key)
                clues.append(
                    Clue(
                        clue_id=next_id("TERM"),
                        clue_type="shared_term",
                        source=forward,
                        target=backward,
                        evidence=(
                            f"{forward} 与 {backward} 共享规范术语“{term}”（无向亲和）"
                        ),
                        detail={"term": term, "undirected": True},
                        reliability=RELIABILITY_RESOLVED,
                        weight=WEIGHT_SHARED_TERM,
                    )
                )

    edges, structural_clues = _aggregate_edges(
        sentences, clues, citations, unresolved
    )
    clues = clues + structural_clues
    edge_map = {(edge.source, edge.target): edge for edge in edges}
    return GraphResult(sentences, clues, edges, edge_map, unresolved)


def _cooccurrence_pairs(
    owners: list[str], item_of: dict[str, int | None]
) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for index, source_id in enumerate(owners):
        for target_id in owners[index + 1 :]:
            if item_of.get(source_id) == item_of.get(target_id):
                pairs.append((source_id, target_id))
    return pairs


def _sentence_seq(sent_id: str) -> int:
    digits = "".join(char for char in sent_id if char.isdigit())
    return int(digits) if digits else 10**9


def _aggregate_edges(
    sentences: list[Sentence],
    clues: list[Clue],
    citations: list[dict],
    unresolved: list[Anchor],
) -> tuple[list[Edge], list[Clue]]:
    item_lookup = {sentence.sent_id: sentence.item_no for sentence in sentences}
    grouped: dict[tuple[str, str], list[Clue]] = {}
    for clue in clues:
        if clue.weight <= 0:
            continue
        grouped.setdefault((clue.source, clue.target), []).append(clue)
    citation_pairs = {
        (entry.get("from_sent_id"), entry.get("to_sent_id"))
        for entry in citations
    }
    structural_clues: list[Clue] = []
    # 结构骨架：用统一的全局位次函数编码
    # “条项号升序 -> 修订语境（新增优先/删除沉底）-> 句号升序”，
    # 只对位次相邻的句子放置正向结构边，方向唯一、不产生矛盾激励
    item_groups: dict[int, list[Sentence]] = {}
    for sentence in sentences:
        if sentence.item_no is not None:
            item_groups.setdefault(sentence.item_no, []).append(sentence)
    deleted_ids = {
        sentence.sent_id
        for sentence in sentences
        if sentence.revision_mark == "【删除】"
    }
    unresolved_ids = {
        anchor.anchor_id.split("#", 1)[0] for anchor in unresolved
    }
    has_revision_context = bool(deleted_ids)

    def global_key(sentence: Sentence) -> tuple:
        item_rank = sentence.item_no if sentence.item_no is not None else 10**9
        if sentence.sent_id in deleted_ids:
            # 删除句沉到所有有效句之后，但仍按条项号分组
            item_rank = 10**8 + item_rank
        anchor_rank = 1 if sentence.sent_id in unresolved_ids else 0
        return (
            item_rank,
            anchor_rank,
            _sentence_seq(sentence.sent_id),
            sentence.sent_id,
        )

    ranked_sentences = sorted(sentences, key=global_key)
    skeleton_pairs: dict[tuple[str, str], float] = {}
    for earlier, later in zip(ranked_sentences, ranked_sentences[1:]):
        if earlier.item_no == later.item_no and earlier.item_no is not None:
            weight = (
                WEIGHT_REVISION_MARK if has_revision_context else WEIGHT_INTRA_ITEM
            )
        else:
            weight = WEIGHT_ITEM_ORDER
        skeleton_pairs[(earlier.sent_id, later.sent_id)] = weight
    # 全局位次约束：逆位次的句对给温和惩罚，
    # 阻止为吃术语边而把后位句（如新增句）提前到篇章开头
    rank_position = {
        sentence.sent_id: index
        for index, sentence in enumerate(ranked_sentences)
    }
    for earlier in ranked_sentences:
        for later in ranked_sentences:
            if earlier.sent_id == later.sent_id:
                continue
            forward_pair = (earlier.sent_id, later.sent_id)
            reverse_pair = (later.sent_id, earlier.sent_id)
            if (
                rank_position[later.sent_id] > rank_position[earlier.sent_id]
                and reverse_pair not in skeleton_pairs
            ):
                skeleton_pairs[reverse_pair] = -PENALTY_GLOBAL_REVERSE
            elif (
                rank_position[later.sent_id] < rank_position[earlier.sent_id]
                and forward_pair not in skeleton_pairs
            ):
                skeleton_pairs.setdefault(forward_pair, WEIGHT_GLOBAL_ORDER)

    for left in sentences:
        for right in sentences:
            if left.sent_id == right.sent_id:
                continue
            pair = (left.sent_id, right.sent_id)
            left_item = left.item_no
            right_item = right.item_no
            if pair not in skeleton_pairs:
                # 非骨架句对不放置结构边，避免稠密惩罚压过真实衔接线索
                continue
            else:
                structural = skeleton_pairs[pair]
            structural_clue = Clue(
                clue_id=f"STRUCT-{left.sent_id}-{right.sent_id}",
                clue_type="structural",
                source=left.sent_id,
                target=right.sent_id,
                evidence=(
                    f"条项编号结构先验：{left.sent_id}"
                    f"（条{left_item}）→ {right.sent_id}（条{right_item}）"
                ),
                detail={"structural": True},
                reliability=1.0,
                weight=structural,
            )
            structural_clues.append(structural_clue)
            grouped.setdefault(pair, []).append(structural_clue)
    edges: list[Edge] = []
    for (source, target), pair_clues in grouped.items():
        weight = sum(clue.weight for clue in pair_clues)
        if weight == 0:
            continue
        if (source, target) in citation_pairs:
            weight += WEIGHT_SHARED_TERM
        source_item = item_lookup.get(source)
        target_item = item_lookup.get(target)
        cross_item = (
            source_item is not None
            and target_item is not None
            and source_item != target_item
        )
        weak = any(
            clue.clue_type == "anaphora"
            and clue.detail.get("cross_item")
            for clue in pair_clues
        )
        edges.append(
            Edge(
                source=source,
                target=target,
                weight=round(weight, 6),
                clue_ids=[clue.clue_id for clue in pair_clues],
                cross_item=cross_item,
                weak=weak,
            )
        )
    edges.sort(key=lambda edge: (edge.source, edge.target))
    return edges, structural_clues
