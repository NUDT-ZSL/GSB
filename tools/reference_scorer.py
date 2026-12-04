#!/usr/bin/env python3
"""Independent stdlib-only reference scorer.

This intentionally re-implements the documented estimate and score formulas
instead of importing the scheduling kernel.  It reads a dataset and a state
snapshot, recomputes every candidate score, and compares score values and
per-job node rankings with the kernel output.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def round_half_up(value: float, digits: int = 0) -> float:
    scale = 10**digits
    scaled = value * scale
    rounded = math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    return float(rounded / scale)


def round_int(value: float) -> int:
    return int(math.floor(value + 0.5))


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def nearest_rank(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    rank = max(1, int(math.ceil(percentile * len(ordered))))
    return ordered[min(len(ordered) - 1, rank - 1)]


def reference_demand(job: dict[str, Any]) -> tuple[int, int, dict[str, Any]]:
    history = job.get("history") or []
    declared_cpu = float(job["declared_cpu"])
    declared_mem = float(job["declared_mem_mb"])
    if history:
        cpu_values = [float(record["cpu_used"]) for record in history]
        mem_values = [float(record["mem_used_mb"]) for record in history]
        weights = [index + 1 for index in range(len(history))]
        total_weight = float(sum(weights))
        cpu_mean = sum(
            weight * value for weight, value in zip(weights, cpu_values)
        ) / total_weight
        mem_p95 = nearest_rank(mem_values, 0.95)
        cpu_estimate = 0.85 * cpu_mean + 0.15 * 0.62 * declared_cpu
        mem_estimate = 0.85 * mem_p95 + 0.15 * 0.58 * declared_mem
        basis = "history_recency_weighted_mean_and_percentiles"
    else:
        cpu_estimate = 0.62 * declared_cpu
        mem_estimate = 0.58 * declared_mem
        basis = "declaration_prior_only"
    cpu_estimate = round_half_up(cpu_estimate, 2)
    mem_estimate = round_half_up(mem_estimate, 2)
    scheduled_cpu = max(1, int(math.ceil(cpu_estimate)))
    scheduled_mem = max(256, int(math.ceil(mem_estimate / 256.0) * 256))
    return scheduled_cpu, scheduled_mem, {
        "cpu_estimate": cpu_estimate,
        "mem_estimate": mem_estimate,
        "basis": basis,
    }


def reference_score(
    job: dict[str, Any],
    node: dict[str, Any],
    logical_time: int,
    assigned_cpu: int,
    assigned_mem_mb: int,
    demand_cpu: int,
    demand_mem_mb: int,
) -> dict[str, Any]:
    required = list(job.get("affinity_tags") or [])
    labels = list(node.get("affinity_labels") or [])
    missing = sorted(tag for tag in required if tag not in labels)
    if required and not missing:
        affinity_points = 300
        affinity_reason = None
    elif required and not labels:
        affinity_points = 0
        affinity_reason = "node_affinity_labels_missing"
    elif required:
        affinity_points = 0
        affinity_reason = "required_affinity_tag_missing"
    elif not labels:
        affinity_points = 60
        affinity_reason = "node_affinity_labels_missing"
    else:
        affinity_points = 240
        affinity_reason = None

    sample = node.get("current_sample")
    external_cpu = 0.0
    external_mem = 0.0
    load_points = 0
    load_reason = None
    if not sample or int(sample["sample_time"]) > logical_time:
        load_reason = "no_recent_load_sample"
    else:
        age = logical_time - int(sample["sample_time"])
        if sample.get("status") != "available":
            load_reason = sample.get("reason") or "load_sample_unavailable"
        elif age > 8:
            load_reason = "load_sample_older_than_staleness_limit"
        else:
            external_cpu = max(0.0, float(sample.get("cpu_used", 0)))
            external_mem = max(0.0, float(sample.get("mem_used_mb", 0)))
            cpu_headroom = clamp(
                1.0 - external_cpu / max(1, int(node["cpu_slots"])), 0.0, 1.0
            )
            mem_headroom = clamp(
                1.0 - external_mem / max(1, int(node["mem_limit_mb"])), 0.0, 1.0
            )
            load_points = round_int(130 * cpu_headroom + 70 * mem_headroom)

    available_cpu = max(
        0.0,
        int(node["cpu_slots"]) - external_cpu - assigned_cpu,
    )
    available_mem = max(
        0.0,
        int(node["mem_limit_mb"]) - external_mem - assigned_mem_mb,
    )
    after_cpu = available_cpu - demand_cpu
    after_mem = available_mem - demand_mem_mb
    cpu_fit = after_cpu >= 0 and after_mem >= 0
    cpu_ratio = clamp(max(0.0, after_cpu) / max(1, int(node["cpu_slots"])), 0.0, 1.0)
    mem_ratio = clamp(
        max(0.0, after_mem) / max(1, int(node["mem_limit_mb"])), 0.0, 1.0
    )
    quota_points = round_int(220 * cpu_ratio + 180 * mem_ratio)
    affinity_fit = bool(required and not missing) or not required
    eligible = cpu_fit and affinity_fit
    total = quota_points + affinity_points + load_points
    return {
        "node_id": node["node_id"],
        "total_score": total,
        "eligible": eligible,
        "quota_points": quota_points,
        "affinity_points": affinity_points,
        "load_points": load_points,
        "downweight_reasons": [
            reason for reason in (affinity_reason, load_reason) if reason
        ],
    }


def compute_reference(dataset: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    logical_time = int(snapshot["logical_time"])
    dataset_jobs = {job["job_id"]: job for job in dataset["jobs"]}
    jobs: dict[str, dict[str, Any]] = {}
    for snapshot_job in snapshot["jobs"]:
        job_id = snapshot_job["job_id"]
        merged = dict(dataset_jobs[job_id])
        merged.update(snapshot_job)
        jobs[job_id] = merged
    nodes = {node["node_id"]: node for node in snapshot["nodes"]}
    assigned = {
        node_id: {"cpu": 0, "mem_mb": 0}
        for node_id in nodes
    }
    for placement in snapshot.get("placements", []):
        assigned[placement["node_id"]]["cpu"] += int(placement["scheduled_cpu"])
        assigned[placement["node_id"]]["mem_mb"] += int(placement["scheduled_mem_mb"])

    expected_rankings: dict[str, Any] = {}
    estimate_mismatches: list[dict[str, Any]] = []
    score_mismatches: list[dict[str, Any]] = []
    ranking_mismatches: list[dict[str, Any]] = []
    kernel_evaluations = snapshot.get("evaluations", {})

    for job_id in sorted(kernel_evaluations):
        job = jobs[job_id]
        demand_cpu, demand_mem, estimate = reference_demand(job)
        kernel_demand = job.get("scheduled_demand", {})
        if kernel_demand and (
            int(kernel_demand.get("cpu", -1)) != demand_cpu
            or int(kernel_demand.get("mem_mb", -1)) != demand_mem
        ):
            estimate_mismatches.append(
                {
                    "job_id": job_id,
                    "kernel": kernel_demand,
                    "reference": {"cpu": demand_cpu, "mem_mb": demand_mem},
                    "reference_estimate": estimate,
                }
            )

        reference_scores = []
        for node_id in sorted(nodes):
            node = nodes[node_id]
            score = reference_score(
                job,
                node,
                logical_time,
                assigned[node_id]["cpu"],
                assigned[node_id]["mem_mb"],
                demand_cpu,
                demand_mem,
            )
            reference_scores.append(score)
        reference_scores.sort(key=lambda item: (-item["total_score"], item["node_id"]))
        expected_rankings[job_id] = reference_scores

        kernel_scores_raw = kernel_evaluations[job_id]
        kernel_scores = sorted(
            kernel_scores_raw,
            key=lambda item: (-item["total_score"], item["node_id"]),
        )
        kernel_rank = [item["node_id"] for item in kernel_scores]
        reference_rank = [item["node_id"] for item in reference_scores]
        if kernel_rank != reference_rank:
            ranking_mismatches.append(
                {
                    "job_id": job_id,
                    "kernel_ranking": kernel_rank,
                    "reference_ranking": reference_rank,
                }
            )
        for kernel_score, reference in zip(kernel_scores, reference_scores):
            if (
                kernel_score["node_id"] != reference["node_id"]
                or int(kernel_score["total_score"]) != int(reference["total_score"])
            ):
                score_mismatches.append(
                    {
                        "job_id": job_id,
                        "kernel": {
                            "node_id": kernel_score["node_id"],
                            "total_score": kernel_score["total_score"],
                        },
                        "reference": reference,
                    }
                )
                continue
            kernel_factor_points = {
                factor["name"]: int(factor["points"])
                for factor in kernel_score["factors"]
            }
            expected_points = {
                "quota": reference["quota_points"],
                "affinity": reference["affinity_points"],
                "load": reference["load_points"],
            }
            if kernel_factor_points != expected_points:
                score_mismatches.append(
                    {
                        "job_id": job_id,
                        "node_id": kernel_score["node_id"],
                        "field": "factor_points",
                        "kernel": kernel_factor_points,
                        "reference": expected_points,
                    }
                )

    return {
        "reference_scorer": "tools/reference_scorer.py",
        "seed": snapshot["seed"],
        "dataset_hash": snapshot["dataset_hash"],
        "logical_time": logical_time,
        "jobs_checked": len(kernel_evaluations),
        "nodes_checked": len(nodes),
        "estimate_mismatches": estimate_mismatches,
        "score_mismatches": score_mismatches,
        "ranking_mismatches": ranking_mismatches,
        "identical": not estimate_mismatches and not score_mismatches and not ranking_mismatches,
        "expected_rankings": expected_rankings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, help="dataset.json path")
    parser.add_argument("--snapshot", required=True, help="snapshot JSON path")
    parser.add_argument("--out", help="optional verification JSON output path")
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="include complete expected rankings in stdout",
    )
    args = parser.parse_args()

    dataset = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    if dataset.get("dataset_hash") != snapshot.get("dataset_hash"):
        raise SystemExit("dataset and snapshot hashes do not match")
    result = compute_reference(dataset, snapshot)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
    printable = result if args.verbose else {
        key: value
        for key, value in result.items()
        if key != "expected_rankings"
    }
    print(json.dumps(printable, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if result["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
