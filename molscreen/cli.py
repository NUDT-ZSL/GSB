from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from . import __version__
from .errors import BusinessError
from .io_utils import combined_fingerprint, remove_known_outputs, sha256_file
from .pipeline import run_demo, run_screen
from .reports import write_failure_report
from .validation import run_validation


def _add_common_screen_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--threshold", type=float, default=None, help="目标性质入选阈值。")
    parser.add_argument("--top-k", type=int, default=10, help="最多入选的分子数。")
    parser.add_argument(
        "--direction",
        choices=("higher_is_better", "lower_is_better"),
        default="higher_is_better",
        help="目标性质优化方向。",
    )
    parser.add_argument(
        "--uncertainty-penalty",
        type=float,
        default=1.0,
        help="综合排序中的不确定性惩罚系数（目标值单位）。",
    )
    parser.add_argument(
        "--exclude-high-risk",
        action="store_true",
        help="将超出适用域的高风险候选硬性排除；默认仅标记并扣分。",
    )
    parser.add_argument(
        "--ood-z-threshold",
        type=float,
        default=3.0,
        help="单特征标准化 z 分数的分布偏移阈值。",
    )
    parser.add_argument("--min-mw", type=float, default=10.0, help="允许的最小分子量。")
    parser.add_argument("--max-mw", type=float, default=2000.0, help="允许的最大分子量。")
    parser.add_argument(
        "--tautomer",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="启用/禁用规范互变异构体选择（默认启用）。",
    )
    parser.add_argument("--target-name", default="target_property", help="目标性质名称。")
    parser.add_argument("--ensemble-size", type=int, default=24, help="自助岭回归成员数。")
    parser.add_argument("--ridge-lambda", type=float, default=1.0, help="岭回归正则系数。")
    parser.add_argument(
        "--train-seed",
        type=int,
        default=20261201,
        help="训练集自助采样的固定种子；独立校验不使用该种子。",
    )
    parser.add_argument(
        "--min-class-fraction",
        type=float,
        default=0.10,
        help="二分类标签允许的最小少数类比例。",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molscreen",
        description="离线分子结构规范化、性质建模、批量预测与不确定性筛选。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    screen = subparsers.add_parser("screen", help="训练模型、预测候选库并生成筛选报告。")
    screen.add_argument("--candidates", required=True, help="候选分子 CSV/JSON/SMI 文件。")
    screen.add_argument("--labels", required=True, help="带目标值与 split 的标注集。")
    screen.add_argument("--output", default="runs/screen", help="输出目录。")
    _add_common_screen_args(screen)

    validate = subparsers.add_parser(
        "validate", help="使用已保存模型对人工已知性质库做独立校验。"
    )
    validate.add_argument("--model", required=True, help="screen 生成的 model.json。")
    validate.add_argument("--dataset", required=True, help="人工构造的独立校验集。")
    validate.add_argument("--output", default="runs/validation", help="输出目录。")
    validate.add_argument("--top-k", type=int, default=5, help="排序命中率使用的 Top-K。")
    validate.add_argument(
        "--activity-threshold",
        type=float,
        default=None,
        help="真实高活性阈值；缺省时使用数据集 active 列或上/下四分位数。",
    )
    validate.add_argument(
        "--uncertainty-penalty",
        type=float,
        default=1.0,
        help="校验排序中的不确定性惩罚系数。",
    )
    validate.add_argument("--ood-z-threshold", type=float, default=3.0)
    validate.add_argument("--min-mw", type=float, default=10.0)
    validate.add_argument("--max-mw", type=float, default=2000.0)

    demo = subparsers.add_parser("demo", help="用 data/ 下的演示数据运行完整验收流程。")
    demo.add_argument("--data-dir", default="data", help="包含三个演示文件的目录。")
    demo.add_argument("--output", default="runs/demo", help="输出目录。")
    demo.add_argument("--threshold", type=float, default=None)
    demo.add_argument("--top-k", type=int, default=10)
    demo.add_argument(
        "--direction",
        choices=("higher_is_better", "lower_is_better"),
        default="higher_is_better",
    )
    demo.add_argument(
        "--target-name",
        default="activity_pIC50",
        help="演示数据的目标性质名称。",
    )
    demo.add_argument("--validation-top-k", type=int, default=5)
    demo.add_argument("--activity-threshold", type=float, default=None)
    return parser


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _failure_fingerprint(args: argparse.Namespace) -> str | None:
    parts: list[dict[str, Any]] = []
    command = getattr(args, "command", None)
    if command == "demo":
        data_dir = Path(getattr(args, "data_dir", "data"))
        for role, filename in (
            ("candidates", "candidate_library.csv"),
            ("labeled", "labeled_set.csv"),
        ):
            path = data_dir / filename
            if path.exists():
                parts.append({"role": role, "sha256": sha256_file(path)})
    elif command == "screen":
        for role, attribute in (("candidates", "candidates"), ("labeled", "labels")):
            path = Path(getattr(args, attribute, ""))
            if path.exists():
                parts.append({"role": role, "sha256": sha256_file(path)})
    elif command == "validate":
        for role, attribute in (("validation", "dataset"), ("model", "model")):
            path = Path(getattr(args, attribute, ""))
            if path.exists():
                parts.append({"role": role, "sha256": sha256_file(path)})
    if not parts:
        return None
    config = {
        key: getattr(args, key, None)
        for key in (
            "threshold",
            "top_k",
            "direction",
            "uncertainty_penalty",
            "activity_threshold",
            "min_mw",
            "max_mw",
        )
    }
    return combined_fingerprint([*parts, {"configuration": config}])


def main(argv: list[str] | None = None) -> int:
    try:
        from rdkit import RDLogger

        RDLogger.DisableLog("rdApp.*")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "screen":
            result = run_screen(
                args.candidates,
                args.labels,
                args.output,
                threshold=args.threshold,
                top_k=args.top_k,
                direction=args.direction,
                uncertainty_penalty=args.uncertainty_penalty,
                exclude_high_risk=args.exclude_high_risk,
                ood_z_threshold=args.ood_z_threshold,
                min_mw=args.min_mw,
                max_mw=args.max_mw,
                choose_tautomer=args.tautomer,
                target_name=args.target_name,
                n_members=args.ensemble_size,
                ridge_lambda=args.ridge_lambda,
                random_seed=args.train_seed,
                min_class_fraction=args.min_class_fraction,
            )
            _print_json(
                {
                    "status": "success",
                    "command": "screen",
                    "report": result["report_path"],
                    "model": result["model_path"],
                    "selected_ids": result["report"]["ranking"]["selected_ids"],
                    "data_fingerprint": result["report"]["data_fingerprint"],
                    "metrics": {
                        "validation": result["report"]["model_evaluation"].get("validation"),
                        "holdout": result["report"]["model_evaluation"].get("holdout"),
                    },
                }
            )
            return 0
        if args.command == "validate":
            report = run_validation(
                args.model,
                args.dataset,
                args.output,
                top_k=args.top_k,
                activity_threshold=args.activity_threshold,
                uncertainty_penalty=args.uncertainty_penalty,
                ood_z_threshold=args.ood_z_threshold,
                min_mw=args.min_mw,
                max_mw=args.max_mw,
            )
            _print_json(
                {
                    "status": "success",
                    "command": "validate",
                    "report": str(Path(args.output) / "validation_report.json"),
                    "data_fingerprint": report["data_fingerprint"],
                    "rmse": report["metrics"]["rmse"],
                    "mae": report["metrics"]["mae"],
                    "r2": report["metrics"]["r2"],
                    "ranking_hit_rate": report["ranking_evaluation"]["ranking_hit_rate"],
                }
            )
            return 0
        if args.command == "demo":
            result = run_demo(
                args.data_dir,
                args.output,
                threshold=args.threshold,
                top_k=args.top_k,
                direction=args.direction,
                target_name=args.target_name,
                validation_top_k=args.validation_top_k,
                activity_threshold=args.activity_threshold,
            )
            _print_json(
                {
                    "status": "success",
                    "command": "demo",
                    "screen_report": str(
                        Path(result["screen_output"]) / "report.json"
                    ),
                    "validation_report": str(
                        Path(result["validation_output"]) / "validation_report.json"
                    ),
                    "screen_data_fingerprint": result["screen"]["data_fingerprint"],
                    "validation_data_fingerprint": result["validation"]["data_fingerprint"],
                    "holdout_metrics": result["screen"]["model_evaluation"]["holdout"],
                    "validation_metrics": result["validation"]["metrics"],
                    "ranking_hit_rate": result["validation"]["ranking_evaluation"][
                        "ranking_hit_rate"
                    ],
                }
            )
            return 0
    except BusinessError as exc:
        output = Path(getattr(args, "output", "runs/error"))
        fingerprint = _failure_fingerprint(args)
        if getattr(args, "command", "") in {"screen", "demo"}:
            remove_known_outputs(
                output,
                [
                    "report.json",
                    "report.txt",
                    "model.json",
                    "predictions.csv",
                    "ranking.csv",
                    "features.csv",
                    "normalization_log.csv",
                    "normalization_log.json",
                ],
            )
        elif getattr(args, "command", "") == "validate":
            remove_known_outputs(
                output,
                ["validation_report.json", "validation_report.txt", "predictions.csv"],
            )
        report_type = (
            "independent_validation"
            if getattr(args, "command", "") == "validate"
            else "screening_run"
        )
        write_failure_report(
            output,
            exc,
            data_fingerprint=fingerprint,
            context={"command": getattr(args, "command", None)},
            report_type=report_type,
        )
        _print_json({"status": "error", **exc.to_dict()})
        return exc.exit_code
    except Exception as exc:
        output = Path(getattr(args, "output", "runs/error"))
        fingerprint = _failure_fingerprint(args)
        if getattr(args, "command", "") in {"screen", "demo"}:
            remove_known_outputs(
                output,
                [
                    "report.json",
                    "report.txt",
                    "model.json",
                    "predictions.csv",
                    "ranking.csv",
                    "features.csv",
                    "normalization_log.csv",
                    "normalization_log.json",
                ],
            )
        elif getattr(args, "command", "") == "validate":
            remove_known_outputs(
                output,
                ["validation_report.json", "validation_report.txt", "predictions.csv"],
            )
        wrapped = BusinessError(
            "E_INTERNAL_ERROR",
            f"未处理的内部错误：{exc}",
            recommendation="查看堆栈与输出目录；若为依赖问题请确认 numpy、rdkit 版本。",
            details={"traceback": traceback.format_exc()},
        )
        write_failure_report(
            output,
            wrapped,
            data_fingerprint=fingerprint,
            context={"command": getattr(args, "command", None)},
            report_type=(
                "independent_validation"
                if getattr(args, "command", "") == "validate"
                else "screening_run"
            ),
        )
        _print_json({"status": "error", **wrapped.to_dict()})
        return wrapped.exit_code
    return 0

