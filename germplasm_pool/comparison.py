"""Per-request comparison of main and reference admission decisions."""

from __future__ import annotations

from typing import Any

COMPARE_FIELDS = (
    "request_seq",
    "status",
    "margin_before",
    "margin_after",
    "shortfall",
    "retention_total",
    "waterline",
    "admitted_bytes_before",
    "admitted_bytes_after",
    "volume_retained_bytes",
)

GLOBAL_RETENTION_FIELDS = frozenset({"retention_total", "waterline"})


def _basis(decision: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "request_seq",
        "batch_seq",
        "volume_id",
        "priority",
        "status",
        "margin_before",
        "margin_after",
        "shortfall",
        "retention_total",
        "waterline",
        "admitted_bytes_before",
        "admitted_bytes_after",
        "volume_retained_bytes",
        "order_key",
    )
    return {key: decision.get(key) for key in keys}


def classify_mismatch(
    main: dict[str, Any],
    reference: dict[str, Any],
    different_fields: list[str],
) -> str:
    if any(field in GLOBAL_RETENTION_FIELDS for field in different_fields):
        return "retention_accounting"
    if (
        main.get("request_seq") != reference.get("request_seq")
        or main.get("order_key") != reference.get("order_key")
        or main.get("volume_id") != reference.get("volume_id")
    ):
        return "priority_ordering"
    if "volume_retained_bytes" in different_fields:
        return "retention_accounting"
    return "admission_arithmetic"


def compare_decisions(
    main_decisions: list[dict[str, Any]],
    reference_decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    mismatch_requests: list[int | None] = []
    first_mismatch: dict[str, Any] | None = None
    mismatch_count = 0

    max_length = max(len(main_decisions), len(reference_decisions))
    for index in range(max_length):
        main = main_decisions[index] if index < len(main_decisions) else None
        reference = (
            reference_decisions[index] if index < len(reference_decisions) else None
        )
        if main is None or reference is None:
            mismatch_count += 1
            request_seq = (
                main.get("request_seq") if main else reference.get("request_seq")
            )
            mismatch_requests.append(request_seq)
            if first_mismatch is None:
                first_mismatch = {
                    "ordinal": index + 1,
                    "request_seq": request_seq,
                    "different_fields": ["decision_count"],
                    "source": "sequence_length",
                    "main": _basis(main) if main else None,
                    "reference": _basis(reference) if reference else None,
                }
            continue

        different_fields = [
            field
            for field in COMPARE_FIELDS
            if main.get(field) != reference.get(field)
        ]
        if different_fields:
            mismatch_count += 1
            mismatch_requests.append(main.get("request_seq"))
            if first_mismatch is None:
                first_mismatch = {
                    "ordinal": index + 1,
                    "request_seq": main.get("request_seq"),
                    "reference_request_seq": reference.get("request_seq"),
                    "different_fields": different_fields,
                    "source": classify_mismatch(
                        main, reference, different_fields
                    ),
                    "main": _basis(main),
                    "reference": _basis(reference),
                }

    return {
        "consistent": mismatch_count == 0,
        "request_count": max_length,
        "mismatch_count": mismatch_count,
        "mismatch_request_seqs": mismatch_requests,
        "first_mismatch": first_mismatch,
    }
