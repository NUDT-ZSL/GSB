"""Field-level incremental/full comparisons and unchanged-scope proofs."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Sequence

from .model import IncidentPlan


COMPARED_FIELDS = (
    "primary_station_code",
    "support_station_order",
    "estimated_arrival_minutes",
)


def _field_values(plan: IncidentPlan) -> Dict[str, Any]:
    return {
        "primary_station_code": plan.primary_station_code,
        "support_station_order": plan.support_station_order,
        "estimated_arrival_minutes": plan.estimated_arrival_minutes,
    }


def compare_plans(
    incremental: Dict[str, IncidentPlan],
    full: Dict[str, IncidentPlan],
    incident_order: Sequence[str],
) -> Dict[str, Any]:
    comparisons: List[Dict[str, Any]] = []
    first_difference = None
    divergent_count = 0
    for incident_id in incident_order:
        inc_plan = incremental.get(incident_id)
        full_plan = full.get(incident_id)
        inc_values = _field_values(inc_plan) if inc_plan is not None else None
        full_values = _field_values(full_plan) if full_plan is not None else None
        differences = [
            field
            for field in COMPARED_FIELDS
            if inc_values is None
            or full_values is None
            or inc_values[field] != full_values[field]
        ]
        same = not differences
        if not same:
            divergent_count += 1
            if first_difference is None:
                first_difference = {
                    "incident_id": incident_id,
                    "fields": differences,
                }
        comparisons.append(
            {
                "incident_id": incident_id,
                "same": same,
                "status": "相同" if same else "不一致",
                "differences": differences,
                "incremental": inc_values,
                "full": full_values,
            }
        )
    return {
        "comparison_fields": list(COMPARED_FIELDS),
        "incident_count": len(comparisons),
        "same_count": len(comparisons) - divergent_count,
        "divergent_count": divergent_count,
        "all_same": divergent_count == 0,
        "first_difference": first_difference,
        "comparisons": comparisons,
    }


def _canonical_plan_payload(plan: IncidentPlan) -> Dict[str, Any]:
    return plan.to_dict()


def _sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def prove_untouched_scope(
    before: Dict[str, IncidentPlan],
    after: Dict[str, IncidentPlan],
    incident_order: Sequence[str],
    affected_ids: Iterable[str],
) -> Dict[str, Any]:
    affected = set(affected_ids)
    outside = [incident_id for incident_id in incident_order if incident_id not in affected]
    checks: List[Dict[str, Any]] = []
    before_hashes: List[str] = []
    after_hashes: List[str] = []
    for incident_id in outside:
        old_plan = before.get(incident_id)
        new_plan = after.get(incident_id)
        old_payload = (
            _canonical_plan_payload(old_plan) if old_plan is not None else None
        )
        new_payload = (
            _canonical_plan_payload(new_plan) if new_plan is not None else None
        )
        old_hash = _sha256(old_payload)
        new_hash = _sha256(new_payload)
        before_hashes.append(old_hash)
        after_hashes.append(new_hash)
        mismatched_fields: List[str] = []
        if old_payload != new_payload:
            keys = sorted(set((old_payload or {}).keys()) | set((new_payload or {}).keys()))
            mismatched_fields = [
                key
                for key in keys
                if (old_payload or {}).get(key) != (new_payload or {}).get(key)
            ]
        checks.append(
            {
                "incident_id": incident_id,
                "unchanged": old_payload == new_payload,
                "before_sha256": old_hash,
                "after_sha256": new_hash,
                "mismatched_fields": mismatched_fields,
            }
        )
    mismatches = [item for item in checks if not item["unchanged"]]
    aggregate_before = _sha256(before_hashes)
    aggregate_after = _sha256(after_hashes)
    return {
        "affected_incident_ids": [incident_id for incident_id in incident_order if incident_id in affected],
        "outside_scope_incident_ids": outside,
        "outside_scope_count": len(outside),
        "outside_scope_checked_count": len(checks),
        "outside_scope_unchanged": not mismatches,
        "outside_scope_mismatches": mismatches,
        "outside_scope_before_aggregate_sha256": aggregate_before,
        "outside_scope_after_aggregate_sha256": aggregate_after,
        "checks": checks,
    }
