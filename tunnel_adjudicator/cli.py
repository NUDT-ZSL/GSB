"""命令行入口。"""

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from .config import ConfigError, load_config
from .pipeline import canonical_json, run_pipeline
from .server import serve


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cmd_generate(args) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    report = run_pipeline(config, args.output_dir)
    summary = {
        "run_id": report["run_id"],
        "generation_summary": report["generation_summary"],
        "recommendation_count": len(report["recommendations"]),
        "artifacts": report["artifacts"],
    }
    print(canonical_json(summary))
    return 0


def cmd_verify(args) -> int:
    config = load_config(args.config)
    output = Path(args.output_dir)
    first_events = output / "events.json"
    first_report = output / "report.json"
    if not first_events.exists() or not first_report.exists():
        print("未找到既有产物，请先执行 generate", file=sys.stderr)
        return 2
    expected_events = _file_sha256(first_events)
    expected_report = _file_sha256(first_report)

    with tempfile.TemporaryDirectory(prefix="adjudicator-verify-") as tmp:
        rerun = run_pipeline(config, tmp)
        actual_events = _file_sha256(Path(rerun["artifacts"]["events_path"]))
        actual_report = _file_sha256(Path(rerun["artifacts"]["report_path"]))

    result = {
        "events_byte_identical": expected_events == actual_events,
        "report_byte_identical": expected_report == actual_report,
        "events_sha256": actual_events,
        "report_sha256": actual_report,
    }
    print(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False))
    return 0 if result["events_byte_identical"] and result["report_byte_identical"] else 1


def cmd_serve(args) -> int:
    db_path = Path(args.output_dir) / "adjudicator.db"
    if not db_path.exists():
        print(f"数据库不存在: {db_path}，请先执行 generate", file=sys.stderr)
        return 2
    print(f"只读查询服务监听 http://{args.host}:{args.port}（Ctrl+C 退出）")
    serve(str(db_path), args.host, args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="隧道巡检回传离线裁决台")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成确定性样本并完成分解、归因与入库")
    gen.add_argument("--config", required=True, help="本地 JSON 配置路径")
    gen.add_argument("--output-dir", default="out", help="产物目录")
    gen.set_defaults(func=cmd_generate)

    verify = sub.add_parser("verify", help="复跑并校验产物逐字节一致")
    verify.add_argument("--config", required=True)
    verify.add_argument("--output-dir", default="out")
    verify.set_defaults(func=cmd_verify)

    server = sub.add_parser("serve", help="启动只读 HTTP 查询服务")
    server.add_argument("--config", default=None, help="保留参数，服务直接读取产物数据库")
    server.add_argument("--output-dir", default="out")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8080)
    server.set_defaults(func=cmd_serve)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
