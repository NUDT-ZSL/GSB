"""命令行入口：generate / run / resume / verify / selftest。"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from . import config as C
from .acceptance import print_acceptance_report, run_acceptance_checks
from .persistence import connect, load_all_records, load_settled_rounds
from .pipeline import export_outputs, run_pipeline
from .scenario import (
    build_scenario,
    load_event_stream,
    load_scenario,
    serialize_event_stream,
    write_scenario_files,
)
from .verification import verify_all


def _cmd_generate(args: argparse.Namespace) -> int:
    out_dir = Path(args.out) if args.out else C.DATA_DIR
    scenario = build_scenario(args.seed)
    paths = write_scenario_files(out_dir, scenario)
    print(f"[generate] seed={args.seed} 站点={len(scenario.stations)} "
          f"轮次={len(scenario.rounds)} 事件={len(scenario.events)}")
    print(f"[generate] 事件流: {paths['stream']}")
    print(f"[generate] 场景包: {paths['scenario']}")
    print(f"[generate] SHA256: {paths['hash'].read_text(encoding='utf-8').split()[0]}")
    return 0


def _load_or_build_scenario(args: argparse.Namespace):
    scenario_path = Path(args.scenario) if args.scenario else C.SCENARIO_PATH
    stream_path = Path(args.stream) if args.stream else C.EVENT_STREAM_PATH
    if scenario_path.exists():
        scenario = load_scenario(scenario_path)
        if stream_path.exists():
            on_disk = stream_path.read_bytes()
            canonical = serialize_event_stream(scenario.events)
            if on_disk != canonical:
                print(f"[run] 警告：{stream_path} 与 scenario.json 内事件的规范化流不一致，"
                      f"以 scenario.json 为准重新写出事件流", file=sys.stderr)
                stream_path.write_bytes(canonical)
        else:
            stream_path.write_bytes(serialize_event_stream(scenario.events))
        # 后续阶段统一从规范化事件流文件反序列化消费，确保事件流是唯一输入源。
        consumed_events = load_event_stream(stream_path)
        if serialize_event_stream(consumed_events) != serialize_event_stream(scenario.events):
            raise RuntimeError("事件流反序列化后与场景内嵌事件不一致")
        return dataclasses.replace(scenario, events=consumed_events)
    print(f"[run] 未找到 {scenario_path}，使用种子 {args.seed} 现场生成场景")
    scenario = build_scenario(args.seed)
    write_scenario_files(C.DATA_DIR, scenario)
    return scenario


def _cmd_run(args: argparse.Namespace) -> int:
    scenario = _load_or_build_scenario(args)
    db_path = Path(args.db) if args.db else C.DB_PATH
    output_dir = Path(args.output) if args.output else C.OUTPUT_DIR

    result = run_pipeline(
        scenario, db_path, output_dir,
        resume=args.resume,
        stop_after=args.stop_after,
        export=True,
    )
    if not result.complete:
        print(f"[run] 已在第 {result.stopped_after} 轮后中断并提交快照：{db_path}")
        print(f"[run] 已结算轮次记录数={len(result.records)}；使用 `python main.py run --resume` 续算")
        return 0

    verification = result.verification or {}
    summary_path = result.output_paths.get("summary")
    print(f"[run] 完成 {len(result.records)} 轮；数据库：{db_path}")
    print(f"[run] 产物目录：{output_dir}")
    for key, path in result.output_paths.items():
        print(f"[run]   - {key}: {path}")
    print(f"[run] 独立核验全部通过：{verification.get('all_rounds_verified')}；"
          f"异常数={verification.get('anomaly_count')}")
    if summary_path and summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        print(f"[run] 账目守恒轮次={summary['conservation_rounds_ok']}/{summary['round_count']}；"
              f"对账不平字节={summary['totals']['unreconciled_bytes']}；"
              f"空聚合轮次={summary['empty_aggregation_rounds']}")
    return 0 if verification.get("all_rounds_verified") else 2


def _cmd_verify(args: argparse.Namespace) -> int:
    scenario_path = Path(args.scenario) if args.scenario else C.SCENARIO_PATH
    db_path = Path(args.db) if args.db else C.DB_PATH
    output_dir = Path(args.output) if args.output else C.OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    if db_path.exists():
        conn = connect(db_path)
        try:
            records = load_all_records(conn)
            settled = load_settled_rounds(conn)
        finally:
            conn.close()
        source = f"SQLite {db_path}（已结算 {len(settled)} 轮）"
    else:
        records_path = output_dir / "round_records.json"
        if not records_path.exists():
            print(f"[verify] 既无数据库 {db_path} 也无 {records_path}，请先运行 run")
            return 1
        records = json.loads(records_path.read_text(encoding="utf-8"))
        source = f"快照导出 {records_path}"

    scenario = load_scenario(scenario_path) if scenario_path.exists() else build_scenario(C.SEED)
    stations_dict = [s.__dict__ for s in scenario.stations]
    report = verify_all(records, stations_dict)
    report_path = output_dir / "verification_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats_path = output_dir / "station_inclusion_stats.json"
    stats_path.write_text(
        json.dumps({"station_stats": report["station_inclusion_stats"],
                    "tier_summary": report["tier_inclusion_summary"]},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"[verify] 数据源：{source}")
    print(f"[verify] 轮次={report['round_count']} 全部一致={report['all_rounds_verified']} "
          f"异常={report['anomaly_count']} 最大内核误差={report['max_kernel_vs_independent_abs_err']:.3e}")
    for tier in report["tier_inclusion_summary"]:
        print(f"[verify] 梯队 {tier['tier_label']:<4} 平均纳入比例 "
              f"{tier['avg_inclusion_ratio']:.3f}（区间 "
              f"{tier['min_station_inclusion_ratio']:.3f}~{tier['max_station_inclusion_ratio']:.3f}）")
    print(f"[verify] 报告：{report_path}")
    return 0 if report["all_rounds_verified"] else 3


def _cmd_selftest(_args: argparse.Namespace) -> int:
    report = run_acceptance_checks(write_report=True)
    print_acceptance_report(report)
    return 0 if report["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="海洋观测网络夜间训练协调：确定性上报、预算编排、加权聚合、容错裁决、SQLite 续算与独立核验",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成场景与规范化事件流")
    p_gen.add_argument("--seed", type=int, default=C.SEED)
    p_gen.add_argument("--out", type=str, default=None, help="输出目录（默认 data/）")
    p_gen.set_defaults(func=_cmd_generate)

    p_run = sub.add_parser("run", help="运行逐轮流水线（默认全新运行）")
    p_run.add_argument("--seed", type=int, default=C.SEED)
    p_run.add_argument("--resume", action="store_true", help="从 SQLite 最近快照续算")
    p_run.add_argument("--stop-after", type=int, default=None,
                       help="本次最多新处理 N 轮后中断并提交快照")
    p_run.add_argument("--db", type=str, default=None)
    p_run.add_argument("--output", type=str, default=None)
    p_run.add_argument("--scenario", type=str, default=None)
    p_run.add_argument("--stream", type=str, default=None)
    p_run.set_defaults(func=_cmd_run)

    p_verify = sub.add_parser("verify", help="独立加权聚合核算与浮标纳入统计")
    p_verify.add_argument("--db", type=str, default=None)
    p_verify.add_argument("--output", type=str, default=None)
    p_verify.add_argument("--scenario", type=str, default=None)
    p_verify.set_defaults(func=_cmd_verify)

    p_self = sub.add_parser("selftest", help="运行验收自检（构造样本/守恒/续算一致性）")
    p_self.set_defaults(func=_cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
