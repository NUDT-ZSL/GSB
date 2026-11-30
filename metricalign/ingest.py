"""指标清单解析与显式归一化规则（业务要求 1）。

归一化规则：
1. 重复实验标识：直接返回 ERR_DUPLICATE_EXPERIMENT_ID，不做静默覆盖。
2. 空指标序列：返回 ERR_EMPTY_METRICS。
3. 非法时间戳（非有限数、时间随步号倒退）：返回 ERR_BAD_TIMESTAMP。
4. 乱序步号：按步号升序重排，并记录发生重排的原始下标数量。
5. 重复步号：保留最后一条记录（last-write-wins），缺失通道在合并时补齐。
6. 缺失通道：统一以 null 占位并登记 missing_channels。
"""

import json
import os

import numpy as np

from .errors import (
    BadTimestampError,
    DuplicateExperimentError,
    EmptyMetricsError,
    ManifestError,
)
from .models import NormalizedExperiment, Record, is_finite_number, stable_hash

DEFAULT_CHANNELS = ("loss", "accuracy")


def load_manifest(path):
    if not os.path.exists(path):
        raise ManifestError("指标清单文件不存在", {"path": path})
    try:
        with open(path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ManifestError("指标清单不是合法 JSON", {"reason": str(exc)}) from exc
    if not isinstance(manifest, dict) or not isinstance(
        manifest.get("experiments"), list
    ):
        raise ManifestError("清单顶层必须是包含 experiments 列表的对象")
    if not manifest["experiments"]:
        raise ManifestError("experiments 列表为空")
    return manifest


def _validate_timestamp(value, experiment_id, step):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadTimestampError(
            "时间戳必须是数值类型",
            {"experiment_id": experiment_id, "step": step, "value": value},
        )
    if not np.isfinite(float(value)):
        raise BadTimestampError(
            "时间戳不是有限数值",
            {"experiment_id": experiment_id, "step": step, "value": value},
        )
    return float(value)


def _normalize_experiment(raw, channels):
    experiment_id = raw.get("experiment_id")
    if not isinstance(experiment_id, str) or not experiment_id:
        raise ManifestError("实验缺少合法的 experiment_id", {"raw": raw})
    data_version = raw.get("data_version")
    if not isinstance(data_version, str) or not data_version:
        raise ManifestError(
            "实验缺少合法的 data_version", {"experiment_id": experiment_id}
        )
    hyperparams = raw.get("hyperparams", {})
    if not isinstance(hyperparams, dict):
        raise ManifestError(
            "hyperparams 必须是对象", {"experiment_id": experiment_id}
        )
    raw_records = raw.get("records")
    if not isinstance(raw_records, list) or not raw_records:
        raise EmptyMetricsError(
            "实验指标序列为空", {"experiment_id": experiment_id}
        )

    parsed = []
    for raw_record in raw_records:
        if not isinstance(raw_record, dict):
            raise ManifestError(
                "指标记录必须是对象", {"experiment_id": experiment_id}
            )
        step = raw_record.get("step")
        if isinstance(step, bool) or not isinstance(step, int):
            raise ManifestError(
                "步号 step 必须是整数",
                {"experiment_id": experiment_id, "step": step},
            )
        time_value = _validate_timestamp(
            raw_record.get("time"), experiment_id, step
        )
        raw_values = raw_record.get("values", {})
        if not isinstance(raw_values, dict):
            raise ManifestError(
                "通道 values 必须是对象",
                {"experiment_id": experiment_id, "step": step},
            )
        values = {}
        for channel in channels:
            value = raw_values.get(channel)
            if value is None:
                values[channel] = None
            elif is_finite_number(value):
                values[channel] = float(value)
            else:
                raise ManifestError(
                    "通道值必须是有限数值或 null",
                    {
                        "experiment_id": experiment_id,
                        "step": step,
                        "channel": channel,
                        "value": value,
                    },
                )
        parsed.append(
            Record(
                step=step,
                time=time_value,
                values=values,
                eval_observed=bool(raw_record.get("eval_observed", False)),
            )
        )

    expected = raw.get("eval_expected", [])
    if not isinstance(expected, list):
        raise ManifestError(
            "eval_expected 必须是列表", {"experiment_id": experiment_id}
        )
    eval_expected = sorted(
        _validate_timestamp(value, experiment_id, None) for value in expected
    )

    ordered_index = sorted(range(len(parsed)), key=lambda idx: parsed[idx].step)
    reordered = sum(
        1 for new_idx, old_idx in enumerate(ordered_index) if new_idx != old_idx
    )
    ordered = [parsed[idx] for idx in ordered_index]

    merged = []
    duplicate_steps = []
    for record in ordered:
        if merged and merged[-1].step == record.step:
            duplicate_steps.append(record.step)
            previous = merged[-1]
            merged_values = dict(previous.values)
            for channel, value in record.values.items():
                if value is not None:
                    merged_values[channel] = value
            merged[-1] = Record(
                step=record.step,
                time=record.time,
                values=merged_values,
                eval_observed=previous.eval_observed or record.eval_observed,
            )
        else:
            merged.append(record)

    corrected_times = []
    monotonic_times = []
    running_max = None
    for record in merged:
        if running_max is not None and record.time < running_max:
            corrected_times.append(
                {"step": record.step, "from": record.time, "to": running_max}
            )
            monotonic_times.append(running_max)
        else:
            monotonic_times.append(record.time)
            running_max = record.time

    for record, time_value in zip(merged, monotonic_times):
        record.time = time_value

    missing = sorted(
        {
            channel
            for record in merged
            for channel in channels
            if record.values.get(channel) is None
        }
    )
    eval_observed = sorted(
        record.time for record in merged if record.eval_observed
    )

    normalized = NormalizedExperiment(
        experiment_id=experiment_id,
        data_version=data_version,
        hyperparams=hyperparams,
        records=merged,
        channels=list(channels),
        eval_expected=eval_expected,
        eval_observed=eval_observed,
        missing_channels=missing,
        reordered_steps=reordered,
        duplicate_steps=sorted(set(duplicate_steps)),
        time_corrections=corrected_times,
    )
    normalized.content_hash = stable_hash(
        {
            "data_version": data_version,
            "hyperparams": hyperparams,
            "records": [r.__dict__ for r in merged],
            "eval_expected": eval_expected,
            "channels": list(channels),
        }
    )
    return normalized


def parse_manifest(manifest, channels=None):
    channels = tuple(channels or DEFAULT_CHANNELS)
    seen = set()
    experiments = []
    for raw in manifest["experiments"]:
        candidate_id = raw.get("experiment_id") if isinstance(raw, dict) else None
        if candidate_id in seen:
            raise DuplicateExperimentError(
                "清单中出现重复实验标识",
                {"experiment_id": candidate_id},
            )
        if candidate_id is not None:
            seen.add(candidate_id)
        experiments.append(_normalize_experiment(raw, channels))
    return experiments

