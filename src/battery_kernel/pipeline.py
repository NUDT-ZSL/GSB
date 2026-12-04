"""高层编排：单场景运行、中断阶段、续训、重放与产物落盘。"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .accounting import (
    bucket_comm_order,
    build_bottleneck_summary,
    build_run_summary,
    build_timeline,
    compare_full_runs,
    consumed_sample_sequence,
    enrich_step_records,
)
from .checkpoint import load_checkpoint_file
from .engine import KernelEngine
from .workspace import (
    ScenarioBundle,
    read_json,
    read_jsonl,
    write_csv,
    write_json,
    write_jsonl,
)


@dataclass
class ScenarioRun:
    scenario: str
    out_dir: Path
    bundle: ScenarioBundle
    result: dict[str, Any]
    records: list[dict[str, Any]]
    summary: dict[str, Any]
    timeline: dict[str, Any]
    bottleneck: dict[str, Any]


def write_run_artifacts(out_dir: Path, run: ScenarioRun) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(out_dir / "step_accounts.jsonl", run.records)
    write_csv(out_dir / "step_accounts.csv", run.records)
    write_jsonl(out_dir / "event_trace.jsonl", run.result["trace"])
    write_jsonl(out_dir / "backpressure_events.jsonl", run.result["bp_events"])
    write_json(out_dir / "timeline.json", run.timeline)
    write_json(out_dir / "bottleneck_summary.json", run.bottleneck)
    write_json(out_dir / "run_summary.json", run.summary)
    write_json(out_dir / "artifacts_manifest.json", {
        "kernel_version": __version__,
        "scenario": run.scenario,
        "files": [
            "step_accounts.jsonl", "step_accounts.csv", "event_trace.jsonl",
            "backpressure_events.jsonl", "timeline.json",
            "bottleneck_summary.json", "run_summary.json",
        ],
    })


def run_scenario(workspace: Path, scenario: str, out_dir: Path | str,
                 *, interrupt_spec: dict[str, Any] | None = None,
                 use_config_interrupt: bool = False,
                 checkpoint_path: Path | str | None = None,
                 write_artifacts: bool = True) -> ScenarioRun:
    bundle = ScenarioBundle.load(workspace, scenario)
    spec = interrupt_spec
    if spec is None and use_config_interrupt:
        configured = bundle.config.get("interrupt") or {}
        if configured.get("enabled"):
            spec = dict(configured)
    engine = KernelEngine(bundle, interrupt=spec)
    result = engine.run()

    records = enrich_step_records(result["step_records"], result["bp_events"])
    summary = build_run_summary(
        scenario=bundle.name, seed=int(bundle.manifest["seed"]),
        records=records, trace=result["trace"], bp_events=result["bp_events"],
        consume_cursor=result["consume_cursor"], total_samples=result["total_samples"],
        max_allocated_bytes=result["max_allocated_bytes"],
        budget_bytes=result["budget_bytes"],
    )
    timeline = build_timeline(records)
    bottleneck = build_bottleneck_summary(records)
    run = ScenarioRun(
        scenario=bundle.name, out_dir=Path(out_dir), bundle=bundle, result=result,
        records=records, summary=summary, timeline=timeline, bottleneck=bottleneck,
    )
    if checkpoint_path is not None and result["snapshot"] is not None:
        checkpoint_path = Path(checkpoint_path)
        write_json(checkpoint_path, result["snapshot"])
        run.summary["checkpoint"] = {
            "path": str(checkpoint_path),
            "captured_at_virtual_us": result["snapshot"]["captured_at_virtual_us"],
            "interrupt_point": result["interrupt_point"],
        }
        if write_artifacts:
            write_json(run.out_dir / "checkpoint_info.json", run.summary["checkpoint"])
    if write_artifacts:
        write_run_artifacts(run.out_dir, run)
    return run


def resume_from_checkpoint(workspace: Path, scenario: str,
                           checkpoint_path: Path | str, out_dir: Path | str,
                           *, write_artifacts: bool = True) -> dict[str, Any]:
    bundle = ScenarioBundle.load(workspace, scenario)
    snapshot = load_checkpoint_file(checkpoint_path, bundle)
    engine = KernelEngine.from_snapshot(snapshot, bundle)
    result = engine.run()

    new_raw_records = result["new_step_records"]
    records = enrich_step_records(new_raw_records, result["bp_events"])
    summary = build_run_summary(
        scenario=bundle.name, seed=int(bundle.manifest["seed"]),
        records=enrich_step_records(result["step_records"], result["bp_events"]),
        trace=result["trace"], bp_events=result["bp_events"],
        consume_cursor=result["consume_cursor"], total_samples=result["total_samples"],
        max_allocated_bytes=result["max_allocated_bytes"],
        budget_bytes=result["budget_bytes"],
    )
    timeline = build_timeline(records)
    bottleneck = build_bottleneck_summary(records)
    out_dir = Path(out_dir)
    if write_artifacts:
        out_dir.mkdir(parents=True, exist_ok=True)
        write_jsonl(out_dir / "step_accounts.jsonl", records)
        write_csv(out_dir / "step_accounts.csv", records)
        write_jsonl(out_dir / "event_trace.jsonl", result["trace"])
        write_jsonl(out_dir / "backpressure_events.jsonl", result["new_bp_events"])
        write_json(out_dir / "timeline.json", timeline)
        write_json(out_dir / "bottleneck_summary.json", bottleneck)
        write_json(out_dir / "resume_summary.json", summary)
        write_json(out_dir / "resume_checkpoint_validation.json", {
            "business_code": "OK",
            "checkpoint": str(checkpoint_path),
            "validated_sections": [
                "schema", "seed", "file_hashes", "consume_cursor", "queues",
                "movers", "checkout", "step_runtime", "buckets", "heap", "bp",
            ],
        })
    return {
        "bundle": bundle, "result": result, "records": records, "summary": summary,
        "new_raw_records": new_raw_records,
        "merged_bp_events": result["bp_events"],
        "out_dir": out_dir,
    }


def run_interrupt_resume_flow(workspace: Path, output_root: Path) -> dict[str, Any]:
    """中断落在梯度累积中间步的完整流程：参考运行 -> 中断阶段 -> 续训 -> 核对。"""
    output_root = Path(output_root)
    scenario = "interrupt_mid_accum"
    base = output_root / scenario
    reference_dir = base
    phase_dir = base / "interrupt_phase"
    resume_dir = base / "resume"
    checkpoint_path = base / "checkpoint_at_interrupt.json"

    reference = run_scenario(workspace, scenario, reference_dir)
    phase = run_scenario(
        workspace, scenario, phase_dir,
        use_config_interrupt=True, checkpoint_path=checkpoint_path,
    )
    if phase.result["stop_reason"] != "interrupt" or phase.result["snapshot"] is None:
        raise RuntimeError("中断阶段未在声明落点停止并生成检查点")

    resume = resume_from_checkpoint(workspace, scenario, checkpoint_path, resume_dir)

    phase_raw = phase.result["step_records"]
    resume_new_raw = resume["new_raw_records"]
    merged_raw = sorted(phase_raw + resume_new_raw, key=lambda r: int(r["step_index"]))
    merged_indices = [int(r["step_index"]) for r in merged_raw]
    expected_indices = list(range(len(reference.records)))
    sequence_contiguous = merged_indices == expected_indices

    merged_bp = resume["merged_bp_events"]
    merged_records = enrich_step_records(merged_raw, merged_bp)
    merged_trace = phase.result["trace"] + resume["result"]["trace"]

    write_jsonl(base / "merged_step_accounts.jsonl", merged_records)
    write_csv(base / "merged_step_accounts.csv", merged_records)
    write_jsonl(base / "merged_event_trace.jsonl", merged_trace)
    write_jsonl(base / "merged_backpressure_events.jsonl", merged_bp)
    write_json(base / "merged_timeline.json", build_timeline(merged_records))
    write_json(base / "merged_bottleneck_summary.json",
               build_bottleneck_summary(merged_records))

    comparison = compare_full_runs(
        merged_trace, merged_records,
        reference.result["trace"], reference.records,
        merged_bp, reference.result["bp_events"],
    )

    merged_consumed = consumed_sample_sequence(merged_records)
    ref_consumed = reference.summary["consumed_sequence"]
    merged_comm_order = bucket_comm_order(merged_trace)
    ref_comm_order = bucket_comm_order(reference.result["trace"])

    report = {
        "scenario": scenario,
        "checkpoint": str(checkpoint_path),
        "interrupt_point": phase.result["interrupt_point"],
        "phase_finalized_steps": [int(r["step_index"]) for r in phase_raw],
        "resume_new_steps": [int(r["step_index"]) for r in resume_new_raw],
        "merged_step_indices": merged_indices,
        "sequence_contiguous_no_dup_no_skip": sequence_contiguous,
        "consumed_sequence_match": merged_consumed == ref_consumed,
        "consumed_sequence": merged_consumed,
        "bucket_comm_order_match": merged_comm_order == ref_comm_order,
        "bucket_comm_order_count": len(merged_comm_order),
        "event_and_account_comparison": comparison,
        "resume_overall_match": bool(
            comparison["match"]
            and sequence_contiguous
            and merged_consumed == ref_consumed
            and merged_comm_order == ref_comm_order
        ),
    }
    write_json(base / "resume_consistency.json", report)
    return report


def run_replay_comparison(workspace: Path, scenario: str, output_root: Path) -> dict[str, Any]:
    """用同一工作区输入完整重放一次，并与首轮产物逐训练步核对。"""
    output_root = Path(output_root)
    primary_dir = output_root / scenario
    replay_dir = output_root / f"{scenario}_replay"
    replay = run_scenario(workspace, scenario, replay_dir)
    primary_records = read_jsonl(primary_dir / "step_accounts.jsonl")
    primary_trace = read_jsonl(primary_dir / "event_trace.jsonl")
    primary_bp = read_jsonl(primary_dir / "backpressure_events.jsonl")
    comparison = compare_full_runs(
        replay.result["trace"], replay.records,
        primary_trace, primary_records,
        replay.result["bp_events"], primary_bp,
    )
    report = {
        "scenario": scenario,
        "primary_dir": str(primary_dir),
        "replay_dir": str(replay_dir),
        "seed": replay.bundle.manifest["seed"],
        "match": comparison["match"],
        "comparison": comparison,
    }
    write_json(replay_dir / "replay_comparison.json", report)
    return report


def run_all(workspace: Path, output_root: Path, *, generate: bool = True,
            master_seed: int = 20261205) -> dict[str, Any]:
    from .generator import (
        DEFAULT_MASTER_SEED,
        SCENARIO_SPECS,
        byte_reproduction_check,
        generate_workspace,
    )

    master_seed = int(master_seed or DEFAULT_MASTER_SEED)

    workspace = Path(workspace)
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    generation = None
    repro = None
    if generate:
        generation = generate_workspace(workspace, master_seed=master_seed)
        repro = byte_reproduction_check(workspace, master_seed=master_seed)
        write_json(output_root / "generator_byte_repro.json", repro)

    scenario_runs: dict[str, ScenarioRun] = {}
    replay_reports: list[dict[str, Any]] = []
    for spec in SCENARIO_SPECS:
        run = run_scenario(workspace, spec.name, output_root / spec.name)
        scenario_runs[spec.name] = run
        replay_reports.append(run_replay_comparison(workspace, spec.name, output_root))

    interrupt_report = run_interrupt_resume_flow(workspace, output_root)

    master = {
        "kernel_version": __version__,
        "workspace": str(workspace.resolve()),
        "output": str(output_root.resolve()),
        "master_seed": master_seed,
        "generation": "generated" if generate else "reused_existing",
        "generator_byte_repro_match": repro["match"] if repro else None,
        "replay_matches": {report["scenario"]: report["match"] for report in replay_reports},
        "interrupt_resume_match": interrupt_report["resume_overall_match"],
        "scenario_artifacts": {
            spec.name: str(output_root / spec.name) for spec in SCENARIO_SPECS
        },
    }
    write_json(output_root / "run_manifest.json", master)
    return master
