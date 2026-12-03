"""Deterministic cost accounting and optional wall-clock observation."""

from __future__ import annotations

import math


TIMING_MODEL = {
    "name": "deterministic_logical_work_model",
    "read_bytes_per_ns": 32,
    "write_bytes_per_ns": 20,
    "fixed_block_overhead_ns": 80,
    "activation_ns_per_element": {"relu": 2, "gelu": 24},
    "transpose_ns_per_element": 4,
    "purpose": (
        "Stable per-block cost proxy for comparing chunk sizes. It uses exact "
        "logical byte traffic and element counts so repeated reports are "
        "byte-identical. Use timing_mode='measured' for one-shot wall-clock "
        "observations; measured values are not promised to be reproducible."
    ),
}


def estimate_activation_ns(
    activation: str, read_bytes: int, write_bytes: int, elements: int
) -> int:
    read_cost = math.ceil(read_bytes / TIMING_MODEL["read_bytes_per_ns"])
    write_cost = math.ceil(write_bytes / TIMING_MODEL["write_bytes_per_ns"])
    element_cost = elements * int(
        TIMING_MODEL["activation_ns_per_element"][activation]
    )
    return int(TIMING_MODEL["fixed_block_overhead_ns"] + read_cost + write_cost + element_cost)


def estimate_transpose_ns(read_bytes: int, write_bytes: int, elements: int) -> int:
    read_cost = math.ceil(read_bytes / TIMING_MODEL["read_bytes_per_ns"])
    write_cost = math.ceil(write_bytes / TIMING_MODEL["write_bytes_per_ns"])
    element_cost = elements * int(TIMING_MODEL["transpose_ns_per_element"])
    return int(TIMING_MODEL["fixed_block_overhead_ns"] + read_cost + write_cost + element_cost)


def timing_payload(estimated_ns: int, measured_ns: int | None = None) -> dict:
    payload = {
        "estimated_ns": int(estimated_ns),
        "estimated_ms": float(estimated_ns) / 1_000_000.0,
    }
    if measured_ns is not None:
        payload["measured_ns"] = int(measured_ns)
        payload["measured_ms"] = float(measured_ns) / 1_000_000.0
    return payload
