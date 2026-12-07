"""需求描述文本解析。

输出：

* 归一到规范词的需求主题集合（含每个主题命中的原始表面词证据）
* 服务对象类别集合
* 解析后的适用地区与硬约束条件对象
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import BENEFICIARY_CATEGORIES, THEME_ALIASES
from .region import parse_region

# 形如 “河北省/石家庄市/正定县” 的层级地区表述，市、县两级可缺省
REGION_PATTERN = re.compile(
    r"([\u4e00-\u9fa5]{2,12}省)"
    r"(?:\s*[/／]\s*([\u4e00-\u9fa5]{2,8}市))?"
    r"(?:\s*[/／]\s*([\u4e00-\u9fa5]{2,8}[区县]))?"
)


@dataclass(frozen=True)
class HardConstraints:
    """需求侧硬约束：召回资源必须同时满足地区与服务对象约束。"""

    region: tuple[str | None, str | None, str | None]
    max_region_distance: int
    beneficiary_categories: tuple[str, ...]


@dataclass
class ParsedDemand:
    site_id: str
    raw_text: str
    themes: tuple[str, ...]
    theme_evidence: dict[str, list[str]]
    beneficiary_categories: tuple[str, ...]
    region: tuple[str | None, str | None, str | None]
    hard_constraints: HardConstraints = field(init=False)

    def __post_init__(self) -> None:
        self.hard_constraints = HardConstraints(
            region=self.region,
            # 默认值由 pipeline 注入配置时再覆盖；这里给一个宽松兜底
            max_region_distance=2,
            beneficiary_categories=self.beneficiary_categories,
        )

    def with_config(self, max_region_distance: int) -> "ParsedDemand":
        """用覆盖约束配置刷新硬约束对象。"""
        object.__setattr__(
            self,
            "hard_constraints",
            HardConstraints(
                region=self.region,
                max_region_distance=max_region_distance,
                beneficiary_categories=self.beneficiary_categories,
            ),
        )
        return self


def _scan(text: str, mapping: dict[str, str]) -> dict[str, list[str]]:
    """按表面词长度降序扫描，返回 规范值 -> 命中表面词列表。"""
    hits: dict[str, list[str]] = {}
    for surface in sorted(mapping, key=len, reverse=True):
        if surface in text:
            hits.setdefault(mapping[surface], [])
            if surface not in hits[mapping[surface]]:
                hits[mapping[surface]].append(surface)
    return hits


def extract_region(text: str, explicit_region: str | None = None):
    """优先使用结构化地区字段，缺失时从文本中按省/市/县模式回退解析。"""
    if explicit_region:
        return parse_region(explicit_region)
    match = REGION_PATTERN.search(text)
    if not match:
        return (None, None, None)
    # 省份捕获可能带上前文汉字（如“落在河北省”），按常见引导词切分并限制省名长度
    captured = match.group(1)
    for lead in ("落在", "位于", "在", "为", "是"):
        if lead in captured:
            captured = captured.split(lead)[-1]
            break
    province = captured[-8:] if len(captured) > 8 else captured
    return (province, match.group(2), match.group(3))


def parse_demand(
    site_id: str,
    text: str,
    explicit_region: str | None = None,
    max_region_distance: int = 2,
) -> ParsedDemand:
    """解析单条需求描述，输出主题集合与硬约束条件对象。"""
    theme_hits = _scan(text, THEME_ALIASES)
    beneficiary_hits = _scan(text, BENEFICIARY_CATEGORIES)

    themes = tuple(sorted(theme_hits))
    beneficiaries = tuple(sorted(beneficiary_hits))
    region = extract_region(text, explicit_region)

    demand = ParsedDemand(
        site_id=site_id,
        raw_text=text,
        themes=themes,
        theme_evidence={theme: sorted(words) for theme, words in theme_hits.items()},
        beneficiary_categories=beneficiaries,
        region=region,
    )
    return demand.with_config(max_region_distance)
