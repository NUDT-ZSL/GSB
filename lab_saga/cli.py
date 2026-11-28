from __future__ import annotations

import argparse
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .engine import Engine, SimulatedCrash
from .model import (
    WorkflowValidationError,
    load_workflow,
    normalize_workflow,
    read_json,
    validate_workflow,
    write_json,
)
from .reporting import build_verification, write_verification_bundle
from .store import FileStore

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ARTIFACTS = ROOT / "artifacts"


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _workflow_validation_bundle() -> dict[str, Any]:
    valid_path = DATA / "workflows/campus_lab_booking.json"
    valid = load_workflow(valid_path)
    invalid_items = []
    expected_codes = {
        "data/workflows/invalid_missing_compensation.json": "WF_MISSING_COMPENSATION",
        "data/workflows/invalid_cycle.json": "WF_CYCLE",
    }
    all_rejected = True
    for relative_path, expected_code in expected_codes.items():
        raw = read_json(ROOT / relative_path)
        issues = validate_workflow(raw)
        codes = {item["code"] for item in issues}
        if expected_code not in codes:
            all_rejected = False
        invalid_items.append(
            {
                "path": relative_path,
                "expected_code": expected_code,
                "rejected": bool(issues),
                "errors": issues,
            }
        )
    return {
        "passed": all_rejected and all(item["rejected"] for item in invalid_items),
        "valid": {"loaded": True, **valid.to_public_dict()},
        "invalid": invalid_items,
    }


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.workflow)
    raw = read_json(path)
    issues = validate_workflow(raw)
    if issues:
        _print_json({"loaded": False, "error_count": len(issues), "errors": issues})
        return 1
    workflow = normalize_workflow(raw)
    _print_json({"loaded": True, **workflow.to_public_dict()})
    return 0


def _prepare_store(path: Path, reset: bool) -> None:
    if path.exists():
        if not reset:
            raise FileExistsError(f"存储目录已存在: {path}；使用 --reset 覆盖")
        shutil.rmtree(path)


def cmd_run(args: argparse.Namespace) -> int:
    store = Path(args.store)
    _prepare_store(store, args.reset)
    crash_policy = None
    if args.crash_at_tx:
        crash_policy = {
            "tx_id": args.crash_at_tx,
            "after_compensations": args.crash_after_compensations,
        }
    engine = Engine.create(
        store,
        args.workflow,
        args.requests,
        args.events,
        args.edits,
        crash_policy=crash_policy,
    )
    try:
        result = engine.run()
    except SimulatedCrash as exc:
        print(
            json.dumps(
                {
                    "status": "SIMULATED_CRASH",
                    "message": str(exc),
                    "store": str(store),
                    "resume_command": f"python3 -m lab_saga resume --store {store}",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 75
    if args.output:
        write_json(args.output, result)
    _print_json(
        {
            "status": "COMPLETED",
            "store": str(store),
            "output": str(args.output) if args.output else None,
            "terminal_counts": result["terminal_counts"],
            "event_summary": result["event_summary"],
            "workflow_version": result["workflow_version"],
        }
    )
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    engine = Engine.load(args.store)
    result = engine.resume()
    if args.output:
        write_json(args.output, result)
    _print_json(
        {
            "status": "COMPLETED",
            "store": str(Path(args.store)),
            "output": str(args.output) if args.output else None,
            "terminal_counts": result["terminal_counts"],
            "recovery": result["recovery"],
        }
    )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    run = read_json(args.run)
    baseline = read_json(args.baseline)
    reference = read_json(args.reference)
    resumed = read_json(args.resumed)
    pre_resume_state = read_json(args.pre_resume_state)
    validation = read_json(args.validation) if args.validation else None
    checkpoints = list(FileStore(args.store).iter_checkpoints())
    verification = build_verification(
        run,
        baseline,
        reference,
        resumed,
        pre_resume_state,
        checkpoints,
        validation,
    )
    write_verification_bundle(
        args.output_json,
        args.output_md,
        run,
        verification,
        baseline,
        reference,
    )
    _print_json(
        {
            "verdict": verification["verdict"],
            "checks": verification["checks"],
            "output_json": str(args.output_json),
            "output_md": str(args.output_md),
        }
    )
    return 0 if verification["verdict"] == "PASS" else 1


def _run_script(script: Path, output: Path) -> None:
    command = [sys.executable, str(script), "--output", str(output)]
    subprocess.run(command, cwd=ROOT, check=True)


def _artifact_summary(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "workflow_version": run["workflow_version"],
        "terminal_counts": run["terminal_counts"],
        "event_summary": run["event_summary"],
        "edited_transactions": {
            item["edit_id"]: len(item["affected_transactions"])
            for item in run.get("edits", [])
        },
        "event_rejections": len(run.get("event_rejections", [])),
    }


def cmd_demo(args: argparse.Namespace) -> int:
    if not (DATA / "requests.json").exists():
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/generate_samples.py")],
            cwd=ROOT,
            check=True,
        )
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    var_root = ROOT / "var"
    main_store = var_root / "main"
    crash_store = var_root / "crash"
    for store in (main_store, crash_store):
        if store.exists():
            shutil.rmtree(store)

    validation = _workflow_validation_bundle()
    write_json(ARTIFACTS / "validation_report.json", validation)

    workflow = load_workflow(DATA / "workflows/campus_lab_booking.json")
    write_json(ARTIFACTS / "normalized_workflow.json", workflow.to_public_dict())

    normal_engine = Engine.create(
        main_store,
        DATA / "workflows/campus_lab_booking.json",
        DATA / "requests.json",
        DATA / "events.json",
        DATA / "edits.json",
    )
    run = normal_engine.run()
    write_json(ARTIFACTS / "run_result.json", run)

    crash_engine = Engine.create(
        crash_store,
        DATA / "workflows/campus_lab_booking.json",
        DATA / "requests.json",
        DATA / "events.json",
        DATA / "edits.json",
        crash_policy={"tx_id": "TX-0004", "after_compensations": 1},
    )
    crash_observed = False
    try:
        crash_engine.run()
    except SimulatedCrash:
        crash_observed = True
    if not crash_observed:
        raise RuntimeError("预期的中断点未触发")
    pre_resume_state = copy.deepcopy(crash_store.joinpath("state.json").read_text(encoding="utf-8"))
    pre_resume_state = json.loads(pre_resume_state)
    write_json(ARTIFACTS / "pre_resume_state.json", pre_resume_state)

    resumed_engine = Engine.load(crash_store)
    resumed = resumed_engine.resume()
    write_json(ARTIFACTS / "resumed_result.json", resumed)

    _run_script(ROOT / "scripts/run_full_baseline.py", ARTIFACTS / "full_benchmark.json")
    _run_script(
        ROOT / "scripts/run_idempotent_reference.py",
        ARTIFACTS / "idempotent_reference.json",
    )
    baseline = read_json(ARTIFACTS / "full_benchmark.json")
    reference = read_json(ARTIFACTS / "idempotent_reference.json")
    checkpoints = list(FileStore(main_store).iter_checkpoints())
    verification = build_verification(
        run,
        baseline,
        reference,
        resumed,
        pre_resume_state,
        checkpoints,
        validation,
    )
    write_verification_bundle(
        ARTIFACTS / "verification.json",
        ARTIFACTS / "verification_report.md",
        run,
        verification,
        baseline,
        reference,
    )
    summary = {
        "verdict": verification["verdict"],
        "checks": verification["checks"],
        "run": _artifact_summary(run),
        "resumed_matches_uninterrupted": verification["resume_comparison"][
            "all_transactions_match_uninterrupted"
        ],
        "artifacts": {
            "markdown_report": str(ARTIFACTS / "verification_report.md"),
            "json_report": str(ARTIFACTS / "verification.json"),
            "normal_run": str(ARTIFACTS / "run_result.json"),
            "resumed_run": str(ARTIFACTS / "resumed_result.json"),
            "baseline": str(ARTIFACTS / "full_benchmark.json"),
            "reference": str(ARTIFACTS / "idempotent_reference.json"),
            "main_store": str(main_store),
            "crash_store": str(crash_store),
        },
    }
    write_json(ARTIFACTS / "summary.json", summary)
    _print_json(summary)
    return 0 if verification["verdict"] == "PASS" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m lab_saga",
        description="校园实验台预约长事务协调内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="校验并归一化流程定义")
    validate.add_argument(
        "--workflow",
        default=str(DATA / "workflows/campus_lab_booking.json"),
    )
    validate.set_defaults(func=cmd_validate)

    run = subparsers.add_parser("run", help="从零运行事务内核")
    run.add_argument("--store", default=str(ROOT / "var/run"))
    run.add_argument("--workflow", default=str(DATA / "workflows/campus_lab_booking.json"))
    run.add_argument("--requests", default=str(DATA / "requests.json"))
    run.add_argument("--events", default=str(DATA / "events.json"))
    run.add_argument("--edits", default=str(DATA / "edits.json"))
    run.add_argument("--output", default=None)
    run.add_argument("--reset", action="store_true")
    run.add_argument("--crash-at-tx", default=None)
    run.add_argument("--crash-after-compensations", type=int, default=1)
    run.set_defaults(func=cmd_run)

    resume = subparsers.add_parser("resume", help="从持久化检查点恢复并续算")
    resume.add_argument("--store", default=str(ROOT / "var/run"))
    resume.add_argument("--output", default=None)
    resume.set_defaults(func=cmd_resume)

    report = subparsers.add_parser("report", help="生成一致性验收报告")
    report.add_argument("--store", default=str(ROOT / "var/main"))
    report.add_argument("--run", default=str(ARTIFACTS / "run_result.json"))
    report.add_argument("--baseline", default=str(ARTIFACTS / "full_benchmark.json"))
    report.add_argument("--reference", default=str(ARTIFACTS / "idempotent_reference.json"))
    report.add_argument("--resumed", default=str(ARTIFACTS / "resumed_result.json"))
    report.add_argument(
        "--pre-resume-state", default=str(ARTIFACTS / "pre_resume_state.json")
    )
    report.add_argument("--validation", default=str(ARTIFACTS / "validation_report.json"))
    report.add_argument("--output-json", default=str(ARTIFACTS / "verification.json"))
    report.add_argument(
        "--output-md", default=str(ARTIFACTS / "verification_report.md")
    )
    report.set_defaults(func=cmd_report)

    demo = subparsers.add_parser("demo", help="运行完整确定性与验收演示")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (WorkflowValidationError, FileExistsError, FileNotFoundError, ValueError) as exc:
        _print_json({"status": "ERROR", "error": type(exc).__name__, "message": str(exc)})
        return 2
