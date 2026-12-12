from __future__ import annotations

from pathlib import Path
from typing import Any

from .ledger import RunPaths, load_ledger
from .util import sha256_file


def _filter(rows: list[dict[str, Any]], request_id: str) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("request_id") == request_id]


def build_trace_bundle(run_root: str | Path, request_id: str, *, verify_digests: bool = False) -> dict[str, Any]:
    paths = RunPaths(Path(run_root))
    summaries = _filter(load_ledger(paths.root, "shard_summaries"), request_id)
    deliveries = _filter(load_ledger(paths.root, "delivery_attempts"), request_id)
    timeline = _filter(load_ledger(paths.root, "retention_timeline"), request_id)
    resumes = _filter(load_ledger(paths.root, "resume_points"), request_id)
    drops = _filter(load_ledger(paths.root, "drop_decisions"), request_id)
    accounts = _filter(load_ledger(paths.root, "request_accounts"), request_id)
    abandonments = _filter(load_ledger(paths.root, "abandonments"), request_id)
    connections = _filter(load_ledger(paths.root, "connection_ledger"), request_id)

    latest_delivery: dict[int, dict[str, Any]] = {}
    attempt_count: dict[int, int] = {}
    for delivery in deliveries:
        index = int(delivery["shard_index"])
        latest_delivery[index] = delivery
        attempt_count[index] = int(delivery.get("attempt") or 1)

    shards: list[dict[str, Any]] = []
    for summary in sorted(summaries, key=lambda row: int(row["shard_index"])):
        index = int(summary["shard_index"])
        artifact = paths.root / str(summary.get("artifact_path") or paths.shard_path(request_id, index).relative_to(paths.root))
        digest_matches = None
        if verify_digests and artifact.exists():
            digest_matches = sha256_file(artifact) == summary.get("sha256")
        shards.append({
            "shard_index": index,
            "record_count": summary.get("record_count"),
            "payload_bytes": summary.get("payload_bytes"),
            "sha256": summary.get("sha256"),
            "artifact_path": str(artifact.relative_to(paths.root)) if artifact.exists() else str(artifact),
            "artifact_exists": artifact.exists(),
            "digest_matches": digest_matches,
            "delivery_attempts": attempt_count.get(index, 1),
            "latest_delivery_kind": latest_delivery.get(index, {}).get("kind"),
        })

    retention_series = [
        {
            "logical_time": row.get("logical_time"),
            "event_id": row.get("event_id"),
            "reason": row.get("reason"),
            "status": row.get("status"),
            "confirmed_through": row.get("confirmed_through"),
            "retained_shards": row.get("retained_shards"),
            "retained_bytes": row.get("retained_bytes"),
            "declared_memory_limit_bytes": row.get("declared_memory_limit_bytes"),
        }
        for row in timeline
    ]
    peak_bytes = max((int(row.get("retained_bytes") or 0) for row in retention_series), default=0)
    peak_shards = max((int(row.get("retained_shards") or 0) for row in retention_series), default=0)

    bundle = {
        "request_id": request_id,
        "shard_summaries": shards,
        "retention_series": retention_series,
        "retention_peak_bytes": peak_bytes,
        "retention_peak_shards": peak_shards,
        "resume_points": resumes,
        "connection_ledgers": connections,
        "drop_decisions": drops,
        "abandonment": abandonments[-1] if abandonments else None,
        "final_account": accounts[-1] if accounts else None,
        "delivery_attempt_count": len(deliveries),
    }
    return bundle


def write_all_trace_bundles(run_root: str | Path) -> list[str]:
    paths = RunPaths(Path(run_root))
    plans = load_ledger(paths.root, "request_plans")
    written: list[str] = []
    for plan in plans:
        request_id = str(plan["request_id"])
        bundle = build_trace_bundle(paths.root, request_id)
        target = paths.request_trace_path(request_id)
        target.write_text(json_dumps(bundle), encoding="utf-8")
        written.append(str(target.relative_to(paths.root)))
    return written


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n"
