"""流水线编排：生成样本 -> 装载校验 -> 估计 -> 解混 -> 统计 -> 分级 -> 报告。"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .artifacts import materialize_artifacts
from .config import deep_merge
from .errors import LadderError, ReportError
from .estimate import estimate_crosstalk, matrix_element_comparison
from .grading import build_grading
from .metrics import (
    correlation_matrix,
    evaluate_edge_band,
    noise_for_region,
    pair_records,
)
from .report import (
    build_report,
    validate_report,
    write_json,
    write_markdown,
    write_partial_report,
)
from .sample_generator import generate_bundle
from .unmix import apply_unmix, residual_leak_by_region
from .validation import load_bundle


@dataclass
class RunResult:
    cfg: dict
    manifest: dict
    sample: Any
    est: Any
    unmix: Any
    element_rows: list[dict]
    region_stats: dict
    edge: dict
    grading: dict


def resolve_output_dir(cfg: dict) -> str:
    out = cfg.get("output_dir", "outputs/default")
    if os.path.isabs(out):
        return os.path.abspath(out)
    return os.path.abspath(os.path.join(os.getcwd(), out))


def _digest_bytes(arr: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()[:16]


def _canonical_digest(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                         default=_json_default).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return str(value)


def execute_once(cfg: dict, bundle_dir: str) -> RunResult:
    """执行一次完整分析（不写报告），所有随机/计算均由固定种子样本驱动。"""
    sample = load_bundle(bundle_dir, cfg)
    manifest = sample.manifest
    channel_ids = sample.channel_ids
    hp_sigma = float(cfg["statistics"]["highpass_sigma"])

    est = estimate_crosstalk(sample, cfg)
    element_rows = matrix_element_comparison(
        est.matrix, sample.truth["matrix_true"], channel_ids)
    unmix = apply_unmix(sample.scan, sample.dark, est.gains, est.matrix, cfg)

    obs_dc = sample.scan.astype(float) - sample.dark.astype(float)[:, None, None]
    clean_truth = sample.truth["clean"]

    region_stats: dict[str, Any] = {"regions": {}}
    leak_map: dict[str, np.ndarray] = {}
    noise_map: dict[str, list[dict]] = {}
    edge_drop_map: dict[tuple[str, int], float] = {}

    for region in manifest["regions"]:
        rid = region["id"]
        bbox = region["bbox"]
        corr_before = correlation_matrix(obs_dc, bbox)
        corr_after = correlation_matrix(unmix.corrected_float, bbox)
        corr_clean = correlation_matrix(clean_truth, bbox)
        corr_before_hp = correlation_matrix(obs_dc, bbox, hp_sigma)
        corr_after_hp = correlation_matrix(unmix.corrected_float, bbox, hp_sigma)
        corr_clean_hp = correlation_matrix(clean_truth, bbox, hp_sigma)
        pairs = pair_records(corr_before, corr_after, corr_clean, channel_ids)
        pairs_hp = pair_records(corr_before_hp, corr_after_hp, corr_clean_hp,
                                channel_ids)
        noise_rows = noise_for_region(
            obs_dc, unmix.corrected_float, clean_truth, bbox, hp_sigma)
        leak_values = residual_leak_by_region(
            unmix.residual_operator, unmix.corrected_float, bbox, hp_sigma)

        region_stats["regions"][rid] = {
            "kind": region["kind"],
            "bbox": bbox,
            "correlation_pairs": [_round_floats(p) for p in pairs],
            "correlation_pairs_highpass": [_round_floats(p) for p in pairs_hp],
            "correlation_matrix_before": _round_matrix(corr_before),
            "correlation_matrix_after": _round_matrix(corr_after),
            "correlation_matrix_clean": _round_matrix(corr_clean),
            "noise": [_round_floats(n) for n in noise_rows],
        }
        leak_map[rid] = leak_values
        noise_map[rid] = noise_rows

    edge = evaluate_edge_band(manifest, obs_dc, unmix.corrected_float, cfg,
                               clean=clean_truth)
    for row in edge["segments"]:
        edge_drop_map[(row["segment_id"], row["channel_index"])] = \
            row["contrast_drop_ratio"]

    grading = build_grading(manifest, leak_map, noise_map, edge_drop_map, cfg)
    return RunResult(
        cfg=cfg, manifest=manifest, sample=sample, est=est, unmix=unmix,
        element_rows=element_rows, region_stats=region_stats, edge=edge,
        grading=grading,
    )


def _round_floats(obj: Any, digits: int = 6) -> Any:
    if isinstance(obj, float):
        return round(obj, digits) if np.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _round_floats(v, digits) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_round_floats(v, digits) for v in obj]
    return obj


def _round_matrix(mat: np.ndarray, digits: int = 6) -> list[list[float]]:
    return [[None if not np.isfinite(v) else round(float(v), digits)
             for v in row] for row in mat]


def result_fingerprint(result: RunResult) -> str:
    digest = hashlib.sha256()
    digest.update(_digest_bytes(result.est.matrix).encode())
    digest.update(_digest_bytes(result.est.gains).encode())
    digest.update(_digest_bytes(result.unmix.corrected_u16).encode())
    snapshot = {
        "matrix_est": _round_matrix(result.est.matrix, 8),
        "gains": [round(float(g), 8) for g in result.est.gains],
        "region_stats": result.region_stats,
        "edge_segments": result.edge["segments"],
        "grading_entries": result.grading["entries"],
        "trunc": [result.unmix.below_zero, result.unmix.above_max,
                  result.unmix.truncated_per_channel],
    }
    digest.update(_canonical_digest(snapshot).encode())
    return digest.hexdigest()


def compare_runs(run_a: RunResult, run_b: RunResult) -> dict:
    """同一固定种子两次运行的逐项一致性对照。"""
    items = []

    def add_item(name: str, equal: bool, digest_a: str, digest_b: str) -> None:
        items.append({"item": name, "equal": bool(equal),
                      "digest_a": digest_a, "digest_b": digest_b})

    add_item("estimated_matrix_elements",
             np.array_equal(run_a.est.matrix, run_b.est.matrix),
             _digest_bytes(run_a.est.matrix), _digest_bytes(run_b.est.matrix))
    add_item("estimated_gains",
             np.array_equal(run_a.est.gains, run_b.est.gains),
             _digest_bytes(run_a.est.gains), _digest_bytes(run_b.est.gains))
    add_item("corrected_channel_images",
             np.array_equal(run_a.unmix.corrected_u16,
                             run_b.unmix.corrected_u16),
             _digest_bytes(run_a.unmix.corrected_u16),
             _digest_bytes(run_b.unmix.corrected_u16))
    add_item("matrix_element_truth_comparison",
             _canonical_digest(run_a.element_rows)
             == _canonical_digest(run_b.element_rows),
             _canonical_digest(run_a.element_rows),
             _canonical_digest(run_b.element_rows))
    add_item("flat_region_correlation_statistics",
             _canonical_digest(run_a.region_stats)
             == _canonical_digest(run_b.region_stats),
             _canonical_digest(run_a.region_stats),
             _canonical_digest(run_b.region_stats))
    add_item("edge_gradient_contrast_statistics",
             _canonical_digest(run_a.edge["segments"])
             == _canonical_digest(run_b.edge["segments"]),
             _canonical_digest(run_a.edge["segments"]),
             _canonical_digest(run_b.edge["segments"]))
    add_item("grading_list_entries",
             _canonical_digest(run_a.grading["entries"])
             == _canonical_digest(run_b.grading["entries"]),
             _canonical_digest(run_a.grading["entries"]),
             _canonical_digest(run_b.grading["entries"]))
    add_item("truncation_counts",
             run_a.unmix.truncated_total == run_b.unmix.truncated_total
             and run_a.unmix.truncated_per_channel
             == run_b.unmix.truncated_per_channel,
             str(run_a.unmix.truncated_total), str(run_b.unmix.truncated_total))

    identical = all(item["equal"] for item in items)
    return {
        "double_run": True,
        "seed": int(run_a.cfg["seed"]),
        "run_a_digest": result_fingerprint(run_a),
        "run_b_digest": result_fingerprint(run_b),
        "identical": identical,
        "item_by_item": items,
    }


def _apply_fault_injection(report: dict, fault: dict) -> None:
    if not fault:
        return
    if fault.get("report_range_violation"):
        first_rid = next(iter(report["statistics"]["regions"]))
        report["statistics"]["regions"][first_rid]["correlation_pairs"][0][
            "r_after"] = 1.75
    if fault.get("report_missing_field"):
        report.pop("estimation", None)
    if fault.get("report_grade_out_of_range"):
        report["grading"]["entries"][0]["grade"] = "L9"


def run_single(cfg: dict) -> dict:
    """单场景完整运行，返回最终报告字典（同时落盘全部产物）。"""
    out_dir = resolve_output_dir(cfg)
    os.makedirs(out_dir, exist_ok=True)
    bundle_dir = os.path.join(out_dir, "sample")

    manifest = generate_bundle(cfg, bundle_dir)

    run_a = execute_once(cfg, bundle_dir)
    if cfg.get("reproducibility", {}).get("double_run", True):
        run_b = execute_once(cfg, bundle_dir)
        repro = compare_runs(run_a, run_b)
    else:
        repro = {"double_run": False, "seed": int(cfg["seed"]),
                 "run_a_digest": result_fingerprint(run_a),
                 "run_b_digest": None, "identical": True, "item_by_item": []}

    artifact_files = materialize_artifacts(run_a, out_dir)
    report = build_report(
        cfg=cfg, manifest=manifest,
        validation_checks=run_a.sample.validation_checks,
        est=run_a.est, unmix=run_a.unmix,
        element_rows=run_a.element_rows,
        region_stats=run_a.region_stats, edge=run_a.edge,
        grading=run_a.grading, repro=repro,
        artifact_files=artifact_files)
    _apply_fault_injection(report, cfg.get("fault_inject", {}))

    report_path = os.path.join(out_dir, "report.json")
    partial_path = os.path.join(out_dir, "report.partial.json")
    try:
        validate_report(report)
    except ReportError as exc:
        write_partial_report(partial_path, report, exc)
        raise

    write_json(report_path, report)
    write_markdown(os.path.join(out_dir, "report.md"), report)
    return report


def run_ladder(cfg: dict) -> dict:
    """泄漏强度阶梯：同种子同场景、递增泄漏，逐档运行并核对分级单调升级。"""
    base_out = resolve_output_dir(cfg)
    os.makedirs(base_out, exist_ok=True)
    steps_cfg = cfg.get("ladder", [])
    if len(steps_cfg) < 2:
        raise LadderError("ladder 至少需要 2 个泄漏阶梯", field="ladder")

    step_summaries = []
    previous_level = -1
    monotonic = True
    for i, step in enumerate(steps_cfg):
        step_cfg = copy.deepcopy(cfg)
        step_cfg.pop("ladder", None)
        step_cfg["mode"] = "single"
        step_cfg["sample"]["leak_strength"] = float(step["leak_strength"])
        label = str(step.get("label", f"LEVEL_{i+1}"))
        step_dir = os.path.join(base_out, f"level_{i+1:02d}_{label}")
        step_cfg["output_dir"] = step_dir
        step_report = run_single(step_cfg)
        grading = step_report["grading"]
        max_level = int(grading["max_grade_level"])
        summary = {
            "index": i,
            "label": label,
            "leak_strength": float(step["leak_strength"]),
            "output_dir": os.path.relpath(step_dir, base_out),
            "max_grade": grading["max_grade"],
            "max_grade_level": max_level,
            "grade_counts": grading["grade_counts"],
            "flagged_entries": grading["total_flagged_entries"],
            "max_residual_leak": _max_entry_metric(grading, "residual_leak"),
            "max_noise_amplification": _max_entry_metric(
                grading, "noise_amplification"),
            "edge_flagged": step_report["edge"]["flagged"],
            "max_edge_drop": step_report["edge"]["max_contrast_drop"],
            "condition_number": step_report["estimation"]["condition_number_raw"],
            "matrix_max_abs_error":
                step_report["estimation"]["matrix_element_error"]["max_abs"],
            "reproducibility_identical":
                step_report["reproducibility"]["identical"],
            "report": os.path.join(os.path.relpath(step_dir, base_out),
                                   "report.json"),
        }
        step_summaries.append(summary)
        if max_level <= previous_level:
            monotonic = False
        previous_level = max_level

    strictly_rising = all(
        step_summaries[i + 1]["max_grade_level"]
        > step_summaries[i]["max_grade_level"]
        for i in range(len(step_summaries) - 1))
    ladder_report = {
        "schema_version": "tunnel-unmix-ladder/v1",
        "seed": int(cfg["seed"]),
        "mode": "ladder",
        "thresholds": cfg["grading"],
        "regularization_strength":
            float(cfg["unmix"]["regularization_strength"]),
        "steps": step_summaries,
        "monotonic_non_decreasing": monotonic,
        "strictly_rising_grades": strictly_rising,
        "conclusion": (
            "泄漏阶梯分级随泄漏强度严格升高，满足验收"
            if strictly_rising else
            "泄漏阶梯分级未随泄漏严格升高，需检查阈值/解混参数"),
    }
    write_json(os.path.join(base_out, "ladder_report.json"), ladder_report)
    _write_ladder_markdown(os.path.join(base_out, "ladder_report.md"),
                            ladder_report)
    if not strictly_rising:
        raise LadderError(
            "泄漏强度阶梯的最高分级未严格递增: "
            + " -> ".join(f"{s['label']}={s['max_grade']}"
                          for s in step_summaries),
            field="ladder")
    return ladder_report


def _max_entry_metric(grading: dict, key: str) -> float | None:
    values = [e.get(key) for e in grading["entries"]
              if e.get(key) is not None]
    return round(max(values), 6) if values else None


def _write_ladder_markdown(path: str, report: dict) -> None:
    lines = [
        "# 泄漏强度阶梯分级对照报告", "",
        f"- 固定种子: `{report['seed']}`；"
        f"正则强度: {report['regularization_strength']}",
        f"- 结论: **{report['conclusion']}**", "",
        "| 阶梯 | 泄漏强度 | 最高级别 | 清单条目数 | 最大残余泄漏 | "
        "最大噪声放大 | 边缘标记 | 条件数 | 矩阵最大元素误差 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report["steps"]:
        lines.append(
            f"| {s['label']} | {s['leak_strength']} | {s['max_grade']} "
            f"(level={s['max_grade_level']}) | {s['flagged_entries']} "
            f"| {s['max_residual_leak']} | {s['max_noise_amplification']} "
            f"| {'是' if s['edge_flagged'] else '否'} "
            f"| {s['condition_number']:.3f} "
            f"| {s['matrix_max_abs_error']:.6f} |")
    lines += ["", "各阶梯完整报告见对应 `level_*` 目录的 `report.json`。", ""]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def run_cli(cfg: dict) -> int:
    mode = cfg.get("mode", "single")
    if mode == "ladder":
        report = run_ladder(cfg)
        print(f"[OK] 泄漏阶梯完成: {report['conclusion']}")
        print(f"[OK] 阶梯报告: {os.path.join(resolve_output_dir(cfg), 'ladder_report.json')}")
        for step in report["steps"]:
            print(f"  - {step['label']}: leak={step['leak_strength']} "
                  f"max_grade={step['max_grade']} "
                  f"entries={step['flagged_entries']}")
        return 0
    report = run_single(cfg)
    out_dir = resolve_output_dir(cfg)
    print(f"[OK] 解混核验完成 (seed={report['seed']}, "
          f"channels={report['sample']['channel_count']})")
    print(f"[OK] 矩阵最大元素误差: "
          f"{report['estimation']['matrix_element_error']['max_abs']:.6f}")
    print(f"[OK] 条件数(实测): {report['estimation']['condition_number_raw']:.3f} "
          f"(上限 {report['config']['condition_limit']})")
    print(f"[OK] 正则强度: {report['unmix']['regularization_strength']}, "
          f"截断像素: {report['unmix']['truncated_pixels']['total']}")
    print(f"[OK] 边缘对比度下降最大值: "
          f"{report['edge']['max_contrast_drop']:.4f} "
          f"(限度 {report['edge']['contrast_drop_limit']}, "
          f"标记={report['edge']['flagged']})")
    print(f"[OK] 分级清单: {report['grading']['grade_counts']} "
          f"最高级别 {report['grading']['max_grade']}")
    print(f"[OK] 双跑逐项一致: {report['reproducibility']['identical']}")
    print(f"[OK] 报告: {os.path.join(out_dir, 'report.json')}")
    print(f"[OK] 可读报告: {os.path.join(out_dir, 'report.md')}")
    print(f"[OK] 校正图像目录: {os.path.join(out_dir, 'images')}")
    return 0
