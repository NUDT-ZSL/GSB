from __future__ import annotations

from typing import Any

from .model import ClassroomEvent, Manifest
from .verifier import (
    FAILURE_CACHE_GAP,
    FAILURE_LENGTH_MISMATCH,
    FAILURE_SILENT_CORRUPTION,
    STATUS_PASSED,
)


VERDICT_LOADABLE = "可装载"
VERDICT_FETCH = "需补取"
VERDICT_ROLLBACK = "需回退"

VERDICT_CODES = {
    VERDICT_LOADABLE: "LOADABLE",
    VERDICT_FETCH: "FETCH_REQUIRED",
    VERDICT_ROLLBACK: "ROLLBACK_REQUIRED",
}


def adjudicate(
    manifest: Manifest,
    event: ClassroomEvent | None,
    verification: dict[str, Any],
    rollback: dict[str, Any],
) -> dict[str, Any]:
    metrics = verification["metrics"]
    diagnostics = verification["diagnostics"]
    failure_types = sorted({diagnosis["failure_type"] for diagnosis in diagnostics})
    has_silent_corruption = FAILURE_SILENT_CORRUPTION in failure_types
    has_length_mismatch = FAILURE_LENGTH_MISMATCH in failure_types
    has_cache_gap = FAILURE_CACHE_GAP in failure_types
    candidate = rollback.get("candidate")
    rollback_found = rollback.get("status") == "FOUND" and candidate is not None

    event_expected = event.expected_version if event is not None else manifest.target_version
    version_alignment = event_expected == manifest.target_version

    if (
        metrics["failed_layer_count"] == 0
        and metrics["unchecked_layer_count"] == 0
        and metrics["cache_hit_layer_count"] == metrics["layer_total"]
    ):
        verdict = VERDICT_LOADABLE
        code = VERDICT_CODES[verdict]
        decision_reason = "拓扑序全部层指纹与长度校验通过，缓存命中完整"
        action = "允许终端装载课堂期望版本"
        basis_failure_types: list[str] = []
        recommended_version = manifest.target_version
    elif (has_silent_corruption or has_length_mismatch) and rollback_found:
        verdict = VERDICT_ROLLBACK
        code = VERDICT_CODES[verdict]
        decision_reason = (
            "检测到指纹不一致类损坏，且找到最近的完整、指纹可校验历史版本，"
            "优先回退到已验证版本"
        )
        action = f"回退装载历史版本 {candidate['version']}，复用已通过共享层并补齐候选差异层"
        basis_failure_types = failure_types
        recommended_version = candidate["version"]
    else:
        verdict = VERDICT_FETCH
        code = VERDICT_CODES[verdict]
        if has_silent_corruption or has_length_mismatch:
            if rollback.get("status") == "NO_CANDIDATE":
                decision_reason = (
                    "存在内容损坏但没有可用回退候选；按可信清单重新补取损坏层后再校验"
                    f"（回退原因码 {rollback.get('reason_code')}）"
                )
            else:
                decision_reason = "存在内容损坏但回退候选尚不可用，先按期望清单重新补取损坏层"
        elif has_cache_gap:
            decision_reason = "失败均为本地缓存缺口，直接按清单补取缺失层即可恢复完整校验路径"
        else:
            decision_reason = "存在未通过层，按期望清单补取或修复后重新校验"
        action = "从制品分发源补取所有失败根层，完成后重新执行拓扑校验"
        basis_failure_types = failure_types
        recommended_version = manifest.target_version

    network_bytes = metrics["network_fetch_bytes_current_manifest"]
    if verdict == VERDICT_ROLLBACK and candidate is not None:
        network_bytes = int(candidate.get("rollback_network_fetch_bytes", 0))

    return {
        "verdict": verdict,
        "verdict_code": code,
        "admission_allowed": verdict == VERDICT_LOADABLE,
        "decision_reason": decision_reason,
        "recommended_action": action,
        "recommended_version": recommended_version,
        "basis_failure_types": basis_failure_types,
        "basis_failure_type_labels": [
            next(
                (
                    diagnosis["failure_type_label"]
                    for diagnosis in diagnostics
                    if diagnosis["failure_type"] == failure_type
                ),
                failure_type,
            )
            for failure_type in basis_failure_types
        ],
        "event_expected_version": event_expected,
        "manifest_target_version": manifest.target_version,
        "event_version_alignment": version_alignment,
        "rollback_status": rollback.get("status"),
        "rollback_reason_code": rollback.get("reason_code"),
        "rollback_candidate_version": candidate["version"] if candidate else None,
        "missing_layer_bytes": metrics["missing_layer_bytes"],
        "silent_corruption_bytes": metrics["silent_corruption_bytes"],
        "current_manifest_network_fetch_bytes": metrics["network_fetch_bytes_current_manifest"],
        "estimated_network_fetch_bytes": network_bytes,
        "action_estimated_network_fetch_bytes": network_bytes,
        "cache_hit_layer_count": metrics["cache_hit_layer_count"],
        "requires_network": network_bytes > 0 or verdict == VERDICT_FETCH,
        "policy_version": "topo-integrity-adjudication-v1",
    }
