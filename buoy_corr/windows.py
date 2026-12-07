"""Sliding-window slicing and per-window validation with explicit markers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .codes import Code, Reporter
from .config import PipelineConfig
from .io_data import BuoyData


DISPOSITION_FULL = "FULL"
DISPOSITION_MISSING_IMPUTED = "MISSING_IMPUTED"
DISPOSITION_TAIL_KEEP = "TAIL_TRUNCATED_KEEP"
DISPOSITION_TAIL_MISSING = "TAIL_TRUNCATED_MISSING_IMPUTED"
DISPOSITION_TAIL_TOO_SHORT = "TAIL_TOO_SHORT_REJECT"
DISPOSITION_MISSING_EXCEEDED = "MISSING_EXCEEDED_REJECT"


@dataclass
class WindowSpec:
    window_id: str
    buoy_id: str
    ordinal: int
    start_minute: int
    end_minute: int  # exclusive
    expected_samples: int
    actual_samples: int
    sensor_ids: list[str]
    data: np.ndarray | None  # (actual_samples, n_sensors), missing imputed; None when rejected
    missing_cells: int
    missing_ratio: float
    imputed_cells: int
    tail_truncated: bool
    reaches_window_length: bool
    markers: list[str] = field(default_factory=list)
    disposition: str = DISPOSITION_FULL
    status_code: int = int(Code.E_WINDOW_FULL)
    status_symbol: str = Code.E_WINDOW_FULL.name
    rejected: bool = False
    reject_reason: str | None = None
    timestamp_start: str | None = None
    timestamp_end: str | None = None

    def registry_row(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "buoy_id": self.buoy_id,
            "ordinal": self.ordinal,
            "start_minute": self.start_minute,
            "end_minute": self.end_minute,
            "timestamp_start": self.timestamp_start,
            "timestamp_end": self.timestamp_end,
            "expected_samples": self.expected_samples,
            "actual_samples": self.actual_samples,
            "n_sensors": len(self.sensor_ids),
            "sensor_ids": "|".join(self.sensor_ids),
            "reaches_window_length": self.reaches_window_length,
            "tail_truncated": self.tail_truncated,
            "missing_cells": self.missing_cells,
            "missing_ratio": round(self.missing_ratio, 12),
            "imputed_cells": self.imputed_cells,
            "markers": "+".join(self.markers),
            "disposition": self.disposition,
            "status_code": self.status_code,
            "status_symbol": self.status_symbol,
            "rejected": self.rejected,
            "reject_reason": self.reject_reason or "",
        }


def _impute_window_mean(raw: np.ndarray) -> tuple[np.ndarray, int, list[float]]:
    """Impute each sensor's missing entries with its in-window valid mean."""
    filled = raw.copy()
    imputed = 0
    means: list[float] = []
    for col in range(raw.shape[1]):
        column = raw[:, col]
        missing_mask = np.isnan(column)
        valid = column[~missing_mask]
        if valid.size == 0:
            means.append(float("nan"))
            continue
        mean_value = float(valid.mean())
        means.append(mean_value)
        if missing_mask.any():
            filled[missing_mask, col] = mean_value
            imputed += int(missing_mask.sum())
    return filled, imputed, means


def slice_buoy_windows(
    buoy: BuoyData,
    config: PipelineConfig,
    reporter: Reporter | None = None,
) -> list[WindowSpec]:
    """Cut one buoy's minute grid into configured sliding windows.

    Every candidate window is returned with an explicit disposition; rejected
    windows stay in the registry and are never silently dropped.
    """
    cfg = config
    total_minutes = buoy.minute_count
    window_length = cfg.window_minutes
    step = cfg.step_minutes
    specs: list[WindowSpec] = []
    ordinal = 0
    for start in range(0, total_minutes, step):
        end = min(start + window_length, total_minutes)
        raw = buoy.values[start:end, :]
        actual = end - start
        window_id = f"{buoy.buoy_id}-W{ordinal:03d}"
        missing_mask = np.isnan(raw)
        missing_cells = int(missing_mask.sum())
        cell_total = max(actual * len(buoy.sensor_ids), 1)
        missing_ratio = missing_cells / cell_total
        tail = actual < window_length
        reaches = actual >= window_length
        ts_start = buoy.timestamps.get(start)
        ts_end = buoy.timestamps.get(max(start, end - 1))

        spec = WindowSpec(
            window_id=window_id,
            buoy_id=buoy.buoy_id,
            ordinal=ordinal,
            start_minute=start,
            end_minute=end,
            expected_samples=window_length,
            actual_samples=actual,
            sensor_ids=list(buoy.sensor_ids),
            data=None,
            missing_cells=missing_cells,
            missing_ratio=missing_ratio,
            imputed_cells=0,
            tail_truncated=tail,
            reaches_window_length=reaches,
            timestamp_start=ts_start,
            timestamp_end=ts_end,
        )

        # Gate 1: too-short tail windows cannot estimate a sensor covariance.
        if actual < cfg.min_window_samples:
            spec.rejected = True
            spec.disposition = DISPOSITION_TAIL_TOO_SHORT
            spec.markers = ["TAIL_TRUNCATED", "TOO_SHORT_REJECT"] if tail else ["TOO_SHORT_REJECT"]
            spec.status_code = int(Code.E_WINDOW_TAIL_TOO_SHORT)
            spec.status_symbol = Code.E_WINDOW_TAIL_TOO_SHORT.name
            spec.reject_reason = f"actual_samples={actual} < min_window_samples={cfg.min_window_samples}"
            if reporter is not None:
                reporter.warn(
                    Code.E_WINDOW_TAIL_TOO_SHORT,
                    "尾部窗口样本不足，登记拒绝且不进入分解",
                    buoy_id=buoy.buoy_id,
                    window_id=window_id,
                    actual_samples=actual,
                    expected_samples=window_length,
                    min_window_samples=cfg.min_window_samples,
                    start_minute=start,
                    end_minute=end,
                )
            specs.append(spec)
            ordinal += 1
            continue

        # Gate 2: missing ratio beyond the allowed fraction (or an all-missing sensor).
        all_missing_sensor = any(
            int(np.isnan(raw[:, col]).sum()) == actual for col in range(raw.shape[1])
        )
        if missing_ratio > cfg.max_missing_ratio or all_missing_sensor:
            spec.rejected = True
            markers = ["MISSING_EXCEEDED_REJECT"]
            if tail:
                markers.insert(0, "TAIL_TRUNCATED")
            spec.markers = markers
            spec.disposition = DISPOSITION_MISSING_EXCEEDED
            spec.status_code = int(Code.E_WINDOW_MISSING_EXCEEDED)
            spec.status_symbol = Code.E_WINDOW_MISSING_EXCEEDED.name
            spec.reject_reason = (
                f"missing_ratio={missing_ratio:.6f} > max={cfg.max_missing_ratio}"
                if not all_missing_sensor
                else "存在整窗全部缺失的传感器"
            )
            if reporter is not None:
                reporter.error(
                    Code.E_WINDOW_MISSING_EXCEEDED,
                    "缺失采样超出允许比例，窗口登记拒绝",
                    buoy_id=buoy.buoy_id,
                    window_id=window_id,
                    missing_cells=missing_cells,
                    missing_ratio=round(missing_ratio, 6),
                    max_missing_ratio=cfg.max_missing_ratio,
                    all_missing_sensor=all_missing_sensor,
                )
            specs.append(spec)
            ordinal += 1
            continue

        # Accepted: impute within-limit missing values with the window mean.
        filled, imputed, means = _impute_window_mean(raw)
        spec.data = filled
        spec.imputed_cells = imputed
        markers: list[str] = []
        if tail:
            markers.append("TAIL_TRUNCATED")
        if imputed:
            markers.append("MISSING_IMPUTED")
        spec.markers = markers
        if tail and imputed:
            spec.disposition = DISPOSITION_TAIL_MISSING
            spec.status_code = int(Code.E_WINDOW_TAIL_TRUNCATED)
            spec.status_symbol = Code.E_WINDOW_TAIL_TRUNCATED.name
        elif tail:
            spec.disposition = DISPOSITION_TAIL_KEEP
            spec.status_code = int(Code.E_WINDOW_TAIL_TRUNCATED)
            spec.status_symbol = Code.E_WINDOW_TAIL_TRUNCATED.name
        elif imputed:
            spec.disposition = DISPOSITION_MISSING_IMPUTED
            spec.status_code = int(Code.E_WINDOW_MISSING_IMPUTED)
            spec.status_symbol = Code.E_WINDOW_MISSING_IMPUTED.name
        else:
            spec.disposition = DISPOSITION_FULL
            spec.status_code = int(Code.E_WINDOW_FULL)
            spec.status_symbol = Code.E_WINDOW_FULL.name

        if reporter is not None:
            if tail:
                reporter.warn(
                    Code.E_WINDOW_TAIL_TRUNCATED,
                    "截断尾部窗口保留入算（使用实际样本数）",
                    buoy_id=buoy.buoy_id,
                    window_id=window_id,
                    actual_samples=actual,
                    expected_samples=window_length,
                    start_minute=start,
                    end_minute=end,
                    missing_cells=missing_cells,
                    imputed_cells=imputed,
                    disposition=spec.disposition,
                )
            if imputed:
                reporter.warn(
                    Code.E_WINDOW_MISSING_IMPUTED,
                    "窗口含缺失采样，按窗口内传感器均值插补",
                    buoy_id=buoy.buoy_id,
                    window_id=window_id,
                    missing_cells=missing_cells,
                    missing_ratio=round(missing_ratio, 6),
                    imputed_cells=imputed,
                    window_means=[round(float(m), 9) for m in means],
                )
            if not tail and not imputed:
                reporter.info(
                    Code.E_WINDOW_FULL,
                    "完整窗口校验通过",
                    buoy_id=buoy.buoy_id,
                    window_id=window_id,
                    actual_samples=actual,
                )
        specs.append(spec)
        ordinal += 1
    return specs
