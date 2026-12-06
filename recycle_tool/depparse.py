"""基于规则的离线依存句法分析：输出词间依存弧方向与关系类型。

依存方向约定：head 为支配词，dep 为从属词（head <- dep）。
关系类型：nsubj（名词主语）、dobj（动宾）、conj（并列）、neg（否定修饰）、advmod（程度修饰）。
"""

TRIGGER_VERBS = {"出现", "存在", "有", "发生", "发现", "已"}


def _token_index_at(tokens, offset):
    for i, t in enumerate(tokens):
        if t["start"] <= offset < t["end"]:
            return i
    return None


def parse_sentence(tokens, mentions, opinion_hits, lex):
    """生成单句依存弧。

    tokens: 词序列；mentions: 构件提及列表；opinion_hits: 评价词命中列表
    （含 token_idx）。返回 arcs: [{head, dep, rel, head_word, dep_word}]。
    """
    arcs = []

    # 否定词与程度副词依附于评价词
    for hit in opinion_hits:
        oi = hit["token_idx"]
        j = oi - 1
        while j >= 0 and (tokens[j]["word"] in lex.negations or tokens[j]["word"] in lex.degree_adverbs):
            rel = "neg" if tokens[j]["word"] in lex.negations else "advmod"
            arcs.append({"head": oi, "dep": j, "rel": rel,
                         "head_word": tokens[oi]["word"], "dep_word": tokens[j]["word"]})
            j -= 1
        # 后置程度副词，如“变形轻微”
        if oi + 1 < len(tokens) and tokens[oi + 1]["word"] in lex.degree_adverbs:
            arcs.append({"head": oi, "dep": oi + 1, "rel": "advmod",
                         "head_word": tokens[oi]["word"], "dep_word": tokens[oi + 1]["word"]})

    # 构件名词与评价词之间的主谓/动宾弧
    for hit in opinion_hits:
        oi = hit["token_idx"]
        for m in hit.get("target_mentions", []):
            mi = _token_index_at(tokens, m["start"])
            if mi is None:
                continue
            # 构件与评价词之间存在触发动词（出现/存在/有…）时建立动宾链
            verb_idx = None
            for k in range(mi + 1, oi):
                if tokens[k]["word"] in TRIGGER_VERBS:
                    verb_idx = k
            if verb_idx is not None:
                arcs.append({"head": verb_idx, "dep": mi, "rel": "nsubj",
                             "head_word": tokens[verb_idx]["word"], "dep_word": tokens[mi]["word"]})
                arcs.append({"head": verb_idx, "dep": oi, "rel": "dobj",
                             "head_word": tokens[verb_idx]["word"], "dep_word": tokens[oi]["word"]})
            else:
                arcs.append({"head": oi, "dep": mi, "rel": "nsubj",
                             "head_word": tokens[oi]["word"], "dep_word": tokens[mi]["word"]})

    # 同组并列构件之间的 conj 弧
    for hit in opinion_hits:
        group = hit.get("target_mentions", [])
        for a, b in zip(group, group[1:]):
            ai = _token_index_at(tokens, a["start"])
            bi = _token_index_at(tokens, b["start"])
            if ai is not None and bi is not None:
                arcs.append({"head": ai, "dep": bi, "rel": "conj",
                             "head_word": tokens[ai]["word"], "dep_word": tokens[bi]["word"]})
    # 并列谓语共用主语会产生重复弧，按 (head, dep, rel) 去重
    seen, uniq = set(), []
    for a in arcs:
        key = (a["head"], a["dep"], a["rel"])
        if key not in seen:
            seen.add(key)
            uniq.append(a)
    return uniq
