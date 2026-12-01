"""命令行入口：``python -m assoc_compress`` 或根目录 ``run_pipeline.py``。"""

from __future__ import annotations

import argparse
from dataclasses import replace

from .generator import GeneratorConfig
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="确定性候选关联构建与压缩算子（固定种子生成 + Torch 压缩 + 独立参考核对）"
    )
    parser.add_argument("--seed", type=int, default=20261202, help="生成器固定种子")
    parser.add_argument("--data-dir", default="data", help="合成数据写入目录")
    parser.add_argument("--out-dir", default="outputs", help="压缩表/账本/报告输出目录")
    parser.add_argument("--n-features", type=int, default=48, help="地物行数")
    parser.add_argument("--n-frames", type=int, default=24, help="轨迹帧数")
    parser.add_argument(
        "--n-obs-per-frame",
        type=int,
        nargs=2,
        metavar=("MIN", "MAX"),
        default=None,
        help="每帧观测数量区间，例如 --n-obs-per-frame 6 13",
    )
    parser.add_argument("--default-topk", type=int, default=3, help="默认行保留上限")
    parser.add_argument("--no-summary", action="store_true", help="不打印控制台摘要")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_kwargs: dict[str, object] = {
        "seed": args.seed,
        "n_features": args.n_features,
        "n_frames": args.n_frames,
        "default_topk": args.default_topk,
    }
    if args.n_obs_per_frame is not None:
        config_kwargs["obs_per_frame_min"] = args.n_obs_per_frame[0]
        config_kwargs["obs_per_frame_max"] = args.n_obs_per_frame[1]
    config = GeneratorConfig(**config_kwargs)  # type: ignore[arg-type]
    # 默认的空行/全丢弃/密集/平局特殊行按 48 行设计；当用户缩小地物行数时，
    # 自动裁剪掉越界特殊行，保证小规模运行同样可用。
    n_features = int(args.n_features)
    clipped: dict[str, tuple[int, ...]] = {}
    for key in ("empty_rows", "zero_cap_rows", "dense_rows", "tie_rows"):
        valid = tuple(row for row in getattr(config, key) if row < n_features)
        if valid != getattr(config, key):
            clipped[key] = valid
    if clipped:
        config = replace(config, **clipped)
    report = run_pipeline(
        config=config,
        data_dir=args.data_dir,
        out_dir=args.out_dir,
        print_summary=not args.no_summary,
    )
    return 0 if report.get("overall_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())

