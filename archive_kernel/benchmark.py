"""Full-recompute baseline and incremental consistency checks."""

from __future__ import annotations

from typing import Any, Iterable

from .engine import ArchiveKernel
from .models import (
    CanonicalizationError,
    NormalizedMaterial,
    canonical_event_type,
    stable_json,
)
from .normalizer import NormalizationResult


def build_full_baseline(
    materials: Iterable[NormalizedMaterial] | NormalizationResult,
    events: Iterable[dict[str, Any]],
    *,
    clearance: str = "internal",
) -> ArchiveKernel:
    kernel = ArchiveKernel(
        materials,
        clearance=clearance,
        emit_stderr=False,
        full_recompute=True,
    )
    kernel.process_events(events)
    kernel.recompute_all(event_id="baseline-final")
    return kernel


def _semantic_case(case_result: dict[str, Any]) -> dict[str, Any]:
    value = dict(case_result)
    value.pop("revision", None)
    value.pop("updated_by_event_id", None)
    return value


def _effective_map(kernel: ArchiveKernel) -> dict[tuple[str, str, str], list]:
    result: dict[tuple[str, str, str], list] = {}
    for item in kernel.effective_versions():
        key = (
            item["case_no"],
            item["trial_stage"],
            item["material_type"],
        )
        result.setdefault(key, []).append(
            {
                "material_id": item["material_id"],
                "version_no": item["version_no"],
                "content_digest": item["content_digest"],
                "source_schema_version": item["source_schema_version"],
                "trace_chain": item["trace_chain"],
                "origin_id": item["origin_id"],
            }
        )
    return result


def _diff_values(
    incremental: Any,
    baseline: Any,
    field_name: str,
    differences: dict[str, Any],
) -> None:
    if stable_json(incremental) != stable_json(baseline):
        differences[field_name] = {
            "incremental": incremental,
            "baseline": baseline,
        }


def _scope_audit(
    incremental: ArchiveKernel,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    events_by_id = {item.get("event_id"): item for item in events}
    violations: list[dict[str, Any]] = []
    checked_entries = 0
    for entry in incremental.recompute_log:
        event_id = entry["event_id"]
        event = events_by_id.get(event_id)
        if event is None:
            continue
        checked_entries += 1
        expected_keys = _expected_keys(event, incremental)
        actual_key = (
            entry["case_no"],
            entry["trial_stage"],
            entry["material_type"],
        )
        if actual_key not in expected_keys:
            violations.append(
                {
                    "event_id": event_id,
                    "actual_key": list(actual_key),
                    "expected_keys": [
                        list(item) for item in sorted(expected_keys)
                    ],
                }
            )
    return {
        "checked_entries": checked_entries,
        "violation_count": len(violations),
        "violations": violations,
        "ok": not violations,
    }


def _expected_keys(
    event: dict[str, Any], kernel: ArchiveKernel
) -> set[tuple[str, str, str]]:
    event_type_value = (
        event.get("event_type") or event.get("type") or event.get("kind")
    )
    try:
        event_type = canonical_event_type(event_type_value)
    except CanonicalizationError:
        return set()
    if event_type == "replace":
        old_id = (
            event.get("old_material_id")
            or event.get("oldMaterialId")
            or event.get("from_material_id")
        )
        new_id = (
            event.get("new_material_id")
            or event.get("newMaterialId")
            or event.get("to_material_id")
        )
        if not old_id or not new_id:
            return set()
        ids = [old_id, new_id]
    else:
        ids = []
    for key in ("material_ids", "materialIds"):
        value = event.get(key)
        if isinstance(value, list):
            ids.extend(str(item) for item in value)
    for key in ("material_id", "materialId", "target_material_id"):
        value = event.get(key)
        if value is not None:
            ids.append(str(value))
    return {
        (
            kernel.materials[item].case_no,
            kernel.materials[item].trial_stage,
            kernel.materials[item].material_type,
        )
        for item in ids
        if item in kernel.materials
    }


def compare_kernels(
    incremental: ArchiveKernel,
    baseline: ArchiveKernel,
    *,
    queries: Iterable[dict[str, Any]] = (),
    events: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    baseline_effective = _effective_map(baseline)
    incremental_effective = _effective_map(incremental)
    all_keys = sorted(
        set(incremental.type_results)
        | set(baseline.type_results)
        | set(incremental_effective)
        | set(baseline_effective)
    )
    per_case_type: list[dict[str, Any]] = []
    total_differences = 0
    for key in all_keys:
        inc_conclusion = incremental.type_results.get(key)
        base_conclusion = baseline.type_results.get(key)
        differences: dict[str, Any] = {}
        inc_semantic = (
            inc_conclusion.semantic_dict()
            if inc_conclusion is not None
            else None
        )
        base_semantic = (
            base_conclusion.semantic_dict()
            if base_conclusion is not None
            else None
        )
        if inc_semantic is None or base_semantic is None:
            _diff_values(inc_semantic, base_semantic, "conclusion", differences)
        else:
            for field_name in sorted(set(inc_semantic) | set(base_semantic)):
                _diff_values(
                    inc_semantic.get(field_name),
                    base_semantic.get(field_name),
                    field_name,
                    differences,
                )
        _diff_values(
            incremental_effective.get(key, []),
            baseline_effective.get(key, []),
            "effective_versions",
            differences,
        )
        if differences:
            total_differences += len(differences)
        per_case_type.append(
            {
                "case_no": key[0],
                "trial_stage": key[1],
                "material_type": key[2],
                "differences": differences,
            }
        )

    case_keys = sorted(
        set(incremental.case_results) | set(baseline.case_results)
    )
    case_differences: list[dict[str, Any]] = []
    for key in case_keys:
        inc_value = incremental.case_results.get(key)
        base_value = baseline.case_results.get(key)
        differences = {}
        if inc_value is None or base_value is None:
            _diff_values(inc_value, base_value, "case_conclusion", differences)
        else:
            inc_semantic = _semantic_case(inc_value)
            base_semantic = _semantic_case(base_value)
            for field_name in sorted(set(inc_semantic) | set(base_semantic)):
                _diff_values(
                    inc_semantic.get(field_name),
                    base_semantic.get(field_name),
                    field_name,
                    differences,
                )
        if differences:
            total_differences += len(differences)
        case_differences.append(
            {
                "case_no": key[0],
                "trial_stage": key[1],
                "differences": differences,
            }
        )

    search_differences: list[dict[str, Any]] = []
    for query in queries:
        inc_result = incremental.search(**query)
        base_result = baseline.search(**query)
        differences = {}
        for field_name in ("clearance", "hit_count", "hits"):
            _diff_values(
                inc_result.get(field_name),
                base_result.get(field_name),
                field_name,
                differences,
            )
        search_differences.append(
            {
                "query": dict(query),
                "differences": differences,
            }
        )
        total_differences += len(differences)

    chain_equal = stable_json(
        incremental.chain_snapshot()
    ) == stable_json(baseline.chain_snapshot())
    state_equal = stable_json(
        {
            "materials": incremental.material_snapshot(),
            "effective": incremental.effective_versions(),
            "chains": incremental.chain_snapshot(),
        }
    ) == stable_json(
        {
            "materials": baseline.material_snapshot(),
            "effective": baseline.effective_versions(),
            "chains": baseline.chain_snapshot(),
        }
    )
    scope_audit = (
        _scope_audit(incremental, list(events))
        if events is not None
        else {"ok": True, "violation_count": 0, "violations": []}
    )
    return {
        "ok": (
            total_differences == 0
            and chain_equal
            and state_equal
            and scope_audit["ok"]
        ),
        "summary": {
            "type_difference_count": total_differences,
            "chain_equal": chain_equal,
            "state_equal": state_equal,
            "scope_audit_ok": scope_audit["ok"],
            "case_type_entries": len(per_case_type),
            "queries_checked": len(search_differences),
        },
        "per_case_type": per_case_type,
        "case_differences": case_differences,
        "search_differences": search_differences,
        "scope_audit": scope_audit,
    }


def state_projection(kernel: ArchiveKernel) -> dict[str, Any]:
    return {
        "materials": kernel.material_snapshot(),
        "material_states": [
            kernel.states[material_id].to_dict()
            for material_id in sorted(kernel.states)
        ],
        "effective_versions": kernel.effective_versions(),
        "type_conclusions": [
            kernel.type_results[key].to_dict()
            for key in sorted(kernel.type_results)
        ],
        "archive_conclusions": [
            kernel.case_results[key]
            for key in sorted(kernel.case_results)
        ],
        "chains": kernel.chain_snapshot(),
        "recompute_log": list(kernel.recompute_log),
        "processed_events": [
            {
                "event_id": item["event_id"],
                "event_hash": item["event_hash"],
                "logical_time": item["logical_time"],
                "sequence": item["sequence"],
                "status": item["status"],
                "errors": item.get("errors", []),
            }
            for item in kernel.processed_event_snapshot()
        ],
    }


def compare_restart(
    uninterrupted: ArchiveKernel,
    resumed: ArchiveKernel,
) -> dict[str, Any]:
    left = state_projection(uninterrupted)
    right = state_projection(resumed)
    equal = stable_json(left) == stable_json(right)
    differences: list[dict[str, Any]] = []
    if not equal:
        if stable_json(left["materials"]) != stable_json(right["materials"]):
            differences.append({"section": "materials"})
        if stable_json(left["material_states"]) != stable_json(
            right["material_states"]
        ):
            differences.append({"section": "material_states"})
        if stable_json(left["effective_versions"]) != stable_json(
            right["effective_versions"]
        ):
            differences.append({"section": "effective_versions"})
        if stable_json(left["type_conclusions"]) != stable_json(
            right["type_conclusions"]
        ):
            differences.append({"section": "type_conclusions"})
        if stable_json(left["archive_conclusions"]) != stable_json(
            right["archive_conclusions"]
        ):
            differences.append({"section": "archive_conclusions"})
        if stable_json(left["chains"]) != stable_json(right["chains"]):
            differences.append({"section": "chains"})
        if stable_json(left["recompute_log"]) != stable_json(
            right["recompute_log"]
        ):
            differences.append({"section": "recompute_log"})
        if stable_json(left["processed_events"]) != stable_json(
            right["processed_events"]
        ):
            differences.append({"section": "processed_events"})
    return {
        "ok": equal,
        "differences": differences,
        "uninterrupted_event_count": len(
            uninterrupted.processed_events
        ),
        "resumed_event_count": len(resumed.processed_events),
    }


def normalization_audit(
    normalization: NormalizationResult,
    content_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    expected: dict[str, dict[str, Any]] = {}
    if content_manifest:
        for item in content_manifest.get("materials", ()):
            expected[str(item["material_id"])] = item

    seen: set[str] = set()
    problems: list[dict[str, Any]] = []
    by_schema: dict[str, int] = {}
    for material in normalization.materials:
        by_schema[material.source_schema_version] = (
            by_schema.get(material.source_schema_version, 0) + 1
        )
        if material.material_id in seen:
            problems.append(
                {
                    "code": "E_DUPLICATE_MATERIAL_ID",
                    "material_id": material.material_id,
                }
            )
        seen.add(material.material_id)
        if material.source_schema_version not in {"v1", "v2", "v3"}:
            problems.append(
                {
                    "code": "E_SOURCE_SCHEMA",
                    "material_id": material.material_id,
                    "source_schema_version": material.source_schema_version,
                }
            )
        if (
            not material.source_ref.source_file
            or material.source_ref.row < 1
            or not material.source_ref.json_path
        ):
            problems.append(
                {
                    "code": "E_SOURCE_REF",
                    "material_id": material.material_id,
                    "source_ref": material.source_ref.to_dict(),
                }
            )
        if expected:
            manifest_item = expected.get(material.material_id)
            if manifest_item is None:
                problems.append(
                    {
                        "code": "E_CONTENT_MANIFEST_MISSING",
                        "material_id": material.material_id,
                    }
                )
            elif (
                manifest_item.get("content_digest")
                != material.content_digest
            ):
                problems.append(
                    {
                        "code": "E_CONTENT_DIGEST_MISMATCH",
                        "material_id": material.material_id,
                        "declared": material.content_digest,
                        "manifest": manifest_item.get("content_digest"),
                    }
                )
    missing = sorted(set(expected) - seen)
    for material_id in missing:
        problems.append(
            {
                "code": "E_NORMALIZED_MATERIAL_MISSING",
                "material_id": material_id,
            }
        )
    rejection_problems = [
        rejection
        for rejection in normalization.rejections
        if not _rejection_is_locatable(rejection)
    ]
    return {
        "ok": not problems and not rejection_problems,
        "material_count": len(normalization.materials),
        "count_by_schema": dict(sorted(by_schema.items())),
        "rejection_count": len(normalization.rejections),
        "locatable_rejection_count": (
            len(normalization.rejections) - len(rejection_problems)
        ),
        "missing_expected_count": len(missing),
        "problems": problems,
        "unlocatable_rejections": rejection_problems,
    }


def _rejection_is_locatable(rejection: dict[str, Any]) -> bool:
    ref = rejection.get("source_ref")
    if not isinstance(ref, dict):
        return False
    return bool(
        rejection.get("code")
        and rejection.get("reason")
        and ref.get("file")
        and ref.get("row") is not None
        and ref.get("column")
    )

