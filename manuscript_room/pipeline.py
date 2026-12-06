from __future__ import annotations

from pathlib import Path
from typing import Any

from .advice import build_batch_advice
from .engine import (
    evaluate_dataset,
    half_life_monotonicity_check,
    run_session,
    truth_check,
)
from .incremental import incremental_append
from .loader import load_dataset
from .report import serialize_run
from .storage import SnapshotStore


def _expected_error_codes() -> set[str]:
    return {
        "conflicting_duplicate_version",
        "unknown_topic_tag",
        "unknown_event_version",
        "unknown_event_topic",
        "unknown_action_type",
        "invalid_event_timestamp",
        "unknown_session",
    }


def execute_pipeline(
    payload: dict[str, Any],
    *,
    database_path: str | Path,
    reset_database: bool = True,
) -> dict[str, Any]:
    dataset = load_dataset(payload)
    top_n = dataset.config.top_n
    runs = evaluate_dataset(dataset)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "generator": payload.get("generator", {}),
        "top_n": top_n,
        "loading": {
            "accepted_version_count": len(dataset.version_order),
            "accepted_event_count": sum(
                len(events)
                for events in dataset.events_by_session.values()
            ),
            "error_count": len(dataset.errors),
            "errors": [error.to_dict() for error in dataset.errors],
            "topic_alias_table": dict(dataset.topic_aliases),
            "canonical_topics": list(dataset.canonical_topics),
            "accepted_version_ids": list(dataset.version_order),
            "sessions": {
                session_id: len(dataset.events_by_session.get(session_id, []))
                for session_id in dataset.sessions
            },
        },
        "config": {
            "action_weights": dict(dataset.config.action_weights),
            "increment_tau_seconds": dataset.config.increment_tau_seconds,
            "recommendation_weights": {
                "interest": dataset.config.recommendation_interest_weight,
                "similarity": dataset.config.recommendation_similarity_weight,
            },
            "tie_threshold": dataset.config.tie_threshold,
            "active_interest_threshold": dataset.config.active_interest_threshold,
            "retained_topic_threshold": dataset.config.retained_topic_threshold,
        },
        "sessions": [
            serialize_run(dataset, runs[session_id])
            for session_id in dataset.sessions
        ],
    }

    db_path = Path(database_path)
    if reset_database and db_path.exists():
        db_path.unlink()
    incremental_case = payload.get("incremental_case")
    incremental_report: dict[str, Any] | None = None
    save_results: list[dict[str, Any]] = []
    base_snapshot: dict[str, Any] | None = None
    appended_snapshot: dict[str, Any] | None = None

    with SnapshotStore(db_path) as store:
        if isinstance(incremental_case, dict):
            session_id = incremental_case.get("session_id")
            base_count = incremental_case.get("base_event_count")
            if session_id in runs and isinstance(base_count, int):
                events = dataset.events_by_session[session_id]
                bounded_base_count = max(0, min(base_count, len(events)))
                previous_recommendations = None
                previous_distribution = None
                compare_id = dataset.sessions[session_id].compare_to_session_id
                if compare_id and compare_id in runs:
                    previous_recommendations = runs[compare_id].recommendations
                    previous_distribution = runs[compare_id].distribution
                base_run = run_session(
                    dataset,
                    session_id,
                    events=events[:bounded_base_count],
                    previous_recommendations=previous_recommendations,
                    previous_distribution=previous_distribution,
                )
                base_snapshot = store.save_snapshot(base_run)
                save_results.append(base_snapshot)
                appended = incremental_append(
                    dataset,
                    base_run,
                    events[bounded_base_count:],
                    full_run=runs[session_id],
                )
                appended_run = appended["run"]
                appended_snapshot = store.save_snapshot(appended_run)
                save_results.append(appended_snapshot)
                incremental_report = {
                    "session_id": session_id,
                    "base_event_count": bounded_base_count,
                    "appended_event_count": appended["added_event_count"],
                    "appended_event_ids": appended["added_event_ids"],
                    "base_dominant_topics": list(
                        base_run.dominant_topics
                    ),
                    "appended_dominant_topics": list(
                        appended_run.dominant_topics
                    ),
                    "dependency": appended["dependency"],
                    "full_recompute_comparison": appended[
                        "full_recompute_comparison"
                    ],
                    "base_recommendations": list(
                        base_run.recommendations
                    ),
                    "appended_recommendations": list(
                        appended_run.recommendations
                    ),
                }
            for other_session_id in dataset.sessions:
                if other_session_id == session_id:
                    continue
                save_results.append(
                    store.save_snapshot(runs[other_session_id])
                )
        else:
            for session_id in dataset.sessions:
                save_results.append(
                    store.save_snapshot(runs[session_id])
                )

        stats = store.stats()
        old_lookup = None
        if base_snapshot is not None and appended_snapshot is not None:
            old_lookup_raw = store.load_snapshot(
                incremental_case["session_id"],
                base_snapshot["trajectory_version"],
            )
            old_lookup = {
                "found": old_lookup_raw is not None,
                "trajectory_version": (
                    old_lookup_raw["trajectory_version"]
                    if old_lookup_raw
                    else None
                ),
                "content_hash": (
                    old_lookup_raw["content_hash"]
                    if old_lookup_raw
                    else None
                ),
                "event_count": (
                    old_lookup_raw["payload"]["event_count"]
                    if old_lookup_raw
                    else None
                ),
            }
        current_raw = store.load_current(incremental_case["session_id"]) if incremental_case else None
        current_lookup = (
            {
                "found": True,
                "trajectory_version": int(
                    current_raw["trajectory_version"]
                ),
                "content_hash": current_raw["content_hash"],
                "event_count": current_raw["payload"]["event_count"],
                "recommendation_count": len(
                    current_raw["payload"]["recommendations"]
                ),
            }
            if current_raw
            else None
        )
        session_versions = (
            store.list_versions(incremental_case["session_id"])
            if incremental_case
            else []
        )
        database_report = {
            "stats": stats,
            "saves": save_results,
            "old_version_lookup": old_lookup,
            "current_lookup": current_lookup,
            "snapshot_versions": session_versions,
            "version_change_detected": bool(
                old_lookup
                and current_lookup
                and old_lookup["content_hash"] != current_lookup["content_hash"]
            ),
            "old_version_preserved": bool(
                old_lookup
                and old_lookup["found"]
                and current_lookup
                and current_lookup["found"]
            ),
        }

    report["incremental"] = incremental_report
    report["database"] = database_report
    report["batch_advice"] = build_batch_advice(dataset, runs)

    truth_checks = []
    for session_id, run in runs.items():
        check = truth_check(run, dataset.sessions[session_id].truth, dataset)
        truth_checks.append(
            {
                "session_id": session_id,
                "passed": check["passed"],
                "details": check,
            }
        )
    present_error_codes = {error.code for error in dataset.errors}
    expected_codes = _expected_error_codes()
    alias_ok = all(
        dataset.topic_aliases.get(alias) == canonical
        for alias, canonical in (
            ("源流", "历史源流"),
            ("校勘", "版本校勘"),
            ("译本比较", "译注比较"),
            ("刻工", "刊刻工艺"),
        )
    )
    monotonic = half_life_monotonicity_check(dataset)
    incremental_comparison = (
        incremental_report["full_recompute_comparison"]
        if incremental_report
        else None
    )
    incremental_dependency = (
        incremental_report["dependency"] if incremental_report else None
    )
    switch_checks = [
        item["preference_switch"]
        for item in report["sessions"]
        if item["preference_switch"].get("available")
    ]
    db_ok = bool(
        database_report["version_change_detected"]
        and database_report["old_version_preserved"]
        and database_report["stats"]["snapshot_count"] >= 3
    )
    checks = [
        {
            "name": "装载错误完整清单",
            "passed": expected_codes.issubset(present_error_codes),
            "observed_codes": sorted(present_error_codes),
            "expected_codes": sorted(expected_codes),
        },
        {
            "name": "别名主题规范化",
            "passed": alias_ok,
        },
        {
            "name": "生成器真值与主导主题/整理顺序",
            "passed": all(item["passed"] for item in truth_checks),
            "sessions": truth_checks,
        },
        {
            "name": "半衰期单调关系",
            "passed": monotonic["passed"],
            "details": monotonic,
        },
        {
            "name": "偏好切换衰减超车",
            "passed": bool(
                switch_checks and all(item["passed"] for item in switch_checks)
            ),
            "details": switch_checks,
        },
        {
            "name": "区间回溯与全量逐项数值一致",
            "passed": bool(
                incremental_comparison
                and incremental_comparison["consistent"]
            ),
            "details": incremental_comparison,
        },
        {
            "name": "区间外得分与名次保持",
            "passed": bool(
                incremental_dependency
                and incremental_dependency["unaffected_verification"]["passed"]
            ),
            "details": (
                incremental_dependency["unaffected_verification"]
                if incremental_dependency
                else None
            ),
        },
        {
            "name": "SQLite 新版本替换与旧快照保留",
            "passed": db_ok,
            "details": database_report,
        },
    ]
    report["acceptance"] = {
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
    }
    return report
