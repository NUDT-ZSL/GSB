"""切句与中文分词：输出词形、句内起止字符偏移与词性序列，偏移与原文逐字对齐。"""

import jieba
import jieba.posseg as pseg

SENT_ENDS = set("。！？；;！?\n")

_dict_loaded = False


def load_user_dict(lex):
    global _dict_loaded
    if _dict_loaded:
        return
    for word, tag in lex.all_custom_words():
        jieba.add_word(word, tag=tag)
    _dict_loaded = True


def split_sentences(text):
    """按句末标点与分号切句，返回 {text, start, end}（end 为开区间，指向原文偏移）。"""
    sents = []
    start = None
    for i, ch in enumerate(text):
        if start is None:
            if ch.isspace() or ch in SENT_ENDS:
                continue
            start = i
        if ch in SENT_ENDS:
            seg = text[start:i].strip()
            if seg:
                lead = len(text[start:i]) - len(text[start:i].lstrip())
                sents.append({"text": seg, "start": start + lead, "end": start + lead + len(seg)})
            start = None
    if start is not None:
        seg = text[start:].strip()
        if seg:
            lead = len(text[start:]) - len(text[start:].lstrip())
            sents.append({"text": seg, "start": start + lead, "end": start + lead + len(seg)})
    return sents


def tokenize(sent_text, base_offset):
    """对单句分词并标注词性，偏移为相对原文的绝对偏移，保证逐字对齐。"""
    tokens = []
    pos = 0
    for word, flag in pseg.cut(sent_text):
        idx = sent_text.find(word, pos)
        if idx < 0:
            idx = pos
        tokens.append({
            "word": word,
            "flag": flag,
            "start": base_offset + idx,
            "end": base_offset + idx + len(word),
        })
        pos = idx + len(word)
    # 对齐校验：token 文本必须与原文切片一致
    for t in tokens:
        assert sent_text[t["start"] - base_offset:t["end"] - base_offset] == t["word"], \
            f"偏移未对齐: {t}"
    return tokens
