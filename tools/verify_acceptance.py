#!/usr/bin/env python3
"""Acceptance checks against the independent naive replay."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from spares_sre.engine import simulate
from spares_sre.normalize import load_scenario
from spares_sre.persistence import PersistenceError, ScenarioStore
from spares_sre.runner import build_run


def _load_naive(scenario_dir: str | Path) -> dict[str, Any]:
    script = Path(__file__).with_name("naive_replay.py")
    completed = subprocess.run(
        [sys.executable, str(script), "--scenario", str(scenario_dir)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "naive replay failed:\n"
            f"stdout:\n{completed.stdout}\n"
            f"stderr:\n{completed.stderr}"
        )
    return json.loads(completed.stdout)


def _first_set_difference(left: list[str], right: list[str]) -> str:
    left_set = set(left)
    right_set = set(right)
    return sorted(left_set.symmetric_difference(right_set))[0] if left_set != right_set else ""


def _compare_trace(
    main_result: dict[str, Any], naive_result: dict[str, Any]
) -> dict[str, Any]:
    main_trace = main_result["trace"]
    naive_trace = naive_result["trace"]
    if len(main_trace) != len(naive_trace):
        return {
            "consistent": False,
            "mismatch": {
                "event_id": None,
                "service_id": None,
                "field": "event_count",
                "detail": f"engine={len(main_trace)} naive={len(naive_trace)}",
            },
        }

    for mine, reference in zip(main_trace, naive_trace):
        event_id = mine["event_id"]
        if mine["event_id"] != reference["event_id"]:
            return {
                "consistent": False,
                "mismatch": {
                    "event_id": event_id,
                    "service_id": None,
                    "field": "event_order",
                    "detail": f"engine={mine['event_id']} naive={reference['event_id']}",
                },
            }

        if mine["affected_services"] != reference["affected_services"]:
            service = _first_set_difference(
                mine["affected_services"], reference["affected_services"]
            )
            return {
                "consistent": False,
                "mismatch": {
                    "event_id": event_id,
                    "service_id": service or None,
                    "field": "affected_services",
                    "detail": (
                        f"engine={mine['affected_services']} "
                        f"naive={reference['affected_services']}"
                    ),
                },
            }

        main_paths = mine["first_failure_paths"]
        naive_paths = reference["first_failure_paths"]
        for service_id in sorted(set(main_paths) | set(naive_paths)):
            mine_path = main_paths.get(service_id)
            reference_path = naive_paths.get(service_id)
            if mine_path is None or reference_path is None:
                return {
                    "consistent": False,
                    "mismatch": {
                        "event_id": event_id,
                        "service_id": service_id,
                        "field": "first_failure_path",
                        "detail": "path exists on only one side",
                    },
                }
            if (
                mine_path["path"] != reference_path["path"]
                or mine_path["depth"] != reference_path["depth"]
            ):
                return {
                    "consistent": False,
                    "mismatch": {
                        "event_id": event_id,
                        "service_id": service_id,
                        "field": "first_failure_path",
                        "detail": (
                            f"engine={mine_path['path']} "
                            f"naive={reference_path['path']}"
                        ),
                    },
                }

        for field in (
            "direct_fault_services",
            "recovered_services",
            "still_failed_services",
            "unreachable_due_to_upstream",
            "stage_summary",
            "station_summary",
            "affected_station_count",
            "total_stage_availability_loss",
        ):
            if mine.get(field) != reference.get(field):
                service = _first_set_difference(
                    mine.get("affected_services", []),
                    reference.get("affected_services", []),
                )
                if not service:
                    service = next(iter(mine.get("affected_services", [])), None)
                return {
                    "consistent": False,
                    "mismatch": {
                        "event_id": event_id,
                        "service_id": service,
                        "field": field,
                        "detail": "engine and naive replay values differ",
                    },
                }

    main_final = main_result["recovery_state"]
    naive_final = naive_result["final"]["recovery_state"]
    for field in (
        "affected_services",
        "recovered_services",
        "still_failed_services",
        "unreachable_due_to_upstream",
    ):
        if main_final[field] != naive_final[field]:
            service = _first_set_difference(main_final[field], naive_final[field])
            return {
                "consistent": False,
                "mismatch": {
                    "event_id": (
                        main_result["trace"][-1]["event_id"]
                        if main_result["trace"]
                        else None
                    ),
                    "service_id": service or None,
                    "field": f"recovery_state.{field}",
                    "detail": (
                        f"engine={main_final[field]} naive={naive_final[field]}"
                    ),
                },
            }
    return {"consistent": True, "mismatch": None}


def _check_determinism(scenario_dir: str | Path, main_result: dict[str, Any]) -> bool:
    scenario = load_scenario(scenario_dir)
    repeated = simulate(scenario, include_trace=True)
    return (
        repeated["trace"] == main_result["trace"]
        and repeated["failure_timetable"] == main_result["failure_timetable"]
    )


def _check_persistence(
    main_result: dict[str, Any], db_path: str | Path | None
) -> dict[str, Any]:
    if db_path is None:
        return {"checked": False, "consistent": True, "reason": "disabled"}
    try:
        with ScenarioStore(db_path) as store:
            exported = store.export_latest(main_result["scenario_id"])
    except PersistenceError as exc:
        return {"checked": True, "consistent": False, "reason": str(exc)}
    fields = ("input_fingerprint", "trace", "analysis", "recovery_state")
    differences = [field for field in fields if exported.get(field) != main_result.get(field)]
    return {
        "checked": True,
        "consistent": not differences,
        "differences": differences,
        "version": exported.get("persistence", {}).get("version"),
        "history_versions": [
            item["version"]
            for item in exported.get("persistence", {}).get("history_versions", [])
        ],
    }


def verify(
    scenario_dir: str | Path,
    db_path: str | Path | None = "artifacts/spares_sre.db",
    main_result_path: str | Path | None = None,
) -> dict[str, Any]:
    fresh = build_run(scenario_dir)
    source = "fresh"
    if main_result_path:
        path = Path(main_result_path)
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if loaded.get("input_fingerprint") == fresh["input_fingerprint"]:
                fresh = loaded
                source = str(path)
            else:
                source = f"{path} (stale fingerprint; fresh run used)"

    naive = _load_naive(scenario_dir)
    trace_check = _compare_trace(fresh, naive)
    deterministic = _check_determinism(scenario_dir, fresh)
    persistence = _check_persistence(fresh, db_path)

    isolation_checks = fresh["analysis"].get("isolation_nonincrease_checks", {})
    isolation_ok = all(isolation_checks.values())
    isolation_subset_ok = True
    for service_id, plans in fresh["analysis"].get("plans", {}).items():
        isolation = plans["isolation"]
        if isolation["after"]["affected_service_count"] > isolation["before"][
            "affected_service_count"
        ]:
            isolation_ok = False
        if not isolation["affected_services_subset_of_baseline"]:
            isolation_subset_ok = False

    passed = (
        trace_check["consistent"]
        and deterministic
        and isolation_ok
        and isolation_subset_ok
        and persistence["consistent"]
    )
    summary = {
        "passed": passed,
        "event_trace_consistent": trace_check["consistent"],
        "first_mismatch": trace_check["mismatch"],
        "recovery_replay_consistent": trace_check["consistent"],
        "deterministic_repeat": deterministic,
        "isolation_nonincrease_ok": isolation_ok,
        "isolation_subset_ok": isolation_subset_ok,
        "persistence_consistent": persistence["consistent"],
        "persistence_checked": persistence["checked"],
        "main_result_source": source,
        "event_count": fresh["event_count"],
        "candidate_roots": fresh["analysis"]["candidate_roots"],
        "final_affected_services": fresh["affected_services"],
        "final_recovery_state": fresh["recovery_state"],
    }
    return {
        "summary": summary,
        "checks": {
            "trace": trace_check,
            "determinism": {"consistent": deterministic},
            "isolation": {
                "nonincrease": isolation_checks,
                "subset_of_baseline": isolation_subset_ok,
            },
            "persistence": persistence,
        },
        "naive_summary": {
            "event_count": naive["event_count"],
            "final": naive["final"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="scenario/input")
    parser.add_argument("--main-result", default="artifacts/latest_run.json")
    parser.add_argument("--db", default="artifacts/spares_sre.db")
    parser.add_argument("--no-db", action="store_true")
    parser.add_argument("--out", default="artifacts/acceptance_report.json")
    args = parser.parse_args()
    report = verify(
        args.scenario,
        None if args.no_db else args.db,
        args.main_result,
    )
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["summary"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
