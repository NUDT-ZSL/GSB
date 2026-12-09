from __future__ import annotations

from pathlib import Path
from typing import Any

from . import (
    DEFAULT_PRODUCTION_SHARDS,
    DELIVERY_DISRUPT_SEED,
    EXTRA_DELIVERY_SEED,
    INTRA_ORDER_SEED,
)
from .inference import run_shard_config
from .utils import ensure_dir, write_json


def matrix_case_specs(production_shards: int = DEFAULT_PRODUCTION_SHARDS, performance_repeats: int = 3) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for shard_count in (1, 2, 4, 8):
        for intra_strategy in ("delivery_forward", "reverse"):
            specs.append(
                {
                    "case_id": f"n{shard_count:02d}_{intra_strategy}",
                    "shard_count": shard_count,
                    "delivery_strategy": "shuffle",
                    "delivery_seed": DELIVERY_DISRUPT_SEED,
                    "intra_strategy": intra_strategy,
                    "intra_seed": INTRA_ORDER_SEED,
                    "worker_threads": 2,
                    "purpose": "required-order-matrix",
                }
            )

    specs.extend(
        [
            {
                "case_id": "n04_hash_delivery_alt",
                "shard_count": 4,
                "delivery_strategy": "shuffle",
                "delivery_seed": EXTRA_DELIVERY_SEED,
                "intra_strategy": "hash",
                "intra_seed": INTRA_ORDER_SEED + 101,
                "worker_threads": 2,
                "purpose": "ownership-stress",
            },
            {
                "case_id": "n08_id_sort_delivery_alt",
                "shard_count": 8,
                "delivery_strategy": "shuffle",
                "delivery_seed": EXTRA_DELIVERY_SEED + 1,
                "intra_strategy": "sample_id_asc",
                "intra_seed": INTRA_ORDER_SEED + 202,
                "worker_threads": 2,
                "purpose": "ownership-stress",
            },
        ]
    )

    for repeat_index in range(max(1, performance_repeats)):
        specs.append(
            {
                "case_id": f"perf_n{production_shards:02d}_reverse_r{repeat_index}",
                "shard_count": production_shards,
                "delivery_strategy": "shuffle",
                "delivery_seed": DELIVERY_DISRUPT_SEED,
                "intra_strategy": "reverse",
                "intra_seed": INTRA_ORDER_SEED,
                "worker_threads": 2,
                "purpose": "performance-profile",
                "performance_repeat": repeat_index,
            }
        )

    # Keep the timing/profile workers on the same deterministic one-thread
    # sample kernel used by the independent reference.
    for spec in specs:
        spec["worker_threads"] = 1
    return specs


def run_matrix(
    root: str | Path,
    batch: str,
    matrix_id: str,
    production_shards: int = DEFAULT_PRODUCTION_SHARDS,
    performance_repeats: int = 3,
    start_method: str = "fork",
) -> dict[str, Any]:
    root = Path(root)
    matrix_dir = ensure_dir(root / "runs" / batch / matrix_id)
    cases_dir = ensure_dir(matrix_dir / "cases")
    specs = matrix_case_specs(production_shards, performance_repeats)

    case_reports: list[dict[str, Any]] = []
    for spec in specs:
        case_dir = cases_dir / spec["case_id"]
        report = run_shard_config(
            root=root,
            batch=batch,
            config=spec,
            run_dir=case_dir,
            start_method=start_method,
        )
        case_reports.append(report)

    performance_reports = [
        report
        for report, spec in zip(case_reports, specs)
        if spec.get("purpose") == "performance-profile"
    ]
    summary = {
        "matrix_id": matrix_id,
        "batch": batch,
        "root": str(root),
        "matrix_dir": str(matrix_dir),
        "production_shards": production_shards,
        "start_method": start_method,
        "case_count": len(case_reports),
        "cases": [
            {
                "case_id": spec["case_id"],
                "purpose": spec["purpose"],
                "config": spec,
                "run_dir": report["run_dir"],
                "report_path": str(Path(report["run_dir"]) / "run_report.json"),
                "pass": report["pass"],
                "wall_seconds": report["wall_seconds"],
                "label_mismatches": report["account_summary"]["label_mismatches"],
                "ownership_mismatches": report["account_summary"]["ownership_mismatches"],
                "max_relative_confidence_error": report["account_summary"]["max_relative_confidence_error"],
                "p99_relative_confidence_error": report["account_summary"]["p99_relative_confidence_error"],
            }
            for spec, report in zip(specs, case_reports)
        ],
        "performance_case_ids": [Path(report["run_dir"]).name for report in performance_reports],
        "performance_reports": performance_reports,
        "all_cases_pass": all(report["pass"] for report in case_reports),
    }
    write_json(matrix_dir / "matrix_summary.json", summary)
    print(
        f"[matrix] {batch} {matrix_id}: {len(case_reports)} cases, "
        f"all_pass={summary['all_cases_pass']}",
        flush=True,
    )
    return summary
