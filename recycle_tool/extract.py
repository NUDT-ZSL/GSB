"""评价目标抽取：构件-评价词配对、否定/程度修正、跨句指代、持有者归属。"""

import re

from . import segment, depparse

PRONOUNS = ["它们", "他们", "其", "该批", "这批", "此批", "这些", "它"]
GENERIC_NOUN_STOP = {"情况", "整体", "外观", "材料", "五金", "强度", "现场", "批次", "时候", "方面"}

REASON_NO_ANTECEDENT = "NO_ANTECEDENT"        # 无先行构件可回溯
REASON_UNMAPPED = "UNMAPPED_COMPONENT"        # 候选构件未入词表

_HOLDER_MARK_RE = None


def _holder_re(lex):
    global _HOLDER_MARK_RE
    if _HOLDER_MARK_RE is None:
        aliases = "|".join(re.escape(a) for a in lex.submitter_alias_sorted)
        _HOLDER_MARK_RE = re.compile(f"({aliases})(?:认为|反馈|提出|建议|要求|上报|报)")
    return _HOLDER_MARK_RE


def find_mentions(sent, lex):
    """按构件类别词表边界最长匹配，返回构件提及（含类别映射）。"""
    text, base = sent["text"], sent["start"]
    mentions = []
    i = 0
    while i < len(text):
        hit = None
        for alias in lex.aliases_sorted:
            if text.startswith(alias, i):
                hit = alias
                break
        if hit:
            cat, mat = lex.alias_map[hit]
            mentions.append({"text": hit, "category": cat, "material": mat,
                             "start": base + i, "end": base + i + len(hit)})
            i += len(hit)
        else:
            i += 1
    return mentions


def find_unmapped_candidates(tokens, mentions, lex):
    """保留无法映射到构件类别的名词候选词。"""
    covered = [(m["start"], m["end"]) for m in mentions]
    cands = []
    for t in tokens:
        if not t["flag"].startswith("n") or len(t["word"]) < 2:
            continue
        if t["word"] in GENERIC_NOUN_STOP or t["word"] in lex.opinions:
            continue
        if any(s <= t["start"] < e for s, e in covered):
            continue
        if t["word"] in lex.alias_map:
            continue
        cands.append({"word": t["word"], "start": t["start"], "end": t["end"]})
    return cands


def _find_opinions(tokens, lex):
    hits = []
    for i, t in enumerate(tokens):
        if t["word"] in lex.opinions:
            entry = lex.opinions[t["word"]]
            hits.append({"token_idx": i, "word": t["word"], "start": t["start"], "end": t["end"],
                         "polarity0": entry["polarity"], "intensity0": entry["intensity"],
                         "kind": entry["kind"]})
    return hits


def _apply_negation_degree(hit, tokens, lex):
    """否定词仅在依存作用域（紧邻修饰链）内翻转极性；程度副词按权重调整强度并裁剪。"""
    oi = hit["token_idx"]
    neg_words, deg_words = [], []
    j = oi - 1
    while j >= 0 and (tokens[j]["word"] in lex.negations or tokens[j]["word"] in lex.degree_adverbs):
        w = tokens[j]["word"]
        (neg_words if w in lex.negations else deg_words).append(w)
        j -= 1
    if oi + 1 < len(tokens) and tokens[oi + 1]["word"] in lex.degree_adverbs:
        deg_words.append(tokens[oi + 1]["word"])
    polarity = hit["polarity0"] * ((-1) ** len(neg_words))
    intensity = hit["intensity0"]
    for w in deg_words:
        intensity *= lex.degree_adverbs[w]
    lo, hi = lex.intensity_clip
    intensity = max(lo, min(hi, intensity))
    return polarity, round(intensity, 4), neg_words, deg_words


def _sentence_holders(sent, lex):
    """句内提交方标记及其归一类型，用于逐评价归属。"""
    marks = []
    for m in _holder_re(lex).finditer(sent["text"]):
        marks.append({"pos": sent["start"] + m.start(), "type": lex.submitter_alias[m.group(1)]})
    return marks


def extract_feedback(fb, lex):
    """处理单条反馈文本，返回 tokens/依存弧/评价目标/悬空评价/持有者记录。"""
    segment.load_user_dict(lex)
    text = fb["text"]
    default_holder = lex.normalize_submitter(fb.get("submitter_raw", ""))
    sents = segment.split_sentences(text)

    all_tokens, all_arcs, targets, dangling, holders = [], [], [], [], []
    unmapped_all = []
    ctx_categories = []  # 指代链：最近一句提及的构件类别（有序去重）

    for si, sent in enumerate(sents):
        tokens = segment.tokenize(sent["text"], sent["start"])
        mentions = find_mentions(sent, lex)
        unmapped = find_unmapped_candidates(tokens, mentions, lex)
        unmapped_all.extend(unmapped)
        opinions = _find_opinions(tokens, lex)
        holder_marks = _sentence_holders(sent, lex)
        pronoun_used = any(p in sent["text"] for p in PRONOUNS)

        # 句内目标分组：评价词与其前方、上一评价词之后的构件提及配对
        prev_op_end = -1
        prev_group = []
        for hit in opinions:
            group = [m for m in mentions if m["end"] <= hit["start"] and m["start"] >= prev_op_end]
            if not group:
                group = prev_group  # 并列谓语共用主语，如“过梁出现裂缝且…剥落”
            hit["target_mentions"] = group
            prev_op_end = hit["end"]
            if group:
                prev_group = group

        for hit in opinions:
            polarity, intensity, neg_words, deg_words = _apply_negation_degree(hit, tokens, lex)
            # 持有者：句内最近的先行提交方标记，否则用反馈级提交方
            holder = default_holder
            prior = [m for m in holder_marks if m["pos"] <= hit["start"]]
            if prior:
                holder = prior[-1]["type"]
            holders.append({"feedback_id": fb["id"], "sentence_idx": si,
                            "opinion": hit["word"], "holder": holder})

            group = hit["target_mentions"]
            source = "mention"
            if not group:
                # 跨句指代 / 主语省略：回溯前文同类构件类别
                if ctx_categories:
                    source = "coreference" if pronoun_used else "topic_chain"
                    group = [{"text": c, "category": c, "material": lex.category_material.get(c, ""),
                              "start": None, "end": None} for c in ctx_categories]
                else:
                    reason = REASON_UNMAPPED if unmapped else REASON_NO_ANTECEDENT
                    dangling.append({
                        "feedback_id": fb["id"], "sentence_idx": si,
                        "opinion": hit["word"], "start": hit["start"], "end": hit["end"],
                        "reason_code": reason,
                        "candidate": unmapped[0]["word"] if unmapped else None,
                        "holder": holder,
                        "polarity": polarity, "intensity": intensity,
                    })
                    continue

            seen = set()
            for m in group:
                if m["category"] in seen:
                    continue
                seen.add(m["category"])
                targets.append({
                    "feedback_id": fb["id"], "sentence_idx": si,
                    "category": m["category"], "material": m["material"],
                    "target_text": m["text"],
                    "opinion": hit["word"], "op_start": hit["start"], "op_end": hit["end"],
                    "polarity0": hit["polarity0"], "intensity0": hit["intensity0"],
                    "negated": bool(neg_words), "neg_words": neg_words,
                    "degree_words": deg_words,
                    "polarity": polarity, "intensity": intensity,
                    "holder": holder, "source": source,
                })

        arcs = depparse.parse_sentence(tokens, mentions, opinions, lex)
        for t in tokens:
            all_tokens.append({"feedback_id": fb["id"], "sentence_idx": si, **t})
        for a in arcs:
            all_arcs.append({"feedback_id": fb["id"], "sentence_idx": si, **a})

        if mentions:
            cats = []
            for m in mentions:
                if m["category"] not in cats:
                    cats.append(m["category"])
            ctx_categories = cats

    return {
        "feedback_id": fb["id"],
        "holder_type": default_holder,
        "tokens": all_tokens,
        "arcs": all_arcs,
        "targets": targets,
        "dangling": dangling,
        "holders": holders,
        "unmapped_candidates": unmapped_all,
    }
