"""Bounded run observations and process resource sampling."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from .io import atomic_write_json
from .types import canonical_float


OBSERVATION_SCHEMA = "flightmerge.observations.v1"
DEFAULT_CAPACITY = 24


def _read_vm_hwm_mib() -> float:
    try:
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        for line in status.splitlines():
            if line.startswith("VmHWM:"):
                kib = float(line.split()[1])
                return kib / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return float("nan")


def _read_vm_rss_mib() -> float:
    try:
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                kib = float(line.split()[1])
                return kib / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return float("nan")


class PeakRSSMonitor:
    def __init__(self, interval_seconds: float = 0.01) -> None:
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_rss_mib = _read_vm_rss_mib()
        self.started_at = 0.0
        self.stopped_at = 0.0

    def start(self) -> "PeakRSSMonitor":
        self.started_at = time.perf_counter()
        self.peak_rss_mib = max(self.peak_rss_mib, _read_vm_rss_mib())
        self._thread = threading.Thread(target=self._sample, name="flightmerge-rss", daemon=True)
        self._thread.start()
        return self

    def _sample(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            rss = _read_vm_rss_mib()
            if not np.isnan(rss):
                self.peak_rss_mib = max(self.peak_rss_mib, rss)

    def stop(self) -> float:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.05)
        self.stopped_at = time.perf_counter()
        hwm = _read_vm_hwm_mib()
        rss = _read_vm_rss_mib()
        if not np.isnan(hwm):
            self.peak_rss_mib = max(self.peak_rss_mib, hwm)
        if not np.isnan(rss):
            self.peak_rss_mib = max(self.peak_rss_mib, rss)
        return self.peak_rss_mib


def stage_observation(
    *,
    window_length: int,
    partitions: int,
    duplicate_ratio_tag: str,
    status: str,
    result_digest: str,
    batch_fingerprint: str,
    reference_ms: float,
    merge_ms: float,
    peak_rss_mib: float,
    disk_bytes: int | None = None,
    stage_timings_ms: dict[str, float],
    actual_train_segments: int,
    rejected_segments: int,
    wall_time_ratio: float,
) -> dict[str, Any]:
    return {
        "window_length": int(window_length),
        "partitions": int(partitions),
        "duplicate_ratio_tag": duplicate_ratio_tag,
        "admission_status": status,
        "result_digest": result_digest,
        "batch_fingerprint": batch_fingerprint,
        "actual_train_segments": int(actual_train_segments),
        "rejected_segments": int(rejected_segments),
        "timing_ms": {
            key: canonical_float(value)
            for key, value in sorted(stage_timings_ms.items())
            if isinstance(value, (int, float, np.floating))
        },
        "reference_ms": canonical_float(reference_ms),
        "partition_merge_ms": canonical_float(merge_ms),
        "wall_time_ratio": canonical_float(wall_time_ratio),
        "peak_rss_mib": canonical_float(peak_rss_mib),
        "disk_bytes": int(disk_bytes) if disk_bytes is not None else None,
        "peak_rss_source": "/proc/self/status VmRSS sampled plus final process VmHWM",
    }


def _load_observations(path: Path, capacity: int) -> dict[str, Any]:
    if not path.exists():
        return {
            "schema": OBSERVATION_SCHEMA,
            "capacity": int(capacity),
            "total_runs": 0,
            "records": [],
        }
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError):
        payload = None
    if not isinstance(payload, dict) or payload.get("schema") != OBSERVATION_SCHEMA:
        return {
            "schema": OBSERVATION_SCHEMA,
            "capacity": int(capacity),
            "total_runs": 0,
            "records": [],
        }
    records = payload.get("records", [])
    if not isinstance(records, list):
        records = []
    payload["capacity"] = int(capacity)
    payload["records"] = records[-capacity:]
    payload["total_runs"] = int(payload.get("total_runs", len(records)))
    return payload


def record_observation(
    path: str | Path,
    observation: dict[str, Any],
    *,
    capacity: int = DEFAULT_CAPACITY,
) -> dict[str, Any]:
    """Append one observation while keeping a fixed-size bounded ring."""

    if capacity <= 0:
        raise ValueError("observation capacity must be positive")
    path = Path(path)
    payload = _load_observations(path, capacity)
    payload["records"].append(observation)
    payload["records"] = payload["records"][-capacity:]
    payload["total_runs"] = int(payload.get("total_runs", 0)) + 1
    payload["retained_records"] = len(payload["records"])
    payload["size_limit_records"] = capacity
    atomic_write_json(path, payload)
    return payload


def read_observations(path: str | Path, *, capacity: int = DEFAULT_CAPACITY) -> dict[str, Any]:
    return _load_observations(Path(path), capacity)


def observations_summary(path: str | Path, *, capacity: int = DEFAULT_CAPACITY) -> dict[str, Any]:
    payload = read_observations(path, capacity=capacity)
    records = payload.get("records", [])
    if not records:
        return {
            "schema": OBSERVATION_SCHEMA,
            "total_runs": int(payload.get("total_runs", 0)),
            "capacity": int(capacity),
            "retained_records": 0,
            "timing_ms": {},
            "peak_rss_mib": {},
        }
    timing_keys = sorted(
        {
            key
            for record in records
            for key in record.get("timing_ms", {})
        }
    )
    timing_stats = {
        key: {
            "min": canonical_float(min(record["timing_ms"][key] for record in records if key in record.get("timing_ms", {}))),
            "max": canonical_float(max(record["timing_ms"][key] for record in records if key in record.get("timing_ms", {}))),
            "mean": canonical_float(
                np.mean([record["timing_ms"][key] for record in records if key in record.get("timing_ms", {})])
            ),
        }
        for key in timing_keys
    }
    peak_values = [record["peak_rss_mib"] for record in records if "peak_rss_mib" in record]
    return {
        "schema": OBSERVATION_SCHEMA,
        "total_runs": int(payload.get("total_runs", 0)),
        "capacity": int(capacity),
        "retained_records": len(records),
        "timing_ms": timing_stats,
        "peak_rss_mib": {
            "max": canonical_float(max(peak_values, default=0.0)),
            "mean": canonical_float(np.mean(peak_values) if peak_values else 0.0),
        },
        "latest": records[-1],
    }

