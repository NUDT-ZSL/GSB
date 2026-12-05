from __future__ import annotations

from typing import Any

from .model import CacheState, History, HistoryVersion, Manifest
from .verifier import STATUS_PASSED, inspect_layer


REASON_HISTORY_INCOMPLETE = "RB_HISTORY_INCOMPLETE"
REASON_DEPENDENCY_UNSATISFIABLE = "RB_DEPENDENCY_UNSATISFIABLE"


def build_reference_index(
    manifest: Manifest, history: History
) -> tuple[dict[tuple[str, str], list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    fingerprint_refs: dict[tuple[str, str], list[dict[str, Any]]] = {}
    layer_version_refs: dict[str, list[dict[str, Any]]] = {}

    def add_reference(version: str, sequence: int, layer: Any, is_target: bool = False) -> None:
        key = (layer.layer_id, layer.fingerprint)
        fingerprint_refs.setdefault(key, []).append(
            {
                "version": version,
                "sequence": sequence,
                "length": layer.length,
                "is_target_version": is_target,
            }
        )
        layer_version_refs.setdefault(layer.layer_id, []).append(
            {
                "version": version,
                "sequence": sequence,
                "fingerprint": layer.fingerprint,
                "length": layer.length,
                "is_target_version": is_target,
            }
        )

    for layer in manifest.layers:
        add_reference(manifest.target_version, manifest.version_sequence, layer, True)
    for version in history.versions:
        for layer in version.layers:
            add_reference(version.version, version.sequence, layer, False)
    return fingerprint_refs, layer_version_refs


def _version_sort_key(version: HistoryVersion) -> tuple[int, str]:
    return (-version.sequence, version.released_at or "")


def analyze_reuse(
    manifest: Manifest,
    verification: dict[str, Any],
    history: History,
    fingerprint_refs: dict[tuple[str, str], list[dict[str, Any]]],
    selected_version: HistoryVersion | None = None,
) -> dict[str, Any]:
    sequence_by_id = {item["layer_id"]: item for item in verification["sequence"]}
    reusable_layers: list[dict[str, Any]] = []
    passed_without_cross_reuse: list[dict[str, Any]] = []
    reference_counts: list[dict[str, Any]] = []

    for (layer_id, fingerprint), refs in sorted(fingerprint_refs.items()):
        distinct_versions = sorted({ref["version"] for ref in refs})
        reference_counts.append(
            {
                "layer_id": layer_id,
                "fingerprint": fingerprint,
                "reference_count": len(distinct_versions),
                "total_reference_entries": len(refs),
                "referenced_versions": distinct_versions,
            }
        )

    for layer in manifest.layers:
        result = sequence_by_id.get(layer.layer_id)
        if result is None or result["status"] != STATUS_PASSED:
            continue
        refs = fingerprint_refs.get((layer.layer_id, layer.fingerprint), [])
        history_versions = [ref["version"] for ref in refs if not ref["is_target_version"]]
        reuse_entry = {
            "layer_id": layer.layer_id,
            "length": layer.length,
            "fingerprint": layer.fingerprint,
            "target_version": manifest.target_version,
            "reference_count": len({ref["version"] for ref in refs}),
            "cross_version_references": sorted(set(history_versions)),
            "cross_version_reusable": bool(history_versions),
        }
        if history_versions:
            reusable_layers.append(reuse_entry)
        else:
            passed_without_cross_reuse.append(
                {
                    "layer_id": layer.layer_id,
                    "fingerprint": layer.fingerprint,
                    "reason_code": "ONLY_TARGET_VERSION_REFERENCES_EXACT_FINGERPRINT",
                    "reason": "该已通过层的精确指纹只被期望版本引用，没有跨版本复用证据",
                }
            )

    candidate_reused_layers: list[dict[str, Any]] = []
    candidate_reuse_blockers: list[dict[str, Any]] = []
    if selected_version is not None:
        target_by_id = {layer.layer_id: layer for layer in manifest.layers}
        for candidate_layer in selected_version.layers:
            target_layer = target_by_id.get(candidate_layer.layer_id)
            target_result = sequence_by_id.get(candidate_layer.layer_id)
            exact_reuse = (
                target_layer is not None
                and target_result is not None
                and target_result["status"] == STATUS_PASSED
                and target_layer.fingerprint == candidate_layer.fingerprint
                and target_layer.length == candidate_layer.length
            )
            if exact_reuse:
                candidate_reused_layers.append(
                    {
                        "layer_id": candidate_layer.layer_id,
                        "length": candidate_layer.length,
                        "fingerprint": candidate_layer.fingerprint,
                        "reused_from_version": manifest.target_version,
                        "required_by_version": selected_version.version,
                        "reference_count": len(
                            {
                                ref["version"]
                                for ref in fingerprint_refs.get(
                                    (candidate_layer.layer_id, candidate_layer.fingerprint), []
                                )
                            }
                        ),
                    }
                )
                continue

            reasons: list[str] = []
            reason_codes: list[str] = []
            if target_layer is None:
                reason_codes.append("LAYER_NOT_IN_TARGET_MANIFEST")
                reasons.append("候选版本引用了当前清单中不存在的层标识")
            elif target_result is None or target_result["status"] != STATUS_PASSED:
                reason_codes.append("TARGET_LAYER_NOT_VERIFIED")
                reasons.append(
                    "当前期望版本中的该层未通过校验，不能作为已通过层复用"
                )
            elif target_layer.fingerprint != candidate_layer.fingerprint:
                reason_codes.append("FINGERPRINT_VARIANT_ACROSS_VERSIONS")
                reasons.append(
                    "同一层标识在候选版本与期望版本中的指纹不同，属于不同内容变体"
                )
            if target_layer is not None and target_layer.length != candidate_layer.length:
                reason_codes.append("LENGTH_VARIANT_ACROSS_VERSIONS")
                reasons.append(
                    f"长度跨版本变化: 期望版本 {target_layer.length}，候选版本 {candidate_layer.length}"
                )
            if not reasons:
                reason_codes.append("CANDIDATE_LAYER_NOT_REUSED_FROM_PASSED_SET")
                reasons.append("候选层未命中当前已通过层集合")
            candidate_reuse_blockers.append(
                {
                    "layer_id": candidate_layer.layer_id,
                    "candidate_version": selected_version.version,
                    "candidate_length": candidate_layer.length,
                    "candidate_fingerprint": candidate_layer.fingerprint,
                    "target_fingerprint": target_layer.fingerprint if target_layer else None,
                    "reason_codes": reason_codes,
                    "reason": "；".join(reasons),
                }
            )

    return {
        "reference_counts": reference_counts,
        "cross_version_reusable_layers": reusable_layers,
        "cross_version_reusable_count": len(reusable_layers),
        "passed_layers_without_cross_version_reuse": passed_without_cross_reuse,
        "candidate_reused_layers": candidate_reused_layers,
        "candidate_reused_count": len(candidate_reused_layers),
        "candidate_reuse_blockers": candidate_reuse_blockers,
        "candidate_reuse_blocker_count": len(candidate_reuse_blockers),
    }


def evaluate_rollback(
    manifest: Manifest,
    cache: CacheState,
    verification: dict[str, Any],
    history: History,
) -> dict[str, Any]:
    unresolved_ids = [diagnosis["layer_id"] for diagnosis in verification["diagnostics"]]
    fingerprint_refs, layer_version_refs = build_reference_index(manifest, history)
    sorted_versions = sorted(history.versions, key=_version_sort_key)

    version_evaluations: list[dict[str, Any]] = []
    selected_version: HistoryVersion | None = None
    selected_evaluation: dict[str, Any] | None = None

    for rank, version in enumerate(sorted_versions, start=1):
        checks = [inspect_layer(spec, cache, active_version=version.version) for spec in version.layers]
        verified_ids = [
            spec.layer_id for spec, check in zip(version.layers, checks) if check["status"] == STATUS_PASSED
        ]
        unverified = []
        for spec, check in zip(version.layers, checks):
            if check["status"] != STATUS_PASSED:
                unverified.append(
                    {
                        "layer_id": spec.layer_id,
                        "failure_type": check["failure_type"],
                        "reason": check["reason"],
                        "expected_fingerprint": spec.fingerprint,
                        "observed_fingerprint": check["observed_fingerprint"],
                        "expected_length": spec.length,
                        "observed_length": check["observed_length"],
                    }
                )

        covered_ids = set(version.layer_ids)
        missing_coverage_relative_target = [
            layer_id for layer_id in manifest.layer_ids if layer_id not in covered_ids
        ]
        unresolved_covered = [layer_id for layer_id in unresolved_ids if layer_id in covered_ids]
        coverage_complete = bool(version.complete) and not version.missing_layer_ids
        fingerprints_verified = bool(version.layers) and len(verified_ids) == len(version.layers)
        covers_unresolved = all(layer_id in covered_ids for layer_id in unresolved_ids)
        eligible = coverage_complete and fingerprints_verified and covers_unresolved

        if not coverage_complete:
            eligibility_reason_code = REASON_HISTORY_INCOMPLETE
            eligibility_reason = "历史版本自身覆盖清单不完整"
        elif not covers_unresolved:
            eligibility_reason_code = REASON_DEPENDENCY_UNSATISFIABLE
            eligibility_reason = "历史版本未覆盖全部当前失败/缺失层"
        elif not fingerprints_verified:
            eligibility_reason_code = REASON_DEPENDENCY_UNSATISFIABLE
            eligibility_reason = "历史版本存在指纹或长度未通过校验的依赖层"
        else:
            eligibility_reason_code = None
            eligibility_reason = "满足回退候选条件"

        evaluation = {
            "rank_by_recency": rank,
            "version": version.version,
            "sequence": version.sequence,
            "released_at": version.released_at,
            "complete_flag": version.complete,
            "declared_missing_layer_ids": list(version.missing_layer_ids),
            "coverage_layer_count": len(version.layers),
            "missing_coverage_relative_target": missing_coverage_relative_target,
            "coverage_complete": coverage_complete,
            "covers_unresolved_layers": covers_unresolved,
            "covered_unresolved_layer_ids": unresolved_covered,
            "all_fingerprints_verified": fingerprints_verified,
            "verified_layer_count": len(verified_ids),
            "unverified_layers": unverified,
            "eligible": eligible,
            "ineligible_reason_code": eligibility_reason_code if not eligible else None,
            "ineligible_reason": eligibility_reason if not eligible else None,
            "note": version.note,
        }
        version_evaluations.append(evaluation)
        if eligible and selected_version is None:
            selected_version = version
            selected_evaluation = evaluation

    reuse = analyze_reuse(
        manifest, verification, history, fingerprint_refs, selected_version
    )

    if selected_version is not None and selected_evaluation is not None:
        target_passed_ids = set(verification["metrics"]["cache_hit_layer_ids"])
        candidate_specific_verified_ids = [
            spec.layer_id
            for spec in selected_version.layers
            if spec.layer_id not in target_passed_ids
            or next(
                item
                for item in verification["sequence"]
                if item["layer_id"] == spec.layer_id
            )["declared_fingerprint"]
            != spec.fingerprint
        ]
        locally_verified_bytes = sum(spec.length for spec in selected_version.layers)
        result: dict[str, Any] = {
            "status": "FOUND",
            "reason_code": None,
            "reason_message": "找到最近的完整且可校验历史版本",
            "candidate": {
                "version": selected_version.version,
                "sequence": selected_version.sequence,
                "released_at": selected_version.released_at,
                "selection_rule": "按 sequence 与发布时间倒序，选择首个完整、覆盖全部失败层且候选层指纹全部校验通过的版本",
                "unresolved_layer_ids": unresolved_ids,
                "coverage_layer_count": len(selected_version.layers),
                "verified_layer_count": selected_evaluation["verified_layer_count"],
                "all_layer_fingerprints_verified": True,
                "candidate_reused_layer_count": reuse["candidate_reused_count"],
                "candidate_reused_layer_ids": [
                    item["layer_id"] for item in reuse["candidate_reused_layers"]
                ],
                "candidate_specific_verified_layer_ids": candidate_specific_verified_ids,
                "candidate_reuse_blocker_count": reuse["candidate_reuse_blocker_count"],
                "locally_verified_layer_bytes": locally_verified_bytes,
                "rollback_network_fetch_bytes": 0,
            },
            "version_evaluations": version_evaluations,
            "reuse": reuse,
            "layer_version_reference_index": layer_version_refs,
        }
        return result

    complete_versions = [item for item in version_evaluations if item["coverage_complete"]]
    if not complete_versions:
        reason_code = REASON_HISTORY_INCOMPLETE
        reason_message = (
            "无候选：所有历史版本的覆盖清单均不完整，属于历史版本自身不完整"
        )
    else:
        reason_code = REASON_DEPENDENCY_UNSATISFIABLE
        reason_message = (
            "无候选：存在完整历史版本，但没有版本同时覆盖全部失败层并使各层指纹校验通过，"
            "属于依赖/指纹不可满足"
        )
    return {
        "status": "NO_CANDIDATE",
        "reason_code": reason_code,
        "reason_message": reason_message,
        "candidate": None,
        "version_evaluations": version_evaluations,
        "reuse": reuse,
        "layer_version_reference_index": layer_version_refs,
    }
