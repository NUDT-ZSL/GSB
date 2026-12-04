from __future__ import annotations

import json
from typing import Any, Iterable

from .engine import adjudicate
from .models import ParsedInput
from .reference import compute_reference


_STATE_FIELDS = (
    "lease_state",
    "lease_expires_at",
    "remaining_seconds",
    "version_lagging",
    "exclusion_reason",
    "excluded_at",
    "winner_instance_id",
)


def _difference(
    differences: list[dict[str, Any]],
    *,
    logical_time: str | None,
    org_id: str | None,
    instance_id: str | None,
    field: str,
    expected: Any,
    actual: Any,
) -> None:
    differences.append(
        {
            "logical_time": logical_time,
            "org_id": org_id,
            "instance_id": instance_id,
            "field": field,
            "expected": expected,
            "actual": actual,
        }
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _compare_mapping(
    differences: list[dict[str, Any]],
    *,
    logical_time: str,
    org_id: str | None,
    instance_id: str | None,
    prefix: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
    skip: Iterable[str] = (),
) -> None:
    skipped = set(skip)
    for key in sorted(set(expected) | set(actual)):
        if key in skipped:
            continue
        exp = expected.get(key)
        act = actual.get(key)
        if exp == act:
            continue
        if isinstance(exp, dict) and isinstance(act, dict):
            _compare_mapping(
                differences,
                logical_time=logical_time,
                org_id=org_id,
                instance_id=instance_id,
                prefix=f"{prefix}.{key}" if prefix else key,
                expected=exp,
                actual=act,
            )
        else:
            _difference(
                differences,
                logical_time=logical_time,
                org_id=org_id,
                instance_id=instance_id,
                field=f"{prefix}.{key}" if prefix else key,
                expected=exp,
                actual=act,
            )


def _compare_checkpoints(
    differences: list[dict[str, Any]],
    expected_checkpoints: list[dict[str, Any]],
    actual_checkpoints: list[dict[str, Any]],
) -> int:
    checked = 0
    expected_by_time = {item["logical_time"]: item for item in expected_checkpoints}
    actual_by_time = {item["logical_time"]: item for item in actual_checkpoints}
    for logical_time in sorted(set(expected_by_time) | set(actual_by_time)):
        exp = expected_by_time.get(logical_time)
        act = actual_by_time.get(logical_time)
        if exp is None or act is None:
            _difference(
                differences,
                logical_time=logical_time,
                org_id=None,
                instance_id=None,
                field="checkpoint.presence",
                expected="present" if exp is not None else "missing",
                actual="present" if act is not None else "missing",
            )
            continue
        checked += 1
        if exp.get("event_seqs") != act.get("event_seqs"):
            _difference(
                differences,
                logical_time=logical_time,
                org_id=None,
                instance_id=None,
                field="checkpoint.event_seqs",
                expected=exp.get("event_seqs"),
                actual=act.get("event_seqs"),
            )
        if exp.get("directory_version") != act.get("directory_version"):
            _difference(
                differences,
                logical_time=logical_time,
                org_id=None,
                instance_id=None,
                field="checkpoint.directory_version",
                expected=exp.get("directory_version"),
                actual=act.get("directory_version"),
            )

        expected_instances = exp.get("instances", {})
        actual_instances = act.get("instances", {})
        for instance_id in sorted(set(expected_instances) | set(actual_instances)):
            expected_state = expected_instances.get(instance_id)
            actual_state = actual_instances.get(instance_id)
            checked += 1
            if expected_state is None or actual_state is None:
                _difference(
                    differences,
                    logical_time=logical_time,
                    org_id=(expected_state or actual_state or {}).get("org_id"),
                    instance_id=instance_id,
                    field="instance.presence",
                    expected="present" if expected_state is not None else "missing",
                    actual="present" if actual_state is not None else "missing",
                )
                continue
            for field_name in _STATE_FIELDS:
                if expected_state.get(field_name) != actual_state.get(field_name):
                    _difference(
                        differences,
                        logical_time=logical_time,
                        org_id=expected_state.get("org_id"),
                        instance_id=instance_id,
                        field=f"instance.{field_name}",
                        expected=expected_state.get(field_name),
                        actual=actual_state.get(field_name),
                    )

        expected_directory = exp.get("directory", {})
        actual_directory = act.get("directory", {})
        for org_id in sorted(set(expected_directory) | set(actual_directory)):
            expected_entry = expected_directory.get(org_id)
            actual_entry = actual_directory.get(org_id)
            checked += 1
            if expected_entry is None or actual_entry is None:
                _difference(
                    differences,
                    logical_time=logical_time,
                    org_id=org_id,
                    instance_id=None,
                    field="directory.presence",
                    expected="present" if expected_entry is not None else "missing",
                    actual="present" if actual_entry is not None else "missing",
                )
                continue
            if _canonical(expected_entry) == _canonical(actual_entry):
                continue
            source_instance_id = expected_entry.get("source_instance_id") or actual_entry.get(
                "source_instance_id"
            )
            _compare_mapping(
                differences,
                logical_time=logical_time,
                org_id=org_id,
                instance_id=source_instance_id,
                prefix="directory",
                expected=expected_entry,
                actual=actual_entry,
            )
    return checked


def _compare_snapshots(
    differences: list[dict[str, Any]],
    expected_snapshots: list[dict[str, Any]],
    actual_snapshots: list[dict[str, Any]],
) -> int:
    checked = 0
    expected_by_version = {
        int(item["directory_version"]): item for item in expected_snapshots
    }
    actual_by_version = {
        int(item["directory_version"]): item for item in actual_snapshots
    }
    for version in sorted(set(expected_by_version) | set(actual_by_version)):
        exp = expected_by_version.get(version)
        act = actual_by_version.get(version)
        if exp is None or act is None:
            _difference(
                differences,
                logical_time=(exp or act or {}).get("logical_time"),
                org_id=None,
                instance_id=None,
                field="snapshot.presence",
                expected="present" if exp is not None else "missing",
                actual="present" if act is not None else "missing",
            )
            continue
        checked += 1
        if exp.get("logical_time") != act.get("logical_time"):
            _difference(
                differences,
                logical_time=exp.get("logical_time"),
                org_id=None,
                instance_id=None,
                field="snapshot.logical_time",
                expected=exp.get("logical_time"),
                actual=act.get("logical_time"),
            )
        expected_directory = exp.get("directory", {})
        actual_directory = act.get("directory", {})
        for org_id in sorted(set(expected_directory) | set(actual_directory)):
            expected_entry = expected_directory.get(org_id)
            actual_entry = actual_directory.get(org_id)
            checked += 1
            if expected_entry is None or actual_entry is None:
                _difference(
                    differences,
                    logical_time=exp.get("logical_time"),
                    org_id=org_id,
                    instance_id=None,
                    field="snapshot.directory.presence",
                    expected="present" if expected_entry is not None else "missing",
                    actual="present" if actual_entry is not None else "missing",
                )
            elif _canonical(expected_entry) != _canonical(actual_entry):
                source_instance_id = expected_entry.get("source_instance_id") or actual_entry.get(
                    "source_instance_id"
                )
                _compare_mapping(
                    differences,
                    logical_time=exp.get("logical_time") or "",
                    org_id=org_id,
                    instance_id=source_instance_id,
                    prefix="snapshot.directory",
                    expected=expected_entry,
                    actual=actual_entry,
                )
    return checked


def verify_reference(parsed: ParsedInput, *, main_result: dict[str, Any] | None = None) -> dict[str, Any]:
    actual = main_result if main_result is not None else adjudicate(parsed)
    expected = compute_reference(parsed)
    differences: list[dict[str, Any]] = []
    checked_checkpoints = _compare_checkpoints(
        differences,
        expected.get("checkpoints", []),
        actual.get("checkpoints", []),
    )
    checked_snapshots = _compare_snapshots(
        differences,
        expected.get("snapshots", []),
        actual.get("snapshots", []),
    )
    if expected.get("latest_directory_version") != actual.get("latest_directory_version"):
        _difference(
            differences,
            logical_time=None,
            org_id=None,
            instance_id=None,
            field="latest_directory_version",
            expected=expected.get("latest_directory_version"),
            actual=actual.get("latest_directory_version"),
        )
    return {
        "ok": not differences,
        "checked_checkpoints": checked_checkpoints,
        "checked_snapshots": checked_snapshots,
        "difference_count": len(differences),
        "differences": differences,
        "reference": {
            "calculator": expected.get("calculator"),
            "latest_directory_version": expected.get("latest_directory_version"),
        },
    }
