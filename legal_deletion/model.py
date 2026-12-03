"""Input normalization and version-chain construction.

The builder deliberately keeps malformed documents in an audit section while
excluding them from the executable chain index.  Every rejection carries an
integer business code from :mod:`legal_deletion.errors`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from . import errors
from .util import canonical_json, sha256_text

SNAPSHOT_REFERENCE_KINDS = {
    "snapshot",
    "cross_version",
    "citation",
    "case",
    "case_association",
    "case_link",
    "case_snapshot",
}

COLLABORATOR_REFERENCE_KINDS = {
    "collaborator",
    "collaborator_favorite",
    "favorite",
    "bookmark",
    "collection",
    "curator",
}


def reference_category(kind: str | None) -> str:
    """Return the protection category for an inbound graph edge."""

    normalized = (kind or "").strip().lower()
    if normalized in SNAPSHOT_REFERENCE_KINDS:
        return "snapshot"
    return "collaborator"


def _as_int(value: Any, default: int | None = None) -> int | None:
    try:
        if isinstance(value, bool):
            return int(value)
        return int(value)
    except (TypeError, ValueError):
        return default


def _first(mapping: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def _normalize_group(raw: dict[str, Any], position: int) -> dict[str, Any]:
    object_id = str(
        _first(raw, ("object_id", "document_id", "doc_id", "id"), f"OBJ-{position:04d}")
    )
    version_rows = _first(raw, ("versions", "version_objects", "items"), [])
    if not isinstance(version_rows, list):
        version_rows = []

    declared_currents: list[str] = []
    raw_current = _first(raw, ("current_version_id", "head_version_id", "current"))
    if isinstance(raw_current, list):
        declared_currents.extend(str(item) for item in raw_current if item is not None)
    elif raw_current is not None:
        declared_currents.append(str(raw_current))

    normalized_versions: list[dict[str, Any]] = []
    for index, item in enumerate(version_rows, start=1):
        if not isinstance(item, dict):
            continue
        version_id = str(
            _first(
                item,
                ("version_id", "id", "version"),
                f"{object_id}-V{index}",
            )
        )
        version_no = _as_int(
            _first(item, ("version_no", "version_number", "sequence", "no"), index)
        )
        content = _first(item, ("content", "text", "body"), "")
        if not isinstance(content, str):
            content = canonical_json(content)
        checksum = _first(item, ("checksum", "sha256", "hash"))
        if checksum is None:
            checksum = sha256_text(content)
        is_current = bool(_first(item, ("is_current", "current"), False))
        if is_current:
            declared_currents.append(version_id)
        normalized_versions.append(
            {
                "version_id": version_id,
                "object_id": object_id,
                "version_no": version_no,
                "title": str(_first(item, ("title", "name"), raw.get("title", ""))),
                "content": content,
                "checksum": str(checksum),
                "published_at": _first(item, ("published_at", "published", "date")),
                "metadata": item.get("metadata", {}),
            }
        )

    return {
        "object_id": object_id,
        "title": str(_first(raw, ("title", "name"), object_id)),
        "kind": str(_first(raw, ("kind", "doc_type", "type"), "statute")),
        "declared_currents": declared_currents,
        "versions": normalized_versions,
    }


def normalize_version_document(raw: Any) -> list[dict[str, Any]]:
    """Accept grouped objects, a flat version list, or a version mapping."""

    if isinstance(raw, list):
        if any(
            isinstance(item, dict)
            and isinstance(
                _first(item, ("versions", "version_objects", "items"), None),
                list,
            )
            for item in raw
        ):
            return [
                _normalize_group(item, index)
                for index, item in enumerate(raw, start=1)
                if isinstance(item, dict)
            ]
        flat_rows = raw
        grouped: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(flat_rows, start=1):
            if not isinstance(item, dict):
                continue
            object_id = str(
                _first(item, ("object_id", "document_id", "doc_id"), f"OBJ-{index:04d}")
            )
            group = grouped.setdefault(
                object_id,
                {
                    "object_id": object_id,
                    "title": item.get("title", object_id),
                    "kind": item.get("kind", item.get("doc_type", "statute")),
                    "versions": [],
                },
            )
            group["versions"].append(item)
        return [_normalize_group(group, index) for index, group in enumerate(grouped.values(), 1)]

    if not isinstance(raw, dict):
        return []

    for key in (
        "objects",
        "documents",
        "document_objects",
        "version_objects",
        "version_records",
        "records",
    ):
        value = raw.get(key)
        if isinstance(value, list):
            if any(
                isinstance(item, dict)
                and isinstance(
                    _first(item, ("versions", "version_objects", "items"), None),
                    list,
                )
                for item in value
            ):
                return [
                    _normalize_group(item, index)
                    for index, item in enumerate(value, start=1)
                    if isinstance(item, dict)
                ]
            return normalize_version_document(value)

    value = raw.get("versions")
    if isinstance(value, list):
        return normalize_version_document(value)

    mapping = raw.get("version_map", raw.get("object_map", raw.get("objects_by_id")))
    if isinstance(mapping, dict):
        groups = []
        for index, (object_id, rows) in enumerate(sorted(mapping.items()), start=1):
            if isinstance(rows, list):
                groups.append(
                    _normalize_group(
                        {"object_id": object_id, "versions": rows},
                        index,
                    )
                )
            elif isinstance(rows, dict):
                groups.append(_normalize_group({**rows, "object_id": object_id}, index))
        return groups

    return []


def normalize_references(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        document = raw
        raw = document.get("references")
        if raw is None:
            raw = document.get("edges")
        if raw is None:
            raw = document.get("adjacency")
        if raw is None:
            raw = document.get("reference_edges")
        if raw is None:
            raw = document.get("reference_adjacency")
        if raw is None:
            raw = document.get("links")
        if raw is None:
            raw = []
    if not isinstance(raw, list):
        return []

    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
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
        reference_id = str(
            _first(item, ("reference_id", "edge_id", "id"), f"REF-{index:06d}")
        )
        normalized.append(
            {
                "reference_id": reference_id,
                "source_version_id": "" if source is None else str(source),
                "target_version_id": "" if target is None else str(target),
                "kind": kind,
                "category": reference_category(kind),
                "actor_id": _first(item, ("actor_id", "collaborator_id", "curator")),
                "context": str(_first(item, ("context", "description", "label"), "")),
                "metadata": item.get("metadata", {}),
            }
        )
    return normalized


def normalize_requests(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        raw = raw.get(
            "requests",
            raw.get(
                "deletion_requests",
                raw.get(
                    "deletion_events",
                    raw.get("deletion_request_events", raw.get("events", [])),
                ),
            ),
        )
    if not isinstance(raw, list):
        return []

    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if isinstance(item, str):
            item = {"target_version_id": item}
        if not isinstance(item, dict):
            continue
        target = _first(
            item,
            ("target_version_id", "version_id", "target", "object_version_id"),
        )
        requested_at = _as_int(
            _first(item, ("requested_at", "logical_time", "at", "tick"), index)
        )
        normalized.append(
            {
                "request_id": str(
                    _first(item, ("request_id", "id", "event_id"), f"DEL-{index:06d}")
                ),
                "target_version_id": "" if target is None else str(target),
                "requested_at": requested_at if requested_at is not None else index,
                "requested_by": str(
                    _first(item, ("requested_by", "actor_id", "operator"), "system")
                ),
                "reason": str(_first(item, ("reason", "memo", "description"), "")),
                "metadata": item.get("metadata", {}),
            }
        )
    return normalized


def _error(
    code: int,
    *,
    object_id: str | None,
    version_id: str | None,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "object_id": object_id,
        "version_id": version_id,
        "code": int(code),
        "name": errors.ERROR_NAMES[code],
        "message": message,
        "details": details or {},
    }


def build_index(versions_raw: Any, references_raw: Any, requests_raw: Any) -> dict[str, Any]:
    """Build validated chains and report every rejected object.

    Invalid documents are not included in ``chains``.  A dangling adjacency
    endpoint rejects the chain of the known endpoint's document, so later
    graph access can never start from a chain with an unresolved identifier.
    """

    groups = normalize_version_document(versions_raw)
    references = normalize_references(references_raw)
    requests = normalize_requests(requests_raw)
    build_errors: list[dict[str, Any]] = []
    rejected: dict[str, list[dict[str, Any]]] = defaultdict(list)

    object_id_by_version: dict[str, str] = {}
    version_id_counts: Counter[str] = Counter()
    for group in groups:
        for version in group["versions"]:
            version_id_counts[version["version_id"]] += 1

    for version_id, count in version_id_counts.items():
        if count > 1:
            detail = {
                "version_id": version_id,
                "occurrences": count,
            }
            for group in groups:
                if any(v["version_id"] == version_id for v in group["versions"]):
                    error = _error(
                        errors.DUPLICATE_VERSION,
                        object_id=group["object_id"],
                        version_id=version_id,
                        message="version identifier occurs in more than one version record",
                        details=detail,
                    )
                    build_errors.append(error)
                    rejected[group["object_id"]].append(error)

    current_declarations: dict[str, list[str]] = defaultdict(list)
    for group in groups:
        unique_currents = sorted(set(group["declared_currents"]))
        if len(unique_currents) > 1:
            error = _error(
                errors.MULTIPLE_CURRENT,
                object_id=group["object_id"],
                version_id=None,
                message="the object declares more than one current version",
                details={"current_version_ids": unique_currents},
            )
            build_errors.append(error)
            rejected[group["object_id"]].append(error)
        for current_id in unique_currents:
            current_declarations[current_id].append(group["object_id"])

    current_owner_multiples = {
        current_id: owners
        for current_id, owners in current_declarations.items()
        if len(set(owners)) > 1
    }
    for current_id, owners in sorted(current_owner_multiples.items()):
        for owner in sorted(set(owners)):
            error = _error(
                errors.MULTIPLE_CURRENT,
                object_id=owner,
                version_id=current_id,
                message="a current version identifier points to more than one object",
                details={"objects": sorted(set(owners))},
            )
            build_errors.append(error)
            rejected[owner].append(error)

    for group in groups:
        if not group["versions"]:
            error = _error(
                errors.EMPTY_DOCUMENT,
                object_id=group["object_id"],
                version_id=None,
                message="document has no version objects",
            )
            build_errors.append(error)
            rejected[group["object_id"]].append(error)
            continue

        version_numbers: Counter[int | None] = Counter()
        for version in group["versions"]:
            version_no = version["version_no"]
            version_numbers[version_no] += 1
            object_id_by_version.setdefault(version["version_id"], group["object_id"])
            if version_no is None or version_no <= 0:
                error = _error(
                    errors.INVALID_VERSION_NUMBER,
                    object_id=group["object_id"],
                    version_id=version["version_id"],
                    message="version number must be a positive integer",
                    details={"version_no": version_no},
                )
                build_errors.append(error)
                rejected[group["object_id"]].append(error)

        duplicates = sorted(
            int(number)
            for number, count in version_numbers.items()
            if number is not None and count > 1
        )
        for number in duplicates:
            error = _error(
                errors.DUPLICATE_VERSION,
                object_id=group["object_id"],
                version_id=None,
                message="version number occurs more than once in the object chain",
                details={"version_no": number},
            )
            build_errors.append(error)
            rejected[group["object_id"]].append(error)

        valid_numbers = [int(n) for n in version_numbers if n is not None and n > 0]
        if valid_numbers:
            maximum = max(valid_numbers)
            present = set(valid_numbers)
            for missing in range(1, maximum + 1):
                if missing not in present:
                    error = _error(
                        errors.CHAIN_GAP,
                        object_id=group["object_id"],
                        version_id=None,
                        message="version chain has a missing sequence number",
                        details={"missing_version_no": missing, "max_version_no": maximum},
                    )
                    build_errors.append(error)
                    rejected[group["object_id"]].append(error)

        unique_currents = sorted(set(group["declared_currents"]))
        known_ids = {version["version_id"] for version in group["versions"]}
        for current_id in unique_currents:
            if current_id not in known_ids:
                error = _error(
                    errors.CURRENT_VERSION_NOT_FOUND,
                    object_id=group["object_id"],
                    version_id=current_id,
                    message="declared current version is not present in the object chain",
                )
                build_errors.append(error)
                rejected[group["object_id"]].append(error)

    known_version_ids = set(object_id_by_version)
    invalid_by_dangling: set[str] = set()
    for reference in references:
        source = reference["source_version_id"]
        target = reference["target_version_id"]
        missing = []
        if source not in known_version_ids:
            missing.append({"endpoint": "source", "version_id": source})
        if target not in known_version_ids:
            missing.append({"endpoint": "target", "version_id": target})
        reference["valid"] = not missing
        reference["missing_endpoints"] = missing
        if not missing:
            continue
        known_objects = []
        if source in object_id_by_version:
            known_objects.append(object_id_by_version[source])
        if target in object_id_by_version:
            known_objects.append(object_id_by_version[target])
        for object_id in sorted(set(known_objects)):
            invalid_by_dangling.add(object_id)
        error = _error(
            errors.DANGLING_REFERENCE,
            object_id=sorted(set(known_objects))[0] if known_objects else None,
            version_id=(source if source not in known_version_ids else target),
            message="reference adjacency contains a dangling version identifier",
            details={
                "reference_id": reference["reference_id"],
                "missing_endpoints": missing,
                "objects": sorted(set(known_objects)),
            },
        )
        build_errors.append(error)
        for object_id in sorted(set(known_objects)):
            rejected[object_id].append(error)

    chains: dict[str, dict[str, Any]] = {}
    invalid_object_ids = set(rejected) | invalid_by_dangling
    for group in groups:
        object_id = group["object_id"]
        if object_id in invalid_object_ids:
            continue
        versions = sorted(group["versions"], key=lambda item: (item["version_no"], item["version_id"]))
        declared = sorted(set(group["declared_currents"]))
        current_id = declared[0] if declared else versions[-1]["version_id"]
        chain_versions = []
        for position, version in enumerate(versions):
            prev_id = versions[position - 1]["version_id"] if position else None
            next_id = versions[position + 1]["version_id"] if position + 1 < len(versions) else None
            chain_versions.append(
                {
                    **version,
                    "position": position + 1,
                    "prev_version_id": prev_id,
                    "next_version_id": next_id,
                    "is_current": version["version_id"] == current_id,
                    "initial_state": "current" if version["version_id"] == current_id else "history",
                }
            )
        chains[object_id] = {
            "object_id": object_id,
            "title": group["title"],
            "kind": group["kind"],
            "head_version_id": current_id,
            "current_version_id": current_id,
            "history_version_ids": [
                version["version_id"]
                for version in chain_versions
                if version["version_id"] != current_id
            ],
            "versions": chain_versions,
        }

    rejected_summaries = {}
    for object_id, object_errors in sorted(rejected.items()):
        rejected_summaries[object_id] = {
            "error_codes": sorted({item["code"] for item in object_errors}),
            "errors": object_errors,
        }
    for object_id in sorted(invalid_by_dangling - set(rejected_summaries)):
        dangling_errors = [
            item
            for item in build_errors
            if object_id in item.get("details", {}).get("objects", [])
        ]
        rejected_summaries[object_id] = {
            "error_codes": sorted({item["code"] for item in dangling_errors}),
            "errors": dangling_errors,
        }

    valid_reference_ids = [ref["reference_id"] for ref in references if ref["valid"]]
    return {
        "documents": [
            {
                "object_id": group["object_id"],
                "title": group["title"],
                "kind": group["kind"],
                "declared_currents": sorted(set(group["declared_currents"])),
                "version_ids": [version["version_id"] for version in group["versions"]],
            }
            for group in groups
        ],
        "versions": [
            version
            for group in groups
            if group["object_id"] not in invalid_object_ids
            for version in sorted(
                group["versions"], key=lambda item: (item["version_no"], item["version_id"])
            )
        ],
        "references": references,
        "requests": requests,
        "chains": chains,
        "errors": build_errors,
        "rejected_objects": rejected_summaries,
        "valid_reference_ids": valid_reference_ids,
        "stats": {
            "documents": len(groups),
            "valid_chains": len(chains),
            "rejected_objects": len(rejected_summaries),
            "versions": sum(len(group["versions"]) for group in groups),
            "references": len(references),
            "dangling_references": sum(1 for ref in references if not ref["valid"]),
            "requests": len(requests),
        },
    }

