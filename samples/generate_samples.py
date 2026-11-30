#!/usr/bin/env python3
"""固定种子生成电子合同印章识别训练实验的合成指标流。

生成内容：
- samples/metric_manifest.sample.json：合法多实验清单；
- samples/invalid_manifest.sample.json：含重复 ID、非法时间戳、空序列的错误清单。

覆盖：10 步/点与按分钟采样两种步频、两个数据版本、超参数复用、
指标回退注入、训练不稳定注入、评估缺失、重复步号、乱序步号与缺失通道。
"""

import json
import os

import numpy as np

SEED = 20261201
EVAL_STEPS = (20, 40, 60, 80, 100)


def _base_curve(rng, count, start_loss, noise):
    steps = np.arange(count)
    loss = start_loss * np.exp(-0.025 * steps) + 0.08
    loss = loss + rng.normal(0.0, noise, size=count)
    accuracy = 1.0 - 0.75 * np.exp(-0.022 * steps)
    accuracy = accuracy + rng.normal(0.0, noise * 0.4, size=count)
    return np.clip(loss, 0.01, None), np.clip(accuracy, 0.0, 0.999)


def _record(step, time_value, loss, accuracy, eval_observed=False):
    return {
        "step": int(step),
        "time": float(round(time_value, 6)),
        "values": {
            "loss": float(round(float(loss), 6)),
            "accuracy": float(round(float(accuracy), 6)),
        },
        "eval_observed": bool(eval_observed and step in EVAL_STEPS),
    }


def _mark_eval_times(records, expected_times, tolerance=1.2):
    """按逻辑时间容差标记 observed 评估，适配非整步频/分钟采样。"""
    for record in records:
        record["eval_observed"] = any(
            abs(record["time"] - expected) <= tolerance
            for expected in expected_times
        )
    return records


def _experiment_alpha(rng):
    count = 101
    loss, accuracy = _base_curve(rng, count, 1.20, 0.002)
    records = []
    for index in range(count):
        step = index * 10
        time_value = float(step)
        is_eval = index * 10 in EVAL_STEPS
        records.append(_record(step, time_value, loss[index], accuracy[index], is_eval))
    return {
        "experiment_id": "exp_alpha",
        "data_version": "contract_seal_v1",
        "hyperparams": {"lr": 0.01, "batch_size": 32, "augment": "standard"},
        "records": records,
        "eval_expected": [float(step) for step in EVAL_STEPS],
    }


def _experiment_beta(rng):
    count = 101
    loss, accuracy = _base_curve(rng, count, 1.15, 0.0025)
    for index in range(35, 43):
        loss[index] += 0.22 * (1.0 - abs(index - 39) / 5.0)
        accuracy[index] -= 0.08 * (1.0 - abs(index - 39) / 5.0)
    records = []
    for index in range(count):
        step = index * 10
        time_value = step * 1.5
        records.append(_record(step, time_value, loss[index], accuracy[index]))
    expected = [float(step * 1.5) for step in EVAL_STEPS]
    expected_steps = set(EVAL_STEPS)
    for record in records:
        record["eval_observed"] = record["step"] in expected_steps
    return {
        "experiment_id": "exp_beta",
        "data_version": "contract_seal_v1",
        "hyperparams": {"lr": 0.03, "batch_size": 64, "augment": "standard"},
        "records": records,
        "eval_expected": expected,
    }


def _experiment_gamma(rng):
    count = 91
    loss, accuracy = _base_curve(rng, count, 1.05, 0.002)
    for index in range(55, 63):
        oscillation = 0.10 if (index % 2 == 0) else -0.09
        loss[index] += oscillation
        accuracy[index] -= oscillation * 0.5
    records = []
    for index in range(count):
        step = (index + 1) * 10
        time_value = float(step)
        record = _record(step, time_value, loss[index], accuracy[index])
        if step == 470:
            record["values"]["accuracy"] = None
        records.append(record)
    expected = [
        float(step) for step in EVAL_STEPS if step != 60
    ]
    _mark_eval_times(records, expected, tolerance=1.0)
    duplicate = dict(records[12])
    duplicate["values"] = dict(duplicate["values"])
    duplicate["values"]["loss"] = round(
        duplicate["values"]["loss"] + 0.001, 6
    )
    records.insert(14, duplicate)
    records[3], records[4] = dict(records[4]), dict(records[3])
    return {
        "experiment_id": "exp_gamma",
        "data_version": "contract_seal_v2",
        "hyperparams": {"lr": 0.01, "batch_size": 32, "augment": "standard"},
        "records": records,
        "eval_expected": expected,
    }


def _experiment_delta(rng):
    count = 81
    loss, accuracy = _base_curve(rng, count, 1.10, 0.0025)
    for index in range(60, 68):
        loss[index] += 0.18 * (1.0 - abs(index - 64) / 5.0)
        accuracy[index] -= 0.07 * (1.0 - abs(index - 64) / 5.0)
    records = []
    for index in range(count):
        step = index * 12
        time_value = float(step)
        records.append(_record(step, time_value, loss[index], accuracy[index]))
    expected = [24.0, 48.0, 72.0, 96.0, 108.0]
    _mark_eval_times(records, expected, tolerance=1.2)
    return {
        "experiment_id": "exp_delta",
        "data_version": "contract_seal_v2",
        "hyperparams": {"lr": 0.03, "batch_size": 64, "augment": "standard"},
        "records": records,
        "eval_expected": expected,
    }


def _experiment_epsilon(rng):
    count = 61
    loss, accuracy = _base_curve(rng, count, 1.30, 0.003)
    records = []
    for index in range(count):
        step = index * 20
        time_value = float(step)
        records.append(_record(step, time_value, loss[index], accuracy[index]))
    expected = [float(step) for step in EVAL_STEPS]
    observed_expected = [
        value
        for value in expected
        if value not in (40.0, 80.0)
    ]
    _mark_eval_times(records, observed_expected, tolerance=1.5)
    return {
        "experiment_id": "exp_epsilon",
        "data_version": "contract_seal_v2",
        "hyperparams": {"lr": 0.05, "batch_size": 128, "augment": "heavy"},
        "records": records,
        "eval_expected": expected,
    }


def build_manifest():
    rng = np.random.default_rng(SEED)
    experiments = [
        _experiment_alpha(rng),
        _experiment_beta(rng),
        _experiment_gamma(rng),
        _experiment_delta(rng),
        _experiment_epsilon(rng),
    ]
    return {
        "schema_version": "1.0",
        "seed": SEED,
        "channels": ["loss", "accuracy"],
        "experiments": experiments,
    }


def build_invalid_manifest():
    valid = build_manifest()
    duplicate_id = json.loads(json.dumps(valid["experiments"][0]))
    bad_timestamp = json.loads(json.dumps(valid["experiments"][1]))
    bad_timestamp["experiment_id"] = "exp_bad_time"
    bad_timestamp["records"][5]["time"] = "not-a-number"
    empty_metrics = {
        "experiment_id": "exp_empty",
        "data_version": "contract_seal_v1",
        "hyperparams": {"lr": 0.01},
        "records": [],
        "eval_expected": [],
    }
    return {
        "schema_version": "1.0",
        "seed": SEED,
        "channels": ["loss", "accuracy"],
        "experiments": [
            valid["experiments"][0],
            duplicate_id,
            bad_timestamp,
            empty_metrics,
        ],
    }


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    manifest = build_manifest()
    valid_path = os.path.join(here, "metric_manifest.sample.json")
    with open(valid_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
    invalid_path = os.path.join(here, "invalid_manifest.sample.json")
    with open(invalid_path, "w", encoding="utf-8") as handle:
        json.dump(build_invalid_manifest(), handle, ensure_ascii=False, indent=2)
    print(f"wrote {valid_path}")
    print(f"wrote {invalid_path}")


if __name__ == "__main__":
    main()

