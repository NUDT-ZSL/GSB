from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import UTC, format_date, format_timestamp, parse_date
from .parser import parse_documents, parsed_input_summary
from .reference import compute_reference


DEFAULT_SEED = 20261204


def _at(base: datetime, seconds: int) -> str:
    return format_timestamp(base + timedelta(seconds=seconds))


def _registration(
    *,
    instance_id: str,
    org_id: str,
    version: int,
    coverage_start: str,
    coverage_end: str,
    lease_seconds: int,
    grace_seconds: int,
    registered_at: str,
) -> dict[str, Any]:
    return {
        "instance_id": instance_id,
        "org_id": org_id,
        "version": version,
        "coverage_start": coverage_start,
        "coverage_end": coverage_end,
        "lease_seconds": lease_seconds,
        "grace_seconds": grace_seconds,
        "registered_at": registered_at,
    }


def _renewal(
    *,
    instance_id: str,
    event_seq: int,
    at: str,
    result: str,
) -> dict[str, Any]:
    return {
        "instance_id": instance_id,
        "event_seq": event_seq,
        "at": at,
        "result": result,
    }


def _build_documents(seed: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    base = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seed % 37)
    scenario_instances: dict[str, dict[str, Any]] = {
        "renewal_success_extends": {"instance_id": "museum-index-v1", "org_id": "museum-archive"},
        "renewal_timeout_expires": {
            "instance_id": "timeout-catalog-v1",
            "org_id": "ephemeral-auction",
        },
        "same_org_dual_versions": {
            "org_id": "auction-catalog",
            "instance_ids": ["auction-index-old-v1", "auction-index-new-v2"],
        },
        "overlapping_same_version": {
            "org_id": "university-special",
            "instance_ids": ["university-wide-v2", "university-overlap-v2"],
        },
        "all_instances_isolated": {
            "org_id": "isolated-auction-house",
            "instance_ids": ["isolated-catalog-v1", "isolated-catalog-v2"],
        },
    }

    registrations = [
        _registration(
            instance_id="museum-index-v1",
            org_id="museum-archive",
            version=1,
            coverage_start="1980-01-01",
            coverage_end="2005-12-31",
            lease_seconds=1200,
            grace_seconds=300,
            registered_at=_at(base, 0),
        ),
        _registration(
            instance_id="auction-index-old-v1",
            org_id="auction-catalog",
            version=1,
            coverage_start="1995-01-01",
            coverage_end="2015-12-31",
            lease_seconds=900,
            grace_seconds=150,
            registered_at=_at(base, 0),
        ),
        _registration(
            instance_id="auction-index-new-v2",
            org_id="auction-catalog",
            version=2,
            coverage_start="1995-01-01",
            coverage_end="2022-12-31",
            lease_seconds=1600,
            grace_seconds=200,
            registered_at=_at(base, 240),
        ),
        _registration(
            instance_id="university-wide-v2",
            org_id="university-special",
            version=2,
            coverage_start="1900-01-01",
            coverage_end="2025-12-31",
            lease_seconds=1000,
            grace_seconds=180,
            registered_at=_at(base, 0),
        ),
        _registration(
            instance_id="university-overlap-v2",
            org_id="university-special",
            version=2,
            coverage_start="2005-01-01",
            coverage_end="2018-12-31",
            lease_seconds=1000,
            grace_seconds=180,
            registered_at=_at(base, 200),
        ),
        _registration(
            instance_id="isolated-catalog-v1",
            org_id="isolated-auction-house",
            version=1,
            coverage_start="1950-01-01",
            coverage_end="1999-12-31",
            lease_seconds=600,
            grace_seconds=120,
            registered_at=_at(base, 0),
        ),
        _registration(
            instance_id="isolated-catalog-v2",
            org_id="isolated-auction-house",
            version=2,
            coverage_start="1950-01-01",
            coverage_end="2010-12-31",
            lease_seconds=600,
            grace_seconds=120,
            registered_at=_at(base, 100),
        ),
        _registration(
            instance_id="timeout-catalog-v1",
            org_id="ephemeral-auction",
            version=1,
            coverage_start="1970-01-01",
            coverage_end="2020-12-31",
            lease_seconds=500,
            grace_seconds=100,
            registered_at=_at(base, 0),
        ),
        {
            "instance_id": "never-visible-1",
            "org_id": "never-visible-institute",
            "version": None,
            "coverage_start": "2000-01-01",
            "coverage_end": "1990-12-31",
            "lease_seconds": 100,
            "grace_seconds": 20,
            "registered_at": _at(base, 0),
        },
    ]

    # Intentionally leave the renewal array in non-sorted sequence. The parser
    # must sort the same-timestamp events by event_seq before adjudication.
    renewals = [
        _renewal(
            instance_id="museum-index-v1",
            event_seq=11,
            at=_at(base, 720),
            result="success",
        ),
        _renewal(
            instance_id="museum-index-v1",
            event_seq=12,
            at=_at(base, 2100),
            result="success",
        ),
        _renewal(
            instance_id="museum-index-v1",
            event_seq=13,
            at=_at(base, 3400),
            result="failure",
        ),
        _renewal(
            instance_id="auction-index-old-v1",
            event_seq=30,
            at=_at(base, 300),
            result="success",
        ),
        _renewal(
            instance_id="auction-index-old-v1",
            event_seq=31,
            at=_at(base, 1700),
            result="failure",
        ),
        _renewal(
            instance_id="auction-index-new-v2",
            event_seq=32,
            at=_at(base, 1000),
            result="success",
        ),
        _renewal(
            instance_id="university-wide-v2",
            event_seq=42,
            at=_at(base, 500),
            result="success",
        ),
        _renewal(
            instance_id="university-wide-v2",
            event_seq=41,
            at=_at(base, 500),
            result="failure",
        ),
        _renewal(
            instance_id="timeout-catalog-v1",
            event_seq=51,
            at=_at(base, 450),
            result="failure",
        ),
        _renewal(
            instance_id="timeout-catalog-v1",
            event_seq=52,
            at=_at(base, 550),
            result="success",
        ),
    ]

    registrations_document = {
        "catalog_id": f"source-index-catalog-{seed}",
        "generator": "fixed-seed-source-index-generator",
        "seed": seed,
        "default_grace_seconds": 120,
        "registrations": registrations,
    }
    renewals_document = {
        "catalog_id": f"source-index-renewals-{seed}",
        "generator": "fixed-seed-source-index-generator",
        "seed": seed,
        "renewals": renewals,
    }
    scenario_document = {
        "base_logical_time": format_timestamp(base),
        "scenarios": scenario_instances,
    }
    return registrations_document, renewals_document, scenario_document


def _lease_state_at(expiry: datetime, at: datetime, grace_seconds: int) -> str:
    remaining = (expiry - at).total_seconds()
    if remaining <= 0:
        return "expired"
    if remaining <= grace_seconds:
        return "expiring"
    return "valid"


def _lease_truth(parsed: Any, reference: dict[str, Any]) -> dict[str, Any]:
    truth: dict[str, Any] = {}
    grouped: dict[str, list[Any]] = {}
    for event in parsed.events:
        grouped.setdefault(event.instance_id, []).append(event)
    for instance_id, instance in sorted(parsed.instances.items()):
        events = sorted(
            grouped.get(instance_id, []),
            key=lambda item: (item.at, item.event_seq, item.source_index),
        )
        expiry = instance.initial_expires_at
        renewal_truth = []
        for event in events:
            before = expiry
            was_expired = before <= event.at
            accepted = event.result == "success" and not was_expired
            if accepted:
                expiry += timedelta(seconds=instance.lease_seconds)
            renewal_truth.append(
                {
                    "event_seq": event.event_seq,
                    "at": format_timestamp(event.at),
                    "result": event.result,
                    "lease_expired_before": was_expired,
                    "accepted": accepted,
                    "expires_before": format_timestamp(before),
                    "expires_after": format_timestamp(expiry),
                    "lease_state_after": _lease_state_at(
                        expiry, event.at, instance.grace_seconds
                    ),
                }
            )
        trajectory = reference["state_trajectories"].get(instance_id, [])
        final_state = trajectory[-1] if trajectory else None
        truth[instance_id] = {
            "org_id": instance.org_id,
            "version": instance.version,
            "coverage": instance.coverage_dict(),
            "lease_seconds": instance.lease_seconds,
            "grace_seconds": instance.grace_seconds,
            "registered_at": format_timestamp(instance.registered_at),
            "initial_expires_at": format_timestamp(instance.initial_expires_at),
            "renewals": renewal_truth,
            "final_expires_at": (
                final_state["lease_expires_at"] if final_state is not None else format_timestamp(expiry)
            ),
            "final_lease_state": (
                final_state["lease_state"]
                if final_state is not None
                else _lease_state_at(expiry, instance.registered_at, instance.grace_seconds)
            ),
        }
    return truth


def _version_at(reference: dict[str, Any], logical_time: str) -> int | None:
    candidates = [
        snapshot["directory_version"]
        for snapshot in reference["snapshots"]
        if snapshot["logical_time"] <= logical_time
    ]
    return max(candidates) if candidates else None


def _gap_segments(
    coverage_start: date,
    coverage_end: date,
    query_start: date,
    query_end: date,
) -> list[dict[str, str]]:
    gaps = []
    if coverage_start > query_start:
        gap_end = min(query_end, coverage_start - timedelta(days=1))
        if query_start <= gap_end:
            gaps.append({"start": format_date(query_start), "end": format_date(gap_end)})
    if coverage_end < query_end:
        gap_start = max(query_start, coverage_end + timedelta(days=1))
        if gap_start <= query_end:
            gaps.append({"start": format_date(gap_start), "end": format_date(query_end)})
    return sorted(gaps, key=lambda item: item["start"])


def _expected_query(
    reference: dict[str, Any],
    *,
    logical_time: str,
    query_start: str,
    query_end: str,
) -> dict[str, Any]:
    version = _version_at(reference, logical_time)
    if version is None:
        raise RuntimeError("查询逻辑时刻之前没有目录快照")
    snapshot = next(
        item for item in reference["snapshots"] if item["directory_version"] == version
    )
    qs = parse_date(query_start)
    qe = parse_date(query_end)
    candidates = []
    for org_id, entry in sorted(snapshot["directory"].items()):
        if not entry["available"] or entry.get("source_coverage") is None:
            continue
        cs = parse_date(entry["source_coverage"]["start"])
        ce = parse_date(entry["source_coverage"]["end"])
        covers = cs <= qs and ce >= qe
        candidates.append(
            {
                "org_id": org_id,
                "instance_id": entry["source_instance_id"],
                "version": entry["source_version"],
                "coverage": entry["source_coverage"],
                "route_kind": entry["route_kind"],
                "covers_query": covers,
                "gaps": [] if covers else _gap_segments(cs, ce, qs, qe),
            }
        )
    candidates.sort(key=lambda item: (-int(item["version"]), str(item["instance_id"])))
    covering = [item for item in candidates if item["covers_query"]]
    routed = covering[0] if covering else None
    return {
        "directory_version": version,
        "query": {"start": format_date(qs), "end": format_date(qe)},
        "expected_hit": routed is not None,
        "expected_org_id": routed["org_id"] if routed else None,
        "expected_instance_id": routed["instance_id"] if routed else None,
        "expected_version": routed["version"] if routed else None,
        "missing_coverage": [
            {
                "org_id": item["org_id"],
                "instance_id": item["instance_id"],
                "version": item["version"],
                "gaps": item["gaps"],
            }
            for item in candidates
            if not item["covers_query"]
        ],
    }


def _scenario_checks(
    parsed: Any,
    reference: dict[str, Any],
    lease_truth: dict[str, Any],
    scenario_document: dict[str, Any],
) -> dict[str, Any]:
    base_time = datetime.fromisoformat(
        scenario_document["base_logical_time"].replace("Z", "+00:00")
    )
    success_at = format_timestamp(base_time + timedelta(seconds=720))
    museum_checks = lease_truth["museum-index-v1"]["renewals"]
    success_check = next(item for item in museum_checks if item["at"] == success_at)
    if not success_check["accepted"] or success_check["expires_after"] <= success_check["expires_before"]:
        raise RuntimeError("续期成功延长场景未成立")

    timeout_checks = lease_truth["timeout-catalog-v1"]["renewals"]
    late_check = next(item for item in timeout_checks if item["event_seq"] == 52)
    if late_check["accepted"]:
        raise RuntimeError("续期超时拒绝场景未成立")

    dual_check = any(
        item["version_lagging"]
        for checkpoint in reference["checkpoints"]
        for item in checkpoint["instances"].values()
        if item["org_id"] == "auction-catalog"
    )
    if not dual_check:
        raise RuntimeError("同机构双版本并存场景未成立")

    overlap_check = any(
        item["version_lagging"]
        for checkpoint in reference["checkpoints"]
        for item in checkpoint["instances"].values()
        if item["org_id"] == "university-special"
    )
    if not overlap_check:
        raise RuntimeError("同版本覆盖重叠场景未成立")

    fallback_snapshot = next(
        (
            snapshot
            for snapshot in reference["snapshots"]
            if snapshot["directory"]["isolated-auction-house"]["route_kind"] == "fallback"
        ),
        None,
    )
    if fallback_snapshot is None:
        raise RuntimeError("全机构隔离回退场景未成立")
    fallback = fallback_snapshot["directory"]["isolated-auction-house"]["fallback"]
    if not fallback or fallback["source_instance_id"] != "isolated-catalog-v2":
        raise RuntimeError("全机构隔离回退来源不正确")

    invalid_record = next(
        error
        for error in parsed.errors
        if error.get("instance_id") == "never-visible-1"
    )
    if invalid_record["code"] not in {"invalid_field", "missing_field"}:
        raise RuntimeError("非法注册记录未进入错误清单")

    first_snapshot = reference["snapshots"][0]
    never_visible_entry = first_snapshot["directory"].get("never-visible-institute")
    if (
        never_visible_entry is None
        or never_visible_entry["available"]
        or never_visible_entry["route_kind"] != "unavailable"
    ):
        raise RuntimeError("从未可见机构未标记无可用入口")

    return {
        "renewal_success_extends": True,
        "renewal_timeout_expires": True,
        "same_org_dual_versions": True,
        "overlapping_same_version": True,
        "all_instances_isolated_with_fallback": True,
        "invalid_record_isolated": True,
        "never_visible_institution": True,
    }


def generate_dataset(out_dir: str | Path, *, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    seed = int(seed)
    registrations_document, renewals_document, scenario_document = _build_documents(seed)
    parsed = parse_documents(
        registrations_document,
        renewals_document,
        default_grace_seconds=int(registrations_document["default_grace_seconds"]),
    )
    reference = compute_reference(parsed)
    lease_truth = _lease_truth(parsed, reference)
    scenario_checks = _scenario_checks(parsed, reference, lease_truth, scenario_document)

    base_time = scenario_document["base_logical_time"]
    query_specs = [
        {
            "name": "highest_version_covering_query",
            "logical_time": format_timestamp(
                datetime.fromisoformat(base_time.replace("Z", "+00:00")) + timedelta(seconds=1000)
            ),
            "query_start": "2016-01-01",
            "query_end": "2017-12-31",
        },
        {
            "name": "lexical_instance_tie_break",
            "logical_time": format_timestamp(
                datetime.fromisoformat(base_time.replace("Z", "+00:00")) + timedelta(seconds=700)
            ),
            "query_start": "1960-01-01",
            "query_end": "1965-12-31",
        },
        {
            "name": "coverage_gap_miss",
            "logical_time": reference["snapshots"][-1]["logical_time"],
            "query_start": "2026-01-01",
            "query_end": "2028-12-31",
        },
    ]
    queries = []
    for spec in query_specs:
        expected = _expected_query(
            reference,
            logical_time=spec["logical_time"],
            query_start=spec["query_start"],
            query_end=spec["query_end"],
        )
        queries.append({**spec, **expected})

    tie_query = queries[1]
    if (
        not tie_query["expected_hit"]
        or tie_query["expected_instance_id"] != "isolated-catalog-v2"
    ):
        raise RuntimeError("实例标识字典序稳定裁决场景未成立")
    miss_query = queries[2]
    if miss_query["expected_hit"] or not miss_query["missing_coverage"]:
        raise RuntimeError("覆盖缺口未命中场景未成立")

    truth = {
        "schema_version": 1,
        "seed": seed,
        "generator": "fixed-seed-source-index-generator",
        "clock": "logical-only",
        "scenario_document": scenario_document,
        "scenario_checks": scenario_checks,
        "input_summary": parsed_input_summary(parsed),
        "expected_validation_errors": parsed.errors,
        "lease_truth": lease_truth,
        "expected_state_trajectories": reference["state_trajectories"],
        "expected_snapshots": reference["snapshots"],
        "expected_latest_directory_version": reference["latest_directory_version"],
        "reference_rule": reference["routing_rule"],
    }

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    _write_json(out_path / "registrations.json", registrations_document)
    _write_json(out_path / "renewals.json", renewals_document)
    _write_json(out_path / "truth.json", truth)
    _write_json(out_path / "queries.json", {"seed": seed, "queries": queries})
    return {
        "out_dir": str(out_path),
        "seed": seed,
        "registrations": len(registrations_document["registrations"]),
        "valid_instances": len(parsed.instances),
        "validation_errors": len(parsed.errors),
        "renewals": len(parsed.events),
        "snapshots": len(reference["snapshots"]),
        "latest_directory_version": reference["latest_directory_version"],
        "queries": len(queries),
        "scenario_checks": scenario_checks,
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
