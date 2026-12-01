"""命令行入口：读取样本目录与词表版本，输出三份 JSON。"""

import argparse
import json
import sys

from .pipeline import run_pipeline
from .reporting import write_outputs


def build_parser():
    parser = argparse.ArgumentParser(
        prog="heritage_inspect",
        description="历史建筑巡检记录构件—表面变化事件归属离线工具",
    )
    parser.add_argument(
        "--sample-dir",
        required=True,
        help="固定样本目录（含 records/ 与 lexicons/）",
    )
    parser.add_argument(
        "--trigger-version",
        required=True,
        help="本批变化触发词表版本，如 2025.1",
    )
    parser.add_argument(
        "--component-version",
        required=True,
        help="本批构件类型词典版本，如 2025.1",
    )
    parser.add_argument(
        "--terms-version",
        help="属性词表版本，默认与触发词表版本一致",
    )
    parser.add_argument(
        "--compare-trigger-version",
        help="用于版本差异核对的历史触发词表版本",
    )
    parser.add_argument(
        "--compare-component-version",
        help="用于版本差异核对的历史构件类型词典版本",
    )
    parser.add_argument("--output-dir", required=True, help="JSON 输出目录")
    parser.add_argument(
        "--gap-threshold",
        type=float,
        default=1.5,
        help="最高分与次高分裁决分差阈值，默认 1.5",
    )
    parser.add_argument(
        "--topic-window",
        type=int,
        default=5,
        help="话题延续回看分句数量，默认 5",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    result = run_pipeline(
        sample_dir=args.sample_dir,
        trigger_version=args.trigger_version,
        component_version=args.component_version,
        terms_version=args.terms_version,
        compare_trigger_version=args.compare_trigger_version,
        compare_component_version=args.compare_component_version,
        gap_threshold=args.gap_threshold,
        window=args.topic_window,
    )
    paths = write_outputs(args.output_dir, result)
    summary = {
        "outputs": paths,
        "reconciliation": result["ledger"]["reconciliation"],
        "pending_event_count": result["ambiguity_doc"]["review_header"][
            "pending_event_count"
        ],
        "segmentation_difference_records": [
            {
                "record_id": item["record_id"],
                "difference_count": item["annotation_comparison"][
                    "difference_count"
                ],
            }
            for item in result["segmentation_reports"]
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
