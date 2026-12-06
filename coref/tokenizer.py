# -*- coding: utf-8 -*-
"""断句 + 基于词典最大匹配的中文分词与词性标注。

输出每个词语单元的词形、所属句号、句内/全局字符偏移与词性，
偏移与原文逐字对齐（token[start:end] == 原文切片）。
"""

from .lexicon import LEXICON, SENT_END, INNER_PUNCT

_MAX_LEN = max(len(w) for w in LEXICON)


def split_sentences(text):
    """按句末标点与空白切句，返回 [{id, start, end}]（半开区间，不含句末符）。"""
    sentences = []
    start = None
    sid = 0
    for i, ch in enumerate(text):
        if ch in SENT_END or ch.isspace():
            if start is not None:
                sentences.append({"id": sid, "start": start, "end": i})
                sid += 1
                start = None
        else:
            if start is None:
                start = i
    if start is not None:
        sentences.append({"id": sid, "start": start, "end": len(text)})
    return sentences


def tokenize(text):
    """对全文断句并分词，返回句子列表，每句含 tokens。"""
    sentences = split_sentences(text)
    gidx = 0
    for sent in sentences:
        tokens = []
        i = sent["start"]
        end = sent["end"]
        while i < end:
            ch = text[i]
            if ch in INNER_PUNCT:
                tokens.append(_tok(ch, "w", i, i + 1, gidx, sent["id"]))
                gidx += 1
                i += 1
                continue
            if ch.isascii() and ch.isalnum():
                j = i
                while j < end and text[j].isascii() and text[j].isalnum():
                    j += 1
                tokens.append(_tok(text[i:j], "m", i, j, gidx, sent["id"]))
                gidx += 1
                i = j
                continue
            matched = None
            for size in range(min(_MAX_LEN, end - i), 0, -1):
                word = text[i:i + size]
                if word in LEXICON:
                    matched = word
                    break
            if matched is not None:
                feat = LEXICON[matched]
                tok = _tok(matched, feat["pos"], i, i + len(matched), gidx, sent["id"])
                for key in ("etype", "gender", "number"):
                    if feat.get(key):
                        tok[key] = feat[key]
                tokens.append(tok)
                gidx += 1
                i += len(matched)
            else:
                tokens.append(_tok(ch, "x", i, i + 1, gidx, sent["id"]))
                gidx += 1
                i += 1
        sent["tokens"] = tokens
        sent["text"] = text[sent["start"]:sent["end"]]
    return sentences


def _tok(form, pos, start, end, gidx, sent_id):
    return {
        "form": form, "pos": pos, "start": start, "end": end,
        "gidx": gidx, "sent": sent_id,
    }
