from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, Sequence

from .constants import (
    DEFAULT_CALIBRATION_COUNT,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_ECE_BINS,
    DEFAULT_HEIGHT,
    DEFAULT_IMAGE_COUNT,
    DEFAULT_LOCATION_IOU_THRESHOLD,
    DEFAULT_MATCH_IOU,
    DEFAULT_MAX_SHIFT_PX,
    DEFAULT_MIN_CLASS_SAMPLES,
    DEFAULT_MIN_IOU_GAIN,
    DEFAULT_REGRESSION_IOU,
    DEFAULT_SEED,
    DEFAULT_WIDTH,
    EXIT_OK,
)
from .pipeline import (
    run_all,
    stage_calibrate,
    stage_evaluate,
    stage_history,
    stage_locate,
    stage_persist,
    stage_review,
    stage_synth,
    workspace_paths,
)
from .util import BusinessError, write_json


def _add_common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--synth-dir", default="synth", help="合成样本目录")
    parser.add_argument("--calib-dir", default="calib", help="校准与划分目录")
    parser.add_argument("--report-dir", default="report", help="效果报告目录")
    parser.add_argument("--db-dir", default="db", help="SQLite 参数库目录")


def _add_thresholds(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--confidence-threshold",
        type=float,
        default=DEFAULT_CONFIDENCE_THRESHOLD,
        help="复核清单校准置信度阈值",
    )
    parser.add_argument(
        "--location-iou-threshold",
        type=float,
        default=DEFAULT_LOCATION_IOU_THRESHOLD,
        help="复核清单位置 IoU 阈值",
    )
    parser.add_argument(
        "--min-iou-gain",
        type=float,
        default=DEFAULT_MIN_IOU_GAIN,
        help="位置修正最小 IoU 增益",
    )
    parser.add_argument(
        "--max-shift-px",
        type=float,
        default=DEFAULT_MAX_SHIFT_PX,
        help="复核清单最大框位移（像素）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ship-inspector",
        description="本机离线船体分段缺陷校准、位置修正与复核内核",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="将阶段结果另存为 JSON",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    synth = subparsers.add_parser("synth", help="阶段 1：合成图像与标注")
    _add_common_paths(synth)
    synth.add_argument("--seed", type=int, default=DEFAULT_SEED)
    synth.add_argument("--image-count", type=int, default=DEFAULT_IMAGE_COUNT)
    synth.add_argument(
        "--calibration-count", type=int, default=DEFAULT_CALIBRATION_COUNT
    )
    synth.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    synth.add_argument("--height", type=int, default=DEFAULT_HEIGHT)

    calibrate = subparsers.add_parser("calibrate", help="阶段 2：拟合温度缩放")
    _add_common_paths(calibrate)
    calibrate.add_argument("--match-iou", type=float, default=DEFAULT_MATCH_IOU)
    calibrate.add_argument(
        "--min-class-samples", type=int, default=DEFAULT_MIN_CLASS_SAMPLES
    )
    calibrate.add_argument("--ece-bins", type=int, default=DEFAULT_ECE_BINS)

    locate = subparsers.add_parser("locate", help="阶段 3：按类别修正边界框")
    _add_common_paths(locate)
    locate.add_argument(
        "--regression-iou", type=float, default=DEFAULT_REGRESSION_IOU
    )

    review = subparsers.add_parser("review", help="阶段 4：生成低置信复核清单")
    _add_common_paths(review)
    _add_thresholds(review)

    evaluate = subparsers.add_parser("evaluate", help="阶段 5：留出测试集评估")
    _add_common_paths(evaluate)

    persist = subparsers.add_parser("persist", help="阶段 6：SQLite 版本化持久化")
    _add_common_paths(persist)
    persist.add_argument("--voyage", default=None)
    persist.add_argument("--segment", default=None)
    persist.add_argument("--force-new", action="store_true")

    history = subparsers.add_parser("history", help="查询分段参数与清单历史")
    history.add_argument("--db-dir", default="db")
    history.add_argument("--voyage", default=None)
    history.add_argument("--segment", default=None)
    history.add_argument("--output-json", default=None)

    pipeline = subparsers.add_parser("pipeline", help="依次执行六个阶段")
    _add_common_paths(pipeline)
    pipeline.add_argument("--seed", type=int, default=DEFAULT_SEED)
    pipeline.add_argument("--image-count", type=int, default=DEFAULT_IMAGE_COUNT)
    pipeline.add_argument(
        "--calibration-count", type=int, default=DEFAULT_CALIBRATION_COUNT
    )
    pipeline.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    pipeline.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    return parser


def dispatch(arguments: argparse.Namespace) -> dict[str, Any]:
    if arguments.command == "synth":
        return stage_synth(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            seed=arguments.seed,
            image_count=arguments.image_count,
            calibration_count=arguments.calibration_count,
            width=arguments.width,
            height=arguments.height,
        )
    if arguments.command == "calibrate":
        return stage_calibrate(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            match_iou=arguments.match_iou,
            min_class_samples=arguments.min_class_samples,
            ece_bins=arguments.ece_bins,
        )
    if arguments.command == "locate":
        return stage_locate(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            regression_iou=arguments.regression_iou,
        )
    if arguments.command == "review":
        return stage_review(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            confidence_threshold=arguments.confidence_threshold,
            location_iou_threshold=arguments.location_iou_threshold,
            min_iou_gain=arguments.min_iou_gain,
            max_shift_px=arguments.max_shift_px,
        )
    if arguments.command == "evaluate":
        return stage_evaluate(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
        )
    if arguments.command == "persist":
        return stage_persist(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            voyage=arguments.voyage,
            segment=arguments.segment,
            force_new=arguments.force_new,
        )
    if arguments.command == "history":
        return stage_history(
            arguments.db_dir,
            voyage=arguments.voyage,
            segment=arguments.segment,
        )
    if arguments.command == "pipeline":
        return run_all(
            arguments.synth_dir,
            arguments.calib_dir,
            arguments.report_dir,
            arguments.db_dir,
            seed=arguments.seed,
            image_count=arguments.image_count,
            calibration_count=arguments.calibration_count,
            width=arguments.width,
            height=arguments.height,
        )
    raise BusinessError(f"未知命令: {arguments.command}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        if arguments.command != "history":
            workspace_paths(
                arguments.synth_dir,
                arguments.calib_dir,
                arguments.report_dir,
                arguments.db_dir,
            )
        result = dispatch(arguments)
        output_json = getattr(arguments, "output_json", None)
        if output_json:
            write_json(output_json, result)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return EXIT_OK
    except BusinessError as exc:
        print(f"业务失败: {exc}", file=sys.stderr)
        return exc.exit_code
    except (OSError, ValueError, TypeError) as exc:
        print(f"执行失败: {exc}", file=sys.stderr)
        return 4
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 1
