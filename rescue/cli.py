"""Command line interface for the rescue receiver recovery kernel.

Usage examples:
  python -m rescue generate --config configs/default.json
  python -m rescue run       --config configs/default.json --fresh
  python -m rescue reference --config configs/default.json
  python -m rescue compare   --main data/output/main_report.json \\
                             --reference data/output/reference_report.json
  python -m rescue verify-restart --config configs/default.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .compare import compare_reports, cross_check_truth
from .config import (
    DEFAULT_CONFIG,
    file_sha256,
    load_config,
    read_jsonl,
    resolve_paths,
    validate_send_records,
    write_json,
)
from .generator import generate_dataset, load_truth
from .kernel import ReassemblyKernel
from .reference import run_reference
from .storage import StateStore, snapshot_database
from .verification import run_restart_verification


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(DEFAULT_CONFIG),
                        help="path to the JSON config (default: configs/default.json)")
    parser.add_argument("--root", default=None,
                        help="base directory for relative config paths (default: cwd)")


def _print_diagnostics(diagnostics: list[dict[str, Any]]) -> None:
    for diag in diagnostics:
        seq = diag.get("seq")
        seq_text = f" seq={seq}" if seq is not None else ""
        print(f"[send-validation:{diag['level']}] {diag['code']}{seq_text}: {diag['message']}",
              file=sys.stderr)


def _fingerprint(send_path: Path, events_path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    for path in (send_path, events_path):
        digest.update(path.name.encode("utf-8"))
        digest.update(file_sha256(path).encode("ascii"))
    return digest.hexdigest()


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    paths = resolve_paths(cfg, args.root)
    truth = generate_dataset(
        cfg, paths["send_log"], paths["events"], paths.get("truth")
    )
    print(
        f"generated seed={cfg['seed']} packets={truth['num_send_records']} "
        f"events={truth['num_network_events']} "
        f"lost={len(truth['lost_seqs'])} "
        f"dup_seqs={len(truth['duplicate_seqs'])} "
        f"max_overtake={truth['max_reorder_overtake']}"
    )
    print(f"  send records : {paths['send_log']}")
    print(f"  network trace: {paths['events']}")
    if "truth" in paths:
        print(f"  truth summary: {paths['truth']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    paths = resolve_paths(cfg, args.root)

    send_path = Path(args.send_log) if args.send_log else paths["send_log"]
    events_path = Path(args.events) if args.events else paths["events"]
    db_path = Path(args.db) if args.db else paths["db"]
    report_path = Path(args.report) if args.report else paths["main_report"]

    records = read_jsonl(send_path)
    events = read_jsonl(events_path)
    events.sort(key=lambda event: (int(event["arrival_ts_ms"]), int(event.get("event_id", 0))))
    input_diagnostics = validate_send_records(records)
    _print_diagnostics(input_diagnostics)
    if any(diag["level"] == "error" for diag in input_diagnostics):
        print("refusing to run: send record validation reported errors", file=sys.stderr)
        return 2

    if args.fresh:
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(db_path) + suffix) if suffix else db_path
            if target.exists():
                target.unlink()

    store = StateStore(db_path)
    kernel = ReassemblyKernel(store, cfg, records)
    fingerprint = _fingerprint(send_path, events_path)
    stored_fingerprint = kernel.trace_fingerprint
    kernel.set_trace_fingerprint(fingerprint)
    if stored_fingerprint and stored_fingerprint != fingerprint:
        print(
            f"[warn] DB {db_path} was persisted for a different trace fingerprint "
            f"({str(stored_fingerprint)[:12]}... vs {fingerprint[:12]}...); "
            "resuming from the persisted cursor/window state. Use --fresh to start a "
            "new session for this trace.",
            file=sys.stderr,
        )

    cursor = kernel.event_cursor()

    cutoff = args.until_time
    max_events = args.max_events
    crash_after = args.crash_after
    processed_this_run = 0
    classifications: dict[str, int] = {}

    try:
        for index, event in enumerate(events):
            if index < cursor:
                continue
            if max_events is not None and processed_this_run >= max_events:
                break
            if cutoff is not None and int(event["arrival_ts_ms"]) > cutoff:
                break
            result = kernel.handle_arrival(event, cursor_index=index)
            processed_this_run += 1
            classifications[result] = classifications.get(result, 0) + 1
            if args.verbose:
                print(f"  event {index + 1}/{len(events)} seq={event['seq']} "
                      f"t={event['arrival_ts_ms']} -> {result}")

            if crash_after is not None and processed_this_run == crash_after:
                store.commit()
                store.close()
                print(
                    f"[crash-sim] process killed after {processed_this_run} new "
                    f"event(s); cursor={index + 1}; db={db_path}",
                    flush=True,
                )
                os._exit(77)

        if cutoff is not None:
            # Flush timers up to the outage/cutoff instant so persisted window
            # state includes every timeout due at the interruption.
            kernel.advance_to(cutoff)
            store.set_meta("clock_ms", str(cutoff))
            store.commit()
            status = "interrupted"
        else:
            kernel.drain_timeouts()
            status = "complete"

        report = kernel.build_report(
            status=status,
            input_diagnostics=input_diagnostics,
            trace_fingerprint=fingerprint,
        )
        write_json(report_path, report)
        store.close()
    except Exception:
        store.rollback()
        store.close()
        raise

    print(f"[run:{args.label or 'main'}] status={status} db={db_path} "
          f"new_events={processed_this_run} cursor={cursor + processed_this_run}")
    print(
        f"  delivered={report['delivered_count']}/{report['session_range']['total_sent']} "
        f"completeness={report['completeness']:.4f} "
        f"duplicates={report['duplicate_count']} ooo={report['ooo_count']} "
        f"unrecoverable={report['unrecoverable_count']} "
        f"retrans_requests={report['retrans_request_total']}"
    )
    print(f"  report -> {report_path}")
    if classifications and args.verbose:
        print(f"  classifications={classifications}")
    return 0


def cmd_reference(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    paths = resolve_paths(cfg, args.root)
    send_path = Path(args.send_log) if args.send_log else paths["send_log"]
    events_path = Path(args.events) if args.events else paths["events"]
    report_path = Path(args.report) if args.report else paths["reference_report"]

    records = read_jsonl(send_path)
    events = read_jsonl(events_path)
    input_diagnostics = validate_send_records(records)
    _print_diagnostics(input_diagnostics)
    fingerprint = _fingerprint(send_path, events_path)
    report = run_reference(cfg, records, events, input_diagnostics, fingerprint)
    write_json(report_path, report)
    print(
        f"[reference] delivered={report['delivered_count']}/"
        f"{report['session_range']['total_sent']} completeness={report['completeness']:.4f} "
        f"duplicates={report['duplicate_count']} ooo={report['ooo_count']} "
        f"unrecoverable={report['unrecoverable_count']} "
        f"retrans_requests={report['retrans_request_total']}"
    )
    print(f"  report -> {report_path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    main_report = json.loads(Path(args.main).read_text(encoding="utf-8"))
    ref_report = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    result = compare_reports(main_report, ref_report)

    truth_check = None
    if args.truth:
        truth = load_truth(args.truth)
        truth_check = cross_check_truth(main_report, truth)
        result["truth_cross_check"] = truth_check

    if args.out:
        write_json(args.out, result)

    print(f"[compare] match={result['match']} mismatches={result['mismatch_count']}")
    summary = result["summary"]
    print(
        f"  delivered main={summary['main_delivered']} ref={summary['reference_delivered']} | "
        f"dup main={summary['main_duplicates']} ref={summary['reference_duplicates']} | "
        f"unrec main={summary['main_unrecoverable']} ref={summary['reference_unrecoverable']} | "
        f"ooo main={summary['main_ooo']} ref={summary['reference_ooo']} | "
        f"req main={summary['main_requests']} ref={summary['reference_requests']}"
    )
    for mismatch in result["mismatches"][:20]:
        print(f"  MISMATCH {mismatch['type']} field={mismatch['field']} "
              f"seq={mismatch.get('seq')} main={mismatch.get('main')!r} "
              f"reference={mismatch.get('reference')!r}")
    if truth_check is not None:
        print(f"[truth] all_passed={truth_check['all_passed']} checks={truth_check['checks']}")
        for discrepancy in truth_check["discrepancies"]:
            print(f"  TRUTH DISCREPANCY {discrepancy}")
        if not truth_check["all_passed"]:
            return 3
    return 0 if result["match"] else 2


def cmd_snapshot(args: argparse.Namespace) -> int:
    snapshot = snapshot_database(args.db)
    if args.out:
        write_json(args.out, snapshot)
    counts = {table: len(rows) for table, rows in snapshot.items()}
    print(f"[snapshot] db={args.db} tables={counts}")
    return 0


def cmd_verify_restart(args: argparse.Namespace) -> int:
    result = run_restart_verification(args.config, work_dir=args.work_dir)
    if args.report:
        write_json(args.report, result)
    print(
        f"[verify-restart] ok={result['ok']} "
        f"checks_passed={sum(1 for check in result['checks'].values() if check['passed'])}/"
        f"{len(result['checks'])}"
    )
    for name, check in result["checks"].items():
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {name}: {check.get('detail', '')}")
    for failure in result.get("failures", []):
        print(f"  FAILURE: {failure}", file=sys.stderr)
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m rescue",
        description="Mountain-rescue UDP receiver recovery kernel (stdlib only).",
    )
    parser.add_argument("--version", action="version", version=f"rescue-kernel {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_generate = subparsers.add_parser("generate", help="generate fixed-seed trace files")
    _add_config_argument(p_generate)
    p_generate.set_defaults(func=cmd_generate)

    p_run = subparsers.add_parser("run", help="run the main recovery kernel on a trace")
    _add_config_argument(p_run)
    p_run.add_argument("--db", default=None, help="override config paths.db")
    p_run.add_argument("--send-log", default=None)
    p_run.add_argument("--events", default=None)
    p_run.add_argument("--report", default=None)
    p_run.add_argument("--fresh", action="store_true", help="delete existing DB before running")
    p_run.add_argument("--until-time", type=int, default=None,
                      help="stop after events with arrival_ts <= this virtual ms and flush timers")
    p_run.add_argument("--max-events", type=int, default=None,
                      help="process at most this many new events")
    p_run.add_argument("--crash-after", type=int, default=None,
                      help="simulate process kill (exit 77) after N new events")
    p_run.add_argument("--label", default=None, help="label for log output")
    p_run.add_argument("--verbose", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_ref = subparsers.add_parser("reference", help="run the independent reference reassembler")
    _add_config_argument(p_ref)
    p_ref.add_argument("--send-log", default=None)
    p_ref.add_argument("--events", default=None)
    p_ref.add_argument("--report", default=None)
    p_ref.set_defaults(func=cmd_reference)

    p_cmp = subparsers.add_parser("compare", help="compare main vs reference reports")
    p_cmp.add_argument("--main", required=True)
    p_cmp.add_argument("--reference", required=True)
    p_cmp.add_argument("--out", default=None)
    p_cmp.add_argument("--truth", default=None, help="optional truth_summary.json for extra checks")
    p_cmp.set_defaults(func=cmd_compare)

    p_snap = subparsers.add_parser("snapshot", help="dump a SQLite state snapshot as JSON")
    p_snap.add_argument("--db", required=True)
    p_snap.add_argument("--out", default=None)
    p_snap.set_defaults(func=cmd_snapshot)

    p_verify = subparsers.add_parser("verify-restart",
                                      help="end-to-end SQLite restart continuation acceptance check")
    _add_config_argument(p_verify)
    p_verify.add_argument("--work-dir", default=None, help="verification work directory")
    p_verify.add_argument("--report", default=None, help="write verification result JSON")
    p_verify.set_defaults(func=cmd_verify_restart)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
