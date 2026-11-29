from __future__ import annotations

import fnmatch
from typing import Any, Iterable

from .model import Artifact, KernelState
from .util import canonical_json, sha256_value


def _as_list(value: Any, default: list[str] | None = None) -> list[str]:
    if value is None:
        return list(default or [])
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


def _labels(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items()}


def _normalise_raw_rule(document: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    schema = str(document["schema"])
    rule_id = str(raw.get("rule_id") or raw.get("id"))

    if schema.endswith("/v1"):
        channels = _as_list(raw.get("channel", "*"))
        match = raw.get("match") or {}
        globs = _as_list(
            match.get("coordinate_globs", match.get("coordinate", ["*"])),
            ["*"],
        )
        versions = _as_list(
            match.get("versions", match.get("version_prefix", ["*"])),
            ["*"],
        )
        labels = _labels(match.get("labels", {}))
        action = str(raw.get("effect", raw.get("action", "deny"))).lower()
    elif schema.endswith("/v2"):
        channels = _as_list(raw.get("channels", "*"))
        select = raw.get("select") or raw.get("match") or {}
        globs = _as_list(
            select.get("coordinate_globs", select.get("coordinates", ["*"])),
            ["*"],
        )
        versions = _as_list(select.get("versions", ["*"]), ["*"])
        labels = _labels(select.get("labels", {}))
        action = str(raw.get("action", raw.get("effect", "deny"))).lower()
    elif schema.endswith("/v3"):
        channels = _as_list(raw.get("channel_selector", raw.get("channels", "*")))
        select = (
            raw.get("artifact_selector")
            or raw.get("selector")
            or raw.get("select")
            or {}
        )
        globs = _as_list(
            select.get("coordinate_globs", select.get("coordinates", ["*"])),
            ["*"],
        )
        versions = _as_list(select.get("versions", ["*"]), ["*"])
        labels = _labels(select.get("labels", {}))
        action = str(raw.get("effect", raw.get("action", "deny"))).lower()
    else:
        channels = _as_list(raw.get("channels", raw.get("channel", "*")))
        select = raw.get("select") or raw.get("match") or raw.get("selector") or {}
        globs = _as_list(
            select.get("coordinate_globs", select.get("coordinates", ["*"])),
            ["*"],
        )
        versions = _as_list(select.get("versions", ["*"]), ["*"])
        labels = _labels(select.get("labels", {}))
        action = str(raw.get("action", raw.get("effect", "deny"))).lower()

    channels = sorted(set(channels))
    globs = sorted(set(globs))
    versions = sorted(set(versions))
    labels = dict(sorted(labels.items()))

    selector = {
        "coordinate_globs": globs,
        "versions": versions,
        "labels": labels,
    }
    conflict_key = "|".join(
        [
            ",".join(channels),
            canonical_json(selector),
        ]
    )
    return {
        "rule_id": rule_id,
        "channels": channels,
        "selector": selector,
        "action": action,
        "allow_replace": bool(raw.get("allow_replace", True)),
        "require_dependencies": bool(raw.get("require_dependencies", True)),
        "priority": int(raw.get("priority", 0)),
        "conflict_key": conflict_key,
        "source": {
            "document_id": str(document["document_id"]),
            "schema": schema,
            "version": document["version"],
            "declared_seq": int(document["declared_seq"]),
            "rule_id": rule_id,
        },
        "source_rule": raw,
        "normalized_digest": sha256_value(
            {
                "rule_id": rule_id,
                "channels": channels,
                "selector": selector,
                "action": action,
                "allow_replace": bool(raw.get("allow_replace", True)),
                "require_dependencies": bool(raw.get("require_dependencies", True)),
                "priority": int(raw.get("priority", 0)),
                "source": {
                    "document_id": str(document["document_id"]),
                    "version": document["version"],
                    "declared_seq": int(document["declared_seq"]),
                },
            }
        ),
    }


def normalise_document(document: dict[str, Any]) -> dict[str, Any]:
    rules = [
        _normalise_raw_rule(document, raw)
        for raw in document.get("rules", [])
    ]
    return {
        "document_id": str(document["document_id"]),
        "schema": str(document["schema"]),
        "version": document["version"],
        "declared_seq": int(document["declared_seq"]),
        "rule_count": len(rules),
        "rules": rules,
        "document_digest": sha256_value(document),
    }


def normalise_policies(
    documents: dict[str, dict[str, Any]],
    policy_order: Iterable[str],
    active_ids: Iterable[str],
) -> dict[str, Any]:
    active_set = set(active_ids)
    ordered_ids = list(policy_order)
    ordered_ids.extend(
        document_id
        for document_id in sorted(documents)
        if document_id not in set(ordered_ids)
    )

    catalogue: list[dict[str, Any]] = []
    all_rules: list[dict[str, Any]] = []
    for document_id in ordered_ids:
        document = documents[document_id]
        normalised = normalise_document(document)
        normalised["active"] = document_id in active_set
        catalogue.append(
            {
                "document_id": normalised["document_id"],
                "schema": normalised["schema"],
                "version": normalised["version"],
                "declared_seq": normalised["declared_seq"],
                "rule_count": normalised["rule_count"],
                "active": normalised["active"],
                "document_digest": normalised["document_digest"],
            }
        )
        for rule in normalised["rules"]:
            all_rules.append(rule)

    active_rules = [
        rule
        for rule in all_rules
        if rule["source"]["document_id"] in active_set
    ]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for rule in active_rules:
        grouped.setdefault(rule["conflict_key"], []).append(rule)

    effective_rules: list[dict[str, Any]] = []
    overridden_rules: list[dict[str, Any]] = []
    for conflict_key, rows in sorted(grouped.items()):
        rows.sort(
            key=lambda row: (
                int(row["source"]["declared_seq"]),
                int(row["priority"]),
                row["source"]["document_id"],
                row["rule_id"],
            )
        )
        winner = rows[-1]
        effective_rules.append(
            {
                **winner,
                "effective": True,
                "shadowed_rule_ids": [
                    row["rule_id"] for row in rows[:-1]
                ],
            }
        )
        for old in rows[:-1]:
            overridden_rules.append(
                {
                    "conflict_key": conflict_key,
                    "rule_id": old["rule_id"],
                    "source": dict(old["source"]),
                    "superseded_by": {
                        **winner["source"],
                        "normalized_digest": winner["normalized_digest"],
                    },
                    "old_action": old["action"],
                    "new_action": winner["action"],
                }
            )

    effective_rules.sort(
        key=lambda row: (
            ",".join(row["channels"]),
            canonical_json(row["selector"]),
            row["rule_id"],
        )
    )
    overridden_rules.sort(
        key=lambda row: (
            row["source"]["declared_seq"],
            row["rule_id"],
            row["superseded_by"]["declared_seq"],
        )
    )
    return {
        "catalogue": catalogue,
        "active_documents": [
            document_id for document_id in ordered_ids if document_id in active_set
        ],
        "inactive_documents": [
            document_id for document_id in ordered_ids if document_id not in active_set
        ],
        "catalogue_rules": all_rules,
        "effective_rules": effective_rules,
        "overridden_rules": overridden_rules,
        "normalization_digest": sha256_value(
            {
                "active_documents": [
                    document_id
                    for document_id in ordered_ids
                    if document_id in active_set
                ],
                "effective_rules": effective_rules,
                "overridden_rules": overridden_rules,
            }
        ),
    }


def _version_matches(version: str, patterns: list[str]) -> bool:
    return any(
        fnmatch.fnmatchcase(version, pattern)
        or version == pattern
        for pattern in patterns
    )


def _labels_match(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    for key, value in expected.items():
        if key not in actual:
            return False
        if isinstance(value, list):
            if actual[key] not in value:
                return False
        elif actual[key] != value:
            return False
    return True


def rule_matches(rule: dict[str, Any], artifact: Artifact, channel_id: str) -> bool:
    if channel_id not in rule["channels"] and "*" not in rule["channels"]:
        return False
    selector = rule["selector"]
    coordinate_match = any(
        fnmatch.fnmatchcase(artifact.coordinate, pattern)
        for pattern in selector["coordinate_globs"]
    )
    if not coordinate_match:
        return False
    if not _version_matches(artifact.version, selector["versions"]):
        return False
    return _labels_match(artifact.labels, selector["labels"])


def select_rule(
    normalized: dict[str, Any],
    artifact: Artifact,
    channel_id: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    matches = [
        rule
        for rule in normalized["effective_rules"]
        if rule_matches(rule, artifact, channel_id)
    ]
    if not matches:
        return None, []
    matches.sort(
        key=lambda row: (
            int(row["source"]["declared_seq"]),
            int(row["priority"]),
            row["source"]["document_id"],
            row["rule_id"],
        )
    )
    return matches[-1], matches[:-1]


def policy_view(state: KernelState) -> dict[str, Any]:
    return normalise_policies(
        state.policy_documents,
        state.policy_order,
        state.active_policy_ids,
    )


def selected_action(
    normalized: dict[str, Any],
    artifact: Artifact,
    channel_id: str,
) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]]]:
    rule, shadowed = select_rule(normalized, artifact, channel_id)
    if rule is None:
        return "deny", None, []
    return str(rule["action"]), rule, shadowed
