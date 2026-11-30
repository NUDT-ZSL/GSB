from __future__ import annotations

import re
from typing import Any, Iterable

from .config import DataBundle
from .models import EntityMention, RelationOccurrence, TextRecord
from .util import sentence_spans


_SCHOOL_TRIGGER_RE = re.compile(r"对口|学区|划片|入读|就读|学区房|配套")
_TOTAL_PRICE_LABELS = ("总价", "挂牌价", "成交价", "报价", "售价")


class RelationExtractor:
    def __init__(self, bundle: DataBundle) -> None:
        self.bundle = bundle
        self.relation_by_label = bundle.relation_by_label
        self._compiled_triggers: dict[str, list[tuple[dict[str, Any], re.Pattern[str]]]] = {}
        for label, relation in self.relation_by_label.items():
            compiled: list[tuple[dict[str, Any], re.Pattern[str]]] = []
            for template in relation.get("templates", []):
                compiled.append(
                    (template, re.compile(str(template["trigger_regex"])))
                )
            self._compiled_triggers[label] = compiled

    def extract_all(
        self,
        entities_by_text: dict[str, list[EntityMention]],
    ) -> list[RelationOccurrence]:
        occurrences: list[RelationOccurrence] = []
        for text_record in self.bundle.texts:
            occurrences.extend(
                self.extract(
                    text_record,
                    entities_by_text.get(text_record.text_id, []),
                )
            )
        occurrences.sort(
            key=lambda item: (
                item.text_id,
                self._relation_rank(item.predicate),
                item.subject.entity_id,
                item.object.entity_id,
                item.evidence_start,
                item.evidence_end,
            )
        )
        return occurrences

    def _relation_rank(self, predicate: str) -> int:
        order = self.bundle.relation_order
        return order.index(predicate) if predicate in order else len(order)

    def extract(
        self,
        text_record: TextRecord,
        entities: Iterable[EntityMention],
    ) -> list[RelationOccurrence]:
        text_id = text_record.text_id
        text = text_record.text
        all_entities = list(entities)
        occurrences: list[RelationOccurrence] = []

        for sentence_start, sentence_end in sentence_spans(text):
            in_sentence = [
                entity
                for entity in all_entities
                if entity.start >= sentence_start and entity.end <= sentence_end
            ]
            communities = [item for item in in_sentence if item.type == "小区"]
            stations = [item for item in in_sentence if item.type == "地铁站点"]
            lines = [item for item in in_sentence if item.type == "地铁线路"]
            schools = [item for item in in_sentence if item.type == "学区学校"]
            prices = [item for item in in_sentence if item.type == "价格"]

            occurrences.extend(
                self._extract_location(
                    text_id,
                    text,
                    sentence_start,
                    sentence_end,
                    communities,
                    stations,
                )
            )
            occurrences.extend(
                self._extract_affiliation(
                    text_id,
                    text,
                    communities,
                    stations,
                    lines,
                )
            )
            occurrences.extend(
                self._extract_price(
                    text_id,
                    text,
                    communities,
                    prices,
                )
            )
            occurrences.extend(
                self._extract_school(
                    text_id,
                    text,
                    communities,
                    schools,
                )
            )

        deduped: dict[tuple[str, str, str, str], RelationOccurrence] = {}
        for occurrence in occurrences:
            deduped.setdefault(occurrence.key, occurrence)
        result = sorted(
            deduped.values(),
            key=lambda item: (
                self._relation_rank(item.predicate),
                item.subject.entity_id,
                item.object.entity_id,
                item.evidence_start,
                item.evidence_end,
            ),
        )
        return result

    def _best_template(
        self,
        predicate: str,
        snippet: str,
    ) -> tuple[dict[str, Any], re.Match[str]] | None:
        matches: list[tuple[dict[str, Any], re.Match[str]]] = []
        for template, pattern in self._compiled_triggers.get(predicate, []):
            match = pattern.search(snippet)
            if match is not None:
                matches.append((template, match))
        if not matches:
            return None
        return max(
            matches,
            key=lambda item: (
                float(item[0].get("completeness", 0.0)),
                item[1].start(),
            ),
        )

    def _extract_location(
        self,
        text_id: str,
        text: str,
        sentence_start: int,
        sentence_end: int,
        communities: list[EntityMention],
        stations: list[EntityMention],
    ) -> list[RelationOccurrence]:
        if not communities or not stations:
            return []
        sentence = text[sentence_start:sentence_end]
        template_match = self._best_template("位置", sentence)
        if template_match is None:
            return []
        template, _ = template_match
        relation = self.relation_by_label["位置"]
        occurrences: list[RelationOccurrence] = []
        for station in stations:
            community = min(
                communities,
                key=lambda item: (
                    abs(item.start - station.start),
                    item.start,
                    item.entity_id,
                ),
            )
            start = min(station.start, community.start)
            end = max(station.end, community.end)
            occurrences.append(
                RelationOccurrence(
                    text_id=text_id,
                    predicate="位置",
                    subject=station,
                    object=community,
                    template_id=str(template["id"]),
                    template_completeness=float(template["completeness"]),
                    dependency_path=str(relation["dependency_path"]),
                    evidence_start=start,
                    evidence_end=end,
                    evidence_text=text[start:end],
                )
            )
        return occurrences

    def _extract_affiliation(
        self,
        text_id: str,
        text: str,
        communities: list[EntityMention],
        stations: list[EntityMention],
        lines: list[EntityMention],
    ) -> list[RelationOccurrence]:
        del communities
        if not stations or not lines:
            return []
        relation = self.relation_by_label["隶属"]
        occurrences: list[RelationOccurrence] = []
        for station in stations:
            preceding = [line for line in lines if line.start <= station.start]
            if preceding:
                line = max(preceding, key=lambda item: (item.end, item.start))
                gap = text[line.end : station.start]
                compact_gap = re.sub(r"\s+", "", gap)
                if len(compact_gap) > 10:
                    continue
                if compact_gap in {"", "地铁", "（", "("}:
                    template = self._template_by_id("隶属", "AFF_LINE_PREFIX")
                    completeness = float(template["completeness"])
                else:
                    template = self._template_by_id("隶属", "AFF_LINE_NEAR")
                    completeness = float(template["completeness"])
            else:
                following = [line for line in lines if line.start >= station.end]
                if not following:
                    continue
                line = min(
                    following,
                    key=lambda item: (abs(item.start - station.start), item.start),
                )
                gap = text[station.end : line.start]
                compact_gap = re.sub(r"\s+", "", gap)
                if len(compact_gap) > 10:
                    continue
                template = self._template_by_id("隶属", "AFF_LINE_NEAR")
                completeness = float(template["completeness"])
            start = min(line.start, station.start)
            end = max(line.end, station.end)
            occurrences.append(
                RelationOccurrence(
                    text_id=text_id,
                    predicate="隶属",
                    subject=station,
                    object=line,
                    template_id=str(template["id"]),
                    template_completeness=completeness,
                    dependency_path=str(relation["dependency_path"]),
                    evidence_start=start,
                    evidence_end=end,
                    evidence_text=text[start:end],
                )
            )
        return occurrences

    def _template_by_id(self, predicate: str, template_id: str) -> dict[str, Any]:
        for template, _ in self._compiled_triggers.get(predicate, []):
            if template["id"] == template_id:
                return template
        raise KeyError(f"关系模板不存在：{predicate}/{template_id}")

    def _extract_price(
        self,
        text_id: str,
        text: str,
        communities: list[EntityMention],
        prices: list[EntityMention],
    ) -> list[RelationOccurrence]:
        if not communities or not prices:
            return []
        relation = self.relation_by_label["价格"]
        occurrences: list[RelationOccurrence] = []
        for price in prices:
            preceding = [community for community in communities if community.end <= price.start]
            if preceding:
                community = max(preceding, key=lambda item: (item.end, item.start))
            else:
                community = min(
                    communities,
                    key=lambda item: (abs(item.start - price.start), item.start),
                )
            prefix = text[max(0, price.start - 24) : price.start]
            anchor = str(price.metadata.get("anchor", ""))
            if (
                price.metadata.get("price_kind") == "total"
                and any(label in prefix for label in _TOTAL_PRICE_LABELS)
            ):
                template = self._template_by_id("价格", "PRICE_EXPLICIT_TOTAL")
            elif (
                price.metadata.get("price_kind") == "unit"
                and ("单价" in prefix or price.metadata.get("unit") == "元/平方米")
            ):
                template = self._template_by_id("价格", "PRICE_EXPLICIT_UNIT")
            else:
                template = self._template_by_id("价格", "PRICE_IMPLICIT")
            start = min(community.start, price.start)
            end = max(community.end, price.end)
            occurrences.append(
                RelationOccurrence(
                    text_id=text_id,
                    predicate="价格",
                    subject=community,
                    object=price,
                    template_id=str(template["id"]),
                    template_completeness=float(template["completeness"]),
                    dependency_path=str(relation["dependency_path"]),
                    evidence_start=start,
                    evidence_end=end,
                    evidence_text=text[start:end],
                    metadata={
                        "price_kind": price.metadata.get("price_kind"),
                        "value_type": price.metadata.get("value_type"),
                        "amount_min": price.metadata.get("amount_min"),
                        "amount_max": price.metadata.get("amount_max"),
                        "anchor": anchor,
                    },
                )
            )
        return occurrences

    def _extract_school(
        self,
        text_id: str,
        text: str,
        communities: list[EntityMention],
        schools: list[EntityMention],
    ) -> list[RelationOccurrence]:
        if not communities or not schools:
            return []
        relation = self.relation_by_label["学区"]
        occurrences: list[RelationOccurrence] = []
        for school in schools:
            preceding = [community for community in communities if community.end <= school.start]
            if preceding:
                community = max(preceding, key=lambda item: (item.end, item.start))
                context_start = community.end
                context_end = school.start
            else:
                community = min(
                    communities,
                    key=lambda item: (abs(item.start - school.start), item.start),
                )
                context_start = school.end
                context_end = community.start
            context = text[context_start:context_end]
            if _SCHOOL_TRIGGER_RE.search(context) is None:
                continue
            template = self._template_by_id("学区", "SCHOOL_EXPLICIT")
            start = min(community.start, school.start)
            end = max(community.end, school.end)
            occurrences.append(
                RelationOccurrence(
                    text_id=text_id,
                    predicate="学区",
                    subject=community,
                    object=school,
                    template_id=str(template["id"]),
                    template_completeness=float(template["completeness"]),
                    dependency_path=str(relation["dependency_path"]),
                    evidence_start=start,
                    evidence_end=end,
                    evidence_text=text[start:end],
                )
            )
        return occurrences
