"""多路召回与融合排序（与缓存/基准共用的唯一检索实现）。

两路召回：

- ``source_route``：在原文语种文献的标题与摘要上做词项匹配；
- ``translation_route``：经双语词典把查询词译为目标语种后，在目标语种
  文献的标题与摘要上做词项匹配。

两路结果按文献号合并去重，保留每篇候选的召回来源与各来源得分；
融合分 = 源路权重 * 源路得分 + 译路权重 * 译路得分，按融合分降序、
文献号升序做确定性排序，并截断到 ``candidate_limit``。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .dictionary import BilingualDictionary
from .normalize import normalize_text, query_terms

SOURCE_ROUTE = "source_route"
TRANSLATION_ROUTE = "translation_route"


def _route_score(
    documents: Sequence[Dict[str, Any]],
    needle: str,
    title_weight: float,
    abstract_weight: float,
    score_digits: int,
) -> Dict[str, float]:
    """对一组文献计算查询词项匹配得分，返回 ``doc_id -> score``（仅含正分）。"""
    units = query_terms(needle)
    scores: Dict[str, float] = {}
    if not units:
        return scores
    for doc in documents:
        title_norm = normalize_text(doc.get("title", ""))
        abstract_norm = normalize_text(doc.get("abstract", ""))
        total = 0.0
        for unit in units:
            total += title_weight * title_norm.count(unit)
            total += abstract_weight * abstract_norm.count(unit)
        if total > 0:
            scores[str(doc["doc_id"])] = round(float(total), score_digits)
    return scores


def _candidate_view(
    doc: Dict[str, Any],
    route_scores: Dict[str, float],
    fused: float,
    score_digits: int,
) -> Dict[str, Any]:
    sources = [route for route in (SOURCE_ROUTE, TRANSLATION_ROUTE)
               if route_scores.get(route, 0.0) > 0]
    return {
        "doc_id": str(doc["doc_id"]),
        "language": doc.get("language", ""),
        "title": doc.get("title", ""),
        "version": int(doc.get("version", 1)),
        "concept": doc.get("concept"),
        "fused_score": round(fused, score_digits),
        "route_scores": {
            SOURCE_ROUTE: round(float(route_scores.get(SOURCE_ROUTE, 0.0)), score_digits),
            TRANSLATION_ROUTE: round(float(route_scores.get(TRANSLATION_ROUTE, 0.0)), score_digits),
        },
        "sources": sources,
    }


def retrieve(
    normalized_query: str,
    src_lang: str,
    tgt_lang: str,
    documents: Sequence[Dict[str, Any]],
    dictionary: Optional[BilingualDictionary],
    retrieval_config: Dict[str, Any],
) -> Dict[str, Any]:
    """执行一次跨语言多路召回，返回有序候选与翻译信息。"""
    title_weight = float(retrieval_config.get("title_weight", 3.0))
    abstract_weight = float(retrieval_config.get("abstract_weight", 1.0))
    source_weight = float(retrieval_config.get("source_route_weight", 1.0))
    translation_weight = float(retrieval_config.get("translation_route_weight", 1.0))
    candidate_limit = int(retrieval_config.get("candidate_limit", 20))
    score_digits = int(retrieval_config.get("score_round_digits", 6))

    query_norm = normalize_text(normalized_query)
    source_docs = [doc for doc in documents if doc.get("language") == src_lang]
    target_docs = [doc for doc in documents if doc.get("language") == tgt_lang]

    source_scores = _route_score(
        source_docs, query_norm, title_weight, abstract_weight, score_digits
    )

    translated_query: Optional[str] = None
    translation_scores: Dict[str, float] = {}
    if dictionary is not None:
        translated_query = dictionary.translate(query_norm, src_lang, tgt_lang)
    elif src_lang == tgt_lang:
        translated_query = query_norm
    if translated_query:
        translation_scores = _route_score(
            target_docs, translated_query, title_weight, abstract_weight, score_digits
        )

    merged: Dict[str, Dict[str, Any]] = {}
    doc_index = {str(doc["doc_id"]): doc for doc in documents}

    for doc_id, score in source_scores.items():
        slot = merged.setdefault(doc_id, {"route_scores": {}})
        slot["route_scores"][SOURCE_ROUTE] = score

    for doc_id, score in translation_scores.items():
        slot = merged.setdefault(doc_id, {"route_scores": {}})
        slot["route_scores"][TRANSLATION_ROUTE] = score

    candidates: List[Dict[str, Any]] = []
    for doc_id, slot in merged.items():
        doc = doc_index.get(doc_id)
        if doc is None:
            continue
        route_scores = slot["route_scores"]
        fused = (
            source_weight * route_scores.get(SOURCE_ROUTE, 0.0)
            + translation_weight * route_scores.get(TRANSLATION_ROUTE, 0.0)
        )
        candidates.append(_candidate_view(doc, route_scores, fused, score_digits))

    candidates.sort(key=lambda item: (-item["fused_score"], item["doc_id"]))
    if candidate_limit > 0:
        candidates = candidates[:candidate_limit]

    return {
        "norm_query": query_norm,
        "translated_query": translated_query,
        "src_lang": src_lang,
        "tgt_lang": tgt_lang,
        "candidates": candidates,
        "candidate_doc_ids": [item["doc_id"] for item in candidates],
    }


def cache_key_for(
    pair_src: str,
    pair_tgt: str,
    normalized_query: str,
    index_version: str,
) -> str:
    """构造缓存键：索引版本 + 原文->目标语种对 + 规范化查询文本。

    键中显式包含有序语种对，因此 ``zh->en`` 与 ``en->zh`` 以及同一规范化
    词在不同语种对下必然得到不同键；键中显式包含索引版本，索引重建后
    新老版本互不共用条目。
    """
    return f"ck:{index_version}:{pair_src}->{pair_tgt}:{normalize_text(normalized_query)}"


def pair_of(src_lang: str, tgt_lang: str) -> str:
    return f"{src_lang}->{tgt_lang}"
