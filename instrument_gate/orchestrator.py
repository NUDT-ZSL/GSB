#!/usr/bin/env python3
"""Command-line entry point for the deterministic instrument upload gate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from gatecore.acceptance import run_acceptance, verify_dataset
from gatecore.common import GateError, canonical_json
from gatecore.diagnostics import explain_decision, render_text
from gatecore.engine import run_gate
from gatecore.generator import PRESETS, generate
from gatecore.snapshot import (
    append_decision,
    find_decision,
    finalize_snapshot,
    load_snapshot,
    new_snapshot,
    save_snapshot,
)
from gatecore.timeline import load_bundle


def _default_data() -> Path:
    return PROJECT_DIR / "data"


def _default_truth() -> Path:
    return PROJECT_DIR / "truth" / "truth.json"


def _default_snapshot() -> Path:
    return PROJECT_DIR / "snapshots" / "gate_snapshot.json"


def _bundle_fingerprint(bundle: dict[str, Any]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for key in (
        "instruments_doc",
        "reservations_doc",
        "capabilities_doc",
        "dependencies_doc",
        "uploads_doc",
        "probes_doc",
    ):
        digest.update(key.encode("utf-8"))
        digest.update(canonical_json(bundle[key]).encode("utf-8"))
    return digest.hexdigest()


def cmd_generate(args: argparse.Namespace) -> int:
    result = generate(
        seed=args.seed,
        preset=args.preset,
        data_dir=args.out,
        truth_dir=args.truth_out,
        missing=args.missing,
        duplicates=args.duplicate,
        skews=args.skew,
    )
    summary = {
        "status": "GENERATED",
        "seed": args.seed,
        "preset": args.preset,
        "data_dir": str(Path(args.out).resolve()),
        "truth_dir": str(Path(args.truth_out).resolve()),
        "files": sorted(result["manifest"]["files"]),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data)
    snapshot_path = Path(args.snapshot)
    bundle = load_bundle(data_dir)
    if args.task and args.admission_ms is not None and len(args.task) != 1:
        raise GateError("--admission-ms can only be used with exactly one --task")
    if args.reset:
        snapshot = new_snapshot()
    else:
        snapshot = load_snapshot(snapshot_path)
    task_ids = args.task or bundle["task_order"]
    for task_id in task_ids:
        if task_id not in bundle["reservations_by_task"]:
            raise GateError(f"Unknown task {task_id}")
        admission = args.admission_ms if args.task and len(args.task) == 1 else None
        decision = run_gate(bundle, task_id, admission_ms=admission)
        stored = append_decision(snapshot, decision)
        print(
            f"{stored['decision_id']} result={stored['result']} "
            f"reason={stored['reason_code']} decided_at={stored['decided_at_ms']}ms "
            f"changed={stored['comparison']['changed']}"
        )
    finalize_snapshot(
        snapshot,
        bundle,
        dataset_fingerprint=_bundle_fingerprint(bundle),
        data_dir=str(data_dir.resolve()),
    )
    save_snapshot(snapshot_path, snapshot)
    print(
        json.dumps(
            {
                "status": "PERSISTED",
                "snapshot": str(snapshot_path.resolve()),
                "snapshot_version": snapshot["snapshot_version"],
                "updated_logical_ms": snapshot["updated_logical_ms"],
                "blindspot_endpoint_count": len(snapshot["blindspots"]["endpoints"]),
                "allowed_tasks": snapshot["gate_summary"]["allowed_tasks"],
                "blocked_tasks": snapshot["gate_summary"]["blocked_tasks"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _diagnose_filter(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    snapshot = load_snapshot(args.snapshot)
    decision = find_decision(
        snapshot,
        task_id=args.task,
        at_ms=args.at,
        decision_id=args.decision_id,
    )
    if decision is None:
        raise GateError(
            f"No persisted decision matched task={args.task!r} at={args.at!r} "
            f"decision_id={args.decision_id!r}"
        )
    return snapshot, decision


def cmd_diagnose(args: argparse.Namespace) -> int:
    _, decision = _diagnose_filter(args)
    view = explain_decision(decision)
    if args.json:
        print(json.dumps(view, ensure_ascii=False, indent=2))
    else:
        print(render_text(view))
    return 0


def cmd_blindspots(args: argparse.Namespace) -> int:
    snapshot = load_snapshot(args.snapshot)
    if snapshot.get("blindspots") is None:
        raise GateError("Snapshot has no persisted blindspot report; run a gate first")
    payload = snapshot["blindspots"]
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(
        f"排序依据: {payload['ranking_basis']['primary']} > "
        f"{payload['ranking_basis']['secondary']} > "
        f"{payload['ranking_basis']['tertiary']} > "
        f"{payload['ranking_basis']['tie_breaker']}"
    )
    for item in payload["endpoints"]:
        print(
            f"#{item['rank']} {item['instrument_id']} {item['endpoint_id']} "
            f"missing={item['total_missing_duration_ms']}ms "
            f"blocked={item['blocked_task_count']} support={item['supporting_task_count']} "
            f"flags={','.join(item['priority_flags'])}"
        )
        if item["priority_flags"][0] == "CROSSES_ADMISSION_WITH_BLOCKED_DOWNSTREAM":
            print(f"  优先巡检: {item['priority_reason']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    result = verify_dataset(args.data, args.truth)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    return 0 if result["passed"] else 1


def cmd_acceptance(args: argparse.Namespace) -> int:
    result = run_acceptance(args.out, args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


def cmd_graph(args: argparse.Namespace) -> int:
    bundle = load_bundle(args.data)
    print(json.dumps(bundle["graph"], ensure_ascii=False, indent=2))
    return 0 if bundle["graph"]["is_acyclic"] else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="固定种子仪器上传探针门禁编排内核（整型毫秒、标准库、离线可重复）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    generate_parser = sub.add_parser("generate", help="生成确定性样本与真值")
    generate_parser.add_argument("--seed", type=int, default=42)
    generate_parser.add_argument("--preset", choices=PRESETS, default="mixed")
    generate_parser.add_argument("--out", default=str(_default_data()))
    generate_parser.add_argument("--truth-out", default=str(PROJECT_DIR / "truth"))
    generate_parser.add_argument(
        "--missing",
        action="append",
        default=[],
        help="ENDPOINT:START:END[:no_records|missing_markers[:uploads_true|uploads_false]]",
    )
    generate_parser.add_argument(
        "--duplicate",
        action="append",
        default=[],
        help="ENDPOINT:LOGICAL:WINNER_STATUS:WINNER_DELAY:COVERED_STATUS:COVERED_DELAY",
    )
    generate_parser.add_argument(
        "--skew",
        action="append",
        default=[],
        help="ENDPOINT:START:END:OFFSET_MS",
    )
    generate_parser.set_defaults(func=cmd_generate)

    run_parser = sub.add_parser("run", help="计算并持久化门禁裁决与盲区排序")
    run_parser.add_argument("--data", default=str(_default_data()))
    run_parser.add_argument("--snapshot", default=str(_default_snapshot()))
    run_parser.add_argument("--task", action="append", default=[])
    run_parser.add_argument("--admission-ms", type=int, default=None)
    run_parser.add_argument("--reset", action="store_true")
    run_parser.set_defaults(func=cmd_run)

    diagnose_parser = sub.add_parser("diagnose", help="按任务和逻辑时刻查看依赖诊断")
    diagnose_parser.add_argument("--snapshot", default=str(_default_snapshot()))
    diagnose_parser.add_argument("--task")
    diagnose_parser.add_argument("--at", type=int)
    diagnose_parser.add_argument("--decision-id")
    diagnose_parser.add_argument("--json", action="store_true")
    diagnose_parser.set_defaults(func=cmd_diagnose)

    blind_parser = sub.add_parser("blindspots", help="查看持久化的探针盲区补采排序")
    blind_parser.add_argument("--snapshot", default=str(_default_snapshot()))
    blind_parser.add_argument("--json", action="store_true")
    blind_parser.set_defaults(func=cmd_blindspots)

    verify_parser = sub.add_parser("verify", help="用缺失位置与上传真值核对就绪度")
    verify_parser.add_argument("--data", default=str(_default_data()))
    verify_parser.add_argument("--truth", default=str(_default_truth()))
    verify_parser.set_defaults(func=cmd_verify)

    acceptance_parser = sub.add_parser("acceptance", help="运行完整验收场景")
    acceptance_parser.add_argument("--out", default=str(PROJECT_DIR / "acceptance"))
    acceptance_parser.add_argument("--seed", type=int, default=7)
    acceptance_parser.set_defaults(func=cmd_acceptance)

    graph_parser = sub.add_parser("graph", help="输出任务依赖图与环检测结果")
    graph_parser.add_argument("--data", default=str(_default_data()))
    graph_parser.set_defaults(func=cmd_graph)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except GateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"ERROR: unknown key or task: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
