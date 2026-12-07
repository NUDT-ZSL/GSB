"""Orchestration of main flow, reference comparison, and incremental audit."""

from __future__ import annotations

from typing import Any

from .admission import simulate
from .comparison import compare_decisions
from .config import scenario_to_dict
from .incremental import run_incremental
from .models import Scenario
from .reference import run_reference


def analyze_scenario(
    scenario: Scenario,
    *,
    include_incremental: bool = True,
) -> dict[str, Any]:
    main = simulate(scenario)
    reference_decisions = run_reference(scenario)
    comparison = compare_decisions(main["decisions"], reference_decisions)

    incremental = None
    if include_incremental and scenario.incremental_snapshot is not None:
        incremental = run_incremental(scenario)

    scenario_payload = scenario_to_dict(scenario)
    return {
        "scenario": {
            "seed": scenario.seed,
            "description": scenario.description,
            "pool": scenario_payload["pool"],
            "volumes": scenario_payload["volumes"],
            "retention_event_count": len(scenario.retention_events),
            "write_request_count": len(scenario.write_requests),
            "has_incremental_snapshot": scenario.incremental_snapshot is not None,
        },
        "overcommit": main["overcommit"],
        "retention_timeline": main["retention_timeline"],
        "admission": {
            "ordering_rule": (
                "batch_seq ascending; inside a batch priority descending; equal "
                "priority by request_seq ascending"
            ),
            "decisions": main["decisions"],
            "rejections": main["rejections"],
            "exhaustion": main["exhaustion"],
            "expansion": main["expansion"],
            "final_retention_bytes": main["final_retention_bytes"],
            "final_waterline_bytes": main["final_waterline_bytes"],
            "final_admitted_bytes": main["final_admitted_bytes"],
            "final_margin_bytes": main["final_margin_bytes"],
            "final_retention_by_volume": main["final_retention_by_volume"],
            "identity_checks": main["identity_checks"],
        },
        "reference": {
            "controller": (
                "independent recomputation from scratch per request; no shared "
                "stateful admission helpers"
            ),
            "decisions": reference_decisions,
            "comparison": comparison,
        },
        "incremental": incremental,
    }
