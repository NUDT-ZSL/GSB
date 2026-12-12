"""Deterministic synthetic coastal dataset for offline validation and demos.

The generator is not used by the production inference path.  It creates data
with the same long-table semantics and the difficult missing/jump/rare-class
structure described in the task, plus independent cause truth for checks.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import CLASS_ZH, RANDOM_SEED


CLASS_PROBABILITIES = {
    "erosion": 0.36,
    "accretion": 0.16,
    "stable": 0.40,
    "artificial": 0.08,
}

PROFILE_COLUMNS = [
    "segment_id", "quarter_index", "quarter_label",
    "profile_elevation_diff_mean_m", "profile_elevation_diff_std_m",
    "profile_area_change_m2", "shoreline_retreat_m", "foreshore_slope_change",
]
IMAGE_COLUMNS = [
    "segment_id", "quarter_index", "quarter_label",
    "vegetation_cover_change_ratio", "wet_sand_width_m",
    "bare_rock_exposure_ratio", "hard_defense_coverage_ratio",
]
ENV_COLUMNS = ["quarter_index", "quarter_label", "tide_level_m", "wave_height_m", "wave_energy_kwm"]
META_COLUMNS = ["segment_id", "segment_type", "shoreline_material", "region", "baseline_tide_range_m"]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _disjoint_choice(rng: np.random.Generator, population: np.ndarray, count: int, used: set[str]) -> list[str]:
    available = [item for item in population if str(item) not in used]
    rng.shuffle(available)
    chosen = available[: min(count, len(available))]
    used.update(str(item) for item in chosen)
    return [str(item) for item in chosen]


def generate_dataset(
    out_dir: str | Path,
    segments: int = 2500,
    quarters: int = 12,
    seed: int = RANDOM_SEED,
    holdout_ratio: float = 0.25,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    class_codes = list(CLASS_PROBABILITIES)
    probabilities = np.array([CLASS_PROBABILITIES[c] for c in class_codes], dtype=float)
    probabilities /= probabilities.sum()
    labels = rng.choice(class_codes, size=segments, p=probabilities)
    segment_ids = [f"SEG-{index + 1:05d}" for index in range(segments)]

    split_by_segment: dict[str, str] = {}
    holdout_ids: list[str] = []
    for code in class_codes:
        indices = np.where(labels == code)[0]
        rng.shuffle(indices)
        holdout_count = int(round(len(indices) * holdout_ratio))
        for position, index in enumerate(indices):
            sid = segment_ids[int(index)]
            split = "holdout" if position < holdout_count else "train"
            split_by_segment[sid] = split
            if split == "holdout":
                holdout_ids.append(sid)

    used_flags: set[str] = set()
    holdout_array = np.array([sid for sid in segment_ids if split_by_segment[sid] == "holdout"])
    missing_dom_ids = set(_disjoint_choice(rng, holdout_array, max(20, int(len(holdout_array) * 0.075)), used_flags))
    missing_obs_ids = set(_disjoint_choice(rng, holdout_array, max(15, int(len(holdout_array) * 0.055)), used_flags))
    wet_jump_ids = set(_disjoint_choice(rng, holdout_array, max(35, int(len(holdout_array) * 0.13)), used_flags))
    wave_ids = set(_disjoint_choice(rng, holdout_array, max(18, int(len(holdout_array) * 0.06)), used_flags))
    boundary_ids = set(_disjoint_choice(rng, holdout_array, max(25, int(len(holdout_array) * 0.09)), used_flags))
    artificial_holdout = [sid for sid, code in zip(segment_ids, labels) if code == "artificial" and split_by_segment[sid] == "holdout"]
    rare_ids = set(artificial_holdout) - used_flags

    cause_truth_rows: list[dict[str, Any]] = []
    for sid in sorted(missing_dom_ids):
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "missing_dominant", "cause_family": "missing_dominant", "expected_pair": "erosion|stable", "note": "剖面关键统计成片缺测"})
    for sid in sorted(missing_obs_ids):
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "observed_dominant", "cause_family": "observed_dominant", "expected_pair": "erosion|stable", "note": "非关键特征缺测但关键观测完整"})
    for sid in sorted(wet_jump_ids):
        code = labels[segment_ids.index(sid)]
        pair = "artificial|stable" if code == "artificial" else ("accretion|stable" if code == "accretion" else "erosion|stable")
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "observed_wet_sand_jump", "cause_family": "observed_dominant", "expected_pair": pair, "note": "湿沙带宽度相邻季次跳变"})
    for sid in sorted(wave_ids):
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "observed_wave_tide", "cause_family": "observed_dominant", "expected_pair": "erosion|stable", "note": "潮位波候极端季扰动"})
    for sid in sorted(rare_ids):
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "rare_artificial_structure", "cause_family": "rare_structure", "expected_pair": "artificial|stable", "note": "稀类人工改造与护岸材料"})
    for sid in sorted(boundary_ids):
        cause_truth_rows.append({"segment_id": sid, "split": "holdout", "true_cause": "observed_boundary", "cause_family": "observed_dominant", "expected_pair": "erosion|stable", "note": "趋势接近判别边界"})

    quarter_labels = [f"{2022 + (q - 1) // 4}Q{(q - 1) % 4 + 1}" for q in range(1, quarters + 1)]
    storm_quarters = set(int(x) for x in rng.choice(range(1, quarters + 1), size=max(1, quarters // 6), replace=False))
    env_rows: list[dict[str, Any]] = []
    env_by_q: dict[int, dict[str, float]] = {}
    for q, label in enumerate(quarter_labels, start=1):
        seasonal = np.sin(2 * np.pi * ((q - 1) % 4) / 4)
        tide = float(1.8 + 0.32 * seasonal + rng.normal(0, 0.07))
        wave = float(max(0.35, 0.82 + 0.48 * max(0.0, seasonal) + (0.95 if q in storm_quarters else 0.0) + rng.normal(0, 0.11)))
        energy = float(max(1.0, 7.5 * wave * wave + rng.normal(0, 0.8)))
        env_by_q[q] = {"tide_level_m": tide, "wave_height_m": wave, "wave_energy_kwm": energy}
        env_rows.append({"quarter_index": q, "quarter_label": label, **env_by_q[q]})

    metadata_rows: list[dict[str, Any]] = []
    profile_rows: list[dict[str, Any]] = []
    image_rows: list[dict[str, Any]] = []

    for segment_index, (sid, code) in enumerate(zip(segment_ids, labels)):
        if code == "erosion":
            segment_type = str(rng.choice(["sand_beach", "gravel_beach", "mudflat", "rocky_coast"], p=[0.42, 0.25, 0.13, 0.20]))
            material = {"sand_beach": "sand", "gravel_beach": "gravel", "mudflat": "mud", "rocky_coast": "bedrock"}[segment_type]
            retreat_rate = float(rng.uniform(0.28, 1.05))
            retreat0 = float(rng.uniform(0.15, 1.25))
            accel = float(rng.uniform(0.005, 0.030))
            elev_rate = float(-rng.uniform(0.025, 0.140))
            area_rate = float(-rng.uniform(2.0, 11.0))
            slope_rate = float(rng.uniform(0.002, 0.012))
            veg_rate = float(-rng.uniform(0.004, 0.025))
            wet_base = float(rng.uniform(9.0, 21.0))
            wet_trend = float(rng.uniform(-0.15, 0.35))
            rock_base = float(rng.uniform(0.04, 0.28) if segment_type != "rocky_coast" else rng.uniform(0.35, 0.72))
            rock_trend = float(rng.uniform(0.001, 0.010))
            hard_base = float(rng.uniform(0.0, 0.08))
        elif code == "accretion":
            segment_type = str(rng.choice(["mudflat", "sand_beach", "gravel_beach"], p=[0.45, 0.40, 0.15]))
            material = {"mudflat": "mud", "sand_beach": "sand", "gravel_beach": "gravel"}[segment_type]
            retreat_rate = float(-rng.uniform(0.30, 1.40))
            retreat0 = float(rng.uniform(-0.2, 0.8))
            accel = float(-rng.uniform(0.0, 0.018))
            elev_rate = float(rng.uniform(0.020, 0.130))
            area_rate = float(rng.uniform(2.0, 10.0))
            slope_rate = float(-rng.uniform(0.001, 0.009))
            veg_rate = float(rng.uniform(0.004, 0.026))
            wet_base = float(rng.uniform(12.0, 26.0))
            wet_trend = float(rng.uniform(0.20, 0.70))
            rock_base = float(rng.uniform(0.01, 0.12))
            rock_trend = float(rng.uniform(-0.002, 0.002))
            hard_base = float(rng.uniform(0.0, 0.05))
        elif code == "artificial":
            segment_type = str(rng.choice(["hard_revetment", "seawall", "managed_shore"], p=[0.55, 0.25, 0.20]))
            material = str(rng.choice(["concrete", "riprap", "rock", "sand"], p=[0.48, 0.32, 0.12, 0.08]))
            retreat_rate = float(rng.uniform(-0.05, 0.07))
            retreat0 = float(rng.uniform(-0.1, 0.4))
            accel = 0.0
            elev_rate = float(rng.uniform(-0.010, 0.020))
            area_rate = float(rng.uniform(-0.8, 1.2))
            slope_rate = float(rng.uniform(-0.003, 0.003))
            veg_rate = float(rng.uniform(-0.006, 0.008))
            wet_base = float(rng.uniform(4.0, 12.0))
            wet_trend = float(rng.uniform(-0.05, 0.10))
            rock_base = float(rng.uniform(0.18, 0.48))
            rock_trend = float(rng.uniform(-0.002, 0.004))
            hard_base = float(rng.uniform(0.55, 0.95))
        else:
            segment_type = str(rng.choice(["sand_beach", "gravel_beach", "mudflat", "dune"], p=[0.42, 0.25, 0.18, 0.15]))
            material = {"sand_beach": "sand", "gravel_beach": "gravel", "mudflat": "mud", "dune": "sand"}[segment_type]
            retreat_rate = float(rng.uniform(-0.12, 0.12))
            retreat0 = float(rng.uniform(-0.25, 0.35))
            accel = 0.0
            elev_rate = float(rng.uniform(-0.018, 0.018))
            area_rate = float(rng.uniform(-1.2, 1.2))
            slope_rate = float(rng.uniform(-0.003, 0.003))
            veg_rate = float(rng.uniform(-0.006, 0.006))
            wet_base = float(rng.uniform(10.0, 24.0))
            wet_trend = float(rng.uniform(-0.08, 0.08))
            rock_base = float(rng.uniform(0.02, 0.22))
            rock_trend = float(rng.uniform(-0.002, 0.003))
            hard_base = float(rng.uniform(0.0, 0.10))

        if sid in boundary_ids and code == "erosion":
            retreat_rate = float(rng.uniform(0.10, 0.28))
            elev_rate = float(-rng.uniform(0.010, 0.035))
        if sid in boundary_ids and code == "stable":
            retreat_rate = float(rng.uniform(0.08, 0.18))

        region = str(rng.choice(["north_coast", "central_coast", "south_coast"]))
        tide_range = float(rng.uniform(1.2, 3.8))
        metadata_rows.append({
            "segment_id": sid, "segment_type": segment_type, "shoreline_material": material,
            "region": region, "baseline_tide_range_m": round(tide_range, 3),
        })

        exposure = float(rng.uniform(0.65, 1.35))
        jump_quarter = int(rng.integers(3, quarters)) if quarters >= 4 else 1
        jump_delta = 0.0
        if sid in wet_jump_ids:
            jump_quarter = int(rng.integers(max(2, quarters // 3), quarters + 1))
            jump_delta = float(rng.choice([-1.0, 1.0]) * rng.uniform(9.0, 17.0))

        missing_plan: dict[int, list[str]] = {}
        if sid in missing_dom_ids:
            start = int(rng.integers(2, max(3, quarters - 3)))
            length = int(rng.integers(3, min(6, max(3, quarters - start + 1)) + 1))
            columns = [
                "profile_elevation_diff_mean_m", "profile_elevation_diff_std_m",
                "profile_area_change_m2", "shoreline_retreat_m", "foreshore_slope_change",
                "wet_sand_width_m", "vegetation_cover_change_ratio",
            ]
            for q in range(start, min(quarters, start + length - 1) + 1):
                missing_plan[q] = columns
        elif sid in missing_obs_ids:
            start = int(rng.integers(1, max(2, quarters - 4)))
            length = min(quarters, int(rng.integers(max(4, quarters // 2), quarters + 1)))
            columns = [
                "profile_elevation_diff_std_m", "bare_rock_exposure_ratio",
                "hard_defense_coverage_ratio", "vegetation_cover_change_ratio",
            ]
            for q in range(start, min(quarters, start + length - 1) + 1):
                missing_plan[q] = columns
        elif rng.random() < 0.22:
            column = str(rng.choice([
                "profile_elevation_diff_std_m", "bare_rock_exposure_ratio",
                "hard_defense_coverage_ratio", "vegetation_cover_change_ratio",
                "wet_sand_width_m",
            ]))
            start = int(rng.integers(1, max(2, quarters - 2)))
            length = min(quarters - start + 1, max(2, quarters // 3))
            for q in range(start, start + length):
                missing_plan[q] = [column]

        for q, label in enumerate(quarter_labels, start=1):
            env = env_by_q[q]
            storm_pulse = 0.0
            if q in storm_quarters and rng.random() < 0.72:
                storm_pulse = float(rng.uniform(0.35, 1.15) * exposure)

            retreat_value = retreat0 + retreat_rate * (q - 1) + accel * (q - 1) ** 2
            retreat_value += storm_pulse * 0.55 + float(rng.normal(0, 0.22))
            elev_value = elev_rate + float(rng.normal(0, 0.025)) - storm_pulse * 0.07
            elev_std = float(rng.uniform(0.020, 0.105) + abs(storm_pulse) * 0.025)
            area_value = area_rate + float(rng.normal(0, 1.15)) - storm_pulse * 1.8
            slope_value = slope_rate * (q - 1) + float(rng.normal(0, 0.0035))
            veg_value = veg_rate + float(rng.normal(0, 0.011))
            wet_value = wet_base + wet_trend * (q - 1) + 0.55 * (env["tide_level_m"] - 1.8)
            wet_value += float(rng.normal(0, 0.65))
            if q == jump_quarter and jump_delta:
                wet_value += jump_delta
            wet_value = float(np.clip(wet_value, 0.8, 42.0))
            rock_value = float(np.clip(rock_base + rock_trend * (q - 1) + rng.normal(0, 0.018), 0.0, 1.0))
            hard_value = float(np.clip(hard_base + rng.normal(0, 0.012), 0.0, 1.0))

            profile_row: dict[str, Any] = {
                "segment_id": sid, "quarter_index": q, "quarter_label": label,
                "profile_elevation_diff_mean_m": round(elev_value, 4),
                "profile_elevation_diff_std_m": round(elev_std, 4),
                "profile_area_change_m2": round(area_value, 3),
                "shoreline_retreat_m": round(retreat_value, 3),
                "foreshore_slope_change": round(slope_value, 5),
            }
            image_row: dict[str, Any] = {
                "segment_id": sid, "quarter_index": q, "quarter_label": label,
                "vegetation_cover_change_ratio": round(veg_value, 5),
                "wet_sand_width_m": round(wet_value, 3),
                "bare_rock_exposure_ratio": round(rock_value, 5),
                "hard_defense_coverage_ratio": round(hard_value, 5),
            }

            missing_columns = set(missing_plan.get(q, []))
            for column in PROFILE_COLUMNS[3:]:
                if column in missing_columns or rng.random() < 0.022:
                    profile_row[column] = None
            for column in IMAGE_COLUMNS[3:]:
                if column in missing_columns or rng.random() < 0.022:
                    image_row[column] = None
            profile_rows.append(profile_row)
            image_rows.append(image_row)

    profile_df = pd.DataFrame(profile_rows, columns=PROFILE_COLUMNS).sort_values(["segment_id", "quarter_index"], kind="stable")
    image_df = pd.DataFrame(image_rows, columns=IMAGE_COLUMNS).sort_values(["segment_id", "quarter_index"], kind="stable")
    env_df = pd.DataFrame(env_rows, columns=ENV_COLUMNS)
    meta_df = pd.DataFrame(metadata_rows, columns=META_COLUMNS)
    labels_df = pd.DataFrame({
        "segment_id": segment_ids,
        "label": [CLASS_ZH[code] for code in labels],
        "label_code": labels,
        "split": [split_by_segment[sid] for sid in segment_ids],
    })
    cause_df = pd.DataFrame(cause_truth_rows)

    outputs = {
        "profile_metrics.csv": profile_df,
        "image_metrics.csv": image_df,
        "tide_wave_records.csv": env_df,
        "segment_metadata.csv": meta_df,
        "labels.csv": labels_df,
        "cause_truth.csv": cause_df,
    }
    for filename, frame in outputs.items():
        frame.to_csv(out / filename, index=False, encoding="utf-8-sig")

    class_counts = {code: int((labels == code).sum()) for code in class_codes}
    summary = {
        "seed": seed,
        "segments": segments,
        "quarters": quarters,
        "holdout_ratio": holdout_ratio,
        "holdout_segments": len(holdout_ids),
        "class_counts": class_counts,
        "split_counts": labels_df["split"].value_counts().to_dict(),
        "designed_cause_counts": cause_df["true_cause"].value_counts().to_dict() if not cause_df.empty else {},
        "files": sorted(outputs),
    }
    (out / "generation_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {
        "seed": seed,
        "files": {name: _sha256(out / name) for name in [*outputs, "generation_summary.json"]},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
