from __future__ import annotations

from typing import Any

from .util import (
    SAMPLE_STALENESS_TICKS,
    SCORE_MAX_AFFINITY,
    SCORE_MAX_LOAD,
    SCORE_MAX_QUOTA,
    clamp,
    round_half_up_int,
)


def latest_sample(node: dict[str, Any], logical_time: int) -> dict[str, Any] | None:
    current = node.get("current_sample")
    if current is None:
        samples = node.get("load_samples") or []
        eligible = [sample for sample in samples if int(sample["sample_time"]) <= logical_time]
        if not eligible:
            return None
        current = max(eligible, key=lambda sample: int(sample["sample_time"]))
    if int(current["sample_time"]) <= logical_time:
        return current
    return None


def _affinity_factor(job: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    required = list(job.get("affinity_tags") or [])
    labels = list(node.get("affinity_labels") or [])
    if required:
        missing = sorted(tag for tag in required if tag not in labels)
        labels_missing = not labels
        if not missing:
            return {
                "name": "affinity",
                "points": SCORE_MAX_AFFINITY,
                "max_points": SCORE_MAX_AFFINITY,
                "status": "matched",
                "downweighted": False,
                "reason": None,
                "evidence": {
                    "required_tags": required,
                    "node_labels": labels,
                    "missing_tags": [],
                    "node_affinity_labels_missing": False,
                },
            }
        return {
            "name": "affinity",
            "points": 0,
            "max_points": SCORE_MAX_AFFINITY,
            "status": "no_match",
            "downweighted": True,
            "reason": (
                "node_affinity_labels_missing"
                if labels_missing
                else "required_affinity_tag_missing"
            ),
            "evidence": {
                "required_tags": required,
                "node_labels": labels,
                "missing_tags": missing,
                "node_affinity_labels_missing": labels_missing,
            },
        }

    if not labels:
        return {
            "name": "affinity",
            "points": 60,
            "max_points": SCORE_MAX_AFFINITY,
            "status": "neutral_downweighted",
            "downweighted": True,
            "reason": "node_affinity_labels_missing",
            "evidence": {
                "required_tags": [],
                "node_labels": [],
                "missing_tags": [],
                "node_affinity_labels_missing": True,
            },
        }
    return {
        "name": "affinity",
        "points": 240,
        "max_points": SCORE_MAX_AFFINITY,
        "status": "neutral",
        "downweighted": False,
        "reason": None,
        "evidence": {
            "required_tags": [],
            "node_labels": labels,
            "missing_tags": [],
            "node_affinity_labels_missing": False,
        },
    }


def _load_factor(node: dict[str, Any], logical_time: int) -> tuple[dict[str, Any], float, float]:
    sample = latest_sample(node, logical_time)
    if sample is None:
        factor = {
            "name": "load",
            "points": 0,
            "max_points": SCORE_MAX_LOAD,
            "status": "no_sample",
            "downweighted": True,
            "reason": "no_recent_load_sample",
            "evidence": {
                "logical_time": logical_time,
                "sample_time": None,
                "sample_age": None,
                "sample_status": None,
            },
        }
        return factor, 0.0, 0.0

    age = logical_time - int(sample["sample_time"])
    status = sample.get("status", "available")
    if status != "available":
        factor = {
            "name": "load",
            "points": 0,
            "max_points": SCORE_MAX_LOAD,
            "status": "sample_unavailable",
            "downweighted": True,
            "reason": sample.get("reason") or "load_sample_unavailable",
            "evidence": {
                "logical_time": logical_time,
                "sample_time": sample["sample_time"],
                "sample_age": age,
                "sample_status": status,
                "sample_cpu_used": sample.get("cpu_used"),
                "sample_mem_used_mb": sample.get("mem_used_mb"),
                "external_load_applied": False,
            },
        }
        return factor, 0.0, 0.0

    if age > SAMPLE_STALENESS_TICKS:
        factor = {
            "name": "load",
            "points": 0,
            "max_points": SCORE_MAX_LOAD,
            "status": "sample_stale",
            "downweighted": True,
            "reason": "load_sample_older_than_staleness_limit",
            "evidence": {
                "logical_time": logical_time,
                "sample_time": sample["sample_time"],
                "sample_age": age,
                "sample_status": status,
                "staleness_limit": SAMPLE_STALENESS_TICKS,
                "external_load_applied": False,
            },
        }
        return factor, 0.0, 0.0

    cpu_used = max(0.0, float(sample.get("cpu_used", 0)))
    mem_used = max(0.0, float(sample.get("mem_used_mb", 0)))
    cpu_headroom = clamp(1.0 - cpu_used / max(1, int(node["cpu_slots"])), 0.0, 1.0)
    mem_headroom = clamp(1.0 - mem_used / max(1, int(node["mem_limit_mb"])), 0.0, 1.0)
    points = round_half_up_int(130 * cpu_headroom + 70 * mem_headroom)
    factor = {
        "name": "load",
        "points": points,
        "max_points": SCORE_MAX_LOAD,
        "status": "ok",
        "downweighted": False,
        "reason": None,
        "evidence": {
            "logical_time": logical_time,
            "sample_time": sample["sample_time"],
            "sample_age": age,
            "sample_status": status,
            "sample_cpu_used": cpu_used,
            "sample_mem_used_mb": mem_used,
            "cpu_headroom_ratio": round(cpu_headroom, 6),
            "mem_headroom_ratio": round(mem_headroom, 6),
            "external_load_applied": True,
        },
    }
    return factor, cpu_used, mem_used


def score_candidate(
    job: dict[str, Any],
    node: dict[str, Any],
    logical_time: int,
    assigned_cpu: int,
    assigned_mem_mb: int,
    scheduled_cpu: int | None = None,
    scheduled_mem_mb: int | None = None,
) -> dict[str, Any]:
    demand_cpu = (
        int(scheduled_cpu)
        if scheduled_cpu is not None
        else int(job["scheduled_demand"]["cpu"])
    )
    demand_mem = (
        int(scheduled_mem_mb)
        if scheduled_mem_mb is not None
        else int(job["scheduled_demand"]["mem_mb"])
    )
    affinity = _affinity_factor(job, node)
    load, external_cpu, external_mem = _load_factor(node, logical_time)

    capacity_cpu = int(node["cpu_slots"])
    capacity_mem = int(node["mem_limit_mb"])
    available_cpu = max(0.0, capacity_cpu - external_cpu - assigned_cpu)
    available_mem = max(0.0, capacity_mem - external_mem - assigned_mem_mb)
    after_cpu = available_cpu - demand_cpu
    after_mem = available_mem - demand_mem
    cpu_shortfall = max(0.0, -after_cpu)
    mem_shortfall = max(0.0, -after_mem)

    if cpu_shortfall > 0 or mem_shortfall > 0:
        violations = []
        if cpu_shortfall > 0:
            violations.append(
                {
                    "constraint": "cpu_quota",
                    "required": demand_cpu,
                    "available": round(available_cpu, 2),
                    "shortfall": round(cpu_shortfall, 2),
                    "unit": "cpu_slots",
                }
            )
        if mem_shortfall > 0:
            violations.append(
                {
                    "constraint": "memory_quota",
                    "required": demand_mem,
                    "available": round(available_mem, 2),
                    "shortfall_mb": round(mem_shortfall, 2),
                    "unit": "mb",
                }
            )
        quota_status = "insufficient"
        quota_reason = "quota_shortfall"
    else:
        violations = []
        quota_status = "ok"
        quota_reason = None

    cpu_ratio = clamp(max(0.0, after_cpu) / max(1, capacity_cpu), 0.0, 1.0)
    mem_ratio = clamp(max(0.0, after_mem) / max(1, capacity_mem), 0.0, 1.0)
    quota_points = round_half_up_int(220 * cpu_ratio + 180 * mem_ratio)
    quota = {
        "name": "quota",
        "points": quota_points,
        "max_points": SCORE_MAX_QUOTA,
        "status": quota_status,
        "downweighted": quota_status != "ok",
        "reason": quota_reason,
        "evidence": {
            "cpu_capacity": capacity_cpu,
            "memory_capacity_mb": capacity_mem,
            "external_cpu_used": round(external_cpu, 2),
            "external_mem_used_mb": round(external_mem, 2),
            "assigned_cpu": int(assigned_cpu),
            "assigned_mem_mb": int(assigned_mem_mb),
            "available_cpu_before_job": round(available_cpu, 2),
            "available_mem_before_job_mb": round(available_mem, 2),
            "job_scheduled_cpu": demand_cpu,
            "job_scheduled_mem_mb": demand_mem,
            "remaining_cpu_after_job": round(after_cpu, 2),
            "remaining_mem_after_job_mb": round(after_mem, 2),
            "cpu_headroom_after_ratio": round(cpu_ratio, 6),
            "mem_headroom_after_ratio": round(mem_ratio, 6),
        },
    }

    affinity_violation: dict[str, Any] | None = None
    if affinity["status"] == "no_match":
        missing = list(affinity["evidence"]["missing_tags"])
        affinity_violation = {
            "constraint": "affinity_tags",
            "required_tags": list(job.get("affinity_tags") or []),
            "missing_tags": missing,
            "node_labels": list(node.get("affinity_labels") or []),
            "node_affinity_labels_missing": affinity["evidence"][
                "node_affinity_labels_missing"
            ],
        }

    all_violations = list(violations)
    if affinity_violation is not None:
        all_violations.append(affinity_violation)

    total = int(quota["points"] + affinity["points"] + load["points"])
    factors = [quota, affinity, load]
    return {
        "job_id": job["job_id"],
        "node_id": node["node_id"],
        "logical_time": logical_time,
        "total_score": total,
        "max_total_score": SCORE_MAX_QUOTA + SCORE_MAX_AFFINITY + SCORE_MAX_LOAD,
        "eligible": not all_violations,
        "violations": all_violations,
        "downweight_reasons": [
            {
                "factor": factor["name"],
                "reason": factor["reason"],
            }
            for factor in factors
            if factor["downweighted"] and factor["reason"]
        ],
        "factors": factors,
    }


def score_sort_key(score: dict[str, Any]) -> tuple[int, str]:
    return (-int(score["total_score"]), str(score["node_id"]))
