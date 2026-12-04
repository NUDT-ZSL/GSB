"""命令行入口：generate / run / batch / incremental / verify / all。"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from .config import PipelineConfig
from .generator import generate_dataset
from .runner import run_all, run_incremental_demo, run_selftests
from .batch import run_batch
from .pipeline import process_sample


DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _config_from_args(args: argparse.Namespace) -> PipelineConfig:
    config = PipelineConfig()
    if getattr(args, "bandwidth", None) is not None:
        config.notch_bandwidth_bins = float(args.bandwidth)
    if getattr(args, "harmonics", None):
        config.harmonic_orders = tuple(int(v) for v in args.harmonics.split(",") if v.strip())
    if getattr(args, "residual_tol", None) is not None:
        config.residual_tol_gray = float(args.residual_tol)
    if getattr(args, "patch", None) is not None:
        config.inpaint_patch = int(args.patch)
    if getattr(args, "stride", None) is not None:
        config.inpaint_stride = int(args.stride)
    if getattr(args, "seed", None) is not None:
        config.master_seed = int(args.seed)
    if getattr(args, "size", None) is not None:
        config.size = int(args.size)
    return config


def _add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--root", default=DEFAULT_ROOT, help="项目根目录（默认脚本所在项目）")
    sub.add_argument("--seed", type=int, default=None, help="固定种子（默认 20261205）")
    sub.add_argument("--size", type=int, default=None, help="样本边长像素（默认 512）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fabric_cli",
        description="织物布面周期性斜条纹检测、陷波去条纹、块匹配修补与参考比对工具链")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_gen = subparsers.add_parser("generate", help="用固定种子生成器产出样本到 data/")
    _add_common(p_gen)

    p_run = subparsers.add_parser("run", help="对单个样本目录跑完整链路")
    _add_common(p_run)
    p_run.add_argument("--sample", default=None, help="样本目录（默认 <root>/data/primary）")
    p_run.add_argument("--out", default=None, help="输出目录（默认 <root>/outputs/primary）")
    p_run.add_argument("--bandwidth", type=float, default=None, help="陷波半径（bins）")
    p_run.add_argument("--harmonics", default=None, help="谐波阶数，逗号分隔，如 1,2,3")
    p_run.add_argument("--residual-tol", type=float, default=None, help="残留幅值阈值（gray）")
    p_run.add_argument("--patch", type=int, default=None, help="块匹配patch边长")
    p_run.add_argument("--stride", type=int, default=None, help="块匹配步长")
    p_run.add_argument("--no-inpaint", action="store_true", help="只做到去条纹与残留核查")

    p_batch = subparsers.add_parser("batch", help="多周期/方向批次检测对照")
    _add_common(p_batch)
    p_batch.add_argument("--out-name", default="batch")

    p_inc = subparsers.add_parser("incremental", help="增量重算 vs 全量对照演示")
    _add_common(p_inc)

    p_verify = subparsers.add_parser("verify", help="运行全部链路并输出验收报告（失败返回非零）")
    _add_common(p_verify)

    p_all = subparsers.add_parser("all", help="生成样本+主链路+批次+增量+自检+验收")
    _add_common(p_all)

    p_selftest = subparsers.add_parser("selftest", help="失败标记判定与单元测试自检")
    _add_common(p_selftest)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    config = _config_from_args(args)

    if args.command == "generate":
        manifest = generate_dataset(root, master_seed=config.master_seed, size=config.size)
        print(f"[generate] 主样本 + {len(manifest['batch'])} 个批次样本已写入 {os.path.join(root, 'data')}")
        return 0

    if args.command == "run":
        sample_dir = args.sample or os.path.join(root, "data", "primary")
        out_dir = args.out or os.path.join(root, "outputs", "primary")
        chain = process_sample(sample_dir, out_dir, config, run_inpaint=not args.no_inpaint)
        report = chain["report"]
        print(f"[run] 输出目录：{out_dir}")
        print(f"[run] 主峰 T={report['main_peak']['period_px']:.4f}px "
              f"alpha={report['main_peak']['angle_deg']:.4f}° "
              f"坐标={report['main_peak']['shifted_coord_yx']}")
        for check in report["overall_checks"]:
            print(f"  {'✅' if check['passed'] else '❌'} {check['name']}: {check['detail']}")
        return 0 if report["overall_passed"] else 2

    if args.command == "batch":
        report = run_batch(root, config, out_name=args.out_name)
        return 0 if report["all_pass"] else 2

    if args.command == "incremental":
        report = run_incremental_demo(root, config)
        return 0 if report["all_consistent"] else 2

    if args.command == "selftest":
        report = run_selftests(config)
        from .imaging import save_json
        out_dir = ensure_dir(os.path.join(root, "outputs"))
        save_json(report, os.path.join(out_dir, "selftest_report.json"))
        print(f"[selftest] all_passed={report['all_selfchecks_passed']}")
        return 0 if report["all_selfchecks_passed"] else 2

    if args.command in ("verify", "all"):
        verification = run_all(root, config)
        return 0 if verification["passed"] else 3

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
