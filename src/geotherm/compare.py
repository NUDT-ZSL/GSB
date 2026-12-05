"""修订后局部增量重算与全量重算的逐帧对照、首个分歧定位与归因。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .common import dump_json, read_csv, resolve, write_csv

CAUSE_NONE = "none"
CAUSE_ORDER = "field_order_change"
CAUSE_THRESHOLD = "threshold_boundary"
CAUSE_NUMERIC = "numeric_or_array_mismatch"

ATTRIBUTION_RULE = (
    "逐帧归因优先级：1) 场序判定结论不同 -> 场序判定变化；"
    "2) 场序相同但去交错方式或阈值比较结果不同 -> 去交错阈值触发的区间边界变化"
    "（通常由增量重算缺少边界邻域上下文导致运动量估计在阈值附近翻转）；"
    "3) 仅能量/数组数值不同 -> 数值或数组不一致；4) 全部相同 -> 一致。"
)


def attribute_records(local: dict[str, Any], full: dict[str, Any],
                      arrays_equal: bool = True) -> str:
    if local.get("decision") != full.get("decision"):
        return CAUSE_ORDER
    if local.get("method") != full.get("method"):
        return CAUSE_THRESHOLD
    if local.get("threshold_compare") != full.get("threshold_compare"):
        return CAUSE_THRESHOLD
    if not arrays_equal:
        return CAUSE_NUMERIC
    for key in ("r_odd_first", "r_even_first", "motion_px", "comb_deint"):
        lv = float(local.get(key, 0.0))
        fv = float(full.get(key, 0.0))
        if not np.isfinite(lv) or not np.isfinite(fv) or abs(lv - fv) > 1e-9 * max(1.0, abs(lv), abs(fv)):
            return CAUSE_NUMERIC
    return CAUSE_NONE


def attribution_selftest() -> dict[str, Any]:
    """归因规则自检：构造场序变化与阈值边界变化两类分歧样例。"""
    cases = [
        {
            "name": "field_order_change",
            "scenario": "增量区间重算后某帧场序判定由 odd_first 变为 even_first",
            "local": {"decision": "odd_first", "method": "field_merge",
                      "threshold_compare": "motion 1.0 <= threshold 2.5",
                      "r_odd_first": 10.0, "r_even_first": 20.0, "motion_px": 1.0,
                      "comb_deint": 5.0},
            "full": {"decision": "even_first", "method": "field_merge",
                     "threshold_compare": "motion 1.0 <= threshold 2.5",
                     "r_odd_first": 20.0, "r_even_first": 10.0, "motion_px": 1.0,
                     "comb_deint": 5.0},
            "expected": CAUSE_ORDER,
        },
        {
            "name": "threshold_boundary",
            "scenario": "区间边界帧缺少邻域上下文，运动量估计 2.40->2.60 越过 2.5 阈值，方式 merge->mc_spatial",
            "local": {"decision": "even_first", "method": "field_merge",
                      "threshold_compare": "motion 2.400000 <= threshold 2.500000",
                      "r_odd_first": 80.0, "r_even_first": 12.0, "motion_px": 2.4,
                      "comb_deint": 30.0},
            "full": {"decision": "even_first", "method": "mc_spatial",
                     "threshold_compare": "motion 2.600000 > threshold 2.500000",
                     "r_odd_first": 80.0, "r_even_first": 12.0, "motion_px": 2.6,
                     "comb_deint": 18.0},
            "expected": CAUSE_THRESHOLD,
        },
        {
            "name": "consistent",
            "scenario": "局部与全量结果完全一致",
            "local": {"decision": "even_first", "method": "field_merge",
                      "threshold_compare": "motion 2.0 <= threshold 2.5",
                      "r_odd_first": 90.0, "r_even_first": 11.0, "motion_px": 2.0,
                      "comb_deint": 12.0},
            "full": {"decision": "even_first", "method": "field_merge",
                     "threshold_compare": "motion 2.0 <= threshold 2.5",
                     "r_odd_first": 90.0, "r_even_first": 11.0, "motion_px": 2.0,
                     "comb_deint": 12.0},
            "expected": CAUSE_NONE,
        },
    ]
    for case in cases:
        got = attribute_records(case["local"], case["full"], arrays_equal=True)
        case["actual"] = got
        case["passed"] = (got == case["expected"])
    return {"schema": "attribution-selftest/v1", "rule": ATTRIBUTION_RULE,
            "all_passed": all(c["passed"] for c in cases), "cases": cases}


def _load_tables(round_dir: Path, cid: str) -> dict[str, dict[int, dict[str, str]]]:
    base = round_dir / cid
    out = {}
    for fname, key in (("field_order_table.csv", "order"),
                       ("method_selection_table.csv", "method"),
                       ("quality_table.csv", "quality")):
        rows = read_csv(base / fname)
        out[key] = {int(r["frame"]): r for r in rows}
    return out


def _load_snapshot(snap_root: Path, cid: str) -> dict[str, np.ndarray]:
    path = snap_root / cid / f"{cid}_snapshot.npz"
    data = np.load(path, allow_pickle=False)
    return {k: data[k] for k in data.files}


def compare_rounds(root: Path | str, cfg: dict[str, Any],
                   local_rel: str | None = None, full_rel: str | None = None) -> dict[str, Any]:
    root = Path(root)
    local_rel = local_rel or cfg["output"]["round2_local_dir"]
    full_rel = full_rel or cfg["output"]["round2_full_dir"]
    local_dir = resolve(root, local_rel)
    full_dir = resolve(root, full_rel)
    snap_local = resolve(root, cfg["output"]["snapshot_round2_local"])
    snap_full = resolve(root, cfg["output"]["snapshot_round2_full"])
    compare_dir = resolve(root, cfg["output"]["compare_dir"])
    compare_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = root / cfg["data"]["manifest"]
    from .common import load_json

    manifest = load_json(manifest_path)
    cmp_rows: list[dict[str, Any]] = []
    first_divergence: dict[str, Any] | None = None
    total_frames = 0
    divergent = 0
    per_clip: list[dict[str, Any]] = []

    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        n = int(meta["n_frames"])
        lt = _load_tables(local_dir, cid)
        ft = _load_tables(full_dir, cid)
        ls = _load_snapshot(snap_local, cid)
        fs = _load_snapshot(snap_full, cid)
        clip_div = 0
        clip_first = None
        for i in range(n):
            total_frames += 1
            lo, fo = lt["order"][i], ft["order"][i]
            lm, fm_ = lt["method"][i], ft["method"][i]
            lq, fq = lt["quality"][i], ft["quality"][i]
            arrays_equal = (
                np.array_equal(ls["recon"][i], fs["recon"][i])
                and np.array_equal(ls["deint"][i], fs["deint"][i])
                and np.array_equal(ls["marker_recon"][i], fs["marker_recon"][i])
                and np.array_equal(ls["decision_code"][i], fs["decision_code"][i])
                and np.array_equal(ls["method_code"][i], fs["method_code"][i])
            )
            local_rec = {
                "decision": lo["decision"], "method": lm["selected_method"],
                "threshold_compare": lm["threshold_compare"],
                "r_odd_first": float(lo["residual_odd_first"]),
                "r_even_first": float(lo["residual_even_first"]),
                "motion_px": float(lm["motion_est_recon_px"]),
                "comb_deint": float(lq["comb_residual_deint"]),
            }
            full_rec = {
                "decision": fo["decision"], "method": fm_["selected_method"],
                "threshold_compare": fm_["threshold_compare"],
                "r_odd_first": float(fo["residual_odd_first"]),
                "r_even_first": float(fo["residual_even_first"]),
                "motion_px": float(fm_["motion_est_recon_px"]),
                "comb_deint": float(fq["comb_residual_deint"]),
            }
            cause = attribute_records(local_rec, full_rec, arrays_equal=arrays_equal)
            match = cause == CAUSE_NONE
            row = {
                "clip_id": cid,
                "frame": i,
                "decision_local": lo["decision"],
                "decision_full": fo["decision"],
                "method_local": lm["selected_method"],
                "method_full": fm_["selected_method"],
                "motion_local": lm["motion_est_recon_px"],
                "motion_full": fm_["motion_est_recon_px"],
                "recon_pixel_exact": int(np.array_equal(ls["recon"][i], fs["recon"][i])),
                "deint_pixel_exact": int(np.array_equal(ls["deint"][i], fs["deint"][i])),
                "marker_pixel_exact": int(np.array_equal(ls["marker_recon"][i], fs["marker_recon"][i])),
                "match": int(match),
                "divergence_cause": cause,
            }
            cmp_rows.append(row)
            if not match:
                divergent += 1
                clip_div += 1
                if clip_first is None:
                    clip_first = {"clip_id": cid, "frame": i, "cause": cause}
                if first_divergence is None:
                    first_divergence = {"clip_id": cid, "frame": i, "cause": cause}
        per_clip.append({"clip_id": cid, "total_frames": n,
                          "divergent_frames": clip_div, "first_divergence": clip_first})

    write_csv(compare_dir / "local_vs_full.csv", cmp_rows)
    report = {
        "schema": "local-vs-full-comparison/v1",
        "local_round": local_rel,
        "full_round": full_rel,
        "rule": ATTRIBUTION_RULE,
        "total_frames": total_frames,
        "matched_frames": total_frames - divergent,
        "divergent_frames": divergent,
        "consistent": divergent == 0,
        "first_divergence_frame": first_divergence["frame"] if first_divergence else None,
        "first_divergence_clip": first_divergence["clip_id"] if first_divergence else None,
        "first_divergence_cause": first_divergence["cause"] if first_divergence else None,
        "per_clip": per_clip,
    }
    dump_json(report, compare_dir / "comparison_report.json")
    md = _render_comparison_md(report)
    (compare_dir / "comparison_report.md").write_text(md, encoding="utf-8")
    return report


def _render_comparison_md(r: dict[str, Any]) -> str:
    lines = ["# 修订后局部重算 vs 全量重算对照报告", ""]
    lines.append(f"- 对照区间：`{r['local_round']}`（局部增量） vs `{r['full_round']}`（全量重算）")
    lines.append(f"- 逐帧比对总数：{r['total_frames']}；一致：{r['matched_frames']}；分歧：{r['divergent_frames']}")
    if r["consistent"]:
        lines.append("- 一致性结论：**逐帧完全一致**，首个分歧帧号：`无（-1）`")
        lines.append("- 分歧归因：未发生场序判定变化，也未发生去交错阈值边界翻转；"
                     "增量重算携带了区间边界邻域，未受影响帧从首轮快照原样恢复。")
    else:
        lines.append(f"- 首个分歧帧：`{r['first_divergence_clip']}#frame{r['first_divergence_frame']}`，"
                     f"归因：`{r['first_divergence_cause']}`")
    lines.append("")
    lines.append("## 分段统计")
    lines.append("| 素材 | 帧数 | 分歧帧 | 段内首个分歧 |")
    lines.append("| --- | --- | --- | --- |")
    for pc in r["per_clip"]:
        fd = pc["first_divergence"]
        fd_txt = "无" if fd is None else f"frame {fd['frame']} ({fd['cause']})"
        lines.append(f"| {pc['clip_id']} | {pc['total_frames']} | {pc['divergent_frames']} | {fd_txt} |")
    lines.append("")
    lines.append("## 归因规则")
    lines.append(r["rule"])
    lines.append("")
    lines.append("逐帧明细见 `outputs/compare/local_vs_full.csv`；归因规则自检见 "
                 "`outputs/compare/attribution_selftest.json`。")
    return "\n".join(lines) + "\n"
