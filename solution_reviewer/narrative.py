# 叙述区处理：按句切分、词典最长匹配分词、规则词性标注与依存句法分析。
# 依存分析为确定性规则法：句中首个动词为根，主语/状语前置依附，
# 宾语与结果公式后置依附，"由步骤k"类引用依附为 ref 关系。
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .segmentation import Segmentation

VERB_LEXICON = [
    "系数化为", "同除以", "两边除以", "同乘以", "两边乘以",
    "移项", "移到", "合并", "化简", "整理", "配方", "代入",
    "解得", "已知", "由题意", "所以", "综上", "因此", "故", "设", "得", "将",
]
NOUN_LEXICON = [
    "同类项", "常数项", "一次项", "方程", "两边", "系数", "等式",
    "解", "根", "项", "式", "未知数", "完全平方",
]
FUNCTION_WORDS = ["由", "把", "对", "得", "到", "为", "的", "和", "与", "即", "再", "先", "然后"]

STEP_MARKER_RE = re.compile(r"步骤\s*(\d+)")
STEP_REF_RE = re.compile(r"步骤\s*(\d+)")


@dataclass
class Word:
    form: str
    pos: str
    head: int  # 头词在句内位置（1 基），0 表示根
    deprel: str
    start: int  # 原文偏移
    end: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "form": self.form, "pos": self.pos, "head": self.head,
            "deprel": self.deprel, "start": self.start, "end": self.end,
        }


@dataclass
class FormulaPlaceholder:
    ref: str
    start: int
    end: int


@dataclass
class Sentence:
    index: int
    words: list[Word]
    formulas: list[FormulaPlaceholder]
    start: int
    end: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "words": [w.to_dict() for w in self.words],
            "formulas": [{"ref": f.ref, "start": f.start, "end": f.end} for f in self.formulas],
        }


def _lexicon_tokenize(text: str, offset: int) -> list[tuple[str, str, int, int]]:
    # 返回 (词形, 词性, 起, 止)
    out: list[tuple[str, str, int, int]] = []
    i = 0
    lexicon = sorted(VERB_LEXICON + NOUN_LEXICON + FUNCTION_WORDS, key=len, reverse=True)
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        m = STEP_MARKER_RE.match(text, i)
        if m:
            out.append((m.group(0), "MARKER", offset + i, offset + m.end()))
            i = m.end()
            continue
        if ch in "，。；：、！？（）()":
            out.append((ch, "PUNCT", offset + i, offset + i + 1))
            i += 1
            continue
        if ch.isdigit():
            j = i
            while j < len(text) and text[j].isdigit():
                j += 1
            out.append((text[i:j], "NUM", offset + i, offset + j))
            i = j
            continue
        matched = None
        for word in lexicon:
            if text.startswith(word, i):
                matched = word
                break
        if matched:
            if matched in VERB_LEXICON:
                pos = "VERB"
            elif matched in NOUN_LEXICON:
                pos = "NOUN"
            else:
                pos = "ADP"
            out.append((matched, pos, offset + i, offset + i + len(matched)))
            i += len(matched)
            continue
        if "一" <= ch <= "鿿":
            out.append((ch, "X", offset + i, offset + i + 1))
        else:
            out.append((ch, "SYM", offset + i, offset + i + 1))
        i += 1
    return out


def _dependency_parse(words: list[Word]) -> None:
    # 规则依存：首个 VERB 为根；之前的名词/标记依附为 nsubj/mark；
    # 之后的名词为 dobj，"由/把/对" 为 case:ref。
    root_idx = next((i for i, w in enumerate(words) if w.pos == "VERB"), None)
    if root_idx is None:
        for i, w in enumerate(words):
            if i == 0:
                w.head = 0
                w.deprel = "root"
            else:
                w.head = i
                w.deprel = "dep"
        return
    root_no = root_idx + 1
    seen_marker = False
    for i, w in enumerate(words):
        if i == root_idx:
            w.head = 0
            w.deprel = "root"
        elif w.pos == "PUNCT":
            w.head = root_no
            w.deprel = "punct"
        elif w.pos == "MARKER":
            w.head = root_no
            w.deprel = "mark:ref" if seen_marker else "mark:step"
            seen_marker = True
        elif w.pos == "ADP" and w.form in ("由", "把", "对"):
            w.head = root_no
            w.deprel = "case:ref"
        elif i < root_idx:
            w.head = root_no
            w.deprel = "nsubj" if w.pos == "NOUN" else "advmod"
        elif w.pos == "NOUN":
            w.head = root_no
            w.deprel = "dobj"
        elif w.pos == "NUM":
            w.head = root_no
            w.deprel = "nummod"
        else:
            w.head = root_no
            w.deprel = "dep"


def analyze_narrative(seg: Segmentation) -> list[Sentence]:
    # 在区域序列上重建句流：公式区作为占位符嵌入句子
    sentences: list[Sentence] = []
    cur_words: list[Word] = []
    cur_formulas: list[FormulaPlaceholder] = []
    cur_start: int | None = None
    cur_end: int = 0
    buf: list[str] = []
    nbuf: list[str] = []  # 仅叙述文本（公式占位不参与分词）
    nbase: int = 0  # nbuf 首字符的原文偏移

    def flush() -> None:
        nonlocal cur_start, cur_end
        if cur_start is None:
            return
        text = "".join(buf)
        if not text.strip() and not cur_formulas:
            cur_start = None
            buf.clear()
            cur_words.clear()
            cur_formulas.clear()
            return
        sentences.append(Sentence(
            len(sentences) + 1, list(cur_words), list(cur_formulas),
            cur_start, cur_end, text,
        ))
        cur_start = None
        buf.clear()
        cur_words.clear()
        cur_formulas.clear()

    def tokenize_pending() -> None:
        if not nbuf:
            return
        raw = "".join(nbuf)
        for form, pos, ws, we in _lexicon_tokenize(raw, nbase):
            cur_words.append(Word(form, pos, 0, "dep", ws, we))
        nbuf.clear()

    def feed_narrative(text: str, start: int) -> None:
        nonlocal cur_start, cur_end, nbase
        i = 0
        while i < len(text):
            ch = text[i]
            if cur_start is None and not ch.isspace():
                cur_start = start + i
            if not nbuf:
                nbase = start + i
            nbuf.append(ch)
            buf.append(ch)
            cur_end = start + i + 1
            if ch in "。；！？\n":
                tokenize_pending()
                flush()
            i += 1

    for region in seg.regions:
        if region.kind == "formula":
            if cur_start is None:
                cur_start = region.start
            cur_formulas.append(FormulaPlaceholder(region.ref, region.start, region.end))
            buf.append(f"${region.text}$")
            cur_end = region.end
        else:
            feed_narrative(region.text, region.start)
    if cur_start is not None:
        tokenize_pending()
        flush()
    for sent in sentences:
        _dependency_parse(sent.words)
    return sentences
