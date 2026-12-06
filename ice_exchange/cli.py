from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .kernel import IceExchangeKernel, KernelError
from .model import (
    KERNEL_NAME,
    PARTITION_DATES,
    SCHEMA_VERSION,
    canonical_json,
    digest_value,
    pretty_json,
)
from .samples import initialize_database
from .store import fetch_active_rows


EXIT_CODES = {
    "E_USAGE": 2,
    "E_BATCH_NOT_FOUND": 11,
    "E_BATCH_OUT_OF_BOUNDS": 12,
    "E_SCHEMA_MISMATCH": 13,
    "E_BOUNDARY_VIOLATION": 14,
    "E_UNIQUE_CONFLICT": 15,
    "E_PARTITION_NOT_FOUND": 16,
    "E_INVALID_SEED": 17,
    "E_BATCH_NOT_STAGED": 18,
    "E_SIMULATED_EXCHANGE_CRASH": 19,
    "E_ROLLBACK_MISMATCH": 20,
    "E_INDEX_REBUILD_FAILED": 21,
    "E_VISIBILITY_MISMATCH": 22,
    "E_OUTPUT_WRITE_FAILED": 23,
    "E_INTERNAL": 99,
}

COMMANDS = (
    "run",
    "generate",
    "validate",
    "exchange",
    "snapshot",
    "conflicts",
    "access-path",
    "rollback",
)


class BusinessArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"E_USAGE: {message}", file=sys.stderr)
        raise SystemExit(EXIT_CODES["E_USAGE"])


def build_parser() -> BusinessArgumentParser:
    parser = BusinessArgumentParser(
        prog="python3 main.py",
        description=(
            "冰雕预览任务分区交换与全局唯一索引维护内核；"
            "run 命令按固定种子执行完整链路。"
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=COMMANDS,
        help="执行阶段，默认 run",
    )
    parser.add_argument("--seed", type=int, default=42, help="确定性样本种子")
    parser.add_argument(
        "--db",
        default="data/ice_exchange.db",
        help="SQLite 主数据库路径",
    )
    parser.add_argument(
        "--snapshot-dir",
        default=None,
        help="快照目录；默认 data/snapshots/seed_<seed>",
    )
    parser.add_argument(
        "--rollback-db",
        default="data/rollback/rollback_work.db",
        help="失败回滚演练数据库路径",
    )
    parser.add_argument(
        "--journal",
        default=None,
        help="事务日志路径；默认写入快照目录",
    )
    parser.add_argument(
        "--batch",
        default=None,
        help="指定批次；默认选择第一个无冲突且结构可交换批次",
    )
    parser.add_argument(
        "--healthy-exchange",
        action="store_true",
        help="关闭索引故障注入，用于健康交换对照",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="以缩进 JSON 输出到 stdout",
    )
    return parser


def _paths(args: argparse.Namespace) -> dict[str, Path]:
    snapshot_dir = (
        Path(args.snapshot_dir)
        if args.snapshot_dir
        else Path("data") / "snapshots" / f"seed_{args.seed}"
    )
    journal_path = (
        Path(args.journal)
        if args.journal
        else snapshot_dir / "transaction_journal.json"
    )
    return {
        "db": Path(args.db),
        "snapshot_dir": snapshot_dir,
        "rollback_db": Path(args.rollback_db),
        "journal": journal_path,
        "report": snapshot_dir / "report.json",
        "manifest": snapshot_dir / "manifest.json",
    }


def _validate_seed(seed: int) -> None:
    if seed < 0 or seed > 2**32 - 1:
        raise KernelError(
            "E_INVALID_SEED",
            "seed 必须位于 0..4294967295",
            context={"seed": seed},
        )


def _write_json(path: Path, payload: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(pretty_json(payload) + "\n", encoding="utf-8")
    except OSError as exc:
        raise KernelError(
            "E_OUTPUT_WRITE_FAILED",
            f"写入文件失败: {path}",
            context={"path": str(path), "error": str(exc)},
        ) from exc


def _select_batch(
    kernel: IceExchangeKernel,
    validation: dict[str, Any],
    conflicts: dict[str, Any],
    requested: str | None,
) -> str:
    if requested is not None:
        batch_id = requested
        batch_report = next(
            (
                batch
                for batch in validation["batches"]
                if batch["batch_id"] == batch_id
            ),
            None,
        )
        if batch_report is None:
            kernel.get_spec(batch_id)
            raise KernelError(
                "E_BATCH_NOT_FOUND",
                f"批次不存在: {batch_id}",
                context={"batch_id": batch_id},
            )
        if batch_report.get("error_code") == "E_BATCH_OUT_OF_BOUNDS":
            raise KernelError(
                "E_BATCH_OUT_OF_BOUNDS",
                f"批次目标分区越界: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "target_date": batch_report["target_partition"],
                    "allowed_partitions": list(PARTITION_DATES),
                },
            )
        if not batch_report["swap_eligible"]:
            differences = batch_report["structural_differences"]
            boundary_related = any(
                difference["kind"]
                in (
                    "partition_boundary_check",
                    "missing_boundary_check",
                )
                for difference in differences
            )
            schema_related = any(
                difference["kind"]
                not in (
                    "partition_boundary_check",
                    "missing_boundary_check",
                    "duplicate_check_declaration",
                )
                for difference in differences
            )
            boundary_data_violations = [
                violation
                for violation in batch_report["data_violations"]
                if violation["field"] == "submitted_date"
                or violation["reason"]
                in (
                    "submitted_date_outside_partition_boundary",
                    "invalid_submitted_date_type",
                    "invalid_submitted_date_format",
                )
            ]
            code = (
                "E_BOUNDARY_VIOLATION"
                if boundary_related or boundary_data_violations
                else "E_SCHEMA_MISMATCH"
            )
            if schema_related and not boundary_related and not boundary_data_violations:
                code = "E_SCHEMA_MISMATCH"
            raise KernelError(
                code,
                f"批次不可交换: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "structural_differences": differences,
                    "data_violations": batch_report["data_violations"],
                },
            )
        conflict_report = next(
            report
            for report in conflicts["batches"]
            if report["batch_id"] == batch_id
        )
        if conflict_report["has_conflicts"]:
            raise KernelError(
                "E_UNIQUE_CONFLICT",
                f"批次存在唯一键冲突: {batch_id}",
                context={
                    "batch_id": batch_id,
                    "conflicts": conflict_report["conflicts"],
                    "recommendation": conflict_report["recommendation"],
                },
            )
        return batch_id

    candidates = [
        report["batch_id"]
        for report in conflicts["batches"]
        if report["structural_status"]["swap_eligible"]
        and not report["has_conflicts"]
    ]
    if not candidates:
        raise KernelError(
            "E_UNIQUE_CONFLICT",
            "没有可安全交换的批次",
            context={"conflicts": conflicts},
        )
    return candidates[0]


def _run_full(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    _validate_seed(args.seed)
    paths = _paths(args)
    manifest = initialize_database(paths["db"], args.seed)
    with IceExchangeKernel(
        paths["db"],
        seed=args.seed,
        snapshot_dir=paths["snapshot_dir"],
    ) as kernel:
        validation = kernel.validate_all()
        conflicts = kernel.detect_all_conflicts()
        batch_id = _select_batch(
            kernel, validation, conflicts, args.batch
        )
        keys = kernel.visibility_keys(batch_id)
        pre_active_rows = fetch_active_rows(kernel.connection)

        partitions_before = kernel.capture_partition_snapshot(
            "before_exchange"
        )
        index_before = kernel.capture_index_snapshot("before_exchange")
        visibility_before = kernel.capture_visibility(
            "before_commit",
            keys=keys,
        )
        access_before = kernel.capture_access_path(
            "before_exchange",
            keys=keys,
        )
        rollback = kernel.simulate_failure_rollback(
            rollback_db_path=paths["rollback_db"],
            journal_path=paths["journal"],
            batch_id=batch_id,
        )

        exchange = kernel.perform_exchange(
            batch_id,
            simulate_index_fault=not args.healthy_exchange,
        )
        partitions_after = kernel.capture_partition_snapshot(
            "after_exchange"
        )
        index_after = kernel.capture_index_snapshot("after_exchange")
        post_active_rows = fetch_active_rows(kernel.connection)
        visibility_after = kernel.capture_visibility(
            "after_commit",
            keys=keys,
        )
        access_after = kernel.capture_access_path(
            "after_exchange",
            keys=keys,
        )
        index_faults = kernel.detect_index_faults(phase="after_exchange")
        rebuild = kernel.rebuild_global_index()
        index_after_rebuild = kernel.capture_index_snapshot("after_rebuild")
        visibility_after_rebuild = kernel.capture_visibility(
            "after_rebuild",
            keys=keys,
        )
        access_after_rebuild = kernel.capture_access_path(
            "after_rebuild",
            keys=keys,
        )
        visibility_comparison = kernel.compare_visibility(
            visibility_before,
            visibility_after,
            pre_active_rows,
            post_active_rows,
            after_rebuild_snapshot=visibility_after_rebuild,
        )
        access_comparison = kernel.compare_access_paths(
            access_before,
            access_after,
            access_after_rebuild,
        )

    artifacts = {
        "database": str(paths["db"]),
        "snapshot_dir": str(paths["snapshot_dir"]),
        "manifest": str(paths["manifest"]),
        "structure_validation": str(
            paths["snapshot_dir"] / "structure_validation.json"
        ),
        "conflicts": str(paths["snapshot_dir"] / "conflicts.json"),
        "partitions_before": str(
            paths["snapshot_dir"] / "partitions_before.json"
        ),
        "partitions_after": str(
            paths["snapshot_dir"] / "partitions_after.json"
        ),
        "global_index_before": str(
            paths["snapshot_dir"] / "global_index_before.json"
        ),
        "global_index_after": str(
            paths["snapshot_dir"] / "global_index_after.json"
        ),
        "global_index_after_rebuild": str(
            paths["snapshot_dir"] / "global_index_after_rebuild.json"
        ),
        "visibility_before": str(
            paths["snapshot_dir"] / "visibility_before.json"
        ),
        "visibility_after": str(
            paths["snapshot_dir"] / "visibility_after.json"
        ),
        "visibility_after_rebuild": str(
            paths["snapshot_dir"] / "visibility_after_rebuild.json"
        ),
        "visibility_comparison": str(
            paths["snapshot_dir"] / "visibility_comparison.json"
        ),
        "access_before": str(paths["snapshot_dir"] / "access_before.json"),
        "access_after": str(paths["snapshot_dir"] / "access_after.json"),
        "access_after_rebuild": str(
            paths["snapshot_dir"] / "access_after_rebuild.json"
        ),
        "access_path_comparison": str(
            paths["snapshot_dir"] / "access_path_comparison.json"
        ),
        "failure_rollback": str(
            paths["snapshot_dir"] / "failure_rollback.json"
        ),
        "transaction_journal": str(paths["journal"]),
        "rollback_database": str(paths["rollback_db"]),
        "report": str(paths["report"]),
    }
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kernel": KERNEL_NAME,
        "seed": args.seed,
        "status": "ok",
        "exit_code": 0,
        "selected_batch": kernel_spec(kernel, batch_id),
        "input": {
            "command": "run",
            "seed": args.seed,
            "batch": batch_id,
            "simulate_index_fault": not args.healthy_exchange,
            "database": str(paths["db"]),
            "snapshot_dir": str(paths["snapshot_dir"]),
        },
        "manifest": manifest,
        "structure_validation": validation,
        "partition_exchange": exchange,
        "partition_snapshots": {
            "before": partitions_before,
            "after": partitions_after,
        },
        "global_index_maintenance": {
            "before": index_before,
            "after_exchange": index_after,
            "after_exchange_faults": index_faults,
            "rebuild": rebuild,
            "after_rebuild": index_after_rebuild,
        },
        "visibility": {
            "before": visibility_before,
            "after": visibility_after,
            "after_rebuild": visibility_after_rebuild,
            "comparison": visibility_comparison,
        },
        "conflict_detection": conflicts,
        "access_path_comparison": {
            "before": access_before,
            "after_exchange": access_after,
            "after_rebuild": access_after_rebuild,
            "comparison": access_comparison,
        },
        "failure_rollback": rollback,
        "artifacts": artifacts,
        "conclusions": {
            "partition_exchange_landed": exchange["partition"][
                "exchange_landed"
            ],
            "global_index_faults_detected": index_faults[
                "affected_index_entry_count"
            ],
            "index_rebuilt": rebuild["rebuilt"],
            "index_direct_hit_verified": rebuild["direct_hit_verified"],
            "post_exchange_visibility_was_consistent": visibility_comparison[
                "post_snapshot_consistent"
            ],
            "after_rebuild_visibility_consistent": visibility_comparison[
                "after_rebuild_consistent"
            ],
            "fallback_query_count": access_comparison[
                "fallback_key_count"
            ],
            "fallback_queries_recovered": access_comparison[
                "all_fallback_queries_recovered"
            ],
            "rollback_restored": rollback["restored"],
        },
    }
    report_digest = digest_value(report)
    report["report_sha256"] = report_digest

    _write_json(paths["manifest"], manifest)
    _write_json(
        paths["snapshot_dir"] / "structure_validation.json", validation
    )
    _write_json(paths["snapshot_dir"] / "conflicts.json", conflicts)
    _write_json(
        paths["snapshot_dir"] / "partitions_before.json",
        partitions_before,
    )
    _write_json(
        paths["snapshot_dir"] / "partitions_after.json", partitions_after
    )
    _write_json(
        paths["snapshot_dir"] / "global_index_before.json", index_before
    )
    _write_json(
        paths["snapshot_dir"] / "global_index_after.json", index_after
    )
    _write_json(
        paths["snapshot_dir"] / "global_index_after_rebuild.json",
        index_after_rebuild,
    )
    _write_json(
        paths["snapshot_dir"] / "visibility_before.json",
        visibility_before,
    )
    _write_json(
        paths["snapshot_dir"] / "visibility_after.json",
        visibility_after,
    )
    _write_json(
        paths["snapshot_dir"] / "visibility_after_rebuild.json",
        visibility_after_rebuild,
    )
    _write_json(
        paths["snapshot_dir"] / "visibility_comparison.json",
        visibility_comparison,
    )
    _write_json(
        paths["snapshot_dir"] / "access_before.json", access_before
    )
    _write_json(
        paths["snapshot_dir"] / "access_after.json", access_after
    )
    _write_json(
        paths["snapshot_dir"] / "access_after_rebuild.json",
        access_after_rebuild,
    )
    _write_json(
        paths["snapshot_dir"] / "access_path_comparison.json",
        access_comparison,
    )
    _write_json(
        paths["snapshot_dir"] / "failure_rollback.json", rollback
    )
    _write_json(paths["report"], report)

    if not rollback["restored"]:
        raise KernelError(
            "E_ROLLBACK_MISMATCH",
            "失败回滚核验未通过",
            context={"unrestored_entries": rollback["unrestored_entries"]},
        )
    if not rebuild["rebuilt"] or not rebuild["direct_hit_verified"]:
        raise KernelError(
            "E_INDEX_REBUILD_FAILED",
            "全局唯一索引重建后未通过直接命中核验",
            context={
                "rebuild": {
                    "rebuilt": rebuild["rebuilt"],
                    "direct_hit_failed_keys": rebuild.get(
                        "direct_hit_failed_keys", []
                    ),
                }
            },
        )
    if not visibility_comparison["after_rebuild_consistent"]:
        raise KernelError(
            "E_VISIBILITY_MISMATCH",
            "索引重建后可见性仍不一致",
            context={"inconsistent_keys": visibility_comparison["inconsistent_keys"]},
        )
    return 0, report


def kernel_spec(kernel: IceExchangeKernel, batch_id: str) -> dict[str, Any]:
    spec = kernel.get_spec(batch_id)
    return {
        "batch_id": spec.batch_id,
        "target_date": spec.target_date,
        "table_name": spec.table_name,
        "row_count": len(spec.records),
        "description": spec.description,
    }


def _run_command(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    _validate_seed(args.seed)
    paths = _paths(args)
    manifest = initialize_database(paths["db"], args.seed)

    if args.command == "generate":
        _write_json(paths["manifest"], manifest)
        return 0, {
            "schema_version": SCHEMA_VERSION,
            "kernel": KERNEL_NAME,
            "seed": args.seed,
            "status": "ok",
            "database": str(paths["db"]),
            "manifest": manifest,
        }

    with IceExchangeKernel(
        paths["db"],
        seed=args.seed,
        snapshot_dir=paths["snapshot_dir"],
    ) as kernel:
        if args.command == "validate":
            validation = kernel.validate_all()
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": args.seed,
                "status": "ok",
                "structure_validation": validation,
            }
        if args.command == "conflicts":
            conflicts = kernel.detect_all_conflicts()
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": args.seed,
                "status": "ok",
                "conflict_detection": conflicts,
            }
        if args.command == "rollback":
            batch_id = args.batch or "batch_20251215_ok"
            rollback = kernel.simulate_failure_rollback(
                rollback_db_path=paths["rollback_db"],
                journal_path=paths["journal"],
                batch_id=batch_id,
            )
            _write_json(
                paths["snapshot_dir"] / "failure_rollback.json", rollback
            )
            if not rollback["restored"]:
                raise KernelError(
                    "E_ROLLBACK_MISMATCH",
                    "失败回滚核验未通过",
                    context={
                        "unrestored_entries": rollback["unrestored_entries"]
                    },
                )
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": args.seed,
                "status": "ok",
                "failure_rollback": rollback,
            }

        validation = kernel.validate_all()
        conflicts = kernel.detect_all_conflicts()
        batch_id = _select_batch(
            kernel, validation, conflicts, args.batch
        )
        keys = kernel.visibility_keys(batch_id)
        if args.command == "exchange":
            exchange = kernel.perform_exchange(
                batch_id,
                simulate_index_fault=not args.healthy_exchange,
            )
            faults = kernel.detect_index_faults(phase="after_exchange")
            rebuild = kernel.rebuild_global_index()
            if not rebuild["rebuilt"] or not rebuild["direct_hit_verified"]:
                raise KernelError(
                    "E_INDEX_REBUILD_FAILED",
                    "全局唯一索引重建后未通过直接命中核验",
                    context={
                        "direct_hit_failed_keys": rebuild.get(
                            "direct_hit_failed_keys", []
                        ),
                        "unique_conflicts": rebuild.get("unique_conflicts", []),
                    },
                )
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": args.seed,
                "status": "ok",
                "selected_batch": kernel_spec(kernel, batch_id),
                "partition_exchange": exchange,
                "index_faults": faults,
                "index_rebuild": rebuild,
            }

        pre_active_rows = fetch_active_rows(kernel.connection)
        visibility_before = kernel.capture_visibility(
            "before_commit", keys=keys
        )
        access_before = kernel.capture_access_path(
            "before_exchange", keys=keys
        )
        exchange = kernel.perform_exchange(
            batch_id,
            simulate_index_fault=not args.healthy_exchange,
        )
        post_active_rows = fetch_active_rows(kernel.connection)
        visibility_after = kernel.capture_visibility(
            "after_commit", keys=keys
        )
        access_after = kernel.capture_access_path(
            "after_exchange", keys=keys
        )
        faults = kernel.detect_index_faults(phase="after_exchange")
        rebuild = kernel.rebuild_global_index()
        visibility_rebuilt = kernel.capture_visibility(
            "after_rebuild", keys=keys
        )
        access_rebuilt = kernel.capture_access_path(
            "after_rebuild", keys=keys
        )
        visibility_comparison = kernel.compare_visibility(
            visibility_before,
            visibility_after,
            pre_active_rows,
            post_active_rows,
            after_rebuild_snapshot=visibility_rebuilt,
        )
        access_comparison = kernel.compare_access_paths(
            access_before, access_after, access_rebuilt
        )
        if args.command == "snapshot":
            if not visibility_comparison["after_rebuild_consistent"]:
                raise KernelError(
                    "E_VISIBILITY_MISMATCH",
                    "索引重建后可见性仍不一致",
                    context={
                        "inconsistent_keys": visibility_comparison[
                            "inconsistent_keys"
                        ]
                    },
                )
            return 0, {
                "schema_version": SCHEMA_VERSION,
                "kernel": KERNEL_NAME,
                "seed": args.seed,
                "status": "ok",
                "visibility": {
                    "before": visibility_before,
                    "after": visibility_after,
                    "after_rebuild": visibility_rebuilt,
                    "comparison": visibility_comparison,
                },
            }
        if not access_comparison["all_fallback_queries_recovered"]:
            raise KernelError(
                "E_INDEX_REBUILD_FAILED",
                "回退到全表扫描的查询未全部恢复到唯一索引路径",
                context={
                    "fallback_queries": access_comparison["fallback_queries"],
                },
            )
        return 0, {
            "schema_version": SCHEMA_VERSION,
            "kernel": KERNEL_NAME,
            "seed": args.seed,
            "status": "ok",
            "access_path_comparison": {
                "before": access_before,
                "after_exchange": access_after,
                "after_rebuild": access_rebuilt,
                "comparison": access_comparison,
            },
            "index_faults": faults,
            "index_rebuild": rebuild,
        }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            code, payload = _run_full(args)
        else:
            code, payload = _run_command(args)
    except KernelError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        if exc.context:
            print(
                canonical_json(
                    {
                        "error_code": exc.code,
                        "context": exc.context,
                    }
                ),
                file=sys.stderr,
            )
        return EXIT_CODES.get(exc.code, EXIT_CODES["E_INTERNAL"])
    except KeyboardInterrupt:
        print("E_INTERNAL: interrupted", file=sys.stderr)
        return EXIT_CODES["E_INTERNAL"]
    except Exception as exc:
        print(f"E_INTERNAL: {exc}", file=sys.stderr)
        return EXIT_CODES["E_INTERNAL"]
    if args.pretty:
        print(pretty_json(payload))
    else:
        print(canonical_json(payload))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
