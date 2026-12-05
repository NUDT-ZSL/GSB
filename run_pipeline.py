#!/usr/bin/env python3
"""地热站隔行监测录像修复程序入口。

在工作目录内运行：
    python run_pipeline.py all
或通过 ./run.sh all（自动使用 .venv 的 Python 3.10 + NumPy）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from geotherm.common import load_config  # noqa: E402
from geotherm import pipeline, reporting, synthetic, verify  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description="地热站井下摄像隔行素材：场分离/场序裁定/行序重建/自适应去交错/质量核验/增量重算/诊断视图")
    parser.add_argument("--root", default=str(ROOT), help="工作目录（默认脚本所在目录）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("generate", help="按固定整数种子生成隔行素材清单、配置数据与真值")

    p_run = sub.add_parser("run", help="读取清单与场序配置执行全量修复并写首轮快照")
    p_run.add_argument("--markers", default=None)
    p_run.add_argument("--out", default=None)
    p_run.add_argument("--snapshot", default=None)

    sub.add_parser("revise", help="应用场序标记修订单：局部增量重算 + 修订后全量对照")
    sub.add_parser("compare", help="局部重算与全量重算逐帧比对与归因")

    p_diag = sub.add_parser("diagnostic", help="导出合并诊断视图 CSV/HTML/PNG")
    p_diag.add_argument("--round", default=None, help="使用的轮次目录（默认 round2_local）")

    sub.add_parser("verify", help="按真值执行验收核验并输出报告")
    sub.add_parser("determinism", help="两次独立计算逐元素一致性自检")
    sub.add_parser("all", help="一键端到端：生成→首轮→修订增量→对照→诊断→确定性→核验")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    args.root = str(root)
    cfg = load_config(root)

    if args.cmd == "generate":
        manifest = synthetic.generate_all(root, cfg)
        print(f"[generate] 种子 {cfg['generation_seed']}，生成 {len(manifest['clips'])} 段素材")
        for meta in manifest["clips"]:
            print(f"  - {meta['clip_id']}: {meta['n_frames']} 帧 {meta['height']}x{meta['width']} "
                  f"真值场序={meta['truth_field_order']}")
        return 0

    if args.cmd == "run":
        pipeline.cmd_run(args)
        return 0

    if args.cmd == "revise":
        pipeline.cmd_revise(args)
        return 0

    if args.cmd == "compare":
        pipeline.cmd_compare(args)
        return 0

    if args.cmd == "diagnostic":
        reporting.cmd_diagnostic(args)
        return 0

    if args.cmd == "determinism":
        report = verify.run_determinism(root)
        print(f"[determinism] 两次运行逐元素一致={report['two_runs_elementwise_identical']}")
        return 0 if report["two_runs_elementwise_identical"] else 1

    if args.cmd == "verify":
        ok = verify.run_verify(root)
        print("[verify] 核验", "全部通过" if ok else "存在失败项，见 outputs/reports/verification_report.md")
        return 0 if ok else 1

    if args.cmd == "all":
        print("== 1/6 生成固定种子素材 ==")
        synthetic.generate_all(root, cfg)
        print("== 2/6 首轮全量修复 + 快照 ==")
        pipeline.cmd_run(args)
        print("== 3/6 标记修订 + 局部增量重算 + 全量对照 ==")
        pipeline.cmd_revise(args)
        print("== 4/6 合并诊断视图 ==")
        reporting.cmd_diagnostic(args)
        print("== 5/6 确定性自检 ==")
        det = verify.run_determinism(root)
        print(f"determinism identical={det['two_runs_elementwise_identical']}")
        print("== 6/6 验收核验 ==")
        ok = verify.run_verify(root)
        print("[all] 完成。核验结论：", "PASS" if ok else "FAIL")
        print("报告：outputs/reports/verification_report.md")
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
