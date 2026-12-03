"""Morphology glossary alignment and organ constraint construction."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from .util import read_json, sha256_file

ALIGNMENT_SCHEMA_VERSION = "morphology-alignment-1.0"
_ORGAN_MARKER = re.compile(r"^\s*([^：:；;，,。\s]+)\s*[：:]\s*")
_UNLISTED_TERM_PATTERNS = (
    re.compile(r"[\u4e00-\u9fff]{1,4}(?:形|状)"),
    re.compile(r"[\u4e00-\u9fff]{1,4}(?:脉|脉序|序)"),
)
_ANATOMY_STOPWORDS = {
    "主脉",
    "一级脉",
    "二级脉",
    "三级脉",
    "叶脉",
    "侧脉",
    "叶缘",
    "边缘",
    "先端",
    "基部",
    "另记",
    "写作",
    "记录",
}


def load_glossary(path: str | Path) -> dict[str, Any]:
    glossary = read_json(path)
    if "terms" not in glossary or "organs" not in glossary:
        raise ValueError("glossary must contain 'terms' and 'organs'")
    seen_codes: set[str] = set()
    for term in glossary["terms"]:
        for key in ("code", "organ", "label", "aliases", "shape_description", "ratio_interval"):
            if key not in term:
                raise ValueError(f"glossary term missing '{key}': {term}")
        code = str(term["code"])
        if code in seen_codes:
            raise ValueError(f"duplicate glossary term code: {code}")
        seen_codes.add(code)
        organ = str(term["organ"])
        if organ not in glossary["organs"]:
            raise ValueError(f"term {code} references unknown organ {organ}")
        interval = term["ratio_interval"]
        if len(interval) != 2 or float(interval[0]) > float(interval[1]):
            raise ValueError(f"invalid ratio_interval for {code}")
    return glossary


def glossary_digest(path: str | Path) -> str:
    return sha256_file(path)


def _organ_aliases(glossary: dict[str, Any]) -> list[tuple[str, str, str]]:
    aliases: list[tuple[str, str, str]] = []
    for organ_id, organ_data in glossary["organs"].items():
        label = str(organ_data.get("label", organ_id))
        for alias in organ_data.get("aliases", [label]):
            aliases.append((str(alias), str(organ_id), label))
    aliases.sort(key=lambda item: (-len(item[0]), item[0]))
    return aliases


def _match_organ_marker(
    clause: str, aliases: Sequence[tuple[str, str, str]]
) -> tuple[str, str, str, str] | None:
    match = _ORGAN_MARKER.match(clause)
    if not match:
        return None
    marker = match.group(1)
    for alias, organ_id, label in aliases:
        if marker == alias:
            return organ_id, label, alias, clause[match.end() :]
    return None


def _term_aliases(
    glossary: dict[str, Any], organ_id: str
) -> list[tuple[str, dict[str, Any]]]:
    candidates: list[tuple[str, dict[str, Any]]] = []
    for term in glossary["terms"]:
        if str(term["organ"]) != organ_id:
            continue
        for alias in term.get("aliases", [term["label"]]):
            candidates.append((str(alias), term))
    candidates.sort(key=lambda item: (-len(item[0]), item[0]))
    return candidates


def _match_terms(
    clause: str,
    glossary: dict[str, Any],
    organ_id: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    occupied: list[tuple[int, int]] = []
    mentions: list[dict[str, Any]] = []
    for alias, term in _term_aliases(glossary, organ_id):
        start = 0
        while True:
            position = clause.find(alias, start)
            if position < 0:
                break
            end = position + len(alias)
            overlap = any(
                position < used_end and end > used_start
                for used_start, used_end in occupied
            )
            if not overlap:
                occupied.append((position, end))
                mentions.append(
                    {
                        "code": str(term["code"]),
                        "label": str(term["label"]),
                        "matched_text": alias,
                        "position": position,
                        "feature_kind": str(term.get("feature_kind", "shape")),
                    }
                )
            start = position + len(alias)
    mentions.sort(key=lambda item: (item["position"], item["code"]))
    residual = list(clause)
    for start, end in occupied:
        for index in range(start, min(end, len(residual))):
            residual[index] = "\u0000"
    residual_text = "".join(char for char in residual if char != "\u0000")
    unmatched_candidates: list[tuple[int, int, str]] = []
    for pattern in _UNLISTED_TERM_PATTERNS:
        for match in pattern.finditer(residual_text):
            candidate = match.group(0)
            candidate = re.sub(
                r"^(?:叶缘|边缘|先端|基部|另记|写作|记录|与|和|及|或)+",
                "",
                candidate,
            )
            if candidate:
                unmatched_candidates.append(
                    (match.start(), match.end(), candidate)
                )
    unmatched_candidates.sort(key=lambda item: (-(item[1] - item[0]), item[0]))
    missing: list[str] = []
    occupied_missing: list[tuple[int, int]] = []
    for start, end, candidate in unmatched_candidates:
        if any(start < used_end and end > used_start for used_start, used_end in occupied_missing):
            continue
        occupied_missing.append((start, end))
        if candidate not in _ANATOMY_STOPWORDS and candidate not in missing:
            missing.append(candidate)
    return mentions, missing


def _merge_interval(
    interval: Sequence[float] | None,
    other: Sequence[float] | None,
) -> list[float] | None:
    if interval is None:
        return list(other) if other is not None else None
    if other is None:
        return list(interval)
    low = max(float(interval[0]), float(other[0]))
    high = min(float(interval[1]), float(other[1]))
    if low > high:
        return list(interval)
    return [low, high]


def _organ_constraints(
    organ_id: str,
    organ_label: str,
    source_text: str,
    mentions: Sequence[dict[str, Any]],
    missing_terms: Sequence[str],
    glossary: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    term_lookup = {str(term["code"]): term for term in glossary["terms"]}
    matched_terms = [term_lookup[mention["code"]] for mention in mentions]
    conflicts: list[dict[str, Any]] = []
    exclusive_groups: dict[str, list[str]] = {}
    for term in matched_terms:
        kind = str(term.get("feature_kind", "shape"))
        if bool(
            term.get(
                "exclusive",
                kind in ("shape", "venation"),
            )
        ):
            exclusive_groups.setdefault(kind, [])
            if str(term["code"]) not in exclusive_groups[kind]:
                exclusive_groups[kind].append(str(term["code"]))
    for kind, codes in exclusive_groups.items():
        if len(codes) > 1:
            conflicts.append(
                {
                    "organ_id": organ_id,
                    "feature_kind": kind,
                    "term_codes": codes,
                    "resolution": "first_listed_term_used_with_conflict_flag",
                }
            )

    primary_shape = next(
        (
            term
            for term in matched_terms
            if str(term.get("feature_kind", "shape")) == "shape"
        ),
        None,
    )
    primary_venation = next(
        (
            term
            for term in matched_terms
            if str(term.get("feature_kind", "shape")) == "venation"
        ),
        None,
    )
    ratio_interval = (
        [float(value) for value in primary_shape["ratio_interval"]]
        if primary_shape is not None
        else None
    )
    branch_interval = (
        [float(value) for value in primary_venation["branch_angle_interval_deg"]]
        if primary_venation is not None
        and "branch_angle_interval_deg" in primary_venation
        else None
    )
    main_interval = (
        [
            float(value)
            for value in primary_venation["main_vein_relative_length_interval"]
        ]
        if primary_venation is not None
        and "main_vein_relative_length_interval" in primary_venation
        else (
            [
                float(value)
                for value in primary_shape["main_vein_relative_length_interval"]
            ]
            if primary_shape is not None
            and "main_vein_relative_length_interval" in primary_shape
            else None
        )
    )
    constraint = {
        "organ_id": organ_id,
        "organ_label": organ_label,
        "description_text": source_text.strip(),
        "term_codes": [str(term["code"]) for term in matched_terms],
        "term_labels": [str(term["label"]) for term in matched_terms],
        "terms": [
            {
                "code": str(term["code"]),
                "label": str(term["label"]),
                "feature_kind": str(term.get("feature_kind", "shape")),
                "shape_description": str(term["shape_description"]),
                "ratio_interval": [float(value) for value in term["ratio_interval"]],
                "branch_angle_interval_deg": (
                    [float(value) for value in term["branch_angle_interval_deg"]]
                    if "branch_angle_interval_deg" in term
                    else None
                ),
                "main_vein_relative_length_interval": (
                    [
                        float(value)
                        for value in term["main_vein_relative_length_interval"]
                    ]
                    if "main_vein_relative_length_interval" in term
                    else None
                ),
            }
            for term in matched_terms
        ],
        "primary_shape_term": (
            str(primary_shape["code"]) if primary_shape is not None else None
        ),
        "primary_venation_term": (
            str(primary_venation["code"]) if primary_venation is not None else None
        ),
        "allowed_ratio_interval": ratio_interval,
        "allowed_branch_angle_interval_deg": branch_interval,
        "allowed_main_relative_length_interval": main_interval,
        "missing_terms": list(missing_terms),
        "conflicts": conflicts,
        "has_missing_terms": bool(missing_terms),
        "has_conflicts": bool(conflicts),
    }
    return constraint, conflicts


def align_description(
    text: str,
    glossary: dict[str, Any],
    species_organs: Iterable[str],
) -> dict[str, Any]:
    organ_ids = [str(organ) for organ in species_organs]
    organ_aliases = _organ_aliases(glossary)
    clauses_by_organ: dict[str, list[str]] = {organ_id: [] for organ_id in organ_ids}
    mentions_by_organ: dict[str, list[dict[str, Any]]] = {
        organ_id: [] for organ_id in organ_ids
    }
    missing_by_organ: dict[str, list[str]] = {
        organ_id: [] for organ_id in organ_ids
    }
    current_organ: str | None = None
    for sentence in re.split(r"[。\n]+", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        for clause in re.split(r"[；;]+", sentence):
            clause = clause.strip()
            if not clause:
                continue
            marker = _match_organ_marker(clause, organ_aliases)
            content = clause
            if marker is not None:
                organ_id, _, _, content = marker
                if organ_id in organ_ids:
                    current_organ = organ_id
                else:
                    current_organ = None
            if current_organ is None or current_organ not in organ_ids:
                continue
            clauses_by_organ[current_organ].append(content.strip())
            mentions, missing = _match_terms(content, glossary, current_organ)
            mentions_by_organ[current_organ].extend(mentions)
            for candidate in missing:
                if candidate not in missing_by_organ[current_organ]:
                    missing_by_organ[current_organ].append(candidate)

    constraints: dict[str, dict[str, Any]] = {}
    conflicts_all: list[dict[str, Any]] = []
    for organ_id in organ_ids:
        organ_label = str(glossary["organs"][organ_id].get("label", organ_id))
        mentions = mentions_by_organ[organ_id]
        source_text = "；".join(clauses_by_organ[organ_id])
        constraint, conflicts = _organ_constraints(
            organ_id,
            organ_label,
            source_text,
            mentions,
            missing_by_organ[organ_id],
            glossary,
        )
        if not mentions and not missing_by_organ[organ_id]:
            constraint["has_missing_description"] = True
        else:
            constraint["has_missing_description"] = False
        constraints[organ_id] = constraint
        conflicts_all.extend(conflicts)

    return {
        "schema_version": ALIGNMENT_SCHEMA_VERSION,
        "glossary_version": str(glossary.get("glossary_version", "unknown")),
        "organs": constraints,
        "missing_terms": [
            {"organ_id": organ_id, "terms": terms}
            for organ_id, terms in missing_by_organ.items()
            if terms
        ],
        "conflicts": conflicts_all,
        "conflict_flags": {
            organ_id: bool(constraints[organ_id]["has_conflicts"])
            for organ_id in organ_ids
        },
        "missing_term_flags": {
            organ_id: bool(constraints[organ_id]["has_missing_terms"])
            for organ_id in organ_ids
        },
    }


def load_measurements(path: str | Path) -> dict[str, Any]:
    data = read_json(path)
    if "organs" not in data:
        raise ValueError("measurements file must contain 'organs'")
    for organ in data["organs"]:
        for key in ("organ_id", "label", "length_mm", "width_mm"):
            if key not in organ:
                raise ValueError(f"measurement record missing '{key}'")
        if float(organ["length_mm"]) <= 0.0 or float(organ["width_mm"]) <= 0.0:
            raise ValueError(f"non-positive measurement for {organ['organ_id']}")
    return data


def load_size_reference(path: str | Path) -> dict[str, Any]:
    data = read_json(path)
    if "organs" not in data:
        raise ValueError("size reference file must contain 'organs'")
    for organ in data["organs"]:
        for key in (
            "organ_id",
            "label",
            "length_mm_interval",
            "width_mm_interval",
            "ratio_interval",
        ):
            if key not in organ:
                raise ValueError(f"size reference record missing '{key}'")
        for key in ("length_mm_interval", "width_mm_interval", "ratio_interval"):
            interval = organ[key]
            if len(interval) != 2 or float(interval[0]) > float(interval[1]):
                raise ValueError(
                    f"invalid {key} for organ {organ['organ_id']}"
                )
    return data
