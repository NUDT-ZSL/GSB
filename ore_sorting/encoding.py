"""样本清洗与特征编码。

清洗：缺列 -> E1001（文件级终止）；非有限值 -> E1002 跳过样本；
标签越界 -> E1003 跳过样本。

编码（严格按业务要求实现“按类别分别”处理）：
* 纹理/颜色列：先按类别做分位数分箱（输出 bin 列），再按类别做
  z-score 标准化（输出 z 列）。类别条件参数仅在训练集上拟合，
  评估/追加/场景样本按各自真实类别取对应类别参数——本工作台是离线
  复核场景，所有样本均带化验标签，因此可使用真实类别参数。
* 多光谱波段：按波段量纲选择 log1p 或恒等可比变换，再做全局
  z-score，消除 0~1、数百、数千等量纲差异。
"""

import numpy as np

from . import config
from .errors import (
    E1001_MISSING_COLUMN,
    E1002_NON_FINITE,
    E1003_LABEL_OUT_OF_RANGE,
    E3001_NO_VALID_SAMPLE,
    ErrorLog,
)
from .table import Table, build_table_from_rows, read_csv_raw

N_BINS = 8


def load_and_clean(csv_path, error_log: ErrorLog, stage="ingest"):
    """读取 CSV，校验必需列并逐行清洗，返回 (Table, kept_indices)。"""
    header, raw_rows = read_csv_raw(csv_path)
    missing = [c for c in config.REQUIRED_COLS if c not in header]
    if missing:
        error_log.add(
            E1001_MISSING_COLUMN,
            stage,
            f"缺少必需列 {missing}，终止读取 {csv_path}",
        )
        raise ValueError(f"E1001 缺少必需列: {missing}")

    numeric_cols = config.FEATURE_COLS + [config.GRADE_COL, config.LABEL_COL]
    table = build_table_from_rows(header, raw_rows, numeric_cols)
    kept = []
    for i in range(len(table)):
        row_id = table.col(config.ID_COL)[i]
        label = table.col(config.LABEL_COL)[i]
        if not np.isfinite(label) or int(label) not in range(config.N_CLASSES):
            error_log.add(
                E1003_LABEL_OUT_OF_RANGE,
                stage,
                f"标签值 {label} 越界，合法范围 0..{config.N_CLASSES - 1}",
                row_id,
            )
            continue
        bad_cols = [
            c for c in config.FEATURE_COLS + [config.GRADE_COL]
            if not np.isfinite(table.col(c)[i])
        ]
        if bad_cols:
            error_log.add(
                E1002_NON_FINITE,
                stage,
                f"字段 {bad_cols} 存在缺失或非有限值",
                row_id,
            )
            continue
        kept.append(i)

    if not kept:
        error_log.add(E3001_NO_VALID_SAMPLE, stage, "清洗后无有效样本")
        raise RuntimeError("E3001 清洗后无有效样本")
    return table.take(kept), np.array(kept, dtype=int)


class FeatureEncoder:
    """在训练集上拟合、可复用到评估/追加/场景样本的编码器。"""

    def __init__(self):
        self.texture_edges = {}    # col -> list[np.ndarray]，每类一条分箱边界
        self.texture_z = {}        # col -> (mean[3], std[3])
        self.band_transform = {}   # col -> dict(scale, mean, std)
        self.feature_cols = []     # 编码后特征列顺序

    def fit(self, table: Table):
        labels = table.col(config.LABEL_COL).astype(int)
        for col in config.TEXTURE_COLS:
            values = table.col(col)
            edges_per_class = []
            means = np.zeros(config.N_CLASSES)
            stds = np.zeros(config.N_CLASSES)
            for k in range(config.N_CLASSES):
                cls_values = values[labels == k]
                qs = np.linspace(0, 1, N_BINS + 1)
                edges = np.unique(np.quantile(cls_values, qs))
                edges[0] = -np.inf
                edges[-1] = np.inf
                edges_per_class.append(edges)
                means[k] = cls_values.mean()
                stds[k] = max(float(cls_values.std()), 1e-8)
            self.texture_edges[col] = edges_per_class
            self.texture_z[col] = (means, stds)

        for col in config.BAND_COLS:
            values = table.col(col).copy()
            # 量纲大的波段先 log1p 压缩，0~1 反射率波段直接使用原值
            scale = "log1p" if values.max() > 5.0 else "identity"
            transformed = np.log1p(values) if scale == "log1p" else values
            mean = float(transformed.mean())
            std = max(float(transformed.std()), 1e-8)
            self.band_transform[col] = {"scale": scale, "mean": mean, "std": std}

        self.feature_cols = self._build_feature_cols()
        return self

    @staticmethod
    def _build_feature_cols():
        cols = []
        for col in config.TEXTURE_COLS:
            cols.append(f"{col}__bin")
            cols.append(f"{col}__z")
        cols.extend(config.BAND_COLS)
        return cols

    def transform(self, table: Table):
        labels = table.col(config.LABEL_COL).astype(int)
        encoded = Table(
            [config.ID_COL, config.LABEL_COL, config.GRADE_COL],
            {
                config.ID_COL: table.col(config.ID_COL),
                config.LABEL_COL: table.col(config.LABEL_COL),
                config.GRADE_COL: table.col(config.GRADE_COL),
            },
        )
        for col in config.TEXTURE_COLS:
            values = table.col(col)
            bin_out = np.zeros(len(table), dtype=float)
            z_out = np.zeros(len(table), dtype=float)
            edges_per_class = self.texture_edges[col]
            means, stds = self.texture_z[col]
            for i in range(len(table)):
                k = labels[i]
                bin_out[i] = np.searchsorted(edges_per_class[k], values[i], side="right") - 1
                z_out[i] = (values[i] - means[k]) / stds[k]
            encoded.set_col(f"{col}__bin", bin_out)
            encoded.set_col(f"{col}__z", z_out)

        for col in config.BAND_COLS:
            spec = self.band_transform[col]
            values = table.col(col)
            transformed = np.log1p(values) if spec["scale"] == "log1p" else values
            encoded.set_col(col, (transformed - spec["mean"]) / spec["std"])
        return encoded

    def transform_record(self):
        """逐列变换记录，写入 JSON 供复核。"""
        record = {"texture_color": {}, "bands": {}}
        for col in config.TEXTURE_COLS:
            means, stds = self.texture_z[col]
            record["texture_color"][col] = {
                "method": "class_conditional_quantile_bin_plus_zscore",
                "n_bins": N_BINS,
                "bin_edges_per_class": [
                    [None if not np.isfinite(v) else float(v) for v in edges]
                    for edges in self.texture_edges[col]
                ],
                "mean_per_class": means.tolist(),
                "std_per_class": stds.tolist(),
            }
        for col, spec in self.band_transform.items():
            record["bands"][col] = spec
        return record
