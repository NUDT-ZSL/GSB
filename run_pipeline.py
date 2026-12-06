#!/usr/bin/env python3
"""端到端演示与验收流水线：

  1. 生成 r1 固定种子样本 + r1 分桶配置（分位点 0.2/0.4/0.6/0.8）；
  2. 运行 r1 推荐内核（训练/校准/排序/指标/归因/快照）；
  3. 独立复算校验 r1（AUC/ECE/分组 NDCG/坑位压低/特征哈希）；
  4. 重跑 r1 内核，比对 metrics 与 ranking 快照哈希，验证同样本重跑完全一致（快照整体替换）；
  5. 生成 r2 样本：应用排面调整方案 + 新分桶口径（0.25/0.5/0.75）；
  6. 运行 r2 内核并读回 r1 快照做跨轮对照；
  7. 独立复算校验 r2；
  8. 汇总验收结论。

用法： python run_pipeline.py [--seed 20261207] [--skip-rerun]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def run_cmd(cmd: list[str], step: str) -> None:
    print(f"\n>>> [{step}] {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        raise SystemExit(f"流水线在步骤 {step} 失败（exit={proc.returncode}）")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261207)
    ap.add_argument("--skip-rerun", action="store_true", help="跳过 r1 重跑确定性比对")
    args = ap.parse_args()
    seed = args.seed

    gen = [PY, str(ROOT / "shelf_gen.py"), "--seed", str(seed), "--round", "r1",
           "--bucket-config", str(ROOT / "data/config/buckets_r1.json"),
           "--quantiles", "0.2,0.4,0.6,0.8"]
    kernel_r1 = [PY, str(ROOT / "shelf_kernel.py"), "--seed", str(seed), "--round", "r1",
                 "--bucket-config", str(ROOT / "data/config/buckets_r1.json")]
    verify_r1 = [PY, str(ROOT / "verify_kernel.py"), "--seed", str(seed), "--round", "r1"]
    gen_r2 = [PY, str(ROOT / "shelf_gen.py"), "--seed", str(seed), "--round", "r2",
             "--bucket-config", str(ROOT / "data/config/buckets_r2.json"),
             "--quantiles", "0.25,0.5,0.75",
             "--adjustment", str(ROOT / "config/layout_adjust_r2.json")]
    kernel_r2 = [PY, str(ROOT / "shelf_kernel.py"), "--seed", str(seed), "--round", "r2",
                 "--bucket-config", str(ROOT / "data/config/buckets_r2.json"),
                 "--prev-round", "r1"]
    verify_r2 = [PY, str(ROOT / "verify_kernel.py"), "--seed", str(seed), "--round", "r2"]

    run_cmd(gen, "生成 r1 样本与分桶配置")
    run_cmd(kernel_r1, "运行 r1 推荐内核")
    run_cmd(verify_r1, "独立复算校验 r1")

    r1_snap = ROOT / "data/snapshots/round_r1"
    hash_before = {
        "metrics.json": sha(r1_snap / "metrics.json"),
        "face_ranking.csv": sha(r1_snap / "face_ranking.csv"),
        "holdout_scores.csv": sha(r1_snap / "holdout_scores.csv"),
    }

    if not args.skip_rerun:
        run_cmd(kernel_r1, "重跑 r1 内核（确定性/快照替换核对）")
        hash_after = {
            "metrics.json": sha(r1_snap / "metrics.json"),
            "face_ranking.csv": sha(r1_snap / "face_ranking.csv"),
            "holdout_scores.csv": sha(r1_snap / "holdout_scores.csv"),
        }
        print("\n[pipe] r1 重跑哈希比对:")
        for k in hash_before:
            same = hash_before[k] == hash_after[k]
            print(f"  {'IDENTICAL' if same else 'CHANGED!!'}  {k}")
            if not same:
                raise SystemExit(f"重跑结果不确定：{k} 哈希变化")
        run_cmd(verify_r1, "重跑后再次校验 r1")

    run_cmd(gen_r2, "生成 r2 调整排面样本与新口径配置")
    run_cmd(kernel_r2, "运行 r2 内核并对照 r1")
    run_cmd(verify_r2, "独立复算校验 r2")

    # ---- 验收汇总 ---------------------------------------------------------
    v1 = load_json(ROOT / f"data/verify/verify_seed{seed}_round_r1.json")
    v2 = load_json(ROOT / f"data/verify/verify_seed{seed}_round_r2.json")
    pit1 = load_json(r1_snap / "pit_check.json")
    m1 = load_json(r1_snap / "metrics.json")
    diff = load_json(ROOT / "data/snapshots/round_r2/round_diff.json")

    print("\n" + "#" * 78)
    print("# 验收汇总")
    print("#" * 78)
    print(f"r1 独立复算全部一致: {v1['all_pass']}（失败 {v1['n_failed']}/{v1['n_checks']}）")
    print(f"r2 独立复算全部一致: {v2['all_pass']}（失败 {v2['n_failed']}/{v2['n_checks']}）")
    print(f"r1 植入坑位全部被联合排序压低: {pit1['all_pits_depressed']}；"
          f"平均名次 {pit1['mean_rank_click']} → {pit1['mean_rank_joint']}")
    for d in pit1["details"]:
        if d.get("status") != "face_absent_in_round_snapshot":
            print(f"  - {d['pit_id']} ({d['mechanism']}): 点击第{d['rank_click']} "
                  f"→ 联合第{d['rank_joint']} (Δ={d['rank_delta_joint_minus_click']:+d})")
    print(f"r1 点击 AUC={m1['click']['auc_raw']:.4f}，转化 AUC={m1['conversion']['auc_raw']:.4f}")
    print(f"r1 分组 NDCG@10 宏观: 单点击 {m1['ranking']['group_ndcg']['macro_click_ndcg_at10']:.4f} "
          f"→ 联合 {m1['ranking']['group_ndcg']['macro_joint_ndcg_at10']:.4f}；"
          f"变差分组 {m1['ranking']['group_ndcg']['worse_groups_at10']}")
    for view, key in (("曝光量分桶", "group_ndcg_by_exposure_bucket"),
                      ("层高分桶", "group_ndcg_by_height_bucket")):
        blk = m1["ranking"].get(key, {})
        print(f"r1 {view} 下转化约束变差组: {blk.get('worse_groups_at10', [])}")
    sens = m1["ranking"].get("weight_sensitivity", [])
    if sens:
        print("r1 权重敏感性(全局 NDCG@10 联合分): "
              + "；".join(f"w_conv={s['w_conv']}:{s['global_joint_ndcg_at10']:.3f}" for s in sens))
    print(f"r2→r1 轮次对照来源计数: {diff['summary']['change_source_counts']}")
    align1 = load_json(r1_snap / "pit_attribution.json")
    print("r1 坑位归因与植入机制一致数: "
          f"{sum(1 for a in align1 if a['mechanism_match'])}/{len(align1)}")
    ok = bool(v1["all_pass"] and v2["all_pass"] and pit1["all_pits_depressed"])
    print("#" * 78)
    print("最终验收:", "PASS ✅" if ok else "FAIL ❌")
    print("#" * 78)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
