# -*- coding: utf-8 -*-
"""从句法弧与语块中识别三类候选指称：代词、零指代、名词性短语。"""

PRONOUNS = {"他", "她", "本人", "对方", "双方", "我", "我们", "其"}
DEMONSTRATIVES = {"该", "本", "这", "那"}


def extract_mentions(sentences, parsed_by_sent):
    """返回按 (句号, 起始偏移) 排序的候选指称列表。"""
    mentions = []
    counters = {}
    zero_counters = {}
    for sent in sentences:
        sid = sent["id"]
        parsed = parsed_by_sent[sid]
        counters.setdefault(sid, 0)
        zero_counters.setdefault(sid, 0)
        for chunk in parsed["chunks"]:
            head = chunk["head"]
            if len(chunk["tokens"]) == 1 and head["form"] in DEMONSTRATIVES:
                continue
            is_pronoun = (
                len(chunk["tokens"]) == 1
                and head["pos"] == "r"
                and head["form"] in PRONOUNS
            )
            mid = "M%d.%d" % (sid, counters[sid])
            counters[sid] += 1
            mentions.append({
                "id": mid,
                "sent": sid,
                "start": chunk["start"],
                "end": chunk["end"],
                "surface": chunk["surface"],
                "head": head["form"],
                "kind": "pronoun" if is_pronoun else "np",
                "role": chunk["role"],
                "gov": chunk["gov"],
                "etype": head.get("etype"),
                "gender": head.get("gender"),
                "number": head.get("number"),
                "evidence": None,
            })
        # 零指代：句内存在谓词但主谓弧缺省主语
        if parsed["predicate"] is not None and parsed["subject"] is None:
            pred = parsed["predicate"]
            zid = "Z%d.%d" % (sid, zero_counters[sid])
            zero_counters[sid] += 1
            mentions.append({
                "id": zid,
                "sent": sid,
                "start": pred["start"],
                "end": pred["start"],
                "surface": "∅",
                "head": None,
                "kind": "zero",
                "role": "subject",
                "gov": None,
                "etype": None,
                "gender": None,
                "number": None,
                "evidence": (
                    "句%d谓词'%s'缺省主语(SBV弧缺失)，依据主谓结构"
                    "继承最近前句主语" % (sid, pred["form"])
                ),
            })
    mentions.sort(key=lambda m: (m["sent"], m["start"], m["id"]))
    return mentions
