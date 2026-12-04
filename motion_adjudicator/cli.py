"""命令行入口：generate / adjudicate / attribute 三条离线命令。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .attribution import attribute_case, render_attribution_report
from .config import load_config
from .errors import AdjudicatorError
from .generator import write_case
from .reporting import render_adjudication_report, write_all_csvs
from .serialize import read_jsonl, write_json
from .storage import write_adjudication_db
from .engine import adjudicate


GENERATE_PARAM_KEYS = (
    "seed",
    "device_count",
    "events_per_device",
    "loss_rate",
    "reorder_depth",
    "ack_loss_rate",
    "reorder_window",
    "rto_initial_ms",
    "rto_min_ms",
    "rto_max_ms",
    "backoff_factor",
    "fast_retransmit_threshold",
    "max_retransmissions",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 run.py",
        description="运动生物力学标记点轨迹回传链路离线裁决台（仅标准库，全程离线）。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"motion-link-adjudicator {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate",
        help="用固定种子生成事件流、注入配置与链路真值",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    generate.add_argument("--output-dir", default="data/demo", help="案例输出目录")
    generate.add_argument("--seed", type=int, default=20261205, help="确定性随机种子")
    generate.add_argument("--devices", dest="device_count", type=int, default=5, help="采集设备数量")
    generate.add_argument("--events-per-device", type=int, default=12, help="每台设备生成事件数")
    generate.add_argument("--loss-rate", type=float, default=0.12, help="背景数据丢包率")
    generate.add_argument("--reorder-depth", type=int, default=4, help="确定性乱序深度参数")
    generate.add_argument("--ack-loss-rate", type=float, default=0.10, help="背景确认丢失率")
    generate.add_argument("--reorder-window", type=int, default=4, help="接收端有限重组窗口大小")
    generate.add_argument("--rto-initial-ms", type=int, default=24, help="RTO 初值（毫秒）")
    generate.add_argument("--rto-min-ms", type=int, default=20, help="RTO 最小界限（毫秒）")
    generate.add_argument("--rto-max-ms", type=int, default=2000, help="RTO 最大界限（毫秒）")
    generate.add_argument("--backoff-factor", type=float, default=2.0, help="超时退避倍数")
    generate.add_argument("--fast-retransmit-threshold", type=int, default=3, help="快速重传重复确认阈值")
    generate.add_argument("--max-retransmissions", type=int, default=4, help="最大重传次数；达到后放弃段")
    generate.set_defaults(func=cmd_generate)

    adjudicate_parser = subparsers.add_parser(
        "adjudicate",
        help="读取案例并按时间推进端状态，写出 CSV/Markdown/SQLite 裁决结果",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    adjudicate_parser.add_argument("--case-dir", required=True, help="generate 输出的案例目录")
    adjudicate_parser.add_argument("--db", required=True, help="SQLite 裁决数据库路径（每次重建）")
    adjudicate_parser.add_argument("--report-dir", default=None, help="CSV/Markdown/JSON 输出目录（默认案例目录/reports）")
    adjudicate_parser.set_defaults(func=cmd_adjudicate)

    attribute_parser = subparsers.add_parser(
        "attribute",
        help="对照 link_truth.jsonl 归因缺失/重复/越界并生成建议",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    attribute_parser.add_argument("--case-dir", required=True, help="案例目录")
    attribute_parser.add_argument("--db", required=True, help="adjudicate 写出的 SQLite 数据库")
    attribute_parser.add_argument("--report", default=None, help="归因 Markdown 输出路径")
    attribute_parser.add_argument("--json-output", default=None, help="归因 JSON 输出路径")
    attribute_parser.set_defaults(func=cmd_attribute)
    return parser


def _generate_params(args: argparse.Namespace) -> dict[str, Any]:
    return {key: getattr(args, key) for key in GENERATE_PARAM_KEYS}


def cmd_generate(args: argparse.Namespace) -> int:
    bundle = write_case(Path(args.output_dir), _generate_params(args))
    config = bundle["config"]
    print(f"[generate] 案例已写入：{bundle['output_dir']}")
    print(f"[generate] seed={config['seed']} events={len(bundle['events'])} truth={len(bundle['truth_rows'])}")
    print("[generate] 覆盖分支：")
    for item in config["scenario_coverage"]:
        print(f"  - {item['device_id']} {item['expected_event_key']} -> {item['branch']}")
    print("[generate] 文件：events.jsonl, injection_config.json, link_truth.jsonl, generation_manifest.json")
    return 0


def cmd_adjudicate(args: argparse.Namespace) -> int:
    case_dir = Path(args.case_dir)
    config = load_config(case_dir)
    events = sorted(read_jsonl(case_dir / "events.jsonl"), key=lambda event: int(event["send_seq"]))
    required_event_keys = {"event_id", "send_seq", "device_id", "device_seq", "segment_id",
                           "payload_bytes", "send_time_ms"}
    for index, event in enumerate(events, start=1):
        missing = required_event_keys - set(event)
        if missing:
            raise AdjudicatorError(f"events.jsonl 第 {index} 行缺少字段：{', '.join(sorted(missing))}", code="E_INPUT", exit_code=3)

    result = adjudicate(events, config)
    report_dir = Path(args.report_dir) if args.report_dir else case_dir / "reports"
    csv_paths = write_all_csvs(result, events, report_dir)
    report_path = report_dir / "adjudication_report.md"
    report_path.write_text(render_adjudication_report(result, config), encoding="utf-8")
    result_json_path = report_dir / "adjudication_result.json"
    write_json(result_json_path, result)
    db_path = write_adjudication_db(result, Path(args.db), events, config, case_dir)

    summary = result["summary"]
    print(f"[adjudicate] 推进终点 t={summary['time_horizon_ms']}ms")
    print(
        f"[adjudicate] 交付={summary['delivered_unique_event_count']}/{summary['event_count']} "
        f"缺失={summary['missing_event_count']} 重复到达={summary['duplicate_arrival_count']} "
        f"越界={summary['out_of_window_count']}"
    )
    print(
        f"[adjudicate] 重传={summary['retransmission_count']} "
        f"(快重传={summary['fast_retransmit_count']}, 超时={summary['timeout_retransmit_count']}) "
        f"放弃段={summary['abandoned_segment_count']}"
    )
    print(f"[adjudicate] SQLite：{db_path}")
    print(f"[adjudicate] 报告：{report_path}")
    print(f"[adjudicate] CSV 清单：{len(csv_paths)} 个文件位于 {report_dir}")
    return 0


def cmd_attribute(args: argparse.Namespace) -> int:
    case_dir = Path(args.case_dir)
    db_path = Path(args.db)
    attribution = attribute_case(case_dir, db_path)
    report_path = Path(args.report) if args.report else case_dir / "reports" / "attribution_report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_attribution_report(attribution), encoding="utf-8")
    json_path = Path(args.json_output) if args.json_output else report_path.parent / "attribution.json"
    write_json(json_path, attribution)

    print(f"[attribute] 归因报告：{report_path}")
    print(f"[attribute] 结构化结果：{json_path}")
    print(f"[attribute] SQLite 归因表：{db_path}")
    core_status = "全部通过" if attribution["verification_passed"] else "存在失败项"
    branch_status = "全部命中" if attribution.get("branch_coverage_passed", True) else "参数对照下部分锚点分支未命中"
    print(f"[attribute] 核心一致性核对：{core_status}；默认分支覆盖：{branch_status}")
    for check in attribution["verification"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"  [{mark}] {check['name']}: {check['detail']}")
    print(f"[attribute] 结论：{attribution['conclusion']}")
    if not attribution["verification_passed"]:
        print("E_VERIFY: 真值核对未全部通过，请查看归因报告中的 FAIL 项", file=sys.stderr)
        return 4
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        exit_code = args.func(args)
        return int(exit_code or 0)
    except AdjudicatorError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return exc.exit_code
    except (FileNotFoundError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"E_RUNTIME: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
