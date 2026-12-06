"""Terminology table and step-truth templates for the synthetic craft domains.

Everything here is self-contained synthetic data; no real process corpus is
read.  Each domain owns:

* a set of term entries (canonical surface, synonym aliases, misuse surfaces);
* ordered step templates whose truth sentence embeds the canonical term and
  whose ``keyword`` is a non-term paraphrase used for step-order detection;
* a list of tools and an "extra step" phrase that is not part of any truth.

Misuse surfaces that are legal canonical/alias surfaces in another domain are
resolved by the process's own domain, never cross-applied.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TermEntry:
    term_id: str
    domain: str
    canonical: str
    aliases: tuple[str, ...]
    misuses: tuple[tuple[str, str], ...]  # (wrong surface, canonical surface)


@dataclass(frozen=True)
class StepTemplate:
    seq: int
    term_id: str
    keyword: str  # non-term phrase identifying the step regardless of wording
    tool: str


@dataclass(frozen=True)
class DomainSpec:
    domain: str
    domain_label: str
    terms: tuple[TermEntry, ...]
    steps: tuple[StepTemplate, ...]
    extra_step_phrase: str

    def term_index(self) -> dict[str, TermEntry]:
        return {entry.term_id: entry for entry in self.terms}


def _term(
    term_id: str,
    domain: str,
    canonical: str,
    aliases: tuple[str, ...],
    misuses: tuple[tuple[str, str], ...],
) -> TermEntry:
    return TermEntry(term_id, domain, canonical, aliases, misuses)


CERAMIC = DomainSpec(
    domain="ceramic",
    domain_label="陶瓷",
    terms=(
        _term("T_CER_1", "ceramic", "焖火", ("退火",), (("熄火", "焖火"),)),
        _term("T_CER_2", "ceramic", "施釉", ("上釉",), (("上漆", "施釉"),)),
        _term("T_CER_3", "ceramic", "晾釉", ("釉面晾干",), (("自然晾干", "晾釉"),)),
        _term("T_CER_4", "ceramic", "素烧", ("素瓷烧制",), (("炙烤", "素烧"),)),
        _term("T_CER_5", "ceramic", "釉烧", ("釉瓷烧制",), (("熏蒸", "釉烧"),)),
        _term(
            "T_CER_6",
            "ceramic",
            "出窑",
            ("开窑",),
            (("出料", "出窑"),),
        ),
    ),
    steps=(
        StepTemplate(1, "T_CER_1", "升温处理胎体", "窑炉"),
        StepTemplate(2, "T_CER_2", "施加釉层", "釉桶"),
        StepTemplate(3, "T_CER_3", "静置干燥", "晾架"),
        StepTemplate(4, "T_CER_4", "低温烧坯", "低温窑炉"),
        StepTemplate(5, "T_CER_5", "高温成瓷", "高温窑炉"),
        StepTemplate(6, "T_CER_6", "取出成品", "取件钳"),
    ),
    extra_step_phrase="拉坯成型",
)


METAL = DomainSpec(
    domain="metal",
    domain_label="金属",
    terms=(
        _term("T_MET_1", "metal", "退火", ("回火",), (("焖火", "退火"),)),
        _term("T_MET_2", "metal", "淬火", ("沾火",), (("浸水", "淬火"),)),
        _term("T_MET_3", "metal", "打磨", ("研磨",), (("擦磨", "打磨"),)),
        _term("T_MET_4", "metal", "抛光", ("磨光",), (("擦亮", "抛光"),)),
        _term("T_MET_5", "metal", "出料", ("取件",), (("取出", "出料"),)),
    ),
    steps=(
        StepTemplate(1, "T_MET_1", "升温软化金属", "热处理炉"),
        StepTemplate(2, "T_MET_2", "快速冷却强化", "冷却槽"),
        StepTemplate(3, "T_MET_3", "磨除表面毛刺", "砂带机"),
        StepTemplate(4, "T_MET_4", "提升表面光亮度", "光整轮"),
        StepTemplate(5, "T_MET_5", "卸下加工件", "卸料台"),
    ),
    extra_step_phrase="锻造成型",
)


LACQUER = DomainSpec(
    domain="lacquer",
    domain_label="漆艺",
    terms=(
        _term("T_LAC_1", "lacquer", "裱布", ("糊布",), (("粘贴", "裱布"),)),
        _term("T_LAC_2", "lacquer", "刮灰", ("批灰",), (("抹灰", "刮灰"),)),
        _term("T_LAC_3", "lacquer", "上漆", ("髹漆",), (("喷漆", "上漆"),)),
        _term("T_LAC_4", "lacquer", "晾干", ("阴干",), (("吹干", "晾干"),)),
        _term("T_LAC_5", "lacquer", "打磨", ("磨平",), (("擦磨", "打磨"),)),
        _term("T_LAC_6", "lacquer", "推光", ("揩光",), (("擦亮", "推光"),)),
    ),
    steps=(
        StepTemplate(1, "T_LAC_1", "覆上增强布层", "承布台"),
        StepTemplate(2, "T_LAC_2", "填平基层缝隙", "填缝刀"),
        StepTemplate(3, "T_LAC_3", "涂刷漆料", "漆刷"),
        StepTemplate(4, "T_LAC_4", "通风干燥", "荫房"),
        StepTemplate(5, "T_LAC_5", "磨顺漆层表面", "磨石"),
        StepTemplate(6, "T_LAC_6", "柔化漆面光泽", "细绒棉"),
    ),
    extra_step_phrase="戗金刻画",
)


WOOD = DomainSpec(
    domain="wood",
    domain_label="木作",
    terms=(
        _term("T_WD_1", "wood", "配料", ("选料",), (("截断", "配料"),)),
        _term("T_WD_2", "wood", "开料", ("下料",), (("裁切", "开料"),)),
        _term("T_WD_3", "wood", "刨平", ("刮平",), (("推平", "刨平"),)),
        _term("T_WD_4", "wood", "打磨", ("砂磨",), (("擦磨", "打磨"),)),
        _term("T_WD_5", "wood", "抛光", ("上光",), (("擦亮", "抛光"),)),
        _term("T_WD_6", "wood", "组装", ("拼装",), (("焊接", "组装"),)),
        _term("T_WD_7", "wood", "上蜡", ("烫蜡",), (("打蜡", "上蜡"),)),
    ),
    steps=(
        StepTemplate(1, "T_WD_1", "挑选木料", "备料台"),
        StepTemplate(2, "T_WD_2", "切割成规格料", "台锯"),
        StepTemplate(3, "T_WD_3", "刨削找平表面", "刨子"),
        StepTemplate(4, "T_WD_4", "顺纹砂光", "砂纸"),
        StepTemplate(5, "T_WD_5", "抛出光泽", "光饰机"),
        StepTemplate(6, "T_WD_6", "拼接构件", "装配台"),
        StepTemplate(7, "T_WD_7", "表面涂蜡养护", "蜡刷"),
    ),
    extra_step_phrase="榫卯拼接",
)


DOMAINS: dict[str, DomainSpec] = {
    spec.domain: spec
    for spec in (CERAMIC, METAL, LACQUER, WOOD)
}


@dataclass
class Lexicon:
    """Domain-scanned lookup tables used by the term evidence builder."""

    domain: str
    canonical: dict[str, str] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    misuses: dict[str, tuple[str, str]] = field(default_factory=dict)

    def surfaces(self) -> dict[str, tuple[str, str]]:
        surfaces: dict[str, tuple[str, str]] = {}
        for surface, term_id in self.canonical.items():
            surfaces[surface] = ("canonical", term_id)
        for surface, term_id in self.aliases.items():
            surfaces[surface] = ("alias", term_id)
        for surface, pair in self.misuses.items():
            surfaces[surface] = ("misuse", pair[0])
        return surfaces


def build_lexicon(domain: str) -> Lexicon:
    spec = DOMAINS[domain]
    lexicon = Lexicon(domain=domain)
    for entry in spec.terms:
        lexicon.canonical[entry.canonical] = entry.term_id
        for alias in entry.aliases:
            lexicon.aliases[alias] = entry.term_id
        for wrong, right in entry.misuses:
            lexicon.misuses[wrong] = (entry.term_id, right)
    surfaces = (
        list(lexicon.canonical) + list(lexicon.aliases) + list(lexicon.misuses)
    )
    if len(surfaces) != len(set(surfaces)):
        raise ValueError(f"{domain} 术语表面存在域内冲突：{surfaces}")
    return lexicon


def cross_domain_legality() -> dict[str, list[dict[str, str]]]:
    """For every misuse surface, record domains where the surface is legal."""
    legality: dict[str, list[dict[str, str]]] = {}
    for spec in DOMAINS.values():
        lexicon = build_lexicon(spec.domain)
        for wrong in lexicon.misuses:
            legal: list[dict[str, str]] = []
            for other in DOMAINS.values():
                if other.domain == spec.domain:
                    continue
                other_lexicon = build_lexicon(other.domain)
                if wrong in other_lexicon.canonical:
                    legal.append(
                        {
                            "domain": other.domain,
                            "domain_label": other.domain_label,
                            "status": "canonical",
                            "term_id": other_lexicon.canonical[wrong],
                        }
                    )
                elif wrong in other_lexicon.aliases:
                    legal.append(
                        {
                            "domain": other.domain,
                            "domain_label": other.domain_label,
                            "status": "alias",
                            "term_id": other_lexicon.aliases[wrong],
                        }
                    )
            legality.setdefault(wrong, legal)
    return legality


def domain_consistency_rule(domain: str) -> dict:
    """Explicit rule record: same candidate always judged within one domain."""
    spec = DOMAINS[domain]
    lexicon = build_lexicon(domain)
    rule: dict[str, dict] = {}
    for wrong, (term_id, right) in lexicon.misuses.items():
        legal = cross_domain_legality().get(wrong, [])
        rule[wrong] = {
            "domain": domain,
            "domain_label": spec.domain_label,
            "judged_as": "misuse",
            "misuse_pair": {"wrong": wrong, "expected": right, "term_id": term_id},
            "legal_in_other_domains": legal,
            "cross_domain_policy": (
                "仅按本工序工艺域判定；其他域的合法身份不在本域套用"
            ),
        }
    return {
        "domain": domain,
        "domain_label": spec.domain_label,
        "consistency_policy": (
            "同一候选文本在不同工艺域下复用同一套域内术语表与步骤真值，"
            "判定规则不随适配器或调用批次变化"
        ),
        "misuse_rules": rule,
    }
