from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .utils import ensure_dir, write_json


def _load_run(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    results_path = path / "analysis_results.json"
    reproducibility_path = path / "reproducibility.json"
    if not results_path.exists() or not reproducibility_path.exists():
        raise FileNotFoundError(
            f"目录 {path} 缺少 analysis_results.json 或 reproducibility.json"
        )
    with open(results_path, "r", encoding="utf-8") as handle:
        results = json.load(handle)
    with open(reproducibility_path, "r", encoding="utf-8") as handle:
        reproducibility = json.load(handle)
    return results, reproducibility


def compare_runs(
    run_a: str | Path,
    run_b: str | Path,
    output: str | Path | None = None,
    min_feature_jaccard: float = 0.8,
    max_macro_f1_delta: float = 0.05,
) -> dict[str, Any]:
    run_a = Path(run_a)
    run_b = Path(run_b)
    result_a, reproducibility_a = _load_run(run_a)
    result_b, reproducibility_b = _load_run(run_b)
    features_a = set(reproducibility_a["selected_features"])
    features_b = set(reproducibility_b["selected_features"])
    union = features_a | features_b
    jaccard = len(features_a & features_b) / len(union) if union else 1.0

    def compare_task(task: str) -> dict[str, Any]:
        metrics_a = result_a[f"{task}_metrics"]
        metrics_b = result_b[f"{task}_metrics"]
        common_models = sorted(set(metrics_a) & set(metrics_b))
        model_deltas: dict[str, Any] = {}
        max_abs_delta = 0.0
        for model in common_models:
            delta = float(metrics_b[model]["macro_f1"] - metrics_a[model]["macro_f1"])
            max_abs_delta = max(max_abs_delta, abs(delta))
            model_deltas[model] = {
                "run_a_macro_f1": metrics_a[model]["macro_f1"],
                "run_b_macro_f1": metrics_b[model]["macro_f1"],
                "macro_f1_delta_b_minus_a": delta,
                "run_a_weighted_f1": metrics_a[model]["weighted_f1"],
                "run_b_weighted_f1": metrics_b[model]["weighted_f1"],
                "weighted_f1_delta_b_minus_a": float(
                    metrics_b[model]["weighted_f1"]
                    - metrics_a[model]["weighted_f1"]
                ),
            }
        return {
            "models": model_deltas,
            "max_abs_macro_f1_delta": max_abs_delta,
            "within_macro_f1_tolerance": max_abs_delta <= max_macro_f1_delta,
        }

    action = compare_task("action")
    quality = compare_task("quality")
    consistent = bool(
        jaccard >= min_feature_jaccard
        and action["within_macro_f1_tolerance"]
        and quality["within_macro_f1_tolerance"]
    )
    payload = {
        "run_a": {
            "directory": str(run_a),
            "feature_profile": reproducibility_a.get("feature_profile"),
            "input_sha256": reproducibility_a.get("input_sha256"),
            "metrics_sha256": reproducibility_a.get("metrics_sha256"),
        },
        "run_b": {
            "directory": str(run_b),
            "feature_profile": reproducibility_b.get("feature_profile"),
            "input_sha256": reproducibility_b.get("input_sha256"),
            "metrics_sha256": reproducibility_b.get("metrics_sha256"),
        },
        "selected_feature_comparison": {
            "n_run_a": len(features_a),
            "n_run_b": len(features_b),
            "n_common": len(features_a & features_b),
            "jaccard": jaccard,
            "only_in_a": sorted(features_a - features_b),
            "only_in_b": sorted(features_b - features_a),
            "common": sorted(features_a & features_b),
            "run_a_selected_feature_set_sha256": reproducibility_a.get(
                "selected_feature_set_sha256"
            ),
            "run_b_selected_feature_set_sha256": reproducibility_b.get(
                "selected_feature_set_sha256"
            ),
        },
        "action": action,
        "quality": quality,
        "thresholds": {
            "min_feature_jaccard": min_feature_jaccard,
            "max_macro_f1_delta": max_macro_f1_delta,
        },
        "conclusion_consistent": consistent,
        "interpretation": (
            "conclusion_consistent=true 表示两次运行在入选特征集合重合度与动作/质量宏F1"
            "方面均落在给定容差内；小幅口径变化下仍可得到可核对的近似一致结论。"
        ),
    }
    if output:
        output_path = Path(output)
        ensure_dir(output_path.parent)
        write_json(output_path, payload)
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="比较两个分析目录的特征集合与指标。")
    parser.add_argument("--run-a", required=True)
    parser.add_argument("--run-b", required=True)
    parser.add_argument("--output", default=None)
    parser.add_argument("--min-feature-jaccard", type=float, default=0.8)
    parser.add_argument("--max-macro-f1-delta", type=float, default=0.05)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        result = compare_runs(
            args.run_a,
            args.run_b,
            output=args.output,
            min_feature_jaccard=args.min_feature_jaccard,
            max_macro_f1_delta=args.max_macro_f1_delta,
        )
    except (ValueError, FileNotFoundError) as error:
        print(f"错误: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    feature = result["selected_feature_comparison"]
    print(
        f"特征集合: {feature['n_common']} 个交集, Jaccard={feature['jaccard']:.4f}"
    )
    print(
        "动作最大宏F1差: "
        f"{result['action']['max_abs_macro_f1_delta']:.4f}; "
        "质量最大宏F1差: "
        f"{result['quality']['max_abs_macro_f1_delta']:.4f}"
    )
    print(f"结论一致: {result['conclusion_consistent']}")
    if args.output:
        print(f"对照结果: {args.output}")


if __name__ == "__main__":
    main()
