from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from chromqueue import GeneratorConfig, PersistentQueue, generate_plan, plan_bytes
from chromqueue.storage import atomic_write_bytes, atomic_write_json, read_json


ROOT = Path(__file__).resolve().parent


def _queue_from_args(args: argparse.Namespace) -> PersistentQueue:
    return PersistentQueue(
        args.data_dir,
        segment_size_limit=args.segment_limit,
        flush_record_threshold=args.flush_records,
        flush_byte_threshold=args.flush_bytes,
    )


def _event_log_lines(values: list[dict[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
        for value in values
    )


def _checkpoint_consistency(
    queue: PersistentQueue,
    checks: list[dict[str, Any]],
    label: str,
    event_index: int | None = None,
) -> None:
    report = queue.verify_consistency()
    entry: dict[str, Any] = {"label": label, "matches": report.matches}
    if event_index is not None:
        entry["event_index"] = event_index
    if not report.matches:
        entry["mismatches"] = report.mismatches
    checks.append(entry)


def _apply_event(
    queue: PersistentQueue,
    event: dict[str, Any],
    event_index: int,
) -> dict[str, Any]:
    if event["event"] == "enqueue":
        result = queue.enqueue(event["batch"]).to_dict()
    elif event["event"] == "completion":
        result = queue.record_completion(
            event["batch_id"],
            event["digest"],
            event["completed_at"],
            receipt_id=event["completion_id"],
        ).to_dict()
    else:
        raise ValueError(f"unsupported event type: {event['event']}")
    result["event_index"] = event_index
    result["source_kind"] = event.get("kind")
    if "report_id" in event:
        result["report_id"] = event["report_id"]
    if "completion_id" in event:
        result["completion_id"] = event["completion_id"]
    return result


def phase_enqueue(args: argparse.Namespace) -> int:
    plan = read_json(Path(args.plan))
    queue = _queue_from_args(args)
    crash_after = int(plan["crash"]["after_event_index"])
    pre_crash_events = plan["events"][:crash_after]
    event_results: list[dict[str, Any]] = []
    consistency_checks: list[dict[str, Any]] = []
    flush_reports: list[dict[str, Any]] = []

    for index, event in enumerate(pre_crash_events):
        result = _apply_event(queue, event, index)
        event_results.append(result)
        flush = result.get("flush")
        if flush:
            flush_reports.append(flush)
        rotation = result.get("rotation")
        if rotation:
            flush_reports.append(rotation)
        _checkpoint_consistency(queue, consistency_checks, "after_event", index)

    final_flush = queue.force_flush("interruption_checkpoint")
    if final_flush is not None:
        value = final_flush.to_dict()
        flush_reports.append(value)
        event_results.append({"event": "flush", **value})
    _checkpoint_consistency(queue, consistency_checks, "after_interruption_checkpoint")

    originals = [
        event["batch"]["batch_id"]
        for event in pre_crash_events
        if event["event"] == "enqueue" and event["kind"] == "original"
    ]
    completed_before_crash = [
        result["batch_id"]
        for result in event_results
        if result.get("event") == "completion"
        and result.get("status") in {"completed", "duplicate_completion"}
    ]
    report = {
        "phase": "phase1_enqueue_then_abrupt_exit",
        "plan_sha256": hashlib.sha256(plan_bytes(plan)).hexdigest(),
        "crash": plan["crash"],
        "processed_event_count": len(pre_crash_events),
        "persisted_batch_ids_in_order": originals,
        "completed_batch_ids_before_crash": completed_before_crash,
        "event_results": event_results,
        "flush_and_rotation_reports": flush_reports,
        "consistency_checks": consistency_checks,
        "all_incremental_checks_match": all(item["matches"] for item in consistency_checks),
        "final_progress": queue.progress_snapshot(),
        "completion_status": queue.completion_status_report(),
        "queue_stats": {
            "dedup_hits": queue.dedup_hits,
            "digest_conflicts": queue.digest_conflicts,
            "duplicate_completions": queue.duplicate_completions,
            "completion_digest_conflicts": queue.completion_digest_conflicts,
        },
    }
    reports_dir = Path(args.data_dir) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(reports_dir / "phase1_enqueue.json", report)
    atomic_write_bytes(reports_dir / "phase1_events.jsonl", _event_log_lines(event_results))
    os._exit(17)


def phase_recover(args: argparse.Namespace) -> int:
    plan = read_json(Path(args.plan))
    phase1 = read_json(Path(args.phase1_report))
    queue = _queue_from_args(args)
    crash_after = int(plan["crash"]["after_event_index"])

    expected_recovery_order = phase1["persisted_batch_ids_in_order"]
    recovery = queue.recover_unfinished(expected_enqueue_order=expected_recovery_order)
    order_check = recovery["order_check"]
    recovery_checks = {
        "elementwise_order_match": bool(order_check and order_check["elementwise_equal"]),
        "strictly_increasing_sequence": bool(
            order_check and order_check["sequence_strictly_increasing"]
        ),
        "incremental_equals_full_replay": recovery["consistency"]["matches"],
    }

    remaining_results: list[dict[str, Any]] = []
    consistency_checks: list[dict[str, Any]] = []
    flush_reports: list[dict[str, Any]] = []
    for index, event in enumerate(plan["events"][crash_after:], start=crash_after):
        result = _apply_event(queue, event, index)
        remaining_results.append(result)
        flush = result.get("flush")
        if flush:
            flush_reports.append(flush)
        rotation = result.get("rotation")
        if rotation:
            flush_reports.append(rotation)
        _checkpoint_consistency(queue, consistency_checks, "after_event", index)

    final_flush = queue.force_flush("final_checkpoint")
    if final_flush is not None:
        value = final_flush.to_dict()
        flush_reports.append(value)
        remaining_results.append({"event": "flush", **value})
    _checkpoint_consistency(queue, consistency_checks, "after_final_checkpoint")

    final_recovery = queue.recover_unfinished(
        expected_enqueue_order=plan["expected_original_batch_ids"]
    )
    final_order_check = final_recovery["order_check"]
    final_checks = {
        "elementwise_order_match": bool(
            final_order_check and final_order_check["elementwise_equal"]
        ),
        "strictly_increasing_sequence": bool(
            final_order_check and final_order_check["sequence_strictly_increasing"]
        ),
        "incremental_equals_full_replay": final_recovery["consistency"]["matches"],
    }
    completion_status = final_recovery["completion_status"]
    position_manifest = {
        "count": len(completion_status["completed"]) + len(completion_status["unfinished"]),
        "batches": sorted(
            completion_status["completed"] + completion_status["unfinished"],
            key=lambda item: item["sequence"],
        ),
    }

    report = {
        "phase": "phase2_restart_and_continue",
        "plan_sha256": hashlib.sha256(plan_bytes(plan)).hexdigest(),
        "recovery_after_restart": recovery,
        "recovery_checks": recovery_checks,
        "remaining_events_processed": len(plan["events"]) - crash_after,
        "remaining_event_results": remaining_results,
        "flush_and_rotation_reports": flush_reports,
        "consistency_checks": consistency_checks,
        "all_incremental_checks_match": all(item["matches"] for item in consistency_checks),
        "final_recovery": final_recovery,
        "final_checks": final_checks,
        "position_manifest": position_manifest,
        "final_progress": queue.progress_snapshot(),
        "queue_stats": {
            "dedup_hits": queue.dedup_hits,
            "digest_conflicts": queue.digest_conflicts,
            "duplicate_completions": queue.duplicate_completions,
            "completion_digest_conflicts": queue.completion_digest_conflicts,
        },
    }
    reports_dir = Path(args.data_dir) / "reports"
    atomic_write_json(reports_dir / "phase2_recovered.json", report)
    atomic_write_json(reports_dir / "position_manifest.json", position_manifest)
    atomic_write_bytes(reports_dir / "phase2_events.jsonl", _event_log_lines(remaining_results))
    return 0


def _clean_data_directory(data_dir: Path) -> None:
    for name in ("segments", "receipts", "reports"):
        path = data_dir / name
        if path.exists():
            shutil.rmtree(path)
    catalog = data_dir / "catalog.json"
    if catalog.exists():
        catalog.unlink()
    for name in ("segments", "receipts", "reports"):
        (data_dir / name).mkdir(parents=True, exist_ok=True)


def _run_child(command: list[str], expected_returncode: int) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    if completed.returncode != expected_returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(
            f"child command returned {completed.returncode}, expected "
            f"{expected_returncode}: {' '.join(command)}\n{detail}"
        )
    return completed


def command_demo(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        seed=args.seed,
        batch_count=args.batches,
        instrument_count=args.instruments,
        exact_duplicate_every=args.exact_duplicate_every,
        conflict_duplicate_every=args.conflict_duplicate_every,
        completion_ratio=args.completion_ratio,
        crash_after_fraction=args.crash_after_fraction,
    )
    plan = generate_plan(config)
    first_bytes = plan_bytes(plan)
    repeated_plan = generate_plan(config)
    second_bytes = plan_bytes(repeated_plan)

    data_dir = Path(args.data_dir).resolve()
    samples_dir = Path(args.samples_dir).resolve()
    samples_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    _clean_data_directory(data_dir)
    plan_path = samples_dir / "generated_stream.json"
    repeated_path = samples_dir / "generated_stream.repeat.json"
    atomic_write_bytes(plan_path, first_bytes)
    atomic_write_bytes(repeated_path, second_bytes)

    common = [
        "--plan",
        str(plan_path),
        "--data-dir",
        str(data_dir),
        "--segment-limit",
        str(args.segment_limit),
        "--flush-records",
        str(args.flush_records),
        "--flush-bytes",
        str(args.flush_bytes),
    ]
    phase1_report = data_dir / "reports" / "phase1_enqueue.json"
    phase2_report = data_dir / "reports" / "phase2_recovered.json"

    _run_child(
        [sys.executable, str(Path(__file__).resolve()), "_phase1", *common],
        expected_returncode=17,
    )
    _run_child(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "_phase2",
            *common,
            "--phase1-report",
            str(phase1_report),
        ],
        expected_returncode=0,
    )

    phase1 = read_json(phase1_report)
    phase2 = read_json(phase2_report)
    all_results = phase1["event_results"] + phase2["remaining_event_results"]
    enqueue_results = [
        item for item in all_results if item.get("event") == "enqueue"
    ]
    completion_results = [
        item for item in all_results if item.get("event") == "completion"
    ]
    status_by_kind: dict[str, list[str]] = {}
    for result in all_results:
        kind = result.get("source_kind")
        if kind:
            status_by_kind.setdefault(kind, []).append(result["status"])

    generator_checks = {
        "same_config_bytes_identical": first_bytes == second_bytes,
        "first_sha256": hashlib.sha256(first_bytes).hexdigest(),
        "repeat_sha256": hashlib.sha256(second_bytes).hexdigest(),
        "event_stream_sha256": plan["event_stream_sha256"],
        "event_count": len(plan["events"]),
        "crash_after_event_index": plan["crash"]["after_event_index"],
    }
    behavior_checks = {
        "exact_duplicate_deduplicated": all(
            status == "deduplicated" for status in status_by_kind.get("exact_duplicate", [])
        )
        and bool(status_by_kind.get("exact_duplicate")),
        "digest_conflicts_preserved_first": all(
            status == "digest_conflict" for status in status_by_kind.get("digest_conflict", [])
        )
        and bool(status_by_kind.get("digest_conflict")),
        "duplicate_completion_idempotent": status_by_kind.get("duplicate_completion")
        == ["duplicate_completion"],
        "flush_reports_have_before_after_and_digest": all(
            "before" in item
            and "after" in item
            and "segment_digest" in item
            and "new_segment_id" in item
            for item in phase1["flush_and_rotation_reports"] + phase2["flush_and_rotation_reports"]
            if item.get("event") == "flush"
        ),
    }
    consistency_checks = (
        phase1["consistency_checks"] + phase2["consistency_checks"]
    )
    aggregate_stats = {
        key: phase1["queue_stats"][key] + phase2["queue_stats"][key]
        for key in phase1["queue_stats"]
    }
    acceptance = {
        "format": "chromatogram-persistent-queue-acceptance-v1",
        "generator": generator_checks,
        "crash_and_restart": {
            "phase1_abrupt_exit_code": 17,
            "phase2_was_new_process": True,
            "recovery_checks": phase2["recovery_checks"],
            "final_checks": phase2["final_checks"],
        },
        "behavior": behavior_checks,
        "incremental_vs_full_replay": {
            "checkpoint_count": len(consistency_checks),
            "all_match": all(item["matches"] for item in consistency_checks),
        },
        "queue_stats_aggregate": aggregate_stats,
        "deduplicated_completion_status": phase2["final_recovery"]["completion_status"],
        "final_pending_order": {
            "batch_ids": phase2["final_recovery"]["pending_batch_ids"],
            "expected_order_match": phase2["final_checks"]["elementwise_order_match"],
            "position_queue": phase2["final_recovery"]["deduplicated_pending_queue"],
        },
        "position_manifest": phase2["position_manifest"],
        "artifacts": {
            "generated_stream": str(plan_path),
            "generated_stream_repeat": str(repeated_path),
            "segments_dir": str(data_dir / "segments"),
            "receipts_dir": str(data_dir / "receipts"),
            "phase1_report": str(phase1_report),
            "phase2_report": str(phase2_report),
            "position_manifest": str(data_dir / "reports" / "position_manifest.json"),
            "event_logs": [
                str(data_dir / "reports" / "phase1_events.jsonl"),
                str(data_dir / "reports" / "phase2_events.jsonl"),
            ],
        },
        "summary": {
            "unique_enqueued_batches": len(plan["expected_original_batch_ids"]),
            "enqueue_events": len(enqueue_results),
            "completion_events": len(completion_results),
            "segment_count": phase2["final_progress"]["persisted_segments"],
            "completed": phase2["final_recovery"]["completion_status"]["counts"]["completed"],
            "unfinished": phase2["final_recovery"]["completion_status"]["counts"]["unfinished"],
            "dedup_hits": aggregate_stats["dedup_hits"],
            "digest_conflicts": aggregate_stats["digest_conflicts"],
            "duplicate_completions": aggregate_stats["duplicate_completions"],
        },
    }
    all_green = (
        generator_checks["same_config_bytes_identical"]
        and all(behavior_checks.values())
        and all(phase2["recovery_checks"].values())
        and all(phase2["final_checks"].values())
        and acceptance["incremental_vs_full_replay"]["all_match"]
    )
    acceptance["all_checks_passed"] = all_green
    acceptance_path = data_dir / "reports" / "acceptance.json"
    atomic_write_json(acceptance_path, acceptance)

    print("色谱持久化队列演示完成")
    print(f"样本流: {plan_path}")
    print(f"重复生成 SHA-256: {generator_checks['first_sha256']} ({generator_checks['same_config_bytes_identical']})")
    print(
        f"恢复顺序逐元素一致: {phase2['recovery_checks']['elementwise_order_match']}; "
        f"严格递增: {phase2['recovery_checks']['strictly_increasing_sequence']}"
    )
    print(
        f"持久化段: {phase2['final_progress']['persisted_segments']}; "
        f"已完成: {acceptance['summary']['completed']}; "
        f"未完成: {acceptance['summary']['unfinished']}"
    )
    print(
        f"去重命中: {acceptance['summary']['dedup_hits']}; "
        f"摘要冲突: {acceptance['summary']['digest_conflicts']}; "
        f"重复完成: {acceptance['summary']['duplicate_completions']}"
    )
    print(
        f"增量/全量核对: {acceptance['incremental_vs_full_replay']['all_match']} "
        f"({acceptance['incremental_vs_full_replay']['checkpoint_count']} 个检查点)"
    )
    print(f"验收报告: {acceptance_path}")
    if not all_green:
        print("验收未通过，请检查报告。", file=sys.stderr)
        return 1
    return 0


def command_verify(args: argparse.Namespace) -> int:
    plan_path = Path(args.samples_dir).resolve() / "generated_stream.json"
    if not plan_path.exists():
        raise FileNotFoundError(f"sample stream not found: {plan_path}")
    plan = read_json(plan_path)
    queue = _queue_from_args(args)
    report = queue.recover_unfinished(
        expected_enqueue_order=plan["expected_original_batch_ids"]
    )
    output = Path(args.data_dir) / "reports" / "recovery_verify.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(output, report)
    print(f"待处理序列: {report['pending_batch_ids']}")
    print(f"顺序逐元素一致: {report['order_check']['elementwise_equal']}")
    print(f"增量/全量一致: {report['consistency']['matches']}")
    print(f"恢复报告: {output}")
    return 0 if report["consistency"]["matches"] and report["order_check"]["elementwise_equal"] else 1


def _add_queue_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--segment-limit", type=int, default=4096)
    parser.add_argument("--flush-records", type=int, default=3)
    parser.add_argument("--flush-bytes", type=int, default=2048)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local persistent queue kernel for chromatogram batches"
    )
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser("demo", help="run deterministic crash/recovery acceptance")
    _add_queue_arguments(demo)
    demo.add_argument("--samples-dir", default="samples")
    demo.add_argument("--seed", type=int, default=20261205)
    demo.add_argument("--batches", type=int, default=18)
    demo.add_argument("--instruments", type=int, default=2)
    demo.add_argument("--exact-duplicate-every", type=int, default=4)
    demo.add_argument("--conflict-duplicate-every", type=int, default=5)
    demo.add_argument("--completion-ratio", type=float, default=0.35)
    demo.add_argument("--crash-after-fraction", type=float, default=0.62)
    demo.set_defaults(handler=command_demo)

    verify = subparsers.add_parser("verify", help="reload persisted data and verify order")
    _add_queue_arguments(verify)
    verify.add_argument("--samples-dir", default="samples")
    verify.set_defaults(handler=command_verify)

    phase1 = subparsers.add_parser("_phase1")
    _add_queue_arguments(phase1)
    phase1.add_argument("--plan", required=True)
    phase1.set_defaults(handler=phase_enqueue, internal=True)

    phase2 = subparsers.add_parser("_phase2")
    _add_queue_arguments(phase2)
    phase2.add_argument("--plan", required=True)
    phase2.add_argument("--phase1-report", required=True)
    phase2.set_defaults(handler=phase_recover, internal=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if not argv:
        argv = ["demo"]
    args = parser.parse_args(argv)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 2
    try:
        return int(args.handler(args))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

