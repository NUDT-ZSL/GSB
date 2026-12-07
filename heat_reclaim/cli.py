"""命令行入口：generate / run / verify / policy-demo / resubmit-demo / ledger / demo。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .generator import DEFAULT_SEED, generate_all
from .incremental import run_incremental, run_policy_evolution_demo, run_resubmit_demo
from .io_utils import InputError
from .ledger import DecisionLedger
from .pipeline import run_pipeline
from .verify import format_console, run_verify


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="heat-reclaim",
        description="区域供热换热站多段上传分片回收裁决内核（仅标准库）",
    )
    parser.add_argument("--version", action="version", version=f"heat-reclaim {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成确定性样本输入（含内嵌基准）")
    p_gen.add_argument("--data-dir", default="data")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)

    p_run = sub.add_parser("run", help="对输入目录执行完整裁决并写出报告")
    p_run.add_argument("--input", required=True, help="输入目录（含 sessions/objects/policies/capacity.json）")
    p_run.add_argument("--output", required=True, help="输出目录")
    p_run.add_argument("--run-id", default=None, help="本次运行编号（默认时间戳）")
    p_run.add_argument("--ledger", default=None, help="台账目录（默认 <output>/ledger）")
    p_run.add_argument("--incremental-state", default=None,
                       help="上一次 state/analysis_state.json；提供则走策略增量合并")

    p_verify = sub.add_parser("verify", help="逐分片基准核对 + 三类样本 + 缺口分支 + 故障定位")
    p_verify.add_argument("--data-dir", default="data")
    p_verify.add_argument("--work-dir", default="output/verify_work")
    p_verify.add_argument("--report", default="output/verify_report.json")
    p_verify.add_argument("--regenerate", action="store_true", help="强制重新生成样本")

    p_pe = sub.add_parser("policy-demo", help="需求6：策略变更增量 vs 整体重算等价演示")
    p_pe.add_argument("--data-dir", default="data")
    p_pe.add_argument("--out", default="output/policy_evolution")

    p_rs = sub.add_parser("resubmit-demo", help="需求7：同会话再次提交的版本台账演示")
    p_rs.add_argument("--data-dir", default="data/resubmit")
    p_rs.add_argument("--out", default="output/resubmit")

    p_ledger = sub.add_parser("ledger", help="回看分片/会话的历史裁决版本")
    p_ledger.add_argument("--ledger", required=True, help="台账目录")
    target = p_ledger.add_mutually_exclusive_group(required=True)
    target.add_argument("--shard", help="分片标识，如 HS-...#p002")
    target.add_argument("--session", help="会话标识")
    p_ledger.add_argument("--version", type=int, default=None, help="只看指定 record_version")

    p_demo = sub.add_parser("demo", help="一键：生成样本 -> 主样本裁决 -> 验收 -> 策略演进 -> 重新提交")
    p_demo.add_argument("--data-dir", default="data")
    p_demo.add_argument("--out", default="output")
    p_demo.add_argument("--seed", type=int, default=DEFAULT_SEED)

    return parser


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_all(args.data_dir, args.seed)
    print(f"已生成样本到 {Path(args.data_dir).resolve()}（seed={args.seed}）")
    _print_json(manifest["main_baseline_summary"])
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.incremental_state:
        result = run_incremental(
            args.input,
            args.output,
            args.incremental_state,
            run_id=args.run_id or "run-incremental",
            ledger_dir=args.ledger,
        )
        info = result["incremental"]
        print(f"增量运行完成（mode={info['mode']}）：输出 {Path(args.output).resolve()}")
        if info["mode"] == "policy_delta":
            print(
                f"受影响重算 {info['recomputed_count']} 分片，复用 {info['reused_count']} 分片；"
                f"变更策略 {[c['policy_id'] + ':' + str(c['old_version']) + '->' + str(c['new_version']) for c in info['policy_changes']['changed']]}"
            )
        _print_json(result["report"]["summary"])
    else:
        report = run_pipeline(
            args.input, args.output, run_id=args.run_id, ledger_dir=args.ledger
        )
        print(f"运行完成（run_id={report['run_id']}）：报告写入 {Path(args.output).resolve()}")
        _print_json(report["summary"])
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = run_verify(
        args.data_dir, args.work_dir, args.report, regenerate=args.regenerate
    )
    print(format_console(report))
    return 0 if report["overall_pass"] else 1


def cmd_policy_demo(args: argparse.Namespace) -> int:
    summary = run_policy_evolution_demo(args.data_dir, args.out)
    print(f"策略演进演示完成：{Path(args.out).resolve()}")
    _print_json(
        {
            "all_consistent": summary["all_consistent"],
            "recomputed_count": summary["incremental"]["recomputed_count"],
            "reused_count": summary["incremental"]["reused_count"],
            "equivalence": summary["equivalence"],
            "artifacts": summary["artifacts"],
        }
    )
    return 0 if summary["all_consistent"] else 1


def cmd_resubmit_demo(args: argparse.Namespace) -> int:
    check = run_resubmit_demo(args.data_dir, args.out)
    print(f"重新提交版本演示完成：{Path(args.out).resolve()}")
    _print_json(check)
    return 0 if check["history_preserved"] else 1


def cmd_ledger(args: argparse.Namespace) -> int:
    ledger = DecisionLedger(args.ledger)
    if args.shard:
        events = ledger.shard_versions(args.shard)
        if args.version is not None:
            events = [e for e in events if e.get("record_version") == args.version]
        if not events:
            print(f"台账中未找到分片 {args.shard} 的裁决记录（ledger={args.ledger}）", file=sys.stderr)
            return 1
        _print_json(events)
        return 0
    events = ledger.session_events(args.session)
    if args.version is not None:
        events = [e for e in events if e.get("record_version") == args.version]
    if not events:
        print(f"台账中未找到会话 {args.session} 的事件（ledger={args.ledger}）", file=sys.stderr)
        return 1
    _print_json(events)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    out = Path(args.out)
    generate_all(data_dir, args.seed)
    print("== 1/4 主样本端到端裁决 ==")
    run_pipeline(data_dir / "sample", out / "sample", run_id="demo-sample-001")
    print("== 2/4 验收自检（含三类样本/缺口/故障定位） ==")
    verify_report = run_verify(data_dir, out / "verify_work", out / "verify_report.json")
    print(format_console(verify_report))
    print("== 3/4 策略变更增量等价演示 ==")
    policy_summary = run_policy_evolution_demo(data_dir, out / "policy_evolution")
    print(f"策略增量等价：{policy_summary['all_consistent']}")
    print("== 4/4 同会话重新提交版本台账演示 ==")
    resubmit = run_resubmit_demo(data_dir / "resubmit", out / "resubmit")
    print(f"版本区分与历史保留：{resubmit['history_preserved']}")
    ok = verify_report["overall_pass"] and policy_summary["all_consistent"] and resubmit["history_preserved"]
    print("\nDEMO", "ALL GREEN" if ok else "HAS FAILURES")
    print(f"输出根目录：{out.resolve()}")
    return 0 if ok else 1


HANDLERS = {
    "generate": cmd_generate,
    "run": cmd_run,
    "verify": cmd_verify,
    "policy-demo": cmd_policy_demo,
    "resubmit-demo": cmd_resubmit_demo,
    "ledger": cmd_ledger,
    "demo": cmd_demo,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return HANDLERS[args.command](args)
    except InputError as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"文件缺失：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:  # pragma: no cover
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
