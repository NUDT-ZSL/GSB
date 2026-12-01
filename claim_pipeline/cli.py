"""命令行入口：run（跑流水线并落盘）与 serve（启动本地服务）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import BusinessError
from .io_utils import load_json
from .pipeline import analyze, export_result

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = PROJECT_ROOT / "data" / "samples_claims.json"
DEFAULT_CONFIG = PROJECT_ROOT / "data" / "sampling_config.json"
DEFAULT_OUTDIR = PROJECT_ROOT / "output"


def _print_business_error(exc: BusinessError) -> None:
    payload = {"ok": False, "error_code": exc.code, "message": exc.message}
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)


def cmd_run(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest) if args.manifest else DEFAULT_MANIFEST
    config_path = Path(args.config) if args.config else DEFAULT_CONFIG
    outdir = Path(args.outdir) if args.outdir else DEFAULT_OUTDIR

    manifest = load_json(manifest_path)
    config = load_json(config_path)
    result = analyze(
        manifest,
        config,
        manifest_path=str(manifest_path),
        config_path=str(config_path),
    )
    paths = export_result(result, outdir)

    summary = result["summary"]
    print("=" * 72)
    print("理赔单证样本体检完成")
    print(f"  样本记录总数        : {summary['total_records']}")
    print(f"  有效样本 / 跳过坏样本: {summary['valid_samples']} / {summary['skipped_samples']}")
    print(f"  重复组(>=2) / 独立样本: {summary['duplicate_group_count']} / {summary['independent_sample_count']}")
    print(f"  去重后保留 / 剔除冗余 : {summary['retained_samples']} / {summary['removed_samples']}")
    report = result["comparison_report"]["highlights"]
    print(
        f"  权重提升最显著稀有事件: {report['most_boosted_rare_event']['event_type']} "
        f"(份额变化 {report['most_boosted_rare_event']['value']:.6f})"
    )
    print(
        f"  被压缩最多常见单证    : {report['most_compressed_common_event']['event_type']} "
        f"(压缩量 {report['most_compressed_common_event']['value']:.6f})"
    )
    plan = result["sampling_plan"]
    print(
        f"  采样方案             : seed={plan['seed']} 批数={plan['num_batches']} "
        f"每批={plan['batch_size']} 总抽取={plan['total_draws']} "
        f"plan_sha256={plan['plan_sha256'][:16]}..."
    )
    print("-" * 72)
    print("产物文件：")
    for key, path in paths.items():
        print(f"  [{key}] {path}")
    print("=" * 72)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claim_pipeline",
        description="理赔单证近重复归组、稀有度加权与可复现采样离线流水线",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="读取清单与配置，执行体检并导出全部产物")
    p_run.add_argument("--manifest", "-m", default=None, help="样本清单 JSON 路径")
    p_run.add_argument("--config", "-c", default=None, help="采样配置 JSON 路径")
    p_run.add_argument("--outdir", "-o", default=None, help="产物输出目录（默认 output/）")
    p_run.set_defaults(func=cmd_run)

    p_serve = sub.add_parser("serve", help="启动仅监听 127.0.0.1 的本地 HTTP 服务")
    p_serve.add_argument("--host", default="127.0.0.1", help="监听地址（仅允许回环）")
    p_serve.add_argument("--port", "-p", type=int, default=8765, help="监听端口（默认 8765）")
    p_serve.set_defaults(func=cmd_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except BusinessError as exc:
        _print_business_error(exc)
        return 2
    except FileNotFoundError as exc:
        print(json.dumps({"ok": False, "error_code": "E_IO", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(
            json.dumps({"ok": False, "error_code": "E_BAD_REQUEST", "message": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
