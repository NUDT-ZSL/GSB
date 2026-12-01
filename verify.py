#!/usr/bin/env python3
"""Independent acceptance checker for the delivered local artifacts.

This checker reads the JSON/JSONL files under ``data/`` and recomputes the
acceptance invariants without using the main analysis/executor classes.
Only the Python standard library is required.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: Path):
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Checker:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.failures: list[str] = []

    def check(self, name: str, condition: bool, detail=None) -> bool:
        self.checks.append({"name": name, "passed": bool(condition), "detail": detail or {}})
        if not condition:
            self.failures.append(name)
        return bool(condition)

    def require(self, name: str, condition: bool, detail=None) -> None:
        if not self.check(name, condition, detail):
            raise AssertionError(f"验收检查失败: {name}: {detail}")


def main() -> int:
    checker = Checker()
    input_dir = DATA / "input"
    output_dir = DATA / "output"
    state_dir = DATA / "state"

    config = load_json(input_dir / "config.json")
    resources = load_json(input_dir / "resources.json")
    events = load_jsonl(input_dir / "events.jsonl")
    heat_artifact = load_json(output_dir / "heat_ranking.json")
    candidates_artifact = load_json(output_dir / "eviction_candidates.json")
    recalls_artifact = load_json(output_dir / "recall_records.json")
    plan = load_json(output_dir / "batch_plan.json")
    report = load_json(output_dir / "migration_report.json")
    reconciliation = load_json(output_dir / "reconciliation.json")
    state = load_json(state_dir / "migration_state.json")

    cutoff = int(config["stats_cutoff_ms"])
    base = int(config["decay_base"])
    window = int(config["decay_window_ms"])
    threshold = int(config["heat_threshold"])
    budget = int(config["batch_bandwidth_bytes"])
    capacities = config["capacity_limits_bytes"]

    # 1. Independently replay the decay aggregation and ordering.
    aggregated: dict[str, dict] = {}
    for event in events:
        rid = event["resource_id"]
        row = aggregated.setdefault(
            rid, {"count": 0, "last": 0, "score": 0.0, "post": 0}
        )
        timestamp = int(event["timestamp_ms"])
        row["count"] += 1
        row["last"] = max(row["last"], timestamp)
        row["score"] += base ** (-(cutoff - timestamp) / window)
        if timestamp > cutoff:
            row["post"] += 1

    expected_order = sorted(
        aggregated,
        key=lambda rid: (-aggregated[rid]["score"], rid),
    )
    reported_rows = heat_artifact["rows"]
    reported_order = [row["resource_id"] for row in reported_rows]
    checker.require("heat_order_matches_independent_reference", reported_order == expected_order)

    score_mismatches = []
    for row in reported_rows:
        expected = aggregated[row["resource_id"]]["score"]
        reported_raw = float(row.get("heat_score_raw", row["heat_score"]))
        if abs(reported_raw - expected) > 1e-9 or abs(float(row["heat_score"]) - round(expected, 6)) > 5e-7:
            score_mismatches.append(
                {"resource_id": row["resource_id"], "reported": row["heat_score"], "reference": expected}
            )
    checker.require("heat_scores_match_decay_reference", not score_mismatches, score_mismatches[:10])
    checker.require(
        "heat_table_fields_present",
        all(
            {"resource_id", "access_count", "last_access_ms", "heat_score"} <= set(row)
            for row in reported_rows
        ),
    )

    # 2. Deterministic seed regeneration matches the on-disk input.
    sys.path.insert(0, str(ROOT))
    from route_migration.generator import generate_dataset

    gen_config, gen_resources, gen_events = generate_dataset(int(config["seed"]))
    checker.check(
        "fixed_seed_regenerates_same_input",
        canonical(gen_config) == canonical(config)
        and canonical(gen_resources) == canonical(resources)
        and canonical(gen_events) == canonical(events),
        {"seed": config["seed"], "event_count": len(events), "resource_count": len(resources)},
    )

    # 3. Capacity candidates and sample conditions.
    initial_usage = {tier: 0 for tier in capacities}
    initial_count = {tier: 0 for tier in capacities}
    resource_by_id = {}
    for resource in resources:
        tier = resource["tier"]
        resource_by_id[resource["resource_id"]] = resource
        initial_usage[tier] += int(resource["size_bytes"])
        initial_count[tier] += 1
    over_tiers = [tier for tier in capacities if initial_usage[tier] > int(capacities[tier])]
    checker.require("edge_capacity_violation_sample_present", over_tiers == ["edge"], {"over_tiers": over_tiers})

    candidate_rows = candidates_artifact["rows"]
    candidate_order = [row["resource_id"] for row in candidate_rows]
    candidate_scores = [float(row["heat_score_raw"]) for row in candidate_rows]
    checker.require(
        "candidates_sorted_heat_asc_id_asc",
        candidate_order == sorted(
            candidate_order,
            key=lambda rid: (
                float(next(row["heat_score_raw"] for row in candidate_rows if row["resource_id"] == rid)),
                rid,
            ),
        )
        and candidate_scores == sorted(candidate_scores),
    )
    for row in candidate_rows:
        source = row["source_tier"]
        expected_target = {"edge": "regional", "regional": "archive"}[source]
        used = initial_usage[source]
        expected_margin = int(capacities[source]) - (used - int(row["size_bytes"]))
        if row["target_tier"] != expected_target or row["capacity_margin_after_move_bytes"] != expected_margin:
            checker.require(
                "candidate_target_and_margin",
                False,
                {"resource_id": row["resource_id"], "expected_target": expected_target, "expected_margin": expected_margin},
            )
    checker.check("all_candidate_targets_and_margins_correct", True)

    # 4. Batch bandwidth, ordering, exclusivity and execution progress.
    batch_numbers = [batch["batch_no"] for batch in plan["batches"]]
    checker.require("batch_numbers_sequential", batch_numbers == list(range(1, len(batch_numbers) + 1)))
    all_planned_ids = []
    for batch in plan["batches"]:
        total = sum(int(item["size_bytes"]) for item in batch["resources"])
        ids = [item["resource_id"] for item in batch["resources"]]
        if total != int(batch["total_bytes"]) or total > budget or len(ids) != len(set(ids)):
            checker.require(
                "batch_bandwidth_and_identity",
                False,
                {"batch_no": batch["batch_no"], "total": total, "budget": budget, "ids": ids},
            )
        if any(item["source_tier"] != batch["source_tier"] or item["target_tier"] != batch["target_tier"] for item in batch["resources"]):
            checker.require("batch_direction_homogeneous", False, {"batch_no": batch["batch_no"]})
        all_planned_ids.extend(ids)
    checker.check("all_batches_within_bandwidth_budget", all(b["total_bytes"] <= budget for b in plan["batches"]))
    checker.check("planned_resource_operations_unique", len(all_planned_ids) == len(set(all_planned_ids)))

    checker.require("state_completed", state.get("status") == "completed", {"status": state.get("status")})
    progress = {item["batch_no"]: item for item in state["batch_progress"]}
    checker.require(
        "all_state_batches_completed",
        all(progress[b["batch_no"]]["status"] == "completed" for b in plan["batches"]),
    )

    snapshot = state["resource_snapshot"]
    groups = {tier: [] for tier in capacities}
    ledger_usage = {tier: 0 for tier in capacities}
    for rid, item in snapshot.items():
        layer = item["layer"]
        if layer not in capacities:
            checker.require("snapshot_layer_valid", False, {"resource_id": rid, "layer": layer})
        groups[layer].append(rid)
        ledger_usage[layer] += int(item["size_bytes"])
    for tier in capacities:
        stored = state["tiers"][tier]
        checker.require(
            f"state_ledger_reconciles_{tier}",
            int(stored["used_bytes"]) == ledger_usage[tier]
            and int(stored["resource_count"]) == len(groups[tier]),
            {
                "stored_used": stored["used_bytes"],
                "snapshot_used": ledger_usage[tier],
                "stored_count": stored["resource_count"],
                "snapshot_count": len(groups[tier]),
            },
        )
        checker.require(
            f"final_capacity_within_{tier}",
            ledger_usage[tier] <= int(capacities[tier]),
            {"used": ledger_usage[tier], "capacity": capacities[tier]},
        )

    for batch in plan["batches"]:
        for item in batch["resources"]:
            checker.require(
                "final_snapshot_matches_planned_target",
                snapshot[item["resource_id"]]["layer"] == item["target_tier"],
                {"resource_id": item["resource_id"], "target": item["target_tier"]},
            )

    # 5. Recall records and priority.
    recall_rows = recalls_artifact["rows"]
    checker.require("two_archive_recall_samples", len(recall_rows) == 2, {"count": len(recall_rows)})
    expected_recall_order = [
        row["resource_id"]
        for row in sorted(
            recall_rows,
            key=lambda row: (-float(row["heat_score_raw"]), row["resource_id"]),
        )
    ]
    recall_priority_ok = (
        [row["resource_id"] for row in recall_rows] == expected_recall_order
        and [row["recall_priority"] for row in recall_rows]
        == list(range(1, len(recall_rows) + 1))
    )
    checker.require("recall_priority_sorted", recall_priority_ok)
    for record in recall_rows:
        rid = record["resource_id"]
        latest = aggregated[rid]["last"]
        checker.require(
            "recall_time_condition",
            resource_by_id[rid]["tier"] == "archive" and latest > cutoff and aggregated[rid]["post"] >= 1,
            {"resource_id": rid, "last": latest, "cutoff": cutoff},
        )
        expected_target = "edge" if aggregated[rid]["score"] >= threshold else "regional"
        checker.require(
            "recall_target_and_executed_snapshot",
            record["target_tier"] == expected_target and snapshot[rid]["layer"] == expected_target,
            {"resource_id": rid, "expected_target": expected_target, "actual_snapshot": snapshot[rid]["layer"]},
        )

    # 6. Hit-rate report is recomputed from events and the authoritative snapshot.
    before_hits = {tier: 0 for tier in capacities}
    after_hits = {tier: 0 for tier in capacities}
    for event in events:
        rid = event["resource_id"]
        before_hits[resource_by_id[rid]["tier"]] += 1
        after_hits[snapshot[rid]["layer"]] += 1
    report_tiers = {row["tier"]: row for row in report["tier_comparison"]}
    for tier in capacities:
        row = report_tiers[tier]
        checker.require(
            f"hit_report_matches_snapshot_{tier}",
            row["before"]["direct_hit_count"] == before_hits[tier]
            and row["after"]["direct_hit_count"] == after_hits[tier]
            and row["hit_delta"]["hit_count_delta"] == after_hits[tier] - before_hits[tier]
            and row["after"]["used_bytes"] == ledger_usage[tier]
            and row["after"]["resource_count"] == len(groups[tier]),
            {
                "before": before_hits[tier],
                "after": after_hits[tier],
                "report_before": row["before"]["direct_hit_count"],
                "report_after": row["after"]["direct_hit_count"],
            },
        )
    edge_summary = report["edge_hit_summary"]
    checker.require(
        "edge_hit_summary_matches_recomputation",
        edge_summary["before"]["edge_direct_hit_count"] == before_hits["edge"]
        and edge_summary["after"]["edge_direct_hit_count"] == after_hits["edge"]
        and edge_summary["delta"]["edge_direct_hit_count_delta"] == after_hits["edge"] - before_hits["edge"],
    )
    checker.require("reconciliation_artifact_ok", reconciliation["ok"] is True)

    result = {
        "ok": not checker.failures,
        "check_count": len(checker.checks),
        "failed_checks": checker.failures,
        "metrics": {
            "seed": config["seed"],
            "events": len(events),
            "resources": len(resources),
            "batches": len(plan["batches"]),
            "total_transfer_bytes": plan["total_transfer_bytes"],
            "initial_over_capacity_tiers": over_tiers,
            "tier_counts_after": {tier: len(groups[tier]) for tier in capacities},
            "tier_used_after": ledger_usage,
            "edge_hits_before": before_hits["edge"],
            "edge_hits_after": after_hits["edge"],
            "edge_hit_delta": after_hits["edge"] - before_hits["edge"],
            "recall_resource_ids": [row["resource_id"] for row in recall_rows],
        },
        "checks": checker.checks,
    }
    write_path = output_dir / "acceptance_verification.json"
    write_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["metrics"], ensure_ascii=False, indent=2))
    print(f"验收检查 {len(checker.checks)} 项，失败 {len(checker.failures)} 项")
    print(f"结果已写入 {write_path}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
