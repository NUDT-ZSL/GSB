"""本地 JSON 命令行入口：validate / generate / replay / query / report。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .artifacts import load_json
from .config import ConfigValidationError, validate_only
from .errors import ReplayStateError
from .generator import generate_requests, write_payload
from .pipeline import execute_replay
from .query import run_query

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "replay_config.json"
DEFAULT_OUT_DIR = PROJECT_ROOT / "outputs"


def _print_json(obj: dict | list, stream=sys.stdout) -> None:
    json.dump(obj, stream, ensure_ascii=False, indent=2)
    stream.write("\n")


def _add_config_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(DEFAULT_CONFIG),
                        help=f"主配置 JSON 路径（默认 {DEFAULT_CONFIG}）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preview_replay",
        description="包装制版平台预览服务影子回放：确定性负载、染色路由、注入熔断、隔离判定、容量瓶颈与双版本比对")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="启动校验配置与注入脚本，失败则拒绝启动")
    _add_config_arg(p_validate)

    p_generate = sub.add_parser("generate", help="按固定种子生成请求负载 JSON")
    _add_config_arg(p_generate)
    p_generate.add_argument("--out", default=str(DEFAULT_OUT_DIR / "requests.json"),
                            help="负载输出路径（默认 outputs/requests.json）")
    p_generate.add_argument("--seed", type=int, default=None,
                            help="覆盖配置中的种子（仅用于确定性核对）")

    p_replay = sub.add_parser("replay", help="生成负载并执行影子/基线回放与全部分析")
    _add_config_arg(p_replay)
    p_replay.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR),
                          help=f"产物目录（默认 {DEFAULT_OUT_DIR}）")
    p_replay.add_argument("--mode", choices=["both", "shadow", "baseline"], default="both",
                          help="both=影子+基线全量（默认）；shadow/baseline=单次独立回放")
    p_replay.add_argument("--requests", default=None,
                          help="使用已生成的 requests.json 作为输入（默认按配置种子重新生成）")
    p_replay.add_argument("--strict-gates", action="store_true",
                          help="放行门禁非 GO 时以退出码 3 结束")

    p_query = sub.add_parser("query", help="诊断视图：按请求标识/渠道/实例查询记录")
    p_query.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="回放产物目录")
    p_query.add_argument("--request-id", default=None, help="请求标识，如 REQ-PROBE-PROD-01")
    p_query.add_argument("--channel", default=None, help="客户渠道标签，如 channel_south_print")
    p_query.add_argument("--instance", default=None, help="实例 id，如 shadow-b")
    p_query.add_argument("--view", choices=["all", "landing", "traces", "violations",
                                             "results", "diff", "summary"], default="all")
    p_query.add_argument("--out", default=None, help="将查询结果写入文件而非标准输出")

    p_report = sub.add_parser("report", help="输出放行汇总报告 report.json")
    p_report.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="回放产物目录")
    p_report.add_argument("--md", action="store_true", help="输出 summary.md 文本路径内容")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            _print_json(validate_only(args.config))
            return 0

        if args.command == "generate":
            from .config import load_config

            loaded = load_config(args.config)
            config = loaded.config
            if args.seed is not None:
                config["seed"] = args.seed
            requests = generate_requests(config)
            out_path = write_payload(args.out, requests, int(config["seed"]))
            _print_json({"ok": True, "command": "generate", "out": str(out_path),
                         "seed": int(config["seed"]), "count": len(requests)})
            return 0

        if args.command == "replay":
            requests = None
            if args.requests:
                from .generator import load_requests

                requests = load_requests(args.requests)
            summary = execute_replay(args.config, args.out_dir, mode=args.mode, requests=requests)
            report = summary["report"]
            output = {
                "ok": True,
                "command": "replay",
                "mode": summary["mode"],
                "out_dir": summary["out_dir"],
                "seed": summary["seed"],
                "request_count": summary["request_count"],
                "trace_count": summary["trace_count"],
                "violation_summary": summary["violation_summary"] or None,
                "diff_summary": summary["diff_summary"],
                "capacity_bottleneck": (
                    {"instance": summary["capacity_bottleneck"]["instance"],
                     "window_start_ms": summary["capacity_bottleneck"]["window_start_ms"],
                     "window_end_ms": summary["capacity_bottleneck"]["window_end_ms"]}
                    if summary["capacity_bottleneck"] else None),
                "release_decision": report["release_decision"] if report else None,
                "release_decision_label": report["release_decision_label"] if report else None,
                "artifacts": sorted(p.name for p in Path(summary["out_dir"]).glob("*.json"))
                + (["summary.md"] if report else []),
            }
            _print_json(output)
            if args.strict_gates and report is not None and report["release_decision"] != "GO":
                return 3
            return 0

        if args.command == "query":
            result = run_query(args.out_dir, request_id=args.request_id,
                               channel=args.channel, instance=args.instance, view=args.view)
            if not result.get("ok", True):
                _print_json(result, stream=sys.stderr)
                return 2
            if args.out:
                from .artifacts import write_json

                write_json(args.out, result)
                print(json.dumps({"ok": True, "out": args.out}, ensure_ascii=False))
            else:
                _print_json(result)
            return 0

        if args.command == "report":
            if args.md:
                md_path = Path(args.out_dir) / "summary.md"
                if not md_path.exists():
                    raise ReplayStateError(f"缺少 {md_path}，请先运行 replay")
                sys.stdout.write(md_path.read_text(encoding="utf-8"))
                return 0
            report_path = Path(args.out_dir) / "report.json"
            if not report_path.exists():
                raise ReplayStateError(f"缺少 {report_path}，请先运行 replay")
            _print_json(load_json(report_path))
            return 0

    except ConfigValidationError as exc:
        _print_json(exc.to_dict(), stream=sys.stderr)
        return 2
    except (FileNotFoundError, ReplayStateError, ValueError) as exc:
        _print_json({"ok": False, "error": type(exc).__name__, "message": str(exc)},
                    stream=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
