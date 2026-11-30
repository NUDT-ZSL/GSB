"""命令行入口（业务要求 8）。"""

import argparse
import json
import sys

from .errors import BizError, EXIT_CODES
from .pipeline import run


def build_parser():
    parser = argparse.ArgumentParser(
        prog="metricalign",
        description="多实验训练指标流对齐、保序降采样、异常归因与推荐排序",
    )
    parser.add_argument("--manifest", required=True, help="指标清单 JSON 路径")
    parser.add_argument(
        "--budget",
        type=int,
        required=True,
        help="每条指标曲线的采样预算（保留点数上限）",
    )
    parser.add_argument("--db", required=True, help="输出 SQLite 数据库路径")
    parser.add_argument("--report", required=True, help="报告输出路径（JSON）")
    parser.add_argument(
        "--eval-window",
        type=float,
        default=1.0,
        help="评估事件前后强制保留窗口（逻辑时间单位，默认 1）",
    )
    parser.add_argument(
        "--full-rebuild",
        action="store_true",
        help="忽略已有数据库内容，从零全量重建",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="关闭 SQLite 回读逐字节校验（默认开启）",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.budget < 2:
        print(
            json.dumps(
                {
                    "code": "ERR_MANIFEST",
                    "message": "采样预算 budget 必须 >= 2",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return EXIT_CODES["ERR_MANIFEST"]
    try:
        bundle = run(
            manifest_path=args.manifest,
            db_path=args.db,
            budget=args.budget,
            report_path=args.report,
            eval_window=args.eval_window,
            full_rebuild=args.full_rebuild,
            verify=not args.no_verify,
        )
    except BizError as error:
        print(
            json.dumps(
                {
                    "code": error.code,
                    "message": error.message,
                    "detail": error.detail,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return error.exit_code
    summary = {
        "code": "OK",
        "experiments": len(bundle["experiments"]),
        "ranking": [
            {"rank": item["rank"], "experiment_id": item["experiment_id"]}
            for item in bundle["ranking"]["overall_ranking"]
        ],
        "excluded": [
            item["experiment_id"] for item in bundle["ranking"]["excluded"]
        ],
        "incremental": bundle["incremental"],
        "report": args.report,
        "db": args.db,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

