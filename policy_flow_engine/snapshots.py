"""Version snapshots and auditable flow-table diffing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

from .compiler import FlowEntry
from .conflicts import Resolution
from .errors import ERROR_CODES, InputDataError
from .inputs import load_json

FLOW_FIELDS = (
    "flow_id",
    "policy_id",
    "priority",
    "decision_key",
    "action",
    "match",
    "expansion_index",
)


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _content_hash(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def build_effective_snapshot(
    flows: list[FlowEntry], version_label: str
) -> dict:
    flow_payload = [flow.to_dict() for flow in flows]
    digest = _content_hash(flow_payload)
    return {
        "snapshot_type": "effective_flows",
        "version": f"{version_label}-{digest[:12]}",
        "content_hash": digest,
        "flow_count": len(flow_payload),
        "flows": flow_payload,
    }


def build_resolution_snapshot(
    resolutions: list[Resolution], version_label: str
) -> dict:
    payload = [resolution.to_dict() for resolution in resolutions]
    digest = _content_hash(payload)
    return {
        "snapshot_type": "conflict_resolutions",
        "version": f"{version_label}-{digest[:12]}",
        "content_hash": digest,
        "resolution_count": len(payload),
        "resolutions": payload,
    }


def _canonical_flow(raw: dict) -> dict:
    return {field: raw.get(field) for field in FLOW_FIELDS}


def _load_baseline(path: Path) -> dict | None:
    if not path.exists():
        return None
    payload = load_json(path, "flow_snapshot")
    if isinstance(payload, list):
        return {
            "snapshot_type": "effective_flows",
            "version": "baseline-legacy",
            "flows": payload,
        }
    if not isinstance(payload, dict) or not isinstance(payload.get("flows"), list):
        raise InputDataError(
            ERROR_CODES.SNAPSHOT_INVALID,
            "flow_snapshot",
            "baseline snapshot must be an array or an object containing flows",
        )
    return payload


def compare_flow_snapshots(
    baseline: dict | None, current: dict
) -> dict:
    current_flows = {
        flow["flow_id"]: _canonical_flow(flow) for flow in current["flows"]
    }
    if baseline is None:
        return {
            "baseline_available": False,
            "from_version": None,
            "to_version": current["version"],
            "summary": {
                "baseline_flow_count": 0,
                "current_flow_count": len(current_flows),
                "added_count": len(current_flows),
                "removed_count": 0,
                "changed_count": 0,
                "action_changed_count": 0,
            },
            "added": list(current_flows.values()),
            "removed": [],
            "action_changed": [],
            "changed": [],
            "verification": {
                "reconstructed_matches_current": True,
                "difference_sets_match_snapshots": True,
                "consistent": True,
            },
        }

    baseline_flows = {
        flow["flow_id"]: _canonical_flow(flow) for flow in baseline["flows"]
    }
    current_ids = set(current_flows)
    baseline_ids = set(baseline_flows)
    added_ids = current_ids - baseline_ids
    removed_ids = baseline_ids - current_ids
    common_ids = current_ids & baseline_ids

    changed = []
    action_changed = []
    for flow_id in sorted(common_ids):
        before = baseline_flows[flow_id]
        after = current_flows[flow_id]
        if before == after:
            continue
        fields = sorted(
            field for field in FLOW_FIELDS if before.get(field) != after.get(field)
        )
        change = {
            "flow_id": flow_id,
            "changed_fields": fields,
            "before": before,
            "after": after,
        }
        changed.append(change)
        if before.get("action") != after.get("action"):
            action_changed.append(
                {
                    "flow_id": flow_id,
                    "before_action": before.get("action"),
                    "after_action": after.get("action"),
                    "before_priority": before.get("priority"),
                    "after_priority": after.get("priority"),
                }
            )

    reconstructed = {flow_id: dict(flow) for flow_id, flow in baseline_flows.items()}
    for flow_id in removed_ids:
        reconstructed.pop(flow_id, None)
    for flow_id in added_ids:
        reconstructed[flow_id] = dict(current_flows[flow_id])
    for change in changed:
        reconstructed[change["flow_id"]] = dict(change["after"])
    reconstruction_ok = reconstructed == current_flows

    direct_added_ids = {
        flow_id for flow_id in current_ids if flow_id not in baseline_flows
    }
    direct_removed_ids = {
        flow_id for flow_id in baseline_ids if flow_id not in current_flows
    }
    direct_action_ids = {
        flow_id
        for flow_id in common_ids
        if baseline_flows[flow_id].get("action")
        != current_flows[flow_id].get("action")
    }
    diff_sets_ok = (
        direct_added_ids == added_ids
        and direct_removed_ids == removed_ids
        and direct_action_ids
        == {item["flow_id"] for item in action_changed}
    )
    return {
        "baseline_available": True,
        "from_version": baseline.get("version"),
        "to_version": current["version"],
        "summary": {
            "baseline_flow_count": len(baseline_flows),
            "current_flow_count": len(current_flows),
            "added_count": len(added_ids),
            "removed_count": len(removed_ids),
            "changed_count": len(changed),
            "action_changed_count": len(action_changed),
        },
        "added": [current_flows[flow_id] for flow_id in sorted(added_ids)],
        "removed": [baseline_flows[flow_id] for flow_id in sorted(removed_ids)],
        "action_changed": action_changed,
        "changed": changed,
        "verification": {
            "added_set_matches": direct_added_ids == added_ids,
            "removed_set_matches": direct_removed_ids == removed_ids,
            "action_change_set_matches": direct_action_ids
            == {item["flow_id"] for item in action_changed},
            "reconstructed_matches_current": reconstruction_ok,
            "difference_sets_match_snapshots": diff_sets_ok,
            "consistent": reconstruction_ok and diff_sets_ok,
        },
    }


def load_baseline_snapshot(path: Path) -> dict | None:
    return _load_baseline(path)


def write_snapshot(path: Path, snapshot: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

