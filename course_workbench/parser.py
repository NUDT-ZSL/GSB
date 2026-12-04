"""Deterministic request parser for course/workload constraints."""

from __future__ import annotations

import re
from collections import deque
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .loader import course_search_aliases
from .schedules import DAY_CANONICAL, canonical_day, period_for_time
from .taxonomy import INTEREST_CONCEPTS
from .text_utils import (
    concept_expansion_terms,
    display_text,
    extract_interest_concepts,
    normalize_text,
    tokenize,
)


TARGET_CUES = [
    "想学", "想选", "希望学", "希望选", "优先", "目标课程", "目标课",
    "准备选", "准备学", "申请", "想补", "想修", "考虑选", "优先选择",
]

COMPLETION_CUES = [
    "已修", "学过", "上过", "完成", "修过", "之前学", "先修过", "已获得",
    "已修课程", "修读", "通过",
]

PREREQUISITE_CUES = ["先修", "前提", "需要先学", "要求先修", "前置课程"]

AVOID_TIME_CUES = [
    "没空", "不能", "无法", "不方便", "避开", "不要", "别安排", "冲突",
    "除外", "不行", "没时间", "不希望在", "不想在",
]

PREFER_TIME_CUES = [
    "希望", "优先", "最好", "方便", "有空", "喜欢", "倾向", "想要",
    "尽量", "安排", "也可以", "可以", "更想",
]

AMBIGUOUS_TIME_CUES = [
    "时间灵活", "时间比较灵活", "时段灵活", "时间随意", "时间都可以",
    "时段都可以", "看安排", "不确定", "待定", "时间没要求", "时段没要求",
    "没有明确", "无所谓",
]

PREREQUISITE_UNCERTAIN_CUES = [
    "先修情况不太清楚", "先修情况不清楚", "先修信息缺失", "不确定先修", "记不清先修",
]

TIME_PERIODS = ["上午", "下午", "晚上", "早上", "中午"]
PERIOD_CANONICAL = {"早上": "上午", "中午": "下午"}


def parse_request(
    request: dict,
    course_map: Dict[str, dict],
    requirements: Dict[str, List[dict]],
    teachers: Sequence[str],
) -> dict:
    """Parse one loaded request into a structured query and constraint list."""

    text = display_text(request.get("text", ""))
    folded = normalize_text(text)
    completed = sorted(
        set(request.get("completed_courses", [])),
        key=lambda cid: (course_map.get(cid, {}).get("name", cid), cid),
    )
    mentions = _find_course_mentions(folded, course_map)
    target_mentions, completion_mentions, prerequisite_mentions = _classify_mentions(folded, mentions)

    target_courses = sorted({mention["course_id"] for mention in target_mentions})
    if not target_courses and len(mentions) == 1 and mentions[0]["course_id"] not in completed:
        target_courses = [mentions[0]["course_id"]]

    explicit_prereq = sorted({mention["course_id"] for mention in prerequisite_mentions})

    raw_without_mentions = _mask_mentions(folded, mentions)
    interests = extract_interest_concepts(raw_without_mentions)
    for interest in interests:
        interest["source"] = "explicit_text"
    if not interests:
        inferred: Dict[str, dict] = {}
        for cid in target_courses:
            course = course_map.get(cid, {})
            concepts = []
            primary = display_text(course.get("primary_concept"))
            if primary:
                concepts.append(primary)
            concepts.extend(
                concept for concept in _concepts_from_course(course) if concept not in concepts
            )
            for canonical in concepts:
                forms = INTEREST_CONCEPTS.get(canonical, [canonical])
                inferred[canonical] = {
                    "canonical": canonical,
                    "matched_terms": [primary or canonical],
                    "expansion_terms": sorted(forms, key=lambda item: (-len(item), item.casefold())),
                    "source": "inferred_from_target",
                }
        interests = [inferred[key] for key in sorted(inferred)]

    time_constraints = _parse_time_constraints(folded)
    teacher_preferences = _parse_teacher_preferences(folded, teachers)
    credit_constraints = _parse_credit_constraints(folded)
    implied_requirements = _implied_prerequisite_paths(target_courses, requirements)

    flags: List[dict] = []
    if not completed:
        flags.append(
            {
                "code": "MISSING_PREREQUISITE_INFO",
                "severity": "warning",
                "message": "请求未提供已修课程记录，先修满足度按未知处理，但请求未被丢弃。",
            }
        )
    if any(cue in folded for cue in PREREQUISITE_UNCERTAIN_CUES):
        flags.append(
            {
                "code": "PREREQUISITE_INFO_INCOMPLETE",
                "severity": "warning",
                "message": "请求明确提到先修信息不完整，已保留请求并按未知处理。",
            }
        )
    if _has_ambiguous_time_phrase(folded) or any(item.get("ambiguous") for item in time_constraints):
        flags.append(
            {
                "code": "AMBIGUOUS_TIME_EXPRESSION",
                "severity": "warning",
                "message": "时段表述含混，已保留原约束并降低该偏好的确定性。",
            }
        )
    if explicit_prereq and not completed:
        flags.append(
            {
                "code": "PREREQUISITE_INFO_INCOMPLETE",
                "severity": "warning",
                "message": "请求提到先修条件，但没有可核对的已修记录。",
            }
        )

    unique_flags: Dict[str, dict] = {}
    for flag in flags:
        unique_flags.setdefault(flag["code"], flag)
    flags = [unique_flags[key] for key in sorted(unique_flags)]

    constraints: List[dict] = []
    interest_objects: List[dict] = []
    for index, interest in enumerate(interests, start=1):
        constraint_id = f"INT-{index}"
        item = {
            "constraint_id": constraint_id,
            "type": "interest",
            "canonical": interest["canonical"],
            "matched_terms": list(interest.get("matched_terms", [])),
            "expansion_terms": list(interest.get("expansion_terms", [])),
            "source": interest.get("source", "explicit_text"),
        }
        interest_objects.append(item)
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "interest",
                "value": interest["canonical"],
            }
        )

    target_objects = []
    for index, cid in enumerate(target_courses, start=1):
        constraint_id = f"TARGET-{index}"
        course = course_map.get(cid, {})
        target_objects.append(
            {
                "course_id": cid,
                "name": course.get("name", cid),
                "aliases": list(course.get("aliases", [])),
                "equivalent_courses": list(course.get("equivalent_courses", [])),
                "source": "explicit_text",
            }
        )
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "target_course",
                "value": cid,
            }
        )

    prereq_objects = []
    for index, cid in enumerate(explicit_prereq, start=1):
        constraint_id = f"PRE-{index}"
        prereq_objects.append(
            {
                "course_id": cid,
                "name": course_map.get(cid, {}).get("name", cid),
                "source": "explicit_text",
            }
        )
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "prerequisite_explicit",
                "value": cid,
            }
        )

    implied_objects = []
    for index, item in enumerate(implied_requirements, start=1):
        constraint_id = f"IMPREQ-{index}"
        implied_objects.append(
            {
                **item,
                "constraint_id": constraint_id,
            }
        )
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "prerequisite_implicit",
                "value": item["course_id"],
                "target_course": item["target_course"],
            }
        )

    for index, item in enumerate(time_constraints, start=1):
        constraint_id = f"TIME-{index}"
        item["constraint_id"] = constraint_id
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "time_preference" if item["kind"] != "avoid" else "time_exclusion",
                "value": item.get("raw", ""),
                "day": item.get("day"),
                "day_set": item.get("day_set"),
                "period": item.get("period"),
                "kind": item["kind"],
            }
        )

    credit_items = []
    if credit_constraints.get("max_credits") is not None:
        constraint_id = "CREDIT-1"
        credit_items.append(
            {
                "constraint_id": constraint_id,
                "type": "credit_limit",
                "mode": "max",
                "value": credit_constraints["max_credits"],
            }
        )
    if credit_constraints.get("min_credits") is not None:
        constraint_id = "CREDIT-2"
        credit_items.append(
            {
                "constraint_id": constraint_id,
                "type": "credit_limit",
                "mode": "min",
                "value": credit_constraints["min_credits"],
            }
        )
    constraints.extend(credit_items)

    teacher_objects = []
    for index, teacher in enumerate(teacher_preferences, start=1):
        constraint_id = f"TEACHER-{index}"
        teacher_objects.append({"teacher": teacher, "constraint_id": constraint_id})
        constraints.append(
            {
                "constraint_id": constraint_id,
                "type": "teacher_preference",
                "value": teacher,
            }
        )

    text_query_terms = _query_terms(course_map, interest_objects, target_objects, folded)
    return {
        "request_id": request["request_id"],
        "student_id": request["student_id"],
        "raw_text": text,
        "interests": interest_objects,
        "interest_terms": concept_expansion_terms(interest_objects),
        "text_query_terms": text_query_terms,
        "completed_courses": completed,
        "target_courses": target_objects,
        "explicit_prerequisite_courses": prereq_objects,
        "implied_prerequisite_requirements": implied_objects,
        "time_constraints": time_constraints,
        "teacher_preferences": teacher_objects,
        "credit_constraints": credit_constraints,
        "constraints": constraints,
        "flags": flags,
        "all_course_mentions": [
            {
                "course_id": mention["course_id"],
                "surface": mention["surface"],
                "start": mention["start"],
                "end": mention["end"],
            }
            for mention in mentions
        ],
        "has_completed_info": bool(completed),
    }


def _find_course_mentions(folded: str, course_map: Dict[str, dict]) -> List[dict]:
    candidates: List[dict] = []
    for course in course_map.values():
        course_id = course["course_id"]
        terms = [course["course_id"], course["name"]]
        terms.extend(course.get("aliases", []))
        for term in sorted(set(terms), key=lambda value: (-len(value), value.casefold())):
            folded_term = normalize_text(term)
            if not folded_term:
                continue
            for match in _term_matches(folded, folded_term, term.isascii()):
                candidates.append(
                    {
                        "start": match.start(),
                        "end": match.end(),
                        "course_id": course_id,
                        "surface": term,
                    }
                )
    candidates.sort(key=lambda item: (item["start"], -(item["end"] - item["start"]), item["course_id"]))
    selected: List[dict] = []
    occupied_until = -1
    for item in candidates:
        if item["start"] < occupied_until:
            continue
        selected.append(item)
        occupied_until = item["end"]
    return selected


def _term_matches(text: str, folded_term: str, ascii_term: bool) -> Iterable[re.Match]:
    if ascii_term:
        pattern = rf"(?<![a-z0-9]){re.escape(folded_term)}(?![a-z0-9])"
        return re.finditer(pattern, text)
    return re.finditer(re.escape(folded_term), text)


def _classify_mentions(folded: str, mentions: Sequence[dict]) -> Tuple[List[dict], List[dict], List[dict]]:
    targets: List[dict] = []
    completed: List[dict] = []
    prerequisites: List[dict] = []
    for mention in mentions:
        prefix_start = max(0, mention["start"] - 30)
        prefix = folded[prefix_start:mention["start"]]
        target_pos, target_end = _last_cue_bounds(prefix, TARGET_CUES)
        completion_pos, _ = _last_cue_bounds(prefix, COMPLETION_CUES)
        prerequisite_pos, _ = _last_cue_bounds(prefix, PREREQUISITE_CUES)
        target_gap = len(prefix) - target_end if target_end >= 0 else 999
        target_is_close = target_gap <= 8
        if target_is_close and target_pos >= max(completion_pos, prerequisite_pos):
            targets.append(mention)
        elif completion_pos >= 0 and completion_pos >= prerequisite_pos:
            completed.append(mention)
        elif prerequisite_pos >= 0:
            prerequisites.append(mention)
    return targets, completed, prerequisites


def _last_cue_bounds(text: str, cues: Sequence[str]) -> Tuple[int, int]:
    matches = [(text.rfind(cue), len(cue)) for cue in cues]
    start, length = max(matches, key=lambda item: item[0], default=(-1, 0))
    return start, start + length if start >= 0 else -1


def _mask_mentions(folded: str, mentions: Sequence[dict]) -> str:
    if not mentions:
        return folded
    pieces: List[str] = []
    cursor = 0
    for mention in sorted(mentions, key=lambda item: item["start"]):
        if mention["start"] > cursor:
            pieces.append(folded[cursor:mention["start"]])
        pieces.append(" ")
        cursor = max(cursor, mention["end"])
    pieces.append(folded[cursor:])
    return " ".join("".join(pieces).split())


def _concepts_from_course(course: dict) -> List[str]:
    from .taxonomy import concept_for_course_text

    text = " ".join(
        [
            display_text(course.get("name")),
            display_text(course.get("description")),
            " ".join(course.get("keywords", [])),
            display_text(course.get("category")),
        ]
    )
    return concept_for_course_text(text)


def _parse_time_constraints(folded: str) -> List[dict]:
    mentions: List[dict] = []
    day_pattern = re.compile(r"(周[一二三四五六日天1-7]|星期[一二三四五六日天1-7])")
    day_set_pattern = re.compile(r"(周末|工作日)")
    period_pattern = re.compile(r"(上午|下午|晚上|早上|中午)")
    spans: List[Tuple[int, int]] = []
    for match in day_pattern.finditer(folded):
        day = canonical_day(match.group(1))
        if not day:
            continue
        end = match.end()
        period = None
        following = folded[end:end + 10]
        period_match = re.match(r"\s*(上午|下午|晚上|早上|中午)", following)
        if period_match:
            period = PERIOD_CANONICAL.get(period_match.group(1), period_match.group(1))
            end += period_match.end()
        else:
            range_match = re.match(r"\s*(\d{1,2}:\d{2})\s*[-~至到]\s*(\d{1,2}:\d{2})", following)
            if range_match:
                period = period_for_time(range_match.group(1), range_match.group(2))
                end += range_match.end()
        kind, ambiguous = _classify_time_kind(folded, match.start(), end)
        mentions.append(
            {
                "day": day,
                "day_set": None,
                "period": period,
                "kind": kind,
                "ambiguous": ambiguous,
                "raw": display_text(folded[match.start():end]),
                "start": match.start(),
                "end": end,
            }
        )
        spans.append((match.start(), end))

    for match in day_set_pattern.finditer(folded):
        if any(start <= match.start() < end for start, end in spans):
            continue
        end = match.end()
        period = None
        following = folded[end:end + 10]
        period_match = re.match(r"\s*(上午|下午|晚上|早上|中午)", following)
        if period_match:
            period = PERIOD_CANONICAL.get(period_match.group(1), period_match.group(1))
            end += period_match.end()
        kind, ambiguous = _classify_time_kind(folded, match.start(), end)
        mentions.append(
            {
                "day": None,
                "day_set": match.group(1),
                "period": period,
                "kind": kind,
                "ambiguous": ambiguous,
                "raw": display_text(folded[match.start():end]),
                "start": match.start(),
                "end": end,
            }
        )
        spans.append((match.start(), end))

    for match in period_pattern.finditer(folded):
        if any(start <= match.start() < end for start, end in spans):
            continue
        period = PERIOD_CANONICAL.get(match.group(1), match.group(1))
        kind, ambiguous = _classify_time_kind(folded, match.start(), match.end())
        mentions.append(
            {
                "day": None,
                "day_set": None,
                "period": period,
                "kind": kind,
                "ambiguous": ambiguous,
                "raw": display_text(folded[match.start():match.end()]),
                "start": match.start(),
                "end": match.end(),
            }
        )

    deduped: Dict[Tuple, dict] = {}
    for item in sorted(mentions, key=lambda item: (item["start"], item["end"])):
        key = (item["day"], item["day_set"], item["period"], item["kind"])
        if key not in deduped:
            deduped[key] = item
    return [
        {key: value for key, value in item.items() if key not in {"start", "end"}}
        for item in deduped.values()
    ]


def _classify_time_kind(folded: str, start: int, end: int) -> Tuple[str, bool]:
    context = folded[max(0, start - 22):min(len(folded), end + 10)]
    avoid = any(cue in context for cue in AVOID_TIME_CUES)
    prefer = any(cue in context for cue in PREFER_TIME_CUES)
    if avoid and not prefer:
        return "avoid", False
    if prefer and not avoid:
        return "prefer", False
    if avoid and prefer:
        return "avoid", False
    return "unspecified", True


def _has_ambiguous_time_phrase(folded: str) -> bool:
    scan = folded.replace("其他时间都可以", "").replace("其他时段都可以", "")
    return any(cue in scan for cue in AMBIGUOUS_TIME_CUES)


def _parse_teacher_preferences(folded: str, teachers: Sequence[str]) -> List[str]:
    found: Set[str] = set()
    for teacher in teachers:
        normalized = normalize_text(teacher)
        if normalized and normalized in folded:
            found.add(teacher)
            continue
        surname = normalized.replace("老师", "")
        if surname and len(surname) >= 2 and f"{surname}老师" in folded:
            found.add(teacher)
    return sorted(found, key=lambda value: (value.casefold(), value))


def _parse_credit_constraints(folded: str) -> dict:
    max_credits: Optional[int] = None
    min_credits: Optional[int] = None
    preferred_credits: Optional[int] = None

    max_patterns = [
        r"(?:不超过|最多|至多|不要超过|小于等于|少于等于|控制在|限制在)[^。；;]{0,10}?(\d+)\s*(?:个|门)?\s*学分",
        r"(?:总学分|学分)[^。；;]{0,6}?(?:不超过|最多|至多)[^。；;]{0,4}?(\d+)",
        r"(\d+)\s*学分\s*(?:以内|以下|上限)",
    ]
    for pattern in max_patterns:
        match = re.search(pattern, folded)
        if match:
            max_credits = int(match.group(1))
            break

    min_patterns = [
        r"(?:至少|不少于|不低于|大于等于)[^。；;]{0,10}?(\d+)\s*(?:个|门)?\s*学分",
        r"(\d+)\s*学分\s*(?:以上|起)",
    ]
    for pattern in min_patterns:
        match = re.search(pattern, folded)
        if match:
            min_credits = int(match.group(1))
            break

    preferred_match = re.search(r"(\d+)\s*学分\s*(?:左右|优先|为主)", folded)
    if preferred_match:
        preferred_credits = int(preferred_match.group(1))

    return {
        "max_credits": max_credits,
        "min_credits": min_credits,
        "preferred_credits": preferred_credits,
        "raw": display_text(folded),
    }


def _implied_prerequisite_paths(targets: Sequence[str], requirements: Dict[str, List[dict]]) -> List[dict]:
    paths: List[dict] = []
    seen: Set[Tuple[str, str]] = set()
    for target in targets:
        queue: deque = deque([(target, [target])])
        visited: Set[str] = {target}
        while queue:
            course_id, path = queue.popleft()
            for group in requirements.get(course_id, []):
                for option in group.get("options", []):
                    if option in visited:
                        continue
                    visited.add(option)
                    new_path = path + [option]
                    key = (target, option)
                    if key not in seen:
                        seen.add(key)
                        paths.append(
                            {
                                "target_course": target,
                                "course_id": option,
                                "path": new_path,
                                "source": "catalog_prerequisite_chain",
                            }
                        )
                    queue.append((option, new_path))
    return sorted(paths, key=lambda item: (item["target_course"], item["course_id"], item["path"]))


def _query_terms(
    course_map: Dict[str, dict],
    interests: Sequence[dict],
    targets: Sequence[dict],
    folded_text: str,
) -> List[str]:
    terms: Set[str] = set(concept_expansion_terms(interests))
    for target in targets:
        course = course_map.get(target["course_id"])
        if not course:
            continue
        terms.update(course_search_aliases(course))
        terms.update(course.get("equivalent_courses", []))
        equivalent_ids = set(course.get("equivalent_courses", []))
        for equivalent_id in equivalent_ids:
            equivalent = course_map.get(equivalent_id)
            if equivalent:
                terms.update(course_search_aliases(equivalent))
    terms.update(tokenize(folded_text))
    return sorted(
        {term for term in terms if not _is_global_noise(term)},
        key=lambda value: (value.casefold(), value),
    )


def _is_global_noise(term: str) -> bool:
    from .text_utils import is_noise_term

    return is_noise_term(term)

