"""引用—事件归属：同句共现 → 回指共指链 → 段落作用域评分 → 归属歧义。"""
from __future__ import annotations

import difflib
import math
import re
from typing import Dict, List, Optional

from .common import containing_span, split_clauses, split_sentences
from .lexicons import ANAPHORA_PATTERNS, HEAD_TYPE_HINT

THEME_TERMS = {
    "合同订立": ["订立", "签订", "签署", "签约", "合同", "协议", "成立", "要约", "承诺"],
    "履行": ["履行", "交付", "交货", "支付", "付款", "赔付", "清偿", "返还", "义务"],
    "违约": ["违约", "逾期", "不履行", "拒付", "延期", "催告", "赔偿"],
    "解除": ["解除", "终止", "撤销"],
    "侵权": ["侵权", "侵害", "侵犯", "损害", "打伤", "损毁", "人身权益"],
    "诉讼": ["起诉", "诉讼", "法院", "立案", "受理", "裁判", "诉状"],
    "仲裁": ["仲裁", "仲裁委员会", "仲裁协议", "仲裁申请"],
    "调解": ["调解", "调解协议", "调解委员会", "调处", "和解"],
}


def _gap(ref: Dict, ev: Dict) -> int:
    rs, re_ = ref["start"], ref["end"]
    ts, te = ev["trigger"]["start"], ev["trigger"]["end"]
    if te <= rs:
        return rs - te
    if re_ <= ts:
        return ts - re_
    return 0


def _sentence_index_of(sentences: List[Dict], pos: int) -> int:
    sp = containing_span(sentences, pos)
    return sp["index"] if sp else -1


def _find_anaphors(sentence_text: str, sent_start: int) -> List[Dict]:
    mentions = []
    for pat, _hint_unused, label in ANAPHORA_PATTERNS:
        for m in pat.finditer(sentence_text):
            surface = m.group(0)
            head = label
            for key in sorted(HEAD_TYPE_HINT.keys(), key=len, reverse=True):
                if key in surface:
                    head = key
                    break
            mentions.append({
                "surface": surface,
                "head": head,
                "abs_start": sent_start + m.start(),
                "abs_end": sent_start + m.end(),
            })
    # 去重（同一跨度取最长匹配）
    mentions.sort(key=lambda a: (a["abs_start"], -(a["abs_end"] - a["abs_start"])))
    deduped = []
    for men in mentions:
        if deduped and men["abs_start"] < deduped[-1]["abs_end"]:
            if men["abs_end"] - men["abs_start"] > deduped[-1]["abs_end"] - deduped[-1]["abs_start"]:
                deduped[-1] = men
            continue
        deduped.append(men)
    return deduped


def _resolve_anaphor(mention: Dict, events: List[Dict], ref_start: int) -> Optional[Dict]:
    head = mention["head"]
    hint = HEAD_TYPE_HINT.get(head)
    scored = []
    for ev in events:
        if ev["trigger"]["start"] >= ref_start:
            continue  # 先行语候选窗口：引用之前的全部事件
        score = 0.0
        reasons = []
        dist = max(0, mention["abs_start"] - ev["trigger"]["end"])
        recency = round(32 * math.exp(-dist / 55.0), 1)
        score += recency
        reasons.append(f"时序邻近(距离{dist})得分{recency}")
        if hint and ev["type"] == hint:
            score += 35
            reasons.append(f"回指中心语“{head}”提示类型→{ev['type']}(+35)")
        obj = ev["arguments"]["object"]
        obj_text = obj.get("value", "") + obj["raw"]
        if head and len(head) >= 2 and head in obj_text:
            score += 25
            reasons.append(f"中心语与对象论元“{obj['raw']}”词汇重合(+25)")
        elif head and head in ev["trigger"]["raw"]:
            score += 10
            reasons.append(f"中心语与触发词“{ev['trigger']['raw']}”重合(+10)")
        if head in ("案件回指", "对此", "前述", "上述", "其行为"):
            score += 4
            reasons.append("泛化回指按最近先行事件排序(+4)")
        scored.append({"event": ev, "score": round(score, 2), "reasons": reasons})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[0] if scored else None


def _bigram_jaccard(a: str, b: str) -> float:
    def bigrams(s: str) -> set:
        s = re.sub(r"\s+", "", s)
        return {s[i:i + 2] for i in range(len(s) - 1)}
    ba, bb = bigrams(a), bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def _scope_scores(ref: Dict, events: List[Dict], sentences: List[Dict],
                  para_text: str) -> List[Dict]:
    ref_sent_idx = _sentence_index_of(sentences, ref["start"])
    masked_context = para_text[ref["start"]:ref["end"]]
    # 用空格替换引用跨度，避免法规名称本身提供主题词
    masked_sentence = None
    ref_sent = containing_span(sentences, ref["start"])
    if ref_sent:
        local = ref_sent["text"]
        ls = ref_sent["start"]
        masked = local[:ref["start"] - ls] + " " * (ref["end"] - ref["start"]) + local[ref["end"] - ls:]
        masked_sentence = masked
    article_terms = []
    article_blob_parts = []
    for cand in ref.get("provision_candidates", []):
        article_terms.extend(cand.get("keywords", []) or [])
        article_blob_parts.append(cand.get("content", ""))
        for k in cand.get("kuan", []) or []:
            article_blob_parts.append(k if isinstance(k, str) else k.get("text", ""))
    article_blob = " ".join(article_blob_parts)
    context_blob = (masked_sentence or "") + " " + article_blob

    ranked = []
    for ev in events:
        score = 0.0
        reasons = []
        ev_sent_idx = ev.get("sentence_index", _sentence_index_of(sentences, ev["trigger"]["start"]))
        adj = 25 if abs(ev_sent_idx - ref_sent_idx) <= 1 and ev_sent_idx != ref_sent_idx else 0
        if adj:
            score += adj
            reasons.append(f"相邻句(+{adj})")
        gap = _gap(ref, ev)
        recency = max(0.0, 20 - gap / 25.0)
        score += recency
        reasons.append(f"字符距离{gap}→邻近{round(recency, 1)}")

        ev_local = " ".join([
            sentences[ev_sent_idx]["text"] if 0 <= ev_sent_idx < len(sentences) else "",
            ev["trigger"]["raw"],
            ev["arguments"]["subject"]["raw"],
            ev["arguments"]["object"]["raw"],
        ])
        kw_hits = [kw for kw in set(article_terms) if kw and kw in ev_local]
        kw_score = 8 * len(kw_hits)
        if kw_hits:
            score += kw_score
            reasons.append(f"条文关键词命中{kw_hits}(+{kw_score})")

        theme_hits = [t for t in THEME_TERMS.get(ev["type"], []) if t in (masked_sentence or "")]
        bridge = min(24, 6 * len(set(theme_hits)))
        if bridge:
            score += bridge
            reasons.append(f"引用上下文含{ev['type']}主题词{sorted(set(theme_hits))}(+{bridge})")

        bg = _bigram_jaccard(context_blob, ev_local) * 30
        if bg >= 1:
            score += round(bg, 1)
            reasons.append(f"字面二元组相似{round(bg, 1)}")

        theme_hits_article = [
            t for t in THEME_TERMS.get(ev["type"], []) if t in article_blob
        ]
        affinity = min(25, 5 * len(set(theme_hits_article)))
        if affinity:
            score += affinity
            reasons.append(f"条文内容含{ev['type']}主题词{sorted(set(theme_hits_article))}(+{affinity})")

        topic_component = kw_score + bridge + round(bg, 1) + affinity
        ranked.append({
            "event_id": ev["event_id"],
            "type": ev["type"],
            "score": round(score, 2),
            "topic_score": round(topic_component, 2),
            "reasons": reasons,
        })
    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked


def attribute_references(refs: List[Dict], events_by_pid: Dict[str, List[Dict]],
                         sentences_by_pid: Dict[str, List[Dict]]) -> None:
    attr_by_ref: Dict[str, Dict] = {}
    for ref in refs:  # refs 已按段落顺序、偏移升序排列
        pid = ref["paragraph_id"]
        events = events_by_pid.get(pid, [])
        sentences = sentences_by_pid.get(pid, [])
        result = _attribute_one(ref, events, sentences, attr_by_ref)
        ref["attribution"] = result
        attr_by_ref[ref["ref_id"]] = result


def _attribute_one(ref: Dict, events: List[Dict], sentences: List[Dict],
                   attr_by_ref: Dict[str, Dict]) -> Dict:
    ref_start, ref_end = ref["start"], ref["end"]
    ref_sent = containing_span(sentences, ref_start) or {
        "index": 0, "start": 0, "end": len(ref.get("_para_text", "")), "text": ""}
    clauses = split_clauses(ref_sent["text"], base=ref_sent["start"])
    ref_clause = containing_span(clauses, ref_start) or ref_sent

    candidates_ranked = _scope_scores(ref, events, sentences, "")

    # 规则 1：同句法块 / 同句共现
    same_clause = [
        e for e in events
        if ref_clause["start"] <= e["trigger"]["start"] < ref_clause["end"]
    ]
    same_sentence = [
        e for e in events
        if ref_sent["start"] <= e["trigger"]["start"] < ref_sent["end"]
    ]
    if same_clause:
        best = min(same_clause, key=lambda e: _gap(ref, e))
        return _assigned(best, "共现",
                         f"引用与事件触发词“{best['trigger']['raw']}”位于同一句法块"
                         f"（块偏移 {ref_clause['start']}-{ref_clause['end']}），"
                         f"事件类型 {best['type']}。", candidates_ranked)
    if same_sentence:
        best = min(same_sentence, key=lambda e: _gap(ref, e))
        return _assigned(best, "共现",
                         f"引用与触发词“{best['trigger']['raw']}”同句共现（句偏移 "
                         f"{ref_sent['start']}-{ref_sent['end']}，跨逗号句法块），事件类型 {best['type']}。",
                         candidates_ranked)

    # 回指局部窗口：引用所在句法块及其紧邻的前后块（同句内跨逗号回指）
    ref_clause_idx = clauses.index(ref_clause) if ref_clause in clauses else -1

    def _near_ref(men: Dict) -> bool:
        if ref_clause_idx < 0:
            return True
        m_clause = containing_span(clauses, men["abs_start"])
        if m_clause is None:
            return True
        try:
            return abs(clauses.index(m_clause) - ref_clause_idx) <= 1
        except ValueError:
            return True

    # 规则 2a：本句近邻句法块中的回指代词/名词 → 先行语解析
    anaphors = [m for m in _find_anaphors(ref_sent["text"], ref_sent["start"]) if _near_ref(m)]
    best_coref = None
    for men in anaphors:
        resolved = _resolve_anaphor(men, events, ref_start)
        if resolved and (best_coref is None or resolved["score"] > best_coref[1]["score"]):
            best_coref = (men, resolved)
    if best_coref and best_coref[1]["score"] >= 20:
        men, resolved = best_coref
        ev = resolved["event"]
        return _assigned(
            ev, "共指",
            f"本句回指表达“{men['surface']}”（偏移 {men['abs_start']}-{men['abs_end']}，"
            f"中心语“{men['head']}”）的先行语解析为事件 {ev['event_id']}（{ev['type']}）；"
            f"排序依据：{'；'.join(resolved['reasons'])}。",
            candidates_ranked, chain=[f"回指“{men['surface']}” → {ev['event_id']}"])

    # 规则 2b：相邻句共指链（以。！？为句界；相邻句中的回指先行语）
    ref_idx = ref_sent["index"]
    for delta in (-1, 1):
        for sent in sentences:
            if sent["index"] != ref_idx + delta:
                continue
            for men in _find_anaphors(sent["text"], sent["start"]):
                resolved = _resolve_anaphor(men, events, men["abs_start"])
                if resolved and resolved["score"] >= 20:
                    ev = resolved["event"]
                    direction = "前一句" if delta < 0 else "后一句"
                    return _assigned(
                        ev, "共指",
                        f"相邻{direction}中的回指表达“{men['surface']}”（偏移 "
                        f"{men['abs_start']}-{men['abs_end']}）经共指链指向事件 {ev['event_id']}"
                        f"（{ev['type']}）；本引用所在句无直接事件触发，沿相邻句共指链归属。",
                        candidates_ranked,
                        chain=[f"相邻{direction}“{men['surface']}” → {ev['event_id']} → 本引用"])

    # 规则 2c：省略序号/法规回指沿“条文锚点引用”的归属链传播
    # （裸条文号仅借锚点还原法规名时不传播归属）
    anchor = ref.get("inherit_anchor")
    if anchor and anchor.get("anchor_ref_id") and (
            ref.get("citation_kind") in ("omitted_article", "law_anaphora_cite")
            or ref.get("kind") in ("omitted_article", "law_anaphora_cite")):
        anchor_attr = attr_by_ref.get(anchor["anchor_ref_id"])
        if anchor_attr and anchor_attr.get("event_id") and anchor_attr["event_id"] != "歧义":
            ev_id = anchor_attr["event_id"]
            ev = next((e for e in events if e["event_id"] == ev_id), None)
            if ev:
                return _assigned(
                    ev, "作用域",
                    f"本引用为省略/回指形式，推断锚点“{anchor['raw']}”（偏移 "
                    f"{anchor['start']}-{anchor['end']}）已归属事件 {ev_id}（{ev['type']}），"
                    f"沿条文锚点—事件归属链传播。",
                    candidates_ranked,
                    chain=[f"锚点 {anchor['anchor_ref_id']} → {ev_id} → 本引用"])

    # 规则 3：段落作用域评分（综合结构邻近 + 条文主题匹配）
    top = candidates_ranked[0] if candidates_ranked else None
    second = candidates_ranked[1] if len(candidates_ranked) > 1 else None
    margin = top["score"] - (second["score"] if second else 0) if top else 0
    topic_ranked = sorted(candidates_ranked, key=lambda c: c["topic_score"], reverse=True)
    topic_top = topic_ranked[0] if topic_ranked else None
    topic_second = topic_ranked[1] if len(topic_ranked) > 1 else None
    topic_dominant = (
        topic_top and topic_top["topic_score"] >= 20
        and (not topic_second or topic_top["topic_score"] - topic_second["topic_score"] >= 8)
    )
    balanced_ok = (
        top and top["score"] >= 48 and margin >= 8 and top["topic_score"] >= 10
    )
    if topic_dominant:
        ev = next(e for e in events if e["event_id"] == topic_top["event_id"])
        return _assigned(
            ev, "作用域",
            f"段落作用域（条文主题主导）：事件 {topic_top['event_id']} 主题分 "
            f"{topic_top['topic_score']}（领先次高 "
            f"{round(topic_top['topic_score'] - (topic_second['topic_score'] if topic_second else 0), 2)}）；"
            f"依据：{'；'.join(topic_top['reasons'][:6])}。",
            candidates_ranked)
    if balanced_ok:
        ev = next(e for e in events if e["event_id"] == top["event_id"])
        return _assigned(
            ev, "作用域",
            f"段落作用域归属：候选综合评分 {top['score']}（领先次高 {round(margin, 2)}，"
            f"主题分 {top['topic_score']}）；依据：{'；'.join(top['reasons'][:5])}。",
            candidates_ranked)

    # 无法可靠归属 → 歧义，列出全部候选与排序理由
    cand_out = [
        {"event_id": c["event_id"], "type": c["type"], "score": c["score"],
         "topic_score": c["topic_score"], "ranking_reasons": c["reasons"]}
        for c in candidates_ranked
    ]
    return {
        "event_id": "歧义",
        "basis": "歧义",
        "reason": "同句无事件触发共现，本句及相邻句未解析到可靠回指先行语，"
                  "段落作用域评分无主导候选（最高分 "
                  f"{top['score'] if top else 0}，分差 {round(margin, 2)}，主题分 "
                  f"{top['topic_score'] if top else 0}）；按规则不强行指派，列为归属歧义待人工复核。",
        "candidates": cand_out,
        "chain": [],
    }


def _assigned(ev: Dict, basis: str, reason: str, ranked: List[Dict],
               chain: Optional[List[str]] = None) -> Dict:
    cand_out = [
        {"event_id": c["event_id"], "type": c["type"], "score": c["score"],
         "topic_score": c["topic_score"], "ranking_reasons": c["reasons"]}
        for c in ranked
    ]
    return {
        "event_id": ev["event_id"],
        "basis": basis,
        "reason": reason,
        "candidates": cand_out,
        "chain": chain or [],
    }
