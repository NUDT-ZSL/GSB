"""曲线文本载入、不可查询判定与等间隔重采样特征。"""

import csv
import os
from dataclasses import dataclass

import numpy as np

from .config import Config
from .generate import GRADE_NAMES


@dataclass
class CurveSample:
    batch_id: str
    times: np.ndarray
    temperatures: np.ndarray
    queryable: bool
    invalid_reasons: list[str]
    n_raw_points: int


def load_ratings(path: str) -> dict[str, int]:
    """读取品质评定 CSV，返回 批次标识 -> 等级索引。"""
    ratings: dict[str, int] = {}
    with open(path, encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ratings[row["batch_id"]] = GRADE_NAMES.index(row["grade"])
    return ratings


def parse_curve(path: str, config: Config) -> CurveSample:
    """解析单条曲线文本，并按固定规则判定是否可查询。

    不可查询规则（评分前判定、全批次一致）：

    * 出现空温度字段（缺失采样点）；
    * 出现超出 ``[temp_min, temp_max]`` 的越界温度；
    * 合法点数不足以做等间隔重采样（少于 4 点）。
    """
    batch_id = os.path.splitext(os.path.basename(path))[0]
    raw_times, raw_temps = [], []
    reasons: list[str] = []
    with open(path, encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(",")
            if len(parts) != 2:
                reasons.append(f"line{line_no}:字段数错误")
                continue
            time_text, temp_text = parts
            if temp_text == "":
                reasons.append(f"line{line_no}:缺失采样点")
                continue
            time_val = float(time_text)
            temp_val = float(temp_text)
            if temp_val < config.temp_min or temp_val > config.temp_max:
                reasons.append(
                    f"line{line_no}:温度越界({temp_val:g}℃)")
                continue
            raw_times.append(time_val)
            raw_temps.append(temp_val)

    n_raw = len(raw_times) + sum(1 for r in reasons if "缺失" in r)
    times = np.asarray(raw_times, dtype=float)
    temps = np.asarray(raw_temps, dtype=float)
    order = np.argsort(times)
    times, temps = times[order], temps[order]

    queryable = not reasons
    if len(times) < 4:
        queryable = False
        reasons.append(f"合法点数不足({len(times)}<4)")
    return CurveSample(batch_id, times, temps, queryable, reasons, n_raw)


def resample(sample: CurveSample, n_points: int) -> np.ndarray:
    """在原始时间网格的范围内做等间隔线性插值重采样。"""
    grid = np.linspace(sample.times[0], sample.times[-1], n_points)
    return np.interp(grid, sample.times, sample.temperatures)


def build_sample_pool(workdir: str, config: Config) -> dict:
    """从文本资产构建带标签训练集、留出集与未标注候选池。"""
    curves_dir = os.path.join(workdir, "curves")
    labeled_ratings = load_ratings(os.path.join(workdir, "ratings.csv"))
    heldout_ratings = load_ratings(os.path.join(workdir, "heldout.csv"))

    samples: dict[str, CurveSample] = {}
    for name in sorted(os.listdir(curves_dir)):
        if name.endswith(".txt"):
            sample = parse_curve(os.path.join(curves_dir, name), config)
            samples[sample.batch_id] = sample

    labeled_ids = sorted(labeled_ratings)
    heldout_ids = sorted(heldout_ratings)
    occupied = set(labeled_ids) | set(heldout_ids)
    candidate_ids = [bid for bid in sorted(samples) if bid not in occupied]

    return {
        "samples": samples,
        "labeled_ids": labeled_ids,
        "heldout_ids": heldout_ids,
        "candidate_ids": candidate_ids,
        "labeled_ratings": labeled_ratings,
        "heldout_ratings": heldout_ratings,
    }


def feature_matrix(samples: dict[str, CurveSample], batch_ids: list[str],
                   config: Config) -> np.ndarray:
    """等间隔重采样特征矩阵，行顺序与 ``batch_ids`` 完全一致。"""
    rows = [resample(samples[bid], config.n_resample_points) for bid in batch_ids]
    return np.vstack(rows)


def fit_standardizer(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale < 1e-8] = 1.0
    return mean, scale


def apply_standardizer(x: np.ndarray, mean: np.ndarray,
                       scale: np.ndarray) -> np.ndarray:
    return (x - mean) / scale


def minmax_normalize(x: np.ndarray) -> np.ndarray:
    """逐特征最小最大归一化；常量列退化为全零列。"""
    lo = x.min(axis=0)
    span = x.max(axis=0) - lo
    out = np.zeros_like(x, dtype=float)
    varying = span > 1e-12
    out[:, varying] = (x[:, varying] - lo[varying]) / span[varying]
    return out
