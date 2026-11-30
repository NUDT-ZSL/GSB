"""命令行入口：train / snapshot-predict。"""

from __future__ import annotations

import argparse
import sys

from . import reporting
from .snapshot import SnapshotError
from .pipeline import load_cost_config, run_snapshot_predict, run_training


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qc_proto",
        description="小样本缺陷原型分类、温度校准与拒识离线流水线",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    train = sub.add_parser("train", help="嵌入、原型、校准、拒识全流程")
    train.add_argument("--classes", required=True, help="类别表文件")
    train.add_argument("--labeled", required=True, help="标注图像清单 CSV")
    train.add_argument("--target", required=True, help="待分类图像清单 CSV")
    train.add_argument("--calibration", required=True, help="校准集清单 CSV")
    train.add_argument("--cost-config", default=None, help="分拣成本参数 JSON")
    train.add_argument("--cost-good", type=float, default=None)
    train.add_argument("--cost-miss", type=float, default=None)
    train.add_argument("--cost-reject", type=float, default=None)
    train.add_argument("--good-label", default=None)
    train.add_argument("--snapshot-out", default=None, help="导出快照路径")
    train.add_argument("--report", required=True, help="结构化报告输出 JSON")

    predict = sub.add_parser(
        "snapshot-predict", help="加载快照对增量待分类图像预测"
    )
    predict.add_argument("--classes", required=True, help="类别表文件")
    predict.add_argument("--labeled", required=True, help="当前标注清单（核对指纹）")
    predict.add_argument("--target", required=True, help="增量待分类清单 CSV")
    predict.add_argument("--snapshot", required=True, help="已导出的快照 JSON")
    predict.add_argument("--report", required=True, help="预测结果输出 JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "train":
        cost = load_cost_config(args.cost_config)
        if args.cost_good is not None:
            cost["cost_good"] = args.cost_good
        if args.cost_miss is not None:
            cost["cost_miss"] = args.cost_miss
        if args.cost_reject is not None:
            cost["cost_reject"] = args.cost_reject
        if args.good_label is not None:
            cost["good_label"] = args.good_label
        report = run_training(
            classes_path=args.classes,
            labeled_manifest=args.labeled,
            target_manifest=args.target,
            calibration_manifest=args.calibration,
            cost=cost,
            snapshot_out=args.snapshot_out,
        )
        reporting.write_json(report, args.report)
        return 0
    if args.command == "snapshot-predict":
        report = run_snapshot_predict(
            classes_path=args.classes,
            labeled_manifest=args.labeled,
            target_manifest=args.target,
            snapshot_path=args.snapshot,
        )
        reporting.write_json(report, args.report)
        return 0
    parser.error(f"未知子命令: {args.command}")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (SnapshotError, ValueError, FileNotFoundError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        sys.exit(2)
