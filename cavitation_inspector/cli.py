"""Command-line entry for generation, inspection, and persisted-result checks."""

import argparse
import json
import os
import sys

from .config import get_default_config, merged_config
from .overrides import apply_review_overrides
from .pipeline import generate_sample_dataset, inspect_dataset, load_inspection_result
from .verification import verify_persisted_run


def _load_config(path):
    overrides = {}
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            overrides = json.load(handle)
    return merged_config(overrides)


def _print_summary(result):
    print(
        "处理完成: 部件 %d 个，视角 %d 个，实例 %d 个，复核 %d 条，参考可疑 %d 条"
        % (
            result["index"]["part_count"],
            result["index"]["view_count"],
            sum(
                part["raw_segmentation_instance_count"]
                for part in result["part_summaries"]
            ),
            result["review_list"]["entry_count"],
            result["reference_check"]["suspicious_count"],
        )
    )
    print("检修优先级:")
    for row in result["priority_ranking"]:
        print(
            "  P%d %-12s 等级=%-8s 面积占比=%.4f 群聚区=%d 去重实例=%d"
            % (
                row["rank"],
                row["part_id"],
                row["severity"],
                row["area_ratio"],
                row["cluster_count"],
                row["instance_count"],
            )
        )
    fingerprint = result["manifest"]["determinism"]["content_fingerprint"]
    print("确定性内容指纹: %s" % fingerprint)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="离线水轮机过流表面空蚀实例分割与检修分级"
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="嵌套覆盖默认参数的 JSON 配置；缺省读取项目 config.json",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="样本与结果输出根目录；缺省使用配置中的 output_dir",
    )
    parser.add_argument(
        "--dataset-root",
        default=None,
        help="已有图像/真值数据集目录，与 --no-generate 配合使用",
    )
    parser.add_argument(
        "--no-generate",
        action="store_true",
        help="跳过固定种子生成，直接读取已有 dataset.json",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="覆盖配置中的固定随机种子",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="并发处理视角/部件的线程数",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="仅回读并校验已持久化结果",
    )
    parser.add_argument(
        "--apply-overrides",
        default=None,
        help="将现场核对后的等级/类型调整写入复核清单的 JSON 文件",
    )
    args = parser.parse_args(argv)

    config = _load_config(args.config)
    if args.seed is not None:
        config["seed"] = int(args.seed)
    output_root = args.output or config["output_dir"]
    if args.dataset_root:
        output_root = args.dataset_root if args.output is None else output_root
        dataset_root = args.dataset_root
    else:
        dataset_root = output_root

    if args.verify_only:
        report = verify_persisted_run(output_root)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2

    if args.apply_overrides:
        with open(args.apply_overrides, "r", encoding="utf-8") as handle:
            overrides = json.load(handle)
        report = apply_review_overrides(output_root, overrides)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 2

    if not args.no_generate:
        generate_sample_dataset(config, output_root)
    elif not os.path.exists(os.path.join(dataset_root, "dataset.json")):
        print("错误: 未找到 dataset.json；请先运行生成器。", file=sys.stderr)
        return 2

    result = inspect_dataset(
        config,
        dataset_root,
        output_root,
        workers=args.workers,
    )
    _print_summary(result)
    return 0
