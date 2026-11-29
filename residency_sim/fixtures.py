"""Small hand-checkable fixture used by selftest and unit tests."""

from __future__ import annotations

from typing import Any

from .baseline import build_baseline, compare_execution_to_baseline
from .catalog import build_catalog
from .request_model import Request
from .scheduler import Simulator


def manual_raw_catalog() -> dict[str, Any]:
    """Three versions with two-byte tensors and small, hand-checkable sizes."""

    def group(
        group_id: str,
        kind: str,
        shape: list[int],
        activation: int = 10,
    ) -> dict[str, Any]:
        return {
            "group": group_id,
            "kind": kind,
            "shape": shape,
            "dtype_bytes": 2,
            "activation_peak_bytes": activation,
            "depends_on": [],
        }

    return {
        "schema_version": 1,
        "device_memory_bytes": 350,
        "shared_slot_capacity": 3,
        "reference_input_length": 10,
        "floor_quotas": {"A": 80, "B": 40},
        "versions": [
            {
                "version": "m1",
                "domains": ["A"],
                "deadline_priority": {"1": 1, "2": 2, "3": 3},
                "layers": [
                    group("core", "shared", [10, 5]),
                    group("alpha", "shared", [5, 5]),
                    group("p1", "private", [5, 2]),
                ],
            },
            {
                "version": "m2",
                "domains": ["A", "B"],
                "deadline_priority": {"1": 2, "2": 1, "3": 2},
                "layers": [
                    group("core", "shared", [10, 5]),
                    group("beta", "shared", [5, 5]),
                    group("p2", "private", [5, 2]),
                ],
            },
            {
                "version": "m3",
                "domains": ["B"],
                "deadline_priority": {"1": 3, "2": 2, "3": 1},
                "layers": [
                    group("core", "shared", [10, 5]),
                    group("beta", "shared", [5, 5]),
                    group("p3", "private", [5, 2]),
                ],
            },
        ],
    }


def manual_requests() -> list[Request]:
    def request(
        request_id: str,
        domain: str,
        arrival: int,
        deadline_level: int,
        deadline: int,
        input_length: int = 10,
    ) -> Request:
        return Request(
            request_id=request_id,
            domain=domain,
            dataset_id=f"{domain}.manual_dataset",
            field_digest=f"sha256:manual-{request_id.lower()}",
            input_length=input_length,
            arrival_time=arrival,
            expected_output_length=3,
            deadline_level=deadline_level,
            deadline_time=deadline,
            origin="manual",
        )

    return [
        request("R-B1", "B", 0, 3, 3),
        request("R-A2", "A", 0, 3, 3),
        request("R-A1", "A", 0, 1, 2),
        request("R-A3", "A", 1, 3, 4),
        request("R-B2", "B", 1, 3, 3),
        request("R-B3", "B", 1, 3, 3),
        request("R-B4", "B", 1, 1, 1, input_length=60),
        request("R-B5", "B", 1, 3, 3),
    ]


def run_manual_fixture() -> dict[str, Any]:
    catalog = build_catalog(manual_raw_catalog(), source_seed=7001)
    requests = manual_requests()
    simulator = Simulator(catalog, requests, events=[], seed=7001)
    result = simulator.run()
    baseline = build_baseline(catalog, requests)
    comparison = compare_execution_to_baseline(
        catalog, baseline, result["execution_records"]
    )

    expected_selection = {
        "R-A1": "m1",
        "R-A2": "m2",
        "R-A3": "m2",
        "R-B1": "m3",
        "R-B2": "m3",
        "R-B3": "m3",
        "R-B4": "m2",
        "R-B5": "m3",
    }
    selected_versions = {
        request_id: decision["selected_version"]
        for request_id, decision in result["final_decision_by_request"].items()
    }
    expected_statuses = {
        "R-A1": "EXECUTE",
        "R-A2": "EXECUTE",
        "R-A3": "EXECUTE",
        "R-B1": "EXECUTE",
        "R-B2": "EXECUTE",
        "R-B3": "EXECUTE",
        "R-B4": "REJECT",
        "R-B5": "EXECUTE",
    }
    final_statuses = {
        request_id: decision["status"]
        for request_id, decision in result["final_decision_by_request"].items()
    }
    wait_decision = next(
        decision
        for decision in result["decisions"]
        if decision["request_id"] == "R-B3"
        and decision["status"] == "WAIT"
    )
    reclaims = [
        item["group_id"]
        for switch in result["version_switches"]
        for item in switch["reclaimed"]
    ]
    alpha_reclaim_switch = next(
        (
            switch
            for switch in result["version_switches"]
            if any(item["group_id"] == "alpha" for item in switch["reclaimed"])
        ),
        None,
    )
    retained_on_alpha_reclaim = (
        {
            item["group_id"]
            for item in alpha_reclaim_switch["retained"]
        }
        if alpha_reclaim_switch is not None
        else set()
    )
    checks = {
        "selection_matches_hand_calculation": (
            selected_versions == expected_selection
        ),
        "decision_status_matches_hand_calculation": (
            final_statuses == expected_statuses
        ),
        "peak_equals_hand_calculated_350_bytes": (
            max(row["peak_bytes"] for row in result["memory_curve"]) == 350
        ),
        "floor_protected_wait_observed": (
            wait_decision["reason_code"] == "DOMAIN_FLOOR_PROTECTED"
            and wait_decision["protected_floor_bytes"] == 80
        ),
        "deadline_rejection_observed": (
            result["final_decision_by_request"]["R-B4"]["reason_code"]
            == "DEADLINE_EXPIRED"
        ),
        "alpha_zero_reference_reclaimed": "alpha" in reclaims,
        "still_referenced_shared_groups_retained": {
            "core",
            "beta",
        }.issubset(retained_on_alpha_reclaim),
        "baseline_all_match": comparison["all_match"],
        "slot_refcount_audit": result["slot_refcount_audit"]["status"]
        == "PASS",
    }
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "hand_calculation": {
            "selected_versions": expected_selection,
            "final_statuses": expected_statuses,
            "request_memory": {
                "m1_private_plus_activation": 50,
                "m2_private_plus_activation": 50,
                "m3_private_plus_activation": 50,
                "shared_core": 100,
                "shared_alpha": 50,
                "shared_beta": 50,
                "peak_at_time_0": 350,
            },
            "expected_wait": {
                "request_id": "R-B3",
                "reason_code": "DOMAIN_FLOOR_PROTECTED",
                "protected_floor_bytes": 80,
            },
        },
        "actual": {
            "final_statuses": final_statuses,
            "selected_versions": selected_versions,
            "peak_bytes": max(
                row["peak_bytes"] for row in result["memory_curve"]
            ),
            "reclaimed_group_ids": reclaims,
            "wait_decision": {
                "request_id": wait_decision["request_id"],
                "attempt": wait_decision["attempt"],
                "time": wait_decision["time"],
                "reason_code": wait_decision["reason_code"],
                "protected_floor_bytes": wait_decision[
                    "protected_floor_bytes"
                ],
            },
            "baseline_all_match": comparison["all_match"],
            "slot_refcount_audit": result["slot_refcount_audit"]["status"],
            "memory_curve": result["memory_curve"],
            "decisions": [
                {
                    "request_id": decision["request_id"],
                    "attempt": decision["attempt"],
                    "time": decision["time"],
                    "status": decision["status"],
                    "selected_version": decision["selected_version"],
                    "reason_code": decision["reason_code"],
                }
                for decision in result["decisions"]
            ],
        },
        "result": result,
        "baseline": baseline,
        "comparison": comparison,
    }
