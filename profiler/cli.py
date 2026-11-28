"""本地运行入口。

用法：
  python -m profiler.cli sample [--seed N] [--out FILE]
      生成确定性样本工程声明与解析真值。
  python -m profiler.cli run --project FILE [--out FILE]
      读取 JSON 工程声明并输出结构化剖析结果。

stdout：结构化 JSON；stderr：E_ 前缀业务码与错误信息。
退出码：0 成功（含可继续剖析的阶段异常）；2 工程声明业务失败；1 其他运行错误。
"""

from __future__ import annotations

import argparse
import json
import sys

from .common import BusinessError, dump_json
from .engine import run
from .generator import DEFAULT_SEED, generate_project


def _write_out(text: str, out_path: str | None) -> None:
    if out_path:
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.write("\n")
    else:
        sys.stdout.write(text)
        sys.stdout.write("\n")


def command_sample(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    text = dump_json(project)
    _write_out(text, args.out)
    print(f"OK 已生成确定性样本（seed={args.seed}）", file=sys.stderr)
    return 0


def command_run(args: argparse.Namespace) -> int:
    try:
        with open(args.project, "r", encoding="utf-8") as handle:
            declaration = json.load(handle)
        if isinstance(declaration, dict) and "declaration" in declaration:
            declaration = declaration["declaration"]
        report = run(declaration)
    except BusinessError as error:
        payload = {
            "status": "BUSINESS_ERROR",
            "errors": [error.to_entry()],
        }
        print(dump_json(payload), file=sys.stdout)
        print(f"{error.code} {error.message}", file=sys.stderr)
        return error.exit_code
    except (OSError, json.JSONDecodeError) as error:
        payload = {
            "status": "BUSINESS_ERROR",
            "errors": [{"code": "E_PROJECT_UNREADABLE", "message": str(error)}],
        }
        print(dump_json(payload), file=sys.stdout)
        print(f"E_PROJECT_UNREADABLE {error}", file=sys.stderr)
        return 2

    anomaly_codes = sorted(
        {item["code"] for item in report["call_tree"]["anomalies"]}
    )
    report["status"] = "OK_WITH_ANOMALIES" if anomaly_codes else "OK"
    report["anomaly_codes"] = anomaly_codes
    _write_out(dump_json(report), args.out)
    for code in anomaly_codes:
        print(f"{code} 检出阶段异常，详见结构化输出 call_tree.anomalies", file=sys.stderr)
    print(
        "OK 剖析完成 "
        f"mode={report['incremental']['mode']} "
        f"identity_balanced={report['alignment']['identity_balanced']}",
        file=sys.stderr,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="高校科研共享计算平台作业剖析组件")
    sub = parser.add_subparsers(dest="command", required=True)

    sample = sub.add_parser("sample", help="生成确定性样本工程声明与真值")
    sample.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子")
    sample.add_argument("--out", help="输出文件路径；缺省输出到 stdout")
    sample.set_defaults(func=command_sample)

    runner = sub.add_parser("run", help="运行剖析")
    runner.add_argument("--project", required=True, help="JSON 工程声明路径")
    runner.add_argument("--out", help="输出文件路径；缺省输出到 stdout")
    runner.set_defaults(func=command_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except BusinessError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
        return error.exit_code
    except Exception as error:  # pragma: no cover - 防御性兜底
        print(f"E_INTERNAL {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
