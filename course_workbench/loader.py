"""Input validation, normalisation, and prerequisite graph construction."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .errors import BusinessError, FatalInputError
from .schedules import normalize_schedule, schedule_label
from .text_utils import display_text, normalize_text


INPUT_FILES = [
    "courses.json",
    "prerequisites.json",
    "completed.json",
    "requests.json",
    "labels.json",
]


REQUIRED_COURSE_FIELDS = [
    "course_id",
    "name",
    "description",
    "teacher",
    "schedule",
    "credits",
    "capacity",
    "enrolled",
]


@dataclass
class LoadedData:
    samples_dir: Path
    courses: List[dict]
    course_map: Dict[str, dict]
    requirements: Dict[str, List[dict]]
    completed_by_student: Dict[str, List[str]]
    requests: List[dict]
    labels: Dict[str, Dict[str, int]]
    errors: List[BusinessError] = field(default_factory=list)
    input_hashes: Dict[str, str] = field(default_factory=dict)
    cycle_course_ids: Set[str] = field(default_factory=set)
    invalid_course_ids: Set[str] = field(default_factory=set)
    manifest: dict = field(default_factory=dict)


def load_samples(samples_dir: Path) -> LoadedData:
    samples_dir = Path(samples_dir)
    if not samples_dir.exists():
        raise FatalInputError(1006, f"样本目录不存在：{samples_dir}", {"path": str(samples_dir)})

    raw_data: Dict[str, object] = {}
    input_hashes: Dict[str, str] = {}
    for filename in INPUT_FILES:
        path = samples_dir / filename
        if not path.exists():
            if filename == "labels.json":
                raw_data[filename] = []
                continue
            raise FatalInputError(1006, f"样本文件不存在：{filename}", {"file": str(path)})
        content = path.read_bytes()
        input_hashes[filename] = hashlib.sha256(content).hexdigest()
        try:
            raw_data[filename] = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FatalInputError(
                1006,
                f"样本文件不是合法 UTF-8 JSON：{filename}",
                {"file": str(path), "reason": str(exc)},
            ) from exc

    errors: List[BusinessError] = []
    courses, course_map, invalid_course_ids, duplicate_errors = _validate_courses(raw_data["courses.json"])
    errors.extend(duplicate_errors)

    requirements, prereq_errors = _normalise_prerequisites(raw_data["prerequisites.json"], course_map)
    errors.extend(prereq_errors)

    cycle_nodes, cycle_errors = _find_prerequisite_cycles(course_map, requirements)
    errors.extend(cycle_errors)
    invalid_course_ids.update(cycle_nodes)

    # Cycle-affected courses are isolated from recall, while unrelated courses
    # and all requests continue through the pipeline.
    courses = [course for course in courses if course["course_id"] not in invalid_course_ids]
    course_map = {course["course_id"]: course for course in courses}

    completed_by_student = _normalise_completed(raw_data["completed.json"], errors)
    requests, request_errors = _normalise_requests(
        raw_data["requests.json"], completed_by_student, course_map, errors
    )
    errors.extend(request_errors)
    labels = _normalise_labels(raw_data["labels.json"], course_map)

    manifest_path = samples_dir / "manifest.json"
    manifest: dict = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            input_hashes["manifest.json"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        except (json.JSONDecodeError, UnicodeDecodeError):
            manifest = {}

    return LoadedData(
        samples_dir=samples_dir,
        courses=courses,
        course_map=course_map,
        requirements=requirements,
        completed_by_student=completed_by_student,
        requests=requests,
        labels=labels,
        errors=errors,
        input_hashes=input_hashes,
        cycle_course_ids=cycle_nodes,
        invalid_course_ids=invalid_course_ids,
        manifest=manifest,
    )


def _validate_courses(raw: object) -> Tuple[List[dict], Dict[str, dict], Set[str], List[BusinessError]]:
    if not isinstance(raw, list):
        raise FatalInputError(1006, "courses.json 顶层必须是课程对象数组", {"actual_type": type(raw).__name__})

    courses: List[dict] = []
    course_map: Dict[str, dict] = {}
    invalid: Set[str] = set()
    errors: List[BusinessError] = []

    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(
                BusinessError(
                    1002, f"第 {index + 1} 条课程记录不是对象，已隔离。",
                    scope="course", isolated=True, details={"index": index},
                )
            )
            continue
        course_id = display_text(item.get("course_id"))
        missing = [field for field in REQUIRED_COURSE_FIELDS if item.get(field) in (None, "", [])]
        if missing:
            if course_id:
                invalid.add(course_id)
            errors.append(
                BusinessError(
                    1002,
                    f"课程 {course_id or index + 1} 缺少必要字段：{', '.join(missing)}",
                    scope="course",
                    course_id=course_id or None,
                    isolated=True,
                    details={"missing_fields": missing, "index": index},
                )
            )
            continue

        if course_id in course_map:
            errors.append(
                BusinessError(
                    1004,
                    f"课程号 {course_id} 重复，后出现的记录已隔离。",
                    scope="course",
                    course_id=course_id,
                    isolated=True,
                    details={"index": index},
                )
            )
            continue

        schedule = normalize_schedule(item.get("schedule"))
        if not schedule:
            invalid.add(course_id)
            errors.append(
                BusinessError(
                    1002,
                    f"课程 {course_id} 的 schedule 无法解析，已隔离。",
                    scope="course",
                    course_id=course_id,
                    isolated=True,
                    details={"field": "schedule", "value": item.get("schedule")},
                )
            )
            continue

        try:
            credits = int(item["credits"])
            capacity = int(item["capacity"])
            enrolled = int(item["enrolled"])
        except (TypeError, ValueError):
            invalid.add(course_id)
            errors.append(
                BusinessError(
                    1002,
                    f"课程 {course_id} 的 credits/capacity/enrolled 必须是整数。",
                    scope="course",
                    course_id=course_id,
                    isolated=True,
                )
            )
            continue

        aliases = _string_list(item.get("aliases"))
        keywords = _string_list(item.get("keywords"))
        equivalents = _string_list(item.get("equivalent_courses"))
        course = {
            "course_id": course_id,
            "name": display_text(item["name"]),
            "description": display_text(item["description"]),
            "teacher": display_text(item["teacher"]),
            "schedule": schedule,
            "credits": credits,
            "capacity": max(0, capacity),
            "enrolled": max(0, enrolled),
            "category": display_text(item.get("category")),
            "primary_concept": display_text(item.get("primary_concept")),
            "keywords": keywords,
            "aliases": aliases,
            "equivalent_courses": equivalents,
            "level": int(item.get("level", 1)) if str(item.get("level", 1)).isdigit() else 1,
        }
        courses.append(course)
        course_map[course_id] = course

    return courses, course_map, invalid, errors


def _string_list(value: object) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [display_text(value)] if display_text(value) else []
    if isinstance(value, list):
        return [display_text(item) for item in value if display_text(item)]
    return []


def _normalise_prerequisites(raw: object, course_map: Dict[str, dict]) -> Tuple[Dict[str, List[dict]], List[BusinessError]]:
    errors: List[BusinessError] = []
    requirements: Dict[str, List[dict]] = {}

    if isinstance(raw, dict):
        records: List[dict] = []
        for course_id, value in sorted(raw.items(), key=lambda item: str(item[0])):
            records.append({"course_id": course_id, "requirements": value})
    elif isinstance(raw, list):
        records = raw
    elif raw in (None, []):
        records = []
    else:
        raise FatalInputError(1006, "prerequisites.json 顶层必须是对象或数组", {"actual_type": type(raw).__name__})

    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append(
                BusinessError(
                    1002, f"先修记录 #{index + 1} 不是对象，已忽略。",
                    scope="prerequisite", isolated=True,
                )
            )
            continue
        course_id = display_text(record.get("course_id") or record.get("id"))
        if not course_id:
            errors.append(
                BusinessError(
                    1002, f"先修记录 #{index + 1} 缺少 course_id，已忽略。",
                    scope="prerequisite", isolated=True,
                )
            )
            continue
        raw_requirements = record.get("requirements")
        if raw_requirements is None:
            if "prerequisite_id" in record or "prerequisites" in record:
                raw_requirements = {
                    "options": _extract_edge_options(record),
                    "kind": "required",
                    "note": display_text(record.get("note")),
                }
            elif "options" in record or "any_of" in record:
                raw_requirements = record
            else:
                raw_requirements = []
        normalised = _normalise_requirement_groups(raw_requirements, course_id, errors)
        if normalised:
            requirements[course_id] = normalised

    return requirements, errors


def _extract_edge_options(record: dict) -> List[str]:
    options = []
    primary = record.get("prerequisite_id") or record.get("prerequisite")
    if primary:
        options.append(display_text(primary))
    options.extend(
        display_text(item)
        for item in record.get("equivalent_prerequisites", [])
        if display_text(item)
    )
    prerequisites = record.get("prerequisites")
    if isinstance(prerequisites, list):
        options.extend(display_text(item) for item in prerequisites if display_text(item))
    elif prerequisites:
        options.append(display_text(prerequisites))
    return sorted({option for option in options if option})


def _normalise_requirement_groups(raw: object, course_id: str, errors: List[BusinessError]) -> List[dict]:
    groups_raw: List[object]
    if raw is None:
        groups_raw = []
    elif isinstance(raw, list):
        groups_raw = raw
    elif isinstance(raw, dict):
        if any(key in raw for key in ("options", "any_of", "prerequisite_id", "prerequisites")):
            groups_raw = [raw]
        else:
            groups_raw = [raw]
    elif isinstance(raw, str):
        groups_raw = [raw]
    else:
        groups_raw = []

    groups: List[dict] = []
    for group_index, group_raw in enumerate(groups_raw):
        if isinstance(group_raw, str):
            options = [display_text(group_raw)]
            kind = "required"
            note = ""
        elif isinstance(group_raw, dict):
            options = _string_list(
                group_raw.get("options")
                or group_raw.get("any_of")
                or group_raw.get("prerequisite_id")
                or group_raw.get("prerequisites")
            )
            if group_raw.get("prerequisite_id") and group_raw.get("prerequisite_id") not in options:
                options.insert(0, display_text(group_raw["prerequisite_id"]))
            kind = display_text(group_raw.get("kind") or ("any_of" if len(options) > 1 else "required"))
            note = display_text(group_raw.get("note"))
        else:
            options = []
            kind = "required"
            note = ""
        options = sorted({option for option in options if option})
        if not options:
            errors.append(
                BusinessError(
                    1002,
                    f"课程 {course_id} 的第 {group_index + 1} 个先修组为空，已忽略该组。",
                    scope="prerequisite", course_id=course_id, isolated=True,
                )
            )
            continue
        group_id = ""
        if isinstance(group_raw, dict):
            group_id = display_text(group_raw.get("group_id"))
        groups.append(
            {
                "group_id": group_id or f"{course_id}-G{group_index + 1}",
                "kind": kind or "required",
                "options": options,
                "note": note,
            }
        )
    return groups


def _find_prerequisite_cycles(
    course_map: Dict[str, dict],
    requirements: Dict[str, List[dict]],
) -> Tuple[Set[str], List[BusinessError]]:
    graph: Dict[str, List[str]] = {}
    for course_id in sorted(course_map):
        dep_ids: Set[str] = set()
        for group in requirements.get(course_id, []):
            dep_ids.update(group.get("options", []))
        graph[course_id] = sorted(dep_ids)

    color: Dict[str, int] = {}
    stack: List[str] = []
    cycle_nodes: Set[str] = set()
    cycle_paths: List[List[str]] = []

    def visit(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for dependency in graph.get(node, []):
            if dependency not in graph:
                continue
            if color.get(dependency, 0) == 0:
                visit(dependency)
            elif color.get(dependency) == 1:
                try:
                    start = stack.index(dependency)
                except ValueError:
                    start = 0
                cycle = stack[start:] + [dependency]
                cycle_nodes.update(cycle)
                cycle_paths.append(cycle)
        stack.pop()
        color[node] = 2

    for node in sorted(graph):
        if color.get(node, 0) == 0:
            visit(node)

    errors: List[BusinessError] = []
    if cycle_nodes:
        errors.append(
            BusinessError(
                1003,
                "先修关系中存在环，环内课程已从召回目录隔离，其余课程继续处理。",
                scope="catalog",
                isolated=True,
                details={
                    "cycle_paths": sorted(cycle_paths),
                    "affected_course_ids": sorted(cycle_nodes),
                },
            )
        )
    return cycle_nodes, errors


def _normalise_completed(raw: object, errors: List[BusinessError]) -> Dict[str, List[str]]:
    result: Dict[str, List[str]] = {}
    if isinstance(raw, dict):
        records = [{"student_id": key, "completed_courses": value} for key, value in sorted(raw.items())]
    elif isinstance(raw, list):
        records = raw
    elif raw in (None, []):
        records = []
    else:
        raise FatalInputError(1006, "completed.json 顶层必须是对象或数组", {"actual_type": type(raw).__name__})

    for record in records:
        if not isinstance(record, dict):
            continue
        student_id = display_text(record.get("student_id"))
        if not student_id:
            continue
        completed = _string_list(
            record.get("completed_courses")
            or record.get("completed")
            or record.get("courses")
        )
        result[student_id] = sorted(set(completed), key=lambda item: (item.casefold(), item))
    return result


def _normalise_requests(
    raw: object,
    completed_by_student: Dict[str, List[str]],
    course_map: Dict[str, dict],
    all_errors: List[BusinessError],
) -> Tuple[List[dict], List[BusinessError]]:
    if not isinstance(raw, list):
        raise FatalInputError(1006, "requests.json 顶层必须是请求数组", {"actual_type": type(raw).__name__})

    requests: List[dict] = []
    errors: List[BusinessError] = []
    seen_ids: Set[str] = set()
    for index, item in enumerate(raw, start=1):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            errors.append(
                BusinessError(
                    1005, f"第 {index} 条请求不是对象，已隔离。",
                    scope="request", request_id=f"R{index:03d}", isolated=True,
                )
            )
            continue
        request_id = display_text(item.get("request_id")) or f"R{index:03d}"
        student_id = display_text(item.get("student_id")) or f"S{index:03d}"
        if request_id in seen_ids:
            errors.append(
                BusinessError(
                    1005, f"请求号 {request_id} 重复，后出现的请求已隔离。",
                    scope="request", request_id=request_id, isolated=True,
                )
            )
            continue
        seen_ids.add(request_id)

        if "text" not in item:
            errors.append(
                BusinessError(
                    1005, f"请求 {request_id} 缺少 text 字段，已隔离。",
                    scope="request", request_id=request_id, isolated=True,
                )
            )
            continue

        text = display_text(item.get("text"))
        embedded_completed = _string_list(item.get("completed_courses"))
        completed = sorted(
            set(completed_by_student.get(student_id, [])).union(embedded_completed),
            key=lambda value: (value.casefold(), value),
        )
        request = {
            "request_id": request_id,
            "student_id": student_id,
            "text": text,
            "completed_courses": completed,
            "source_index": index,
        }
        if not text.strip():
            request["status"] = "isolated"
            request["error_codes"] = [1001]
            errors.append(
                BusinessError(
                    1001,
                    f"请求 {request_id} 文本为空，已隔离；其余请求继续处理。",
                    scope="request", request_id=request_id, isolated=True,
                )
            )
        else:
            request["status"] = "ready"
        requests.append(request)

    return requests, errors


def _normalise_labels(raw: object, course_map: Dict[str, dict]) -> Dict[str, Dict[str, int]]:
    labels: Dict[str, Dict[str, int]] = {}
    if isinstance(raw, dict):
        records = [{"request_id": key, "grades": value} for key, value in sorted(raw.items())]
    elif isinstance(raw, list):
        records = raw
    elif raw in (None, []):
        records = []
    else:
        return labels

    for record in records:
        if not isinstance(record, dict):
            continue
        request_id = display_text(record.get("request_id"))
        if not request_id:
            continue
        grades_raw = record.get("grades")
        if not isinstance(grades_raw, dict):
            grades_raw = {}
            for cid in _string_list(record.get("relevant_courses")):
                grades_raw[cid] = 3
        normalised: Dict[str, int] = {}
        for key, value in grades_raw.items():
            course_id = _resolve_course_identifier(display_text(key), course_map)
            if not course_id:
                continue
            try:
                grade = int(value)
            except (TypeError, ValueError):
                grade = 0
            if grade > 0:
                normalised[course_id] = grade
        for cid in _string_list(record.get("relevant_courses")):
            resolved = _resolve_course_identifier(cid, course_map)
            if resolved:
                normalised[resolved] = max(normalised.get(resolved, 0), 2)
        labels[request_id] = normalised
    return labels


def _resolve_course_identifier(value: str, course_map: Dict[str, dict]) -> Optional[str]:
    if value in course_map:
        return value
    folded = normalize_text(value)
    for course in course_map.values():
        if normalize_text(course["name"]) == folded:
            return course["course_id"]
        if any(normalize_text(alias) == folded for alias in course["aliases"]):
            return course["course_id"]
    return None


def course_search_aliases(course: dict) -> List[str]:
    values = [course["course_id"], course["name"]]
    values.extend(course.get("aliases", []))
    values.extend(course.get("keywords", []))
    return sorted({display_text(value) for value in values if display_text(value)}, key=lambda value: (-len(value), value.casefold()))


def schedule_summary(course: dict) -> str:
    return "; ".join(schedule_label(slot) for slot in course.get("schedule", []))

