"""核心数据模型（dataclass，全部可 JSON 序列化）。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Token:
    """单个词形：表面形式、规范术语名（未登录为 None）、词性标签。"""

    surface: str
    term: str | None
    is_oov: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Anchor:
    """引用锚点：表面缩写归一到规范条项编号。

    ``target_item`` 为解析出的规范条项编号（整数或 None）；
    ``resolved_sentence`` 为最终解析到的先行语句号（未解析为 None）。
    """

    anchor_id: str
    surface: str
    kind: str               # prev_item/self_item/demonstrative_item ...
    item_hint: int | None   # 缩写中显式携带的项次，如“本条第二项”->2
    target_item: int | None
    resolved_sentence: str | None
    reliable: bool          # 同条项窗口内解析为 True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Sentence:
    """归一后的句子表示。"""

    sent_id: str
    item_no: int | None             # 所属条项编号，缺失为 None 并打标
    text: str                       # 剥除修订标记后的干净文本
    raw_text: str
    tokens: list[Token]
    anchors: list[Anchor]
    terms: list[str]                # 命中的规范术语名（去重保序）
    missing_item: bool
    oov_terms: list[str]
    revision_mark: str | None
    original_index: int

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass
class Clue:
    """衔接线索：方向统一为“先行/前提句 source -> 后继句 target”。"""

    clue_id: str
    clue_type: str                  # anaphora/connective/shared_term
    source: str                     # 先行语句号
    target: str                     # 后继语句号
    evidence: str                   # 可打印证据片段
    detail: dict[str, Any] = field(default_factory=dict)
    reliability: float = 1.0
    weight: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Edge:
    """候选衔接图上的加权有向边 source -> target。"""

    source: str
    target: str
    weight: float
    clue_ids: list[str]
    cross_item: bool
    weak: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewItem:
    """人工复核清单项。"""

    sent_id: str
    kind: str                       # ambiguity / anchor_conflict / anchor_monopoly
    severity: str                   # hard / soft
    candidates: list[str]
    reason: str
    suggested_action: str
    downgraded: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
