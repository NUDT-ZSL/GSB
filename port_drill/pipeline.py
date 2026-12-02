"""End-to-end orchestration: load -> validate -> simulate -> verify -> drill
-> score -> compare -> write artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Plan, load_json, load_plan, write_json
from .drill import adjudicate_boundary_samples, solve_schedule
from .engine import run_main_simulation
from .generate import ensure_sample_inputs, generate_input_files
from .reference import run_reference
from .report import render_summary_markdown, sha256_file, write_json_outputs
from .scoring import build_action_priorities, compare_candidates, compute_impact_metrics, score_group
from .validate import build_graph, canonical_events, diagnose_events, validation_summary
from .verify import compare_simulations


def run_pipeline(plan_path: str | Path | None = None,
                 output_dir: str | Path | None = None,
                 regenerate_inputs: bool = False) -> dict[str, Any]:
    plan = load_plan(plan_path)
    root = plan.root

    if regenerate_inputs:
        input_paths = generate_input_files(plan)
    else:
        input_paths = ensure_sample_inputs(plan)

    registry = load_json(input_paths["dependency_registry"])
    events_doc = load_json(input_paths["cable_events"])
    windows_doc = load_json(input_paths["window_constraints"])

    graph = build_graph(registry, windows_doc)
    validation = validation_summary(graph, registry, windows_doc, events_doc)

    ordered_events = canonical_events(events_doc, plan)
    processable_events, diagnostics_list = diagnose_events(ordered_events, graph)
    diagnostics = {
        "status": "diagnostics_emitted" if diagnostics_list else "all_events_recognizable",
        "diagnostic_count": len(diagnostics_list),
        "diagnostics": diagnostics_list,
        "rule": "不可识别事件输出带事件标识的诊断并中止该事件推演，其余事件照常推进",
    }

    main_result = run_main_simulation(graph, plan, processable_events)
    ref_result = run_reference(graph, plan, processable_events)
    verification = compare_simulations(graph, main_result, ref_result)

    impact = compute_impact_metrics(graph, main_result, plan.scoring())
    affected_set = set(impact["affected_services"])
    drill_results = [
        solve_schedule(group, graph, plan, affected_services=affected_set)
        for group in plan.candidate_groups
    ]
    boundary_policy = plan.raw.get("window_policy", {}).get("boundary", "closed_inclusive")
    boundary = {
        "policy": boundary_policy,
        "center_rule": plan.raw.get("window_policy", {}).get("center_rule", "floor_midpoint"),
        "adjudications": adjudicate_boundary_samples(
            graph, windows_doc, drill_results, boundary_policy
        ),
    }

    score_results = [
        score_group(group, drill_result, impact, plan)
        for group, drill_result in zip(plan.candidate_groups, drill_results)
    ]
    comparison = compare_candidates(score_results, drill_results, plan)
    recommended_id = comparison["recommended_group"]
    recommended_drill = next(
        drill for drill in drill_results if drill["group_id"] == recommended_id
    )
    actions = build_action_priorities(graph, main_result, recommended_drill, plan)

    output_dir_path = Path(output_dir) if output_dir else plan.output_dir
    if not output_dir_path.is_absolute():
        output_dir_path = root / output_dir_path

    input_hashes = {
        key: sha256_file(path) for key, path in input_paths.items()
    }

    event_order_trace = [
        {
            "sequence_index": index,
            "event_id": event["id"],
            "time": int(event["time"]),
            "kind": event.get("kind"),
            "berth_id": event.get("berth_id"),
            "state_id": event.get("state_id"),
            "target_service": event.get("target_service"),
            "effect": event.get("effect"),
        }
        for index, event in enumerate(processable_events, start=1)
    ]

    artifacts: dict[str, Any] = {
        "validation_report.json": validation,
        "identifiability_diagnostics.json": diagnostics,
        "affected_sets.json": {
            "schema": "port-drill/affected-sets@1",
            "seed": plan.seed,
            "ordering_rule": events_doc.get("ordering_rule", ""),
            "processed_event_order": event_order_trace,
            "event_snapshots": main_result["event_snapshots"],
            "moment_affected": main_result["moment_affected"],
        },
        "interval_table.json": {
            "schema": "port-drill/interval-table@1",
            "seed": plan.seed,
            "time_range": main_result["time_range"],
            "merge_rule": "重叠或相接（next_start <= current_end）的失能片段合并；跨度=last_recovered-first_affected",
            "total_downtime_ticks": main_result["total_downtime_ticks"],
            "services": [main_result["interval_table"][sid] for sid in graph.service_order],
        },
        "verification_report.json": verification,
        "boundary_adjudications.json": boundary,
        "drill_timeline.json": {
            "schema": "port-drill/drill-timeline@1",
            "seed": plan.seed,
            "policy": plan.raw.get("window_policy", {}),
            "solver": plan.raw.get("solver", {}),
            "groups": drill_results,
        },
        "conflicts.json": {
            "schema": "port-drill/conflicts@1",
            "conflict_types": {
                "out_of_window_start": "越窗开始",
                "out_of_window_end": "越窗结束",
                "overlap_in_window": "窗口内步骤重叠",
                "dependency_reversed": "依赖边逆序",
            },
            "groups": [
                {
                    "group_id": drill["group_id"],
                    "group_label": drill["group_label"],
                    "conflict_count": len(drill["raw_conflicts"]),
                    "conflicts": drill["raw_conflicts"],
                    "suggested_order": drill["suggested_order"],
                    "adjustments": drill["adjustments"],
                    "residual_conflicts": drill["residual_conflicts"],
                    "feasible": drill["feasible"],
                }
                for drill in drill_results
            ],
        },
        "scores.json": {
            "schema": "port-drill/scores@1",
            "scoring_declaration": plan.scoring(),
            "impact_metrics": impact,
            "group_scores": score_results,
            "action_priorities": actions,
        },
        "candidate_comparison.json": comparison,
        "run_summary.json": {
            "seed": plan.seed,
            "logical_step": plan.logical_step,
            "validation_status": validation["status"],
            "rejection_count": validation["rejection_count"],
            "diagnostic_count": diagnostics["diagnostic_count"],
            "verification_match": verification["match"],
            "total_downtime_ticks": main_result["total_downtime_ticks"],
            "affected_services": impact["affected_services"],
            "groups": [
                {
                    "group_id": score["group_id"],
                    "total_score": score["total_score"],
                    "success_score": score["components"]["switch_success"]["component_score"],
                    "raw_conflict_count": score["raw_conflict_count"],
                    "residual_conflict_count": score["residual_conflict_count"],
                    "feasible": score["feasible"],
                }
                for score in score_results
            ],
            "recommended_group": recommended_id,
            "recommendation_reason": comparison["recommendation_reason"],
        },
    }

    written_paths = write_json_outputs(output_dir_path, artifacts)

    ctx = {
        "plan": plan,
        "graph": graph,
        "validation": validation,
        "diagnostics": diagnostics,
        "main_result": main_result,
        "verification": verification,
        "boundary": boundary,
        "impact": impact,
        "score_results": score_results,
        "drill_results": drill_results,
        "comparison": comparison,
        "actions": actions,
        "input_hashes": input_hashes,
        "output_files": [path.name for path in written_paths] + ["summary.md", "run_manifest.json"],
    }
    summary_md = render_summary_markdown(ctx)
    summary_path = output_dir_path / "summary.md"
    summary_path.write_text(summary_md, encoding="utf-8")
    written_paths.append(summary_path)

    manifest = {
        "schema": "port-drill/run-manifest@1",
        "plan_path": str(plan.path),
        "seed": plan.seed,
        "logical_step": plan.logical_step,
        "input_sha256": input_hashes,
        "output_dir": str(output_dir_path),
        "output_files": sorted(path.name for path in written_paths),
        "verification_match": verification["match"],
        "recommended_group": recommended_id,
        "rejection_count": validation["rejection_count"],
        "diagnostic_count": diagnostics["diagnostic_count"],
    }
    manifest_path = write_json(output_dir_path / "run_manifest.json", manifest)
    written_paths.append(manifest_path)

    return {
        "plan": plan,
        "output_dir": output_dir_path,
        "written_paths": written_paths,
        "validation": validation,
        "diagnostics": diagnostics,
        "main_result": main_result,
        "reference_result": ref_result,
        "verification": verification,
        "drill_results": drill_results,
        "boundary": boundary,
        "impact": impact,
        "score_results": score_results,
        "comparison": comparison,
        "actions": actions,
        "manifest": manifest,
    }


def regenerate_sample(plan_path: str | Path | None = None,
                      init_plan: bool = False,
                      force_plan: bool = False) -> dict[str, Any]:
    if init_plan:
        from .generate import DEFAULT_SEED, write_plan_document

        explicit = Path(plan_path) if plan_path else None
        if explicit is not None:
            root = explicit.parent if explicit.suffix == ".json" else explicit
            plan_file = root / "plan.json" if explicit.suffix != ".json" else explicit
        else:
            root = Path.cwd()
            plan_file = root / "plan.json"
        if plan_file.is_file() and not force_plan:
            plan = load_plan(plan_file)
            files = generate_input_files(plan)
            return {"plan": plan_file, "inputs": files, "plan_unchanged": True}
        seed = DEFAULT_SEED
        plan_file = write_plan_document(root, seed)
        plan = load_plan(plan_file)
        files = generate_input_files(plan)
        return {"plan": plan_file, "inputs": files, "plan_unchanged": False}
    plan = load_plan(plan_path)
    files = generate_input_files(plan)
    return {"plan": plan.path, "inputs": files}
