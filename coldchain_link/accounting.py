from __future__ import annotations

from decimal import ROUND_CEILING, Decimal
from typing import Any

from .common import D
from .loader import InputBundle
from .windows import window_grid


ZERO = Decimal("0")


def build_window_accounts(result: dict[str, Any], bundle: InputBundle) -> list[dict[str, Any]]:
    window_seconds = bundle.configs[0].window_seconds
    completed_at = max(
        D(result.get("simulation_end_at", "0")),
        D(result.get("completed_at", "0")),
    )
    windows = window_grid(completed_at, window_seconds)
    ledger_by_window: dict[str, list[dict[str, Any]]] = {}
    for row in result["token_ledger"]:
        ledger_by_window.setdefault(str(row["window_id"]), []).append(row)

    accounts: list[dict[str, Any]] = []
    for window in windows:
        window_id = str(window["window_id"])
        start_at = window["start_at"] if isinstance(window["start_at"], Decimal) else D(window["start_at"])
        end_at = window["end_at"] if isinstance(window["end_at"], Decimal) else D(window["end_at"])
        rows = sorted(
            ledger_by_window.get(window_id, []),
            key=lambda row: (D(row["bucket_at"]), int(row["sequence_no"]), str(row["event_id"])),
        )
        tokens_consumed = sum((D(row["tokens_consumed"]) for row in rows), ZERO)
        active_config = bundle.config_at(start_at)
        contract_rate = active_config.contract_rate
        limit_tokens = contract_rate * window_seconds
        average_event_rate = Decimal(len(rows)) / window_seconds
        average_token_rate = tokens_consumed / window_seconds
        excess_tokens = max(ZERO, tokens_consumed - limit_tokens)
        over_limit = tokens_consumed > limit_tokens
        earliest_bucket = min((D(row["bucket_at"]) for row in rows), default=None)
        burst_sequences = [
            int(row["sequence_no"])
            for row in rows
            if earliest_bucket is not None and D(row["bucket_at"]) == earliest_bucket
        ]
        cabin_breakdown: dict[str, dict[str, Any]] = {}
        for row in rows:
            cabin = str(row["cabin_id"])
            bucket = cabin_breakdown.setdefault(
                cabin, {"event_count": 0, "token_consumed": ZERO, "sequence_nos": []}
            )
            bucket["event_count"] += 1
            bucket["token_consumed"] += D(row["tokens_consumed"])
            bucket["sequence_nos"].append(int(row["sequence_no"]))

        accounts.append(
            {
                "window_id": window_id,
                "window_number": int(window["window_number"]),
                "start_at": format(start_at, "f"),
                "end_at": format(end_at, "f"),
                "window_seconds": format(window_seconds, "f"),
                "config_version": active_config.config_version,
                "contract_rate": format(contract_rate, "f"),
                "contract_limit_tokens": format(limit_tokens, "f"),
                "successful_event_count": len(rows),
                "token_consumed": format(tokens_consumed, "f"),
                "average_event_rate": format(average_event_rate, "f"),
                "average_token_rate": format(average_token_rate, "f"),
                "excess_tokens": format(excess_tokens, "f"),
                "excess_rate": format(max(ZERO, average_token_rate - contract_rate), "f"),
                "verdict": "OVER_LIMIT" if over_limit else "WITHIN_LIMIT",
                "verdict_label": "越界" if over_limit else "未越界",
                "earliest_bucket_at": format(earliest_bucket, "f") if earliest_bucket is not None else None,
                "burst_cause_sequence_nos": burst_sequences,
                "cause_event_sequence_nos": [int(row["sequence_no"]) for row in rows],
                "cause_event_ids": [str(row["event_id"]) for row in rows],
                "cabin_breakdown": {
                    cabin: {
                        "event_count": item["event_count"],
                        "token_consumed": format(item["token_consumed"], "f"),
                        "sequence_nos": item["sequence_nos"],
                    }
                    for cabin, item in sorted(cabin_breakdown.items())
                },
            }
        )
    return accounts


def decimal_ratio(numerator: int, denominator: int, places: int = 6) -> str:
    if denominator == 0:
        return format(Decimal(0).quantize(Decimal(1).scaleb(-places)), "f")
    value = Decimal(numerator) / Decimal(denominator)
    return format(value.quantize(Decimal(1).scaleb(-places)), "f")
