#!/usr/bin/env python3
"""固定种子货架样本生成器入口。

用法示例：
  python shelf_gen.py --seed 20261207 --round r1 \
      --bucket-config data/config/buckets_r1.json \
      --quantiles 0.2,0.4,0.6,0.8

  python shelf_gen.py --seed 20261207 --round r2 \
      --bucket-config data/config/buckets_r2.json \
      --quantiles 0.25,0.5,0.75 \
      --adjustment config/layout_adjust_r2.json

生成内容：
  data/samples/exposures_seed<seed>_round<round>.csv   曝光样本（含不对称转化标签）
  data/samples/pit_plan_seed<seed>_round<round>.json     植入坑位与坑位商品编号
  --bucket-config 指向的分桶配置 JSON（边界来自训练样本固定分位点）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import shelf_core as sc  # noqa: E402


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="固定种子货架曝光样本生成器（纯 NumPy）")
    ap.add_argument("--seed", type=int, default=sc.SEED_DEFAULT, help="随机种子（默认 %(default)s）")
    ap.add_argument("--round", dest="round_id", default="r1", help="轮次标识，如 r1 / r2")
    ap.add_argument(
        "--bucket-config",
        default="data/config/buckets_r1.json",
        help="分桶配置输出路径（边界由训练样本分位点生成并写入）",
    )
    ap.add_argument("--data-dir", default="data", help="数据目录（样本写入 <data-dir>/samples）")
    ap.add_argument("--n-samples", type=int, default=26000, help="曝光样本总行数")
    ap.add_argument(
        "--quantiles",
        default="0.2,0.4,0.6,0.8",
        help="曝光量/层高分桶分位点，逗号分隔（桶数=分位点个数+1）",
    )
    ap.add_argument("--adjustment", default=None, help="可选排面调整方案 JSON 路径")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    quantiles = [float(x.strip()) for x in args.quantiles.split(",") if x.strip()]
    if not quantiles or any(not (0.0 < q < 1.0) for q in quantiles):
        print("[gen] 错误：--quantiles 必须是 (0,1) 内的分位点，例如 0.2,0.4,0.6,0.8", file=sys.stderr)
        return 2

    adjustment = None
    adjustment_sha = None
    if args.adjustment:
        adj_path = Path(args.adjustment)
        if not adj_path.is_absolute():
            adj_path = Path.cwd() / adj_path
        adjustment = sc.read_json(adj_path)
        adjustment_sha = sc.sha256_file(adj_path)
        print(f"[gen] 载入排面调整方案: {adj_path} sha256={adjustment_sha[:12]}")

    rows, config, pit_plan = sc.generate_round(
        seed=args.seed,
        round_id=args.round_id,
        n_samples=args.n_samples,
        quantiles=quantiles,
        adjustment=adjustment,
    )
    config["adjustment_sha256"] = adjustment_sha

    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        data_dir = Path.cwd() / data_dir
    samples_dir = data_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)

    cfg_path = Path(args.bucket_config)
    if not cfg_path.is_absolute():
        cfg_path = Path.cwd() / cfg_path
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    sample_path = samples_dir / f"exposures_seed{args.seed}_round{args.round_id}.csv"
    sc.write_samples_csv(sample_path, rows)
    sample_sha = sc.sha256_file(sample_path)
    config["source"]["sample_file"] = str(sample_path)
    config["source"]["sample_sha256"] = sample_sha
    sc.write_json(cfg_path, config)

    pit_path = samples_dir / f"pit_plan_seed{args.seed}_round{args.round_id}.json"
    pit_plan["artifact_paths"] = {
        "samples_csv": str(sample_path),
        "bucket_config": str(cfg_path),
        "pit_plan_json": str(pit_path),
    }
    pit_plan["generated_utc"] = datetime.now(timezone.utc).isoformat()
    sc.write_json(pit_path, pit_plan)

    n_train = sum(1 for r in rows if r["split"] == "train")
    n_hold = len(rows) - n_train
    n_click = sum(r["clicked"] for r in rows)
    n_conv_obs = sum(r["conv_observed"] for r in rows)
    n_conv = sum(1 for r in rows if r["converted"] == 1)
    print("=" * 72)
    print(f"[gen] 轮次 {args.round_id} | seed={args.seed} | 样本 {len(rows)} 行 "
          f"(train {n_train} / holdout {n_hold})")
    print(f"[gen] 点击样本 {n_click}；转化观测样本(=点击) {n_conv_obs}；转化正例 {n_conv}；"
          f"未观测转化展示曝光 {len(rows) - n_conv_obs}（不参与转化训练）")
    print(f"[gen] 曝光量分桶边界(训练分位点 {quantiles}): {[round(e, 1) for e in config['exposure_edges']]}")
    print(f"[gen] 层高分桶边界(cm): {[round(e, 1) for e in config['height_edges_cm']]}")
    print(f"[gen] 样本文件: {sample_path}")
    print(f"[gen] 分桶配置: {cfg_path}")
    print(f"[gen] 坑位计划: {pit_path}")
    print("[gen] 植入坑位（编号已记录，供联合排序核对）:")
    for p in pit_plan["pits"]:
        print(
            f"  - {p['pit_id']} [{p['mechanism']}] {p['slot_id']} | {p['product_id']} "
            f"face={p['face_key']} 曝光={p['exposure_volume']:.0f} "
            f"同类邻接={p['same_category_neighbors']} 对照底层={p['pair_face_key']}"
        )
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
