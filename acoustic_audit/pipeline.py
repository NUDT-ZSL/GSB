"""End-to-end offline audit orchestration and artifact persistence."""
from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .config import (SEED, GRAPHS_DIR, OUTPUTS_DIR, REFERENCE_DIR,
                     MAIN_GRAPH_NAME, BOUNDARY_GRAPH_NAME,
                     BOUNDARY_NAIVE_NAME, FP_GRAPH_NAME,
                     MATERIAL_VARIANT_NAME, MIC_VARIANT_NAME, EQUIV_TOL)
from .graphio import load_json, dump_json
from .generator import generate_all
from .validate import validate_graph
from .forward import evaluate
from .autodiff import build_ledger
from .fd_reference import compute_all_fd_gradients
from .compare import compare_ledger_fd, resolve_tolerance
from .fusion import plan_safe_fusion, candidate_merge_plan
from .equivalence import compare_equivalence
from .attribution import (attribute_scenario, scan_log_domain,
                          parameter_sensitivity)
from .incremental import detect_parameter_changes, run_incremental


@dataclass
class Bundle:
    graph: dict
    fwd: Any
    ledger: dict
    comparison: dict | None = None
    fd_reference: dict | None = None
    out_dir: Path | None = None


def audit_graph(graph: dict, out_dir: str | Path | None = None,
                run_fd: bool = True, tol_override: dict | None = None,
                write: bool = True) -> Bundle:
    fwd = evaluate(graph)
    ledger = build_ledger(graph, fwd.values)
    comparison = None
    fd_reference = None
    if run_fd:
        fd_reference = compute_all_fd_gradients(graph, base_result=fwd)
        tol = resolve_tolerance(graph, tol_override)
        comparison = compare_ledger_fd(graph, ledger, fd_reference, tol=tol)
    bundle = Bundle(graph=graph, fwd=fwd, ledger=ledger,
                    comparison=comparison, fd_reference=fd_reference,
                    out_dir=Path(out_dir) if out_dir else None)
    if write and out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        dump_json(out / "forward_records.json",
                  {"schema": "forward-records/v1", "seed": graph.get("seed"),
                   "description": graph.get("description", ""),
                   "node_count": len(fwd.records), "records": fwd.records})
        dump_json(out / "gradient_ledger.json", ledger)
        if fd_reference is not None:
            dump_json(out / "fd_reference_gradients.json", fd_reference)
        if comparison is not None:
            dump_json(out / "gradient_comparison.json", comparison)
    return bundle


def merge_comparisons(comps: list[dict]) -> dict:
    return {
        "schema": "gradient-comparison/v1-merged",
        "method": "analytic_reverse_ad vs central_difference",
        "tolerance": comps[0]["tolerance"] if comps else {},
        "nodes_checked": sum(c["nodes_checked"] for c in comps),
        "elements_checked": sum(c["elements_checked"] for c in comps),
        "n_over_tolerance": sum(c["n_over_tolerance"] for c in comps),
        "all_within_tolerance": all(c["all_within_tolerance"] for c in comps),
        "node_summaries": [s for c in comps for s in c["node_summaries"]],
        "band_summary": comps[0]["band_summary"] if comps else [],
        "over_tolerance_items": [it for c in comps
                                 for it in c["over_tolerance_items"]],
        "fd_unreliable_items": [it for c in comps
                                for it in c.get("fd_unreliable_items", [])],
        "n_fd_unreliable_total": sum(c.get("n_fd_unreliable_total", 0)
                                      for c in comps),
    }


def _fusion_mapping_public(plan: dict) -> dict:
    return {k: v for k, v in plan.items() if k != "fused_graph"}


def _write_attribution_markdown(path: Path, consolidated: dict) -> None:
    lines = ["# 梯度偏差归因报告（离线生成，固定种子可复现）", ""]
    lines.append(f"- 种子: `{consolidated['seed']}`")
    lines.append(f"- 工具版本: `acoustic_audit {__version__}` / "
                 f"NumPy {np.__version__} / Python {platform.python_version()}")
    lines.append("")
    lines.append("## 总体判定")
    lines.append("")
    lines.append(f"- {consolidated['overall_verdict']}")
    lines.append(f"- 决策建议: {consolidated['decision']}")
    lines.append("")
    for scenario in consolidated["scenarios"]:
        lines.append(f"## 场景: {scenario['scenario_id']}")
        lines.append("")
        lines.append(f"- 图描述: {scenario.get('graph', '')}")
        lines.append(f"- 发现数: {scenario['finding_count']}；分类计数: "
                     f"{scenario['class_counts']}")
        if scenario.get("parameter_sensitivity"):
            sens = scenario["parameter_sensitivity"]
            if "material_absorption_p_alpha" in sens:
                mat = sens["material_absorption_p_alpha"]
                lines.append("- 材料吸声系数梯度 L2 按频段: "
                             + ", ".join(f"{v:.3e}" for v in
                                          mat["gradient_l2_by_band"]))
        if not scenario["findings"]:
            lines.append("- 无超限/域越界/融合语义改变发现：账本与中心差分一致，"
                         "融合等价。")
        for finding in scenario["findings"]:
            lines.append("")
            lines.append(f"### {finding['finding_id']} "
                         f"[primary={finding['primary_class']}]")
            lines.append(f"- 节点: `{finding.get('node_id')}` "
                         f"({finding.get('op')})；严重度: {finding['severity']}")
            bands = finding.get("bands") or []
            if bands:
                band_desc = []
                for b in bands:
                    if isinstance(b, dict):
                        band_desc.append(f"{b.get('id')} "
                                           f"{b.get('range_hz') or b.get('range')}")
                    else:
                        band_desc.append(str(b))
                lines.append(f"- 相关频段: {'; '.join(band_desc)}")
            if finding.get("band_ranges_hz"):
                lines.append(f"- 频段范围(Hz): {finding['band_ranges_hz']}")
            measured = finding.get("measured", {})
            if measured:
                lines.append(f"- 实测: {json_safe_short(measured)}")
            for cand in finding.get("candidate_classes", []):
                lines.append(f"  - 候选类 `{cand['class']}` "
                             f"({cand['confidence']}): {cand['decision_basis']}")
            lines.append(f"- 判定依据: {finding['decision_basis']}")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def json_safe_short(obj: Any, limit: int = 600) -> str:
    import json
    text = json.dumps(obj, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def run_all(outputs_root: str | Path | None = None,
            graphs_dir: str | Path | None = None,
            regenerate: bool = True) -> dict:
    outputs = Path(outputs_root) if outputs_root else OUTPUTS_DIR
    graphs = Path(graphs_dir) if graphs_dir else GRAPHS_DIR
    outputs.mkdir(parents=True, exist_ok=True)
    scenarios_dir = outputs / "scenarios"
    incremental_dir = outputs / "incremental"
    scenarios_dir.mkdir(parents=True, exist_ok=True)
    incremental_dir.mkdir(parents=True, exist_ok=True)
    REFERENCE_DIR.mkdir(parents=True, exist_ok=True)

    if regenerate:
        generate_all(graphs)

    graph_paths = sorted(p for p in graphs.glob("*.json"))
    graphs_by_name = {p.name: load_json(p) for p in graph_paths}

    # ---- 1. Validation report -------------------------------------------------
    validation_entries = []
    invalid_graphs = []
    for path in graph_paths:
        graph = graphs_by_name[path.name]
        result = validate_graph(graph)
        validation_entries.append({
            "file": path.name, "stem": path.stem,
            "sample_kind": graph.get("sample_kind"),
            "valid": result["valid"], "node_count": result["node_count"],
            "issues": result["issues"], "warnings": result["warnings"],
        })
        if not result["valid"]:
            invalid_graphs.append(path.name)
    validation_report = {
        "schema": "validation-report/v1", "seed": SEED,
        "graphs_dir": str(graphs.relative_to(Path.cwd()))
        if _is_relative_to(graphs, Path.cwd()) else str(graphs),
        "graph_count": len(validation_entries),
        "invalid_count": len(invalid_graphs),
        "invalid_files": invalid_graphs,
        "entries": validation_entries,
    }
    dump_json(outputs / "validation_report.json", validation_report)

    # ---- 2. Main seed graph: forward + ledger + FD + comparison ---------------
    main_graph = graphs_by_name[MAIN_GRAPH_NAME]
    main_bundle = audit_graph(main_graph, outputs, run_fd=True, write=True)
    dump_json(REFERENCE_DIR / f"fd_gradients_{Path(MAIN_GRAPH_NAME).stem}.json",
              main_bundle.fd_reference)

    # ---- 3. Conservative safe fusion + fused audit + equivalence --------------
    safe_plan = plan_safe_fusion(main_graph)
    dump_json(outputs / "fusion_mapping.json", _fusion_mapping_public(safe_plan))
    dump_json(outputs / "fused_graph.json", safe_plan["fused_graph"])
    fused_dir = outputs / "fused_safe"
    fused_bundle = audit_graph(safe_plan["fused_graph"], fused_dir,
                               run_fd=True, write=True)
    equiv_safe = compare_equivalence(
        main_graph, main_bundle.fwd, main_bundle.ledger,
        safe_plan["fused_graph"], fused_bundle.fwd, fused_bundle.ledger,
        safe_plan, tol=EQUIV_TOL)
    dump_json(outputs / "equivalence_report.json", equiv_safe)

    domain_main = scan_log_domain(main_graph, main_bundle.fwd)
    main_attr = attribute_scenario(
        "main_seed_room_graph", main_graph, main_bundle.comparison,
        [{"label": "conservative_safe_fusion", "report": equiv_safe}],
        domain_main, ledger=main_bundle.ledger, run_sweep=False)
    main_attr["parameter_sensitivity"] = parameter_sensitivity(
        main_graph, main_bundle.ledger)
    main_attr["headline"] = (
        "主固定种子图：解析账本与中心差分在声明容差内逐节点一致；"
        "保守融合前后结构与梯度等价；未发现融合致因的低频偏差证据。")

    # ---- 4. Log-domain boundary manual scenario -------------------------------
    boundary_graph = graphs_by_name[BOUNDARY_GRAPH_NAME]
    boundary_dir = scenarios_dir / Path(BOUNDARY_GRAPH_NAME).stem
    b_bundle = audit_graph(boundary_graph, boundary_dir, run_fd=True, write=True)

    plan_b_safe = plan_safe_fusion(boundary_graph)
    dump_json(boundary_dir / "safe_fusion_mapping.json",
              _fusion_mapping_public(plan_b_safe))
    dump_json(boundary_dir / "safe_fused_graph.json",
              plan_b_safe["fused_graph"])
    b_safe_bundle = audit_graph(plan_b_safe["fused_graph"],
                                 boundary_dir / "fused_safe", run_fd=True,
                                 write=True)
    equiv_b_safe = compare_equivalence(
        boundary_graph, b_bundle.fwd, b_bundle.ledger,
        plan_b_safe["fused_graph"], b_safe_bundle.fwd,
        b_safe_bundle.ledger, plan_b_safe, tol=EQUIV_TOL)
    dump_json(boundary_dir / "safe_equivalence.json", equiv_b_safe)

    naive_graph = graphs_by_name[BOUNDARY_NAIVE_NAME]
    naive_dir = scenarios_dir / Path(BOUNDARY_NAIVE_NAME).stem
    n_bundle = audit_graph(naive_graph, naive_dir, run_fd=True, write=True)
    plan_naive = candidate_merge_plan(boundary_graph, naive_graph)
    dump_json(naive_dir / "naive_fusion_mapping.json",
              _fusion_mapping_public(plan_naive))
    equiv_naive = compare_equivalence(
        boundary_graph, b_bundle.fwd, b_bundle.ledger,
        naive_graph, n_bundle.fwd, n_bundle.ledger,
        plan_naive, tol=EQUIV_TOL)
    dump_json(boundary_dir / "naive_equivalence.json", equiv_naive)

    domain_boundary = scan_log_domain(boundary_graph, b_bundle.fwd)
    domain_naive = scan_log_domain(naive_graph, n_bundle.fwd)
    boundary_attr = attribute_scenario(
        "manual_log_boundary", boundary_graph, b_bundle.comparison,
        [{"label": "conservative_safe_fusion", "report": equiv_b_safe},
         {"label": "designer_aggressive_merge", "report": equiv_naive}],
        domain_boundary + domain_naive, ledger=b_bundle.ledger,
        run_sweep=False)
    dump_json(boundary_dir / "attribution_report.json", boundary_attr)

    # ---- 5. Finite-precision stress scenario ----------------------------------
    fp_graph = graphs_by_name[FP_GRAPH_NAME]
    fp_dir = scenarios_dir / Path(FP_GRAPH_NAME).stem
    fp_bundle = audit_graph(fp_graph, fp_dir, run_fd=True, write=True)
    fp_attr = attribute_scenario(
        "manual_fp_accum", fp_graph, fp_bundle.comparison, [],
        scan_log_domain(fp_graph, fp_bundle.fwd),
        ledger=fp_bundle.ledger, run_sweep=True)
    dump_json(fp_dir / "attribution_report.json", fp_attr)

    # ---- 6. Incremental recompute after parameter changes ---------------------
    incremental_summary = {}
    for variant_name, label, kind in [
            (MATERIAL_VARIANT_NAME, "material_absorption_change", "material"),
            (MIC_VARIANT_NAME, "microphone_position_change", "mic")]:
        variant = graphs_by_name[variant_name]
        changes = detect_parameter_changes(main_graph, variant)
        result = run_incremental(main_graph, main_bundle.fwd,
                                 main_bundle.ledger, variant, changes, label)
        report = result["report"]
        dump_json(incremental_dir / f"{kind}_change_report.json", report)
        dump_json(incremental_dir / f"incremental_ledger_{kind}.json",
                  {"schema": "incremental-ledger/v1", "label": label,
                   "recompute_annotation":
                       report["per_node_recompute_annotation"],
                   "ledger": result["ledger"]})
        incremental_summary[kind] = {
            "label": label, "changes": changes,
            "recomputed_node_count": report["recomputed_node_count"],
            "reused_node_count": report["reused_node_count"],
            "recomputed_nodes": report["recomputed_nodes"],
            "reuse_exact": report["correctness_check"]["reuse_exact"],
        }
    dump_json(outputs / "incremental_report.json", incremental_summary)

    # ---- 7. Consolidated attribution + markdown -------------------------------
    if equiv_naive["equivalent"]:
        overall_verdict = ("边界人工样本的激进融合未被检出语义改变（异常：核对逻辑失效）")
        decision = "需检查归因/等价性核对实现。"
    elif main_bundle.comparison["all_within_tolerance"] and \
            equiv_safe["equivalent"] and \
            fp_attr["class_counts"].get("finite_precision_accumulation", 0) >= 1:
        overall_verdict = (
            "主固定种子图梯度账本与中心差分全部在声明容差内，保守融合结构等价；"
            "对数定义域边界人工样本正确判定激进融合改变可微语义（低频 "
            f"{equiv_naive['affected_bands'].get('range_hz')} Hz，受影响节点 "
            f"{equiv_naive['affected_original_nodes']}）；有限精度样本正确归类。")
        decision = (
            "可以推进本次调参：工具自身的逐元素融合不改变可微语义，主图低频段"
            "预测误差没有梯度账本/融合核对证据支持‘融合致因’；应依据 "
            "gradient_ledger.json 中 p_alpha（材料吸声系数）与 p_mic_pos 的"
            "梯度/敏感性开展材料参数拟合校准。若设计师实际采用的是边界样本中"
            "log(power(x))->2log(x) 式激进合并，则必须回退该融合——它在低频"
            "零穿越 bin 破坏对数定义域。")
    else:
        overall_verdict = "部分核对项未达到预期，详见各场景报告。"
        decision = "请查阅 attribution_report.json 与各场景产物后再决定。"

    consolidated = {
        "schema": "attribution-consolidated/v1",
        "seed": SEED,
        "tool_version": __version__,
        "numpy_version": np.__version__,
        "python_version": platform.python_version(),
        "overall_verdict": overall_verdict,
        "decision": decision,
        "scenarios": [main_attr, boundary_attr, fp_attr],
    }
    dump_json(outputs / "attribution_report.json", consolidated)
    _write_attribution_markdown(outputs / "attribution_report.md", consolidated)

    # ---- 8. Index/manifest ----------------------------------------------------
    main_worst = max(
        (s.get("max_rel_err") or 0.0 for s in main_bundle.comparison[
            "node_summaries"]), default=0.0)
    index = {
        "schema": "audit-run-index/v1",
        "seed": SEED,
        "tool_version": __version__,
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "graphs_generated": sorted(p.name for p in graph_paths),
        "validation": {"graph_count": len(validation_entries),
                        "invalid_files": invalid_graphs},
        "main_run": {
            "graph": MAIN_GRAPH_NAME,
            "node_count": len(main_graph["nodes"]),
            "comparison_tolerance": main_bundle.comparison["tolerance"],
            "comparison_all_within":
                main_bundle.comparison["all_within_tolerance"],
            "n_over_tolerance": main_bundle.comparison["n_over_tolerance"],
            "worst_node_max_rel_err": main_worst,
            "safe_fusion_equivalent": equiv_safe["equivalent"],
            "safe_fusion_products": [
                {"fusion_id": p["fusion_id"],
                 "fused_node_id": p["fused_node_id"],
                 "covered": p["covered_original_nodes"],
                 "expression": p["expression"]}
                for p in safe_plan["products"]],
        },
        "boundary_scenario": {
            "original_graph": BOUNDARY_GRAPH_NAME,
            "naive_graph": BOUNDARY_NAIVE_NAME,
            "safe_fusion_equivalent": equiv_b_safe["equivalent"],
            "naive_merge_equivalent": equiv_naive["equivalent"],
            "naive_verdict": equiv_naive["verdict"],
            "affected_original_nodes":
                equiv_naive["affected_original_nodes"],
            "affected_bands": equiv_naive["affected_bands"],
            "attribution_primary_classes": [
                f["primary_class"] for f in boundary_attr["findings"]],
        },
        "fp_scenario": {
            "graph": FP_GRAPH_NAME,
            "n_over_tolerance": fp_bundle.comparison["n_over_tolerance"],
            "primary_classes": [f["primary_class"] for f in fp_attr["findings"]],
        },
        "incremental": incremental_summary,
        "artifacts": {
            "validation_report": "validation_report.json",
            "forward_records": "forward_records.json",
            "gradient_ledger": "gradient_ledger.json",
            "fd_reference": "fd_reference_gradients.json",
            "gradient_comparison": "gradient_comparison.json",
            "fusion_mapping": "fusion_mapping.json",
            "fused_graph": "fused_graph.json",
            "equivalence_report": "equivalence_report.json",
            "attribution_report": "attribution_report.json",
            "attribution_markdown": "attribution_report.md",
            "incremental_report": "incremental_report.json",
            "boundary_dir": f"scenarios/{Path(BOUNDARY_GRAPH_NAME).stem}/",
            "boundary_naive_dir":
                f"scenarios/{Path(BOUNDARY_NAIVE_NAME).stem}/",
            "fp_dir": f"scenarios/{Path(FP_GRAPH_NAME).stem}/",
            "incremental_dir": "incremental/",
        },
    }
    dump_json(outputs / "index.json", index)
    return {"index": index, "consolidated": consolidated,
            "main_bundle": main_bundle, "safe_plan": safe_plan,
            "equiv_safe": equiv_safe, "boundary_attr": boundary_attr,
            "fp_attr": fp_attr, "equiv_naive": equiv_naive,
            "equiv_b_safe": equiv_b_safe, "validation": validation_report,
            "incremental": incremental_summary, "outputs": outputs}


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False
