from __future__ import annotations

from pathlib import Path
from typing import Any

from .adjudicate import adjudicate
from .errors import DependencyBrokenError, GuardRequestError
from .rollback import evaluate_rollback
from .schema import load_cache_state, load_classroom_event, load_history, load_manifest
from .topology import build_topology
from .verifier import verify_manifest


def evaluate_terminal(
    manifest_path: str | Path,
    cache_path: str | Path,
    history_path: str | Path,
    event_path: str | Path,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    cache = load_cache_state(cache_path)
    history = load_history(history_path)
    event = load_classroom_event(event_path)

    topology = build_topology(manifest.layers)
    if not topology.valid:
        raise DependencyBrokenError(topology.to_dict())

    verification = verify_manifest(manifest, cache, topology)
    rollback = evaluate_rollback(manifest, cache, verification, history)
    admission = adjudicate(manifest, event, verification, rollback)

    return {
        "report_type": "terminal_integrity_adjudication",
        "terminal_id": cache.terminal_id,
        "terminal_name": cache.terminal_name,
        "input_paths": {
            "manifest": str(Path(manifest_path).resolve()),
            "cache": str(Path(cache_path).resolve()),
            "history": str(Path(history_path).resolve()),
            "event": str(Path(event_path).resolve()),
        },
        "event": {
            "event_id": event.event_id,
            "expected_version": event.expected_version,
            "expected_sequence": event.expected_sequence,
        },
        "manifest_summary": {
            "artifact": manifest.artifact,
            "target_version": manifest.target_version,
            "version_sequence": manifest.version_sequence,
            "fingerprint_algorithm": manifest.fingerprint_algorithm,
            "layer_count": len(manifest.layers),
        },
        "topology": topology.to_dict(),
        "verification": verification,
        "rollback": rollback,
        "admission": admission,
    }


def evaluate_case_directory(case_dir: str | Path) -> dict[str, Any]:
    case_root = Path(case_dir)
    manifest_path = case_root / "manifest.json"
    history_path = case_root / "history.json"
    event_path = case_root / "classroom_event.json"
    terminals_dir = case_root / "terminals"

    manifest = load_manifest(manifest_path)
    history = load_history(history_path)
    event = load_classroom_event(event_path)
    topology = build_topology(manifest.layers)
    if not topology.valid:
        raise DependencyBrokenError(topology.to_dict())

    cache_paths = sorted(terminals_dir.glob("*/cache_state.json"))
    if not cache_paths:
        raise GuardRequestError(
            "E_CASE_NO_TERMINALS",
            [
                {
                    "layer_id": None,
                    "field": "terminals",
                    "message": f"目录 {terminals_dir} 下未发现 */cache_state.json",
                }
            ],
            "样本案件目录缺少终端缓存状态",
        )

    terminal_reports: list[dict[str, Any]] = []
    for cache_path in cache_paths:
        try:
            cache = load_cache_state(cache_path)
            verification = verify_manifest(manifest, cache, topology)
            rollback = evaluate_rollback(manifest, cache, verification, history)
            admission = adjudicate(manifest, event, verification, rollback)
            terminal_reports.append(
                {
                    "report_type": "terminal_integrity_adjudication",
                    "terminal_id": cache.terminal_id,
                    "terminal_name": cache.terminal_name,
                    "cache_state_path": str(cache_path.relative_to(case_root)),
                    "event": {
                        "event_id": event.event_id,
                        "expected_version": event.expected_version,
                        "expected_sequence": event.expected_sequence,
                    },
                    "manifest_summary": {
                        "artifact": manifest.artifact,
                        "target_version": manifest.target_version,
                        "version_sequence": manifest.version_sequence,
                        "fingerprint_algorithm": manifest.fingerprint_algorithm,
                        "layer_count": len(manifest.layers),
                    },
                    "topology": topology.to_dict(),
                    "verification": verification,
                    "rollback": rollback,
                    "admission": admission,
                }
            )
        except GuardRequestError as exc:
            terminal_reports.append(
                {
                    "report_type": "terminal_request_rejected",
                    "terminal_id": cache_path.parent.name,
                    "cache_state_path": str(cache_path.relative_to(case_root)),
                    "status": "REJECTED",
                    "business_code": exc.business_code,
                    "message": exc.message,
                    "errors": exc.errors,
                    "admission": None,
                }
            )

    terminal_summary = [
        {
            "terminal_id": report["terminal_id"],
            "terminal_name": report.get("terminal_name"),
            "admission_verdict": (report.get("admission") or {}).get("verdict"),
            "admission_verdict_code": (report.get("admission") or {}).get("verdict_code"),
            "basis_failure_types": (report.get("admission") or {}).get("basis_failure_types", []),
            "first_failure": (report.get("verification") or {}).get("first_failure"),
            "rollback_candidate_version": (report.get("admission") or {}).get(
                "rollback_candidate_version"
            ),
            "rollback_reason_code": (report.get("admission") or {}).get("rollback_reason_code"),
            "basis_failure_type_labels": (report.get("admission") or {}).get(
                "basis_failure_type_labels", []
            ),
            "missing_layer_bytes": (report.get("verification") or {}).get("metrics", {}).get(
                "missing_layer_bytes"
            ),
            "current_manifest_network_fetch_bytes": (report.get("verification") or {}).get(
                "metrics", {}
            ).get("network_fetch_bytes_current_manifest"),
            "estimated_network_fetch_bytes": (report.get("admission") or {}).get(
                "estimated_network_fetch_bytes"
            ),
            "cache_hit_layer_count": (report.get("verification") or {}).get("metrics", {}).get(
                "cache_hit_layer_count"
            ),
            "status": report.get("status", "ADJUDICATED"),
            "business_code": report.get("business_code"),
        }
        for report in terminal_reports
    ]

    return {
        "report_type": "classroom_case_adjudication",
        "case_dir": str(case_root),
        "artifact": manifest.artifact,
        "expected_version": event.expected_version,
        "manifest_target_version": manifest.target_version,
        "layer_count": len(manifest.layers),
        "topology_valid": topology.valid,
        "terminal_count": len(terminal_reports),
        "terminal_summary": terminal_summary,
        "terminal_reports": terminal_reports,
    }
