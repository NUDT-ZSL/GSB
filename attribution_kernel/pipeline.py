"""End-to-end offline processing and interruption recovery orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from datetime import datetime, timezone

from .common import load_json, load_jsonl, write_json
from .engine import analyze_dataset, analyze_request
from .attribution import attribute_request
from .generator import (
    EVENTS_FILENAME,
    HEALTH_FILENAME,
    INTERRUPTIONS_FILENAME,
    POLICY_FILENAME,
    REQUESTS_FILENAME,
    TOPOLOGY_FILENAME,
)
from .health import index_health_samples
from .snapshot import (
    LATEST_SNAPSHOT_NAME,
    append_attribution_history,
    build_segment_snapshot,
    check_snapshot_topology_compatibility,
    load_snapshot,
    save_snapshot,
    write_retention_policy,
)
from .topology import load_topology


def load_dataset(data_dir: Path | str) -> dict[str, Any]:
    data_path = Path(data_dir)
    policy_path = data_path / POLICY_FILENAME
    topology_path = data_path / TOPOLOGY_FILENAME
    if not policy_path.exists():
        raise FileNotFoundError(f"missing policy file: {policy_path}")
    if not topology_path.exists():
        raise FileNotFoundError(f"missing topology file: {topology_path}")
    policy = load_json(policy_path)
    topology = load_topology(topology_path)
    requests = load_jsonl(data_path / REQUESTS_FILENAME)
    events = load_jsonl(data_path / EVENTS_FILENAME)
    health_samples = load_jsonl(data_path / HEALTH_FILENAME)
    interruptions = load_jsonl(data_path / INTERRUPTIONS_FILENAME)
    if not requests:
        raise ValueError("request stream is empty")
    if not events:
        raise ValueError("event stream is empty")
    if not health_samples:
        raise ValueError("health sample stream is empty")
    return {
        "data_dir": data_path,
        "policy": policy,
        "topology_path": topology_path,
        "topology": topology,
        "requests": requests,
        "events": events,
        "health_samples": health_samples,
        "interruptions": interruptions,
    }


def compare_request_segments(
    local_results: list[dict[str, Any]],
    full_results: list[dict[str, Any]],
) -> dict[str, Any]:
    full_by_id = {str(result["request_id"]): result for result in full_results}
    local_by_id = {str(result["request_id"]): result for result in local_results}
    differences: list[dict[str, Any]] = []
    compared_segments = 0
    compared_requests = 0

    for request_id in sorted(set(local_by_id) | set(full_by_id)):
        local = local_by_id.get(request_id)
        full = full_by_id.get(request_id)
        if local is None or full is None:
            differences.append(
                {
                    "request_id": request_id,
                    "edge_id": None,
                    "field": "request_presence",
                    "local_value": bool(local),
                    "full_value": bool(full),
                    "reason_code": "request_missing_in_one_result",
                }
            )
            continue
        compared_requests += 1
        if local.get("status") != full.get("status"):
            differences.append(
                {
                    "request_id": request_id,
                    "edge_id": None,
                    "field": "status",
                    "local_value": local.get("status"),
                    "full_value": full.get("status"),
                    "reason_code": "status_mismatch",
                }
            )

        local_segments = {str(item["edge_id"]): item for item in local.get("segment_details", [])}
        full_segments = {str(item["edge_id"]): item for item in full.get("segment_details", [])}
        fields = [
            "accounting_status",
            "setup_ms",
            "transfer_ms",
            "latency_ms",
            "payload_bytes",
            "dropped_bytes",
            "drop_ratio",
            "segment_start_ms",
            "segment_end_ms",
            "frozen_at_ms",
        ]
        for edge_id in sorted(set(local_segments) | set(full_segments)):
            compared_segments += 1
            local_segment = local_segments.get(edge_id)
            full_segment = full_segments.get(edge_id)
            if local_segment is None or full_segment is None:
                differences.append(
                    {
                        "request_id": request_id,
                        "edge_id": edge_id,
                        "field": "segment_presence",
                        "local_value": bool(local_segment),
                        "full_value": bool(full_segment),
                        "reason_code": "segment_missing_in_one_result",
                    }
                )
                continue
            for field in fields:
                local_value = local_segment.get(field)
                full_value = full_segment.get(field)
                if isinstance(local_value, float) or isinstance(full_value, float):
                    if abs(float(local_value or 0.0) - float(full_value or 0.0)) > 1e-9:
                        differences.append(
                            {
                                "request_id": request_id,
                                "edge_id": edge_id,
                                "field": field,
                                "local_value": local_value,
                                "full_value": full_value,
                                "reason_code": "numeric_mismatch",
                            }
                        )
                elif local_value != full_value:
                    differences.append(
                        {
                            "request_id": request_id,
                            "edge_id": edge_id,
                            "field": field,
                            "local_value": local_value,
                            "full_value": full_value,
                            "reason_code": "value_mismatch",
                        }
                    )

        local_attribution = local.get("attribution") or {}
        full_attribution = full.get("attribution") or {}
        for field in ("attribution_status", "primary_edge_id", "primary_direction", "score"):
            if local_attribution.get(field) != full_attribution.get(field):
                differences.append(
                    {
                        "request_id": request_id,
                        "edge_id": None,
                        "field": f"attribution.{field}",
                        "local_value": local_attribution.get(field),
                        "full_value": full_attribution.get(field),
                        "reason_code": "attribution_mismatch",
                    }
                )

    return {
        "matched": not differences,
        "compared_request_count": compared_requests,
        "compared_segment_count": compared_segments,
        "difference_count": len(differences),
        "differences": differences,
    }


def identify_interrupted_requests(events: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for event in sorted(events, key=lambda row: (str(row.get("request_id")), int(row.get("time_ms", 0)), int(row.get("seq", 0)))):
        if event.get("event_type") != "link_interrupted":
            continue
        request_id = str(event["request_id"])
        if request_id not in seen:
            seen.append(request_id)
    return sorted(seen)


def perform_recovery(
    data: dict[str, Any],
    output_dir: Path | str,
    snapshot_path: Path | str | None = None,
    *,
    append_history_records: bool = True,
) -> dict[str, Any]:
    output = Path(output_dir)
    snapshot_path = Path(snapshot_path) if snapshot_path else output / "snapshots" / LATEST_SNAPSHOT_NAME
    snapshot = load_snapshot(snapshot_path)
    compatibility = check_snapshot_topology_compatibility(
        snapshot,
        data["topology"].topology_version,
        data["topology"].file_sha256,
    )

    persisted_path = output / "analysis_result.json"
    if not persisted_path.exists():
        raise FileNotFoundError(f"persisted analysis result is required for reuse: {persisted_path}")
    persisted_bundle = load_json(persisted_path)

    full_bundle = analyze_dataset(
        data["topology"],
        data["requests"],
        data["events"],
        data["health_samples"],
        data["policy"],
    )
    health_by_edge = index_health_samples(data["health_samples"])
    request_by_id = {str(row["request_id"]): row for row in data["requests"]}
    affected_ids = identify_interrupted_requests(data["events"])
    affected_set = set(affected_ids)

    local_results: list[dict[str, Any]] = []
    rebuilt_ids: list[str] = []
    setup_failed_ids: list[str] = []
    reused_ids: list[str] = []
    missing_snapshot_requests: list[str] = []

    for persisted_result in persisted_bundle.get("requests", []):
        request_id = str(persisted_result["request_id"])
        if request_id not in affected_set:
            local_results.append(persisted_result)
            reused_ids.append(request_id)
            continue

        snapshot_request = snapshot.get("requests", {}).get(request_id)
        if snapshot_request is None:
            missing_snapshot_requests.append(request_id)
            local_results.append(persisted_result)
            continue
        path_edge_ids = snapshot_request.get("path_edge_ids") or persisted_result.get("path_edge_ids")
        rebuilt = analyze_request(
            request_by_id[request_id],
            data["topology"],
            data["events"],
            health_by_edge,
            path_edge_ids=path_edge_ids,
        )
        rebuilt["attribution"] = attribute_request(
            rebuilt,
            full_bundle["degraded_intervals_by_edge"],
            data["policy"],
        )
        rebuilt["rebuild_source"] = {
            "snapshot_id": snapshot.get("snapshot_id"),
            "snapshot_path": str(snapshot_path),
            "path_sequence_source": "persisted_request_segment_snapshot",
        }
        local_results.append(rebuilt)
        rebuilt_ids.append(request_id)
        if rebuilt.get("status") == "setup_failed":
            setup_failed_ids.append(request_id)

    comparison = compare_request_segments(local_results, full_bundle["requests"])
    recovery_document = {
        "schema": "interruption-recovery-result/v1",
        "generated_by": "local_snapshot_rebuild",
        "snapshot_path": str(snapshot_path),
        "snapshot_id": snapshot.get("snapshot_id"),
        "compatibility": compatibility,
        "affected_request_ids": affected_ids,
        "rebuilt_request_ids": rebuilt_ids,
        "setup_failed_request_ids": setup_failed_ids,
        "reused_request_ids": reused_ids,
        "missing_snapshot_requests": missing_snapshot_requests,
        "comparison": comparison,
        "local_results": local_results,
        "full_recompute_summary": full_bundle["summary"],
    }
    write_json(output / "recovery_result.json", recovery_document)
    write_json(
        output / "recovery_comparison.json",
        {
            "schema": "recovery-comparison/v1",
            "snapshot_id": snapshot.get("snapshot_id"),
            "comparison": comparison,
            "affected_request_ids": affected_ids,
            "rebuilt_request_ids": rebuilt_ids,
            "setup_failed_request_ids": setup_failed_ids,
        },
    )

    if append_history_records:
        history_payload = {
            **persisted_bundle,
            "result_id": persisted_bundle.get("result_id"),
            "snapshot_id": snapshot.get("snapshot_id"),
            "requests": [
                result for result in local_results if str(result["request_id"]) in affected_set
            ],
        }
        append_attribution_history(
            output,
            history_payload,
            mode="interruption_rebuild",
            extra_records=[
                {
                    "history_key": f"recovery-comparison:{snapshot.get('snapshot_id')}",
                    "history_record_id": f"HIST-RECOVERY-{snapshot.get('snapshot_id')}",
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "mode": "recovery_comparison",
                    "snapshot_id": snapshot.get("snapshot_id"),
                    "affected_request_ids": affected_ids,
                    "matched": comparison["matched"],
                    "difference_count": comparison["difference_count"],
                    "source_artifact": "recovery_comparison.json",
                }
            ],
        )

    return recovery_document


def run_pipeline(data_dir: Path | str, output_dir: Path | str) -> dict[str, Any]:
    data = load_dataset(data_dir)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    result = analyze_dataset(
        data["topology"],
        data["requests"],
        data["events"],
        data["health_samples"],
        data["policy"],
    )
    snapshot = build_segment_snapshot(result, data["topology_path"])
    latest_snapshot_path, run_snapshot_path = save_snapshot(output, snapshot)
    result["snapshot_id"] = snapshot["snapshot_id"]
    write_json(output / "analysis_result.json", result)
    write_retention_policy(output, data["policy"])
    append_attribution_history(output, result, mode="full_run")

    recovery = perform_recovery(data, output, latest_snapshot_path, append_history_records=True)
    return {"data": data, "result": result, "snapshot": snapshot, "recovery": recovery}


def write_version_conflict(output_dir: Path | str, error: Exception) -> Path:
    output = Path(output_dir)
    details = getattr(error, "details", {})
    document = {
        "status": "version_conflict",
        "error_type": type(error).__name__,
        "message": str(error),
        "details": details,
        "required_action": "Regenerate/load a matching topology snapshot or create a new snapshot after topology change; do not mix old snapshot with new topology.",
    }
    return write_json(output / "version_conflict.json", document)
