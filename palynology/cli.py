"""Command-line entry point for the offline pollen discrimination pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_config
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "离线、可复现的孢粉形态判别流程：固定种子生成多层样层样本，"
            "完成分箱编码、形态交叉特征、PCA、LR/GBDT 融合与错分归因。"
        )
    )
    parser.add_argument(
        "--config", required=True,
        help="样本与流程配置 JSON 文件路径（见 config.example.json）",
    )
    parser.add_argument(
        "--output-dir", required=True,
        help="结果输出目录；已存在时会被清空后重建，保证重跑结果稳定",
    )
    parser.add_argument("--seed", type=int, default=None, help="覆盖配置中的随机种子")
    parser.add_argument(
        "--n-samples", type=int, default=None, help="覆盖配置中的样本数量",
    )
    parser.add_argument(
        "--correlation-strength", type=float, default=None,
        help="覆盖配置中的形态相关强度（[0,1)）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides = {
        "seed": args.seed,
        "n_samples": args.n_samples,
        "correlation_strength": args.correlation_strength,
    }
    config = load_config(Path(args.config), overrides)
    result = run_pipeline(config, Path(args.output_dir))

    class_metrics = result["class_result"]["metrics"]
    anomaly_metrics = result["anomaly_result"]["metrics"]
    print("Pipeline finished. Output directory:", result["output_dir"])
    print(json.dumps(
        {
            "seed": config.seed,
            "correlation_strength": config.correlation_strength,
            "selected_cross_features": len(
                result["feature_selection"]["selected_cols"]
            ),
            "pca_k": result["pca"]["chosen_k"],
            "pollen_fused_macro_f1": float(
                class_metrics.loc[
                    class_metrics["model"] == "fused", "macro_f1"
                ].iloc[0]
            ),
            "anomaly_fused_macro_f1": float(
                anomaly_metrics.loc[
                    anomaly_metrics["model"] == "fused", "macro_f1"
                ].iloc[0]
            ),
            "pollen_misclassified": len(result["class_errors"]),
            "anomaly_misclassified": len(result["anomaly_errors"]),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
