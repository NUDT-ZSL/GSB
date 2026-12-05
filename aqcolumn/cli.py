"""Command-line entry point for the offline columnar execution kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .pipeline import build_report, execute_pipeline
from .storage import BookkeepingStore, verify_trace_against_memory

DEFAULT_FILTER = (
    '{"op": "and", "nodes": ['
    '{"col": "site_id", "op": "ge", "value": 100}, '
    '{"col": "concentration", "op": "le", "value": 0.25}, '
    '{"col": "source", "op": "eq", "value": 1}'
    "]}"
)


def _parse_batch_sizes(text: str) -> list[int]:
    sizes = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not sizes:
        raise argparse.ArgumentTypeError("at least one batch size is required")
    if any(size <= 0 for size in sizes):
        raise argparse.ArgumentTypeError("batch sizes must be positive integers")
    return sizes


def _read_filter(path: str | None) -> str:
    if path is None:
        return DEFAULT_FILTER
    return Path(path).read_text(encoding="utf-8")


def _cmd_run(args: argparse.Namespace) -> int:
    expression_text = _read_filter(args.filter)
    db_path = Path(args.db)
    result = execute_pipeline(
        expression_text=expression_text,
        batch_sizes=_parse_batch_sizes(args.batches),
        db_path=db_path,
        seed=args.seed,
        null_dense=args.null_dense,
    )
    report = build_report(result)
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(f"run_id={result.run_id}")
    print(f"sqlite={db_path.resolve()}")
    print(f"rows={result.dataset.n_rows} filter_selected={len(result.final_rows)}")
    print(
        "cascade_matches_rowwise="
        f"{list(result.final_rows) == list(result.rowwise_rows)}"
    )
    print("initial_selectivity="
          f"{report['initial_predicate']['initial_selectivity']} "
          f"selection_vector_bytes="
          f"{report['initial_predicate']['selection_vector_bytes']}")
    for level in report["cascade_levels"]:
        print(
            f"  L{level['level_order']} sel={level['cumulative_selectivity']:.4f}"
            f" evaluated={level['evaluated_rows']} kept={level['selected_rows']}"
            f" null_out={level['null_eliminated']} bytes={level['vector_bytes']}"
        )
    for run in report["batch_runs"]:
        print(
            f"batch_size={run['batch_size']} batches={run['n_batches']}"
            f" states={run['state_counts']} vector_bytes={run['total_vector_bytes']}"
        )
    print(
        "duplicate_backfill_batches="
        f"{len(report['duplicate_backfill_batches'])} "
        f"backfill_affected_sites={report['backfill_affected_sites']}"
    )
    if args.report:
        print(f"report={Path(args.report).resolve()}")
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    with BookkeepingStore(args.db) as store:
        run_id = args.run_id if args.run_id is not None else store.latest_run_id()
        trace = store.trace_batch(
            run_id=run_id,
            batch_size=args.batch_size,
            batch_index=args.batch_index,
            site_id=args.site,
            pollutant=args.pollutant,
        )
    if not trace:
        print("no trace rows matched the request", file=sys.stderr)
        return 1
    print(f"run_id={run_id} batch_size={args.batch_size} "
          f"batch_index={trace[0].batch_index}")
    for row in trace:
        print(
            f"  L{row.level_order} expr={json.dumps(row.expression, ensure_ascii=False)}"
            f" evaluated={row.evaluated_rows} kept={row.selected_rows}"
            f" null_out={row.null_eliminated} sel={row.cumulative_selectivity:.4f}"
            f" bitmap={row.selected_bitmap.hex()}"
        )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    expression_text = _read_filter(args.filter)
    result = execute_pipeline(
        expression_text=expression_text,
        batch_sizes=_parse_batch_sizes(args.batches),
        db_path=args.db,
        seed=args.seed,
        null_dense=args.null_dense,
    )
    with BookkeepingStore(args.db) as store:
        ok = True
        for run in result.batch_runs:
            for record in run.records:
                ok &= verify_trace_against_memory(
                    store,
                    result.run_id,
                    result.table,
                    run.batch_size,
                    record.batch_index,
                    memory_runs=result.batch_runs,
                )
    aggregate_match = [
        _stats_tuple(left) == _stats_tuple(right)
        for left, right in zip(result.aggregations, result.rowwise_aggregations)
    ]
    print(f"trace_matches_memory={ok}")
    print(
        "cascade_matches_rowwise="
        f"{list(result.final_rows) == list(result.rowwise_rows)}"
    )
    print(
        "aggregation_matches_rowwise="
        f"{bool(aggregate_match) and all(aggregate_match)}"
    )
    return 0 if ok and all(aggregate_match) else 2


def _stats_tuple(group: object) -> tuple:
    return (
        group.site_id,
        group.pollutant,
        group.realtime_count,
        group.backfill_count,
        group.duplicate_rows_removed,
        round(group.mean_concentration, 12),
        group.exceedance_count,
        group.affected_by_backfill,
        group.backfill_global_rows,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aqcolumn",
        description="Offline columnar air-quality filter/aggregation kernel.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run the full pipeline")
    run_parser.add_argument("--filter", help="filter expression file (JSON or string)")
    run_parser.add_argument(
        "--batches", default="64,128,256",
        help="comma-separated batch size sequence (default: 64,128,256)",
    )
    run_parser.add_argument("--db", default="artifacts/aqcolumn.db", help="SQLite path")
    run_parser.add_argument("--report", default="artifacts/report.json",
                            help="JSON report path (empty string disables)")
    run_parser.add_argument("--seed", type=int, default=20260101)
    run_parser.add_argument("--null-dense", action="store_true",
                            help="generate the null-heavy acceptance sample")
    run_parser.set_defaults(func=_cmd_run)

    trace_parser = sub.add_parser("trace", help="trace one batch across levels")
    trace_parser.add_argument("--db", default="artifacts/aqcolumn.db")
    trace_parser.add_argument("--run-id", type=int)
    trace_parser.add_argument("--batch-size", type=int, required=True)
    trace_parser.add_argument("--batch-index", type=int, default=0)
    trace_parser.add_argument("--site", type=int)
    trace_parser.add_argument("--pollutant", type=int)
    trace_parser.set_defaults(func=_cmd_trace)

    verify_parser = sub.add_parser("verify", help="recompute and cross-check")
    verify_parser.add_argument("--filter")
    verify_parser.add_argument("--batches", default="64,128,256")
    verify_parser.add_argument("--db", default="artifacts/aqcolumn_verify.db")
    verify_parser.add_argument("--seed", type=int, default=20260101)
    verify_parser.add_argument("--null-dense", action="store_true")
    verify_parser.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "report", None) == "":
        args.report = None
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
