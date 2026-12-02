"""Command-line entry point: python -m cavity_bench <command>."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import FIXED_SEED, __version__
from .acceptance import format_verify_console, verify_all
from .config import load_config
from .demo import run_demo
from .generator import generate_dataset, load_dataset
from .pipeline import execute_full_run
from .selftest import run_selftest
from .snapshot import version_audit


def _cmd_generate(args: argparse.Namespace) -> int:
    data = generate_dataset(args.data_dir, seed=args.seed, width=args.width, height=args.height)
    print(f"[generate] 已写入 {args.data_dir}")
    print(f"  cavity_gray.png  {data.cavity.shape[1]}x{data.cavity.shape[0]}")
    print(f"  seed={args.seed}")
    for name, digest in data.meta["sha256"].items():
        print(f"  sha256 {name}: {digest[:24]}...")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.tag:
        cfg.tag = args.tag
    data_dir = Path(args.data_dir)
    if not (data_dir / "cavity_gray.png").exists():
        print(f"[run] 数据目录 {data_dir} 缺少样本，先生成固定种子数据...")
        generate_dataset(data_dir, seed=cfg.seed, width=cfg.width, height=cfg.height)
    data = load_dataset(data_dir)
    result, snap, paths = execute_full_run(
        cfg, data, snapshot_root=args.snapshot_root, report_dir=args.report_dir,
        tag=cfg.tag, data_dir=data_dir,
    )
    m = result.metrics
    print(f"[run] 快照已写入 {snap}")
    print(f"[run] 报告: {paths['report_md']}")
    print(f"[run] 边缘梯度保持率={m['edge_gradient_retention']:.4f} "
          f"(阈值≥{m['thresholds']['edge_retention_min']}) "
          f"{'PASS' if m['edge_retention_pass'] else 'FAIL'}")
    print(f"[run] 平坦区放大比={m['flat_noise_amplification']:.4f} "
          f"(阈值≤{m['thresholds']['flat_amp_max']}) "
          f"{'PASS' if m['flat_amp_pass'] else 'FAIL'}")
    print(f"[run] 基线恒等: {'EXACT' if result.identity['exact_match'] else 'MISMATCH'}")
    return 0 if result.report["acceptance"]["pass"] else 3


def _cmd_demo(args: argparse.Namespace) -> int:
    acceptance = run_demo(args.root)
    print(json.dumps({
        "accepted": acceptance["accepted"],
        "verify_accepted": acceptance.get("verify_accepted"),
        "round1_flat_amp": round(acceptance["round1"]["flat_amp"], 4),
        "round2_edge_retention": round(acceptance["round2_final"]["edge_retention"], 4),
        "round2_flat_amp": round(acceptance["round2_final"]["flat_amp"], 4),
        "incremental_exact": acceptance["incremental_equivalence"]["uint8_pixel_exact"],
        "diff_pixels_round_change": acceptance["round_change"]["differing_pixels"],
    }, ensure_ascii=False, indent=2))
    return 0 if acceptance["accepted"] and acceptance.get("verify_accepted") else 4


def _cmd_verify(args: argparse.Namespace) -> int:
    result = verify_all(args.root)
    print(format_verify_console(result))
    return 0 if result["accepted"] else 5


def _cmd_selftest(_args: argparse.Namespace) -> int:
    ok, messages = run_selftest()
    print("\n".join(messages))
    print("=" * 60)
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 6


def _cmd_audit(args: argparse.Namespace) -> int:
    cfg = load_config(args.config) if args.config else None
    if cfg is None:
        from .snapshot import load_snapshot_config
        cfg = load_snapshot_config(args.old_snapshot)
    audit = version_audit(args.old_snapshot, cfg)
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cavity_bench",
        description="腔体灰度图像多级高斯金字塔增强处理台（NumPy + Pillow，本地运行）",
    )
    parser.add_argument("--version", action="version", version=f"cavity-bench {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="用固定种子生成腔体图像/掩码/干净参考")
    p_gen.add_argument("--data-dir", default="data")
    p_gen.add_argument("--seed", type=int, default=FIXED_SEED)
    p_gen.add_argument("--width", type=int, default=320)
    p_gen.add_argument("--height", type=int, default=240)
    p_gen.set_defaults(func=_cmd_generate)

    p_run = sub.add_parser("run", help="按参数文件执行一轮全量处理并写快照/报告")
    p_run.add_argument("--config", required=True, help="参数 JSON（见 configs/）")
    p_run.add_argument("--tag", default=None)
    p_run.add_argument("--data-dir", default="data")
    p_run.add_argument("--snapshot-root", default="snapshots")
    p_run.add_argument("--report-dir", default="reports")
    p_run.set_defaults(func=_cmd_run)

    p_demo = sub.add_parser("demo", help="端到端两轮演示 + 增量等价 + 快照审计 + 验收")
    p_demo.add_argument("--root", default=".")
    p_demo.set_defaults(func=_cmd_demo)

    p_verify = sub.add_parser("verify", help="核对验收指标与增量/全量逐像素一致性")
    p_verify.add_argument("--root", default=".")
    p_verify.set_defaults(func=_cmd_verify)

    p_self = sub.add_parser("selftest", help="内置链路自检")
    p_self.set_defaults(func=_cmd_selftest)

    p_audit = sub.add_parser("audit", help="审计旧快照与当前参数的版本差异")
    p_audit.add_argument("old_snapshot", help="旧快照目录")
    p_audit.add_argument("--config", default=None, help="当前参数 JSON（缺省用快照自带参数）")
    p_audit.set_defaults(func=_cmd_audit)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
