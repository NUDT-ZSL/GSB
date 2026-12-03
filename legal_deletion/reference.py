"""Independent inbound-reference protection reference implementation.

This module intentionally does not import the main protection/adjudication
module.  It parses the supplied object list and adjacency table again and
computes each request's protected reference set directly from inbound edges.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

_SNAPSHOT_KINDS = {
    "snapshot",
    "cross_version",
    "citation",
    "case",
    "case_association",
    "case_link",
    "case_snapshot",
}


def _first(mapping: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def _version_ids(version_objects: Any) -> list[str]:
    if isinstance(version_objects, dict):
        objects = version_objects.get(
            "objects",
            version_objects.get(
                "documents",
                version_objects.get(
                    "version_objects",
                    version_objects.get(
                        "version_records",
                        version_objects.get("versions", []),
                    ),
                ),
            ),
        )
    else:
        objects = version_objects
    if not isinstance(objects, list):
        return []

    ids: list[str] = []
    for item in objects:
        if not isinstance(item, dict):
            continue
        nested = _first(item, ("versions", "version_objects", "items"))
        if isinstance(nested, list):
            for version in nested:
                if isinstance(version, dict):
                    version_id = _first(version, ("version_id", "id", "version"))
                    if version_id is not None:
                        ids.append(str(version_id))
        else:
            version_id = _first(item, ("version_id", "id", "version"))
            if version_id is not None:
                ids.append(str(version_id))
    return sorted(set(ids))


def _references(reference_adjacency: Any) -> list[dict[str, Any]]:
    if isinstance(reference_adjacency, dict):
        rows = reference_adjacency.get("references")
        if rows is None:
            rows = reference_adjacency.get("edges")
        if rows is None:
            rows = reference_adjacency.get("adjacency")
        if rows is None:
            rows = reference_adjacency.get("reference_edges")
        if rows is None:
            rows = reference_adjacency.get("reference_adjacency")
        if rows is None:
            rows = reference_adjacency.get("links", [])
    else:
        rows = reference_adjacency
    if not isinstance(rows, list):
        return []

    result = []
    for index, item in enumerate(rows, start=1):
        if not isinstance(item, dict):
            continue
        source = _first(
            item,
            ("source_version_id", "source", "from_version_id", "from", "source_id"),
        )
        target = _first(
            item,
            ("target_version_id", "target", "to_version_id", "to", "target_id"),
        )
        kind = str(
            _first(item, ("kind", "reference_type", "edge_type", "type"), "snapshot")
        )
        result.append(
            {
                "reference_id": str(
                    _first(item, ("reference_id", "edge_id", "id"), f"REF-{index:06d}")
                ),
                "source_version_id": "" if source is None else str(source),
                "target_version_id": "" if target is None else str(target),
                "kind": kind,
                "actor_id": _first(
                    item, ("actor_id", "collaborator_id", "curator")
                ),
                "category": (
                    "snapshot" if kind.strip().lower() in _SNAPSHOT_KINDS else "collaborator"
                ),
            }
        )
    return result


def _requests(deletion_requests: Any) -> list[dict[str, Any]]:
    if isinstance(deletion_requests, dict):
        rows = deletion_requests.get(
            "requests",
            deletion_requests.get(
                "deletion_requests",
                deletion_requests.get(
                    "deletion_events",
                    deletion_requests.get(
                        "deletion_request_events",
                        deletion_requests.get("events", []),
                    ),
                ),
            ),
        )
    else:
        rows = deletion_requests
    if not isinstance(rows, list):
        return []

    result = []
    for index, item in enumerate(rows, start=1):
        if isinstance(item, str):
            item = {"target_version_id": item}
        if not isinstance(item, dict):
            continue
        target = _first(
            item, ("target_version_id", "version_id", "target", "object_version_id")
        )
        result.append(
            {
                "request_id": str(
                    _first(item, ("request_id", "id", "event_id"), f"DEL-{index:06d}")
                ),
                "target_version_id": "" if target is None else str(target),
            }
        )
    return result


def adjudicate(
    version_objects: Any, reference_adjacency: Any, deletion_requests: Any
) -> dict[str, Any]:
    """Recompute protection for every request from inbound adjacency only."""

    known_versions = set(_version_ids(version_objects))
    references = _references(reference_adjacency)
    requests = _requests(deletion_requests)
    inbound = defaultdict(list)
    for reference in references:
        inbound[reference["target_version_id"]].append(reference)

    by_request: dict[str, Any] = {}
    differences_from_input = []
    for request in requests:
        request_id = request["request_id"]
        target = request["target_version_id"]
        if target not in known_versions:
            differences_from_input.append(
                {
                    "request_id": request_id,
                    "target_version_id": target,
                    "reason": "target_version_not_in_object_list",
                }
            )
        edges = sorted(
            inbound.get(target, []), key=lambda edge: edge["reference_id"]
        )
        snapshot_edges = [edge for edge in edges if edge["category"] == "snapshot"]
        if snapshot_edges:
            decision = "protected_snapshot"
            decision_code = 1
            priority = "snapshot"
        elif edges:
            decision = "protected_collaborator"
            decision_code = 2
            priority = "collaborator"
        else:
            decision = "deletable"
            decision_code = 0
            priority = "none"
        by_request[request_id] = {
            "request_id": request_id,
            "target_version_id": target,
            "decision": decision,
            "decision_code": decision_code,
            "protection_priority": priority,
            "protected_refs": edges,
            "protected_ref_ids": [edge["reference_id"] for edge in edges],
            "protected_ref_sources": sorted(
                {edge["source_version_id"] for edge in edges}
            ),
            "protected_versions": [target] if edges else [],
        }

    return {
        "implementation": "independent_reference",
        "known_version_count": len(known_versions),
        "by_request": by_request,
        "input_issues": differences_from_input,
    }


def compare(
    reference_result: dict[str, Any], main_result: dict[str, Any]
) -> dict[str, Any]:
    """Compare decision branch and protected-reference provenance per request."""

    reference = reference_result.get("by_request", {})
    main = main_result.get("by_request", main_result)
    request_ids = sorted(set(reference) | set(main))
    differences = []
    for request_id in request_ids:
        expected = reference.get(request_id)
        actual = main.get(request_id)
        if expected is None:
            differences.append(
                {
                    "request_id": request_id,
                    "field": "request",
                    "expected": None,
                    "actual": actual,
                    "reason": "request_missing_from_reference",
                }
            )
            continue
        if actual is None:
            differences.append(
                {
                    "request_id": request_id,
                    "field": "request",
                    "expected": expected,
                    "actual": None,
                    "reason": "request_missing_from_main",
                }
            )
            continue

        comparisons = {
            "decision": (expected.get("decision"), actual.get("decision")),
            "decision_code": (
                expected.get("decision_code"),
                actual.get("decision_code"),
            ),
            "protected_ref_ids": (
                sorted(expected.get("protected_ref_ids", [])),
                sorted(actual.get("protected_ref_ids", [])),
            ),
            "protected_ref_sources": (
                sorted(expected.get("protected_ref_sources", [])),
                sorted(actual.get("protected_ref_sources", [])),
            ),
        }
        for field, (expected_value, actual_value) in comparisons.items():
            if expected_value != actual_value:
                differences.append(
                    {
                        "request_id": request_id,
                        "field": field,
                        "expected": expected_value,
                        "actual": actual_value,
                        "reason": "decision_branch_mismatch",
                    }
                )

    return {
        "reference_implementation": "independent_reference",
        "requests_compared": len(request_ids),
        "consistent": not differences,
        "differences": differences,
    }

