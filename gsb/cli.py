"""命令行入口：generate / run / compare / reestimate / verify。"""

from __future__ import annotations
import argparse
import json
import os
import sys
from typing import List, Optional

from . import __version__
from .compare import compare_outputs
from .engine import run_pipeline
from .generator import generate
from .io_utils import write_json


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate(args.root, seed=args.seed)
    total = sum(f["records"] for b in manifest["batches"].values()
                for f in b["files"].values())
    _print_json({"ok": True, "version": __version__, "data_dir": os.path.join(args.root, "data"),
                  "seed": args.seed, "total_lines": total,
                  "batches": list(manifest["batches"])})
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    summary = run_pipeline(data=args.data, batch=args.batch, state_dir=args.state,
                           out_dir=args.out, resolve_enabled=not args.no_resolve)
    _print_json({"ok": True, "out_dir": os.path.abspath(args.out),
                 "totals": summary["totals"], "invariants": summary["invariants"]})
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    report = compare_outputs(args.dir_a, args.dir_b)
    _print_json(report)
    return 0 if report["identical"] else 2


def cmd_reestimate(args: argparse.Namespace) -> int:
    """重估入口：重新执行锚点稳健估计 + 单来源偏差重估消解并刷新报告。"""
    summary = run_pipeline(data=args.data, batch=args.batch, state_dir=args.state,
                           out_dir=args.out, resolve_enabled=True)
    report_path = os.path.join(args.out, "reestimate_report.json")
    report = json.load(open(report_path, encoding="utf-8"))
    _print_json({"ok": True, "reestimate": {
        "items": len(report["items"]),
        "resolvable": sum(1 for i in report["items"]
                          if i["resolvable_by_single_source_reestimation"]),
        "manual": sum(1 for i in report["items"]
                      if not i["resolvable_by_single_source_reestimation"]),
    }, "totals": summary["totals"]})
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .verify import run_verification

    report = run_verification(args.root, workdir=args.workdir)
    write_json(os.path.join(args.workdir, "verify_report.json"), report)
    _print_json({"passed": report["passed"], "checks_total": len(report["checks"]),
                 "checks_passed": sum(1 for c in report["checks"] if c["passed"]),
                 "report": os.path.join(args.workdir, "verify_report.json")})
    if not report["passed"]:
        for check in report["checks"]:
            if not check["passed"]:
                print(f"[FAIL] {check['name']}: {check['detail']}", file=sys.stderr)
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gsb",
                                     description="GSB 地面保障时钟归一与因果判定内核（纯标准库）")
    parser.add_argument("--version", action="version", version=f"gsb {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="运行固定种子样本生成器，产出 data/ 三类文件与真值")
    p_gen.add_argument("--root", default=os.getcwd(), help="工作区根目录")
    p_gen.add_argument("--seed", type=int, default=20261202)
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="整批或增量运行归一/判定/重估并写出结果")
    src = p_run.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", help="包含 batch_* 子目录的数据根目录（整批重跑）")
    src.add_argument("--batch", help="单个批次目录（增量追加）")
    p_run.add_argument("--state", help="增量状态目录（持久化已摄入记录与偏差缓存）")
    p_run.add_argument("--out", required=True, help="输出目录")
    p_run.add_argument("--no-resolve", action="store_true", help="跳过冲突重估消解")
    p_run.set_defaults(func=cmd_run)

    p_cmp = sub.add_parser("compare", help="逐项比对两次输出目录")
    p_cmp.add_argument("dir_a")
    p_cmp.add_argument("dir_b")
    p_cmp.set_defaults(func=cmd_compare)

    p_re = sub.add_parser("reestimate", help="重估样本：重跑单来源偏差消解并输出报告")
    re_src = p_re.add_mutually_exclusive_group(required=True)
    re_src.add_argument("--data")
    re_src.add_argument("--batch")
    p_re.add_argument("--state")
    p_re.add_argument("--out", required=True)
    p_re.set_defaults(func=cmd_reestimate)

    p_ver = sub.add_parser("verify", help="依据内嵌真值执行完整验收")
    p_ver.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       help="工作区根目录（含 data/）")
    p_ver.add_argument("--workdir", default=None, help="验收工作目录")
    p_ver.set_defaults(func=cmd_verify)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "verify" and not args.workdir:
        args.workdir = os.path.join(args.root, "artifacts", "verify_runs")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
