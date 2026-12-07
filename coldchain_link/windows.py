from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal


def window_for_time(moment: Decimal, window_seconds: Decimal) -> dict[str, Decimal | str | int]:
    if window_seconds <= 0:
        raise ValueError("window_seconds must be positive")
    quotient = (moment / window_seconds).to_integral_value(rounding=ROUND_FLOOR)
    bucket_index = int(quotient)
    window_number = bucket_index + 1
    start = Decimal(bucket_index) * window_seconds
    end = Decimal(bucket_index + 1) * window_seconds
    return {
        "window_id": f"W{window_number:02d}",
        "window_number": window_number,
        "start_at": start,
        "end_at": end,
    }


def window_grid(end_at: Decimal, window_seconds: Decimal) -> list[dict[str, Decimal | str | int]]:
    windows: list[dict[str, Decimal | str | int]] = []
    number = 1
    start = Decimal("0")
    while start < end_at:
        end = start + window_seconds
        windows.append(
            {
                "window_id": f"W{number:02d}",
                "window_number": number,
                "start_at": start,
                "end_at": end,
            }
        )
        start = end
        number += 1
    return windows
