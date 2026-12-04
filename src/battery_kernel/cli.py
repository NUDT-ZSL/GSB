"""命令行入口：generate / run / resume / replay / verify / all。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .codes import BusinessError, VERIFY_FAILED
from .generator import DEFAULT_MASTER_SEED, byte_reproduction_check, generate_workspace
from .pipeline import (
    resume_from_checkpoint,
    run_all,
    run_replay_comparison,
    run_scenario,
)
from .verify import verify_all
from .workspace import write_json


def _add_workspace_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", default="workspace",
                        help="工作区目录（含 scenarios/<name>/ 清单与样本）")
    parser.add_argument("--output", default="output", help="输出目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="battery_kernel",
        description="电池试验平台多通道预取与梯度桶通信重叠确定性内核",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="用固定种子生成工作区样本/清单/配置/事件")
    p_gen.add_argument("--workspace", default="workspace")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_MASTER_SEED)
    p_gen.add_argument("--scenario", action="append", default=None,
                       help="仅生成指定场景（可多次给出）；默认全部四个场景")
    p_gen.add_argument("--byte-repro", action="store_true",
                       help="生成后再生成一份孪生目录并逐字节比对")
    p_gen.add_argument("--output", default="output")

    p_run = sub.add_parser("run", help="运行单个场景内核并写出逐训练步账目")
    _add_workspace_output(p_run)
    p_run.add_argument("--scenario", required=True)
    p_run.add_argument("--out", default=None, help="产物目录（默认 <output>/<scenario>）")
    p_run.add_argument("--checkpoint", default=None, help="中断时检查点写出路径")
    p_run.add_argument("--use-config-interrupt", action="store_true",
                       help="按 config.interrupt 声明在落点中断并写检查点")

    p_resume = sub.add_parser("resume", help="校验检查点并从中断点续训")
    _add_workspace_output(p_resume)
    p_resume.add_argument("--scenario", required=True)
    p_resume.add_argument("--checkpoint", required=True)
    p_resume.add_argument("--out", default=None)

    p_replay = sub.add_parser("replay", help="相同输入重放并与首轮逐训练步比对")
    _add_workspace_output(p_replay)
    p_replay.add_argument("--scenario", required=True)

    p_verify = sub.add_parser("verify", help="执行全部验收核对并生成报告")
    _add_workspace_output(p_verify)

    p_all = sub.add_parser("all", help="生成 -> 四场景运行 -> 重放 -> 中断续训 -> 验收")
    _add_workspace_output(p_all)
    p_all.add_argument("--no-generate", action="store_true",
                       help="复用已有工作区文件，不重新生成")
    p_all.add_argument("--seed", type=int, default=DEFAULT_MASTER_SEED,
                       help="主种子（默认 20261205，场景种子确定性派生）")

    return parser


def _print_json(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = Path(args.workspace)
    output = Path(args.output)

    try:
        if args.command == "generate":
            meta = generate_workspace(workspace, scenarios=args.scenario,
                                      master_seed=args.seed)
            print(f"[generate] 主种子 {args.seed} "
                  f"生成 {len(meta['scenarios'])} 个场景到 {workspace.resolve()}")
            for item in meta["scenarios"]:
                print(f"  - {item['scenario']}: seed={item['seed']} files={len(item['files'])}")
            if args.byte_repro:
                repro = byte_reproduction_check(workspace, master_seed=args.seed)
                output.mkdir(parents=True, exist_ok=True)
                write_json(output / "generator_byte_repro.json", repro)
                print(f"[generate] 逐字节复现: {'MATCH' if repro['match'] else 'MISMATCH'} "
                      f"({repro['compared_files']} 文件)")
                if not repro["match"]:
                    return 2
            return 0

        if args.command == "run":
            out_dir = Path(args.out) if args.out else output / args.scenario
            run = run_scenario(
                workspace, args.scenario, out_dir,
                use_config_interrupt=args.use_config_interrupt,
                checkpoint_path=args.checkpoint,
            )
            print(f"[run] {args.scenario} stop={run.result['stop_reason']} "
                  f"steps={len(run.records)} -> {out_dir.resolve()}")
            print(f"[run] 平均命中率={run.summary['mean_prefetch_hit_rate']:.4f} "
                  f"平均通信重叠占比={run.summary['mean_overlap_ratio_vs_comm']:.4f} "
                  f"背压暂停={run.summary['events']['backpressure_pause']}")
            if run.result["stop_reason"] == "interrupt":
                print(f"[run] 中断点={run.result['interrupt_point']}")
            return 0

        if args.command == "resume":
            out_dir = Path(args.out) if args.out else output / args.scenario / "resume"
            report = resume_from_checkpoint(workspace, args.scenario,
                                            args.checkpoint, out_dir)
            print(f"[resume] OK -> {out_dir.resolve()}")
            print(f"[resume] 新增步={[r['step_index'] for r in report['records']]} "
                  f"cursor={report['result']['consume_cursor']}")
            return 0

        if args.command == "replay":
            report = run_replay_comparison(workspace, args.scenario, output)
            print(f"[replay] {args.scenario} match={report['match']}")
            if not report["match"]:
                _print_json(report["comparison"]["first_deviation"])
                return 2
            return 0

        if args.command == "verify":
            report = verify_all(workspace, output)
            print(f"[verify] {report['passed_count']}/{report['check_count']} 检查通过")
            for check in report["checks"]:
                if not check["passed"]:
                    print(f"  FAIL {check['id']} {check['name']}: {json.dumps(check['detail'], ensure_ascii=False)[:500]}")
            print(f"[verify] 报告: {(output / 'VERIFICATION_REPORT.md').resolve()}")
            return 0 if report["passed"] else 2

        if args.command == "all":
            master = run_all(workspace, output, generate=not args.no_generate,
                             master_seed=args.seed)
            print("[all] 生成与四场景运行、重放、中断续训完成")
            print(f"[all] 生成器逐字节复现: {master['generator_byte_repro_match']}")
            print(f"[all] 重放一致: {master['replay_matches']}")
            print(f"[all] 中断续训一致: {master['interrupt_resume_match']}")
            report = verify_all(workspace, output)
            print(f"[all] 验收 {report['passed_count']}/{report['check_count']} 通过")
            print(f"[all] 总报告: {(output / 'VERIFICATION_REPORT.md').resolve()}")
            if not report["passed"]:
                failed = [c["id"] for c in report["checks"] if not c["passed"]]
                print(f"[all] 失败检查: {failed}", file=sys.stderr)
                return 2
            return 0

    except BusinessError as exc:
        print(f"BUSINESS_CODE={exc.code}", file=sys.stderr)
        print(f"ERROR={exc.message}", file=sys.stderr)
        if exc.details:
            print(f"DETAILS={json.dumps(exc.details, ensure_ascii=False, sort_keys=True)}",
                  file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"BUSINESS_CODE=INPUT_FILE_MISSING", file=sys.stderr)
        print(f"ERROR={exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
