from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    COMMON_FEATURES,
    FEATURE_GROUP,
    LABELS,
    POLLUTANT_FEATURES,
    SOURCE_HOLDOUT_FRACTION,
    SOURCE_STATION_SPECS,
    STATION_SPECS,
    StationSpec,
)


EXTRA_COLUMNS: list[str] = [
    column
    for spec in STATION_SPECS
    for column in spec.extra_columns
]
ALL_COLUMNS: list[str] = [*COMMON_FEATURES, *EXTRA_COLUMNS]
STATION_EXTRA_MAP: dict[str, list[str]] = {
    spec.station_id: list(spec.extra_columns)
    for spec in STATION_SPECS
}


def _label_probabilities(profile: str) -> np.ndarray:
    if profile == "city_stable" or profile == "source_city":
        return np.asarray([0.60, 0.30, 0.10])
    if profile == "industrial_moderate_calibration" or profile == "source_industrial_mild":
        return np.asarray([0.52, 0.35, 0.13])
    if profile == "industrial_severe_calibration":
        return np.asarray([0.47, 0.37, 0.16])
    if "unavailable" in profile or "extreme" in profile:
        return np.asarray([0.44, 0.38, 0.18])
    return np.asarray([0.57, 0.31, 0.12])


def _station_effect(profile: str) -> float:
    if "extreme" in profile or "unavailable" in profile:
        return 0.12
    if "severe" in profile:
        return 0.10
    if "moderate" in profile or "industrial" in profile:
        return 0.04
    return 0.0


def _build_rows(
    station_id: str,
    profile: str,
    extra_columns: tuple[str, ...] | list[str],
    n: int,
    rng: np.random.Generator,
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    y = rng.choice(np.arange(len(LABELS)), size=n, p=_label_probabilities(profile))
    rain_prob = 0.28
    if "moderate" in profile or "industrial" in profile:
        rain_prob = 0.32
    if "severe" in profile:
        rain_prob = 0.38
    rain = rng.random(n) < rain_prob

    temperature = np.clip(rng.normal(20.0, 6.0, n), -8.0, 39.0)
    humidity = np.clip(rng.normal(62.0, 10.0, n) + rain * 14.0 - y * 1.5, 18.0, 99.0)
    wind_speed = np.clip(rng.gamma(2.2, 1.6, n) + rain * 0.8, 0.2, 15.0)
    wind_direction = rng.uniform(0.0, 360.0, n)
    pressure = rng.normal(1013.0, 5.0, n) - rain * 3.0
    precipitation = np.where(rain, rng.gamma(2.0, 1.8, n), 0.0)
    visibility = np.clip(28.0 - 4.5 * y - rain * 5.0 + rng.normal(0.0, 2.5, n), 1.0, 30.0)
    rain_flag = rain.astype(np.float64)

    effect = _station_effect(profile)
    pm25_true = np.exp(3.15 + 0.58 * y + effect + rng.normal(0.0, 0.28, n))
    pm10_true = pm25_true * rng.uniform(1.45, 2.15, n)
    so2_true = np.exp(2.15 + 0.42 * y + rng.normal(0.0, 0.28, n))
    no2_true = np.exp(3.25 + 0.42 * y + rng.normal(0.0, 0.25, n))
    co_true = np.exp(-0.25 + 0.48 * y + rng.normal(0.0, 0.22, n))
    o3_true = np.exp(4.25 - 0.16 * y + rng.normal(0.0, 0.22, n))
    nox_true = no2_true * rng.uniform(1.25, 1.75, n)

    columns: dict[str, np.ndarray] = {name: np.full(n, np.nan, dtype=np.float64) for name in ALL_COLUMNS}
    for name, values in {
        "temperature": temperature,
        "humidity": humidity,
        "wind_speed": wind_speed,
        "wind_direction": wind_direction,
        "pressure": pressure,
        "precipitation": precipitation,
        "visibility": visibility,
        "rain_flag": rain_flag,
    }.items():
        columns[name] = values

    pm25 = pm25_true * np.exp(rng.normal(0.0, 0.035, n))
    pm10 = pm10_true * np.exp(rng.normal(0.0, 0.04, n))
    so2 = so2_true * np.exp(rng.normal(0.0, 0.04, n))
    no2 = no2_true * np.exp(rng.normal(0.0, 0.04, n))
    co = co_true * np.exp(rng.normal(0.0, 0.035, n))
    o3 = o3_true * np.exp(rng.normal(0.0, 0.035, n))
    nox = nox_true * np.exp(rng.normal(0.0, 0.04, n))

    cal_gain = rng.normal(1.0, 0.02, n)
    cal_offset = rng.normal(0.0, 1.2, n)
    cal_drift = rng.normal(0.0, 0.01, n)
    cal_residual = rng.normal(0.0, 1.0, n)

    if profile == "industrial_moderate_calibration":
        zero_adj = rng.normal(-15.0, 1.2, n)
        span_gain = rng.normal(0.60, 0.035, n)
        linearity = rng.normal(0.80, 0.025, n)
        temp_coef = rng.normal(0.006, 0.0015, n)
        columns["indb_zero_adj"] = zero_adj
        columns["indb_span_gain"] = span_gain
        columns["indb_linearity"] = linearity
        columns["indb_temp_coef"] = temp_coef
        pm25 = pm25_true * span_gain + zero_adj + temp_coef * (temperature - 20.0) * pm25_true * 0.10 + rng.normal(0.0, 4.5, n)
        pm10 = pm10_true * (0.66 + 0.14 * (linearity - 0.80)) - 19.0 + rng.normal(0.0, 5.0, n)
        so2 = so2_true * 0.70 - 4.0 + rng.normal(0.0, 1.4, n)
        no2 = no2_true * 0.66 - 7.0 + rng.normal(0.0, 2.2, n)
        nox = nox_true * 0.68 - 8.0 + rng.normal(0.0, 2.8, n)
        co = co_true * 0.72 - 0.12 + rng.normal(0.0, 0.12, n)
        o3 = o3_true * 1.08 + 4.0 + rng.normal(0.0, 3.0, n)
        cal_gain = rng.normal(0.60, 0.04, n)
        cal_offset = rng.normal(-15.0, 1.6, n)
        cal_drift = rng.normal(0.060, 0.014, n)
        cal_residual = rng.normal(0.0, 2.6, n)

    elif profile == "industrial_severe_calibration":
        zero_adj = rng.normal(-28.0, 2.2, n)
        span_gain = rng.normal(0.43, 0.045, n)
        linearity = rng.normal(0.70, 0.035, n)
        humidity_coef = rng.normal(0.022, 0.004, n)
        columns["indc_zero_adj"] = zero_adj
        columns["indc_span_gain"] = span_gain
        columns["indc_linearity"] = linearity
        columns["indc_humidity_coef"] = humidity_coef
        pm25 = (
            pm25_true * span_gain
            + zero_adj
            + humidity_coef * (humidity - 60.0) * 1.2
            + 0.0040 * np.maximum(pm25_true - 55.0, 0.0) ** 2
            + rng.normal(0.0, 8.0, n)
        )
        pm10 = pm10_true * (0.48 + 0.12 * (linearity - 0.70)) - 30.0 + humidity_coef * 20.0 + rng.normal(0.0, 7.0, n)
        so2 = so2_true * 0.52 - 8.0 + rng.normal(0.0, 2.0, n)
        no2 = no2_true * 0.48 - 12.0 + humidity_coef * 30.0 + rng.normal(0.0, 3.0, n)
        nox = nox_true * 0.50 - 14.0 + rng.normal(0.0, 3.0, n)
        co = co_true * 0.55 - 0.25 + rng.normal(0.0, 0.15, n)
        o3 = o3_true * 0.82 - 8.0 + rng.normal(0.0, 4.0, n)
        cal_gain = rng.normal(0.43, 0.05, n)
        cal_offset = rng.normal(-28.0, 2.6, n)
        cal_drift = rng.normal(0.120, 0.025, n)
        cal_residual = rng.normal(0.0, 5.0, n)

    elif profile == "industrial_unavailable_extreme":
        zero_adj = rng.normal(-38.0, 3.5, n)
        span_gain = rng.normal(0.30, 0.055, n)
        linearity = rng.normal(0.58, 0.045, n)
        humidity_coef = rng.normal(0.034, 0.006, n)
        columns["indd_zero_adj"] = zero_adj
        columns["indd_span_gain"] = span_gain
        columns["indd_linearity"] = linearity
        columns["indd_humidity_coef"] = humidity_coef
        pm25 = (
            pm25_true * span_gain
            + zero_adj
            + humidity_coef * (humidity - 60.0) * 1.5
            + 0.0090 * np.maximum(pm25_true - 40.0, 0.0) ** 2
            + rng.normal(0.0, 15.0, n)
        )
        pm10 = pm10_true * (0.36 + 0.10 * (linearity - 0.58)) - 42.0 + humidity_coef * 32.0 + rng.normal(0.0, 13.0, n)
        so2 = so2_true * 0.40 - 11.0 + rng.normal(0.0, 3.0, n)
        no2 = no2_true * 0.36 - 17.0 + humidity_coef * 45.0 + rng.normal(0.0, 5.0, n)
        nox = nox_true * 0.38 - 20.0 + rng.normal(0.0, 5.0, n)
        co = co_true * 0.44 - 0.36 + rng.normal(0.0, 0.22, n)
        o3 = o3_true * 0.70 - 11.0 + rng.normal(0.0, 6.0, n)
        cal_gain = rng.normal(0.30, 0.07, n)
        cal_offset = rng.normal(-38.0, 4.0, n)
        cal_drift = rng.normal(0.210, 0.040, n)
        cal_residual = rng.normal(0.0, 8.5, n)

    elif profile == "industrial_unavailable_small":
        zero_adj = rng.normal(-30.0, 2.6, n)
        span_gain = rng.normal(0.40, 0.05, n)
        linearity = rng.normal(0.66, 0.04, n)
        humidity_coef = rng.normal(0.026, 0.005, n)
        columns["indd_zero_adj"] = zero_adj
        columns["indd_span_gain"] = span_gain
        columns["indd_linearity"] = linearity
        columns["indd_humidity_coef"] = humidity_coef
        pm25 = (
            pm25_true * span_gain
            + zero_adj
            + humidity_coef * (humidity - 60.0) * 1.4
            + 0.0070 * np.maximum(pm25_true - 42.0, 0.0) ** 2
            + rng.normal(0.0, 12.0, n)
        )
        pm10 = pm10_true * (0.44 + 0.10 * (linearity - 0.66)) - 34.0 + humidity_coef * 24.0 + rng.normal(0.0, 11.0, n)
        so2 = so2_true * 0.48 - 9.0 + rng.normal(0.0, 2.6, n)
        no2 = no2_true * 0.42 - 14.0 + humidity_coef * 36.0 + rng.normal(0.0, 4.2, n)
        nox = nox_true * 0.44 - 17.0 + rng.normal(0.0, 4.2, n)
        co = co_true * 0.50 - 0.30 + rng.normal(0.0, 0.20, n)
        o3 = o3_true * 0.78 - 9.0 + rng.normal(0.0, 5.0, n)
        cal_gain = rng.normal(0.40, 0.06, n)
        cal_offset = rng.normal(-30.0, 3.2, n)
        cal_drift = rng.normal(0.160, 0.032, n)
        cal_residual = rng.normal(0.0, 7.0, n)

    elif profile == "source_industrial_mild":
        pm25 = pm25_true * 0.94 - 1.5 + rng.normal(0.0, 2.0, n)
        pm10 = pm10_true * 0.95 - 2.0 + rng.normal(0.0, 2.5, n)
        no2 = no2_true * 0.95 - 1.0 + rng.normal(0.0, 1.2, n)
        cal_gain = rng.normal(0.96, 0.025, n)
        cal_offset = rng.normal(-1.2, 1.1, n)
        cal_drift = rng.normal(0.018, 0.008, n)

    elif profile == "source_mixed":
        pm25 = pm25_true * rng.uniform(0.94, 1.03, n) + rng.normal(0.0, 1.8, n)
        cal_gain = rng.normal(0.99, 0.03, n)

    for pollutant_array in (pm25, pm10, so2, no2, co, o3, nox):
        np.maximum(pollutant_array, 0.1, out=pollutant_array)

    for name, values in {
        "pm25": pm25,
        "pm10": pm10,
        "so2": so2,
        "no2": no2,
        "co": co,
        "o3": o3,
        "nox": nox,
        "calib_gain": cal_gain,
        "calib_offset": cal_offset,
        "calib_drift": cal_drift,
        "calib_residual": cal_residual,
    }.items():
        columns[name] = values

    _apply_missingness(columns, rng, profile, extra_columns)
    return columns, y


def _add_clustered_blocks(
    columns: dict[str, np.ndarray],
    names: list[str],
    rng: np.random.Generator,
    target_rate: float,
    min_len: int,
    max_len: int,
    missing_probability: float = 0.90,
) -> None:
    n = len(next(iter(columns.values())))
    max_len = int(min(max_len, max(min_len + 1, n // 5)))
    mean_length = (min_len + max_len) / 2.0
    block_count = max(1, int(round(target_rate * n / max(mean_length, 1.0) * 1.25)))
    for _ in range(block_count):
        length = int(rng.integers(min_len, max_len + 1))
        start = int(rng.integers(0, max(1, n - length)))
        end = min(n, start + length)
        block_missing = rng.random(end - start) < missing_probability
        for name in names:
            values = columns[name]
            segment = values[start:end]
            values[start:end] = np.where(block_missing, segment, np.nan)


def _apply_missingness(
    columns: dict[str, np.ndarray],
    rng: np.random.Generator,
    profile: str,
    extra_columns: tuple[str, ...] | list[str],
) -> None:
    n = len(columns["pm25"])
    large = n >= 10000
    _add_clustered_blocks(
        columns,
        list(("pm25", "pm10", "so2", "no2", "co", "o3", "nox")),
        rng,
        0.10,
        30 if large else 8,
        180 if large else 28,
    )
    _add_clustered_blocks(
        columns,
        ["temperature", "wind_speed", "wind_direction", "pressure", "precipitation", "visibility"],
        rng,
        0.08,
        24 if large else 6,
        140 if large else 24,
    )
    _add_clustered_blocks(
        columns,
        list(("calib_gain", "calib_offset", "calib_drift", "calib_residual")),
        rng,
        0.06,
        18 if large else 5,
        100 if large else 18,
    )

    for name in COMMON_FEATURES:
        if name in {"humidity", "rain_flag"}:
            continue
        rate = float(rng.uniform(0.015, 0.035))
        mask = rng.random(n) < rate
        columns[name][mask] = np.nan

    if "extreme" in profile or "unavailable" in profile:
        extreme_columns = (
            *POLLUTANT_FEATURES,
            "temperature",
            "wind_speed",
            "pressure",
            "visibility",
            "calib_gain",
            "calib_residual",
        )
        for name in extreme_columns:
            columns[name][rng.random(n) < 0.09] = np.nan

    rain_rows = columns["rain_flag"] > 0.5
    humidity = columns["humidity"]
    rain_positions = np.flatnonzero(rain_rows)
    if rain_positions.size:
        missing_count = int(round(0.20 * rain_positions.size))
        chosen = rng.choice(rain_positions, size=missing_count, replace=False)
        humidity[chosen] = np.nan
    non_rain = ~rain_rows
    humidity[non_rain & (rng.random(n) < 0.035)] = np.nan

    for name in extra_columns:
        rate = float(rng.uniform(0.10, 0.18))
        columns[name][rng.random(n) < rate] = np.nan


def _db_value(value: float) -> float | None:
    if value is None or np.isnan(value):
        return None
    return float(value)


def _create_table(conn: sqlite3.Connection, table: str) -> None:
    column_defs = [
        "row_id INTEGER PRIMARY KEY",
        "station_id TEXT NOT NULL",
        "split TEXT NOT NULL",
        "sample_seq INTEGER NOT NULL",
        "label TEXT NOT NULL",
        "label_code INTEGER NOT NULL",
    ]
    column_defs.extend(f'"{name}" REAL' for name in ALL_COLUMNS)
    conn.execute(f'CREATE TABLE {table} ({", ".join(column_defs)})')
    conn.execute(f"CREATE INDEX idx_{table}_station_split ON {table}(station_id, split)")


def _insert_block(
    conn: sqlite3.Connection,
    table: str,
    station_id: str,
    split: str,
    start_seq: int,
    columns: dict[str, np.ndarray],
    y: np.ndarray,
) -> int:
    n = len(y)
    placeholders = ", ".join(["?"] * (6 + len(ALL_COLUMNS)))
    records: list[tuple[Any, ...]] = []
    for i in range(n):
        record: list[Any] = [
            None,
            station_id,
            split,
            start_seq + i,
            LABELS[int(y[i])],
            int(y[i]),
        ]
        record.extend(_db_value(float(columns[name][i])) for name in ALL_COLUMNS)
        records.append(tuple(record))
    conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", records)
    return start_seq + n


def generate_dataset(data_dir: Path | str, seed: int = 20261212) -> dict[str, Any]:
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    db_path = data_path / "air_monitoring.sqlite3"
    if db_path.exists():
        db_path.unlink()
    manifest_path = data_path / "manifest.json"
    if manifest_path.exists():
        manifest_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        _create_table(conn, "source_labeled")
        _create_table(conn, "target_labeled")
        _create_table(conn, "target_unlabeled")
        conn.execute(
            "CREATE TABLE schema_metadata (column_name TEXT PRIMARY KEY, feature_group TEXT, scope TEXT, owner_station TEXT, meaning TEXT)"
        )
        for name in COMMON_FEATURES:
            conn.execute(
                "INSERT INTO schema_metadata VALUES (?, ?, ?, ?, ?)",
                (name, FEATURE_GROUP.get(name, "common"), "shared", "ALL", "全站共有数值特征；缺失按传感器/气象过程处理"),
            )
        for spec in STATION_SPECS:
            for name in spec.extra_columns:
                conn.execute(
                    "INSERT INTO schema_metadata VALUES (?, ?, ?, ?, ?)",
                    (name, "station_calibration", "station_specific", spec.station_id, "仅该工业区站校准记录有值，其他站结构为空"),
                )

        seq = 0
        source_manifest: list[dict[str, Any]] = []
        for index, source_spec in enumerate(SOURCE_STATION_SPECS):
            total = int(source_spec["n"])
            holdout_n = int(round(total * SOURCE_HOLDOUT_FRACTION))
            train_n = total - holdout_n
            rng = np.random.default_rng(seed + 1000 + index)
            station_id = str(source_spec["station_id"])
            profile = str(source_spec["shift"])
            train_columns, train_y = _build_rows(station_id, profile, (), train_n, rng)
            seq = _insert_block(conn, "source_labeled", station_id, "train", seq, train_columns, train_y)
            hold_rng = np.random.default_rng(seed + 2000 + index)
            hold_columns, hold_y = _build_rows(station_id, profile, (), holdout_n, hold_rng)
            seq = _insert_block(conn, "source_labeled", station_id, "holdout", seq, hold_columns, hold_y)
            source_manifest.append(
                {
                    "station_id": station_id,
                    "station_type": source_spec["station_type"],
                    "profile": profile,
                    "n_total": total,
                    "n_train": train_n,
                    "n_holdout": holdout_n,
                }
            )

        target_manifest: list[dict[str, Any]] = []
        for spec in STATION_SPECS:
            rng_train = np.random.default_rng(seed + spec.seed)
            train_columns, train_y = _build_rows(
                spec.station_id, spec.shift_profile, spec.extra_columns, spec.n_train, rng_train
            )
            seq = _insert_block(conn, "target_labeled", spec.station_id, "train", seq, train_columns, train_y)
            rng_hold = np.random.default_rng(seed + spec.seed + 77)
            hold_columns, hold_y = _build_rows(
                spec.station_id, spec.shift_profile, spec.extra_columns, spec.n_holdout, rng_hold
            )
            seq = _insert_block(conn, "target_labeled", spec.station_id, "holdout", seq, hold_columns, hold_y)
            rng_unlabeled = np.random.default_rng(seed + spec.seed + 999)
            unlabeled_columns, _ = _build_rows(
                spec.station_id, spec.shift_profile, spec.extra_columns, spec.n_unlabeled, rng_unlabeled
            )
            seq = _insert_block(
                conn,
                "target_unlabeled",
                spec.station_id,
                "unlabeled",
                seq,
                unlabeled_columns,
                np.zeros(spec.n_unlabeled, dtype=int),
            )
            target_manifest.append(
                {
                    "station_id": spec.station_id,
                    "station_type": spec.station_type,
                    "profile": spec.shift_profile,
                    "n_labeled_total": spec.n_labeled_total,
                    "n_train": spec.n_train,
                    "n_holdout": spec.n_holdout,
                    "n_unlabeled": spec.n_unlabeled,
                    "extra_columns": list(spec.extra_columns),
                    "seed": spec.seed,
                }
            )
        conn.commit()
    finally:
        conn.close()

    manifest = {
        "protocol_version": "air-migration-2026-12-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "generator": "air_migration.generator.generate_dataset",
        "sqlite_path": str(db_path.relative_to(data_path.parent) if data_path.name == "data" else db_path),
        "tables": ["source_labeled", "target_labeled", "target_unlabeled", "schema_metadata"],
        "columns": {"all": ALL_COLUMNS, "common": list(COMMON_FEATURES), "station_specific": STATION_EXTRA_MAP},
        "source_stations": source_manifest,
        "target_stations": target_manifest,
        "label_order": list(LABELS),
        "missing_design": {
            "clustered_common_missing": True,
            "humidity_missing_in_rain": 0.20,
            "station_specific_structural_missing": True,
        },
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
