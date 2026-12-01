"""条文版本消歧：显式版本线索 + 条文内容关键词/相似度评分。"""
from __future__ import annotations

import difflib
from typing import Dict, List, Optional

from .lexicons import CURRENT_CLUE_RE, YEAR_CLUE_RE


def _article_text(cand: Dict) -> str:
    parts = [cand.get("content", "")]
    for k in cand.get("kuan", []) or []:
        if isinstance(k, str):
            parts.append(k)
        elif isinstance(k, dict):
            parts.append(k.get("text", ""))
    parts.extend(cand.get("keywords", []) or [])
    return "\n".join(parts)


def _clue_hits(cand: Dict, context: str) -> List[str]:
    hits: List[str] = []
    year = cand.get("year")
    for m in YEAR_CLUE_RE.finditer(context):
        if year is not None and int(m.group("year")) == int(year):
            cue = m.group("cue") or ""
            hits.append(m.group(0).strip() + (f"（线索:{cue}）" if cue else ""))
    if cand.get("current") and CURRENT_CLUE_RE.search(context):
        hits.append(CURRENT_CLUE_RE.search(context).group(0))
    return hits


def score_candidate(cand: Dict, context: str) -> Dict:
    clue_hits = _clue_hits(cand, context)
    clue_score = 100 * len(clue_hits)
    keywords = cand.get("keywords", []) or []
    matched = [kw for kw in keywords if kw and kw in context]
    keyword_score = 10 * len(matched)
    ratio = difflib.SequenceMatcher(None, context, _article_text(cand)).ratio()
    content_score = round(keyword_score + ratio * 20, 2)
    return {
        "version_id": cand["version_id"],
        "version_no": cand.get("version_no"),
        "year": cand.get("year"),
        "label": cand.get("label", ""),
        "current": bool(cand.get("current")),
        "clue_hits": clue_hits,
        "clue_score": clue_score,
        "matched_keywords": matched,
        "keyword_score": keyword_score,
        "text_ratio": round(ratio, 4),
        "content_score": content_score,
        "total": round(clue_score + content_score, 2),
    }


def disambiguate(ref: Dict, sentence_text: str) -> Dict:
    """返回挂载到引用上的 version 判定块。"""
    candidates = ref.get("provision_candidates", [])
    brief = [
        {"version_id": c["version_id"], "version_no": c.get("version_no"),
         "year": c.get("year"), "label": c.get("label", ""), "current": bool(c.get("current"))}
        for c in candidates
    ]
    if not candidates:
        return {
            "status": "no_provision",
            "version_id": None,
            "candidates": [],
            "evidence": [],
            "winner_reason": "法规名称未在条文集中匹配，无法定位版本候选（见法规还原候选）。",
        }
    if len(candidates) == 1:
        ev = score_candidate(candidates[0], sentence_text)
        return {
            "status": "resolved",
            "version_id": candidates[0]["version_id"],
            "version_no": candidates[0].get("version_no"),
            "year": candidates[0].get("year"),
            "candidates": brief,
            "evidence": [ev],
            "winner_reason": f"条文标识 {ref.get('article_key')} 在条文集中仅有版本 {candidates[0]['version_id']}，直接确定。",
        }

    evidence = [score_candidate(c, sentence_text) for c in candidates]
    clue_positive = [e for e in evidence if e["clue_score"] > 0]

    if len(clue_positive) >= 2:
        clues = []
        for e in clue_positive:
            clues.extend(f"{e['version_id']}←{h}" for h in e["clue_hits"])
        return {
            "status": "version_conflict",
            "version_id": None,
            "candidates": brief,
            "evidence": evidence,
            "winner_reason": "同一条文标识存在多个版本，且案例句中出现相互冲突的显式版本线索："
                             + "；".join(clues) + "。保留全部候选版本，标记“版本冲突”供人工复核。",
        }

    if len(clue_positive) == 1:
        win = clue_positive[0]
        return {
            "status": "resolved",
            "version_id": win["version_id"],
            "version_no": win["version_no"],
            "year": win["year"],
            "candidates": brief,
            "evidence": evidence,
            "winner_reason": f"显式版本线索命中 {win['version_id']}（{ '；'.join(win['clue_hits']) }），"
                             f"线索优先级高于内容相似度；内容得分 {win['content_score']}。",
        }

    ranked = sorted(evidence, key=lambda e: e["content_score"], reverse=True)
    top, second = ranked[0], ranked[1] if len(ranked) > 1 else None
    margin = top["content_score"] - (second["content_score"] if second else 0)
    if top["content_score"] <= 0 or margin < 3:
        return {
            "status": "version_undetermined",
            "version_id": None,
            "candidates": brief,
            "evidence": evidence,
            "winner_reason": (
                "无显式版本线索，且各版本条文内容在引用上下文内关键词命中/相似度不足"
                f"（最高内容得分 {top['content_score']}，次高 {second['content_score'] if second else 0}，"
                f"分差 {round(margin, 2)}），保留全部候选并标注“版本未定”。"
            ),
        }
    return {
        "status": "resolved",
        "version_id": top["version_id"],
        "version_no": top["version_no"],
        "year": top["year"],
        "candidates": brief,
        "evidence": evidence,
        "winner_reason": f"无显式年份线索；按条文内容关键词匹配选择 {top['version_id']}"
                         f"（命中关键词 {top['matched_keywords']}，内容得分 {top['content_score']}，"
                         f"领先次高 {round(margin, 2)}）。",
    }
