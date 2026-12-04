"""Three deterministic recall indexes: text, prerequisite graph, and timetable."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .loader import course_search_aliases
from .schedules import period_for_time, schedule_label, schedule_matches
from .taxonomy import INTEREST_CONCEPTS, concept_for_course_text
from .text_utils import (
    display_text,
    inverse_document_frequency,
    normalize_text,
    round_score,
    tokenize,
    unique_sorted,
)


FIELD_WEIGHTS = {
    "course_id": 4.0,
    "name": 3.4,
    "aliases": 3.0,
    "keywords": 2.5,
    "primary_concept": 2.5,
    "category": 1.8,
    "description": 1.0,
}


@dataclass
class TextIndex:
    postings: Dict[str, Dict[str, dict]]
    course_tokens: Dict[str, List[str]]
    document_count: int
    stats: dict = field(default_factory=dict)

    @classmethod
    def build(cls, courses: Sequence[dict]) -> "TextIndex":
        postings: Dict[str, Dict[str, dict]] = defaultdict(dict)
        course_tokens: Dict[str, List[str]] = {}
        for course in sorted(courses, key=lambda item: item["course_id"]):
            course_id = course["course_id"]
            fields: Dict[str, str] = {
                "course_id": course_id,
                "name": display_text(course.get("name")),
                "aliases": " ".join(course.get("aliases", [])),
                "keywords": " ".join(course.get("keywords", [])),
                "primary_concept": display_text(course.get("primary_concept")),
                "category": display_text(course.get("category")),
                "description": display_text(course.get("description")),
            }
            tokens: List[str] = []
            token_surfaces: Dict[str, List[str]] = {}
            for field_name, field_text in fields.items():
                field_tokens = tokenize(field_text)
                # Keep exact aliases as terms too (helpful for mixed-language
                # names such as "ML入门" or course codes).
                if field_name == "course_id":
                    field_tokens.append(normalize_text(course_id))
                if field_name == "aliases":
                    for alias in course.get("aliases", []):
                        exact = normalize_text(alias)
                        if exact and " " not in exact:
                            field_tokens.append(exact)
                tokens.extend(field_tokens)
                for token in field_tokens:
                    token_surfaces.setdefault(token, [])
                    if field_text:
                        token_surfaces[token].append(display_text(field_text))

            course_tokens[course_id] = sorted(set(tokens))
            for token, surfaces in token_surfaces.items():
                entry = postings[token].setdefault(
                    course_id,
                    {"fields": [], "tf": 0, "field_texts": []},
                )
                entry["fields"].append(field_name)
                entry["tf"] += 1
                entry["field_texts"].append(surfaces[0] if surfaces else token)

        document_count = len(courses)
        stats = {
            "documents": document_count,
            "terms": len(postings),
            "postings": sum(len(entries) for entries in postings.values()),
        }
        return cls(dict(postings), course_tokens, document_count, stats)

    def search(self, query_terms: Sequence[str]) -> List[dict]:
        """Return every matching course with per-term evidence and raw score."""

        expanded: Set[str] = set()
        source_terms: Dict[str, List[str]] = {}
        for query_term in query_terms:
            normalized = normalize_text(query_term)
            if not normalized:
                continue
            terms = tokenize(normalized)
            if " " not in normalized:
                terms.append(normalized)
            for term in sorted(set(terms)):
                expanded.add(term)
                source_terms.setdefault(term, []).append(display_text(query_term))

        accumulators: Dict[str, dict] = {}
        for term in sorted(expanded):
            entries = self.postings.get(term)
            if not entries:
                continue
            idf = inverse_document_frequency(self.document_count, len(entries))
            for course_id, posting in sorted(entries.items()):
                acc = accumulators.setdefault(
                    course_id,
                    {"course_id": course_id, "score": 0.0, "matched_terms": [], "fields": []},
                )
                field_best = max(FIELD_WEIGHTS.get(name, 1.0) for name in posting["fields"])
                contribution = idf * field_best * min(int(posting["tf"]), 3)
                acc["score"] += contribution
                for matched_token in sorted({term} | set(source_terms.get(term, []))):
                    if matched_token not in acc["matched_terms"]:
                        acc["matched_terms"].append(matched_token)
                for field_name in posting["fields"]:
                    if field_name not in acc["fields"]:
                        acc["fields"].append(field_name)

        results = []
        for acc in accumulators.values():
            acc["score"] = round_score(acc["score"])
            acc["matched_terms"] = sorted(acc["matched_terms"], key=lambda value: (value.casefold(), value))
            acc["fields"] = sorted(acc["fields"])
            results.append(acc)
        results.sort(key=lambda item: (-item["score"], item["course_id"]))
        return results


@dataclass
class PrereqIndex:
    course_map: Dict[str, dict]
    requirements: Dict[str, List[dict]]
    direct_dependents: Dict[str, List[str]]
    equivalent_groups: Dict[str, List[str]]
    ancestor_cache: Dict[str, List[dict]] = field(default_factory=dict)
    stats: dict = field(default_factory=dict)

    @classmethod
    def build(cls, courses: Sequence[dict], requirements: Dict[str, List[dict]]) -> "PrereqIndex":
        course_map = {course["course_id"]: course for course in courses}
        direct_dependents: Dict[str, List[str]] = defaultdict(list)
        for course_id in sorted(course_map):
            for group in requirements.get(course_id, []):
                for option in group.get("options", []):
                    if option in course_map:
                        direct_dependents[option].append(course_id)
        for option in direct_dependents:
            direct_dependents[option] = sorted(set(direct_dependents[option]))

        equivalence = _build_equivalence_groups(course_map)
        stats = {
            "courses": len(course_map),
            "requirement_groups": sum(len(groups) for groups in requirements.values()),
            "dependency_edges": sum(len(values) for values in direct_dependents.values()),
            "equivalence_groups": sum(1 for values in equivalence.values() if len(values) > 1),
        }
        return cls(course_map, requirements, dict(direct_dependents), equivalence, {}, stats)

    def equivalent_ids(self, course_id: str) -> List[str]:
        return list(self.equivalent_groups.get(course_id, [course_id]))

    def expand_completed(self, completed: Iterable[str]) -> Set[str]:
        expanded: Set[str] = set()
        for course_id in completed:
            expanded.update(self.equivalent_ids(course_id))
        return expanded

    def ancestor_paths(self, course_id: str) -> List[dict]:
        if course_id in self.ancestor_cache:
            return list(self.ancestor_cache[course_id])
        queue: deque = deque([(course_id, [course_id])])
        visited: Set[str] = {course_id}
        paths: List[dict] = []
        while queue:
            current, path = queue.popleft()
            for group in self.requirements.get(current, []):
                for option in group.get("options", []):
                    if option in visited:
                        continue
                    visited.add(option)
                    next_path = path + [option]
                    paths.append(
                        {
                            "course_id": option,
                            "path": next_path,
                            "group_id": group.get("group_id"),
                            "via_options": list(group.get("options", [])),
                        }
                    )
                    queue.append((option, next_path))
        paths.sort(key=lambda item: (len(item["path"]), item["path"], item["course_id"]))
        self.ancestor_cache[course_id] = paths
        return list(paths)

    def dependency_paths_from(self, source_ids: Iterable[str]) -> Dict[str, dict]:
        """Courses reachable downstream from completed or explicit sources."""

        result: Dict[str, dict] = {}
        for source in sorted(set(source_ids)):
            equivalent_sources = self.equivalent_ids(source)
            queue: deque = deque([(source, [source], 1)])
            visited: Set[str] = {source}
            while queue:
                current, path, depth = queue.popleft()
                dependents: List[Tuple[str, str]] = []
                for option in equivalent_sources if current == source else [current]:
                    for dependent in self.direct_dependents.get(option, []):
                        dependents.append((dependent, option))
                for dependent, via_option in sorted(dependents):
                    if dependent in visited or dependent == source:
                        continue
                    visited.add(dependent)
                    next_path = path + ([via_option] if via_option != current else []) + [dependent]
                    if dependent not in result:
                        result[dependent] = {
                            "course_id": dependent,
                            "source_completed": source,
                            "relation_path": next_path,
                            "depth": depth,
                            "via_equivalent": current == source and via_option != source,
                        }
                    queue.append((dependent, next_path, depth + 1))
        return result

    def satisfaction(self, course_id: str, completed: Iterable[str]) -> dict:
        expanded = self.expand_completed(completed)
        groups = self.requirements.get(course_id, [])
        group_results: List[dict] = []
        satisfied_count = 0

        chain_cache: Dict[str, Tuple[bool, List[str], List[str]]] = {}

        def chain_check(option: str, visiting: Tuple[str, ...] = ()) -> Tuple[bool, List[str], List[str]]:
            if option in chain_cache:
                return chain_cache[option]
            if option in visiting:
                return False, [option], [option]
            if option not in expanded:
                result = (False, [option], [option])
                chain_cache[option] = result
                return result
            option_groups = self.requirements.get(option, [])
            gap_courses: List[str] = []
            gap_paths: List[str] = []
            for option_group in option_groups:
                group_satisfied = False
                group_gaps: List[str] = []
                group_paths: List[str] = []
                for nested in option_group.get("options", []):
                    ok, nested_gaps, nested_paths = chain_check(nested, visiting + (option,))
                    if ok:
                        group_satisfied = True
                        break
                    group_gaps.extend(nested_gaps)
                    group_paths.extend(nested_paths)
                if not group_satisfied:
                    gap_courses.extend(group_gaps)
                    gap_paths.extend(
                        [f"{option}->{path}" for path in group_paths]
                        or [f"{option}->{option_group.get('group_id')}"]
                    )
            result = (
                len(gap_courses) == 0,
                sorted(set(gap_courses)),
                sorted(set(gap_paths)),
            )
            chain_cache[option] = result
            return result

        for group in groups:
            options = list(group.get("options", []))
            completed_options = sorted(option for option in options if option in expanded)
            chain_ok_options: List[str] = []
            missing_options: List[str] = []
            missing_chain_courses: List[str] = []
            missing_chain_paths: List[str] = []
            option_details: List[dict] = []
            for option in options:
                ok, gaps, paths = chain_check(option)
                option_details.append(
                    {
                        "course_id": option,
                        "completed_or_equivalent": option in expanded,
                        "chain_satisfied": ok,
                        "missing_chain_courses": gaps,
                        "missing_chain_paths": paths,
                    }
                )
                if ok:
                    chain_ok_options.append(option)
                else:
                    missing_options.append(option)
                    missing_chain_courses.extend(gaps)
                    missing_chain_paths.extend(paths)
            satisfied = bool(chain_ok_options)
            if satisfied:
                satisfied_count += 1
            group_results.append(
                {
                    "group_id": group.get("group_id"),
                    "options": options,
                    "kind": group.get("kind"),
                    "satisfied": satisfied,
                    "completed_options": completed_options,
                    "chain_satisfied_options": sorted(chain_ok_options),
                    "missing_options": sorted(set(missing_options)),
                    "missing_chain_courses": sorted(set(missing_chain_courses)),
                    "missing_chain_paths": sorted(set(missing_chain_paths)),
                    "option_details": option_details,
                    "note": group.get("note", ""),
                }
            )
        total = len(group_results)
        fit = 1.0 if total == 0 else satisfied_count / total
        return {
            "satisfied": total == 0 or satisfied_count == total,
            "satisfied_group_count": satisfied_count,
            "total_group_count": total,
            "fit": round_score(fit),
            "groups": group_results,
            "missing_chain_courses": sorted(
                {
                    missing
                    for group in group_results
                    for missing in group.get("missing_chain_courses", [])
                }
            ),
            "ancestor_paths": self.ancestor_paths(course_id),
        }

    def target_match_paths(self, targets: Iterable[str]) -> Dict[str, dict]:
        result: Dict[str, dict] = {}
        for target in sorted(set(targets)):
            if target not in self.course_map:
                continue
            result.setdefault(
                target,
                {
                    "course_id": target,
                    "target_course": target,
                    "relation_path": [target],
                    "match_type": "target",
                },
            )
            for equivalent in self.equivalent_ids(target):
                if equivalent == target:
                    continue
                result.setdefault(
                    equivalent,
                    {
                        "course_id": equivalent,
                        "target_course": target,
                        "relation_path": [target, "等价", equivalent],
                        "match_type": "target_equivalent",
                    },
                )
        return result


@dataclass
class TimeIndex:
    by_teacher: Dict[str, List[str]]
    by_day: Dict[str, List[str]]
    by_period: Dict[str, List[str]]
    by_bucket: Dict[str, List[str]]
    course_slots: Dict[str, List[dict]]
    stats: dict = field(default_factory=dict)

    @classmethod
    def build(cls, courses: Sequence[dict]) -> "TimeIndex":
        by_teacher: Dict[str, List[str]] = defaultdict(list)
        by_day: Dict[str, List[str]] = defaultdict(list)
        by_period: Dict[str, List[str]] = defaultdict(list)
        by_bucket: Dict[str, List[str]] = defaultdict(list)
        course_slots: Dict[str, List[dict]] = {}
        for course in sorted(courses, key=lambda item: item["course_id"]):
            course_id = course["course_id"]
            teacher = display_text(course.get("teacher"))
            slots = list(course.get("schedule", []))
            course_slots[course_id] = slots
            by_teacher[teacher].append(course_id)
            for slot in slots:
                day = str(slot.get("day"))
                period = str(slot.get("period"))
                bucket = f"{day}|{period}"
                by_day[day].append(course_id)
                by_period[period].append(course_id)
                by_bucket[bucket].append(course_id)
        for mapping in (by_teacher, by_day, by_period, by_bucket):
            for key in mapping:
                mapping[key] = sorted(set(mapping[key]))
        stats = {
            "teachers": len(by_teacher),
            "day_buckets": len(by_day),
            "period_buckets": len(by_period),
            "time_buckets": len(by_bucket),
            "scheduled_courses": len(course_slots),
        }
        return cls(
            dict(by_teacher), dict(by_day), dict(by_period), dict(by_bucket),
            course_slots, stats,
        )

    def search(self, query: dict, course_map: Dict[str, dict]) -> List[dict]:
        preferred = [
            item for item in query.get("time_constraints", [])
            if item.get("kind") == "prefer"
        ]
        excluded = [
            item for item in query.get("time_constraints", [])
            if item.get("kind") == "avoid"
        ]
        teacher_preferences = [
            item["teacher"] for item in query.get("teacher_preferences", [])
        ]

        if not preferred and not excluded and not teacher_preferences:
            return []

        candidate_ids: Set[str] = set(course_map)
        if teacher_preferences:
            allowed = set()
            for teacher in teacher_preferences:
                allowed.update(self.by_teacher.get(teacher, []))
            candidate_ids.intersection_update(allowed)

        if preferred:
            allowed = set()
            for constraint in preferred:
                allowed.update(
                    self._ids_for_time_constraint(constraint)
                )
            candidate_ids.intersection_update(allowed)

        results: List[dict] = []
        for course_id in sorted(candidate_ids):
            slots = self.course_slots.get(course_id, [])
            matched: List[dict] = []
            for constraint in preferred:
                if schedule_matches(
                    slots,
                    day=constraint.get("day"),
                    day_set=constraint.get("day_set"),
                    period=constraint.get("period"),
                ):
                    matched.append(
                        {
                            "constraint_id": constraint.get("constraint_id"),
                            "kind": "prefer",
                            "day": constraint.get("day"),
                            "day_set": constraint.get("day_set"),
                            "period": constraint.get("period"),
                        }
                    )
            teacher_matches = sorted(
                {
                    display_text(course_map[course_id].get("teacher"))
                    for teacher in teacher_preferences
                    if display_text(course_map[course_id].get("teacher")) == teacher
                }
            )
            hard_conflicts = any(
                schedule_matches(
                    slots,
                    day=constraint.get("day"),
                    day_set=constraint.get("day_set"),
                    period=constraint.get("period"),
                )
                for constraint in excluded
            )
            if hard_conflicts:
                continue
            if preferred and not matched:
                continue
            score = 0.5
            if preferred:
                score = 0.60 + 0.40 * (len(matched) / len(preferred))
            if teacher_matches:
                score += 0.10
            if excluded and not preferred:
                score = 0.55
            results.append(
                {
                    "course_id": course_id,
                    "score": round_score(min(1.0, score)),
                    "matched_constraints": matched,
                    "teacher_matches": teacher_matches,
                    "schedule_buckets": [
                        {
                            "day": slot.get("day"),
                            "period": slot.get("period"),
                            "start": slot.get("start"),
                            "end": slot.get("end"),
                            "label": schedule_label(slot),
                        }
                        for slot in slots
                    ],
                    "hard_conflicts": [],
                }
            )
        results.sort(key=lambda item: (-item["score"], item["course_id"]))
        return results

    def _ids_for_time_constraint(self, constraint: dict) -> Set[str]:
        day = constraint.get("day")
        period = constraint.get("period")
        day_set = constraint.get("day_set")
        if day and period:
            return set(self.by_bucket.get(f"{day}|{period}", []))
        if day:
            return set(self.by_day.get(day, []))
        if day_set == "周末":
            return set(self.by_day.get("周六", [])) | set(self.by_day.get("周日", []))
        if day_set == "工作日":
            ids: Set[str] = set()
            for weekday in ["周一", "周二", "周三", "周四", "周五"]:
                ids.update(self.by_day.get(weekday, []))
            return ids
        if period:
            return set(self.by_period.get(period, []))
        return set()


def course_interest_concepts(course: dict) -> List[str]:
    concepts: List[str] = []
    primary = display_text(course.get("primary_concept"))
    if primary in INTEREST_CONCEPTS:
        concepts.append(primary)
    text = " ".join(
        [
            display_text(course.get("name")),
            display_text(course.get("description")),
            " ".join(course.get("keywords", [])),
            " ".join(course.get("aliases", [])),
            display_text(course.get("category")),
        ]
    )
    for concept in concept_for_course_text(text):
        if concept not in concepts:
            concepts.append(concept)
    return sorted(concepts)


def course_matches_interest(course: dict, interest: dict) -> bool:
    concepts = set(course_interest_concepts(course))
    canonical = interest.get("canonical")
    if canonical in concepts:
        return True
    forms = list(interest.get("expansion_terms", [])) + list(interest.get("matched_terms", []))
    text = normalize_text(
        " ".join(
            [
                display_text(course.get("name")),
                display_text(course.get("description")),
                " ".join(course.get("keywords", [])),
                " ".join(course.get("aliases", [])),
                display_text(course.get("category")),
                display_text(course.get("primary_concept")),
            ]
        )
    )
    for form in forms:
        folded = normalize_text(form)
        if not folded:
            continue
        if folded.isascii():
            import re

            if re.search(rf"(?<![a-z0-9]){re.escape(folded)}(?![a-z0-9])", text):
                return True
        elif folded in text:
            return True
    return False


def _build_equivalence_groups(course_map: Dict[str, dict]) -> Dict[str, List[str]]:
    parent: Dict[str, str] = {course_id: course_id for course_id in course_map}

    def find(value: str) -> str:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    def union(left: str, right: str) -> None:
        root_left = find(left)
        root_right = find(right)
        if root_left == root_right:
            return
        if root_left < root_right:
            parent[root_right] = root_left
        else:
            parent[root_left] = root_right

    for course in course_map.values():
        cid = course["course_id"]
        for equivalent in course.get("equivalent_courses", []):
            if equivalent in course_map:
                union(cid, equivalent)

    groups: Dict[str, List[str]] = {}
    for course_id in sorted(course_map):
        root = find(course_id)
        groups.setdefault(root, []).append(course_id)
    result: Dict[str, List[str]] = {}
    for members in groups.values():
        sorted_members = sorted(members)
        for member in sorted_members:
            result[member] = sorted_members
    return result

