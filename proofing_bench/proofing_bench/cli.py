"""醒发判级工作台命令行入口。"""

import argparse

from . import config as cfg
from .io_utils import write_json
from .pipeline import run_pipeline


def build_parser():
    parser = argparse.ArgumentParser(
        prog="proofing-bench",
        description="成对纹理/红外视图的醒发阶段判级与多视图一致性工作台",
    )
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED,
                        help="固定随机种子（默认 %(default)s）")
    parser.add_argument("--n-per-stage", type=int, default=6,
                        help="每个醒发阶段的常规批次数")
    parser.add_argument("--n-contradiction", type=int, default=4,
                        help="温度先升而纹理未起的矛盾批次数")
    parser.add_argument("--n-missing", type=int, default=2,
                        help="单路视图缺损批次数")
    parser.add_argument("--n-misaligned", type=int, default=2,
                        help="时间戳错位批次数")
    parser.add_argument("--image-size", type=int,
                        default=cfg.DEFAULT_IMAGE_SIZE)
    parser.add_argument("--minutes", type=int, default=cfg.DEFAULT_MINUTES,
                        help="每批次逐分钟采样帧数")
    parser.add_argument("--timestamp-tol", type=float,
                        default=cfg.DEFAULT_TIMESTAMP_TOL,
                        help="两路时间戳对齐容差（分钟）")
    parser.add_argument("--consistency-threshold", type=float,
                        default=cfg.DEFAULT_CONSISTENCY_THRESHOLD,
                        help="一致性得分分歧阈值")
    parser.add_argument("--out-dir", default="artifacts/run",
                        help="数据集与报告输出目录")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    report = run_pipeline(
        seed=args.seed,
        n_per_stage=args.n_per_stage,
        n_contradiction=args.n_contradiction,
        n_missing=args.n_missing,
        n_misaligned=args.n_misaligned,
        image_size=args.image_size,
        minutes=args.minutes,
        timestamp_tol=args.timestamp_tol,
        consistency_threshold=args.consistency_threshold,
        out_dir=args.out_dir,
    )
    summary = {
        "batch_count": len(report["batch_ids"]),
        "disagreement_count": len(report["consistency"]["disagreement_ids"]),
        "disagreement_ids": report["consistency"]["disagreement_ids"],
        "reference_verdict_pass":
            report["reference_cross_check"]["verdict_pass"],
        "review_list": [
            {
                "batch_id": entry["batch_id"],
                "consistency_score": entry["consistency_score"],
                "conflict_view": entry["conflict_view"],
            }
            for entry in report["review_list"]
        ],
    }
    write_json(f"{args.out_dir}/summary.json", summary)
    print("醒发判级完成")
    print(f"  批次数: {summary['batch_count']}")
    print(f"  分歧批次: {summary['disagreement_ids']}")
    print(f"  独立参考判定通过: {summary['reference_verdict_pass']}")
    print(f"  输出目录: {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
