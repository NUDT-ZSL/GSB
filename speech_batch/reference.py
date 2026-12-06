"""Independent recomputation checks for persisted or emitted batch accounting."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .util import as_decimal, decimal_text


def _dec(value: Any, default: str = "0") -> Decimal:
    if value is None:
        return Decimal(default)
    return as_decimal(value)


def _close(left: Decimal, right: Decimal, tolerance: Decimal) -> bool:
    return abs(left - right) <= tolerance


def _event_jobs(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = {}
    for event in result.get("events", []):
        if not isinstance(event, dict):
            continue
        job_id = event.get("job_id")
        if job_id is None:
            continue
        jobs.setdefault(str(job_id), event)
    return jobs


def _recompute_from_jobs(
    job_ids: list[str],
    event_by_id: dict[str, dict[str, Any]],
    price: Decimal,
) -> dict[str, Decimal | int]:
    durations: list[Decimal] = []
    missing: list[str] = []
    for job_id in job_ids:
        event = event_by_id.get(job_id)
        if event is None:
            missing.append(job_id)
            continue
        durations.append(_dec(event.get("audio_duration")))
    if missing or not durations:
        return {"missing": len(missing), "member_count": len(durations)}
    occupied = max(durations)
    effective = sum(durations, Decimal(0))
    fill = Decimal(len(durations)) * occupied
    hole = fill - effective
    return {
        "member_count": len(durations),
        "occupied_duration": occupied,
        "effective_duration": effective,
        "fill_duration": fill,
        "hole_duration": hole,
        "hole_rate": hole / fill if fill else Decimal(0),
        "fill_cost": fill * price,
        "missing": 0,
    }


def verify_result_dict(
    result: dict[str, Any],
    tolerance: Decimal | None = None,
) -> dict[str, Any]:
    """Recompute per-batch and per-candidate metrics without using scheduler code."""
    config = result.get("config", {})
    price = _dec(config.get("cost_unit_price", 0))
    tolerance = tolerance if tolerance is not None else _dec(
        config.get("cost_tolerance", "0.000001")
    )
    event_by_id = _event_jobs(result)
    errors: list[dict[str, Any]] = []
    checked_batches = 0
    checked_candidates = 0

    for batch in result.get("batches", []):
        checked_batches += 1
        batch_id = batch.get("batch_id")
        job_ids = list(batch.get("job_order") or [])
        computed = _recompute_from_jobs(job_ids, event_by_id, price)
        if computed.get("missing"):
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "missing_event_for_member",
                    "job_ids": job_ids,
                }
            )
            continue
        expected = {
            "member_count": computed["member_count"],
            "occupied_duration": computed["occupied_duration"],
            "effective_duration": computed["effective_duration"],
            "fill_duration": computed["fill_duration"],
            "hole_duration": computed["hole_duration"],
            "hole_rate": computed["hole_rate"],
            "fill_cost": computed["fill_cost"],
        }
        for field, expected_value in expected.items():
            actual = batch.get(field)
            if isinstance(expected_value, Decimal):
                if not _close(_dec(actual), expected_value, tolerance):
                    errors.append(
                        {
                            "scope": "batch",
                            "id": batch_id,
                            "error": "metric_mismatch",
                            "field": field,
                            "expected": decimal_text(expected_value),
                            "actual": actual,
                        }
                    )
            elif actual != expected_value:
                errors.append(
                    {
                        "scope": "batch",
                        "id": batch_id,
                        "error": "member_count_mismatch",
                        "expected": expected_value,
                        "actual": actual,
                    }
                )

        members = batch.get("members", [])
        if len(members) != batch.get("member_count"):
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "member_list_length_mismatch",
                }
            )
        allocations = sum((_dec(member.get("cost_allocation")) for member in members), Decimal(0))
        if not _close(allocations, _dec(batch.get("fill_cost")), tolerance):
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "member_cost_allocation_mismatch",
                    "expected": decimal_text(_dec(batch.get("fill_cost"))),
                    "actual": decimal_text(allocations),
                }
            )
        hole_allocations = sum((_dec(member.get("hole_allocation")) for member in members), Decimal(0))
        if not _close(hole_allocations, _dec(batch.get("hole_duration")) * price, tolerance):
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "member_hole_allocation_mismatch",
                    "expected": decimal_text(_dec(batch.get("hole_duration")) * price),
                    "actual": decimal_text(hole_allocations),
                }
            )
        if batch.get("within_cost_limit") and _dec(batch.get("fill_cost")) > _dec(
            batch.get("cost_limit")
        ) + tolerance:
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "batch_over_limit_marked_within",
                }
            )
        sort_keys = [
            (
                _dec(member.get("original_arrival_time")),
                str(member.get("job_id")),
            )
            for member in members
        ]
        if sort_keys != sorted(sort_keys):
            errors.append(
                {
                    "scope": "batch",
                    "id": batch_id,
                    "error": "member_layout_not_in_arrival_order",
                }
            )

    for candidate in result.get("candidates", []):
        checked_candidates += 1
        candidate_id = candidate.get("candidate_id")
        computed = _recompute_from_jobs(
            list(candidate.get("member_job_ids") or []), event_by_id, price
        )
        if computed.get("missing"):
            errors.append(
                {
                    "scope": "candidate",
                    "id": candidate_id,
                    "error": "missing_event_for_candidate_member",
                }
            )
            continue
        for field in (
            "occupied_duration",
            "effective_duration",
            "fill_duration",
            "hole_duration",
            "hole_rate",
            "fill_cost",
        ):
            if not _close(
                _dec(candidate.get(field)), _dec(computed[field]), tolerance
            ):
                errors.append(
                    {
                        "scope": "candidate",
                        "id": candidate_id,
                        "error": "metric_mismatch",
                        "field": field,
                        "expected": decimal_text(_dec(computed[field])),
                        "actual": candidate.get(field),
                    }
                )
        if candidate.get("member_count") != computed["member_count"]:
            errors.append(
                {
                    "scope": "candidate",
                    "id": candidate_id,
                    "error": "member_count_mismatch",
                }
            )
        fill_duration = _dec(computed["fill_duration"])
        for detail in candidate.get("contribution_details", []):
            job_id = str(detail.get("job_id"))
            event = event_by_id.get(job_id, {})
            expected = (
                _dec(event.get("audio_duration")) / fill_duration
                if fill_duration
                else Decimal(0)
            )
            if not _close(_dec(detail.get("fill_contribution")), expected, tolerance):
                errors.append(
                    {
                        "scope": "candidate",
                        "id": candidate_id,
                        "error": "fill_contribution_mismatch",
                        "job_id": job_id,
                        "expected": decimal_text(expected),
                        "actual": detail.get("fill_contribution"),
                    }
                )

        details_by_id = {
            str(detail.get("job_id")): detail
            for detail in candidate.get("contribution_details", [])
        }
        expected_order = sorted(
            details_by_id,
            key=lambda job_id: (
                -_dec(details_by_id[job_id].get("priority")),
                -_dec(details_by_id[job_id].get("fill_contribution")),
                _dec(event_by_id.get(job_id, {}).get("arrival_time")),
                job_id,
            ),
        )
        if list(candidate.get("retention_order") or []) != expected_order:
            errors.append(
                {
                    "scope": "candidate",
                    "id": candidate_id,
                    "error": "retention_order_not_reproducible",
                    "expected": expected_order,
                    "actual": candidate.get("retention_order"),
                }
            )

    for check in result.get("conservation", []):
        delta = _dec(check.get("delta"))
        check_tolerance = _dec(check.get("tolerance"))
        if abs(delta) > check_tolerance:
            if not check.get("details"):
                errors.append(
                    {
                        "scope": "conservation",
                        "id": check.get("check_id"),
                        "error": "mismatch_not_localized",
                    }
                )
            if not check.get("child_batch_ids") and not check.get("deferred_job_ids"):
                errors.append(
                    {
                        "scope": "conservation",
                        "id": check.get("check_id"),
                        "error": "mismatch_has_no_batch_or_job_locator",
                    }
                )
        if _close(_dec(check.get("parent_cost")) - _dec(check.get("child_cost")), delta, tolerance):
            pass
        else:
            errors.append(
                {
                    "scope": "conservation",
                    "id": check.get("check_id"),
                    "error": "delta_not_equal_parent_minus_child",
                }
            )

    timeline_batches = {
        entry["batch_id"]
        for window in result.get("timeline", [])
        for entry in window.get("batches", [])
    }
    ledger_batches = {
        entry.get("batch_id") for entry in result.get("cost_ledger", [])
    }
    batch_batches = {entry.get("batch_id") for entry in result.get("batches", [])}
    if timeline_batches != batch_batches or ledger_batches != batch_batches:
        errors.append(
            {
                "scope": "projection",
                "error": "timeline_or_ledger_batch_set_mismatch",
            }
        )

    summary = result.get("summary", {})
    total_cost = sum(
        (_dec(batch.get("fill_cost")) for batch in result.get("batches", [])),
        Decimal(0),
    )
    if not _close(_dec(summary.get("total_fill_cost")), total_cost, tolerance):
        errors.append(
            {
                "scope": "summary",
                "error": "total_fill_cost_mismatch",
                "expected": decimal_text(total_cost),
                "actual": summary.get("total_fill_cost"),
            }
        )
    total_fill = sum(
        (_dec(batch.get("fill_duration")) for batch in result.get("batches", [])),
        Decimal(0),
    )
    if not _close(_dec(summary.get("total_fill_duration")), total_fill, tolerance):
        errors.append(
            {
                "scope": "summary",
                "error": "total_fill_duration_mismatch",
            }
        )

    return {
        "status": "PASS" if not errors else "FAIL",
        "checked_batches": checked_batches,
        "checked_candidates": checked_candidates,
        "error_count": len(errors),
        "errors": errors,
    }

