"""Cross-issue report comparison, ambiguity detection and merge clusters."""

from __future__ import annotations

import re
from typing import Any

from .dates import gap_days_earlier_end_to_later_start, interval_overlaps
from .event_extractor import extract_locations, extract_persons


MERGE_SCORE = 0.56
AMBIGUOUS_SCORE = 0.50
BLOCK_SUPPORT_SCORE = 0.52
CONFLICT_GAP_DAYS = 14

LOCATION_CANONICAL = [
    (("北平故宫太和殿", "故宫太和殿", "太和殿"), "北平太和殿"),
    (("新华门",), "新华门"),
    (("东长安街", "长安街"), "东长安街"),
    (("师范大学",), "北平师范大学"),
    (("保定城外棉业仓库", "棉业仓库", "保定城外"), "保定棉业仓库"),
    (("保定",), "保定"),
    (("漳河上游大名县段", "漳河大名段", "大名县段", "大名县", "漳河"), "漳河大名段"),
    (("天津商会", "天津"), "天津"),
    (("省城东门粮店", "东门粮店", "省城东门", "东门粮店", "省城"), "省城东门粮店"),
    (("上海路",), "上海路"),
    (("河北",), "河北"),
]

CONCEPT_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("BREACH", ("溃决", "决口", "决堤", "冰塞", "冰凌")),
    ("FLOOD_RELIEF", ("堵口", "抢险", "抢修", "赈粮", "赈济", "救济", "安置", "粮款", "抵达", "指挥")),
    ("FIRE", ("火灾", "失火", "起火", "火警", "着火", "火光", "火患")),
    ("FIRE_RESPONSE", ("扑救", "救火", "灭火", "抢救", "施救")),
    ("FIRE_INVESTIGATION", ("查验", "调查", "陈述", "报官", "求偿", "油灯", "倾倒")),
    ("FIRE_MEETING", ("消防会", "议设消防", "提议购置", "水龙", "商会议")),
    ("RALLY", ("抗敌集会", "集会", "集合", "游行", "通电", "口号", "抗议", "宣战", "高呼")),
    ("RALLY_CONTROL", ("规劝", "劝导", "召集", "谈话", "劝止")),
    ("DONATION", ("募捐", "捐助", "代收", "支援")),
]


def canonical_location(location: str) -> str:
    for needles, canonical in LOCATION_CANONICAL:
        if any(needle in location or location in needle for needle in needles):
            return canonical
    return location


def cjk_bigrams(text: str) -> set[str]:
    chars = re.findall(r"[\u4e00-\u9fff]", text or "")
    return {chars[index] + chars[index + 1] for index in range(len(chars) - 1)}


def jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def overlap_coefficient(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def event_concepts(event: dict[str, Any]) -> set[str]:
    text = " ".join(
        [
            event.get("event_type", ""),
            event.get("text", ""),
            " ".join(event.get("action_verbs", [])),
            " ".join(event.get("matched_event_types", [])),
        ]
    )
    concepts: set[str] = set()
    for concept, keywords in CONCEPT_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            concepts.add(concept)
    return concepts


def build_report_profile(block: dict[str, Any], events: list[dict[str, Any]],
                        reading_text: str) -> dict[str, Any]:
    persons = set(extract_persons(block.get("text", "")))
    locations = {canonical_location(item) for item in extract_locations(block.get("text", ""))}
    concepts: set[str] = set()
    for event in events:
        persons.update(event.get("persons", []))
        locations.update(canonical_location(item) for item in event.get("locations", []))
        concepts.update(event_concepts(event))
    persons = {person for person in persons if person}
    locations = {location for location in locations if location}
    return {
        "block_id": block["block_id"],
        "persons": persons,
        "locations": locations,
        "concepts": concepts,
        "bigrams": cjk_bigrams(reading_text),
    }


def profile_similarity(profile_a: dict[str, Any], profile_b: dict[str, Any]) -> dict[str, Any]:
    person_score = overlap_coefficient(profile_a["persons"], profile_b["persons"])
    location_score = overlap_coefficient(profile_a["locations"], profile_b["locations"])
    concept_score = jaccard(profile_a["concepts"], profile_b["concepts"])
    lexical_score = jaccard(profile_a["bigrams"], profile_b["bigrams"])
    score = (
        0.25 * person_score
        + 0.30 * location_score
        + 0.25 * concept_score
        + 0.20 * lexical_score
    )
    return {
        "score": round(score, 4),
        "person_overlap": sorted(profile_a["persons"] & profile_b["persons"]),
        "location_overlap": sorted(profile_a["locations"] & profile_b["locations"]),
        "concept_overlap": sorted(profile_a["concepts"] & profile_b["concepts"]),
        "person_score": round(person_score, 4),
        "location_score": round(location_score, 4),
        "concept_score": round(concept_score, 4),
        "lexical_score": round(lexical_score, 4),
    }


def event_similarity(event_a: dict[str, Any], event_b: dict[str, Any]) -> dict[str, Any]:
    persons_a = set(event_a.get("persons", []))
    persons_b = set(event_b.get("persons", []))
    locations_a = {canonical_location(item) for item in event_a.get("locations", [])}
    locations_b = {canonical_location(item) for item in event_b.get("locations", [])}
    concepts_a = event_concepts(event_a)
    concepts_b = event_concepts(event_b)
    text_a = f"{event_a.get('title') or ''} {event_a.get('text', '')}"
    text_b = f"{event_b.get('title') or ''} {event_b.get('text', '')}"

    person_score = overlap_coefficient(persons_a, persons_b)
    location_score = overlap_coefficient(locations_a, locations_b)
    concept_score = jaccard(concepts_a, concepts_b)
    lexical_score = jaccard(cjk_bigrams(text_a), cjk_bigrams(text_b))
    score = (
        0.30 * person_score
        + 0.30 * location_score
        + 0.20 * concept_score
        + 0.20 * lexical_score
    )
    return {
        "score": round(score, 4),
        "event_a_id": event_a.get("event_id"),
        "event_b_id": event_b.get("event_id"),
        "event_a_text": event_a.get("text"),
        "event_b_text": event_b.get("text"),
        "person_overlap": sorted(persons_a & persons_b),
        "location_overlap": sorted(locations_a & locations_b),
        "concept_overlap": sorted(concepts_a & concepts_b),
        "lexical_score": round(lexical_score, 4),
        "components": {
            "person": round(person_score, 4),
            "location": round(location_score, 4),
            "concept": round(concept_score, 4),
            "lexical": round(lexical_score, 4),
        },
    }


def time_relation_for_events(event_a: dict[str, Any], event_b: dict[str, Any]) -> dict[str, Any]:
    interval_a = event_a.get("time_interval")
    interval_b = event_b.get("time_interval")
    if not interval_a or not interval_b or not interval_a.get("date_start") or not interval_b.get("date_start"):
        return {
            "state": "unknown",
            "conflict": False,
            "overlap": False,
            "gap_days": None,
            "basis": "至少一个事件没有可归一的时间区间",
            "interval_a": interval_a,
            "interval_b": interval_b,
        }
    if interval_overlaps(
        interval_a["date_start"], interval_a["date_end"],
        interval_b["date_start"], interval_b["date_end"],
    ):
        return {
            "state": "overlap",
            "conflict": False,
            "overlap": True,
            "gap_days": 0,
            "basis": (
                f"区间有交集：{interval_a['date_start']}..{interval_a['date_end']} "
                f"∩ {interval_b['date_start']}..{interval_b['date_end']}"
            ),
            "interval_a": interval_a,
            "interval_b": interval_b,
        }
    if interval_a["date_end"] < interval_b["date_start"]:
        gap = gap_days_earlier_end_to_later_start(interval_a["date_end"], interval_b["date_start"])
        earlier, later = interval_a, interval_b
        direction = "A早于B"
    else:
        gap = gap_days_earlier_end_to_later_start(interval_b["date_end"], interval_a["date_start"])
        earlier, later = interval_b, interval_a
        direction = "B早于A"
    state = "conflict" if gap >= CONFLICT_GAP_DAYS else "disjoint_near"
    return {
        "state": state,
        "conflict": state == "conflict",
        "overlap": False,
        "gap_days": gap,
        "direction": direction,
        "basis": (
            f"区间不相交：较早 {earlier['date_start']}..{earlier['date_end']}，"
            f"较晚 {later['date_start']}..{later['date_end']}，间隔 {gap} 天"
        ),
        "interval_a": interval_a,
        "interval_b": interval_b,
    }


def compare_report_pair(
    block_a: dict[str, Any],
    block_b: dict[str, Any],
    events_a: list[dict[str, Any]],
    events_b: list[dict[str, Any]],
    profile_a: dict[str, Any],
    profile_b: dict[str, Any],
) -> dict[str, Any]:
    pair_key = "|".join(sorted([block_a["block_id"], block_b["block_id"]]))
    event_matches = [
        event_similarity(event_a, event_b)
        for event_a in events_a
        for event_b in events_b
    ]
    event_matches.sort(key=lambda item: item["score"], reverse=True)
    best_event = event_matches[0] if event_matches else None
    block_match = profile_similarity(profile_a, profile_b)

    best_time = None
    conflicting_matches: list[dict[str, Any]] = []
    if best_event:
        event_a = next(e for e in events_a if e.get("event_id") == best_event["event_a_id"])
        event_b = next(e for e in events_b if e.get("event_id") == best_event["event_b_id"])
        best_time = time_relation_for_events(event_a, event_b)
        for match in event_matches:
            ea = next(e for e in events_a if e.get("event_id") == match["event_a_id"])
            eb = next(e for e in events_b if e.get("event_id") == match["event_b_id"])
            relation = time_relation_for_events(ea, eb)
            if match["score"] >= AMBIGUOUS_SCORE and relation["conflict"]:
                conflicting_matches.append(
                    {
                        "event_match": match,
                        "time_relation": relation,
                    }
                )
    conflicting_matches.sort(
        key=lambda item: (
            item["time_relation"].get("gap_days") or 0,
            item["event_match"]["score"],
        ),
        reverse=True,
    )

    evidence: list[str] = []
    if best_event:
        if best_event["person_overlap"]:
            evidence.append("人物重合：" + "、".join(best_event["person_overlap"]))
        if best_event["location_overlap"]:
            evidence.append("地点重合：" + "、".join(best_event["location_overlap"]))
        if best_event["concept_overlap"]:
            evidence.append("动作/事件类型重合：" + "、".join(best_event["concept_overlap"]))
        evidence.append(
            f"最佳事件相似度 {best_event['score']:.3f}（人物/地点/动作/字面="
            f"{best_event['components']}）"
        )
    if block_match["person_overlap"]:
        evidence.append("报道级人物重合：" + "、".join(block_match["person_overlap"]))
    if block_match["location_overlap"]:
        evidence.append("报道级地点重合：" + "、".join(block_match["location_overlap"]))
    if block_match["concept_overlap"]:
        evidence.append("报道级动作概念重合：" + "、".join(block_match["concept_overlap"]))
    if best_time:
        evidence.append(best_time["basis"])

    decision = "distinct"
    conflict_points: list[str] = []
    if conflicting_matches:
        decision = "ambiguous"
        for item in conflicting_matches[:3]:
            relation = item["time_relation"]
            match = item["event_match"]
            conflict_points.append(
                f"{match['event_a_id']}《{match['event_a_text']}》与 "
                f"{match['event_b_id']}《{match['event_b_text']}》相似度 {match['score']:.3f}，"
                f"但{relation['basis']}"
            )
    elif best_event and best_time:
        strong_event = best_event["score"] >= MERGE_SCORE
        block_strong = block_match["score"] >= BLOCK_SUPPORT_SCORE
        semantic_support = bool(
            best_event["person_overlap"]
            or best_event["location_overlap"]
            or best_event["concept_overlap"]
        )
        if strong_event and best_time["state"] == "overlap":
            decision = "merge"
        elif (
            block_strong
            and best_time["state"] == "overlap"
            and best_event["score"] >= 0.42
            and semantic_support
        ):
            decision = "merge"
        elif best_event["score"] >= AMBIGUOUS_SCORE and best_time["state"] == "unknown":
            decision = "review_time_unknown"
        elif best_event["score"] >= AMBIGUOUS_SCORE and best_time["state"] == "disjoint_near":
            decision = "review_near_intervals"

    return {
        "pair_key": pair_key,
        "a_block_id": block_a["block_id"],
        "b_block_id": block_b["block_id"],
        "a_issue_id": block_a.get("issue_id"),
        "b_issue_id": block_b.get("issue_id"),
        "a_publish_date": block_a.get("publish_date"),
        "b_publish_date": block_b.get("publish_date"),
        "decision": decision,
        "similarity_score": max(best_event["score"] if best_event else 0.0, block_match["score"]),
        "best_event_score": best_event["score"] if best_event else 0.0,
        "block_similarity": block_match["score"],
        "best_event_pair": best_event,
        "time_relation": best_time,
        "conflicting_matches": conflicting_matches,
        "similarity_evidence": evidence,
        "conflict_points": conflict_points,
    }


class UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent = {item: item for item in items}

    def find(self, item: str) -> str:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != item:
            next_item = self.parent[item]
            self.parent[item] = root
            item = next_item
        return root

    def union(self, left: str, right: str) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def build_merge_clusters(
    blocks: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    events_by_block: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    block_ids = [block["block_id"] for block in blocks]
    uf = UnionFind(block_ids)
    merge_decisions = [item for item in decisions if item["decision"] == "merge"]
    for decision in merge_decisions:
        uf.union(decision["a_block_id"], decision["b_block_id"])

    groups: dict[str, list[str]] = {}
    for block_id in block_ids:
        groups.setdefault(uf.find(block_id), []).append(block_id)

    clusters: list[dict[str, Any]] = []
    source_order = {block_id: index for index, block_id in enumerate(block_ids)}
    cluster_number = 0
    for members in sorted(groups.values(), key=lambda items: min(source_order[item] for item in items)):
        if len(members) < 2:
            continue
        cluster_number += 1
        member_set = set(members)
        supporting = [
            {
                "pair_key": decision["pair_key"],
                "a_block_id": decision["a_block_id"],
                "b_block_id": decision["b_block_id"],
                "similarity_score": decision["similarity_score"],
                "evidence": decision["similarity_evidence"],
            }
            for decision in merge_decisions
            if decision["a_block_id"] in member_set and decision["b_block_id"] in member_set
        ]
        event_ids = [
            event["event_id"]
            for block_id in sorted(members, key=lambda item: source_order[item])
            for event in events_by_block.get(block_id, [])
        ]
        clusters.append(
            {
                "cluster_id": f"RCL-{cluster_number:03d}",
                "decision": "same_event_repeated_report",
                "report_block_ids": sorted(members, key=lambda item: source_order[item]),
                "event_ids": event_ids,
                "participating_report_count": len(members),
                "supporting_pairs": supporting,
                "merge_basis": [
                    evidence
                    for pair in supporting
                    for evidence in pair["evidence"]
                ][:12],
            }
        )
    return clusters
