#!/usr/bin/env python3
"""Command-line entry point for the offline trench-recording pipeline.

Examples:
  python run_pipeline.py all
  python run_pipeline.py generate
  python run_pipeline.py process
  python run_pipeline.py verify
  python run_pipeline.py db snapshots
  python run_pipeline.py db merge --batch-id long_pause_dominated --seg-id 14
  python run_pipeline.py db review --batch-id response_dense
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from excav_record import PIPELINE_VERSION  # noqa: E402
from excav_record.pipeline import process_all, run_batch  # noqa: E402
from excav_record.storage import (  # noqa: E402
    connect,
    list_snapshots,
    query_merge_log,
    query_review_items,
    query_segments,
    version_change_report,
)
from excav_record.synthesize import generate_all  # noqa: E402
from excav_record.verify import verify_all  # noqa: E402

DEFAULT_DATA = ROOT / "data"
DEFAULT_DB = DEFAULT_DATA / "db" / "excavation_records.db"


def _print_json(rows) -> None:
    print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))


def cmd_generate(args: argparse.Namespace) -> int:
    generated = generate_all(args.data_dir)
    for item in generated:
        truth = item["truth"]
        print(
            f"[generate] {item['batch_id']}: {truth['duration_sec']}s, "
            f"{len(truth['segments'])} segments -> {item['batch_dir']}"
        )
    return 0


def _batch_dirs(data_dir: Path, batch_id: str | None) -> list[Path]:
    dirs = sorted(
        p for p in data_dir.iterdir()
        if p.is_dir() and (p / "recording.wav").exists()
    ) if data_dir.exists() else []
    if batch_id:
        dirs = [p for p in dirs if batch_id in p.name]
    return dirs


def cmd_process(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    db_path = Path(args.db) if args.db else None
    batch_dirs = _batch_dirs(data_dir, args.batch)
    if not batch_dirs:
        print(f"[process] no batch directories with recording.wav under {data_dir}")
        return 2
    for batch_dir in batch_dirs:
        result = run_batch(batch_dir, db_path=db_path)
        stats = result["stats"]
        print(
            f"[process] {result['batch_id']}: {stats['segment_count']} segments, "
            f"{stats['sentence_count']} kept sentences, "
            f"{stats['dedup_event_count']} dedup, "
            f"{stats['review_item_count']} review items, "
            f"snapshot={result.get('snapshot_id')}"
        )
    if db_path:
        print(f"[process] SQLite database: {db_path}")
    return 0


def _print_summary(summary: dict) -> None:
    print("\n================ acceptance summary ================")
    for batch in summary["batches"]:
        print(
            f"- {batch['batch_id']} ({batch['kind']}): pass={batch['overall_pass']} "
            f"segments {batch['segmentation_counts']['detected']}/"
            f"{batch['segmentation_counts']['truth']} "
            f"text {batch['text_exact']}/{batch['text_compared']} "
            f"repeats {batch['repeat_recovered']}/{batch['repeat_total']} "
            f"boundary_max {batch['boundary_max_abs_ms']['start']}/"
            f"{batch['boundary_max_abs_ms']['end']} ms "
            f"oob(det/truth) {batch['oob_detected']}/{batch['oob_truth']}"
        )
        failed = [k for k, v in batch["checks"].items() if not v]
        if failed:
            print(f"  FAILED CHECKS: {failed}")
    print(
        f"- determinism rerun field-identical: "
        f"{summary['determinism_all_identical']}"
    )
    for item in summary.get("determinism", []):
        print(
            f"  - {Path(item['batch_dir']).name}: identical={item['identical']} "
            f"sha256={item['canonical_sha256'][:16]}"
        )
    print(f"overall_pass={summary['all_overall_pass']}")
    print(
        f"summary written to "
        f"{Path(summary['data_dir']) / 'verification_summary.json'}"
    )


def cmd_verify(args: argparse.Namespace) -> int:
    summary = verify_all(Path(args.data_dir), check_determinism=not args.no_determinism)
    _print_summary(summary)
    ok = summary["all_overall_pass"] and summary["determinism_all_identical"]
    return 0 if ok else 1


def cmd_all(args: argparse.Namespace) -> int:
    print(f"[all] excav-record pipeline v{PIPELINE_VERSION} (offline, NumPy + sqlite3)")
    generate_all(args.data_dir)
    process_all(args.data_dir, args.db)
    summary = verify_all(Path(args.data_dir), check_determinism=True)
    _print_summary(summary)
    if Path(args.db).exists():
        conn = connect(args.db)
        try:
            print("\n[db] snapshots / versions:")
            for row in list_snapshots(conn):
                print(
                    f"  {row['batch_id']} v{row['pipeline_version']} "
                    f"snapshot={row['snapshot_id']} cfg={row['config_hash']} "
                    f"audio={row['audio_sha256'][:12]}"
                )
            for report in version_change_report(conn):
                if report["version_count"] > 1:
                    print(f"[db] version change detected: {report}")
        finally:
            conn.close()
    ok = summary["all_overall_pass"] and summary["determinism_all_identical"]
    print("\n[all] ACCEPTANCE", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def cmd_db(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"database not found: {db_path} (run `python run_pipeline.py all` first)")
        return 2
    conn = connect(db_path)
    try:
        if args.db_command == "snapshots":
            _print_json(
                list_snapshots(conn, batch_id=getattr(args, "batch_id", None))
            )
        elif args.db_command == "versions":
            _print_json(version_change_report(conn))
        elif args.db_command == "merge":
            _print_json(
                query_merge_log(
                    conn,
                    batch_id=args.batch_id,
                    snapshot_id=args.snapshot_id,
                    seg_id=args.seg_id,
                    sentence_id=args.sentence_id,
                    event_kind=args.kind,
                )
            )
        elif args.db_command == "review":
            _print_json(
                query_review_items(
                    conn,
                    batch_id=args.batch_id,
                    snapshot_id=args.snapshot_id,
                    seg_id=args.seg_id,
                    sentence_id=args.sentence_id,
                )
            )
        elif args.db_command == "segments":
            _print_json(
                query_segments(
                    conn,
                    batch_id=args.batch_id,
                    snapshot_id=args.snapshot_id,
                    seg_id=args.seg_id,
                )
            )
    finally:
        conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline archaeological trench narration segmentation, "
        "transcription, merge/dedup and verification toolkit."
    )
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA), help="data directory")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="generate fixed-seed samples and truth")

    p_process = sub.add_parser("process", help="run segmentation/transcription/merge")
    p_process.add_argument("--batch", default=None, help="batch id substring filter")

    p_verify = sub.add_parser("verify", help="run independent reference verification")
    p_verify.add_argument("--no-determinism", action="store_true")

    sub.add_parser("all", help="generate, process, verify and report")

    p_db = sub.add_parser("db", help="query the SQLite store")
    db_sub = p_db.add_subparsers(dest="db_command", required=True)
    p_snaps = db_sub.add_parser("snapshots")
    p_snaps.add_argument("--batch-id", default=None)
    db_sub.add_parser("versions")
    p_merge = db_sub.add_parser("merge")
    p_merge.add_argument("--batch-id", default=None)
    p_merge.add_argument("--snapshot-id", default=None)
    p_merge.add_argument("--seg-id", type=int, default=None)
    p_merge.add_argument("--sentence-id", default=None)
    p_merge.add_argument(
        "--kind",
        default=None,
        choices=["adjacent_pair", "merge", "dedup", "timestamp_clip"],
    )
    p_review = db_sub.add_parser("review")
    p_review.add_argument("--batch-id", default=None)
    p_review.add_argument("--snapshot-id", default=None)
    p_review.add_argument("--seg-id", type=int, default=None)
    p_review.add_argument("--sentence-id", default=None)
    p_seg = db_sub.add_parser("segments")
    p_seg.add_argument("--batch-id", default=None)
    p_seg.add_argument("--snapshot-id", default=None)
    p_seg.add_argument("--seg-id", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.data_dir = Path(args.data_dir)
    if args.command == "generate":
        return cmd_generate(args)
    if args.command == "process":
        return cmd_process(args)
    if args.command == "verify":
        return cmd_verify(args)
    if args.command == "all":
        return cmd_all(args)
    if args.command == "db":
        return cmd_db(args)
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
