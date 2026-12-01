"""确定性数据生成器：检测曲线、标准样曲线与实验条件记录的唯一来源。

* 固定种子 ``config.SEED``，使用 ``numpy.random.default_rng`` 的固定抽取顺序；
* 三类已知形态异常（不对称肩峰、基线漂移、峰宽展宽）按显式计划注入；
* 不写入任何墙上时间，序列化采用固定键序与定宽浮点格式，
  因此同一配置重复运行产出的文件逐字节一致。
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import config as C


def gaussian(t: np.ndarray, mu: float, sigma: float, amplitude: float) -> np.ndarray:
    return amplitude * np.exp(-((np.asarray(t, dtype=float) - mu) ** 2) / (2.0 * sigma ** 2))


def standard_true_curve(t: np.ndarray) -> np.ndarray:
    """标准样无噪声真值形态（已知峰位 12.0 min）。"""
    return C.STD_BASELINE + gaussian(t, C.STD_PEAK_T, C.STD_SIGMA, C.STD_AMPLITUDE)


@dataclass
class BatchSample:
    batch_id: str
    t: np.ndarray
    y_raw: np.ndarray
    y_clean: np.ndarray
    conditions: dict[str, Any]
    injection: dict[str, Any] | None = None
    natural_params: dict[str, float] = field(default_factory=dict)


@dataclass
class Dataset:
    seed: int
    t_sample: np.ndarray
    t_eval: np.ndarray
    standard_t: np.ndarray
    standard_raw: np.ndarray
    standard_clean: np.ndarray
    batches: list[BatchSample]
    truth_records: list[dict[str, Any]]
    generation_config: dict[str, Any]


def _day_offset(batch_index: int) -> str:
    base = np.datetime64("2026-11-01")
    return str(base + np.timedelta64(batch_index, "D"))


def _edge_median_time(window: tuple[float, float]) -> float:
    return 0.5 * (window[0] + window[1])


def generate_dataset(seed: int = C.SEED) -> Dataset:
    """按固定种子与固定批号顺序生成完整数据集。"""
    t = C.sample_time_grid()
    rng = np.random.default_rng(seed)

    # 标准样实测曲线（同一采样网格 + 固定种子噪声）
    standard_clean = standard_true_curve(t)
    standard_raw = standard_clean + rng.normal(0.0, C.STD_NOISE_SIGMA, size=t.shape)

    batches: list[BatchSample] = []
    truth_records: list[dict[str, Any]] = []

    edge_left_t = _edge_median_time((C.T_MIN, C.BASELINE_EDGE_LEFT_MAX_T))
    edge_right_t = _edge_median_time((C.BASELINE_EDGE_RIGHT_MIN_T, C.T_MAX))
    ramp_slope_unit = 1.0 / (C.T_MAX - C.T_MIN)

    for index, batch_id in enumerate(C.BATCH_IDS):
        # 固定顺序抽取自然工艺波动参数
        tp_natural = C.STD_PEAK_T + float(rng.uniform(-C.NATURAL_PEAK_SHIFT, C.NATURAL_PEAK_SHIFT))
        width_factor_natural = float(rng.uniform(*C.NATURAL_WIDTH_FACTOR))
        amplitude_factor_natural = float(rng.uniform(*C.NATURAL_AMPLITUDE_FACTOR))
        baseline_jitter = float(rng.uniform(-C.NATURAL_BASELINE_JITTER, C.NATURAL_BASELINE_JITTER))
        endpoint_acidity = float(76.5 + rng.normal(0.0, 1.0))
        noise = rng.normal(0.0, C.BATCH_NOISE_SIGMA, size=t.shape)

        peak_t = tp_natural
        sigma = C.STD_SIGMA * width_factor_natural
        amplitude = C.STD_AMPLITUDE * amplitude_factor_natural
        baseline_level = C.STD_BASELINE + baseline_jitter

        mild = C.MILD_VARIATION_PLAN.get(batch_id)
        if mild is not None:
            if mild["kind"] == "width_factor":
                sigma = C.STD_SIGMA * float(mild["value"])
            elif mild["kind"] == "peak_shift_min":
                peak_t = tp_natural + float(mild["value"])
            elif mild["kind"] == "baseline_offset_ru":
                baseline_level += float(mild["value"])

        y_clean = baseline_level + gaussian(t, peak_t, sigma, amplitude)
        injection_plan = C.INJECTION_PLAN.get(batch_id)
        injection_record: dict[str, Any] | None = None

        if injection_plan is not None:
            itype = injection_plan["type"]
            injection_record = {
                "batch_id": batch_id,
                "injection_type": itype,
                "plan": dict(injection_plan),
                "realized_main_peak_t_min": round(peak_t, 6),
            }
            if itype == C.CATEGORY_SHOULDER:
                delta = float(injection_plan["delta_min"])
                sh_sigma = float(injection_plan["sigma_min"])
                sh_amp = float(injection_plan["amplitude_ru"])
                shoulder_t = peak_t + delta
                y_clean = y_clean + gaussian(t, shoulder_t, sh_sigma, sh_amp)
                injection_record.update(
                    {
                        "realized_shoulder_t_min": round(shoulder_t, 6),
                        "shoulder_sigma_min": sh_sigma,
                        "shoulder_amplitude_ru": sh_amp,
                    }
                )
            elif itype == C.CATEGORY_DRIFT:
                d_left = float(injection_plan["d_left_ru"])
                d_right = float(injection_plan["d_right_ru"])
                drift = d_left + (d_right - d_left) * t * ramp_slope_unit
                y_clean = y_clean + drift
                expected_left = d_left + (d_right - d_left) * edge_left_t * ramp_slope_unit
                expected_right = d_left + (d_right - d_left) * edge_right_t * ramp_slope_unit
                injection_record.update(
                    {
                        "d_left_ru": d_left,
                        "d_right_ru": d_right,
                        "expected_base_dev_left_ru": round(expected_left, 6),
                        "expected_base_dev_right_ru": round(expected_right, 6),
                        "drift_slope_ru_per_min": round((d_right - d_left) * ramp_slope_unit, 6),
                    }
                )
            elif itype == C.CATEGORY_WIDEN:
                wf = float(injection_plan["width_factor"])
                sigma = C.STD_SIGMA * wf
                y_clean = baseline_level + gaussian(t, peak_t, sigma, amplitude)
                injection_record.update(
                    {
                        "width_factor": wf,
                        "realized_sigma_min": round(sigma, 6),
                        "expected_fwhm_min": round(2.0 * np.sqrt(2.0 * np.log(2.0)) * sigma, 6),
                    }
                )
            truth_records.append(injection_record)

        y_raw = y_clean + noise
        peak_single_point = float(np.max(y_raw))
        acidity_pass = C.ACIDITY_SPEC_DEGT[0] <= endpoint_acidity <= C.ACIDITY_SPEC_DEGT[1]
        single_point_pass = C.PEAK_SINGLE_POINT_SPEC[0] <= peak_single_point <= C.PEAK_SINGLE_POINT_SPEC[1]

        conditions = {
            "batch_id": batch_id,
            "production_date": _day_offset(index),
            "production_line": f"L{(index % 3) + 1}",
            "fermentation_temp_c": round(42.0 + 0.1 * (index % 5), 2),
            "sampling_time_min": [float(v) for v in t],
            "sampling_interval_min": C.SAMPLE_DT,
            "time_unit": C.TIME_UNIT,
            "response_unit": C.RESPONSE_UNIT,
            "instrument_id": "RHEO-LAB-07",
            "operator": ["检验员-王敏", "检验员-李强", "检验员-陈静"][index % 3],
            "sample_type": "发酵乳（批号留样）",
            "endpoint_acidity_degt": round(endpoint_acidity, 3),
            "acidity_spec_degt": list(C.ACIDITY_SPEC_DEGT),
            "peak_single_point_ru": round(peak_single_point, 6),
            "peak_single_point_spec_ru": list(C.PEAK_SINGLE_POINT_SPEC),
            "legacy_acidity_pass": bool(acidity_pass),
            "legacy_single_point_pass": bool(single_point_pass),
        }

        batches.append(
            BatchSample(
                batch_id=batch_id,
                t=t.copy(),
                y_raw=y_raw,
                y_clean=y_clean,
                conditions=conditions,
                injection=injection_record,
                natural_params={
                    "peak_t_natural_min": round(tp_natural, 6),
                    "width_factor_natural": round(width_factor_natural, 6),
                    "amplitude_factor_natural": round(amplitude_factor_natural, 6),
                    "baseline_jitter_ru": round(baseline_jitter, 6),
                    "realized_peak_t_min": round(peak_t, 6),
                    "realized_sigma_min": round(sigma, 6),
                    "realized_amplitude_ru": round(amplitude, 6),
                    "realized_baseline_ru": round(baseline_level, 6),
                },
            )
        )

    generation_config = {
        "generator_version": C.GENERATOR_VERSION,
        "seed": seed,
        "rng": "numpy.random.default_rng",
        "time_unit": C.TIME_UNIT,
        "response_unit": C.RESPONSE_UNIT,
        "time_grid": {"start_min": C.T_MIN, "stop_min": C.T_MAX, "sample_dt_min": C.SAMPLE_DT, "n": C.N_SAMPLE},
        "standard_template": {
            "peak_t_min": C.STD_PEAK_T,
            "amplitude_ru": C.STD_AMPLITUDE,
            "sigma_min": C.STD_SIGMA,
            "baseline_ru": C.STD_BASELINE,
            "noise_sigma_ru": C.STD_NOISE_SIGMA,
            "theoretical_fwhm_min": round(float(2.0 * np.sqrt(2.0 * np.log(2.0)) * C.STD_SIGMA), 6),
        },
        "batch_noise_sigma_ru": C.BATCH_NOISE_SIGMA,
        "natural_variation": {
            "peak_shift_min": C.NATURAL_PEAK_SHIFT,
            "width_factor_range": list(C.NATURAL_WIDTH_FACTOR),
            "amplitude_factor_range": list(C.NATURAL_AMPLITUDE_FACTOR),
            "baseline_jitter_ru": C.NATURAL_BASELINE_JITTER,
        },
        "injection_plan": C.INJECTION_PLAN,
        "mild_variation_plan": C.MILD_VARIATION_PLAN,
        "batch_ids": C.BATCH_IDS,
    }

    return Dataset(
        seed=seed,
        t_sample=t,
        t_eval=C.eval_time_grid(),
        standard_t=t,
        standard_raw=standard_raw,
        standard_clean=standard_clean,
        batches=batches,
        truth_records=truth_records,
        generation_config=generation_config,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_batch_curves_csv(path: Path, dataset: Dataset) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["batch_id", "time_min", "response_ru"])
        for batch in dataset.batches:
            for ti, yi in zip(batch.t, batch.y_raw):
                writer.writerow([batch.batch_id, f"{float(ti):.10f}", f"{float(yi):.10f}"])


def _write_standard_curves_csv(path: Path, dataset: Dataset) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["curve_id", "time_min", "response_ru"])
        for ti, yi in zip(dataset.standard_t, dataset.standard_raw):
            writer.writerow([C.STD_CURVE_ID, f"{float(ti):.10f}", f"{float(yi):.10f}"])


def write_dataset_files(dataset: Dataset, samples_dir: Path = C.SAMPLES_DIR) -> dict[str, str]:
    """把数据集写成样本目录文件，返回数据文件 sha256 清单。"""
    samples_dir = Path(samples_dir)
    truth_dir = samples_dir / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)

    batch_csv = samples_dir / "batch_curves.csv"
    std_csv = samples_dir / "standard_curves.csv"
    conditions_path = samples_dir / "conditions.json"
    manifest_path = samples_dir / "dataset_manifest.json"
    truth_path = truth_dir / "injection_truth.json"
    config_path = truth_dir / "generation_config.json"

    _write_batch_curves_csv(batch_csv, dataset)
    _write_standard_curves_csv(std_csv, dataset)

    conditions = {
        "schema": "dairy-batch-conditions/v1",
        "seed": dataset.seed,
        "time_unit": C.TIME_UNIT,
        "response_unit": C.RESPONSE_UNIT,
        "batch_count": len(dataset.batches),
        "batches": [b.conditions for b in dataset.batches],
    }
    conditions_path.write_text(
        json.dumps(conditions, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    truth_payload = {
        "schema": "dairy-injection-truth/v1",
        "seed": dataset.seed,
        "note": "仅供验收脚本核对检出与归因，分析流水线不读取本文件。",
        "injected_count": len(dataset.truth_records),
        "records": dataset.truth_records,
    }
    truth_path.write_text(
        json.dumps(truth_payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    config_path.write_text(
        json.dumps(dataset.generation_config, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    hashes = {
        batch_csv.name: _sha256_file(batch_csv),
        std_csv.name: _sha256_file(std_csv),
        conditions_path.name: _sha256_file(conditions_path),
        f"truth/{truth_path.name}": _sha256_file(truth_path),
        f"truth/{config_path.name}": _sha256_file(config_path),
    }
    manifest = {
        "schema": "dairy-dataset-manifest/v1",
        "generator_version": C.GENERATOR_VERSION,
        "seed": dataset.seed,
        "sample_dir": "samples",
        "sample_dir_note": "逻辑样本目录名；文件内容不依赖运行时绝对路径或临时目录名",
        "files": hashes,
        "batch_count": len(dataset.batches),
        "standard_curve_id": C.STD_CURVE_ID,
        "basis_hint": {"type": C.BASIS_TYPE, "degree": C.BSPLINE_DEGREE, "knot_step_min": C.KNOT_STEP_MIN},
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return hashes


def generate_and_write(samples_dir: Path = C.SAMPLES_DIR, seed: int = C.SEED) -> Dataset:
    dataset = generate_dataset(seed)
    write_dataset_files(dataset, samples_dir)
    return dataset
