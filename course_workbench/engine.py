"""Recall fusion, conflict validation, deterministic ranking, and coverage gaps."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .indexes import (
    PrereqIndex,
    TextIndex,
    TimeIndex,
    course_matches_interest,
)
from .loader import LoadedData
from .parser import parse_request
from .schedules import DAY_CANONICAL, schedule_matches
from .text_utils import display_text, round_score


DEFAULT_ROUTE_WEIGHTS = {
    "text": 0.45,
    "prereq": 0.30,
    "time": 0.25,
}

DEFAULT_SCORE_WEIGHTS = {
    "preference": 0.42,
    "prerequisite": 0.28,
    "capacity": 0.13,
    "recall": 0.17,
}

CONFLICT_PENALTIES = {
    "PREREQUISITE_UNMET": 0.42,
    "CAPACITY_FULL": 0.45,
    "SCHEDULE_CONFLICT": 0.12,
    "CREDIT_LIMIT_EXCEEDED": 0.08,
    "ALREADY_COMPLETED": 0.35,
}


def route_limit_for_catalog(
    catalog_size: int,
    factor: float = 2.0,
    minimum: int = 5,
    maximum: int = 40,
) -> int:
    """A sub-linear route budget tied to catalogue size."""

    raw = int(math.ceil(math.sqrt(max(1, catalog_size)) * max(0.1, factor)))
    return max(minimum, min(maximum, raw))


def run_engine(
    data: LoadedData,
    *,
    route_limit_factor: float = 2.0,
    min_route_limit: int = 5,
    max_route_limit: int = 40,
    route_weights: Optional[Dict[str, float]] = None,
    score_weights: Optional[Dict[str, float]] = None,
) -> dict:
    route_weights = dict(route_weights or DEFAULT_ROUTE_WEIGHTS)
    score_weights = dict(score_weights or DEFAULT_SCORE_WEIGHTS)

    text_index = TextIndex.build(data.courses)
    prereq_index = PrereqIndex.build(data.courses, data.requirements)
    time_index = TimeIndex.build(data.courses)
    teachers = sorted({course["teacher"] for course in data.courses if course.get("teacher")})
    limit = route_limit_for_catalog(
        len(data.courses), route_limit_factor, min_route_limit, max_route_limit
    )

    request_results: List[dict] = []
    for request in data.requests:
        if request.get("status") == "isolated":
            request_results.append(
                _isolated_result(request, limit, route_weights, score_weights)
            )
            continue
        result = _process_request(
            request,
            data,
            text_index,
            prereq_index,
            time_index,
            teachers,
            limit,
            route_weights,
            score_weights,
        )
        request_results.append(result)

    return {
        "schema_version": "1.0",
        "config": {
            "route_limit_formula": "max(min, min(max, ceil(sqrt(catalog_size) * factor)))",
            "route_limit_factor": route_limit_factor,
            "route_limit": limit,
            "min_route_limit": min_route_limit,
            "max_route_limit": max_route_limit,
            "route_weights": _round_mapping(route_weights),
            "score_weights": _round_mapping(score_weights),
            "conflict_penalties": CONFLICT_PENALTIES,
            "tie_breaker": "final_score desc, course_id asc",
        },
        "index_stats": {
            "text": text_index.stats,
            "prerequisite": prereq_index.stats,
            "time": time_index.stats,
        },
        "requests": request_results,
    }


def _isolated_result(
    request: dict,
    limit: int,
    route_weights: Dict[str, float],
    score_weights: Dict[str, float],
) -> dict:
    return {
        "request_id": request["request_id"],
        "student_id": request["student_id"],
        "status": "isolated",
        "error_codes": list(request.get("error_codes", [1001])),
        "query": {
            "request_id": request["request_id"],
            "student_id": request["student_id"],
            "raw_text": request.get("text", ""),
            "interests": [],
            "interest_terms": [],
            "text_query_terms": [],
            "completed_courses": list(request.get("completed_courses", [])),
            "target_courses": [],
            "explicit_prerequisite_courses": [],
            "implied_prerequisite_requirements": [],
            "time_constraints": [],
            "teacher_preferences": [],
            "credit_constraints": {},
            "constraints": [],
            "flags": [],
            "has_completed_info": False,
        },
        "route_recall": {
            route: {
                "limit": limit,
                "matched_count": 0,
                "selected_count": 0,
                "truncated_count": 0,
                "truncation_occurred": False,
                "max_score": 0.0,
                "candidates": [],
            }
            for route in ("text", "prereq", "time")
        },
        "candidates": [],
        "coverage": {
            "demand_elements": [],
            "covered_elements": [],
            "gaps": [],
            "candidate_count": 0,
            "status": "isolated",
            "summary": "请求文本为空，按业务错误码 1001 隔离，未生成候选。",
        },
        "weights": {
            "route_weights": _round_mapping(route_weights),
            "score_weights": _round_mapping(score_weights),
        },
    }


def _process_request(
    request: dict,
    data: LoadedData,
    text_index: TextIndex,
    prereq_index: PrereqIndex,
    time_index: TimeIndex,
    teachers: Sequence[str],
    limit: int,
    route_weights: Dict[str, float],
    score_weights: Dict[str, float],
) -> dict:
    query = parse_request(request, data.course_map, data.requirements, teachers)
    text_route = _recall_text(query, text_index, limit)
    prereq_route = _recall_prereq(query, prereq_index, limit)
    time_route = _recall_time(query, time_index, data.course_map, limit)

    route_recalls = {
        "text": text_route,
        "prereq": prereq_route,
        "time": time_route,
    }
    merged = _merge_routes(route_recalls)

    candidates: List[dict] = []
    for course_id in sorted(merged):
        candidates.append(
            _score_candidate(
                course_id,
                merged[course_id],
                query,
                data.course_map[course_id],
                prereq_index,
                route_weights,
                score_weights,
            )
        )
    candidates.sort(key=lambda item: (-item["final_score"], item["course_id"]))
    for rank, candidate in enumerate(candidates, start=1):
        candidate["rank"] = rank

    coverage = _coverage_report(query, candidates, data.course_map, prereq_index)
    return {
        "request_id": request["request_id"],
        "student_id": request["student_id"],
        "status": request.get("status", "ready"),
        "error_codes": [],
        "query": query,
        "route_recall": {
            route: _route_report(recall)
            for route, recall in route_recalls.items()
        },
        "candidates": candidates,
        "coverage": coverage,
        "weights": {
            "route_weights": _round_mapping(route_weights),
            "score_weights": _round_mapping(score_weights),
        },
    }


def _recall_text(query: dict, text_index: TextIndex, limit: int) -> dict:
    results = text_index.search(query.get("text_query_terms", []))
    matched_count = len(results)
    max_score = max((item["score"] for item in results), default=0.0)
    for item in results:
        item["normalized_score"] = round_score(item["score"] / max_score) if max_score else 0.0
    selected = results[:limit]
    return {
        "limit": limit,
        "matched_count": matched_count,
        "selected_count": len(selected),
        "truncated_count": max(0, matched_count - len(selected)),
        "max_score": round_score(max_score),
        "candidates": [
            {
                "course_id": item["course_id"],
                "route_score": item["score"],
                "normalized_score": item["normalized_score"],
                "evidence": {
                    "matched_terms": item["matched_terms"],
                    "matched_fields": item["fields"],
                    "score": item["score"],
                },
            }
            for item in selected
        ],
    }


def _recall_prereq(query: dict, prereq_index: PrereqIndex, limit: int) -> dict:
    accumulators: Dict[str, dict] = {}
    targets = [item["course_id"] for item in query.get("target_courses", [])]
    for course_id, evidence in prereq_index.target_match_paths(targets).items():
        accumulators.setdefault(
            course_id,
            {"course_id": course_id, "score": 0.0, "evidence": []},
        )
        accumulators[course_id]["score"] = max(
            accumulators[course_id]["score"],
            1.0 if evidence["match_type"] == "target" else 0.92,
        )
        accumulators[course_id]["evidence"].append(evidence)

    source_courses = set(query.get("completed_courses", []))
    source_courses.update(
        item["course_id"] for item in query.get("explicit_prerequisite_courses", [])
    )
    dependency_paths = prereq_index.dependency_paths_from(source_courses)
    for course_id, evidence in dependency_paths.items():
        if course_id not in prereq_index.course_map:
            continue
        accumulators.setdefault(
            course_id,
            {"course_id": course_id, "score": 0.0, "evidence": []},
        )
        depth = max(1, int(evidence.get("depth", 1)))
        score = max(0.30, 0.78 * (0.72 ** (depth - 1)))
        accumulators[course_id]["score"] = max(accumulators[course_id]["score"], score)
        accumulators[course_id]["evidence"].append(
            {
                **evidence,
                "match_type": "unlocked_by_completed",
            }
        )

    results = sorted(
        accumulators.values(),
        key=lambda item: (-item["score"], item["course_id"]),
    )
    for item in results:
        item["evidence"].sort(
            key=lambda evidence: (
                evidence.get("match_type", ""),
                evidence.get("relation_path", []),
                evidence.get("target_course", ""),
                evidence.get("source_completed", ""),
            )
        )
        item["score"] = round_score(item["score"])
        item["normalized_score"] = item["score"]
    matched_count = len(results)
    selected = results[:limit]
    return {
        "limit": limit,
        "matched_count": matched_count,
        "selected_count": len(selected),
        "truncated_count": max(0, matched_count - len(selected)),
        "max_score": round_score(max((item["score"] for item in results), default=0.0)),
        "candidates": [
            {
                "course_id": item["course_id"],
                "route_score": item["score"],
                "normalized_score": item["normalized_score"],
                "evidence": item["evidence"],
            }
            for item in selected
        ],
    }


def _recall_time(query: dict, time_index: TimeIndex, course_map: Dict[str, dict], limit: int) -> dict:
    results = time_index.search(query, course_map)
    matched_count = len(results)
    selected = results[:limit]
    return {
        "limit": limit,
        "matched_count": matched_count,
        "selected_count": len(selected),
        "truncated_count": max(0, matched_count - len(selected)),
        "max_score": round_score(max((item["score"] for item in results), default=0.0)),
        "candidates": [
            {
                "course_id": item["course_id"],
                "route_score": item["score"],
                "normalized_score": item["score"],
                "evidence": {
                    "matched_constraints": item.get("matched_constraints", []),
                    "teacher_matches": item.get("teacher_matches", []),
                    "schedule_buckets": item.get("schedule_buckets", []),
                    "hard_conflicts": item.get("hard_conflicts", []),
                },
            }
            for item in selected
        ],
    }


def _merge_routes(route_recalls: Dict[str, dict]) -> Dict[str, dict]:
    merged: Dict[str, dict] = {}
    for route in ("text", "prereq", "time"):
        recall = route_recalls[route]
        for item in recall["candidates"]:
            course_id = item["course_id"]
            entry = merged.setdefault(
                course_id,
                {
                    "course_id": course_id,
                    "sources": [],
                    "route_scores": {},
                    "route_evidence": {},
                },
            )
            entry["sources"].append(route)
            entry["route_scores"][route] = item["normalized_score"]
            entry["route_evidence"][route] = item["evidence"]
    for entry in merged.values():
        entry["sources"] = sorted(entry["sources"])
        entry["route_scores"] = {
            route: round_score(score) for route, score in sorted(entry["route_scores"].items())
        }
    return merged


def _score_candidate(
    course_id: str,
    merged_entry: dict,
    query: dict,
    course: dict,
    prereq_index: PrereqIndex,
    route_weights: Dict[str, float],
    score_weights: Dict[str, float],
) -> dict:
    completed = query.get("completed_courses", [])
    satisfaction = prereq_index.satisfaction(course_id, completed)

    interest_fit, interest_matches = _interest_fit(course, query)
    target_fit, target_match = _target_fit(course_id, query, prereq_index)
    time_fit, time_state = _time_fit(course, query)
    credit_fit, credit_ok = _credit_fit(course, query)
    teacher_fit, teacher_match = _teacher_fit(course, query)

    preference_match = (
        0.45 * interest_fit
        + 0.20 * target_fit
        + 0.15 * time_fit
        + 0.10 * credit_fit
        + 0.10 * teacher_fit
    )

    capacity = max(0, int(course.get("capacity", 0)))
    enrolled = max(0, int(course.get("enrolled", 0)))
    remaining = max(0, capacity - enrolled)
    capacity_fit = remaining / capacity if capacity else 0.0

    active_weights = sum(
        route_weights.get(route, 0.0) for route in merged_entry["sources"]
    )
    route_component = (
        sum(
            route_weights.get(route, 0.0) * merged_entry["route_scores"].get(route, 0.0)
            for route in merged_entry["sources"]
        )
        / active_weights
        if active_weights
        else 0.0
    )

    conflicts: List[dict] = []
    penalty = 0.0
    if not satisfaction["satisfied"]:
        missing_groups = [
            group for group in satisfaction["groups"] if not group["satisfied"]
        ]
        missing_options = sorted(
            {
                option
                for group in missing_groups
                for option in group.get("missing_options", [])
            }
        )
        conflicts.append(
            {
                "type": "PREREQUISITE_UNMET",
                "reason": (
                    "存在未满足的先修组："
                    + "；".join(
                        f"{group['group_id']} 缺 "
                        + "、".join(group.get("missing_options", []))
                        for group in missing_groups
                    )
                ),
                "missing_courses": missing_options,
                "groups": [group["group_id"] for group in missing_groups],
            }
        )
        penalty += CONFLICT_PENALTIES["PREREQUISITE_UNMET"]
        penalty += 0.10 * (1.0 - satisfaction["fit"])
    if remaining <= 0:
        conflicts.append(
            {
                "type": "CAPACITY_FULL",
                "reason": f"容量已满（{enrolled}/{capacity}），仍保留候选并降级。",
                "enrolled": enrolled,
                "capacity": capacity,
            }
        )
        penalty += CONFLICT_PENALTIES["CAPACITY_FULL"]
    if time_state.get("schedule_conflict"):
        conflicts.append(
            {
                "type": "SCHEDULE_CONFLICT",
                "reason": time_state["schedule_conflict"],
                "conflicting_constraints": time_state.get("conflicting_constraints", []),
            }
        )
        penalty += CONFLICT_PENALTIES["SCHEDULE_CONFLICT"]
    if not credit_ok:
        conflicts.append(
            {
                "type": "CREDIT_LIMIT_EXCEEDED",
                "reason": (
                    f"课程 {course.get('credits')} 学分超过请求上限 "
                    f"{query.get('credit_constraints', {}).get('max_credits')} 学分。"
                ),
            }
        )
        penalty += CONFLICT_PENALTIES["CREDIT_LIMIT_EXCEEDED"]
    if course_id in set(completed) or course_id in prereq_index.expand_completed(completed):
        conflicts.append(
            {
                "type": "ALREADY_COMPLETED",
                "reason": "该课程或等价课程已在已修记录中，仅保留作完整性说明。",
            }
        )
        penalty += CONFLICT_PENALTIES["ALREADY_COMPLETED"]

    route_contribution = {
        route: {
            "weight": round_score(route_weights.get(route, 0.0)),
            "normalized_route_score": round_score(merged_entry["route_scores"].get(route, 0.0)),
            "weighted_contribution": round_score(
                route_weights.get(route, 0.0) * merged_entry["route_scores"].get(route, 0.0)
            ),
            "recalled": route in merged_entry["sources"],
        }
        for route in ("text", "prereq", "time")
    }

    final_score = (
        score_weights["preference"] * preference_match
        + score_weights["prerequisite"] * satisfaction["fit"]
        + score_weights["capacity"] * capacity_fit
        + score_weights["recall"] * route_component
        - penalty
    )
    final_score = round_score(final_score)

    route_evidence = {}
    if "text" in merged_entry["route_evidence"]:
        route_evidence["text"] = merged_entry["route_evidence"]["text"]
    if "prereq" in merged_entry["route_evidence"]:
        route_evidence["prereq"] = merged_entry["route_evidence"]["prereq"]
    if "time" in merged_entry["route_evidence"]:
        route_evidence["time"] = merged_entry["route_evidence"]["time"]

    return {
        "course_id": course_id,
        "name": course.get("name"),
        "teacher": course.get("teacher"),
        "credits": course.get("credits"),
        "schedule": course.get("schedule", []),
        "capacity": {
            "total": capacity,
            "enrolled": enrolled,
            "remaining": remaining,
            "remaining_ratio": round_score(capacity_fit),
        },
        "route_sources": list(merged_entry["sources"]),
        "route_evidence": route_evidence,
        "route_contributions": route_contribution,
        "preference_detail": {
            "interest_fit": round_score(interest_fit),
            "interest_matches": interest_matches,
            "target_fit": round_score(target_fit),
            "target_match": target_match,
            "time_fit": round_score(time_fit),
            "time_state": time_state,
            "credit_fit": round_score(credit_fit),
            "credit_ok": credit_ok,
            "teacher_fit": round_score(teacher_fit),
            "teacher_match": teacher_match,
        },
        "prerequisite": {
            **satisfaction,
            "fit": round_score(satisfaction["fit"]),
        },
        "score_breakdown": {
            "preference_match": round_score(preference_match),
            "prerequisite_fit": round_score(satisfaction["fit"]),
            "capacity_fit": round_score(capacity_fit),
            "recall_component": round_score(route_component),
            "conflict_penalty": round_score(penalty),
            "final_score": final_score,
        },
        "conflicts": conflicts,
        "conflict_flagged": bool(conflicts),
        "conflict_disposition": "downgraded_not_filtered" if conflicts else "no_conflict",
        "final_score": final_score,
    }


def _interest_fit(course: dict, query: dict) -> Tuple[float, List[str]]:
    interests = query.get("interests", [])
    if not interests:
        return 0.5, []
    matches = [
        item["canonical"] for item in interests
        if course_matches_interest(course, item)
    ]
    return len(matches) / len(interests), sorted(matches)


def _target_fit(course_id: str, query: dict, prereq_index: PrereqIndex) -> Tuple[float, Optional[dict]]:
    targets = [item["course_id"] for item in query.get("target_courses", [])]
    if not targets:
        return 0.5, None
    target_paths = prereq_index.target_match_paths(targets)
    return (1.0, target_paths.get(course_id)) if course_id in target_paths else (0.0, None)


def _time_fit(course: dict, query: dict) -> Tuple[float, dict]:
    constraints = query.get("time_constraints", [])
    if not constraints:
        return 0.5, {"has_constraints": False}
    preferred = [item for item in constraints if item.get("kind") == "prefer"]
    excluded = [item for item in constraints if item.get("kind") == "avoid"]
    slots = course.get("schedule", [])
    conflicting = [
        item for item in excluded
        if schedule_matches(
            slots,
            day=item.get("day"),
            day_set=item.get("day_set"),
            period=item.get("period"),
        )
    ]
    if conflicting:
        return 0.0, {
            "has_constraints": True,
            "schedule_conflict": "课程时段落在请求明确避开的时段。",
            "conflicting_constraints": conflicting,
        }
    if preferred:
        matches = [
            item for item in preferred
            if schedule_matches(
                slots,
                day=item.get("day"),
                day_set=item.get("day_set"),
                period=item.get("period"),
            )
        ]
        return len(matches) / len(preferred), {
            "has_constraints": True,
            "matched_constraints": matches,
        }
    return 1.0, {"has_constraints": True, "honors_exclusions": True}


def _credit_fit(course: dict, query: dict) -> Tuple[float, bool]:
    constraints = query.get("credit_constraints", {})
    upper = constraints.get("max_credits")
    lower = constraints.get("min_credits")
    credits = int(course.get("credits", 0))
    ok = True
    if upper is not None and credits > int(upper):
        ok = False
    if lower is not None and credits < int(lower):
        ok = False
    if upper is None and lower is None:
        return 0.5, True
    return (1.0 if ok else 0.0), ok


def _teacher_fit(course: dict, query: dict) -> Tuple[float, List[str]]:
    preferences = [item["teacher"] for item in query.get("teacher_preferences", [])]
    if not preferences:
        return 0.5, []
    matches = sorted(
        {
            teacher for teacher in preferences
            if display_text(course.get("teacher")) == teacher
        }
    )
    return (1.0 if matches else 0.0), matches


def _coverage_report(
    query: dict,
    candidates: Sequence[dict],
    course_map: Dict[str, dict],
    prereq_index: PrereqIndex,
) -> dict:
    elements: List[dict] = []
    for interest in query.get("interests", []):
        matched_ids = [
            candidate["course_id"] for candidate in candidates
            if course_matches_interest(course_map[candidate["course_id"]], interest)
        ]
        elements.append(
            _coverage_element(
                interest["constraint_id"],
                "interest",
                interest["canonical"],
                matched_ids,
                f"兴趣方向：{interest['canonical']}",
            )
        )

    candidate_ids = {candidate["course_id"] for candidate in candidates}
    target_paths = prereq_index.target_match_paths(
        [item["course_id"] for item in query.get("target_courses", [])]
    )
    for target in query.get("target_courses", []):
        matched_ids = sorted(
            cid for cid, evidence in target_paths.items()
            if cid in candidate_ids and evidence.get("target_course") == target["course_id"]
        )
        elements.append(
            _coverage_element(
                _target_constraint_id(query, target["course_id"]),
                "target_course",
                target["course_id"],
                matched_ids,
                f"目标课程：{target.get('name', target['course_id'])}",
            )
        )

    for constraint in query.get("time_constraints", []):
        kind = constraint.get("kind")
        if kind == "prefer":
            matched_ids = [
                candidate["course_id"] for candidate in candidates
                if schedule_matches(
                    course_map[candidate["course_id"]].get("schedule", []),
                    day=constraint.get("day"),
                    day_set=constraint.get("day_set"),
                    period=constraint.get("period"),
                )
            ]
            value = _time_value(constraint)
            elements.append(
                _coverage_element(
                    constraint.get("constraint_id") or _constraint_id(query, "time_preference", value),
                    "time_preference",
                    value,
                    matched_ids,
                    f"偏好时段：{value}",
                )
            )
        elif kind == "avoid":
            matched_ids = [
                candidate["course_id"] for candidate in candidates
                if not schedule_matches(
                    course_map[candidate["course_id"]].get("schedule", []),
                    day=constraint.get("day"),
                    day_set=constraint.get("day_set"),
                    period=constraint.get("period"),
                )
            ]
            value = _time_value(constraint)
            elements.append(
                _coverage_element(
                    constraint.get("constraint_id") or _constraint_id(query, "time_exclusion", value),
                    "time_exclusion",
                    value,
                    matched_ids,
                    f"避开时段：{value}",
                )
            )

    upper = query.get("credit_constraints", {}).get("max_credits")
    if upper is not None:
        matched_ids = [
            candidate["course_id"] for candidate in candidates
            if int(course_map[candidate["course_id"]].get("credits", 0)) <= int(upper)
        ]
        elements.append(
            _coverage_element(
                _constraint_id(query, "credit_limit", f"max:{upper}"),
                "credit_limit",
                f"不超过{upper}学分",
                matched_ids,
                f"学分上限：{upper}",
            )
        )
    lower = query.get("credit_constraints", {}).get("min_credits")
    if lower is not None:
        matched_ids = [
            candidate["course_id"] for candidate in candidates
            if int(course_map[candidate["course_id"]].get("credits", 0)) >= int(lower)
        ]
        elements.append(
            _coverage_element(
                _constraint_id(query, "credit_limit", f"min:{lower}"),
                "credit_limit",
                f"至少{lower}学分",
                matched_ids,
                f"学分下限：{lower}",
            )
        )

    for teacher in query.get("teacher_preferences", []):
        matched_ids = [
            candidate["course_id"] for candidate in candidates
            if display_text(course_map[candidate["course_id"]].get("teacher")) == teacher["teacher"]
        ]
        elements.append(
            _coverage_element(
                teacher["constraint_id"],
                "teacher_preference",
                teacher["teacher"],
                matched_ids,
                f"教师偏好：{teacher['teacher']}",
            )
        )

    for prereq in query.get("explicit_prerequisite_courses", []):
        matched_ids = [
            candidate["course_id"] for candidate in candidates
            if _candidate_uses_course(candidate, prereq["course_id"])
        ]
        elements.append(
            _coverage_element(
                _constraint_id(query, "prerequisite_explicit", prereq["course_id"]),
                "prerequisite_explicit",
                prereq["course_id"],
                matched_ids,
                f"显式先修线索：{prereq.get('name', prereq['course_id'])}",
            )
        )

    gaps = [element for element in elements if not element["covered"]]
    covered = [element for element in elements if element["covered"]]
    if not elements:
        status = "no_demand_elements"
        summary = "请求没有可核验的兴趣或约束要素。"
    elif not candidates:
        status = "no_candidates"
        summary = "没有召回任何候选，全部需求要素未覆盖。"
    elif gaps:
        status = "partial"
        summary = f"发现 {len(gaps)} 个需求要素没有任何候选覆盖。"
    else:
        status = "complete"
        summary = "全部需求要素至少有一个候选覆盖。"
    return {
        "demand_elements": elements,
        "covered_elements": covered,
        "gaps": gaps,
        "candidate_count": len(candidates),
        "status": status,
        "summary": summary,
    }


def _coverage_element(
    element_id: str,
    element_type: str,
    value: str,
    matched_ids: Sequence[str],
    description: str,
) -> dict:
    unique_ids = sorted(set(matched_ids))
    return {
        "element_id": element_id,
        "type": element_type,
        "value": value,
        "description": description,
        "covered": bool(unique_ids),
        "matched_candidate_ids": unique_ids,
        "matched_candidate_count": len(unique_ids),
        "reason": "" if unique_ids else "没有任何召回候选命中该要素。",
    }


def _candidate_uses_course(candidate: dict, course_id: str) -> bool:
    for evidence in candidate.get("route_evidence", {}).get("prereq", []):
        if course_id in evidence.get("relation_path", []):
            return True
        if evidence.get("source_completed") == course_id:
            return True
        if course_id in evidence.get("completed_options", []):
            return True
    for group in candidate.get("prerequisite", {}).get("groups", []):
        if course_id in group.get("completed_options", []):
            return True
    return False


def _time_value(constraint: dict) -> str:
    pieces = []
    if constraint.get("day_set"):
        pieces.append(str(constraint["day_set"]))
    if constraint.get("day"):
        pieces.append(str(constraint["day"]))
    if constraint.get("period"):
        pieces.append(str(constraint["period"]))
    return " ".join(pieces) or str(constraint.get("raw", "时段"))


def _constraint_id(query: dict, constraint_type: str, value: str) -> str:
    for constraint in query.get("constraints", []):
        if constraint.get("type") != constraint_type:
            continue
        if constraint.get("value") == value:
            return str(constraint.get("constraint_id"))
        if constraint_type == "time_preference" and constraint.get("kind") == "prefer":
            compare = _time_value(constraint)
            if compare == value:
                return str(constraint.get("constraint_id"))
        if constraint_type == "time_exclusion" and constraint.get("kind") == "avoid":
            compare = _time_value(constraint)
            if compare == value:
                return str(constraint.get("constraint_id"))
    return f"{constraint_type}:{value}"


def _target_constraint_id(query: dict, course_id: str) -> str:
    for constraint in query.get("constraints", []):
        if constraint.get("type") == "target_course" and constraint.get("value") == course_id:
            return str(constraint.get("constraint_id"))
    return f"TARGET:{course_id}"


def _route_report(recall: dict) -> dict:
    return {
        "limit": recall["limit"],
        "matched_count": recall["matched_count"],
        "selected_count": recall["selected_count"],
        "truncated_count": recall["truncated_count"],
        "truncation_occurred": recall["truncated_count"] > 0,
        "max_score": recall.get("max_score", 0.0),
        "candidates": list(recall.get("candidates", [])),
    }


def _round_mapping(mapping: Dict[str, float]) -> Dict[str, float]:
    return {key: round_score(value) for key, value in sorted(mapping.items())}

