"""特征工程：峰位等宽分箱编码 + 峰值强度方差筛选。"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

import numpy as np
from sklearn.feature_selection import VarianceThreshold

from .config import FEATURE_ORDER, HEIGHT_FEATURES, POSITION_FEATURES


class SpectrumEncoder:
    """把原始七特征字典编码为模型输入矩阵。

    - 峰位（peak_pos_hi/lo）：按配置的固定域与箱宽做等宽分箱，模型使用箱序号（0..n_bins-1）；
      反事实搜索直接在箱序号空间步进，新值取箱中心（cm^-1）供约束检查。
    - 峰高（peak_height_hi/lo）：在训练集上做 VarianceThreshold 方差筛选，低方差强度列剔除。
    - 半高宽、基线斜率：保留原始数值（GBDT 对尺度不敏感）。
    """

    def __init__(self, model_config: Dict[str, Any]):
        enc_cfg = model_config["encoding"]
        self.bin_width = float(enc_cfg["position_bin_width_cm-1"])
        domain = [float(v) for v in enc_cfg["position_domain"]]
        self.domain_min, self.domain_max = domain[0], domain[1]
        self.n_bins = int(round((self.domain_max - self.domain_min) / self.bin_width))
        self.edges = np.linspace(self.domain_min, self.domain_max, self.n_bins + 1)
        self.height_variance_threshold = float(enc_cfg["height_variance_threshold"])
        self._height_selector = VarianceThreshold(threshold=self.height_variance_threshold)
        self.height_mask: List[bool] = [True, True]
        self.screening_report: List[Dict[str, Any]] = []
        self._column_specs: List[tuple[str, str]] = []
        self._fitted = False

    # ---- 分箱 -----------------------------------------------------------------
    def bin_index(self, values: Sequence[float] | float) -> np.ndarray:
        arr = np.asarray(values, dtype=float)
        index = np.floor((arr - self.domain_min) / self.bin_width).astype(int)
        return np.clip(index, 0, self.n_bins - 1)

    def bin_center(self, bin_index: int | np.ndarray) -> np.ndarray:
        index = np.asarray(bin_index, dtype=int)
        return self.domain_min + (index + 0.5) * self.bin_width

    def bin_of_value(self, value: float) -> int:
        return int(self.bin_index(float(value)))

    def center_of_bin(self, bin_index_value: int) -> float:
        return float(self.bin_center(int(bin_index_value)))

    # ---- 方差筛选 -------------------------------------------------------------
    def fit(self, train_records: List[Dict[str, Any]]) -> "SpectrumEncoder":
        height_matrix = np.array(
            [[float(record[feature]) for feature in HEIGHT_FEATURES] for record in train_records],
            dtype=float,
        )
        self._height_selector.fit(height_matrix)
        self.height_mask = [bool(mask) for mask in self._height_selector.get_support()]
        variances = height_matrix.var(axis=0)
        self.screening_report = [
            {
                "feature": feature,
                "feature_label_zh": "峰值强度",
                "variance": round(float(variances[j]), 8),
                "threshold": self.height_variance_threshold,
                "selected": bool(self.height_mask[j]),
                "action": "保留进入模型" if self.height_mask[j] else "方差过低被剔除",
            }
            for j, feature in enumerate(HEIGHT_FEATURES)
        ]
        self._column_specs = [("bin", feature) for feature in POSITION_FEATURES]
        for feature, kept in zip(HEIGHT_FEATURES, self.height_mask):
            if kept:
                self._column_specs.append(("raw", feature))
        self._column_specs.extend(("raw", feature) for feature in ("fwhm_hi", "fwhm_lo", "baseline_slope"))
        self._fitted = True
        return self

    @property
    def model_feature_names(self) -> List[str]:
        names: List[str] = []
        for kind, feature in self._column_specs:
            names.append(f"{feature}__bin" if kind == "bin" else feature)
        return names

    def encode(self, records: List[Dict[str, Any]]) -> np.ndarray:
        if not self._fitted:
            raise RuntimeError("SpectrumEncoder 尚未 fit")
        rows: List[List[float]] = []
        for record in records:
            row: List[float] = []
            for kind, feature in self._column_specs:
                if kind == "bin":
                    row.append(float(self.bin_of_value(float(record[feature]))))
                else:
                    row.append(float(record[feature]))
            rows.append(row)
        return np.asarray(rows, dtype=float)

    def encode_one(self, record: Dict[str, Any]) -> np.ndarray:
        return self.encode([record])

    def artifact(self) -> Dict[str, Any]:
        return {
            "position_encoding": {
                "method": "equal_width_bin_index",
                "bin_width_cm-1": self.bin_width,
                "domain_cm-1": [self.domain_min, self.domain_max],
                "n_bins": self.n_bins,
                "edges_cm-1": [round(float(v), 4) for v in self.edges],
                "position_features": POSITION_FEATURES,
                "note": "模型输入为箱序号；反事实候选峰位取对应箱中心并回代约束检查。",
            },
            "intensity_variance_screening": {
                "method": "sklearn.feature_selection.VarianceThreshold",
                "threshold": self.height_variance_threshold,
                "height_features": HEIGHT_FEATURES,
                "report": self.screening_report,
            },
            "model_feature_order": self.model_feature_names,
        }


def raw_feature_vector(record: Dict[str, Any]) -> np.ndarray:
    """按 FEATURE_ORDER 取原始七特征向量（搜索/距离计算使用）。"""
    return np.array([float(record[key]) for key in FEATURE_ORDER], dtype=float)
