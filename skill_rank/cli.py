from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from .baseline import compare_with_full_rebuild
from .domain import BatchPayload, load_settings, load_vocabulary, parse_batch_file
from .generator import generate_batches
from .storage import SkillRankStore, StateError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "default.json"
DEFAULT_VOCAB = ROOT / "config" / "skill_vocabulary.json"
DEFAULT_BATCH_DIR = ROOT / "data" / "batches"
DEFAULT_DB = ROOT / "data" / "state.db"
DEFAULT_ARTIFACTS = ROOT / "artifacts"


def _json_dump(payload: Any, output: str | Path | None = None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if output is None:
        print(text)
        return
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    print(str(path))


def _open_store(args: argparse.Namespace) -> SkillRankStore:
    settings = load_settings(args.config)
    return SkillRankStore(args.db, settings)


def _parse_batch(
    path: Path, args: argparse.Namespace, vocabulary: set[str]
) -> BatchPayload:
    return parse_batch_file(
        path,
        vocabulary=vocabulary,
        allow_unknown_skills=bool(getattr(args, "allow_unknown_skills", False)),
    )


def _batch_paths(args: argparse.Namespace) -> list[Path]:
    explicit = list(getattr(args, "batches", None) or [])
    batch_dir = Path(getattr(args, "batch_dir", DEFAULT_BATCH_DIR))
    if explicit:
        paths = [Path(item) for item in explicit]
    else:
        paths = sorted(batch_dir.glob("batch_*.jsonl"), key=lambda item: item.name)
    if not paths:
        raise FileNotFoundError(f"no batch files found in {batch_dir}")
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"batch files do not exist: {missing}")
    return paths


def _install_stop_handlers() -> tuple[Callable[[], bool], Callable[[], None]]:
    stop = {"requested": False}

    def handler(signum: int, frame: object) -> None:
        del signum, frame
        stop["requested"] = True

    previous_int = signal.getsignal(signal.SIGINT)
    previous_term = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)
    except ValueError:
        pass

    def should_stop() -> bool:
        return bool(stop["requested"])

    def restore() -> None:
        try:
            signal.signal(signal.SIGINT, previous_int)
            signal.signal(signal.SIGTERM, previous_term)
        except ValueError:
            pass

    return should_stop, restore


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_batches(
        config_path=args.config,
        vocabulary_path=args.vocab,
        out_dir=args.out_dir,
        seed=args.seed,
        batch_count=args.batch_count,
        overwrite=args.overwrite,
    )
    _json_dump(manifest, args.output)
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    with _open_store(args) as store:
        payload = store.initialize()
        _json_dump(payload, args.output)
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    should_stop, restore = _install_stop_handlers()
    settings = load_settings(args.config)
    kill_after = int(os.environ.get("SKILL_RANK_DRILL_EXIT_AFTER_PARTITIONS", "0"))
    committed_partitions = {"count": 0}

    def drill_exit(category: str, outcome: dict[str, Any]) -> None:
        del category, outcome
        committed_partitions["count"] += 1
        if kill_after and committed_partitions["count"] >= kill_after:
            os._exit(137)

    try:
        vocabulary = load_vocabulary(args.vocab)
        paths = _batch_paths(args)
        payloads = [_parse_batch(path, args, vocabulary) for path in paths]
        seqs = [payload.batch_seq for payload in payloads]
        if len(seqs) != len(set(seqs)):
            raise StateError(f"duplicate batch sequences in input: {seqs}")
        payloads.sort(key=lambda item: item.batch_seq)

        results: list[dict[str, Any]] = []
        interrupted = False
        with SkillRankStore(args.db, settings) as store:
            reconcile = store.reconcile()
            for payload in payloads:
                if should_stop():
                    interrupted = True
                    break
                result = store.process_batch(
                    payload,
                    stop_requested=should_stop,
                    after_partition=drill_exit if kill_after else None,
                    reconcile_first=False,
                )
                results.append(result)
                if result["status"] in {"interrupted", "partial"}:
                    interrupted = True
                    break
            summary: dict[str, Any] = {
                "status": "interrupted" if interrupted else "completed",
                "processed_batches": results,
                "watermark_seq": store.watermark_seq(),
                "watermark_time": store.watermark_time(),
                "reconcile": reconcile,
            }
            if not interrupted and bool(getattr(args, "compare", False)):
                summary["comparison"] = compare_with_full_rebuild(store)
            _json_dump(summary, args.output)
            if (
                bool(getattr(args, "compare", False))
                and not summary["comparison"]["consistent"]
            ):
                return 1
            return 130 if interrupted else 0
    finally:
        restore()


def cmd_status(args: argparse.Namespace) -> int:
    with _open_store(args) as store:
        payload = store.status()
        payload["reconcile"] = store.reconcile()
        _json_dump(payload, args.output)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    with _open_store(args) as store:
        store.reconcile()
        payload = store.snapshot()
        if args.category is not None:
            payload["partitions"] = [
                item
                for item in payload["partitions"]
                if item["category"] == args.category
            ]
        _json_dump(payload, args.output)
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    with _open_store(args) as store:
        store.reconcile()
        payload = store.audit(args.batch, args.category)
        _json_dump(payload, args.output)
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    with _open_store(args) as store:
        reconcile = store.reconcile()
        result = compare_with_full_rebuild(store)
        result["reconcile"] = reconcile
        _json_dump(result, args.output)
        return 0 if result["consistent"] else 1


def cmd_recovery_drill(args: argparse.Namespace) -> int:
    import subprocess

    data_dir = Path(args.data_dir)
    batch_dir = data_dir / "batches"
    db_path = data_dir / "recovery_drill.db"
    generate_batches(
        config_path=args.config,
        vocabulary_path=args.vocab,
        out_dir=batch_dir,
        seed=args.seed,
        batch_count=args.batch_count,
        overwrite=True,
    )
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db_path) + suffix)
        if path.exists():
            path.unlink()

    paths = sorted(batch_dir.glob("batch_*.jsonl"), key=lambda item: item.name)
    command = [
        sys.executable,
        str(ROOT / "run.py"),
        "process",
        "--config",
        str(args.config),
        "--vocab",
        str(args.vocab),
        "--db",
        str(db_path),
        "--batch-dir",
        str(batch_dir),
    ]
    environment = dict(os.environ)
    environment["SKILL_RANK_DRILL_EXIT_AFTER_PARTITIONS"] = str(args.exit_after_partitions)
    child = subprocess.run(command, env=environment, check=False)
    if child.returncode != 137:
        raise RuntimeError(
            "recovery drill child was expected to exit with 137, "
            f"got {child.returncode}"
        )

    settings = load_settings(args.config)
    vocabulary = load_vocabulary(args.vocab)
    payloads = [parse_batch_file(path, vocabulary=vocabulary) for path in paths]
    interrupted_state: dict[str, Any]
    with SkillRankStore(db_path, settings) as store:
        interrupted_state = store.status()
        audit_rows = store.conn.execute(
            """
            SELECT a.category, a.batch_seq, a.resorted_element_count
            FROM audit_partitions AS a
            JOIN batches AS b ON b.batch_seq = a.batch_seq
            WHERE b.status = 'processing'
            ORDER BY a.category
            """
        ).fetchall()
    resumed_results: list[dict[str, Any]] = []
    with SkillRankStore(db_path, settings) as store:
        reconcile = store.reconcile()
        for payload in payloads:
            resumed_results.append(store.process_batch(payload))
        comparison = compare_with_full_rebuild(store)
        final_status = store.status()

    payload = {
        "status": "ok" if comparison["consistent"] else "mismatch",
        "forced_exit_code": child.returncode,
        "exit_after_partitions": args.exit_after_partitions,
        "interrupted": {
            "pending_batch": interrupted_state["pending_batch"],
            "watermark_seq": interrupted_state["watermark_seq"],
            "committed_partitions": [dict(row) for row in audit_rows],
        },
        "resume": {
            "reconcile": reconcile,
            "batch_results": resumed_results,
            "final_watermark_seq": final_status["watermark_seq"],
        },
        "comparison": {
            "consistent": comparison["consistent"],
            "checked_partition_count": comparison["checked_partition_count"],
            "checked_skill_count": comparison["checked_skill_count"],
            "mismatch_count": comparison["mismatch_count"],
        },
    }
    _json_dump(payload, args.output)
    return 0 if comparison["consistent"] else 1


def _write_demo_artifacts(
    store: SkillRankStore,
    manifest: dict[str, Any],
    results: Sequence[dict[str, Any]],
    artifacts_dir: Path,
    initial_snapshot: dict[str, Any],
    comparison: dict[str, Any],
) -> dict[str, str]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "manifest": artifacts_dir / "batch_manifest.json",
        "initial_rankings": artifacts_dir / "initial_rankings.json",
        "incremental_updates": artifacts_dir / "incremental_updates.json",
        "current_rankings": artifacts_dir / "current_rankings.json",
        "sliding_windows": artifacts_dir / "sliding_windows.json",
        "audit": artifacts_dir / "audit_ledger.json",
        "comparison": artifacts_dir / "baseline_comparison.json",
    }
    snapshot = store.snapshot()
    audits = [
        store.audit(int(result["batch_seq"]))
        for result in results
        if result["status"] != "already_processed"
    ]
    windows = {
        "watermark_seq": snapshot["watermark_seq"],
        "watermark_time": snapshot["watermark_time"],
        "window_width": snapshot["window_width"],
        "quantile": snapshot["quantile"],
        "partitions": [
            {
                "category": partition["category"],
                "windows": partition["windows"],
            }
            for partition in snapshot["partitions"]
        ],
    }
    payloads = {
        "manifest": manifest,
        "initial_rankings": initial_snapshot,
        "incremental_updates": {
            "watermark_seq": snapshot["watermark_seq"],
            "batches": results,
        },
        "current_rankings": snapshot,
        "sliding_windows": windows,
        "audit": {
            "watermark_seq": snapshot["watermark_seq"],
            "batches": audits,
        },
        "comparison": comparison,
    }
    for key, path in paths.items():
        path.write_text(
            json.dumps(payloads[key], ensure_ascii=False, indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
    return {key: str(path) for key, path in paths.items()}


def cmd_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    batch_dir = data_dir / "batches"
    db_path = Path(args.db)
    artifacts_dir = Path(args.artifacts_dir)

    manifest = generate_batches(
        config_path=args.config,
        vocabulary_path=args.vocab,
        out_dir=batch_dir,
        seed=args.seed,
        batch_count=args.batch_count,
        overwrite=True,
    )
    if args.reset_db:
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(db_path) + suffix)
            if path.exists():
                path.unlink()

    settings = load_settings(args.config)
    vocabulary = load_vocabulary(args.vocab)
    paths = sorted(batch_dir.glob("batch_*.jsonl"), key=lambda item: item.name)
    payloads = [
        parse_batch_file(path, vocabulary=vocabulary) for path in paths
    ]
    should_stop, restore = _install_stop_handlers()
    results: list[dict[str, Any]] = []
    try:
        with SkillRankStore(db_path, settings) as store:
            store.initialize()
            initial_snapshot: dict[str, Any] | None = None
            for index, payload in enumerate(payloads):
                if should_stop():
                    raise RuntimeError(
                        "demo interrupted before a complete partition; "
                        "rerun the process command to resume"
                    )
                result = store.process_batch(
                    payload, stop_requested=should_stop, reconcile_first=False
                )
                results.append(result)
                if result["status"] in {"interrupted", "partial"}:
                    raise RuntimeError(
                        "demo interrupted; durable progress is at "
                        f"batch {payload.batch_seq}"
                    )
                if index == 0:
                    initial_snapshot = store.snapshot()
            if initial_snapshot is None:
                initial_snapshot = store.snapshot()
            comparison = compare_with_full_rebuild(store)
            artifact_paths = _write_demo_artifacts(
                store,
                manifest,
                results,
                artifacts_dir,
                initial_snapshot,
                comparison,
            )
            final = {
                "status": "ok" if comparison["consistent"] else "mismatch",
                "db": str(db_path),
                "watermark_seq": store.watermark_seq(),
                "watermark_time": store.watermark_time(),
                "processed_batch_count": len(results),
                "comparison": {
                    "consistent": comparison["consistent"],
                    "checked_partition_count": comparison["checked_partition_count"],
                    "checked_skill_count": comparison["checked_skill_count"],
                    "mismatch_count": comparison["mismatch_count"],
                },
                "artifacts": artifact_paths,
            }
            _json_dump(final, args.output)
            return 0 if comparison["consistent"] else 1
    finally:
        restore()


def _add_store_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="ranking config JSON")
    parser.add_argument("--vocab", default=str(DEFAULT_VOCAB), help="skill vocabulary JSON")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite state path")
    parser.add_argument("--output", help="write JSON output to this path")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skill-rank",
        description="Incremental, auditable skill ranking with SQLite state.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic batches")
    generate.add_argument("--config", default=str(DEFAULT_CONFIG))
    generate.add_argument("--vocab", default=str(DEFAULT_VOCAB))
    generate.add_argument("--out-dir", default=str(DEFAULT_BATCH_DIR))
    generate.add_argument("--seed", type=int)
    generate.add_argument("--batch-count", type=int)
    generate.add_argument("--overwrite", action="store_true")
    generate.add_argument("--output")
    generate.set_defaults(func=cmd_generate)

    init = subparsers.add_parser("init", help="initialize/reconcile SQLite partitions")
    _add_store_arguments(init)
    init.set_defaults(func=cmd_init)

    process = subparsers.add_parser("process", help="apply one or more batches")
    _add_store_arguments(process)
    process.add_argument("--batch-dir", default=str(DEFAULT_BATCH_DIR))
    process.add_argument("--batches", nargs="+", help="explicit JSONL/JSON batch files")
    process.add_argument("--allow-unknown-skills", action="store_true")
    process.add_argument("--compare", action="store_true")
    process.set_defaults(func=cmd_process)

    status = subparsers.add_parser("status", help="show durable state and pending batch")
    _add_store_arguments(status)
    status.set_defaults(func=cmd_status)

    report = subparsers.add_parser("report", help="emit ordered indexes, ranks, windows")
    _add_store_arguments(report)
    report.add_argument("--category")
    report.set_defaults(func=cmd_report)

    audit = subparsers.add_parser("audit", help="trace one batch and partition audit rows")
    _add_store_arguments(audit)
    audit.add_argument("--batch", required=True, help="batch id or numeric batch_seq")
    audit.add_argument("--category")
    audit.set_defaults(func=cmd_audit)

    compare = subparsers.add_parser("compare", help="compare incremental state to full rebuild")
    _add_store_arguments(compare)
    compare.set_defaults(func=cmd_compare)

    drill = subparsers.add_parser(
        "recovery-drill",
        help="hard-exit after committed partitions, restart, resume, and compare",
    )
    drill.add_argument("--config", default=str(DEFAULT_CONFIG))
    drill.add_argument("--vocab", default=str(DEFAULT_VOCAB))
    drill.add_argument("--data-dir", default=str(ROOT / "data"))
    drill.add_argument("--seed", type=int)
    drill.add_argument("--batch-count", type=int)
    drill.add_argument("--exit-after-partitions", type=int, default=1)
    drill.add_argument("--output")
    drill.set_defaults(func=cmd_recovery_drill)

    demo = subparsers.add_parser("demo", help="generate, process, audit, and verify end to end")
    demo.add_argument("--config", default=str(DEFAULT_CONFIG))
    demo.add_argument("--vocab", default=str(DEFAULT_VOCAB))
    demo.add_argument("--data-dir", default=str(ROOT / "data"))
    demo.add_argument("--artifacts-dir", default=str(DEFAULT_ARTIFACTS))
    demo.add_argument("--db", default=str(DEFAULT_DB))
    demo.add_argument("--seed", type=int)
    demo.add_argument("--batch-count", type=int)
    demo.add_argument("--reset-db", action=argparse.BooleanOptionalAction, default=True)
    demo.add_argument("--output")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, FileNotFoundError, RuntimeError, StateError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
