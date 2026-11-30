"""原型构建、尺度归一化、距离分类、温度校准与拒识阈值选择。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MAD_FALLBACK_SCALE = 1.0
TEMPERATURE_MIN = 1e-3
TEMPERATURE_MAX = 1e3
GOLDEN_ITERATIONS = 80
ECE_BINS = 10


class CalibrationError(Exception):
    """不可校准（校准集极小、全同类、得分退化等）。"""


@dataclass
class ScaleStats:
    median: np.ndarray
    mad: np.ndarray


@dataclass
class Prototype:
    label: str
    vector: np.ndarray
    dispersion: float
    sample_count: int

    @property
    def single_sample(self) -> bool:
        return self.sample_count == 1


def compute_scale_stats(labeled: np.ndarray) -> ScaleStats:
    """逐维中位数与中位数绝对偏差（MAD），统计量只来自标注集。

    某维 MAD 为 0（量纲退化）时回退为 1.0，避免除零并保持该维原始差幅。
    """
    if labeled.ndim != 2 or labeled.shape[0] == 0:
        raise ValueError("标注集为空，无法计算尺度统计量")
    median = np.median(labeled, axis=0)
    mad = np.median(np.abs(labeled - median), axis=0)
    safe_mad = np.where(mad > 0.0, mad, MAD_FALLBACK_SCALE)
    return ScaleStats(median=median, mad=safe_mad)


def apply_scale(embeddings: np.ndarray, stats: ScaleStats) -> np.ndarray:
    return (embeddings - stats.median) / stats.mad


def build_prototypes(
    scaled: np.ndarray, labels: list[str], classes: list[str]
) -> list[Prototype]:
    """逐维中位数原型 + 类内最远样本距离（欧氏）作为离散度。

    单样本类离散度记 0.0 并显式标注；离散度仅作为报告量，
    不参与任何距离/得分计算，因此不会因零离散度静默放大预测。
    """
    prototypes: list[Prototype] = []
    for label in classes:
        members = scaled[np.asarray(labels) == label]
        if members.shape[0] == 0:
            continue
        vector = np.median(members, axis=0)
        if members.shape[0] == 1:
            dispersion = 0.0
        else:
            dispersion = float(
                np.max(np.linalg.norm(members - vector, axis=1))
            )
        prototypes.append(
            Prototype(
                label=label,
                vector=vector,
                dispersion=dispersion,
                sample_count=int(members.shape[0]),
            )
        )
    if not prototypes:
        raise ValueError("没有任何类别拥有有效标注样本，无法构建原型")
    return prototypes


def prototype_matrix(prototypes: list[Prototype]) -> tuple[np.ndarray, list[str]]:
    matrix = np.vstack([item.vector for item in prototypes])
    labels = [item.label for item in prototypes]
    return matrix, labels


def distances_to_prototypes(
    scaled: np.ndarray, proto_matrix: np.ndarray
) -> np.ndarray:
    """返回每个样本到全部原型的欧氏距离，shape=(n, k)。"""
    diff = scaled[:, None, :] - proto_matrix[None, :, :]
    return np.linalg.norm(diff, axis=2)


def predict_classes(
    distances: np.ndarray, proto_labels: list[str]
) -> tuple[list[str], np.ndarray]:
    """argmin 预测；距离并列时取类别表中排序靠前者，保证确定性。"""
    indices = np.argmin(distances, axis=1)
    return [proto_labels[index] for index in indices], indices


def softmax_from_distances(
    distances: np.ndarray, temperature: float
) -> np.ndarray:
    """距离越近得分越高：logits = -d / T，再做行级 softmax。"""
    if temperature <= 0.0:
        raise ValueError("温度必须为正数")
    logits = -distances / temperature
    logits -= np.max(logits, axis=1, keepdims=True)
    exp = np.exp(logits)
    return exp / np.sum(exp, axis=1, keepdims=True)


def negative_log_likelihood(
    distances: np.ndarray, target_indices: np.ndarray, temperature: float
) -> float:
    if distances.shape[0] == 0:
        raise CalibrationError("校准集为空，无法计算 NLL")
    probs = softmax_from_distances(distances, temperature)
    picked = probs[np.arange(len(target_indices)), target_indices]
    return float(-np.mean(np.log(np.clip(picked, 1e-300, 1.0))))


def fit_temperature(
    cal_distances: np.ndarray, cal_targets: np.ndarray
) -> tuple[float, dict]:
    """在正参数区间内用有界一维搜索（对数域黄金分割）最小化 NLL。

    不可校准情形抛出 CalibrationError，由调用方回退 T=1.0 的未校准置信度。
    """
    n = cal_distances.shape[0]
    if n < 2:
        raise CalibrationError("校准集样本不足 2 条，无法拟合温度")
    if np.unique(cal_targets).size < 2:
        raise CalibrationError("校准集标签全同类，温度不可辨识")
    # 得分退化：所有样本到全部原型的距离完全相同，softmax 与温度无关
    if np.allclose(cal_distances, cal_distances[0, 0]):
        raise CalibrationError("校准集得分退化（距离矩阵为常数），温度不可辨识")
    if not np.isfinite(cal_distances).all():
        raise CalibrationError("校准集距离含非有限值，无法拟合温度")

    def loss(log_temp: float) -> float:
        return negative_log_likelihood(
            cal_distances, cal_targets, float(np.exp(log_temp))
        )

    low, high = np.log(TEMPERATURE_MIN), np.log(TEMPERATURE_MAX)
    phi = (np.sqrt(5.0) - 1.0) / 2.0
    x1 = high - phi * (high - low)
    x2 = low + phi * (high - low)
    f1, f2 = loss(x1), loss(x2)
    for _ in range(GOLDEN_ITERATIONS):
        if f1 > f2:
            low = x1
            x1, f1 = x2, f2
            x2 = low + phi * (high - low)
            f2 = loss(x2)
        else:
            high = x2
            x2, f2 = x1, f1
            x1 = high - phi * (high - low)
            f1 = loss(x1)
    log_t = (low + high) / 2.0
    temperature = float(np.clip(np.exp(log_t), TEMPERATURE_MIN, TEMPERATURE_MAX))
    info = {
        "search": "golden_section_log_space",
        "bounds": [TEMPERATURE_MIN, TEMPERATURE_MAX],
        "iterations": GOLDEN_ITERATIONS,
    }
    return temperature, info


def expected_calibration_error(
    probs: np.ndarray, target_indices: np.ndarray, bins: int = ECE_BINS
) -> float:
    """标准 ECE：按最大置信度分箱，加权 |置信度均值 - 准确率|。"""
    if len(target_indices) == 0:
        raise CalibrationError("校准集为空，无法计算 ECE")
    confidence = np.max(probs, axis=1)
    predictions = np.argmax(probs, axis=1)
    correct = (predictions == target_indices).astype(np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    total = len(confidence)
    ece = 0.0
    for index in range(bins):
        lo, hi = edges[index], edges[index + 1]
        if index == bins - 1:
            mask = (confidence >= lo) & (confidence <= hi)
        else:
            mask = (confidence >= lo) & (confidence < hi)
        count = int(np.count_nonzero(mask))
        if count == 0:
            continue
        ece += (count / total) * abs(
            float(confidence[mask].mean()) - float(correct[mask].mean())
        )
    return float(ece)


@dataclass
class RejectionDecision:
    threshold: float
    reject_rate: float
    expected_cost: float
    candidates: list[dict]


def select_rejection_threshold(
    probs: np.ndarray,
    target_indices: np.ndarray,
    good_label_index: int | None,
    *,
    cost_good: float,
    cost_miss: float,
    cost_reject: float,
) -> RejectionDecision:
    """在校准集上选择使期望代价最小的拒识阈值。

    代价语义（仅使用题目给定的两类误判代价与拒识代价）：
      预测正确         -> 0
      拒识             -> cost_reject
      真为良品却误判   -> cost_good（误判良品代价）
      真为缺陷却漏检   -> cost_miss（漏检代价）
    候选阈值取 0、1 及校准集最大置信度的各取值；
    代价并列时取较小阈值（更少拒识），保证确定性。
    """
    confidence = np.max(probs, axis=1)
    predictions = np.argmax(probs, axis=1)
    total = len(confidence)
    if total == 0:
        raise CalibrationError("校准集为空，无法选择拒识阈值")
    candidate_values = [0.0, 1.0]
    candidate_values.extend(float(value) for value in np.unique(confidence))
    candidates = sorted(set(round(value, 12) for value in candidate_values))

    records: list[dict] = []
    for threshold in candidates:
        rejected = confidence < threshold
        cost = 0.0
        for index in range(total):
            if rejected[index]:
                cost += cost_reject
                continue
            if predictions[index] == target_indices[index]:
                continue
            if good_label_index is not None and target_indices[index] == good_label_index:
                cost += cost_good
            else:
                cost += cost_miss
        expected = cost / total
        reject_rate = float(np.count_nonzero(rejected) / total)
        records.append(
            {
                "threshold": float(threshold),
                "reject_rate": reject_rate,
                "expected_cost": float(expected),
            }
        )

    best = min(records, key=lambda item: (item["expected_cost"], item["threshold"]))
    return RejectionDecision(
        threshold=best["threshold"],
        reject_rate=best["reject_rate"],
        expected_cost=best["expected_cost"],
        candidates=records,
    )
