"""切句、中文分词、词性标注与字符偏移对齐（确定性实现，无外部服务）。"""

from __future__ import annotations

from dataclasses import dataclass, field

SENT_DELIMITERS = "。！？!?；;"

POS_MAP = {
    "位于": "REL", "坐落于": "REL", "地处": "REL",
    "毗邻": "REL", "相邻": "REL", "紧邻": "REL",
    "挨着": "REL", "靠着": "REL", "靠近": "REL", "通向": "REL",
    "东侧": "DIR", "东边": "DIR", "东部": "DIR",
    "西侧": "DIR", "西边": "DIR", "西部": "DIR",
    "南侧": "DIR", "南边": "DIR", "南部": "DIR",
    "北侧": "DIR", "北边": "DIR", "北部": "DIR",
    "上方": "DIR", "下方": "DIR",
    "左前方": "DIR", "右前方": "DIR", "左后方": "DIR", "右后方": "DIR",
    "的": "DE", "和": "CONJ", "与": "CONJ", "及": "CONJ",
    "在": "ADP", "于": "ADP",
}

TERRAIN_BUILTIN = [
    "丘陵", "山地", "平原", "高原", "盆地", "河谷地带", "河谷",
    "湖泊", "湖面", "河流", "道路", "桥梁", "村庄", "村落", "城镇",
]

PUNCT = set("，,。.！!？?；;：:、“”‘’\"'（）()【】[]《》<>—…· ")


@dataclass(frozen=True)
class Token:
    """一个词及其句内/原文偏移与词性。"""

    id: int
    form: str
    pos: str
    start: int
    end: int
    doc_start: int
    doc_end: int

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "form": self.form,
            "pos": self.pos,
            "start": self.start,
            "end": self.end,
            "doc_start": self.doc_start,
            "doc_end": self.doc_end,
        }


@dataclass(frozen=True)
class Sentence:
    """切句结果：文本、原文偏移与词序列。"""

    sid: int
    text: str
    doc_start: int
    doc_end: int
    tokens: list[Token] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "sid": self.sid,
            "text": self.text,
            "doc_start": self.doc_start,
            "doc_end": self.doc_end,
            "tokens": [tok.to_dict() for tok in self.tokens],
        }


def split_sentences(text: str) -> list[tuple[str, int, int]]:
    """按句末标点与分号切句，保留分隔符并返回相对原文的逐字偏移。

    换行视作句子边界但不保留进句子文本；空句被跳过。
    """
    sentences: list[tuple[str, int, int]] = []
    buffer: list[str] = []
    start = 0
    for idx, char in enumerate(text):
        if char == "\n":
            if buffer:
                sentences.append(("".join(buffer), start, idx))
                buffer = []
            start = idx + 1
        elif char in SENT_DELIMITERS:
            buffer.append(char)
            end = idx + 1
            sentences.append(("".join(buffer), start, end))
            buffer = []
            start = end
        else:
            if not buffer:
                start = idx
            buffer.append(char)
    if buffer:
        sentences.append(("".join(buffer), start, len(text)))
    return [(s, b, e) for s, b, e in sentences if s.strip()]


def _build_lexicon(extra_terms: list[str]) -> list[str]:
    terms = set(TERRAIN_BUILTIN)
    terms.update(POS_MAP.keys())
    terms.update(t for t in extra_terms if t)
    # 长词优先，保证正向最大匹配的稳定性
    return sorted(terms, key=lambda item: (-len(item), item))


def tokenize(text: str, doc_offset: int, extra_terms: list[str] | None = None) -> list[Token]:
    """正向最大匹配分词；未登录字逐字切分，偏移与原文逐字对齐。"""
    lexicon = _build_lexicon(extra_terms or [])
    tokens: list[Token] = []
    length = len(text)
    index = 0
    token_id = 1
    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in PUNCT:
            tokens.append(
                Token(token_id, char, "PUNCT", index, index + 1,
                      doc_offset + index, doc_offset + index + 1)
            )
            token_id += 1
            index += 1
            continue
        matched = None
        for word in lexicon:
            if text.startswith(word, index):
                matched = word
                break
        if matched is None:
            matched = char
        pos = POS_MAP.get(matched, "TER" if matched in TERRAIN_BUILTIN or
                          (extra_terms and matched in extra_terms) else "NOUN")
        end = index + len(matched)
        tokens.append(
            Token(token_id, matched, pos, index, end,
                  doc_offset + index, doc_offset + end)
        )
        token_id += 1
        index = end
    return tokens


def preprocess(text: str, extra_terms: list[str] | None = None) -> list[Sentence]:
    """切句并对每句分词、词性标注，返回带逐字偏移的句子列表。"""
    result: list[Sentence] = []
    for sid, (sent_text, doc_start, doc_end) in enumerate(split_sentences(text), start=1):
        tokens = tokenize(sent_text, doc_start, extra_terms)
        result.append(Sentence(sid, sent_text, doc_start, doc_end, tokens))
    return result
