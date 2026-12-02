"""End-to-end orchestration: generate -> analyze -> plan -> merge -> read
-> compare -> diagnose -> persist, plus the old-snapshot and resume demos."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .analysis import analyze_scenario
from .compare import run_workload
from .config import (
    DATA_DIR,
    DEFAULT_GAP_RANGE,
    DEFAULT_MINUTES,
    DEFAULT_SEED,
    MAIN_DB,
    OLD_SAMPLE_DB,
    RESUME_ONESHOT_DB,
    RESUME_RESUME_DB,
    STATE_DIR,
    VERSION_WATCH_DB,
)
from .diagnostics import build_diagnostics, render_markdown
from .generator import build_old_snapshot_sample, extend_scenario, generate_scenario
from .merger import CompactionEngine, canonical_hash
from .model import write_json
from .persistence import ChainDB
from .planner import build_merge_plan
from .reader import BlockStore, execute_request
from .errors import E_BLOCK_MISSING


def detect_input_change(db: ChainDB, analysis: dict[str, Any]) -> dict[str, Any]:
    """Compare the stored chain fingerprint with a new analysis input."""
    meta = db.meta_get()
    if meta is None:
        return {"state": "new", "new_max_version": analysis["max_version"]}
    if meta.get("input_fingerprint") == analysis["fingerprint"]:
        return {
            "state": "unchanged",
            "old_max_version": meta.get("max_snapshot_version"),
            "new_max_version": analysis["max_version"],
            "recompute_count": meta.get("recompute_count", 0),
        }
    old_max = meta.get("max_snapshot_version")
    new_max = analysis["max_version"]
    return {
        "state": "version_increased" if (old_max is not None and new_max > old_max) else "content_changed",
        "old_fingerprint": meta.get("input_fingerprint"),
        "new_fingerprint": analysis["fingerprint"],
        "old_max_version": old_max,
        "new_max_version": new_max,
        "recompute_count": meta.get("recompute_count", 0),
    }


def _analysis_report(analysis: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": analysis["format"],
        "seed": analysis["seed"],
        "channels": analysis["channels"],
        "channel_names": analysis["channel_names"],
        "summary": {
            "write_count": analysis["write_count"],
            "snapshot_create_count": len(analysis["create_versions"]),
            "live_snapshot_count": len(analysis["live_versions"]),
            "deleted_snapshot_count": len(analysis["deleted_versions"]),
            "block_count": len(analysis["blocks"]),
            "interval_row_count": len(analysis["interval_rows"]),
            "snapshot_reference_row_count": len(analysis["snapshot_ref_rows"]),
            "reclaim_candidate_count": len(analysis["reclaim_items"]),
        },
        "channel_interval_stats": analysis["channel_stats"],
        "version_interval_table": analysis["interval_rows"],
        "snapshot_reference_table": analysis["snapshot_ref_rows"],
        "effective_values_by_snapshot": analysis["effective_values"],
        "refcount_details": list(analysis["refcounts"].values()),
    }


def _lean_comparison(comparison: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in comparison.items()
        if key != "rows"
    } | {
        "rows": [
            {
                "request_id": row["request_id"],
                "key": row["key"],
                "target": row["target"],
                "target_label": row["target_label"],
                "oracle_value": row["oracle_value"],
                "baseline_value": row["baseline_value"],
                "pruned_value": row["pruned_value"],
                "matched": row["matched"],
                "baseline_layers": row["baseline"]["layers_visited"],
                "baseline_blocks": row["baseline"]["blocks_accessed"],
                "baseline_block_id": row["baseline"]["block_id"],
                "pruned_layers": row["pruned"]["layers_visited"],
                "pruned_blocks": row["pruned"]["blocks_accessed"],
                "pruned_block_id": row["pruned"]["block_id"],
                "redirect_used": row["pruned"]["redirect_used"],
                "pruned_status": row["pruned"]["status"],
                "pruned_error_code": row["pruned"]["error_code"],
                "attribution": row["attribution"],
            }
            for row in comparison["rows"]
        ]
    }


def _persist_read_plans(db: ChainDB, comparison: dict[str, Any]) -> int:
    count = 0
    for row in comparison["rows"]:
        db.save_read_plan(
            {
                "request_id": row["request_id"],
                "key": row["key"],
                "target": row["target"],
                "status": row["pruned"]["status"],
                "layers_before": row["baseline"]["layers_visited"],
                "blocks_before": row["baseline"]["blocks_accessed"],
                "layers_after": row["pruned"]["layers_visited"],
                "blocks_after": row["pruned"]["blocks_accessed"],
                "pruned_path": {
                    "redirect_used": row["pruned"]["redirect_used"],
                    "resolved_block_id": row["pruned"]["block_id"],
                    "hops": row["pruned"]["hops"],
                },
                "result": {
                    "oracle_value": row["oracle_value"],
                    "baseline_value": row["baseline_value"],
                    "pruned_value": row["pruned_value"],
                    "matched": row["matched"],
                },
            }
        )
        count += 1
    return count


def run_main_pipeline(
    root: str | Path = Path.cwd(),
    *,
    seed: int = DEFAULT_SEED,
    minutes: int = DEFAULT_MINUTES,
    gap_range: tuple[int, int] = DEFAULT_GAP_RANGE,
    delete_count: int | None = None,
    db_path: str | Path | None = None,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    root = Path(root)
    data_dir = root / "data"
    state_dir = root / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(db_path) if db_path else (state_dir / "chain.db")
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)

    scenario = generate_scenario(seed=seed, minutes=minutes, gap_range=gap_range,
                                 delete_count=delete_count)
    analysis = analyze_scenario(scenario)
    plan = build_merge_plan(analysis)

    db = ChainDB(db_path)
    engine = CompactionEngine(db, analysis)
    prepare_mode = engine.prepare()
    engine.run()
    pruned_view = engine.build_pruned_view()
    verification = engine.verify_live_references() if engine.completed else {}

    comparison = run_workload(analysis, pruned_view)
    plan_count = _persist_read_plans(db, comparison)
    diagnostics = build_diagnostics(analysis, plan, pruned_view, comparison)
    canonical_state_hash = (
        canonical_hash(engine.canonical_state()) if engine.completed else None
    )
    db.close()

    read_paths = {
        "description": "每个读请求的裁剪后读路径（从最新层到目标层的逐段跳跃计划）",
        "request_count": len(comparison["rows"]),
        "plans": [
            {
                "request_id": row["request_id"],
                "key": row["key"],
                "target": row["target_label"],
                "status": row["pruned"]["status"],
                "resolved_block_id": row["pruned"]["block_id"],
                "value": row["pruned_value"],
                "layers_visited": row["pruned"]["layers_visited"],
                "blocks_accessed": row["pruned"]["blocks_accessed"],
                "redirect_used": row["pruned"]["redirect_used"],
                "hops": row["pruned"]["hops"],
            }
            for row in comparison["rows"]
        ],
    }
    read_results = {
        "description": "裁剪读路径执行结果（最新值 + 各存活快照版本值）",
        "latest_values": comparison["latest_values"],
        "snapshot_version_values": comparison["version_values"],
        "comparison_all_match": comparison["all_match"],
    }
    merge_result = {
        "description": "合并结果：最终链节点、合并归属表、墓碑回收清单、版本重定向",
        "prepare_mode": prepare_mode,
        "final_nodes": pruned_view["nodes"],
        "ownership_table": pruned_view["ownership_table"],
        "tombstone_reclaim_list": pruned_view["tombstone_list"],
        "version_redirects": pruned_view["redirect_rows"],
        "operations": pruned_view["op_ids"],
        "live_reference_verification": verification,
        "canonical_state_hash": canonical_state_hash,
    }
    summary = {
        "seed": seed,
        "minutes": minutes,
        "scenario_file": "data/telemetry.json",
        "database": str(db_path.relative_to(root)) if str(db_path).startswith(str(root)) else str(db_path),
        "write_count": analysis["write_count"],
        "snapshot_versions": analysis["create_versions"],
        "live_versions": analysis["live_versions"],
        "deleted_versions": analysis["deleted_versions"],
        "layers_before_merge": 1 + len(analysis["initial_nodes"]),
        "chain_nodes_after_merge": len(pruned_view["nodes"]),
        "merge_ops": len(pruned_view["op_ids"]),
        "ownership_rows": len(pruned_view["ownership_table"]),
        "tombstones_reclaimed": len(pruned_view["tombstone_list"]),
        "read_requests": comparison["total_requests"],
        "read_plans_persisted": plan_count,
        "comparison_all_match": comparison["all_match"],
        "mismatched": comparison["mismatched_count"],
        "attribution_summary": comparison["attribution_summary"],
        "cost_totals": diagnostics["totals"],
        "bottleneck_assessment": diagnostics["bottleneck_assessment"],
        "acceptance": {
            "full_chain_oracle_matches_pruned": comparison["all_match"],
            "live_reference_verification_ok": bool(verification.get("ok")),
        },
        "artifacts": [],
    }

    artifact_paths: dict[str, Path] = {}
    if write_artifacts:
        artifact_paths["telemetry"] = write_json(data_dir / "telemetry.json", scenario)
        artifact_paths["analysis"] = write_json(data_dir / "analysis_report.json", _analysis_report(analysis))
        artifact_paths["plan"] = write_json(data_dir / "merge_plan.json", plan)
        artifact_paths["merge_result"] = write_json(data_dir / "merge_result.json", merge_result)
        artifact_paths["read_paths"] = write_json(data_dir / "read_paths.json", read_paths)
        artifact_paths["read_results"] = write_json(data_dir / "read_results.json", read_results)
        artifact_paths["comparison"] = write_json(
            data_dir / "comparison_report.json", _lean_comparison(comparison)
        )
        artifact_paths["diagnostics"] = write_json(data_dir / "diagnostics.json", diagnostics)
        md_path = data_dir / "diagnostics_report.md"
        md_path.write_text(render_markdown(diagnostics), encoding="utf-8")
        artifact_paths["diagnostics_md"] = md_path
        summary["artifacts"] = [str(path.relative_to(root)) for path in artifact_paths.values()]
        artifact_paths["summary"] = write_json(data_dir / "run_summary.json", summary)

    return {
        "scenario": scenario,
        "analysis": analysis,
        "plan": plan,
        "pruned_view": pruned_view,
        "comparison": comparison,
        "diagnostics": diagnostics,
        "merge_result": merge_result,
        "summary": summary,
        "artifact_paths": artifact_paths,
        "db_path": db_path,
    }


def verify_old_snapshot_sample(root: str | Path = Path.cwd()) -> dict[str, Any]:
    """Requirement 7 dedicated sample: old live snapshot pins SAL block."""
    root = Path(root)
    data_dir = root / "data"
    state_dir = root / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "old_snapshot_sample.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)

    scenario = build_old_snapshot_sample()
    analysis = analyze_scenario(scenario)
    plan = build_merge_plan(analysis)
    db = ChainDB(db_path)
    engine = CompactionEngine(db, analysis)
    engine.prepare()
    engine.run()
    pruned_view = engine.build_pruned_view()
    verification = engine.verify_live_references()
    comparison = run_workload(analysis, pruned_view)
    db.close()

    focus = scenario["focus"]
    focus_request_id = f"REQ-{focus['key']}-V{focus['snapshot_version']}"
    focus_row = next(row for row in comparison["rows"] if row["request_id"] == focus_request_id)
    focus_bid = focus["expected_block_id"]
    focus_rc = analysis["refcounts"][focus_bid]
    alignment = next(
        item for item in verification["refcount_alignment"] if item["block_id"] == focus_bid
    )

    # Fault injection: simulate an erroneous reclaimer dropping the pinned block.
    fault_blocks = {bid: block for bid, block in pruned_view["blocks"].items() if bid != focus_bid}
    fault_store = BlockStore(fault_blocks)
    fault_request = {
        "request_id": focus_request_id,
        "key": focus["key"],
        "target": focus["snapshot_version"],
    }
    fault_run = execute_request(
        fault_request, pruned_view["nodes"], fault_store,
        cutoff_map=analysis["cutoff_by_version"],
        redirect_map=pruned_view["redirect_map"], mode="pruned",
    )
    fault_probe = {
        "detected": fault_run.get("error_code") == E_BLOCK_MISSING,
        "error_code": fault_run.get("error_code"),
        "status": fault_run.get("status"),
        "message": fault_run.get("error_message"),
        "missing_block_id": fault_run.get("resolved_block_id"),
        "expected_missing_block_id": focus_bid,
        "expected_snapshot_version": focus["snapshot_version"],
    }

    requirement7_pass = (
        focus_row["matched"]
        and focus_row["pruned_value"] == focus["expected_value"]
        and focus_row["pruned"]["block_id"] == focus_bid
        and alignment["matches"]
        and alignment["refcount"] == len(focus_rc["live_versions"]) == 1
        and verification["ok"]
        and fault_probe.get("detected") is True
        and fault_probe["missing_block_id"] == focus_bid
    )

    report = {
        "title": "旧快照仍引用通道数据的防误删验证（需求 7）",
        "scenario_description": scenario["description"],
        "focus": focus,
        "focus_read": {
            "request_id": focus_request_id,
            "baseline_value": focus_row["baseline_value"],
            "pruned_value": focus_row["pruned_value"],
            "pruned_block_id": focus_row["pruned"]["block_id"],
            "layers_before": focus_row["baseline"]["layers_visited"],
            "layers_after": focus_row["pruned"]["layers_visited"],
            "hops": focus_row["pruned"]["hops"],
            "matched": focus_row["matched"],
        },
        "pinned_block_refcount": {
            "block_id": focus_bid,
            "refcount": focus_rc["refcount"],
            "live_snapshot_count": focus_rc["live_refs"],
            "live_versions": focus_rc["live_versions"],
            "deleted_versions": focus_rc["deleted_versions"],
            "alignment_check": alignment,
            "refcount_matches_live_snapshot_count":
                focus_rc["refcount"] == len(focus_rc["live_versions"]),
        },
        "all_live_reference_verification": {
            "ok": verification["ok"],
            "checked_reference_count": verification["checked_reference_count"],
            "all_refcount_alignments_ok": all(
                item["matches"] for item in verification["refcount_alignment"]
            ),
        },
        "boundary_eligibility": [
            {
                "boundary_id": item["boundary_id"],
                "older_version": item["older_version"],
                "newer_version": item["newer_version"],
                "eligible_before_reclaim": item["eligible_before_reclaim"],
                "decision": item["decision"],
                "deleted_exclusive_blocks": item["deleted_exclusive_blocks"],
            }
            for item in plan["boundary_analyses"]
        ],
        "fault_injection_probe": fault_probe,
        "requirement_7_pass": requirement7_pass,
    }
    write_json(data_dir / "old_snapshot_verify.json", report)
    return report


def run_resume_demo(root: str | Path = Path.cwd()) -> dict[str, Any]:
    """Prove interrupted-resume output equals one-shot full merge block-by-block."""
    root = Path(root)
    data_dir = root / "data"
    state_dir = root / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    scenario = generate_scenario(seed=99173, minutes=420, gap_range=(6, 10), delete_count=4)
    write_json(data_dir / "resume_demo_scenario.json", scenario)
    analysis = analyze_scenario(scenario)
    merge_ops_total = len(analysis["create_versions"]) - 1

    oneshot_db = state_dir / "resume_oneshot.db"
    resume_db = state_dir / "resume_resume.db"
    watch_db = state_dir / "version_watch.db"
    for path in (oneshot_db, resume_db, watch_db):
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)

    db_one = ChainDB(oneshot_db)
    engine_one = CompactionEngine(db_one, analysis)
    engine_one.prepare()
    engine_one.run()
    state_one = engine_one.canonical_state()
    hash_one = canonical_hash(state_one)
    db_one.close()

    db_resume = ChainDB(resume_db)
    engine_resume = CompactionEngine(db_resume, analysis)
    first_mode = engine_resume.prepare()
    interrupted = engine_resume.run(max_merge_ops=3)
    counter_at_interrupt = engine_resume.merge_counter
    done_after_interrupt = db_resume.done_op_ids()
    db_resume.close()

    db_continue = ChainDB(resume_db)
    engine_continue = CompactionEngine(db_continue, analysis)
    second_mode = engine_continue.prepare()
    resumed_info = engine_continue.run()
    state_two = engine_continue.canonical_state()
    hash_two = canonical_hash(state_two)
    db_continue.close()

    states_equal = state_one == state_two and hash_one == hash_two

    # ---- version-change detection / recompute -----------------------------
    db_watch = ChainDB(watch_db)
    engine_watch = CompactionEngine(db_watch, analysis)
    engine_watch.prepare()
    engine_watch.run()
    change_before = detect_input_change(db_watch, analysis)
    extended = extend_scenario(scenario, extra_writes=10)
    analysis_ext = analyze_scenario(extended)
    change = detect_input_change(db_watch, analysis_ext)
    recompute_triggered = False
    new_chain_max_version = None
    if change["state"] in ("version_increased", "content_changed"):
        db_watch.replace_analysis(analysis_ext)
        db_watch.reset_compaction()
        meta = db_watch.meta_get()
        new_recompute_count = int((meta or {}).get("recompute_count", 0)) + 1
        db_watch.meta_upsert(analysis_ext, phase="ready", recompute_count=new_recompute_count)
        db_watch.init_chain_nodes(analysis_ext)
        db_watch.set_checkpoint("merge_op_count", "0")
        db_watch.set_checkpoint("phase", "ready")
        engine_ext = CompactionEngine(db_watch, analysis_ext)
        engine_ext.run()
        recompute_triggered = engine_ext.completed
        new_chain_max_version = db_watch.meta_get()["max_snapshot_version"]
    change_after_same = detect_input_change(db_watch, analysis_ext)
    db_watch.close()

    report = {
        "title": "SQLite 增量续作与版本变化重算验证（需求 6）",
        "demo_scenario": {"seed": scenario["seed"], "write_count": analysis["write_count"],
                          "snapshot_count": len(analysis["create_versions"]),
                          "merge_ops_total": merge_ops_total},
        "oneshot": {"db": str(oneshot_db.name), "canonical_hash": hash_one,
                    "op_count": len(state_one["ops"]),
                    "ownership_rows": len(state_one["ownership"]),
                    "tombstones": len(state_one["tombstones"])},
        "interrupted_run": {
            "prepare_mode": first_mode,
            "max_merge_ops_cap": 3,
            "merge_counter_at_interrupt": counter_at_interrupt,
            "ops_persisted": done_after_interrupt,
        },
        "resumed_run": {
            "prepare_mode": second_mode,
            "resume_info": resumed_info,
            "canonical_hash": hash_two,
            "op_count": len(state_two["ops"]),
            "ownership_rows": len(state_two["ownership"]),
            "tombstones": len(state_two["tombstones"]),
        },
        "block_for_block_identical": states_equal,
        "canonical_hash_equal": hash_one == hash_two,
        "version_change_detection": {
            "unchanged_check": change_before,
            "detected_change": change,
            "recompute_executed": recompute_triggered,
            "max_version_after_recompute": new_chain_max_version,
            "fingerprint_after_recompute_matches": change_after_same["state"] == "unchanged",
        },
        "requirement_6_pass": bool(
            states_equal
            and change["state"] == "version_increased"
            and recompute_triggered
            and change_after_same["state"] == "unchanged"
        ),
    }
    write_json(data_dir / "resume_equivalence.json", report)
    return report


def run_all(
    root: str | Path = Path.cwd(),
    *,
    seed: int = DEFAULT_SEED,
    minutes: int = DEFAULT_MINUTES,
    gap_range: tuple[int, int] = DEFAULT_GAP_RANGE,
    delete_count: int | None = None,
) -> dict[str, Any]:
    main = run_main_pipeline(
        root, seed=seed, minutes=minutes,
        gap_range=gap_range, delete_count=delete_count,
    )
    old_report = verify_old_snapshot_sample(root)
    resume_report = run_resume_demo(root)
    attribution_report = run_attribution_demo(root)
    overall = {
        "main_comparison_all_match": main["summary"]["comparison_all_match"],
        "old_snapshot_requirement7_pass": old_report["requirement_7_pass"],
        "resume_requirement6_pass": resume_report["requirement_6_pass"],
        "attribution_classes_demonstrated": attribution_report["all_classes_demonstrated"],
        "artifacts": main["summary"]["artifacts"]
        + ["data/old_snapshot_verify.json", "data/resume_equivalence.json",
           "data/resume_demo_scenario.json",
           "data/difference_attribution_report.json"],
    }
    write_json(Path(root) / "data" / "overall_acceptance.json", overall)
    return {"main": main, "old_sample": old_report, "resume": resume_report,
            "attribution": attribution_report, "overall": overall}


def run_attribution_demo(root: str | Path = Path.cwd()) -> dict[str, Any]:
    """Inject each of the three diff classes and verify attribution report."""
    root = Path(root)
    data_dir = root / "data"
    state_dir = root / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "attribution_demo.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)

    scenario = build_old_snapshot_sample()
    analysis = analyze_scenario(scenario)
    db = ChainDB(db_path)
    engine = CompactionEngine(db, analysis)
    engine.prepare()
    engine.run()
    view = engine.build_pruned_view()
    clean = run_workload(analysis, view)

    injections: list[dict[str, Any]] = []

    # Class 1: merge erroneously deletes the pinned SAL block.
    fault_view = dict(view)
    fault_view["blocks"] = {
        bid: block for bid, block in view["blocks"].items() if bid != "blk-000004"
    }
    case1 = run_workload(analysis, fault_view)
    diff1 = next(d for d in case1["diffs"] if d["request_id"] == "REQ-SAL-V10")
    injections.append(
        {
            "case": "merge_deleted_block",
            "expected_class": "MERGE_DELETED_BLOCK",
            "injected_fault": "从合并视图移除旧存活快照 v10 引用的 blk-000004（模拟合并误删）",
            "request_id": "REQ-SAL-V10",
            "attributed_class": diff1["class_code"],
            "class_label": diff1["class_label"],
            "block_id": diff1.get("block_id"),
            "snapshot_version": diff1.get("snapshot_version"),
            "detected_as_expected": diff1["class_code"] == "MERGE_DELETED_BLOCK",
        }
    )

    # Class 2: version redirect / ownership mapping points to the wrong block.
    case2 = run_workload(
        analysis, view, tamper_redirects={(10, "SAL"): "blk-000017"}
    )
    diff2 = next(d for d in case2["diffs"] if d["request_id"] == "REQ-SAL-V10")
    injections.append(
        {
            "case": "version_mapping_error",
            "expected_class": "VERSION_MAPPING_ERROR",
            "injected_fault": "把 v10/SAL 的版本重定向从保留块 blk-000004 改写到 v20 的 blk-000017",
            "request_id": "REQ-SAL-V10",
            "attributed_class": diff2["class_code"],
            "class_label": diff2["class_label"],
            "block_id": diff2.get("block_id"),
            "expected_block_id": diff2.get("expected_block_id"),
            "snapshot_version": diff2.get("snapshot_version"),
            "detected_as_expected": diff2["class_code"] == "VERSION_MAPPING_ERROR",
        }
    )

    # Class 3: pruned path hits the wrong layer/entry for the latest read.
    tampered_nodes = copy.deepcopy(view["nodes"])
    merged_node = next(node for node in tampered_nodes if node["kind"] == "merged")
    candidate = next(
        block for block in view["blocks"].values()
        if block.get("kind") == "write"
        and block["key"] == "DO"
        and block["block_id"] != analysis["latest_bid"]["DO"]
    )
    merged_node["entries"]["DO"] = {
        "block_id": candidate["block_id"],
        "seq": candidate["seq"],
        "value": candidate["value"],
        "sources": [candidate["block_id"]],
    }
    case3 = run_workload(analysis, view, tamper_nodes=tampered_nodes)
    diff3 = next(d for d in case3["diffs"] if d["request_id"] == "REQ-DO-LATEST")
    injections.append(
        {
            "case": "path_pruning_error",
            "expected_class": "PATH_PRUNING_ERROR",
            "injected_fault": f"把最终合并层的 DO 入口改指向旧块 {candidate['block_id']}（模拟裁剪命中错误层）",
            "request_id": "REQ-DO-LATEST",
            "attributed_class": diff3["class_code"],
            "class_label": diff3["class_label"],
            "block_id": diff3.get("block_id"),
            "expected_block_id": diff3.get("expected_block_id"),
            "snapshot_version": diff3.get("snapshot_version"),
            "detected_as_expected": diff3["class_code"] == "PATH_PRUNING_ERROR",
        }
    )
    db.close()

    all_demonstrated = all(item["detected_as_expected"] for item in injections)
    report = {
        "title": "比对差异按块归属归因报告（需求 5）",
        "clean_chain_comparison": {
            "total_requests": clean["total_requests"],
            "matched_count": clean["matched_count"],
            "mismatched_count": clean["mismatched_count"],
            "all_match": clean["all_match"],
            "attribution_summary": clean["attribution_summary"],
        },
        "attribution_classes": {
            "MERGE_DELETED_BLOCK": "合并误删：裁剪路径访问的块被合并/回收逻辑错误移除",
            "PATH_PRUNING_ERROR": "读路径裁剪错误：跳跃计划命中错误层或仍引用已合并层",
            "VERSION_MAPPING_ERROR": "快照版本映射错误：合并归属/版本重定向指向错误保留块",
        },
        "controlled_fault_injections": injections,
        "all_classes_demonstrated": all_demonstrated,
    }
    write_json(data_dir / "difference_attribution_report.json", report)
    return report
