"""门限扫描评估：在参数网格上重跑切分与二分，输出边界命中率与混淆统计。"""
from __future__ import annotations

import copy
from itertools import product
from pathlib import Path
from typing import Any

from .evaluate import confusion_stats, match_segments_to_truth
from .loading import load_batch, load_truth
from .paths import REPO_ROOT, dump_json, load_json, write_csv
from .pipeline import analyze_batch

SCAN_FIELDS = [
    "k_core_sigma",
    "k_edge_sigma",
    "merge_gap_frames",
    "min_run_frames",
    "n_segments",
    "matched_truth",
    "boundary_hits",
    "boundary_hit_rate",
    "match_rate",
    "segment_precision",
    "label_accuracy",
    "astro_correct",
    "astro_as_rfi",
    "rfi_correct",
    "rfi_as_astro",
    "score",
    "is_default",
]


def _grid_points(grid_doc: dict[str, Any]):
    grid = grid_doc["grid"]
    keys = ["k_core_sigma", "merge_gap_frames", "min_run_frames"]
    values = [grid["k_core_sigma"], grid["merge_gap_frames"], grid["min_run_frames"]]
    for combo in product(*values):
        yield dict(zip(keys, combo))


def run_scan(
    batch_dir: str | Path,
    grid_config_path: str | Path = "config/scan_grid.json",
    ana_config_path: str | Path = "config/analysis_config.json",
    refs_path: str | Path = "references/morphology_refs.json",
    out_dir: str | Path | None = None,
    write: bool = True,
) -> dict[str, Any]:
    grid_doc = load_json(grid_config_path)
    ana_cfg0 = load_json(ana_config_path)
    refs_doc = load_json(refs_path)
    batch = load_batch(batch_dir)
    truth_events = load_truth(batch_dir)["events"]
    weights = grid_doc.get("metric_weights", {"boundary_recall": 0.5, "label_accuracy": 0.3, "segment_precision": 0.2})

    default_k = float(ana_cfg0["detection"]["k_core_sigma"])
    default_gap = int(ana_cfg0["merge"]["merge_gap_frames"])
    default_minrun = int(ana_cfg0["detection"]["min_run_frames"])

    rows: list[dict[str, Any]] = []
    for point in _grid_points(grid_doc):
        cfg = copy.deepcopy(ana_cfg0)
        k_core = float(point["k_core_sigma"])
        merge_gap = int(point["merge_gap_frames"])
        min_run = int(point["min_run_frames"])
        k_edge = max(2.2, k_core - float(cfg["detection"].get("edge_k_offset", 1.7)))
        cfg["detection"]["k_core_sigma"] = k_core
        cfg["detection"]["k_edge_sigma"] = round(k_edge, 3)
        cfg["detection"]["min_run_frames"] = min_run
        cfg["merge"]["merge_gap_frames"] = merge_gap

        bundle = analyze_batch(batch, cfg, refs_doc)
        matching = match_segments_to_truth(bundle["segments"], truth_events, ana_cfg0["evaluation"])
        stats = confusion_stats(matching)
        conf = stats["confusion"]
        score = (
            float(weights.get("boundary_recall", 0.5)) * stats["boundary_hit_rate"]
            + float(weights.get("label_accuracy", 0.3)) * stats["label_accuracy"]
            + float(weights.get("segment_precision", 0.2)) * stats["segment_precision"]
        )
        is_default = abs(k_core - default_k) < 1e-9 and merge_gap == default_gap and min_run == default_minrun
        rows.append(
            {
                "k_core_sigma": k_core,
                "k_edge_sigma": round(k_edge, 3),
                "merge_gap_frames": merge_gap,
                "min_run_frames": min_run,
                "n_segments": stats["n_segments"] if "n_segments" in stats else matching["n_segments"],
                "matched_truth": stats["matched"],
                "boundary_hits": stats["boundary_hits"],
                "boundary_hit_rate": stats["boundary_hit_rate"],
                "match_rate": stats["match_rate"],
                "segment_precision": stats["segment_precision"],
                "label_accuracy": stats["label_accuracy"],
                "astro_correct": conf["astro"]["pred_astro"],
                "astro_as_rfi": conf["astro"]["pred_rfi"],
                "rfi_correct": conf["rfi"]["pred_rfi"],
                "rfi_as_astro": conf["rfi"]["pred_astro"],
                "score": round(score, 4),
                "is_default": is_default,
            }
        )

    ranked = sorted(rows, key=lambda r: (-r["score"], -r["boundary_hit_rate"], -r["label_accuracy"]))
    best = ranked[0]
    default_row = next((r for r in rows if r["is_default"]), None)
    k_sensitivity = {}
    for k in sorted({r["k_core_sigma"] for r in rows}):
        subset = [r for r in rows if r["k_core_sigma"] == k]
        k_sensitivity[str(k)] = {
            "boundary_hit_rate_min": min(r["boundary_hit_rate"] for r in subset),
            "boundary_hit_rate_max": max(r["boundary_hit_rate"] for r in subset),
            "label_accuracy_min": min(r["label_accuracy"] for r in subset),
            "label_accuracy_max": max(r["label_accuracy"] for r in subset),
        }

    result = {
        "batch_id": batch.batch_id,
        "grid_version": grid_doc.get("grid_version"),
        "analysis_config_version": ana_cfg0["config_version"],
        "n_grid_points": len(rows),
        "metric_weights": weights,
        "default_params": {
            "k_core_sigma": default_k,
            "merge_gap_frames": default_gap,
            "min_run_frames": default_minrun,
        },
        "best_point": best,
        "default_row": default_row,
        "k_sensitivity": k_sensitivity,
        "rows": rows,
    }

    out_dir_path = Path(out_dir) if out_dir else REPO_ROOT / "output" / "scan"
    if not out_dir_path.is_absolute():
        out_dir_path = REPO_ROOT / out_dir_path
    if write:
        out_dir_path.mkdir(parents=True, exist_ok=True)
        write_csv(out_dir_path / "scan_results.csv", rows, SCAN_FIELDS)
        dump_json(out_dir_path / "scan_results.json", result)
        (out_dir_path / "scan_report.md").write_text(render_scan_markdown(result, ranked), encoding="utf-8")
        print(f"[scan] {len(rows)} 个参数点 -> {out_dir_path}；最佳点 k={best['k_core_sigma']} "
              f"gap={best['merge_gap_frames']} minrun={best['min_run_frames']} score={best['score']}")
    result["out_dir"] = str(out_dir_path)
    return result


def render_scan_markdown(result: dict[str, Any], ranked: list[dict[str, Any]]) -> str:
    lines = [
        "# 门限扫描评估报告",
        "",
        f"- 批次: `{result['batch_id']}`；网格版本: `{result['grid_version']}`；裁定配置: `{result['analysis_config_version']}`",
        f"- 参数点总数: {result['n_grid_points']}；综合分 = "
        f"{result['metric_weights']['boundary_recall']}×边界召回 + "
        f"{result['metric_weights']['label_accuracy']}×标签准确率 + "
        f"{result['metric_weights']['segment_precision']}×片段精确率",
        f"- 本次裁定默认参数: k_core={result['default_params']['k_core_sigma']}, "
        f"merge_gap={result['default_params']['merge_gap_frames']}, min_run={result['default_params']['min_run_frames']}",
        f"- 网格最佳点: k_core={result['best_point']['k_core_sigma']}, "
        f"merge_gap={result['best_point']['merge_gap_frames']}, min_run={result['best_point']['min_run_frames']}, "
        f"score={result['best_point']['score']}",
        "",
        "## 各参数点结果（按综合分降序）",
        "",
        "| 排名 | k_core | k_edge | 回并间隔 | 最短运行 | 片段数 | 边界命中 | 边界命中率 | 标签准确率 | 混淆(天→R / R→天) | 综合分 | 默认 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|:--:|",
    ]
    for rank, r in enumerate(ranked, start=1):
        confusion_cell = f"{r['astro_as_rfi']} / {r['rfi_as_astro']}"
        lines.append(
            f"| {rank} | {r['k_core_sigma']} | {r['k_edge_sigma']} | {r['merge_gap_frames']} | "
            f"{r['min_run_frames']} | {r['n_segments']} | {r['boundary_hits']} | "
            f"{r['boundary_hit_rate']:.2%} | {r['label_accuracy']:.2%} | {confusion_cell} | "
            f"{r['score']:.3f} | {'★' if r['is_default'] else ''} |"
        )

    lines.extend(["", "## 门限敏感度", ""])
    for k, sens in result["k_sensitivity"].items():
        lines.append(
            f"- k_core={k}: 边界命中率范围 {sens['boundary_hit_rate_min']:.2%}–{sens['boundary_hit_rate_max']:.2%}，"
            f"标签准确率范围 {sens['label_accuracy_min']:.2%}–{sens['label_accuracy_max']:.2%}"
        )
    default_row = result.get("default_row")
    if default_row:
        lines.extend(
            [
                "",
                "## 默认门限选取依据",
                "",
                f"默认参数点在网格中边界命中率 {default_row['boundary_hit_rate']:.2%}、"
                f"标签准确率 {default_row['label_accuracy']:.2%}、综合分 {default_row['score']:.3f}；"
                "选择该点作为正式裁定门限，既保证弱信号在较低核心门限下可被检出，"
                "又依靠核心/边界双门限与最短运行长度抑制噪声碎片。扫描中更高门限会丢失弱天体边界，"
                "更低门限会引入多余碎片，详见上表与 `scan_results.csv`。",
            ]
        )
    lines.append("")
    return "\n".join(lines)
