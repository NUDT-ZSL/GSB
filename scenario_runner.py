from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any, Sequence

from generator import generate_instructions, generate_receipts
from outbox_db import (
    atomic_consistency_snapshot,
    get_last_sent_position,
    ingest_instructions,
    initialize_database,
    instruction_exists,
    list_outbox_events,
    merge_ingest_reports,
    outbox_event_exists,
    render_atomic_report,
    save_receipts,
)
from publisher import PublishReport, publish_pending, render_publish_report
from station import (
    MockStationTerminal,
    seed_transient_failure_plan,
)
from verifier import verify_database


DEFAULT_SEED = 20_260_301
DEFAULT_COUNT = 8
SCENARIOS = ("normal", "failure", "duplicate", "rollback")
ROLLBACK_SALT = 0x524F4C4C


def seeded_rollback_sequence(
    seed: int,
    event_sequences: Sequence[int],
) -> int:
    sequences = sorted({int(seq) for seq in event_sequences})
    if not sequences:
        raise ValueError("event_sequences 不能为空")
    candidates = sequences[1:-1] or sequences
    rng = random.Random(seed ^ ROLLBACK_SALT)
    return candidates[rng.randrange(len(candidates))]


def _check(
    report: dict[str, Any],
    name: str,
    condition: bool,
    detail: Any = None,
) -> None:
    report["checks"].append(
        {
            "name": name,
            "passed": bool(condition),
            "detail": detail,
        }
    )


def _publisher_phase(report: PublishReport) -> dict[str, Any]:
    result = report.to_dict()
    result["rendered"] = render_publish_report(report)
    return result


def _finalize_report(report: dict[str, Any], path: Path) -> None:
    report["all_checks_passed"] = all(
        item["passed"] for item in report["checks"]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def _common_atomic_checks(
    report: dict[str, Any],
    snapshot: dict[str, Any],
) -> None:
    _check(
        report,
        "instruction_outbox_counts_equal",
        snapshot["counts_equal"],
        {
            "instructions": snapshot["instruction_count"],
            "outbox": snapshot["outbox_count"],
        },
    )
    _check(
        report,
        "instruction_outbox_ids_equal",
        snapshot["id_sets_equal"],
        {
            "instruction_only": snapshot["instruction_only_ids"],
            "outbox_only": snapshot["outbox_only_ids"],
        },
    )


def _publish_checks(
    report: dict[str, Any],
    phases: Sequence[PublishReport],
    *,
    expected_total_events: int,
) -> None:
    successful_positions = [
        position
        for phase in phases
        for position in phase.successful_positions
    ]
    _check(
        report,
        "publish_positions_strictly_increasing",
        successful_positions == sorted(set(successful_positions)),
        successful_positions,
    )
    _check(
        report,
        "no_published_event_repeated",
        len(successful_positions) == len(set(successful_positions)),
        successful_positions,
    )
    final_pending = phases[-1].pending_positions if phases else []
    _check(
        report,
        "publisher_completed",
        not final_pending,
        final_pending,
    )
    final_sent = phases[-1].sent_positions if phases else []
    _check(
        report,
        "all_events_sent",
        len(final_sent) == expected_total_events
        and final_sent == sorted(final_sent),
        final_sent,
    )

    for index, phase in enumerate(phases):
        if index == 0:
            expected_start = phase.initial_checkpoint
        else:
            expected_start = phases[index - 1].final_checkpoint
        _check(
            report,
            f"phase_{index + 1}_starts_after_checkpoint",
            phase.initial_checkpoint == expected_start,
            {
                "expected": expected_start,
                "actual": phase.initial_checkpoint,
                "started_from_position": phase.started_from_position,
            },
        )


def run_normal(
    seed: int,
    count: int,
    database: Path,
) -> dict[str, Any]:
    initialize_database(database, reset=True)
    instructions = generate_instructions(seed, count)
    ingest_report = ingest_instructions(database, instructions)
    snapshot = atomic_consistency_snapshot(database)

    station = MockStationTerminal(seed)
    phase = publish_pending(str(database), station)
    events = list_outbox_events(database, send_status="已发送")
    receipts = generate_receipts(seed, events)
    receipt_count = save_receipts(database, receipts)
    verification = verify_database(str(database))

    report: dict[str, Any] = {
        "scenario": "normal",
        "seed": seed,
        "count": count,
        "database": str(database),
        "instruction_stream": [item.to_dict() for item in instructions],
        "atomic_write": {
            "ingest": ingest_report.to_dict(),
            "snapshot": snapshot,
            "rendered": render_atomic_report(ingest_report, snapshot),
        },
        "publisher_phases": [_publisher_phase(phase)],
        "receipt_ingestion_count": receipt_count,
        "verification": verification,
        "checks": [],
    }

    _common_atomic_checks(report, snapshot)
    _check(
        report,
        "normal_all_records_committed",
        len(ingest_report.committed) == count
        and not ingest_report.rolled_back,
        ingest_report.to_dict(),
    )
    _publish_checks(
        report,
        [phase],
        expected_total_events=count,
    )
    consistency = verification["consistency"]
    _check(
        report,
        "three_ends_consistent",
        consistency["all_consistent"],
        {
            "first_inconsistent_instruction_id": consistency[
                "first_inconsistent_instruction_id"
            ],
            "unreached": len(consistency["unreached"]),
        },
    )
    _check(
        report,
        "no_duplicate_receipts",
        verification["receipt_deduplication"]["duplicate_count"] == 0,
        verification["receipt_deduplication"]["duplicate_count"],
    )
    _check(
        report,
        "summary_invariants",
        verification["summary"]["invariant_holds"],
        verification["summary"]["totals"],
    )
    return report


def run_failure(
    seed: int,
    count: int,
    database: Path,
) -> dict[str, Any]:
    initialize_database(database, reset=True)
    instructions = generate_instructions(seed, count)
    ingest_report = ingest_instructions(database, instructions)
    snapshot = atomic_consistency_snapshot(database)
    event_sequences = [item.event_seq for item in instructions]
    failure_plan = seed_transient_failure_plan(seed, event_sequences)
    failed_event_seq = next(iter(failure_plan))

    station = MockStationTerminal(seed, failure_plan=failure_plan)
    phase1 = publish_pending(str(database), station)
    compensation_list = list(phase1.pending_positions)
    phase2 = publish_pending(
        str(database),
        station,
        interrupt_after=1,
    )
    phase3 = publish_pending(str(database), station)

    events = list_outbox_events(database, send_status="已发送")
    receipts = generate_receipts(seed, events)
    receipt_count = save_receipts(database, receipts)
    verification = verify_database(str(database))

    report: dict[str, Any] = {
        "scenario": "failure",
        "seed": seed,
        "count": count,
        "database": str(database),
        "instruction_stream": [item.to_dict() for item in instructions],
        "atomic_write": {
            "ingest": ingest_report.to_dict(),
            "snapshot": snapshot,
            "rendered": render_atomic_report(ingest_report, snapshot),
        },
        "injected_failure": {
            "event_seq": failed_event_seq,
            "failed_attempt": 1,
            "compensation_list_before_resume": compensation_list,
        },
        "publisher_phases": [
            _publisher_phase(phase1),
            _publisher_phase(phase2),
            _publisher_phase(phase3),
        ],
        "receipt_ingestion_count": receipt_count,
        "verification": verification,
        "checks": [],
    }

    _common_atomic_checks(report, snapshot)
    failed_attempt = phase1.attempts[-1] if phase1.attempts else {}
    _check(
        report,
        "failure_recorded_at_expected_event",
        failed_attempt.get("result") == "失败"
        and failed_attempt.get("event_seq") == failed_event_seq
        and phase1.failed_position is not None,
        {
            "expected_event_seq": failed_event_seq,
            "attempt": failed_attempt,
        },
    )
    _check(
        report,
        "failure_did_not_advance_checkpoint",
        phase1.final_checkpoint
        == (failed_attempt.get("checkpoint_before") or 0),
        {
            "final_checkpoint": phase1.final_checkpoint,
            "checkpoint_before_failure": failed_attempt.get(
                "checkpoint_before"
            ),
        },
    )
    _check(
        report,
        "resume_starts_at_failed_position",
        phase2.started_from_position == phase1.failed_position,
        {
            "failed_position": phase1.failed_position,
            "resume_start": phase2.started_from_position,
        },
    )
    _check(
        report,
        "compensation_list_contains_failed_position",
        bool(compensation_list)
        and phase1.failed_position == compensation_list[0],
        compensation_list,
    )
    _check(
        report,
        "interruption_recorded_after_one_success",
        phase2.interrupted_at_position is not None
        and len(phase2.successful_positions) == 1,
        {
            "interrupted_at_position": phase2.interrupted_at_position,
            "successful_positions": phase2.successful_positions,
        },
    )
    _publish_checks(
        report,
        [phase1, phase2, phase3],
        expected_total_events=count,
    )
    consistency = verification["consistency"]
    _check(
        report,
        "three_ends_consistent_after_resume",
        consistency["all_consistent"],
        {
            "first_inconsistent_instruction_id": consistency[
                "first_inconsistent_instruction_id"
            ],
            "unreached": len(consistency["unreached"]),
        },
    )
    _check(
        report,
        "summary_invariants",
        verification["summary"]["invariant_holds"],
        verification["summary"]["totals"],
    )
    return report


def run_duplicate(
    seed: int,
    count: int,
    database: Path,
) -> dict[str, Any]:
    initialize_database(database, reset=True)
    instructions = generate_instructions(seed, count)
    ingest_report = ingest_instructions(database, instructions)
    snapshot = atomic_consistency_snapshot(database)

    station = MockStationTerminal(seed)
    phase = publish_pending(str(database), station)
    events = list_outbox_events(database, send_status="已发送")
    receipts = generate_receipts(
        seed,
        events,
        duplicate_count=3,
        shuffle=True,
        duplicate_exec_result="失败",
    )
    receipt_count = save_receipts(database, receipts)
    verification = verify_database(str(database))
    dedup = verification["receipt_deduplication"]
    consistency = verification["consistency"]
    duplicate_keys = {
        (item["instruction_id"], item["event_seq"])
        for item in dedup["duplicates"]
    }
    confirmation_result_by_key = {
        (item["instruction_id"], item["event_seq"]): item["exec_result"]
        for item in dedup["confirmations"]
    }

    report: dict[str, Any] = {
        "scenario": "duplicate",
        "seed": seed,
        "count": count,
        "database": str(database),
        "instruction_stream": [item.to_dict() for item in instructions],
        "atomic_write": {
            "ingest": ingest_report.to_dict(),
            "snapshot": snapshot,
            "rendered": render_atomic_report(ingest_report, snapshot),
        },
        "publisher_phases": [_publisher_phase(phase)],
        "receipt_ingestion_count": receipt_count,
        "injected_duplicate_count": 3,
        "duplicate_keys": sorted(
            [
                {
                    "instruction_id": key[0],
                    "event_seq": key[1],
                }
                for key in duplicate_keys
            ],
            key=lambda item: (item["event_seq"], item["instruction_id"]),
        ),
        "verification": verification,
        "checks": [],
    }

    _common_atomic_checks(report, snapshot)
    _publish_checks(
        report,
        [phase],
        expected_total_events=count,
    )
    _check(
        report,
        "duplicates_recognized",
        dedup["raw_receipt_count"] == count + 3
        and dedup["deduplicated_count"] == count
        and dedup["duplicate_count"] == 3
        and bool(duplicate_keys),
        dedup,
    )
    _check(
        report,
        "first_result_kept",
        all(
            item["receipt_count"] >= 2
            for item in dedup["confirmations"]
            if (item["instruction_id"], item["event_seq"])
            in duplicate_keys
        )
        and all(
            item["kept_receipt_id"] < item["duplicate_receipt_id"]
            and item["kept_exec_result"]
            == confirmation_result_by_key[
                (item["instruction_id"], item["event_seq"])
            ]
            for item in dedup["duplicates"]
        ),
        {
            "rule": "保留 (instruction_id,event_seq) 组合中 receipt_id 最小的结果",
            "conflicting_results_observed": any(
                item["kept_exec_result"] != item["ignored_exec_result"]
                for item in dedup["duplicates"]
            ),
            "confirmations": dedup["confirmations"],
            "duplicates": dedup["duplicates"],
        },
    )
    _check(
        report,
        "conflicting_duplicate_result_ignored",
        any(
            item["kept_exec_result"] != item["ignored_exec_result"]
            for item in dedup["duplicates"]
        ),
        {
            "duplicates": dedup["duplicates"],
        },
    )
    _check(
        report,
        "duplicate_type_reported",
        consistency["inconsistent_by_type"].get("回执重复", 0)
        == len(duplicate_keys)
        and not consistency["unreached"]
        and not consistency["all_consistent"],
        {
            "inconsistent_by_type": consistency["inconsistent_by_type"],
            "first_inconsistent_instruction_id": consistency[
                "first_inconsistent_instruction_id"
            ],
        },
    )
    _check(
        report,
        "summary_invariants",
        verification["summary"]["invariant_holds"],
        verification["summary"]["totals"],
    )
    return report


def run_rollback(
    seed: int,
    count: int,
    database: Path,
) -> dict[str, Any]:
    initialize_database(database, reset=True)
    instructions = generate_instructions(seed, count)
    event_sequences = [item.event_seq for item in instructions]
    target_event_seq = seeded_rollback_sequence(seed, event_sequences)
    target = next(
        item for item in instructions if item.event_seq == target_event_seq
    )
    before = [
        item for item in instructions if item.event_seq < target_event_seq
    ]
    after = [
        item for item in instructions if item.event_seq > target_event_seq
    ]

    ingest_before = ingest_instructions(database, before)
    station = MockStationTerminal(seed)
    publish_before = publish_pending(str(database), station)
    checkpoint_before = get_last_sent_position(database)

    ingest_target = ingest_instructions(
        database,
        [target],
        rollback_event_seq=target_event_seq,
    )
    checkpoint_after = get_last_sent_position(database)
    target_instruction_present = instruction_exists(
        database,
        target.instruction_id,
    )
    target_outbox_present = outbox_event_exists(
        database,
        target.instruction_id,
    )

    ingest_after = ingest_instructions(database, after)
    publish_after = publish_pending(str(database), station)
    combined_ingest = merge_ingest_reports(
        [ingest_before, ingest_target, ingest_after]
    )
    snapshot = atomic_consistency_snapshot(database)

    events = list_outbox_events(database, send_status="已发送")
    receipts = generate_receipts(seed, events)
    receipt_count = save_receipts(database, receipts)
    verification = verify_database(str(database))

    report: dict[str, Any] = {
        "scenario": "rollback",
        "seed": seed,
        "count": count,
        "database": str(database),
        "instruction_stream": [item.to_dict() for item in instructions],
        "rollback_target": {
            "instruction_id": target.instruction_id,
            "event_seq": target.event_seq,
            "checkpoint_before_rollback": checkpoint_before,
            "checkpoint_after_rollback": checkpoint_after,
            "checkpoint_unchanged": checkpoint_before == checkpoint_after,
            "instruction_exists_after": target_instruction_present,
            "outbox_event_exists_after": target_outbox_present,
        },
        "atomic_write": {
            "ingest": combined_ingest.to_dict(),
            "phase_reports": [
                ingest_before.to_dict(),
                ingest_target.to_dict(),
                ingest_after.to_dict(),
            ],
            "snapshot": snapshot,
            "rendered": render_atomic_report(combined_ingest, snapshot),
        },
        "publisher_phases": [
            _publisher_phase(publish_before),
            _publisher_phase(publish_after),
        ],
        "receipt_ingestion_count": receipt_count,
        "verification": verification,
        "checks": [],
    }

    _common_atomic_checks(report, snapshot)
    _check(
        report,
        "rollback_target_absent_from_both_tables",
        not target_instruction_present and not target_outbox_present,
        {
            "instruction_exists": target_instruction_present,
            "outbox_event_exists": target_outbox_present,
        },
    )
    _check(
        report,
        "rollback_did_not_advance_checkpoint",
        checkpoint_before == checkpoint_after,
        {
            "before": checkpoint_before,
            "after": checkpoint_after,
        },
    )
    _check(
        report,
        "only_target_rolled_back",
        len(combined_ingest.committed) == count - 1
        and len(combined_ingest.rolled_back) == 1
        and combined_ingest.rolled_back[0]["instruction_id"]
        == target.instruction_id,
        combined_ingest.to_dict(),
    )
    _publish_checks(
        report,
        [publish_before, publish_after],
        expected_total_events=count - 1,
    )
    consistency = verification["consistency"]
    _check(
        report,
        "three_ends_consistent_after_rollback",
        consistency["all_consistent"],
        {
            "first_inconsistent_instruction_id": consistency[
                "first_inconsistent_instruction_id"
            ],
            "unreached": len(consistency["unreached"]),
        },
    )
    _check(
        report,
        "summary_invariants",
        verification["summary"]["invariant_holds"],
        verification["summary"]["totals"],
    )
    return report


SCENARIO_FUNCTIONS = {
    "normal": run_normal,
    "failure": run_failure,
    "duplicate": run_duplicate,
    "rollback": run_rollback,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="固定种子 Outbox 四场景本地验收"
    )
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS + ("all",),
        default="all",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument(
        "--out-dir",
        default="artifacts/scenarios",
    )
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if not 1 <= args.count <= 9999:
        raise SystemExit("--count 必须在 1..9999 之间")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    selected = (
        SCENARIOS if args.scenario == "all" else (args.scenario,)
    )
    reports: list[dict[str, Any]] = []

    for scenario in selected:
        database = out_dir / f"{scenario}.db"
        report_path = out_dir / f"{scenario}-report.json"
        report = SCENARIO_FUNCTIONS[scenario](
            args.seed,
            args.count,
            database,
        )
        _finalize_report(report, report_path)
        reports.append(report)
        print(
            f"[{scenario}] "
            f"{'PASS' if report['all_checks_passed'] else 'FAIL'} "
            f"checks={sum(1 for item in report['checks'] if item['passed'])}"
            f"/{len(report['checks'])} "
            f"db={database} report={report_path}"
        )
        for item in report["checks"]:
            if not item["passed"]:
                print(f"  FAILED {item['name']}: {item['detail']}")

    if args.json:
        print(
            json.dumps(
                reports,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    return 0 if all(report["all_checks_passed"] for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
