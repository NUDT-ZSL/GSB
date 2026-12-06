#!/usr/bin/env python3
"""滑雪训练基地核对比分析入口：生成样本 -> 多核 CV 对比 -> 选核 -> 证据/误判 -> SQLite/报告。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ski_biomech.config import ROOT, Config, make_batch_id
from ski_biomech.database import AnalysisDB
from ski_biomech.generator import build_synthetic_dataset, generate_biomech
from ski_biomech.pipeline import run_dataset
from ski_biomech.report import write_batch_report, write_run_report


def coerce_value(raw: str):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="滑雪动作核相似度对比分析流水线")
    parser.add_argument("--config", default=str(ROOT / "config.json"), help="固定种子配置 JSON 路径")
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认取配置）")
    parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="覆盖配置项，可多次使用，例如 --set n_samples=480 --set seed=7",
    )
    parser.add_argument("--no-synthetic", action="store_true", help="跳过线性/非线性构造对照集")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    cfg = Config.from_json(args.config)
    overrides: dict[str, object] = {}
    for item in args.overrides:
        if "=" not in item:
            raise SystemExit(f"--set 参数格式应为 KEY=VALUE：{item}")
        key, value = item.split("=", 1)
        overrides[key.strip()] = coerce_value(value.strip())
    if args.no_synthetic:
        overrides["run_synthetic_checks"] = False
    cfg = cfg.with_overrides(overrides)

    db_path = Path(args.db) if args.db else cfg.resolve_path(cfg.db_path)
    artifact_root = cfg.resolve_path(cfg.artifact_dir)
    report_dir = cfg.resolve_path(cfg.report_dir)
    print(f"[init] 配置={args.config} seed={cfg.seed} n_samples={cfg.n_samples} n_features={cfg.n_features}")
    print(f"[init] 数据库={db_path}")

    results = []
    with AnalysisDB(db_path) as db:
        biomech = generate_biomech(cfg)
        bid = make_batch_id(cfg.config_hash(), "biomech")
        print(f"[run] 主数据批次 {bid}：{biomech.n_samples} 样本 / {biomech.n_features} 维")
        main_result = run_dataset(
            db=db,
            cfg=cfg,
            dataset=biomech,
            batch_id=bid,
            artifact_root=artifact_root,
            fresh_fn=lambda seed, n: generate_biomech(cfg, seed=seed, n_samples=n),
        )
        results.append(main_result)
        main_report = write_batch_report(main_result, report_dir)
        print(f"[run] 主批次报告 -> {main_report}")
        w = main_result.selection.winner
        print(
            f"[select] 主数据选定 {w.spec.config_id}："
            f"类别 {w.pooled_action_acc:.4f} / 档位 {w.pooled_grade_acc:.4f} / "
            f"折标准差 {w.std_combined:.4f}"
        )

        if cfg.run_synthetic_checks:
            linear_seed = cfg.seed + int(cfg.synthetic_seed_offset_linear)
            linear_ds = build_synthetic_dataset(
                "linear_separable",
                linear_seed,
                n_samples=cfg.synthetic_n_samples,
                n_features=cfg.synthetic_n_features,
                latent_dim=cfg.synthetic_latent_dim,
            )
            lin_bid = make_batch_id(f"{cfg.config_hash()}lin", "linear_separable")
            print(f"[run] 线性可分对照批次 {lin_bid}")
            lin_result = run_dataset(
                db=db, cfg=cfg, dataset=linear_ds, batch_id=lin_bid, artifact_root=artifact_root
            )
            results.append(lin_result)
            write_batch_report(lin_result, report_dir)
            lw = lin_result.selection.winner
            print(f"[select] 线性构造集选定 {lw.spec.config_id}：档位 {lw.pooled_grade_acc:.4f}")

            nonlinear_seed = cfg.seed + int(cfg.synthetic_seed_offset_nonlinear)
            nonlinear_ds = build_synthetic_dataset(
                "nonlinear",
                nonlinear_seed,
                n_samples=cfg.synthetic_n_samples,
                n_features=cfg.synthetic_n_features,
                latent_dim=cfg.synthetic_latent_dim,
            )
            nln_bid = make_batch_id(f"{cfg.config_hash()}nln", "nonlinear")
            print(f"[run] 强非线性对照批次 {nln_bid}")
            nln_result = run_dataset(
                db=db, cfg=cfg, dataset=nonlinear_ds, batch_id=nln_bid, artifact_root=artifact_root
            )
            results.append(nln_result)
            write_batch_report(nln_result, report_dir)
            nw = nln_result.selection.winner
            print(f"[select] 非线性构造集选定 {nw.spec.config_id}：档位 {nw.pooled_grade_acc:.4f}")

        run_report = write_run_report(results, report_dir, db_path)
        print(f"[done] 总报告 -> {run_report}")
        print(f"[done] 查询回看：python3 query_db.py batches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
