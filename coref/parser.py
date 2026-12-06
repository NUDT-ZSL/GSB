# -*- coding: utf-8 -*-
"""基于本地规则的依存分析：主谓(SBV)、动宾(VOB)、定中(ATT)、状中(ADV)。

规则概要：
- 名词性语块(NP chunk)：连续 nr/n/nl/r 词序列，末词为中心语；
  语块前紧邻介词则记为介词管辖(gov)。
- 主谓语：句内第一个动词；其前最近的非介词管辖语块为主语，
  其后最近的非介词管辖语块为宾语。
- 定中：语块内部修饰语 -> 中心语；"的"字结构修饰语 -> 中心名词。
- 状中：谓词前副词、介词短语 -> 谓词。
"""

NOMINAL_POS = {"nr", "n", "nl", "r"}
DEMONSTRATIVES = {"该", "本", "这", "那"}


def build_chunks(tokens):
    chunks = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok["pos"] in NOMINAL_POS:
            j = i
            while j + 1 < len(tokens) and tokens[j + 1]["pos"] in NOMINAL_POS:
                j += 1
            run = tokens[i:j + 1]
            # 指示词（该/本/这/那）引导的子语块单独切出：
            # “该路口信号灯” -> [该路口][信号灯]
            groups = []
            k = 0
            while k < len(run):
                if run[k]["form"] in DEMONSTRATIVES and k + 1 < len(run):
                    groups.append(run[k:k + 2])
                    k += 2
                else:
                    groups.append(run[k:])
                    break
            for group in groups:
                gov = None
                head_idx = tokens.index(group[0])
                if head_idx > 0 and tokens[head_idx - 1]["pos"] == "p":
                    gov = tokens[head_idx - 1]["form"]
                chunks.append({
                    "tokens": group,
                    "head": group[-1],
                    "start": group[0]["start"],
                    "end": group[-1]["end"],
                    "surface": "".join(t["form"] for t in group),
                    "gov": gov,
                    "role": "none",
                })
            i = j + 1
        else:
            i += 1
    return chunks


def parse_sentence(sent):
    """对单句做依存分析，返回 {chunks, arcs, predicate, passive, subject, object}。"""
    tokens = sent["tokens"]
    chunks = build_chunks(tokens)
    arcs = []

    predicate = next((t for t in tokens if t["pos"] == "v"), None)
    passive = False
    subject = None
    obj = None

    if predicate is not None:
        passive = any(
            t["form"] == "被" and t["gidx"] < predicate["gidx"] for t in tokens
        )
        before = [c for c in chunks
                  if c["tokens"][-1]["gidx"] < predicate["gidx"] and c["gov"] is None]
        after = [c for c in chunks
                 if c["tokens"][0]["gidx"] > predicate["gidx"] and c["gov"] is None]
        subject = before[-1] if before else None
        obj = after[0] if after else None

    for idx, chunk in enumerate(chunks):
        if chunk is subject:
            chunk["role"] = "subject"
        elif chunk is obj:
            chunk["role"] = "object"
        elif chunk["gov"] is not None:
            chunk["role"] = "adverbial"
        elif subject is not None and idx < chunks.index(subject):
            chunk["role"] = "attribute"

    if predicate is not None and subject is not None:
        arcs.append(_arc("SBV", predicate, subject["head"], sent["id"]))
    if predicate is not None and obj is not None:
        arcs.append(_arc("VOB", predicate, obj["head"], sent["id"]))
    for chunk in chunks:
        for mod in chunk["tokens"][:-1]:
            arcs.append(_arc("ATT", chunk["head"], mod, sent["id"]))
    if predicate is not None:
        for tok in tokens:
            if tok["gidx"] >= predicate["gidx"]:
                break
            if tok["pos"] == "d":
                arcs.append(_arc("ADV", predicate, tok, sent["id"]))
        for chunk in chunks:
            if chunk["gov"] is not None and \
                    chunk["tokens"][-1]["gidx"] < predicate["gidx"]:
                arcs.append(_arc("ADV", predicate, chunk["head"], sent["id"]))

    return {
        "sent": sent["id"],
        "chunks": chunks,
        "arcs": arcs,
        "predicate": predicate,
        "passive": passive,
        "subject": subject,
        "object": obj,
    }


def _arc(rel, head, dep, sent_id):
    return {
        "rel": rel, "sent": sent_id,
        "head_gidx": head["gidx"], "dep_gidx": dep["gidx"],
        "head_form": head["form"], "dep_form": dep["form"],
    }
