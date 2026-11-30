"""Full-versus-incremental comparison with first-divergence reporting."""

from __future__ import annotations


def _first_diff(left, right, path="$"):
    if type(left) is not type(right):
        return {
            "path": path,
            "full": left,
            "incremental": right,
        }
    if isinstance(left, dict):
        left_keys = list(left.keys())
        right_keys = list(right.keys())
        if left_keys != right_keys:
            return {
                "path": f"{path}.__keys__",
                "full": left_keys,
                "incremental": right_keys,
            }
        for key in left_keys:
            diff = _first_diff(left[key], right[key], f"{path}.{key}")
            if diff is not None:
                return diff
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return {
                "path": f"{path}.__length__",
                "full": len(left),
                "incremental": len(right),
            }
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            diff = _first_diff(
                left_item, right_item, f"{path}[{index}]"
            )
            if diff is not None:
                return diff
        return None
    if left != right:
        return {
            "path": path,
            "full": left,
            "incremental": right,
        }
    return None


def _compare_request_rows(full_rows, incremental_rows) -> dict | None:
    full_by_id = {row["request_id"]: row for row in full_rows}
    incremental_by_id = {
        row["request_id"]: row for row in incremental_rows
    }
    if len(full_rows) != len(incremental_rows):
        return {
            "section": "request_outcomes",
            "position": min(len(full_rows), len(incremental_rows)),
            "path": "$.request_count",
            "full": len(full_rows),
            "incremental": len(incremental_rows),
        }
    for index, full_row in enumerate(full_rows):
        request_id = full_row["request_id"]
        incremental_row = incremental_by_id.get(request_id)
        if incremental_row is None:
            return {
                "section": "request_outcomes",
                "position": index,
                "request_id": request_id,
                "path": "$.request_id",
                "full": request_id,
                "incremental": None,
            }
        diff = _first_diff(full_row, incremental_row, "$")
        if diff is not None:
            return {
                "section": "request_outcomes",
                "position": index,
                "request_id": request_id,
                **diff,
            }
    if set(full_by_id) != set(incremental_by_id):
        extra = sorted(set(full_by_id) ^ set(incremental_by_id))
        return {
            "section": "request_outcomes",
            "position": None,
            "request_id": extra[0],
            "path": "$.request_id",
            "full": sorted(full_by_id),
            "incremental": sorted(incremental_by_id),
        }
    return None


def compare_schedulers(
    full_scheduler, incremental_scheduler, affected_ms: int
) -> dict:
    full_requests = full_scheduler.request_rows()
    incremental_requests = incremental_scheduler.request_rows()
    first = _compare_request_rows(
        full_requests, incremental_requests
    )

    full_result = full_scheduler.result()
    incremental_result = incremental_scheduler.result()
    section_results: dict[str, bool] = {
        "request_outcomes": first is None
    }
    if first is None:
        sections = (
            ("schedule", "schedule"),
            ("quota_ledger", "quota_ledger"),
            ("fairness", "fairness"),
            ("suppression_ledger", "suppression_ledger"),
            ("device_queue_blocking", "device_queue_blocking"),
            ("statistics_windows", "statistics_windows"),
            ("config_changes", "config_changes"),
        )
        for name, key in sections:
            diff = _first_diff(
                full_result[key], incremental_result[key], f"$.{key}"
            )
            section_results[name] = diff is None
            if diff is not None and first is None:
                first = {
                    "section": name,
                    "position": None,
                    "request_id": None,
                    **diff,
                }

        full_summary = {
            key: value
            for key, value in full_result["summary"].items()
            if key != "resumed_from_ms"
        }
        incremental_summary = {
            key: value
            for key, value in incremental_result["summary"].items()
            if key != "resumed_from_ms"
        }
        diff = _first_diff(
            full_summary, incremental_summary, "$.summary"
        )
        section_results["summary"] = diff is None
        if diff is not None and first is None:
            first = {
                "section": "summary",
                "position": None,
                "request_id": None,
                **diff,
            }

    consistent = first is None and all(section_results.values())
    return {
        "consistent": consistent,
        "affected_ms": affected_ms,
        "checked_requests": len(full_requests),
        "canonical_order": "request input_order",
        "incremental_resumed_from_ms": incremental_scheduler.resumed_from_ms,
        "sections": section_results,
        "first_divergence": first,
    }
