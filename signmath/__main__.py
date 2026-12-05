"""可执行模块入口：python -m signmath [run|check]。

run   执行一次核验流水线（基线运行或带修订的重排运行）；
check 仅做固定种子的字节级确定性核对。
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import DEFAULT_RULES, bottom_anchored_rules
from .datasynth import DEFAULT_SEED, SegmentConfig
from .pipeline import determinism_check, run_pipeline


def _parse_revision(text: str) -> tuple[int, SegmentConfig]:
    # 形如 2:小号:远景机位
    parts = text.split(":")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"修订参数格式应为 片段序号:字号档:视角档，实际为 {text!r}"
        )
    index_text, font_name, view_name = parts
    return int(index_text), SegmentConfig(font_name.strip(), view_name.strip())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m signmath",
        description="手语教学视频字幕遮挡与视线跳变本地核验程序",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="执行核验流水线")
    run.add_argument("--out", default="output", help="输出根目录")
    run.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子")
    run.add_argument(
        "--revise",
        type=_parse_revision,
        action="append",
        default=[],
        help="修订片段，格式 片段序号:字号档:视角档，可重复给出",
    )
    run.add_argument(
        "--local-index",
        type=int,
        default=None,
        help="局部重排中心片段序号，缺省取第一个修订片段",
    )
    run.add_argument(
        "--mode",
        choices=("bottom", "all"),
        default="bottom",
        help="bottom=固定底部字幕条（默认，复现家长复看成片）；all=全部安全位置",
    )

    check = sub.add_parser("check", help="固定种子字节级确定性核对")
    check.add_argument("--seed", type=int, default=DEFAULT_SEED)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        result = determinism_check(args.seed)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if all(
            result[key]
            for key in (
                "frames_byte_identical",
                "background_byte_identical",
                "truth_rect_identical",
            )
        ) else 1

    revisions = dict(args.revise)
    revised_index = args.local_index
    if revisions and revised_index is None:
        revised_index = min(revisions)

    artifacts = run_pipeline(
        output_root=args.out,
        seed=args.seed,
        revisions=revisions or None,
        revised_index=revised_index,
        rules=bottom_anchored_rules() if args.mode == "bottom" else DEFAULT_RULES,
    )

    print(f"种子: {args.seed}")
    print(f"快照目录: {artifacts.snapshot_path}")
    print(f"核验报告: {artifacts.report_path}")
    print(f"证据摘要: {artifacts.summary_path}")
    print(
        f"定位核对: 最小交并比 {artifacts.detection_report['min_iou']:.3f}，"
        f"越界帧 {artifacts.detection_report['out_of_tolerance_frames']}"
    )
    print(
        "局部/全量重排: "
        + ("一致" if artifacts.comparison.consistent else "存在差异（见报告）")
    )
    for index in sorted(artifacts.verdicts):
        verdict = artifacts.verdicts[index]
        status = "达标" if verdict.passed else "不达标"
        print(
            f"  片段 {index}《{verdict.label}》: {status}，"
            f"位置={verdict.best_slot_name}，"
            f"重叠={verdict.overlap_ratio:.3f}，"
            f"跳变={verdict.gaze_jump_deg:.3f}°，"
            f"不达标帧={[f.frame_index for f in verdict.failing_frames]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
