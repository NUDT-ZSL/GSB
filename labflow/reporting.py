"""推演结果落盘：账目、缺口、承接、归因、动作、守恒与增量比对报告。"""

from __future__ import annotations

import json
import os


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)


def _node_series(sim_result, horizon):
    rows = {}
    for node_id, accounts in sim_result["node_accounts"].items():
        horizon_accounts = [acc for acc in accounts if not acc["drain"]]
        rows[node_id] = {
            "node_type": horizon_accounts[0]["node_type"] if horizon_accounts else None,
            "arrival_series": [acc["arrival"] for acc in horizon_accounts],
            "served_series": [acc["served"] for acc in horizon_accounts],
            "rejected_series": [acc["rejected"] for acc in horizon_accounts],
            "occupancy_series": [acc["occupancy"] for acc in horizon_accounts],
            "effective_rate_series": [acc["effective_rate"] for acc in horizon_accounts],
            "avg_delay_series": [acc["avg_delay"] for acc in horizon_accounts],
            "backlog_flags": [acc["backlog"] for acc in horizon_accounts],
            "drain_series": [
                {"slot": acc["slot"], "occupancy": acc["occupancy"],
                 "served": acc["served"]}
                for acc in accounts if acc["drain"]
            ],
        }
    return rows


def write_run_bundle(output_dir, scenario, validation_errors, result):
    os.makedirs(output_dir, exist_ok=True)
    sim = result["simulation"]
    horizon = scenario.horizon

    write_json(os.path.join(output_dir, "validation_errors.json"), {
        "error_count": len(validation_errors),
        "errors": validation_errors,
    })
    write_json(os.path.join(output_dir, "node_accounts.json"), {
        "horizon": horizon,
        "nodes": _node_series(sim, horizon),
        "first_backlog": sim["first_backlog"],
        "backlog_episodes": sim["backlog_episodes"],
        "drain_slots": sim["drain_slots"],
    })
    write_json(os.path.join(output_dir, "instrument_accounts.json"), {
        iid: {
            "offered_series": stats["offered"],
            "success_series": stats["success_series"],
            "lost_series": stats["lost"],
            "loss_reasons": stats["loss_reasons"],
            "total_offered": stats["total_offered"],
            "total_success": stats["total_success"],
            "total_lost": stats["total_lost"],
            "avg_delay": stats["avg_delay"],
        }
        for iid, stats in sim["instrument_stats"].items()
    })
    write_json(os.path.join(output_dir, "loss_ledger.json"), sim["losses"])
    write_json(os.path.join(output_dir, "degradation_and_attribution.json"), {
        "degradation_intervals": result["degradation_intervals"],
        "attribution": result["attribution"],
    })
    write_json(os.path.join(output_dir, "gap_report.json"), result["gap_report"])
    write_json(os.path.join(output_dir, "takeover_report.json"), result["takeover_report"])
    write_json(os.path.join(output_dir, "retransmit_report.json"), result["retransmit_report"])
    write_json(os.path.join(output_dir, "action_plan.json"), result["action_plan"])
    write_json(os.path.join(output_dir, "conservation_report.json"), result["conservation"])
    write_json(os.path.join(output_dir, "policy_effective.json"), result["policy"])
    write_json(os.path.join(output_dir, "summary.json"), _summary(scenario, result))


def write_incremental_bundle(output_dir, incremental):
    os.makedirs(output_dir, exist_ok=True)
    payload = {
        "tweaks": incremental["tweaks"],
        "affected_scopes": incremental["affected_scopes"],
        "baseline_policy": incremental["baseline_policy"],
        "changed_policy": incremental["changed_policy"],
        "identical": incremental["identical"],
        "first_difference": incremental["first_difference"],
        "baseline_conservation": incremental["incremental_result"]["conservation"],
        "full_recompute_conservation": incremental["full_recompute_result"]["conservation"],
    }
    write_json(os.path.join(output_dir, "incremental_diff_report.json"), payload)


def _summary(scenario, result):
    sim = result["simulation"]
    gaps = result["gap_report"]
    retransmit = result["retransmit_report"]
    takeover = result["takeover_report"]
    return {
        "horizon": scenario.horizon,
        "instrument_count": len(scenario.instruments),
        "gateway_count": len(scenario.gateways),
        "agg_count": len(scenario.aggnodes),
        "event_count": len(scenario.events),
        "first_backlog": sim["first_backlog"][0] if sim["first_backlog"] else None,
        "backlog_episode_count": len(sim["backlog_episodes"]),
        "total_missing_messages": gaps["total_missing_messages"],
        "instruments_with_gap": sum(1 for row in gaps["instrument_summary"]
                                    if not row["complete"]),
        "retransmit_feasible_messages": retransmit["feasible_messages"],
        "retransmit_infeasible_messages": retransmit["infeasible_messages"],
        "takeover_infeasible_instruments": [
            row["instrument_id"] for row in takeover["instruments"]
            if not row["status"].startswith("ASSIGNED")
        ],
        "conservation_all_balanced": result["conservation"]["all_balanced"],
        "action_count": len(result["action_plan"]),
    }

