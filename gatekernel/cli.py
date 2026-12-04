"""Command line interface for the gate savepoint adjudication kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .canonical import load_json, write_json
from .case import load_case, load_script_file
from .engine import GateKernel, canonical_fingerprint
from .errors import GateKernelError
from .report import build_markdown, write_output_bundle
from .script import build_plan, compare_scripts
from .verify import run_determinism, verify_case


DEFAULT_OUTDIR = Path("output/run")


def _print_summary(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2))


def _cmd_run(args: argparse.Namespace) -> int:
    case_path = Path(args.case).resolve()
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    try:
        case = load_case(case_path)
    except GateKernelError as exc:
        return _write_rejection(outdir, args.case, exc)

    try:
        kernel = GateKernel(case, outdir / "gate_kernel.db", run_id="main")
        try:
            record = kernel.run()
        finally:
            kernel.close()
    except GateKernelError as exc:
        return _write_rejection(outdir, args.case, exc)

    determinism = None
    verification = None
    exit_code = 0
    if not args.no_determinism:
        determinism = run_determinism(case, outdir)
    if not args.no_verify:
        verification = verify_case(
            case, case_path, record, outdir, determinism=determinism
        )
        if verification["status"] != "PASS":
            exit_code = 1

    write_output_bundle(outdir, record, verification=verification, determinism=determinism)
    if determinism is not None:
        write_json(outdir / "determinism.json", determinism)

    summary = {
        "status": (
            "PASS"
            if (verification is None or verification["status"] == "PASS")
            and (determinism is None or determinism["identical"])
            else "FAIL"
        ),
        "case_id": case.case_id,
        "decision": record["outcome"]["decision"],
        "reason_code": record["outcome"]["reason_code"],
        "rollbacks": len(record["rollbacks"]),
        "fingerprint": record["fingerprint"],
        "determinism_identical": None if determinism is None else determinism["identical"],
        "verification": None if verification is None else verification["status"],
        "outdir": str(outdir),
        "report": str(outdir / "run_report.md"),
        "trace": str(outdir / "execution_trace.json"),
        "views": str(outdir / "session_views.json"),
        "locks": str(outdir / "lock_ledger.json"),
    }
    _print_summary(summary)
    return exit_code


def _write_rejection(outdir: Path, case_ref: str, exc: GateKernelError) -> int:
    outdir.mkdir(parents=True, exist_ok=True)
    rejection = {
        "format": "gate-kernel/rejection-v1",
        "status": "REJECTED",
        "case": case_ref,
        "error": exc.to_dict(),
        "note": "脚本/回滚语句被业务码拒收；保存点栈、锁与数据均保持不变，未执行任何事务语句。",
    }
    write_json(outdir / "rejection.json", rejection)
    markdown = [
        f"# 运行被拒收：{case_ref}",
        "",
        f"- 业务码：`{exc.code}`",
        f"- 原因：{exc.message}",
    ]
    if exc.details:
        markdown.append("")
        markdown.append("```json")
        markdown.append(json.dumps(exc.details, ensure_ascii=False, indent=2, default=str))
        markdown.append("```")
    (outdir / "rejection.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    _print_summary(
        {
            "status": "REJECTED",
            "error_code": exc.code,
            "reason": exc.details.get("reason") if exc.details else None,
            "message": exc.message,
            "rejection": str(outdir / "rejection.json"),
        }
    )
    return 2


def _cmd_parse(args: argparse.Namespace) -> int:
    script = load_script_file(args.script)
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        plan = build_plan(script)
    except GateKernelError as exc:
        return _write_rejection(outdir, args.script, exc)
    write_json(outdir / "savepoint_stack.json", plan)
    _print_summary(
        {
            "status": "OK",
            "script_id": plan["script_id"],
            "total_statements": plan["total_statements"],
            "savepoints": [
                {
                    "name": sp["name"],
                    "kind": sp["kind"],
                    "team": sp["team"],
                    "parent": sp["parent"],
                    "interval": sp["interval"],
                    "status": sp["status"],
                }
                for sp in plan["savepoints"]
            ],
            "output": str(outdir / "savepoint_stack.json"),
        }
    )
    return 0


def _cmd_drift(args: argparse.Namespace) -> int:
    base = load_script_file(args.base)
    modified = load_script_file(args.modified)
    drift = compare_scripts(base, modified)
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    write_json(outdir / "drift_report.json", drift)
    lines = [
        "# 脚本保存点归属漂移报告",
        "",
        f"- 基准脚本：`{drift['base_script_id']}`（{args.base}）",
        f"- 修改脚本：`{drift['modified_script_id']}`（{args.modified}）",
        f"- 完全一致：**{drift['identical']}**；变更步骤 {drift['changed_step_count']} 个；"
        f"受影响区间 {len(drift['affected_intervals'])} 个",
        "",
    ]
    for marker in drift["trace_markers"]:
        lines.append(
            f"- `{marker['marker_id']}` 基准偏移 {marker['base_interval']} → "
            f"修改后 {marker['modified_interval']}；步骤 {marker['step_ids']}；"
            f"摘要 {json.dumps(marker['summary'], ensure_ascii=False)}"
        )
        lines.append(f"  - 调度提示：{marker['action_hint']}")
    (outdir / "drift_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _print_summary({
        "status": "IDENTICAL" if drift["identical"] else "DRIFT_DETECTED",
        "affected_intervals": len(drift["affected_intervals"]),
        "markers": [m["marker_id"] for m in drift["trace_markers"]],
        "report": str(outdir / "drift_report.json"),
    })
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    case_path = Path(args.case).resolve()
    outdir = Path(args.outdir).resolve()
    record_path = Path(args.record).resolve() if args.record else outdir / "run_record.json"
    record = load_json(str(record_path))
    case = load_case(case_path)
    determinism_path = outdir / "determinism.json"
    determinism = load_json(str(determinism_path)) if determinism_path.exists() else None
    verification = verify_case(case, case_path, record, outdir, determinism=determinism)
    markdown = build_markdown(record, verification=verification, determinism=determinism)
    (outdir / "run_report.md").write_text(markdown, encoding="utf-8")
    _print_summary({
        "status": verification["status"],
        "passed": verification.get("passed"),
        "failed": verification.get("failed"),
        "verification": str(outdir / "verification.json"),
    })
    return 0 if verification["status"] == "PASS" else 1


def _cmd_compare(args: argparse.Namespace) -> int:
    def fingerprint_of(path_arg: str) -> dict[str, Any]:
        path = Path(path_arg)
        if path.is_dir():
            path = path / "run_record.json"
        record = load_json(str(path))
        return {
            "path": str(path),
            "fingerprint": record.get("fingerprint") or canonical_fingerprint(record),
            "decision": (record.get("outcome") or {}).get("decision"),
        }

    left = fingerprint_of(args.a)
    right = fingerprint_of(args.b)
    identical = left["fingerprint"] == right["fingerprint"]
    _print_summary({"identical": identical, "a": left, "b": right})
    return 0 if identical else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    record = load_json(args.record)
    summary: dict[str, Any] = {
        "format": record.get("format"),
        "case_id": record.get("case_id"),
        "decision": (record.get("outcome") or {}).get("decision"),
        "reason": (record.get("outcome") or {}).get("reason_code"),
        "fingerprint": record.get("fingerprint"),
    }
    plan = record.get("savepoint_plan") or {}
    if plan.get("savepoints"):
        summary["savepoints"] = [
            {"name": sp["name"], "team": sp.get("team"), "interval": sp.get("interval"),
             "status": sp.get("status")}
            for sp in plan["savepoints"]
        ]
    if "failures" in record:
        summary["failures"] = len(record.get("failures") or [])
    if record.get("rollbacks"):
        summary["rollbacks"] = [
            {"seq": rb["rollback_seq"], "target": rb["target_savepoint"],
             "reversed": len(rb["undo"]["reversed_statements"]),
             "released_locks": [l["lock_id"] for l in rb["locks"]["released"]]}
            for rb in record["rollbacks"]
        ]
    if record.get("adjudications") and not record.get("rollbacks"):
        summary["adjudications"] = [
            {"rollback_seq": a.get("rollback_seq"), "decision": a.get("decision"),
             "reason_code": a.get("reason_code")}
            for a in record["adjudications"]
        ]
    _print_summary(summary)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 run.py",
        description="集装箱码头闸口换班放行：嵌套保存点裁决内核（标准库 sqlite3）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="运行一个 case（含两次重复运行与独立参考核对）")
    run_p.add_argument("--case", required=True, help="case 清单 JSON（引用脚本/表定义/注入配置）")
    run_p.add_argument("--outdir", default=str(DEFAULT_OUTDIR), help="输出目录")
    run_p.add_argument("--no-determinism", action="store_true", help="跳过双跑一致性检查")
    run_p.add_argument("--no-verify", action="store_true", help="跳过独立参考执行核对")
    run_p.set_defaults(handler=_cmd_run)

    parse_p = sub.add_parser("parse", help="仅解析脚本并输出保存点栈结构")
    parse_p.add_argument("--script", required=True, help="事务脚本 JSON")
    parse_p.add_argument("--outdir", default="output/parse")
    parse_p.set_defaults(handler=_cmd_parse)

    drift_p = sub.add_parser("drift", help="对比两个脚本的保存点归属变化并标记区间")
    drift_p.add_argument("--base", required=True)
    drift_p.add_argument("--modified", required=True)
    drift_p.add_argument("--outdir", default="output/drift")
    drift_p.set_defaults(handler=_cmd_drift)

    verify_p = sub.add_parser("verify", help="对已有 run_record 重跑独立参考核对")
    verify_p.add_argument("--case", required=True)
    verify_p.add_argument("--outdir", required=True)
    verify_p.add_argument("--record", default=None)
    verify_p.set_defaults(handler=_cmd_verify)

    compare_p = sub.add_parser("compare", help="比较两次运行的 run_record 指纹")
    compare_p.add_argument("--a", required=True, help="run_record.json 或输出目录")
    compare_p.add_argument("--b", required=True)
    compare_p.set_defaults(handler=_cmd_compare)

    inspect_p = sub.add_parser("inspect", help="摘要查看 run_record.json")
    inspect_p.add_argument("--record", required=True)
    inspect_p.set_defaults(handler=_cmd_inspect)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except GateKernelError as exc:
        print(json.dumps({"status": "ERROR", "error": exc.to_dict()}, ensure_ascii=False, sort_keys=True),
              file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(json.dumps({"status": "ERROR", "code": "FILE_NOT_FOUND", "message": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
