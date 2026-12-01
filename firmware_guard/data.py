from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


FEATURE_NAMES = [
    "vibration_rms",
    "bearing_temperature",
    "oil_pressure",
    "motor_current",
    "coolant_flow",
    "control_latency_ms",
    "packet_retry_rate",
    "supply_voltage_ripple",
]

OLD_MODES = [
    "bearing_wear",
    "lubrication_failure",
    "motor_overload",
    "cooling_degradation",
]

NEW_MODES = [
    "firmware_control_latency",
    "firmware_packet_retry_storm",
    "firmware_cooling_mismatch",
]

MODE_DEFINITIONS = {
    "bearing_wear": {
        "group": "old",
        "description": "轴承磨损导致振动与轴承温度同时升高",
        "means": {
            "vibration_rms": 2.65,
            "bearing_temperature": 1.70,
            "motor_current": 0.25,
        },
    },
    "lubrication_failure": {
        "group": "old",
        "description": "润滑失效表现为油压下降并伴随轴承温升",
        "means": {
            "oil_pressure": -2.55,
            "bearing_temperature": 1.05,
            "vibration_rms": 0.35,
        },
    },
    "motor_overload": {
        "group": "old",
        "description": "电机过载表现为电流与温度升高、冷却流量下降",
        "means": {
            "motor_current": 2.45,
            "bearing_temperature": 1.15,
            "coolant_flow": -0.85,
        },
    },
    "cooling_degradation": {
        "group": "old",
        "description": "散热效率下降表现为冷却流量低与电源纹波升高",
        "means": {
            "coolant_flow": -2.35,
            "supply_voltage_ripple": 1.20,
            "bearing_temperature": 0.65,
        },
    },
    "firmware_control_latency": {
        "group": "new",
        "description": "固件控制周期异常造成延迟尖峰与重传增加",
        "means": {
            "control_latency_ms": 2.75,
            "packet_retry_rate": 2.10,
            "motor_current": 0.20,
        },
    },
    "firmware_packet_retry_storm": {
        "group": "new",
        "description": "固件通信退避参数异常造成重传风暴与延迟升高",
        "means": {
            "packet_retry_rate": 2.95,
            "control_latency_ms": 1.35,
            "supply_voltage_ripple": 0.35,
        },
    },
    "firmware_cooling_mismatch": {
        "group": "new",
        "description": "升级后风扇映射错误造成冷却流量不足与温度升高",
        "means": {
            "coolant_flow": -2.15,
            "control_latency_ms": 1.05,
            "bearing_temperature": 0.75,
        },
    },
}


@dataclass(frozen=True)
class DatasetBundle:
    x_old_all: np.ndarray
    y_old_all: np.ndarray
    x_old_train: np.ndarray
    y_old_train: np.ndarray
    x_old_eval: np.ndarray
    y_old_eval: np.ndarray
    x_new_all: np.ndarray
    y_new_all: np.ndarray
    x_new_train: np.ndarray
    y_new_train: np.ndarray
    x_new_eval: np.ndarray
    y_new_eval: np.ndarray
    old_train_indices: np.ndarray
    old_eval_indices: np.ndarray
    new_train_indices: np.ndarray
    new_eval_indices: np.ndarray
    old_counts: dict[str, int]
    old_train_counts: dict[str, int]
    old_eval_counts: dict[str, int]
    new_counts: dict[str, int]
    new_train_counts: dict[str, int]
    new_eval_counts: dict[str, int]
    feature_names: list[str]
    old_mode_names: list[str]
    new_mode_names: list[str]
    mode_definitions: dict[str, Any]
    fingerprint: str


def _mode_seed(seed: int, group: int, mode_index: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence([seed, group, mode_index]))


def _split_seed(seed: int, group: int, mode_index: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence([seed, group, 1000 + mode_index]))


def _generate_group(
    mode_names: list[str],
    samples_per_mode: int,
    seed: int,
    group: int,
    noise_scale: float,
) -> tuple[np.ndarray, np.ndarray, dict[str, int]]:
    features = len(FEATURE_NAMES)
    x_parts: list[np.ndarray] = []
    y_parts: list[np.ndarray] = []
    counts: dict[str, int] = {}
    for mode_index, mode_name in enumerate(mode_names):
        rng = _mode_seed(seed, group, mode_index)
        means = np.zeros(features, dtype=np.float64)
        for feature_name, value in MODE_DEFINITIONS[mode_name]["means"].items():
            means[FEATURE_NAMES.index(feature_name)] = float(value)
        noise = rng.normal(0.0, noise_scale, size=(samples_per_mode, features))
        outlier_mask = rng.random(samples_per_mode) < 0.04
        outlier_scale = np.where(outlier_mask, rng.uniform(1.4, 2.0, samples_per_mode), 1.0)
        noise *= outlier_scale[:, None]
        x_parts.append(means[None, :] + noise)
        y_parts.append(np.full(samples_per_mode, mode_index, dtype=np.int64))
        counts[mode_name] = samples_per_mode
    return np.vstack(x_parts), np.concatenate(y_parts), counts


def _stratified_indices(
    labels: np.ndarray,
    eval_fraction: float,
    seed: int,
    group: int,
) -> tuple[np.ndarray, np.ndarray]:
    train_parts: list[np.ndarray] = []
    eval_parts: list[np.ndarray] = []
    for class_index in range(int(labels.max()) + 1):
        class_indices = np.flatnonzero(labels == class_index)
        rng = _split_seed(seed, group, class_index)
        permutation = rng.permutation(class_indices)
        eval_size = int(round(len(class_indices) * eval_fraction))
        eval_size = min(max(eval_size, 1), len(class_indices) - 1)
        eval_parts.append(np.sort(permutation[:eval_size]))
        train_parts.append(np.sort(permutation[eval_size:]))
    train_indices = np.sort(np.concatenate(train_parts))
    eval_indices = np.sort(np.concatenate(eval_parts))
    return train_indices, eval_indices


def _counts_for_indices(labels: np.ndarray, mode_names: list[str], indices: np.ndarray) -> dict[str, int]:
    return {
        mode_name: int(np.sum(labels[indices] == mode_index))
        for mode_index, mode_name in enumerate(mode_names)
    }


def _fingerprint(
    seed: int,
    old_x: np.ndarray,
    old_y: np.ndarray,
    new_x: np.ndarray,
    new_y: np.ndarray,
    old_train: np.ndarray,
    old_eval: np.ndarray,
    new_train: np.ndarray,
    new_eval: np.ndarray,
) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps({"seed": seed, "features": FEATURE_NAMES}, sort_keys=True).encode("utf-8"))
    for array in (old_x, new_x):
        digest.update(np.round(array, 12).tobytes(order="C"))
    for array in (old_y, new_y, old_train, old_eval, new_train, new_eval):
        digest.update(np.asarray(array, dtype=np.int64).tobytes(order="C"))
    return digest.hexdigest()


def build_dataset(config: dict[str, Any]) -> DatasetBundle:
    data_config = config["dataset"]
    seed = int(data_config["seed"])
    old_samples = int(data_config["old_samples_per_mode"])
    new_samples = int(data_config["new_samples_per_mode"])
    noise_scale = float(data_config["noise_scale"])

    old_x, old_y, old_counts = _generate_group(
        OLD_MODES, old_samples, seed, group=1, noise_scale=noise_scale
    )
    new_x, new_y, new_counts = _generate_group(
        NEW_MODES, new_samples, seed, group=2, noise_scale=noise_scale
    )

    old_train_indices, old_eval_indices = _stratified_indices(
        old_y, float(data_config["old_eval_fraction"]), seed, group=11
    )
    new_train_indices, new_eval_indices = _stratified_indices(
        new_y, float(data_config["new_eval_fraction"]), seed, group=12
    )

    fingerprint = _fingerprint(
        seed,
        old_x,
        old_y,
        new_x,
        new_y,
        old_train_indices,
        old_eval_indices,
        new_train_indices,
        new_eval_indices,
    )

    return DatasetBundle(
        x_old_all=old_x,
        y_old_all=old_y,
        x_old_train=old_x[old_train_indices],
        y_old_train=old_y[old_train_indices],
        x_old_eval=old_x[old_eval_indices],
        y_old_eval=old_y[old_eval_indices],
        x_new_all=new_x,
        y_new_all=new_y,
        x_new_train=new_x[new_train_indices],
        y_new_train=new_y[new_train_indices],
        x_new_eval=new_x[new_eval_indices],
        y_new_eval=new_y[new_eval_indices],
        old_train_indices=old_train_indices,
        old_eval_indices=old_eval_indices,
        new_train_indices=new_train_indices,
        new_eval_indices=new_eval_indices,
        old_counts=old_counts,
        old_train_counts=_counts_for_indices(old_y, OLD_MODES, old_train_indices),
        old_eval_counts=_counts_for_indices(old_y, OLD_MODES, old_eval_indices),
        new_counts=new_counts,
        new_train_counts=_counts_for_indices(new_y, NEW_MODES, new_train_indices),
        new_eval_counts=_counts_for_indices(new_y, NEW_MODES, new_eval_indices),
        feature_names=list(FEATURE_NAMES),
        old_mode_names=list(OLD_MODES),
        new_mode_names=list(NEW_MODES),
        mode_definitions=MODE_DEFINITIONS,
        fingerprint=fingerprint,
    )


def export_logs_csv(dataset: DatasetBundle, output_dir: Path) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    old_split = np.empty(len(dataset.y_old_all), dtype=object)
    old_split[:] = "unused"
    old_split[dataset.old_train_indices] = "train"
    old_split[dataset.old_eval_indices] = "eval"
    new_split = np.empty(len(dataset.y_new_all), dtype=object)
    new_split[:] = "unused"
    new_split[dataset.new_train_indices] = "train"
    new_split[dataset.new_eval_indices] = "validation"

    for group_name, x, y, split, mode_names in (
        ("old_logs.csv", dataset.x_old_all, dataset.y_old_all, old_split, dataset.old_mode_names),
        ("new_logs.csv", dataset.x_new_all, dataset.y_new_all, new_split, dataset.new_mode_names),
    ):
        path = output_dir / group_name
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["log_id", "fault_mode", "split", *dataset.feature_names])
            for index, row in enumerate(x):
                writer.writerow(
                    [
                        f"{Path(group_name).stem}-{index:04d}",
                        mode_names[int(y[index])],
                        str(split[index]),
                        *[f"{value:.10f}" for value in row],
                    ]
                )
        paths[group_name] = str(path)
    return paths
