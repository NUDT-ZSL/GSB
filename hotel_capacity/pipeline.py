from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .analytic import analytic_results
from .config import AppConfig
from .demand import estimate_demand
from .gaps import build_gap_register
from .io import sha256_file
from .optimization import optimize_minimum_additions
from .reference import compare_simulations, run_reference_simulation
from .sensitivity import sensitivity_analysis
from .simulation import run_simulation
from .validation import validate_inputs


def _run_fingerprint(
    request_hash: str,
    shift_hash: str,
    config: AppConfig,
) -> str:
    payload = json.dumps(
        {
            "requests_sha256": request_hash,
            "shifts_sha256": shift_hash,
            "config": config.raw,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def run_pipeline(
    requests_path: str,
    shifts_path: str,
    config: AppConfig,
) -> dict[str, Any]:
    validation = validate_inputs(requests_path, shifts_path, config)
    request_hash = sha256_file(requests_path)
    shift_hash = sha256_file(shifts_path)
    fingerprint = _run_fingerprint(request_hash, shift_hash, config)

    demand = estimate_demand(validation.requests, config)
    baseline = run_simulation(validation.requests, validation.shifts, config)
    reference_baseline = run_reference_simulation(
        validation.requests, validation.shifts, config
    )
    analytic = analytic_results(demand, validation.shifts, config)
    main_solution = optimize_minimum_additions(
        validation.requests,
        validation.shifts,
        config,
        run_simulation,
        baseline_result=baseline,
    )
    reference_solution = optimize_minimum_additions(
        validation.requests,
        validation.shifts,
        config,
        run_reference_simulation,
        baseline_result=reference_baseline,
    )
    gap_register = build_gap_register(
        validation.requests,
        validation.shifts,
        baseline,
        demand,
        config,
    )
    sensitivity = sensitivity_analysis(
        validation.requests,
        validation.shifts,
        config,
        demand,
        gap_register,
        main_solution,
    )

    wait_comparison = compare_simulations(
        baseline, reference_baseline, config
    )
    recommended_comparison = compare_simulations(
        main_solution.recommended_result,
        reference_solution.recommended_result,
        config,
    )
    staffing_comparison = {
        "passed": (
            main_solution.ledger["status"] == reference_solution.ledger["status"]
            and main_solution.ledger["recommended_additions_per_shift"]
            == reference_solution.ledger["recommended_additions_per_shift"]
            and main_solution.ledger["total_additions"]
            == reference_solution.ledger["total_additions"]
            and recommended_comparison["passed"]
        ),
        "main_status": main_solution.ledger["status"],
        "reference_status": reference_solution.ledger["status"],
        "main_additions": main_solution.ledger["recommended_additions_per_shift"],
        "reference_additions": reference_solution.ledger[
            "recommended_additions_per_shift"
        ],
        "main_total_additions": main_solution.ledger["total_additions"],
        "reference_total_additions": reference_solution.ledger["total_additions"],
        "recommended_metrics_comparison": recommended_comparison,
    }
    reference_validation = {
        "passed": wait_comparison["passed"] and staffing_comparison["passed"],
        "baseline_wait_comparison": wait_comparison,
        "minimum_staffing_comparison": staffing_comparison,
        "wait_tolerance_minutes": config.reference_tolerance_minutes,
        "seat_tolerance": "zero additional seats and identical allocation vector",
        "allowed_difference_source": (
            "Only deterministic event-order conventions may differ. Both simulations "
            "batch same-timestamp completions before arrivals and use the same "
            "priority/FIFO/agent-selection policy."
        ),
    }
    if not reference_validation["passed"]:
        failed_categories = [
            item["category"]
            for item in wait_comparison.get("category_differences", [])
        ]
        reference_validation["localization"] = {
            "failed_categories": failed_categories,
            "request_differences": wait_comparison["request_comparison"][
                "differences"
            ],
            "staffing_comparison": staffing_comparison,
        }

    category_metrics = baseline.category_metrics
    all_current_met = all(
        metrics.get("sla_met") is True
        for metrics in category_metrics.values()
        if metrics.get("requests", 0) > 0
    )
    ledger = {
        "schema_version": "hotel-capacity-ledger/v1",
        "run_fingerprint": fingerprint,
        "input": {
            "requests_path": str(Path(requests_path).resolve()),
            "shifts_path": str(Path(shifts_path).resolve()),
            "config_path": (
                str(config.config_path.resolve())
                if config.config_path is not None
                else None
            ),
            "requests_sha256": request_hash,
            "shifts_sha256": shift_hash,
            "numpy_version": np.__version__,
            "seed": int(config.sensitivity.get("seed", 0)),
            "config": config.raw,
        },
        "validation": {
            "valid": not validation.rejections and not validation.coverage_gaps,
            "request_records": validation.request_count,
            "accepted_requests": len(validation.requests),
            "rejected_records": len(validation.rejections),
            "shift_records": validation.shift_count,
            "valid_shifts": validation.valid_shift_count,
            "coverage_gaps": validation.coverage_gaps,
            "rejection_policy": (
                "Invalid records are retained with reasons; accepted requests are never "
                "silently dropped or truncated."
            ),
        },
        "rejections": validation.rejections,
        "demand_estimation": demand,
        "simulation": {
            "assumptions": baseline.stats["policy"],
            "stats": baseline.stats,
            "categories": category_metrics,
            "unresolved_requests": baseline.unresolved_requests,
            "per_request": baseline.per_request,
            "authoritative_method": "discrete_event_simulation",
        },
        "analytic": analytic,
        "minimum_staffing": main_solution.ledger,
        "gap_register": gap_register,
        "sensitivity": sensitivity,
        "reference_validation": reference_validation,
        "summary": {
            "current_configuration_all_sla_met": all_current_met,
            "current_unresolved_requests": baseline.stats["requests_unresolved"],
            "minimum_total_additions": main_solution.ledger.get(
                "minimum_total_additions"
            ),
            "recommended_total_headcount": main_solution.ledger.get(
                "recommended_total_headcount"
            ),
            "largest_gap_category": gap_register.get("largest_gap_category"),
            "largest_gap_bucket": (
                {
                    "category": gap_register["largest_gap_bucket"]["category"],
                    "bucket_start": gap_register["largest_gap_bucket"][
                        "bucket_start"
                    ],
                    "priority": gap_register["largest_gap_bucket"]["priority"],
                }
                if gap_register.get("largest_gap_bucket")
                else None
            ),
            "most_sensitive_category": sensitivity.get(
                "most_sensitive_category"
            ),
            "most_sensitive_categories": sensitivity.get(
                "most_sensitive_categories", []
            ),
            "reference_validation_passed": reference_validation["passed"],
        },
    }
    return ledger
