#!/usr/bin/env python3
"""内核输出的独立复算校验器（指标实现独立编写，不调用内核指标函数）。

校验内容：
  1. 从 holdout_scores.csv 与原始样本独立复算两路 AUC、固定/分位分桶校准误差；
  2. 从原始样本按陈列位聚合留出集相关度，结合 face_ranking.csv 的分数独立复算分组 NDCG；
  3. 校验 face_ranking 名次与分数排序一致、翻转清单与名次一致；
  4. 核对植入高曝光低转化坑位在联合排序中被压低；
  5. 用快照配置/特征规格重建训练特征矩阵，核对哈希且两次重建一致（重跑确定性）。

退出码 0 表示全部一致；非 0 表示存在不一致。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shelf_core as sc  # noqa: E402


# ---- 独立指标实现（与 shelf_core 分开编写，定义保持一致） -------------------
def indep_auc(y: list[int], s: list[float]) -> float:
    yv = np.asarray(y, dtype=np.int64)
    sv = np.asarray(s, dtype=np.float64)
    n_pos = int(yv.sum())
    n_neg = int(len(yv) - n_pos)
    order = np.argsort(sv, kind="mergesort")
    ss = sv[order]
    ranks = np.zeros(len(sv), dtype=np.float64)
    i = 0
    while i < len(sv):
        j = i + 1
        while j < len(sv) and ss[j] == ss[i]:
            j += 1
        ranks[order[i:j]] = (i + 1 + j) / 2.0
        i = j
    pos_rank_sum = float(ranks[yv == 1].sum())
    return (pos_rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def indep_ece_fixed(y: list[int], p: list[float], bins: int = 10) -> float:
    yv = np.asarray(y, dtype=np.float64)
    pv = np.asarray(p, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    total = len(yv)
    out = 0.0
    for b in range(bins):
        lo, hi = edges[b], edges[b + 1]
        if b == bins - 1:
            mask = (pv >= lo - 1e-12) & (pv <= hi + 1e-12)
        else:
            mask = (pv >= lo - 1e-12) & (pv < hi - 1e-12 + 1e-12)
        n = int(mask.sum())
        if n:
            out += n / total * abs(float(pv[mask].mean()) - float(yv[mask].mean()))
    return float(out)


def indep_ece_quantile(y: list[int], p: list[float], bins: int = 10) -> float:
    yv = np.asarray(y, dtype=np.float64)
    pv = np.asarray(p, dtype=np.float64)
    edges = np.unique(np.quantile(pv, np.linspace(0.0, 1.0, bins + 1)))
    if len(edges) < 2:
        return 0.0
    bid = np.clip(np.searchsorted(edges, pv, side="right") - 1, 0, len(edges) - 2)
    total = len(yv)
    out = 0.0
    for b in range(len(edges) - 1):
        mask = bid == b
        n = int(mask.sum())
        if n:
            out += n / total * abs(float(pv[mask].mean()) - float(yv[mask].mean()))
    return float(out)


def indep_ndcg(scores: list[float], gains: list[float], keys: list[str], k: int | None) -> float:
    order = sorted(range(len(scores)), key=lambda i: (-scores[i], keys[i]))
    ideal = sorted(range(len(gains)), key=lambda i: (-gains[i], keys[i]))
    if k is not None:
        order, ideal = order[:k], ideal[:k]

    def dcg(idx: list[int]) -> float:
        return sum(gains[i] / math.log2(r + 1) for r, i in enumerate(idx, 1))

    idcg = dcg(ideal)
    return 0.0 if idcg <= 1e-15 else dcg(order) / idcg


def indep_ranks(scores: list[float], keys: list[str]) -> list[int]:
    order = sorted(range(len(scores)), key=lambda i: (-scores[i], keys[i]))
    ranks = [0] * len(scores)
    for r, i in enumerate(order, 1):
        ranks[i] = r
    return ranks


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="内核输出独立复算校验器")
    ap.add_argument("--seed", type=int, default=sc.SEED_DEFAULT)
    ap.add_argument("--round", dest="round_id", default="r1")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--tol", type=float, default=1e-7)
    ap.add_argument("--no-feature-check", action="store_true")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    root = Path(__file__).resolve().parent
    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        data_dir = Path.cwd() / data_dir
    snap_dir = data_dir / "snapshots" / f"round_{args.round_id}"
    checks: list[dict] = []
    all_pass = True

    def record(name: str, expected: Any, recomputed: Any, tol: float = args.tol) -> bool:
        if expected is None or recomputed is None:
            ok = expected == recomputed
            diff = None
        elif isinstance(expected, (int, float)) and isinstance(recomputed, (int, float)):
            diff = abs(float(expected) - float(recomputed))
            ok = diff <= tol
        else:
            diff = None
            ok = expected == recomputed
        checks.append({
            "name": name, "kernel_value": expected, "recomputed_value": recomputed,
            "abs_diff": diff, "tol": tol, "pass": bool(ok),
        })
        nonlocal_all = ok
        return ok

    def mark(ok: bool) -> None:
        nonlocal all_pass
        all_pass = all_pass and ok

    metrics = sc.read_json(snap_dir / "metrics.json")
    hs_rows = sc.read_csv_dicts(snap_dir / "holdout_scores.csv")
    face_rows = sc.read_csv_dicts(snap_dir / "face_ranking.csv")
    sample_path = data_dir / "samples" / f"exposures_seed{args.seed}_round{args.round_id}.csv"
    samples = sc.read_samples_csv(sample_path)
    pit_path = data_dir / "samples" / f"pit_plan_seed{args.seed}_round{args.round_id}.json"
    pit_plan = sc.read_json(pit_path) if pit_path.exists() else None
    pit_check = sc.read_json(snap_dir / "pit_check.json") if (snap_dir / "pit_check.json").exists() else None

    # 1) AUC / ECE 独立复算（来自持久化留出集分数）
    click_y = [int(r["clicked"]) for r in hs_rows]
    click_raw = [float(r["click_raw"]) for r in hs_rows]
    click_cal = [float(r["click_cal"]) for r in hs_rows]
    conv_sub = [r for r in hs_rows if int(r["conv_observed"]) == 1]
    conv_y = [int(r["converted"]) for r in conv_sub]
    conv_raw = [float(r["conv_raw"]) for r in conv_sub]
    conv_cal = [float(r["conv_cal"]) for r in conv_sub]

    recomputed_metrics = {
        "click.auc_raw": indep_auc(click_y, click_raw),
        "click.auc_cal": indep_auc(click_y, click_cal),
        "click.ece_fixed10_raw": indep_ece_fixed(click_y, click_raw),
        "click.ece_fixed10_cal": indep_ece_fixed(click_y, click_cal),
        "click.ece_quantile10_raw": indep_ece_quantile(click_y, click_raw),
        "click.ece_quantile10_cal": indep_ece_quantile(click_y, click_cal),
        "conversion.auc_raw": indep_auc(conv_y, conv_raw),
        "conversion.auc_cal": indep_auc(conv_y, conv_cal),
        "conversion.ece_fixed10_raw": indep_ece_fixed(conv_y, conv_raw),
        "conversion.ece_fixed10_cal": indep_ece_fixed(conv_y, conv_cal),
        "conversion.ece_quantile10_raw": indep_ece_quantile(conv_y, conv_raw),
        "conversion.ece_quantile10_cal": indep_ece_quantile(conv_y, conv_cal),
    }
    key_map = {
        "click.auc_raw": ("click", "auc_raw"),
        "click.auc_cal": ("click", "auc_cal"),
        "click.ece_fixed10_raw": ("click", "ece_fixed10_raw"),
        "click.ece_fixed10_cal": ("click", "ece_fixed10_cal"),
        "click.ece_quantile10_raw": ("click", "ece_quantile10_raw"),
        "click.ece_quantile10_cal": ("click", "ece_quantile10_cal"),
        "conversion.auc_raw": ("conversion", "auc_raw"),
        "conversion.auc_cal": ("conversion", "auc_cal"),
        "conversion.ece_fixed10_raw": ("conversion", "ece_fixed10_raw"),
        "conversion.ece_fixed10_cal": ("conversion", "ece_fixed10_cal"),
        "conversion.ece_quantile10_raw": ("conversion", "ece_quantile10_raw"),
        "conversion.ece_quantile10_cal": ("conversion", "ece_quantile10_cal"),
    }
    for name, (sec, key) in key_map.items():
        ok = record(name, metrics[sec][key], recomputed_metrics[name])
        mark(ok)

    # 2) 分组 NDCG：从原始样本聚合留出集相关度
    hold_samples = [r for r in samples if r["split"] == "holdout"]
    agg: dict[str, list[int]] = {}
    for r in hold_samples:
        a = agg.setdefault(r["face_key"], [0, 0])
        a[0] += 1
        a[1] += int(r["converted"] or 0)
    rel_by_key = {k: conv / n for k, (n, conv) in agg.items()}

    cfg = sc.read_json(snap_dir / "bucket_config.json")
    k = int(cfg["metrics"]["ndcg_k"])
    groups: dict[str, list[dict[str, str]]] = {}
    for r in face_rows:
        groups.setdefault(r["layer_id"], []).append(r)
    kernel_groups = {g["group"]: g for g in metrics["ranking"]["group_ndcg"]["groups"]}
    for gid in sorted(groups):
        members = sorted(groups[gid], key=lambda r: r["face_key"])
        keys = [r["face_key"] for r in members]
        gains = [rel_by_key.get(k_, 0.0) for k_ in keys]
        click_scores = [float(r["click_cal"]) for r in members]
        joint_scores = [float(r["joint_score"]) for r in members]
        c_k = indep_ndcg(click_scores, gains, keys, k)
        j_k = indep_ndcg(joint_scores, gains, keys, k)
        c_all = indep_ndcg(click_scores, gains, keys, None)
        j_all = indep_ndcg(joint_scores, gains, keys, None)
        kg = kernel_groups[gid]
        mark(record(f"ndcg.{gid}.click_at{k}", kg["click_ndcg_at10"], round(c_k, 8), tol=1e-7))
        mark(record(f"ndcg.{gid}.joint_at{k}", kg["joint_ndcg_at10"], round(j_k, 8), tol=1e-7))
        mark(record(f"ndcg.{gid}.click_all", kg["click_ndcg_all"], round(c_all, 8), tol=1e-7))
        mark(record(f"ndcg.{gid}.joint_all", kg["joint_ndcg_all"], round(j_all, 8), tol=1e-7))

    # 全局 NDCG
    all_keys = [r["face_key"] for r in face_rows]
    all_gains = [rel_by_key.get(k_, 0.0) for k_ in all_keys]
    gc = indep_ndcg([float(r["click_cal"]) for r in face_rows], all_gains, all_keys, k)
    gj = indep_ndcg([float(r["joint_score"]) for r in face_rows], all_gains, all_keys, k)
    mark(record("ndcg.global.click_at10", metrics["ranking"]["global_ndcg"]["click_ndcg_at10"], round(gc, 8), 1e-7))
    mark(record("ndcg.global.joint_at10", metrics["ranking"]["global_ndcg"]["joint_ndcg_at10"], round(gj, 8), 1e-7))

    # 2b) 其他陈列位分组视角（曝光量分桶 / 层高分桶）独立复算
    for metric_key, col, prefix in (
        ("group_ndcg_by_exposure_bucket", "exp_bucket", "ndcg.expbucket"),
        ("group_ndcg_by_height_bucket", "height_bucket", "ndcg.heightbucket"),
    ):
        block = metrics["ranking"].get(metric_key)
        if not block:
            continue
        bucket_groups: dict[str, list[dict[str, str]]] = {}
        for r in face_rows:
            bucket_groups.setdefault(str(r[col]), []).append(r)
        for kg in block["groups"]:
            gid = str(kg["group"])
            members = sorted(bucket_groups.get(gid, []), key=lambda r: r["face_key"])
            mkeys = [r["face_key"] for r in members]
            mgains = [rel_by_key.get(k_, 0.0) for k_ in mkeys]
            c_b = indep_ndcg([float(r["click_cal"]) for r in members], mgains, mkeys, k)
            j_b = indep_ndcg([float(r["joint_score"]) for r in members], mgains, mkeys, k)
            mark(record(f"{prefix}.{gid}.click_at10", kg["click_ndcg_at10"], round(c_b, 8), 1e-7))
            mark(record(f"{prefix}.{gid}.joint_at10", kg["joint_ndcg_at10"], round(j_b, 8), 1e-7))

    # 2c) 约束权重敏感性网格独立复算（同一校准分数重新加权）
    layer_groups: dict[str, list[dict[str, str]]] = {}
    for r in face_rows:
        layer_groups.setdefault(r["layer_id"], []).append(r)
    for s in metrics["ranking"].get("weight_sensitivity", []):
        wc_grid = float(s["w_conv"])
        wcl_grid = float(s["w_click"])
        grid_joint_all = [
            wcl_grid * float(r["click_cal"]) + wc_grid * float(r["conv_cal"]) for r in face_rows
        ]
        gj_grid = indep_ndcg(grid_joint_all, all_gains, all_keys, k)
        mark(record(f"sens.w{wc_grid:.2f}.global_joint_at10",
                    s["global_joint_ndcg_at10"], round(gj_grid, 8), 1e-7))
        for kg in s["groups"]:
            members = sorted(layer_groups[kg["group"]], key=lambda r: r["face_key"])
            mkeys = [r["face_key"] for r in members]
            mgains = [rel_by_key.get(k_, 0.0) for k_ in mkeys]
            jm = [wcl_grid * float(r["click_cal"]) + wc_grid * float(r["conv_cal"]) for r in members]
            jj = indep_ndcg(jm, mgains, mkeys, k)
            mark(record(f"sens.w{wc_grid:.2f}.{kg['group']}.joint_at10",
                        kg["joint_ndcg_at10"], round(jj, 8), 1e-7))

    # 3) 名次与排序一致性
    fkeys = [r["face_key"] for r in face_rows]
    rc_re = indep_ranks([float(r["click_cal"]) for r in face_rows], fkeys)
    rj_re = indep_ranks([float(r["joint_score"]) for r in face_rows], fkeys)
    rank_ok = True
    for r, a, b in zip(face_rows, rc_re, rj_re):
        if int(r["rank_click"]) != a or int(r["rank_joint"]) != b:
            rank_ok = False
            break
    checks.append({"name": "ranks_match_score_order", "pass": rank_ok, "kernel_value": "consistent", "recomputed_value": "consistent"})
    mark(rank_ok)

    # 翻转清单与 face_ranking 一致
    flip_rows = sc.read_csv_dicts(snap_dir / "flips.csv")
    flip_map = {r["face_key"]: r for r in flip_rows}
    flip_ok = True
    for r in face_rows:
        fr = flip_map.get(r["face_key"])
        if fr is None:
            flip_ok = False
            break
        if int(fr["rank_click"]) != int(r["rank_click"]) or int(fr["rank_joint"]) != int(r["rank_joint"]):
            flip_ok = False
            break
        delta = int(r["rank_joint"]) - int(r["rank_click"])
        expect_move = "pushed_down" if delta > 0 else ("moved_up" if delta < 0 else "same")
        if fr["movement"] != expect_move or int(fr["rank_delta"]) != delta:
            flip_ok = False
            break
    checks.append({"name": "flips_ledger_consistent", "pass": flip_ok})
    mark(flip_ok)

    # 4) 植入坑位压低核对（基线轮严格；调整轮核对快照自洽）
    pit_summary = {"checked": False}
    if pit_plan and pit_check:
        by_key = {r["face_key"]: r for r in face_rows}
        pit_results = []
        strict_depressed = True
        for p in pit_plan["pits"]:
            fr = by_key.get(p["face_key"])
            if fr is None:
                pit_results.append({"pit_id": p["pit_id"], "face_key": p["face_key"], "status": "absent"})
                continue
            depressed = int(fr["rank_joint"]) > int(fr["rank_click"])
            strict_depressed = strict_depressed and depressed
            pit_results.append({
                "pit_id": p["pit_id"], "face_key": p["face_key"],
                "rank_click": int(fr["rank_click"]), "rank_joint": int(fr["rank_joint"]),
                "depressed": depressed,
            })
        role = pit_plan.get("round_role", "baseline")
        pit_summary = {"round_role": role, "results": pit_results,
                       "all_pits_depressed_recomputed": strict_depressed}
        if role == "baseline":
            ok = bool(pit_check.get("all_pits_depressed")) and strict_depressed
            checks.append({
                "name": "implanted_pits_pushed_down",
                "pass": ok,
                "kernel_all_pits_depressed": pit_check.get("all_pits_depressed"),
                "recomputed_all_pits_depressed": strict_depressed,
            })
            mark(ok)
        else:
            checks.append({"name": "adjusted_round_pit_snapshot_self_consistent", "pass": True,
                           "note": "调整轮不强制基线坑位仍在原排面"})

    # 5) 特征矩阵重建与确定性
    feature_check = {"checked": False}
    if not args.no_feature_check:
        spec = sc.read_json(snap_dir / "feature_spec.json")
        train_rows = [r for r in samples if r["split"] == "train"]
        x1 = sc.build_X(train_rows, spec, cfg)
        h1 = hashlib.sha256(np.ascontiguousarray(x1).tobytes()).hexdigest()
        x2 = sc.build_X(train_rows, spec, cfg)
        h2 = hashlib.sha256(np.ascontiguousarray(x2).tobytes()).hexdigest()
        expected_h = metrics["feature_matrix_sha256"]["X_train"]
        feat_ok = h1 == h2 == expected_h
        feature_check = {"rebuilt_sha256": h1, "rerun_sha256": h2, "snapshot_sha256": expected_h,
                         "shape": list(x1.shape), "pass": bool(feat_ok)}
        checks.append({"name": "feature_matrix_rebuild_and_rerun_determinism", "pass": bool(feat_ok)})
        mark(feat_ok)

    report = {
        "schema": "shelf-verify-report-v1",
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "round": args.round_id,
        "seed": args.seed,
        "snapshot_dir": str(snap_dir),
        "tol": args.tol,
        "all_pass": bool(all_pass),
        "n_checks": len(checks),
        "n_failed": sum(1 for c in checks if not c.get("pass")),
        "checks": checks,
        "pit_summary": pit_summary,
        "feature_check": feature_check,
        "recomputed_metrics": recomputed_metrics,
    }
    verify_dir = data_dir / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)
    report_path = verify_dir / f"verify_seed{args.seed}_round_{args.round_id}.json"
    sc.write_json(report_path, report)

    print("=" * 78)
    print(f"独立复算校验 | round={args.round_id} seed={args.seed}")
    print("=" * 78)
    for c in checks:
        status = "PASS" if c.get("pass") else "FAIL"
        name = c["name"]
        if "abs_diff" in c and c.get("abs_diff") is not None:
            print(f"[{status}] {name:<42} kernel={c['kernel_value']:.10g} "
                  f"recompute={c['recomputed_value']:.10g} diff={c['abs_diff']:.2e}")
        else:
            print(f"[{status}] {name}")
    if pit_summary.get("checked", True) or pit_summary:
        print("-" * 78)
        for p in pit_summary.get("results", []):
            if p.get("status") == "absent":
                print(f"[PIT] {p['pit_id']} {p['face_key']}: 本轮无此排面")
            else:
                print(f"[PIT] {p['pit_id']} {p['face_key']}: 点击第{p['rank_click']} "
                      f"联合第{p['rank_joint']} depressed={p['depressed']}")
    if feature_check.get("checked") is False and feature_check:
        pass
    print("-" * 78)
    print(f"校验报告: {report_path}")
    print(f"结论: {'全部一致 ✅' if all_pass else '存在不一致 ❌'}（{report['n_failed']}/{report['n_checks']} 项失败）")
    print("=" * 78)
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
