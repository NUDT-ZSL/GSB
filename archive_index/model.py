"""档案目录领域模型与密级规则。

密级采用五级有序体系，目录文件中允许中文标签或英文键（大小写不敏感）：

    public 公开 < internal 内部 < secret 秘密 < confidential 机密 < top_secret 绝密

审核员默认只放行 ``public``（可对公众开放）；查询可显式给出允许的密级集合。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

#: 开放年份合法边界（超出即 year_out_of_range 无效条目）。
YEAR_MIN = 1900
YEAR_MAX = 2100

#: 目录文件格式标识。
CATALOG_FORMAT = "archive-catalog/1"

#: 密级规范键，按保密程度从低到高。
SECURITY_ORDER: tuple[str, ...] = (
    "public",
    "internal",
    "secret",
    "confidential",
    "top_secret",
)

#: 密级规范键 -> 目录中使用的中文标签。
SECURITY_LABELS_ZH: dict[str, str] = {
    "public": "公开",
    "internal": "内部",
    "secret": "秘密",
    "confidential": "机密",
    "top_secret": "绝密",
}

#: 中文标签 / 英文别名 -> 规范键。
SECURITY_ALIASES: dict[str, str] = {
    "public": "public",
    "open": "public",
    "unclassified": "public",
    "公开": "public",
    "可公开": "public",
    "internal": "internal",
    "inside": "internal",
    "内部": "internal",
    "秘密": "secret",
    "secret": "secret",
    "机密": "confidential",
    "confidential": "confidential",
    "绝密": "top_secret",
    "topsecret": "top_secret",
    "top-secret": "top_secret",
    "top_secret": "top_secret",
}

SECURITY_RANK: dict[str, int] = {level: idx for idx, level in enumerate(SECURITY_ORDER)}


def normalize_security(value: str) -> str:
    """把目录 / 查询中的密级写法归一为规范键；无法识别时抛出 ValueError。"""
    if value is None:
        raise ValueError("密级为空")
    key = str(value).strip().lower().replace(" ", "")
    canonical = SECURITY_ALIASES.get(key) or SECURITY_ALIASES.get(str(value).strip())
    if canonical is None:
        raise ValueError(f"未知密级: {value!r}")
    return canonical


def normalize_levels(values: Iterable[str] | None) -> tuple[str, ...]:
    """归一化查询允许的密级集合，按保密等级升序、去重。"""
    if not values:
        return ("public",)
    seen: dict[str, None] = {}
    for raw in values:
        key = normalize_security(raw)
        seen[key] = None
    return tuple(sorted(seen, key=lambda level: SECURITY_RANK[level]))


def security_label(level: str) -> str:
    return SECURITY_LABELS_ZH.get(level, level)


@dataclass(frozen=True)
class Record:
    """一条合法档案记录（已通过字段校验与重复一致性裁决）。"""

    archive_id: int
    archive_no: str
    terms: tuple[str, ...]
    open_year: int
    security: str
    line_no: int

    def term_set(self) -> frozenset[str]:
        return frozenset(self.terms)


@dataclass
class InvalidEntry:
    """一条被标记为无效、不进入倒排列表的目录行。"""

    line_no: int
    raw_line: str
    archive_no: str | None
    terms: tuple[str, ...]
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "line_no": self.line_no,
            "archive_no": self.archive_no,
            "terms": list(self.terms),
            "reasons": self.reasons,
            "raw_line": self.raw_line,
        }


@dataclass
class TermStat:
    """单个主题词的归集统计（要求 1 的输出项）。"""

    term: str
    term_frequency: int
    list_length: int
    invalid_refs: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "term": self.term,
            "term_frequency": self.term_frequency,
            "list_length": self.list_length,
            "invalid_refs": dict(sorted(self.invalid_refs.items())),
        }


@dataclass
class Catalog:
    """解析后的档案目录：合法记录、无效条目与主题词倒排序列。"""

    path: str | None
    records: dict[int, Record]
    valid_records: list[Record]
    invalid: list[InvalidEntry]
    postings: dict[str, list[int]]
    term_stats: dict[str, TermStat]
    invalid_reason_counts: dict[str, int]
    invalid_term_refs: dict[str, dict[str, int]]
    duplicate_replicas: int = 0
    header: dict[str, str] = field(default_factory=dict)
    sha256: str | None = None

    @property
    def term_names(self) -> list[str]:
        return sorted(self.postings)

    def year_doc_envelope(self, year_from: int | None, year_to: int | None) -> tuple[int, int] | None:
        """把开放年份窗口保守映射为档案号数值包络 [min_id, max_id]。

        这是“年份窗口 -> 跳跃文档号窗口”的桥接：包络是所有年份落在窗口内
        的合法记录档案号的最小/最大值，因此用它做块跳跃不会漏掉任何候选块
        （可能多取边界块，之后再按年份精确过滤）。窗口内无记录时返回 None。
        """
        lo: int | None = None
        hi: int | None = None
        for record in self.valid_records:
            if year_from is not None and record.open_year < year_from:
                continue
            if year_to is not None and record.open_year > year_to:
                continue
            archive_id = record.archive_id
            lo = archive_id if lo is None else min(lo, archive_id)
            hi = archive_id if hi is None else max(hi, archive_id)
        if lo is None or hi is None:
            return None
        return lo, hi
