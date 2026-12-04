"""端到端流水线：读盘图像/真值/参考 -> 候选 -> 分组 -> 规则矩阵 ->
裁决 -> 同组配对 -> GT 核对 -> 统计与清单 -> 全部产物落盘。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from .adjudicate import adjudicate
from .config import resolve_path
from .detect import extract_all_candidates
from .evaluation import evaluate_against_gt
from .grouping import group_candidates
from .pairing import build_preference_pairs
from .report import write_all_outputs
from .rules import evaluate_rules
from .stats import build_overlap_watch_list, build_review_checklist, compute_quality_stats
from .synthesis import generate_dataset, load_dataset_inputs


def run_pipeline(cfg: Dict[str, Any], consistency: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """执行候选复检与配对流程并写出全部产物，返回内存中的完整结果包。"""
    inputs = load_dataset_inputs(cfg)
    candidates, diagnostics = extract_all_candidates(inputs, cfg)
    groups = group_candidates(candidates, cfg)
    references_by_image = {item["image_id"]: item["reference"] for item in inputs}
    rule_result = evaluate_rules(candidates, groups, references_by_image, cfg)
    adjudications = adjudicate(candidates, rule_result, cfg)
    pairing_result = build_preference_pairs(
        candidates, adjudications, groups, cfg, rule_result["checks_by_candidate"]
    )
    evaluation = evaluate_against_gt(cfg, inputs, candidates, adjudications)
    stats = compute_quality_stats(
        cfg, candidates, adjudications, groups, pairing_result, rule_result, evaluation, inputs
    )
    checklist = build_review_checklist(cfg, groups, adjudications, inputs)
    overlap_watch = build_overlap_watch_list(cfg, groups, adjudications)
    out_dir = resolve_path(cfg, "output_dir")
    output_paths = write_all_outputs(
        cfg=cfg,
        out_dir=out_dir,
        candidates=candidates,
        diagnostics=diagnostics,
        groups=groups,
        rule_result=rule_result,
        adjudications=adjudications,
        pairing_result=pairing_result,
        stats=stats,
        evaluation=evaluation,
        checklist=checklist,
        overlap_watch=overlap_watch,
        consistency=consistency,
    )
    return {
        "cfg": cfg,
        "inputs": inputs,
        "candidates": candidates,
        "diagnostics": diagnostics,
        "groups": groups,
        "rule_result": rule_result,
        "adjudications": adjudications,
        "pairing_result": pairing_result,
        "evaluation": evaluation,
        "stats": stats,
        "checklist": checklist,
        "overlap_watch": overlap_watch,
        "output_paths": output_paths,
        "out_dir": str(out_dir),
    }


def run_all(cfg: Dict[str, Any], run_repro: bool = True, run_fixture: bool = True) -> Dict[str, Any]:
    """完整命令行流程：先生成确定性数据集，再做双跑一致性核对，
    然后运行主流水线（报告中嵌入一致性结论），最后跑人工构造夹具验收。"""
    records = generate_dataset(cfg)
    consistency = None
    if run_repro:
        from .reproducibility import verify_reproducibility

        consistency = verify_reproducibility(cfg)
    bundle = run_pipeline(cfg, consistency=consistency)
    fixture_result = None
    if run_fixture:
        from .acceptance_fixture import run_fixture_demo

        fixture_result = run_fixture_demo(cfg)
    return {
        "dataset_records": records,
        "consistency": consistency,
        "bundle": bundle,
        "fixture": fixture_result,
    }
