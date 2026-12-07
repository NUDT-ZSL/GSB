"""Fixed-seed generator for the local buoy multi-sensor sample dataset.

The repository is fully offline: the checked-in ``data/buoy_readings.csv`` is
produced by this module with a fixed NumPy seed, so every analysis run reads
the same bytes and the pipeline is independently reproducible.  The signals are
synthetic but model a moored buoy sensor suite (water temperature,
conductivity, a redundant conductivity channel, salinity, pressure and
chlorophyll) plus the exact field situations the operator must explain:

* an exact linear (redundant) sensor pair inside one aligned window -> near
  singular covariance, ill-conditioning flag and regularized fallback;
* a known weak-correlation structure (target Pearson rho ~ 0.20) -> must not
  trigger the ill-conditioning gate;
* within-limit and over-limit missing samples;
* truncated tail windows of several lengths.

Regenerate with::

    python -m buoy_corr generate-data --config configs/buoy_config.json
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

SEED = 20261208
BASE_TIMESTAMP = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=8)))
CSV_COLUMNS = ["buoy_id", "sensor_id", "timestamp", "minute_index", "value"]

SENSOR_CATALOG: dict[str, dict[str, str]] = {
    "TEMP": {"name_zh": "水温", "unit": "degC", "profile": "diurnal"},
    "COND": {"name_zh": "电导率主通道", "unit": "mS/cm", "profile": "conductivity"},
    "COND_DUP": {"name_zh": "电导率冗余备通道", "unit": "mS/cm", "profile": "redundant"},
    "SAL": {"name_zh": "盐度", "unit": "PSU", "profile": "salinity"},
    "PRES": {"name_zh": "压力/深度", "unit": "dbar", "profile": "pressure"},
    "CHLA": {"name_zh": "叶绿素a", "unit": "ug/L", "profile": "chlorophyll"},
    "A": {"name_zh": "情景传感器A", "unit": "arb", "profile": "plain"},
    "B": {"name_zh": "情景传感器B", "unit": "arb", "profile": "plain"},
    "C": {"name_zh": "情景传感器C", "unit": "arb", "profile": "plain"},
    "D": {"name_zh": "情景传感器D", "unit": "arb", "profile": "plain"},
}


def timestamp_for_minute(minute_index: int) -> str:
    return (BASE_TIMESTAMP + timedelta(minutes=int(minute_index))).strftime("%Y-%m-%dT%H:%M:%S%z")


def _noise(rng: np.random.Generator, scale: float, size: int) -> np.ndarray:
    return rng.normal(0.0, scale, size)


def build_buoy_series(
    rng: np.random.Generator,
    n_minutes: int,
    sensor_ids: list[str],
    inject_linear: tuple[str, str, int, int, float, float] | None = None,
) -> dict[str, np.ndarray]:
    """Build a full sensor dictionary for one buoy.

    ``inject_linear`` is ``(target_sensor, source_sensor, start_minute,
    end_minute, slope, intercept)`` and overwrites the target with an exact
    affine copy of the source on ``[start, end)``.
    """
    t = np.arange(n_minutes, dtype=float)
    series: dict[str, np.ndarray] = {}

    temp = 18.0 + 2.5 * np.sin(2.0 * np.pi * t / 240.0 + 0.6) + 0.002 * t + _noise(rng, 0.05, n_minutes)
    if "TEMP" in sensor_ids:
        series["TEMP"] = temp
    if "COND" in sensor_ids:
        series["COND"] = (
            42.0
            + 0.12 * (temp - 18.0)
            + 0.10 * np.sin(2.0 * np.pi * t / 180.0 + 1.3)
            + _noise(rng, 0.03, n_minutes)
        )
    if "COND_DUP" in sensor_ids:
        series["COND_DUP"] = (
            41.8
            + 0.08 * np.sin(2.0 * np.pi * t / 200.0 + 0.4)
            + 0.0008 * t
            + _noise(rng, 0.08, n_minutes)
        )
    if "SAL" in sensor_ids:
        cond = series.get("COND", 42.0 + 0.12 * (temp - 18.0))
        series["SAL"] = (
            34.6
            + 0.03 * (cond - 42.0)
            + 0.05 * np.sin(2.0 * np.pi * t / 300.0 + 2.1)
            + _noise(rng, 0.02, n_minutes)
        )
    if "PRES" in sensor_ids:
        series["PRES"] = (
            10.0
            + 0.25 * np.sin(2.0 * np.pi * t / 120.0 + 0.7)
            + _noise(rng, 0.02, n_minutes)
        )
    if "CHLA" in sensor_ids:
        series["CHLA"] = (
            2.1
            + 0.35 * np.sin(2.0 * np.pi * t / 260.0 + 2.0)
            + 0.10 * (temp - 18.0)
            + _noise(rng, 0.12, n_minutes)
        )
    for sensor_id in sensor_ids:
        if sensor_id not in series:
            series[sensor_id] = 5.0 + np.sin(2.0 * np.pi * t / 60.0) + _noise(rng, 0.1, n_minutes)

    if inject_linear is not None:
        target, source, start, end, slope, intercept = inject_linear
        if target not in series or source not in series:
            raise ValueError("线性注入需要目标与源传感器都在传感器清单中")
        segment = slice(max(0, start), min(n_minutes, end))
        series[target][segment] = slope * series[source][segment] + intercept
    return series


def build_linear_window(
    seed: int = 101,
    n_samples: int = 60,
    n_sensors: int = 4,
    pair: tuple[int, int] = (0, 1),
    slope: float = 2.5,
    intercept: float = 7.0,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Construct one window whose ``pair`` columns are exactly linearly related.

    Returns the ``(n_samples, n_sensors)`` reading matrix and a truth record.
    """
    rng = np.random.default_rng(seed)
    base = rng.normal(0.0, 1.0, size=(n_samples, n_sensors))
    base[:, pair[0]] = rng.normal(0.0, 1.0, n_samples)
    base[:, pair[1]] = slope * base[:, pair[0]] + intercept
    for col in range(n_sensors):
        if col not in pair:
            base[:, col] = base[:, col] + 0.5 * np.sin(np.arange(n_samples) / 7.0)
    truth = {
        "kind": "exact_linear_pair",
        "seed": seed,
        "n_samples": n_samples,
        "n_sensors": n_sensors,
        "pair_columns": list(pair),
        "relation": f"x[{pair[1]}] = {slope} * x[{pair[0]}] + {intercept}",
        "expected_pair_correlation": 1.0,
        "expected_ill_conditioned": True,
    }
    return base, truth


def build_weak_corr_window(
    seed: int = 202,
    n_samples: int = 240,
    n_sensors: int = 4,
    pair: tuple[int, int] = (0, 1),
    rho: float = 0.20,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Construct one window with a known weak Pearson structure (~rho)."""
    rng = np.random.default_rng(seed)
    common = rng.normal(0.0, 1.0, n_samples)
    independent = rng.normal(0.0, 1.0, n_samples)
    matrix = rng.normal(0.0, 1.0, size=(n_samples, n_sensors))
    matrix[:, pair[0]] = common
    matrix[:, pair[1]] = rho * common + np.sqrt(max(0.0, 1.0 - rho * rho)) * independent
    truth = {
        "kind": "known_weak_correlation",
        "seed": seed,
        "n_samples": n_samples,
        "n_sensors": n_sensors,
        "pair_columns": list(pair),
        "target_rho": rho,
        "expected_ill_conditioned": False,
    }
    return matrix, truth


def _csv_rows(
    buoy_id: str,
    series: dict[str, np.ndarray],
    missing: dict[str, list[int]] | None = None,
) -> list[list[Any]]:
    missing = missing or {}
    rows: list[list[Any]] = []
    for sensor_id, values in series.items():
        absent = set(missing.get(sensor_id, []))
        for minute_index, value in enumerate(values):
            if minute_index in absent:
                rows.append([buoy_id, sensor_id, timestamp_for_minute(minute_index), minute_index, ""])
            else:
                rows.append([
                    buoy_id,
                    sensor_id,
                    timestamp_for_minute(minute_index),
                    minute_index,
                    format(float(value), ".12g"),
                ])
    return rows


def write_readings_csv(path: Path, rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(",".join(CSV_COLUMNS) + "\n")
        for row in rows:
            handle.write(",".join(str(cell) for cell in row) + "\n")


def generate_dataset(
    out_dir: str | Path,
    seed: int = SEED,
    *,
    write_manifest: bool = True,
) -> dict[str, Any]:
    """Generate the shipped three-buoy dataset and its provenance manifest."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "buoy_readings.csv"

    all_rows: list[list[Any]] = []
    buoy_specs: list[dict[str, Any]] = []
    scenarios: list[dict[str, Any]] = []

    # B01 — redundant conductivity pair with an exact-linear segment.
    b01_sensors = ["TEMP", "COND", "COND_DUP", "SAL", "PRES", "CHLA"]
    b01_rng = np.random.default_rng(seed * 1000 + 1)
    b01 = build_buoy_series(
        b01_rng,
        180,
        b01_sensors,
        inject_linear=("COND_DUP", "COND", 60, 90, 1.05, 0.40),
    )
    b01_missing = {"CHLA": [100, 101]}
    all_rows.extend(_csv_rows("B01", b01, b01_missing))
    buoy_specs.append({"buoy_id": "B01", "n_minutes": 180, "sensor_ids": b01_sensors})
    scenarios.extend([
        {
            "id": "LIN_REDUNDANT_COND_B01_W006",
            "type": "exact_linear_pair",
            "buoy_id": "B01",
            "sensor_pair": ["COND", "COND_DUP"],
            "minute_range": [60, 90],
            "relation": "COND_DUP = 1.05 * COND + 0.40 (exact, no noise)",
            "expected_window_start_minute": 60,
            "expected_window_id_default_step10": "B01-W006",
            "expect_ill_flag": True,
            "expect_degraded_path": True,
            "field_meaning": "备用电导通道在该时段与主通道完全线性，属传感器冗余/标定串扰，应复检 COND 与 COND_DUP",
        },
        {
            "id": "MISSING_WITHIN_LIMIT_B01_W009",
            "type": "missing_within_limit",
            "buoy_id": "B01",
            "sensor_id": "CHLA",
            "minute_indices": [100, 101],
            "expected_window_id_default_step10": "B01-W009",
            "expect_disposition": "MISSING_IMPUTED",
        },
        {
            "id": "TAIL_TRUNCATED_B01",
            "type": "truncated_tail",
            "buoy_id": "B01",
            "n_minutes": 180,
            "window_minutes": 30,
            "step_minutes": 10,
            "tail_windows": [
                {"window_id": "B01-W016", "start_minute": 160, "actual_samples": 20, "disposition": "TAIL_TRUNCATED_KEEP"},
                {"window_id": "B01-W017", "start_minute": 170, "actual_samples": 10, "disposition": "TAIL_TOO_SHORT_REJECT"},
            ],
        },
    ])

    # B02 — known weak TEMP/CHLA structure plus missing-rate edge cases.
    b02_sensors = ["TEMP", "COND", "SAL", "CHLA"]
    b02_rng = np.random.default_rng(seed * 1000 + 2)
    b02 = build_buoy_series(b02_rng, 180, b02_sensors)
    b02_missing = {"SAL": list(range(40, 48)), "TEMP": [130]}
    all_rows.extend(_csv_rows("B02", b02, b02_missing))
    buoy_specs.append({"buoy_id": "B02", "n_minutes": 180, "sensor_ids": b02_sensors})
    scenarios.extend([
        {
            "id": "WEAK_STRUCTURE_TEMP_CHLA_B02",
            "type": "known_weak_correlation",
            "buoy_id": "B02",
            "sensor_pair": ["TEMP", "CHLA"],
            "structure": "叶绿素受水温弱耦合（系数约 0.10 + 噪声），窗口内相关弱",
            "expect_ill_flag": False,
            "expect_path": "BLOCKED_CHOLESKY",
        },
        {
            "id": "MISSING_EXCEEDED_B02_W003",
            "type": "missing_exceeded_limit",
            "buoy_id": "B02",
            "sensor_id": "SAL",
            "minute_indices": list(range(40, 48)),
            "missing_cells": 8,
            "window_cells": 30 * 4,
            "missing_ratio": 8 / (30 * 4),
            "expected_window_id_default_step10": "B02-W003",
            "expect_disposition": "MISSING_EXCEEDED_REJECT",
        },
        {
            "id": "MISSING_WITHIN_LIMIT_B02_W012",
            "type": "missing_within_limit",
            "buoy_id": "B02",
            "sensor_id": "TEMP",
            "minute_indices": [130],
            "expected_window_id_default_step10": "B02-W012",
            "expect_disposition": "MISSING_IMPUTED",
        },
    ])

    # B03 — clean control buoy with a shorter series producing tail windows.
    b03_sensors = ["TEMP", "COND", "PRES", "CHLA"]
    b03_rng = np.random.default_rng(seed * 1000 + 3)
    b03 = build_buoy_series(b03_rng, 175, b03_sensors)
    all_rows.extend(_csv_rows("B03", b03, {}))
    buoy_specs.append({"buoy_id": "B03", "n_minutes": 175, "sensor_ids": b03_sensors})
    scenarios.append({
        "id": "TAIL_TRUNCATED_B03",
        "type": "truncated_tail",
        "buoy_id": "B03",
        "n_minutes": 175,
        "window_minutes": 30,
        "step_minutes": 10,
        "tail_windows": [
            {"window_id": "B03-W015", "start_minute": 150, "actual_samples": 25, "disposition": "TAIL_TRUNCATED_KEEP"},
            {"window_id": "B03-W016", "start_minute": 160, "actual_samples": 15, "disposition": "TAIL_TRUNCATED_KEEP"},
            {"window_id": "B03-W017", "start_minute": 170, "actual_samples": 5, "disposition": "TAIL_TOO_SHORT_REJECT"},
        ],
        "expect_ill_flag": False,
    })

    write_readings_csv(csv_path, all_rows)
    manifest: dict[str, Any] = {
        "dataset": "buoy_multi_sensor_minute_readings",
        "schema_columns": CSV_COLUMNS,
        "seed": seed,
        "generator": "buoy_corr.data_generator.generate_dataset",
        "source": (
            "仓库内置的本地固定种子合成样本，用于离线批量算子的开发与验收；"
            "信号形态模拟锚系海洋浮标常见传感器（水温/电导率/冗余电导/盐度/压力/叶绿素），"
            "不对应真实观测站点。样本由 `python -m buoy_corr generate-data` 可逐项再生。"
        ),
        "timestamp_basis": BASE_TIMESTAMP.isoformat(),
        "timezone_note": "时间戳为 Asia/Shanghai 墙上时间标签，minute_index 从 0 开始逐分钟递增",
        "csv_path": csv_path.name,
        "sensor_catalog": {sid: SENSOR_CATALOG.get(sid, {"name_zh": sid, "unit": "arb"}) for sid in SENSOR_CATALOG},
        "buoys": buoy_specs,
        "scenarios": scenarios,
        "row_count": len(all_rows),
    }
    if write_manifest:
        (out_dir / "dataset_manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return manifest


def generate_scenario_dir(out_dir: str | Path, kind: str, seed: int = 4242) -> Path:
    """Write a small file-based scenario dataset for acceptance checks.

    ``kind="linear"`` yields three non-overlapping 30-minute windows where only
    the middle window contains an exact linear pair; ``kind="weak"`` yields
    four windows carrying a known weak correlation structure.
    """
    out_dir = Path(out_dir) / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    rows: list[list[Any]] = []
    if kind == "linear":
        n_minutes, sensors = 90, ["A", "B", "C", "D"]
        series = build_buoy_series(rng, n_minutes, sensors)
        series["B"][30:60] = 2.5 * series["A"][30:60] + 7.0
        rows.extend(_csv_rows("SCEN-LIN", series, {}))
        manifest = {
            "dataset": f"scenario_{kind}",
            "seed": seed,
            "schema_columns": CSV_COLUMNS,
            "source": "acceptance 构造的纯线性相关情景",
            "buoys": [{"buoy_id": "SCEN-LIN", "n_minutes": n_minutes, "sensor_ids": sensors}],
            "scenarios": [{
                "id": "LINEAR_MIDDLE_WINDOW",
                "type": "exact_linear_pair",
                "buoy_id": "SCEN-LIN",
                "sensor_pair": ["A", "B"],
                "minute_range": [30, 60],
                "expected_window_id": "SCEN-LIN-W001",
                "expect_ill_flag": True,
                "expect_degraded_path": True,
                "other_windows_must_not_flag": ["SCEN-LIN-W000", "SCEN-LIN-W002"],
            }],
        }
    elif kind == "weak":
        n_minutes, sensors = 120, ["A", "B", "C", "D"]
        series = build_buoy_series(rng, n_minutes, sensors)
        common = rng.normal(0.0, 1.0, n_minutes)
        series["A"] = common * 0.3 + rng.normal(0.0, 0.05, n_minutes)
        series["B"] = 0.20 * common + np.sqrt(1 - 0.20 ** 2) * rng.normal(0.0, 1.0, n_minutes) * 0.3
        rows.extend(_csv_rows("SCEN-WEAK", series, {}))
        manifest = {
            "dataset": f"scenario_{kind}",
            "seed": seed,
            "schema_columns": CSV_COLUMNS,
            "source": "acceptance 构造的已知弱相关情景 (rho≈0.20)",
            "buoys": [{"buoy_id": "SCEN-WEAK", "n_minutes": n_minutes, "sensor_ids": sensors}],
            "scenarios": [{
                "id": "WEAK_KNOWN_STRUCTURE",
                "type": "known_weak_correlation",
                "buoy_id": "SCEN-WEAK",
                "sensor_pair": ["A", "B"],
                "target_rho": 0.20,
                "expect_ill_flag": False,
                "expect_path": "BLOCKED_CHOLESKY",
            }],
        }
    else:
        raise ValueError(f"未知情景类型: {kind}")
    write_readings_csv(out_dir / "buoy_readings.csv", rows)
    (out_dir / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return out_dir
