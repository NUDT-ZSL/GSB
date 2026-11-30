from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .config import DataBundle
from .models import EntityMention, TextRecord
from .util import stable_id


@dataclass
class _Candidate:
    entity: EntityMention
    priority: int


_COMMUNITY_SECTIONS = (
    ("communities", "小区"),
    ("metro_stations", "地铁站点"),
    ("metro_lines", "地铁线路"),
    ("schools", "学区学校"),
)

_UNKNOWN_COMMUNITY_RE = re.compile(
    r"(?<![\u4e00-\u9fffA-Za-z0-9])"
    r"([\u4e00-\u9fffA-Za-z0-9]{2,16}"
    r"(?:花园|名苑|小区|家园|新村|公寓|公馆|华府|广场|山庄|雅苑|湾|苑|府|庭|城|里|国际|海岸))"
    r"(?=(?:[一二两三四五六七八九十0-9]+(?:居|室)|[，,。；;\s]|$))"
)

_UNKNOWN_COMMUNITY_CLAUSE_RE = re.compile(
    r"(?:^|(?<=[，,。；;：:\n]))"
    r"([\u4e00-\u9fffA-Za-z0-9]{2,14})"
    r"(?=(?:[一二两三四五六七八九十0-9]+(?:居|室)|[0-9]+(?:\.[0-9]+)?\s*平))"
)

_RANGE_PRICE_RE = re.compile(
    r"(?<!\d)(?P<low>\d+(?:\.\d+)?)\s*(?P<low_unit>万元|万|元)?"
    r"\s*(?:-|~|～|至|到)\s*"
    r"(?P<high>\d+(?:\.\d+)?)\s*(?P<high_unit>万元|万|元)"
    r"(?P<per>\s*/\s*(?:平方米|平米|平|㎡))?"
)

_POINT_PRICE_RE = re.compile(
    r"(?<!\d)(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>万元|万|元)"
    r"(?P<per>\s*/\s*(?:平方米|平米|平|㎡))?"
)

_LAYOUT_PATTERNS = (
    re.compile(r"(?<![\dA-Za-z])[0-9]+室[0-9]+厅"),
    re.compile(r"(?<![\dA-Za-z])[一二两三四五六七八九十0-9]+室[一二两三四五六七八九十0-9]+厅"),
    re.compile(r"(?<![\dA-Za-z])[一二两三四五六七八九十0-9]+居室?"),
    re.compile(r"(?<![\dA-Za-z])[一二两三四五六七八九十0-9]+室"),
)

_TOTAL_LABELS = ("总价", "挂牌价", "成交价", "报价", "售价")
_UNIT_LABELS = ("单价",)


def _decimal_json(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _decimal_id(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.replace(".", "P")


def _amount_in_yuan(amount: str, unit: str | None) -> Decimal:
    value = Decimal(amount)
    if unit in {"万", "万元"}:
        return value * Decimal("10000")
    return value


class EntityExtractor:
    def __init__(self, bundle: DataBundle) -> None:
        self.bundle = bundle
        self._suffixes = sorted(
            {
                str(item)
                for item in bundle.config.get("normalization", {}).get(
                    "community_modifier_suffixes", []
                )
                if str(item)
            },
            key=lambda item: (-len(item), item),
        )
        suffix_alternation = "|".join(re.escape(item) for item in self._suffixes)
        self._suffix_re = re.compile(
            rf"\s*(?:(?:\(|（)\s*(?:{suffix_alternation})\s*(?:\)|）)"
            rf"|(?:小区\s*)?(?:{suffix_alternation}))"
        )
        self._dictionary_entries = self._build_dictionary_entries()

    def _build_dictionary_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for section, label in _COMMUNITY_SECTIONS:
            for raw in self.bundle.dictionary.get(section, []):
                canonical_id = str(raw["canonical_id"])
                canonical_name = str(raw["canonical_name"])
                aliases = {
                    canonical_name,
                    *[str(alias) for alias in raw.get("aliases", [])],
                }
                entries.append(
                    {
                        "section": section,
                        "type": label,
                        "canonical_id": canonical_id,
                        "canonical_name": canonical_name,
                        "aliases": sorted(aliases, key=lambda item: (-len(item), item)),
                        "raw": raw,
                    }
                )
        return entries

    def extract_all(self) -> list[EntityMention]:
        mentions: list[EntityMention] = []
        for text_record in self.bundle.texts:
            mentions.extend(self.extract(text_record))
        mentions.sort(key=lambda item: (item.text_id, item.start, item.end, item.type, item.entity_id))
        return mentions

    def extract(self, text_record: TextRecord) -> list[EntityMention]:
        text_id = text_record.text_id
        text = text_record.text
        candidates: list[_Candidate] = []
        candidates.extend(self._dictionary_candidates(text_id, text))
        candidates.extend(self._community_suffix_candidates(text_id, text))
        candidates.extend(self._unknown_community_candidates(text_id, text))
        candidates.extend(self._price_candidates(text_id, text))
        candidates.extend(self._layout_candidates(text_id, text))

        deduped: dict[tuple[int, int, str, str], _Candidate] = {}
        for candidate in candidates:
            entity = candidate.entity
            key = (entity.start, entity.end, entity.type, entity.entity_id)
            current = deduped.get(key)
            if current is None or candidate.priority > current.priority:
                deduped[key] = candidate

        ordered = sorted(
            deduped.values(),
            key=lambda item: (
                -(item.entity.end - item.entity.start),
                -item.priority,
                item.entity.start,
                item.entity.type,
                item.entity.entity_id,
            ),
        )
        accepted: list[_Candidate] = []
        for candidate in ordered:
            entity = candidate.entity
            if any(
                entity.start < existing.entity.end
                and existing.entity.start < entity.end
                for existing in accepted
            ):
                continue
            accepted.append(candidate)

        accepted.sort(
            key=lambda item: (
                item.entity.start,
                item.entity.end,
                item.entity.type,
                item.entity.entity_id,
            )
        )
        return [item.entity for item in accepted]

    def _dictionary_candidates(self, text_id: str, text: str) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        for entry in self._dictionary_entries:
            for alias in entry["aliases"]:
                if not alias:
                    continue
                for match in re.finditer(re.escape(alias), text):
                    start, end = match.span()
                    surface = text[start:end]
                    is_canonical = surface == entry["canonical_name"]
                    method = "dictionary_canonical" if is_canonical else "dictionary_alias"
                    score = 1.0 if is_canonical else 0.96
                    normalization = None
                    if entry["type"] == "小区":
                        normalization = {
                            "canonical_id": entry["canonical_id"],
                            "canonical_name": entry["canonical_name"],
                            "resolved": True,
                            "method": method,
                            "matched_base": surface,
                            "modifier_suffix": None,
                            "basis": [
                                f"词典规范名：{entry['canonical_name']}",
                                f"命中{'规范名' if is_canonical else '别名'}：{surface}",
                            ],
                        }
                    candidates.append(
                        _Candidate(
                            EntityMention(
                                text_id=text_id,
                                start=start,
                                end=end,
                                type=entry["type"],
                                text=surface,
                                entity_id=entry["canonical_id"],
                                canonical_name=entry["canonical_name"],
                                lexicon_score=score,
                                match_method=method,
                                status="resolved",
                                normalization=normalization,
                                metadata=(
                                    {"dictionary_section": entry["section"]}
                                    if entry["type"] == "地铁线路"
                                    else {}
                                ),
                            ),
                            priority=30 if is_canonical else 29,
                        )
                    )
        return candidates

    def _community_suffix_candidates(self, text_id: str, text: str) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        community_entries = [
            entry for entry in self._dictionary_entries if entry["type"] == "小区"
        ]
        for entry in community_entries:
            for base in entry["aliases"]:
                for match in re.finditer(re.escape(base), text):
                    suffix_match = self._suffix_re.match(text, match.end())
                    if suffix_match is None:
                        continue
                    start = match.start()
                    end = suffix_match.end()
                    surface = text[start:end]
                    suffix_start = match.end()
                    while suffix_start < end and text[suffix_start].isspace():
                        suffix_start += 1
                    raw_suffix = text[suffix_start:end]
                    suffix = raw_suffix.strip("()（） ")
                    if suffix.startswith("小区"):
                        suffix = suffix[2:].strip("()（） ")
                    if not suffix:
                        continue
                    candidates.append(
                        _Candidate(
                            EntityMention(
                                text_id=text_id,
                                start=start,
                                end=end,
                                type="小区",
                                text=surface,
                                entity_id=entry["canonical_id"],
                                canonical_name=entry["canonical_name"],
                                lexicon_score=0.9,
                                match_method="modifier_suffix",
                                status="resolved",
                                normalization={
                                    "canonical_id": entry["canonical_id"],
                                    "canonical_name": entry["canonical_name"],
                                    "resolved": True,
                                    "method": "modifier_suffix",
                                    "matched_base": base,
                                    "modifier_suffix": suffix,
                                    "basis": [
                                        f"基础名命中词典：{base}",
                                        f"识别分期/分区修饰后缀：{suffix}",
                                        "按题目规则归并到基础小区；原始片段完整保留",
                                    ],
                                },
                            ),
                            priority=25,
                        )
                    )
        return candidates

    def _unknown_community_candidates(
        self, text_id: str, text: str
    ) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        matches = list(_UNKNOWN_COMMUNITY_RE.finditer(text))
        matches.extend(_UNKNOWN_COMMUNITY_CLAUSE_RE.finditer(text))
        known_community_surfaces = sorted(
            {
                alias
                for entry in self._dictionary_entries
                if entry["type"] == "小区"
                for alias in entry["aliases"]
            },
            key=lambda item: (-len(item), item),
        )
        seen_spans: set[tuple[int, int]] = set()
        for match in matches:
            if match.span() in seen_spans:
                continue
            seen_spans.add(match.span())
            surface = match.group(0)
            if any(alias in surface for alias in known_community_surfaces):
                continue
            normalized_name = re.sub(r"\s+", "", surface)
            candidates.append(
                _Candidate(
                    EntityMention(
                        text_id=text_id,
                        start=match.start(),
                        end=match.end(),
                        type="小区",
                        text=surface,
                        entity_id=stable_id("UNK_CMT_", normalized_name, 12),
                        canonical_name=surface,
                        lexicon_score=0.35,
                        match_method="unmapped_community_name",
                        status="pending_review",
                        normalization={
                            "canonical_id": stable_id(
                                "UNK_CMT_", normalized_name, 12
                            ),
                            "canonical_name": surface,
                            "resolved": False,
                            "method": "unmapped_community_name",
                            "matched_base": surface,
                            "modifier_suffix": None,
                            "basis": [
                                "实体词典未覆盖该小区名",
                                "保留独立标识并标记待核对，不自动归并到已有小区",
                            ],
                        },
                    ),
                    priority=10,
                )
            )
        return candidates

    def _price_candidates(self, text_id: str, text: str) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        occupied: list[tuple[int, int]] = []

        for match in _RANGE_PRICE_RE.finditer(text):
            low_unit = match.group("low_unit")
            high_unit = match.group("high_unit")
            low = _amount_in_yuan(match.group("low"), low_unit or high_unit)
            high = _amount_in_yuan(match.group("high"), high_unit)
            if low > high:
                low, high = high, low
            has_per = bool(match.group("per"))
            kind, label = self._price_kind(text, match.start(), has_per)
            amount_low = _decimal_json(low)
            amount_high = _decimal_json(high)
            entity_id = (
                f"PRICE_{kind.upper()}_{_decimal_id(low)}_{_decimal_id(high)}"
            )
            candidates.append(
                _Candidate(
                    EntityMention(
                        text_id=text_id,
                        start=match.start(),
                        end=match.end(),
                        type="价格",
                        text=text[match.start() : match.end()],
                        entity_id=entity_id,
                        canonical_name=text[match.start() : match.end()],
                        lexicon_score=0.86 if label else 0.68,
                        match_method=(
                            "price_range_explicit"
                            if label
                            else "price_range_inferred"
                        ),
                        metadata={
                            "price_kind": kind,
                            "value_type": "range",
                            "amount_min": amount_low,
                            "amount_max": amount_high,
                            "currency": "CNY",
                            "unit": "元/平方米" if has_per else "元",
                            "anchor": label or "",
                        },
                    ),
                    priority=28,
                )
            )
            occupied.append(match.span())

        for match in _POINT_PRICE_RE.finditer(text):
            if any(
                match.start() < occupied_end and occupied_start < match.end()
                for occupied_start, occupied_end in occupied
            ):
                continue
            amount = _amount_in_yuan(match.group("amount"), match.group("unit"))
            has_per = bool(match.group("per"))
            kind, label = self._price_kind(text, match.start(), has_per)
            entity_id = f"PRICE_{kind.upper()}_{_decimal_id(amount)}"
            candidates.append(
                _Candidate(
                    EntityMention(
                        text_id=text_id,
                        start=match.start(),
                        end=match.end(),
                        type="价格",
                        text=text[match.start() : match.end()],
                        entity_id=entity_id,
                        canonical_name=text[match.start() : match.end()],
                        lexicon_score=0.9 if label else 0.7,
                        match_method=(
                            "price_point_explicit"
                            if label
                            else "price_point_inferred"
                        ),
                        metadata={
                            "price_kind": kind,
                            "value_type": "point",
                            "amount": _decimal_json(amount),
                            "amount_min": _decimal_json(amount),
                            "amount_max": _decimal_json(amount),
                            "currency": "CNY",
                            "unit": "元/平方米" if has_per else "元",
                            "anchor": label or "",
                        },
                    ),
                    priority=28,
                )
            )
        return candidates

    @staticmethod
    def _price_kind(
        text: str, start: int, has_per: bool
    ) -> tuple[str, str]:
        prefix = text[max(0, start - 24) : start]
        unit_pos = max((prefix.rfind(label) for label in _UNIT_LABELS), default=-1)
        total_pos = max((prefix.rfind(label) for label in _TOTAL_LABELS), default=-1)
        if has_per or unit_pos > total_pos:
            if unit_pos >= 0:
                return "unit", "单价"
            if has_per:
                return "unit", "元/平"
        if total_pos >= 0:
            return "total", prefix[total_pos : total_pos + 3].strip()
        return "total", ""

    def _layout_candidates(self, text_id: str, text: str) -> list[_Candidate]:
        candidates: list[_Candidate] = []
        seen: set[tuple[int, int]] = set()
        for pattern in _LAYOUT_PATTERNS:
            for match in pattern.finditer(text):
                if match.span() in seen:
                    continue
                seen.add(match.span())
                surface = match.group(0)
                layout_key = re.sub(r"\s+", "", surface)
                candidates.append(
                    _Candidate(
                        EntityMention(
                            text_id=text_id,
                            start=match.start(),
                            end=match.end(),
                            type="户型",
                            text=surface,
                            entity_id=stable_id("LAYOUT_", layout_key, 12),
                            canonical_name=surface,
                            lexicon_score=0.82,
                            match_method="layout_pattern",
                            metadata={"layout": layout_key},
                        ),
                        priority=20,
                    )
                )
        return candidates
