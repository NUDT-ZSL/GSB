"""命令行入口：judge（判定）/ readback（旧快照回读）。"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from .constants import ValidationError
from .engine import decide
from .loader import build_coverage, load_raw, validate
from .report import render_text, write_run_outputs
from .snapshots import readback as readback_snapshot
from .snapshots import scenario_file_fingerprints, write_snapshot


def _write_validation_report(output_dir, exc):
    os.makedirs(output_dir, exist_ok=True)
    payload = {
        "status": "failed",
        "errors": exc.errors,
        "exit_code": exc.exit_code,
        "reclaim_conclusion": "禁止产出任何可回收结论",
    }
    path = os.path.join(output_dir, "validation_error.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def run_judge(scenario_dir, output_dir, mode):
    raw, schema_errors = load_raw(scenario_dir)
    if schema_errors:
        exc = ValidationError(schema_errors)
        path = _write_validation_report(output_dir, exc)
        print(f"结构校验失败，报告: {path}", file=sys.stderr)
        return exc.exit_code
    try:
        scenario = validate(raw)
        coverage = build_coverage(scenario["segments"])
        input_fingerprints = scenario_file_fingerprints(scenario_dir)
        decision = decide(scenario, input_fingerprints)
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        version, _header = write_snapshot(
            output_dir,
            os.path.basename(os.path.normpath(scenario_dir)),
            decision,
            coverage,
            input_fingerprints,
            mode,
            created_at,
        )
        text_report = render_text(
            os.path.basename(os.path.normpath(scenario_dir)), coverage, decision
        )
        write_run_outputs(
            output_dir, version,
            os.path.basename(os.path.normpath(scenario_dir)),
            coverage, decision, text_report,
        )
        print(f"判定完成: 版本 {version}，模式 {mode}")
        print(f"  最小安全重做位点 M = {decision['safe_redo_lsn']}")
        print(
            f"  最早可回收段 = {decision['earliest_truncatable_segno']}，"
            f"可回收段 = {decision['reclaim_segnos']}"
        )
        print(f"  报告目录: {os.path.join(output_dir, version)}")
        return 0
    except ValidationError as exc:
        path = _write_validation_report(output_dir, exc)
        print(f"结构/一致性校验失败: {[e['code'] for e in exc.errors]}", file=sys.stderr)
        print(f"报告: {path}", file=sys.stderr)
        return exc.exit_code


def run_readback(output_dir, version, scenario_dir):
    current = (
        scenario_file_fingerprints(scenario_dir)
        if scenario_dir and os.path.isdir(scenario_dir)
        else {}
    )
    result = readback_snapshot(output_dir, version, current)
    path = os.path.join(output_dir, version, "readback.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    stale = [item["segno"] for item in result["entry_marks"] if item["basis_status"] == "basis_stale"]
    print(f"回读快照 {version}: 头部 {result['header_basis_status']}，过期条目段 {stale}")
    print(f"  报告: {path}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="WAL 段回收判定工具（纯标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    judge = sub.add_parser("judge", help="执行回收判定并生成版本快照")
    judge.add_argument("--scenario", required=True, help="样本场景目录")
    judge.add_argument("--output", required=True, help="账目输出根目录")
    judge.add_argument(
        "--mode",
        choices=["full", "incremental"],
        default="full",
        help="full=全量重判；incremental=增量重判（复用未受影响段字节）",
    )

    reader = sub.add_parser("readback", help="回读历史快照并标出过期依据")
    reader.add_argument("--output", required=True)
    reader.add_argument("--version", required=True)
    reader.add_argument("--scenario", help="当前场景目录（用于指纹比对）")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "judge":
        return run_judge(args.scenario, args.output, args.mode)
    if args.command == "readback":
        return run_readback(args.output, args.version, args.scenario)
    parser.error("未知命令")


if __name__ == "__main__":
    sys.exit(main())
