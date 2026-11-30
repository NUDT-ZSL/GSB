"""独立校验入口：参考语义核对，失败以整型位掩码退出。

退出码位定义：
  1  原型构建（含单样本类、MAD 回退）
  2  距离分类（含距离并列）
  4  温度校准（含全同类、得分退化、极小校准集）
  8  拒识阈值选择
 16  快照维度与指纹核对
"""

from __future__ import annotations

import os
import sys
import tempfile

import numpy as np

from . import features, model, reporting
from .snapshot import (
    SNAPSHOT_SCHEMA_VERSION,
    SnapshotError,
    build_snapshot,
    compute_labeled_fingerprint,
    load_snapshot,
    save_snapshot,
)

FAIL_PROTOTYPE = 1
FAIL_DISTANCE = 2
FAIL_TEMPERATURE = 4
FAIL_THRESHOLD = 8
FAIL_SNAPSHOT = 16


def _approx(actual, expected, tol: float = 1e-9) -> bool:
    return bool(np.allclose(np.asarray(actual, dtype=float), expected, atol=tol))


def verify_prototypes() -> list[str]:
    failures: list[str] = []
    # 标准嵌入样本（4 维，末维恒定用于检验 MAD=0 回退）
    labeled = np.asarray(
        [
            [0.0, 0.0, 0.0, 7.0],
            [2.0, 2.0, 2.0, 7.0],
            [5.0, 5.0, 5.0, 7.0],
            [8.0, 0.0, 0.0, 7.0],
            [8.0, 4.0, 0.0, 7.0],
            [8.0, 8.0, 0.0, 7.0],
        ]
    )
    labels = ["good", "good", "scratch", "stain", "stain", "stain"]
    classes = ["good", "scratch", "stain"]

    stats = model.compute_scale_stats(labeled)
    if not _approx(stats.median, [6.5, 3.0, 0.0, 7.0]):
        failures.append("逐维中位数与参考值不符")
    expected_mad = [1.5, 2.5, 1.0, 1.0]  # 后两维 MAD=0 -> 回退 1.0
    if not _approx(stats.mad, expected_mad):
        failures.append("MAD 或零离散回退与参考语义不符")

    scaled = model.apply_scale(labeled, stats)
    prototypes = model.build_prototypes(scaled, labels, classes)
    by_label = {item.label: item for item in prototypes}

    good = by_label["good"]
    if not _approx(good.vector, np.median(scaled[:2], axis=0)):
        failures.append("good 原型不是逐维中位数")
    if not _approx(good.dispersion, np.linalg.norm(scaled[0] - good.vector)):
        failures.append("good 离散度不是最远样本距离")

    scratch = by_label["scratch"]
    if not scratch.single_sample or scratch.sample_count != 1:
        failures.append("单样本类未被显式标注")
    if scratch.dispersion != 0.0:
        failures.append("单样本类离散度必须为 0")

    stain = by_label["stain"]
    stain_members = scaled[3:6]
    expected_dispersion = float(
        np.max(np.linalg.norm(stain_members - stain.vector, axis=1))
    )
    if not _approx(stain.dispersion, expected_dispersion):
        failures.append("多样本类离散度与最远样本距离不符")
    return failures


def verify_distance() -> list[str]:
    failures: list[str] = []
    proto_matrix = np.asarray([[0.0, 0.0], [2.0, 0.0]])
    proto_labels = ["alpha", "beta"]
    samples = np.asarray([[0.5, 0.0], [1.0, 0.0], [1.8, 0.0]])
    distances = model.distances_to_prototypes(samples, proto_matrix)

    if not _approx(distances[0], [0.5, 1.5]):
        failures.append("欧氏距离向量与参考值不符")
    predicted, indices = model.predict_classes(distances, proto_labels)
    if predicted != ["alpha", "alpha", "beta"]:
        failures.append("argmin 类别预测与参考语义不符")

    # 距离并列：[1,0] 到两个原型等距，必须确定性地取排序靠前者
    if indices[1] != 0 or not np.isclose(distances[1, 0], distances[1, 1]):
        failures.append("距离并列未按类别表顺序确定性打破")

    probs = model.softmax_from_distances(distances, temperature=1.0)
    if not np.allclose(probs.sum(axis=1), 1.0):
        failures.append("softmax 行和不为 1")
    # 人工标注置信度区间：明显更近的样本置信度应高于 0.7
    if not (0.7 < probs[0, 0] <= 1.0):
        failures.append("清晰样本置信度落在预期区间之外")
    # 并列样本置信度必须为 0.5，不得被静默放大
    if not np.isclose(probs[1, 0], 0.5) or not np.isclose(probs[1, 1], 0.5):
        failures.append("并列样本置信度未保持 0.5")
    return failures


def verify_temperature() -> list[str]:
    failures: list[str] = []
    distances = np.asarray(
        [
            [0.0, 8.0],
            [1.0, 7.0],
            [7.0, 1.0],
            [8.0, 0.0],
        ]
    )
    targets = np.asarray([0, 0, 1, 1])

    for reason, bad_dist, bad_target in (
        ("极小", distances[:1], targets[:1]),
        ("全同类", distances, np.zeros(4, dtype=np.int64)),
        ("退化", np.full((4, 2), 3.0), targets),
    ):
        try:
            model.fit_temperature(bad_dist, bad_target)
        except model.CalibrationError:
            pass
        else:
            failures.append(f"{reason}校准集未返回不可校准结论")

    temperature, info = model.fit_temperature(distances, targets)
    if not (model.TEMPERATURE_MIN <= temperature <= model.TEMPERATURE_MAX):
        failures.append("拟合温度超出有界正参数区间")
    fitted_nll = model.negative_log_likelihood(distances, targets, temperature)
    baseline_nll = model.negative_log_likelihood(distances, targets, 1.0)
    if fitted_nll > baseline_nll + 1e-8:
        failures.append("拟合温度的 NLL 未优于 T=1.0 基线")
    if info["search"] != "golden_section_log_space":
        failures.append("温度搜索方式不是有界一维搜索")

    # 回退语义：不可校准时使用 T=1.0 未校准置信度
    fallback_probs = model.softmax_from_distances(distances, 1.0)
    ece = model.expected_calibration_error(fallback_probs, targets)
    if not (0.0 <= ece <= 1.0):
        failures.append("ECE 超出 [0,1] 合法区间")

    # 人工标注区间：T=1、距离差 8 的样本置信度应 >= 0.999
    if fallback_probs[0, 0] < 0.999:
        failures.append("强可分样本置信度低于预期区间")
    return failures


def verify_threshold() -> list[str]:
    failures: list[str] = []
    # 两个清晰样本 + 一个边界样本（置信度 0.55 且预测错误）
    probs = np.asarray(
        [
            [0.95, 0.05],
            [0.10, 0.90],
            [0.55, 0.45],
        ]
    )
    targets = np.asarray([0, 1, 1])
    decision = model.select_rejection_threshold(
        probs,
        targets,
        good_label_index=0,
        cost_good=10.0,
        cost_miss=20.0,
        cost_reject=1.0,
    )
    # 边界样本漏检代价 20 > 拒识代价 1，最优阈值应将其拒识
    rejected = np.max(probs, axis=1) < decision.threshold
    if not bool(rejected[2]) or bool(rejected[0]) or bool(rejected[1]):
        failures.append("阈值拒识组合与代价最优解不符")
    expected_cost = (0.0 + 0.0 + 1.0) / 3.0
    if not np.isclose(decision.expected_cost, expected_cost):
        failures.append("期望代价计算与手算结果不符")
    if not np.isclose(decision.reject_rate, 1.0 / 3.0):
        failures.append("拒识率与参考值不符")

    costs = [item["expected_cost"] for item in decision.candidates]
    if decision.expected_cost > min(costs) + 1e-12:
        failures.append("选出阈值未达到候选中的最小期望代价")
    return failures


def verify_snapshot() -> list[str]:
    failures: list[str] = []
    rng = np.random.default_rng(42)
    embeddings = rng.integers(0, 1000, size=(5, features.EMBED_DIM)).astype(np.int64)
    paths = [f"img/{index}.pgm" for index in range(5)]
    labels = ["good", "good", "scratch", "stain", "stain"]
    fingerprint = compute_labeled_fingerprint(paths, labels, embeddings)

    stats = model.compute_scale_stats(embeddings.astype(float))
    scaled = model.apply_scale(embeddings.astype(float), stats)
    prototypes = model.build_prototypes(
        scaled, labels, ["good", "scratch", "stain"]
    )
    snapshot = build_snapshot(
        labeled_fingerprint=fingerprint,
        classes=["good", "scratch", "stain"],
        good_label="good",
        stats=stats,
        prototypes=prototypes,
        temperature=1.7,
        temperature_fallback=False,
        calibration_note="ok",
        threshold=0.6,
        cost_params={
            "good_label": "good",
            "cost_good": 10.0,
            "cost_miss": 20.0,
            "cost_reject": 1.0,
        },
    )
    if snapshot.schema_version != SNAPSHOT_SCHEMA_VERSION:
        failures.append("快照缺少正确版本号")

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "snapshot.json")
        save_snapshot(snapshot, path)
        loaded = load_snapshot(path, fingerprint)
        if loaded.labeled_fingerprint != fingerprint:
            failures.append("同指纹快照加载失败")
        if not _approx(loaded.scale_median, stats.median):
            failures.append("快照尺度统计量往返不一致")

        try:
            load_snapshot(path, "deadbeef" * 8)
        except SnapshotError:
            pass
        else:
            failures.append("指纹不一致时未拒绝加载")

        import json

        with open(path, "r", encoding="utf-8") as handle:
            tampered = json.load(handle)
        tampered["scale_mad"] = tampered["scale_mad"][:-1]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(tampered, handle)
        try:
            load_snapshot(path, fingerprint)
        except SnapshotError:
            pass
        else:
            failures.append("统计量维度被破坏时未拒绝加载")

    # 提取器确定性：同一 PGM 两次嵌入必须完全相同且为整数 16 维
    with tempfile.TemporaryDirectory() as tmp:
        image = os.path.join(tmp, "sample.pgm")
        header = b"P5\n8 8\n255\n"
        payload = bytes((i * 7) % 256 for i in range(64))
        with open(image, "wb") as handle:
            handle.write(header + payload)
        first = features.extract(image)
        second = features.extract(image)
        if first.dtype != np.int64 or first.shape != (features.EMBED_DIM,):
            failures.append("嵌入维度或整数类型不符合提取器契约")
        if not np.array_equal(first, second):
            failures.append("特征提取器不满足确定性")
    return failures


def main() -> int:
    checks = (
        ("原型构建/单样本类", verify_prototypes, FAIL_PROTOTYPE),
        ("距离分类/距离并列", verify_distance, FAIL_DISTANCE),
        ("温度校准/全同类", verify_temperature, FAIL_TEMPERATURE),
        ("拒识阈值", verify_threshold, FAIL_THRESHOLD),
        ("快照维度/指纹", verify_snapshot, FAIL_SNAPSHOT),
    )
    exit_code = 0
    print("qc_proto 语义校验")
    for title, runner, bit in checks:
        try:
            failures = runner()
        except Exception as exc:  # noqa: BLE001 - 校验入口需把异常转为失败位
            failures = [f"抛出异常: {type(exc).__name__}: {exc}"]
        if failures:
            exit_code |= bit
            print(f"[FAIL] {title}")
            for detail in failures:
                print(f"       - {detail}")
        else:
            print(f"[PASS] {title}")
    print(f"退出码: {exit_code}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
