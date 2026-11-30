from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import __version__
from .utils import deep_merge, ensure_dir, load_json, sha256_file, write_json


DEFAULT_CONFIG: dict[str, Any] = {
    "n_records": 900,
    "n_athletes": 30,
    "n_classes": 4,
    "profile": {
        "name": "default",
        "scale_multiplier": 1.0,
        "noise_sd": 0.0,
        "feature_multipliers": {},
    },
    "anomalies": {
        "quality_label_lowering": 0.025,
        "missing_numeric": 0.012,
        "extreme_numeric": 0.012,
        "unknown_category": 0.006,
        "non_numeric_text": 0.004,
    },
    "ambiguous_action_rate": 0.055,
}

ACTION_LEVELS = ["squat", "lunge", "jump", "sprint"]
QUALITY_LEVELS = ["A", "B", "C", "D"]
SUBTYPES = {
    "squat": ["back", "front", "goblet"],
    "lunge": ["forward", "lateral", "reverse"],
    "jump": ["countermovement", "box", "broad"],
    "sprint": ["acceleration", "max_velocity", "flying"],
}
VENUES = ["gym", "track", "field", "platform"]

BASE_PROFILES: dict[str, dict[str, float]] = {
    "squat": {
        "accel_rms": 2.1,
        "gyro_peak": 185.0,
        "joint_rom": 94.0,
        "impact_peak": 1.45,
        "cadence_hz": 0.52,
        "trunk_lean_deg": 14.0,
        "knee_flexion_deg": 102.0,
        "hip_flexion_deg": 88.0,
        "ankle_flexion_deg": 31.0,
        "flight_time_s": 0.02,
        "ground_contact_s": 0.91,
        "stride_length_m": 0.22,
        "vertical_oscillation_cm": 2.1,
        "load_rate_bw_s": 2.5,
        "peak_force_bw": 1.85,
        "balance_hold_s": 1.05,
    },
    "lunge": {
        "accel_rms": 2.55,
        "gyro_peak": 205.0,
        "joint_rom": 78.0,
        "impact_peak": 1.65,
        "cadence_hz": 0.60,
        "trunk_lean_deg": 10.5,
        "knee_flexion_deg": 82.0,
        "hip_flexion_deg": 64.0,
        "ankle_flexion_deg": 25.0,
        "flight_time_s": 0.06,
        "ground_contact_s": 0.63,
        "stride_length_m": 0.71,
        "vertical_oscillation_cm": 3.5,
        "load_rate_bw_s": 2.1,
        "peak_force_bw": 1.45,
        "balance_hold_s": 1.26,
    },
    "jump": {
        "accel_rms": 4.4,
        "gyro_peak": 315.0,
        "joint_rom": 78.0,
        "impact_peak": 4.9,
        "cadence_hz": 1.18,
        "trunk_lean_deg": 8.0,
        "knee_flexion_deg": 68.0,
        "hip_flexion_deg": 72.0,
        "ankle_flexion_deg": 37.0,
        "flight_time_s": 0.42,
        "ground_contact_s": 0.28,
        "stride_length_m": 1.15,
        "vertical_oscillation_cm": 29.0,
        "load_rate_bw_s": 6.8,
        "peak_force_bw": 3.4,
        "balance_hold_s": 0.48,
    },
    "sprint": {
        "accel_rms": 3.25,
        "gyro_peak": 265.0,
        "joint_rom": 66.0,
        "impact_peak": 2.65,
        "cadence_hz": 2.15,
        "trunk_lean_deg": 18.0,
        "knee_flexion_deg": 76.0,
        "hip_flexion_deg": 79.0,
        "ankle_flexion_deg": 29.0,
        "flight_time_s": 0.14,
        "ground_contact_s": 0.16,
        "stride_length_m": 1.83,
        "vertical_oscillation_cm": 8.8,
        "load_rate_bw_s": 5.2,
        "peak_force_bw": 2.8,
        "balance_hold_s": 0.31,
    },
}


def _action_quality_probabilities(action: str) -> np.ndarray:
    profiles = {
        "squat": [0.42, 0.34, 0.18, 0.06],
        "lunge": [0.39, 0.35, 0.20, 0.06],
        "jump": [0.36, 0.33, 0.23, 0.08],
        "sprint": [0.34, 0.35, 0.23, 0.08],
    }
    probabilities = np.asarray(profiles[action], dtype=float)
    return probabilities / probabilities.sum()


def _sensor_medians(action: str) -> dict[str, np.ndarray]:
    base = BASE_PROFILES[action]
    return {
        "accel": np.array([base["accel_rms"]] * 2),
        "gyro": np.array([base["gyro_peak"]] * 2),
        "joint": np.array([base["joint_rom"]] * 2),
        "impact": np.array([base["impact_peak"]] * 2),
    }


def _make_numeric_features(
    rng: np.random.Generator,
    action: str,
    quality_ordinal: int,
    subtype: str,
    venue: str,
    athlete_effect: float,
    subtype_effect: float,
    venue_effect: float,
) -> dict[str, float]:
    base = BASE_PROFILES[action]
    quality_ordinal = int(quality_ordinal)
    quality_degradation = quality_ordinal / 3.0

    subtype_scale = 1.0 + subtype_effect + 0.025 * SUBTYPES[action].index(subtype)
    venue_scale = 1.0 + venue_effect + 0.018 * VENUES.index(venue)
    common_scale = subtype_scale * venue_scale * (1.0 + athlete_effect)

    scale_by_group = {
        "accel": common_scale * (1.0 + 0.02 * rng.normal()),
        "gyro": common_scale * (1.0 + 0.025 * rng.normal()),
        "joint": common_scale * (1.0 + 0.018 * rng.normal()),
        "impact": common_scale * (1.0 + 0.035 * rng.normal()),
    }
    # Quality affects consistency/asymmetry much more than the shared amplitude.
    left = {}
    right = {}
    for group in ("accel", "gyro", "joint", "impact"):
        median = _sensor_medians(action)[group]
        shared = scale_by_group[group] * median
        asymmetry_sd = 0.028 + 0.105 * quality_degradation
        left[group] = shared[0] * (1.0 + rng.normal(scale=asymmetry_sd))
        right[group] = shared[1] * (
            1.0 + 0.045 * quality_degradation + rng.normal(scale=asymmetry_sd)
        )

    quality_shift = quality_degradation * (1.0 + 0.08 * rng.normal())
    cadence = base["cadence_hz"] * (
        1.0 - 0.08 * quality_degradation + 0.065 * rng.normal()
    )
    trunk = base["trunk_lean_deg"] + 5.2 * quality_degradation + 3.0 * rng.normal()
    knee = base["knee_flexion_deg"] * (1.0 - 0.08 * quality_degradation) + 6.5 * rng.normal()
    hip = base["hip_flexion_deg"] * (1.0 - 0.05 * quality_degradation) + 7.0 * rng.normal()
    ankle = base["ankle_flexion_deg"] * (1.0 - 0.06 * quality_degradation) + 5.0 * rng.normal()
    flight = max(
        0.0,
        base["flight_time_s"] * (1.0 - 0.16 * quality_degradation) + 0.055 * rng.normal(),
    )
    contact = max(
        0.01,
        base["ground_contact_s"] * (1.0 + 0.10 * quality_degradation) + 0.065 * rng.normal(),
    )
    stride = base["stride_length_m"] * (1.0 - 0.04 * quality_degradation) + 0.13 * rng.normal()
    vertical = base["vertical_oscillation_cm"] * (1.0 - 0.07 * quality_degradation) + 3.2 * rng.normal()
    load_rate = base["load_rate_bw_s"] * (1.0 + 0.12 * quality_shift) + 0.85 * rng.normal()
    peak_force = base["peak_force_bw"] * (1.0 - 0.04 * quality_degradation) + 0.38 * rng.normal()
    balance = max(
        0.05,
        base["balance_hold_s"] * (1.0 - 0.18 * quality_degradation) + 0.20 * rng.normal(),
    )

    values = {
        "left_accel_rms": left["accel"],
        "right_accel_rms": right["accel"],
        "left_gyro_peak": left["gyro"],
        "right_gyro_peak": right["gyro"],
        "left_joint_rom": left["joint"],
        "right_joint_rom": right["joint"],
        "left_impact_peak": left["impact"],
        "right_impact_peak": right["impact"],
        "cadence_hz": cadence,
        "trunk_lean_deg": trunk,
        "knee_flexion_deg": knee,
        "hip_flexion_deg": hip,
        "ankle_flexion_deg": ankle,
        "flight_time_s": flight,
        "ground_contact_s": contact,
        "stride_length_m": stride,
        "vertical_oscillation_cm": vertical,
        "load_rate_bw_s": load_rate,
        "peak_force_bw": peak_force,
        "balance_hold_s": balance,
    }
    return values


def generate_dataframe(config: dict[str, Any], seed: int) -> tuple[pd.DataFrame, dict[str, Any]]:
    n_records = int(config["n_records"])
    n_athletes = int(config["n_athletes"])
    if n_records < 20 or n_athletes < 2 or n_athletes > n_records:
        raise ValueError("n_records 至少为 20，n_athletes 至少为 2 且不能超过记录数")
    if tuple(config.get("_actions", ACTION_LEVELS)) != tuple(ACTION_LEVELS):
        raise ValueError("当前样本生成器固定使用 squat/lunge/jump/sprint 四类动作")

    rng = np.random.default_rng(seed)
    quality_rng = np.random.default_rng(seed + 1009)
    anomaly_rng = np.random.default_rng(seed + 7919)
    profile_rng = np.random.default_rng(seed + 104729)

    athletes = [f"A{i:03d}" for i in range(1, n_athletes + 1)]
    athlete_effect = dict(zip(athletes, rng.normal(0.0, 0.055, size=n_athletes)))
    athlete_quality_bias = {
        athlete: rng.normal(0.0, 0.26, size=len(QUALITY_LEVELS))
        for athlete in athletes
    }
    athlete_action_pref = {
        athlete: rng.normal(0.0, 0.12, size=len(ACTION_LEVELS)) for athlete in athletes
    }
    subtype_effect = {
        level: float(rng.normal(0.0, 0.035))
        for levels in SUBTYPES.values()
        for level in levels
    }
    venue_effect = {level: float(rng.normal(0.0, 0.03)) for level in VENUES}
    subtype_quality_bias = {
        level: rng.normal(0.0, 0.32, size=len(QUALITY_LEVELS))
        for levels in SUBTYPES.values()
        for level in levels
    }
    venue_quality_bias = {
        level: rng.normal(0.0, 0.28, size=len(QUALITY_LEVELS)) for level in VENUES
    }
    subtype_venue_quality_bias = {
        (subtype, venue): rng.normal(0.0, 0.48, size=len(QUALITY_LEVELS))
        for subtypes in SUBTYPES.values()
        for subtype in subtypes
        for venue in VENUES
    }

    rows: list[dict[str, Any]] = []
    athlete_order = [athletes[idx % n_athletes] for idx in rng.permutation(n_records)]
    for index, athlete in enumerate(athlete_order):
        logits = np.log(np.asarray([0.30, 0.24, 0.23, 0.23])) + athlete_action_pref[athlete]
        action_probs = np.exp(logits - logits.max())
        action_probs /= action_probs.sum()
        action = str(rng.choice(ACTION_LEVELS, p=action_probs))

        subtype = str(rng.choice(SUBTYPES[action]))
        venue_probs = np.asarray([0.34, 0.26, 0.24, 0.16])
        if action == "sprint":
            venue_probs = np.asarray([0.18, 0.52, 0.25, 0.05])
        elif action == "jump":
            venue_probs = np.asarray([0.44, 0.10, 0.22, 0.24])
        venue = str(rng.choice(VENUES, p=venue_probs))

        quality_logits = (
            np.log(_action_quality_probabilities(action))
            + athlete_quality_bias[athlete]
            + subtype_quality_bias[subtype]
            + venue_quality_bias[venue]
            + subtype_venue_quality_bias[(subtype, venue)]
            + 0.06 * quality_rng.normal(size=len(QUALITY_LEVELS))
        )
        quality_logits -= quality_logits.max()
        quality_probs = np.exp(quality_logits)
        quality_probs /= quality_probs.sum()
        quality_ordinal = int(quality_rng.choice(len(QUALITY_LEVELS), p=quality_probs))
        quality = QUALITY_LEVELS[quality_ordinal]

        numeric = _make_numeric_features(
            rng=rng,
            action=action,
            quality_ordinal=quality_ordinal,
            subtype=subtype,
            venue=venue,
            athlete_effect=athlete_effect[athlete],
            subtype_effect=subtype_effect[subtype],
            venue_effect=venue_effect[venue],
        )
        ambiguity_rate = float(config.get("ambiguous_action_rate", 0.0))
        if ambiguity_rate > 0 and rng.random() < ambiguity_rate:
            alternatives = [item for item in ACTION_LEVELS if item != action]
            blended_action = str(rng.choice(alternatives))
            blended_subtype = str(rng.choice(SUBTYPES[blended_action]))
            alternative = _make_numeric_features(
                rng=rng,
                action=blended_action,
                quality_ordinal=quality_ordinal,
                subtype=blended_subtype,
                venue=venue,
                athlete_effect=athlete_effect[athlete],
                subtype_effect=subtype_effect[blended_subtype],
                venue_effect=venue_effect[venue],
            )
            blend = float(rng.uniform(0.22, 0.48))
            numeric = {
                column: (1.0 - blend) * value + blend * alternative[column]
                for column, value in numeric.items()
            }
        row: dict[str, Any] = {
            "record_id": f"R{index + 1:06d}",
            "athlete_id": athlete,
            "action_label": action,
            "quality_label": quality,
            "action_subtype": subtype,
            "venue": venue,
            "injected_anomaly": "",
        }
        row.update(numeric)
        rows.append(row)

    frame = pd.DataFrame(rows)
    anomaly_cfg = config.get("anomalies", {})
    n_total = len(frame)

    quality_rate = float(anomaly_cfg.get("quality_label_lowering", 0.0))
    n_quality_anomalies = int(round(quality_rate * n_total))
    if n_quality_anomalies > 0:
        eligible = np.flatnonzero(frame["quality_label"].isin(["A", "B", "C"]).to_numpy())
        chosen = anomaly_rng.choice(
            eligible, size=min(n_quality_anomalies, len(eligible)), replace=False
        )
        for row_index in chosen:
            current = QUALITY_LEVELS.index(str(frame.at[row_index, "quality_label"]))
            target = len(QUALITY_LEVELS) - 1
            if target <= current:
                target = current
            frame.at[row_index, "quality_label"] = QUALITY_LEVELS[target]
            frame.at[row_index, "injected_anomaly"] = "quality_label_lowered"

    numeric_cols = [
        column
        for column in frame.columns
        if column
        not in {
            "record_id",
            "athlete_id",
            "action_label",
            "quality_label",
            "action_subtype",
            "venue",
            "injected_anomaly",
        }
    ]

    missing_rate = float(anomaly_cfg.get("missing_numeric", 0.0))
    n_missing_rows = int(round(missing_rate * n_total))
    if n_missing_rows > 0:
        chosen = anomaly_rng.choice(n_total, size=min(n_missing_rows, n_total), replace=False)
        for row_index in chosen:
            column = numeric_cols[int(anomaly_rng.integers(0, len(numeric_cols)))]
            current = frame.at[row_index, "injected_anomaly"]
            frame.at[row_index, column] = np.nan
            frame.at[row_index, "injected_anomaly"] = (
                f"{current};missing_numeric" if current else "missing_numeric"
            )

    extreme_rate = float(anomaly_cfg.get("extreme_numeric", 0.0))
    n_extreme_rows = int(round(extreme_rate * n_total))
    if n_extreme_rows > 0:
        chosen = anomaly_rng.choice(n_total, size=min(n_extreme_rows, n_total), replace=False)
        for row_index in chosen:
            column = numeric_cols[int(anomaly_rng.integers(0, len(numeric_cols)))]
            current = float(frame.at[row_index, column])
            multiplier = float(anomaly_rng.choice([8.0, 12.0, -9.0]))
            frame.at[row_index, column] = current * multiplier
            current_flag = frame.at[row_index, "injected_anomaly"]
            frame.at[row_index, "injected_anomaly"] = (
                f"{current_flag};extreme_numeric" if current_flag else "extreme_numeric"
            )

    unknown_rate = float(anomaly_cfg.get("unknown_category", 0.0))
    n_unknown_rows = int(round(unknown_rate * n_total))
    if n_unknown_rows > 0:
        chosen = anomaly_rng.choice(n_total, size=min(n_unknown_rows, n_total), replace=False)
        for row_index in chosen:
            if anomaly_rng.random() < 0.5:
                frame.at[row_index, "action_subtype"] = "unseen_subtype"
            else:
                frame.at[row_index, "venue"] = "unseen_venue"
            current_flag = frame.at[row_index, "injected_anomaly"]
            frame.at[row_index, "injected_anomaly"] = (
                f"{current_flag};unknown_category" if current_flag else "unknown_category"
            )

    text_rate = float(anomaly_cfg.get("non_numeric_text", 0.0))
    n_text_rows = int(round(text_rate * n_total))
    if n_text_rows > 0:
        chosen = anomaly_rng.choice(n_total, size=min(n_text_rows, n_total), replace=False)
        for row_index in chosen:
            column = numeric_cols[int(anomaly_rng.integers(0, len(numeric_cols)))]
            if not pd.api.types.is_object_dtype(frame[column]):
                frame[column] = frame[column].astype(object)
            frame.at[row_index, column] = "sensor_error"
            current_flag = frame.at[row_index, "injected_anomaly"]
            frame.at[row_index, "injected_anomaly"] = (
                f"{current_flag};non_numeric_text" if current_flag else "non_numeric_text"
            )

    profile = config.get("profile", {})
    profile_name = str(profile.get("name", "default"))
    if profile_name == "shifted":
        default_shift = 1.025
    else:
        default_shift = 1.0
    scale_multiplier = float(profile.get("scale_multiplier", default_shift))
    noise_sd = float(profile.get("noise_sd", 0.012 if profile_name == "shifted" else 0.0))
    feature_multipliers = {
        str(key): float(value) for key, value in profile.get("feature_multipliers", {}).items()
    }
    if profile_name != "default" or scale_multiplier != 1.0 or noise_sd > 0.0 or feature_multipliers:
        for column in numeric_cols:
            multiplier = scale_multiplier * feature_multipliers.get(column, 1.0)
            values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
            jitter = profile_rng.normal(0.0, noise_sd, size=len(values))
            values = values * multiplier * (1.0 + jitter)
            frame[column] = values

    frame = frame.sort_values("record_id", kind="mergesort").reset_index(drop=True)
    meta = {
        "generator_version": __version__,
        "seed": int(seed),
        "n_records": int(len(frame)),
        "n_athletes": int(frame["athlete_id"].nunique()),
        "actions": sorted(frame["action_label"].unique().tolist()),
        "quality_levels": QUALITY_LEVELS,
        "quality_order_best_to_worst": QUALITY_LEVELS,
        "categorical_features": ["action_subtype", "venue"],
        "numeric_features": numeric_cols,
        "feature_profile": profile_name,
        "profile": profile,
        "anomaly_config": anomaly_cfg,
        "ambiguous_action_rate": float(config.get("ambiguous_action_rate", 0.0)),
        "anomaly_counts": (
            frame["injected_anomaly"]
            .fillna("")
            .astype(str)
            .str.split(";")
            .explode()
            .loc[lambda series: series != ""]
            .value_counts()
            .sort_index()
            .to_dict()
        ),
    }
    return frame, meta


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="按固定随机种子生成可复现的运动传感器训练记录。"
    )
    parser.add_argument("--output", required=True, help="输出 CSV 路径，例如 data/sample.csv")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-records", type=int, default=None)
    parser.add_argument("--n-athletes", type=int, default=None)
    parser.add_argument(
        "--profile",
        choices=["default", "shifted"],
        default=None,
        help="特征口径：default 或轻微漂移的 shifted",
    )
    parser.add_argument(
        "--anomaly-rate",
        type=float,
        default=None,
        help="质量标签被下调的记录比例，覆盖配置中的 anomalies.quality_label_lowering",
    )
    parser.add_argument("--config", default=None, help="JSON 配置文件")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = deep_merge(DEFAULT_CONFIG, load_json(args.config))
    if args.n_records is not None:
        config["n_records"] = args.n_records
    if args.n_athletes is not None:
        config["n_athletes"] = args.n_athletes
    if args.profile is not None:
        config.setdefault("profile", {})["name"] = args.profile
    if args.anomaly_rate is not None:
        config.setdefault("anomalies", {})["quality_label_lowering"] = args.anomaly_rate

    frame, meta = generate_dataframe(config, args.seed)
    output = Path(args.output)
    ensure_dir(output.parent if str(output.parent) else ".")
    frame.to_csv(output, index=False, float_format="%.8f")
    meta["data_file"] = str(output)
    meta["data_sha256"] = sha256_file(output)
    meta_path = output.with_suffix(output.suffix + ".meta.json")
    write_json(meta_path, meta)
    print(f"已生成 {len(frame)} 条记录: {output}")
    print(f"样本元数据: {meta_path}")


if __name__ == "__main__":
    main()
