"""固定种子的果实分块特征生成与预处理。

特征列：
* ``color_moment_1`` 颜色一阶矩（均值亮度，物理量程 0-255）；
* ``color_moment_2`` 颜色二阶矩（像素标准差量级，物理量程 0-130）；
* ``color_moment_3`` 颜色三阶矩（偏度，物理量程 -6-6）；
* ``texture_energy`` 纹理能量（归一化，0-1）；
* ``size_quantile`` 尺寸分位（0-1）。

成熟度真值由连续潜变量 ``ripeness`` 按阈值切分，特征随潜变量单调变化并
叠加类别相关噪声；阈值附近刻意加密“边界难样本”，用于检验低置信剔除。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .errors import AllRowsIllegalError, EmptyFeatureColumnError

CHUNK_ID_TEMPLATE = "C{index:06d}"


@dataclass
class GeneratedSample:
    chunk_ids: list[str]
    raw_features: np.ndarray
    labels: np.ndarray
    ripeness: np.ndarray
    feature_columns: list[str]
    generator_seed: int
    class_names: list[str]
    class_names_cn: list[str]
    thresholds: list[float]
    missing_cells: list[dict[str, Any]] = field(default_factory=list)
    injected_illegal: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CleanedDataset:
    features: np.ndarray
    chunk_ids: list[str]
    labels: np.ndarray
    ripeness: np.ndarray
    feature_columns: list[str]
    class_names: list[str]
    class_names_cn: list[str]
    thresholds: list[float]
    medians: dict[str, float]
    missing_per_column: dict[str, int]
    missing_cells: list[dict[str, Any]]
    removed_rows: list[dict[str, Any]]
    raw_shape: tuple[int, int]
    generator_seed: int

    @property
    def n_samples(self) -> int:
        return self.features.shape[0]

    @property
    def n_classes(self) -> int:
        return len(self.class_names)


def _sample_ripeness(rng: np.random.Generator, labels: np.ndarray,
                     thresholds: list[float], boundary_width: float) -> np.ndarray:
    """按类别在成熟度轴上采样，阈值附近集中边界样本。"""
    n = labels.shape[0]
    ripeness = np.empty(n, dtype=float)
    t1, t2 = thresholds
    intervals = [
        (0.015, t1),
        (t1, t2),
        (t2, 0.985),
    ]
    for cls, (lo, hi) in enumerate(intervals):
        idx = np.where(labels == cls)[0]
        if idx.size == 0:
            continue
        edge_lo = max(lo, hi - boundary_width)
        boundary_draw = rng.random(idx.size) < 0.55
        values = np.empty(idx.size)
        b_idx = boundary_draw
        if np.any(b_idx):
            values[b_idx] = rng.uniform(edge_lo, hi, size=int(b_idx.sum()))
        inner = ~b_idx
        if np.any(inner):
            inner_hi = min(hi - boundary_width * 0.6, hi - 1e-3)
            values[inner] = rng.uniform(lo, max(lo + 1e-4, inner_hi), size=int(inner.sum()))
        ripeness[idx] = values
    return ripeness


def generate_sample(cfg: dict[str, Any]) -> GeneratedSample:
    """按配置中的固定种子生成一批带真值的特征分块。"""
    gen = cfg["generator"]
    feat_cfg = cfg["features"]
    seed = int(gen["seed"])
    n = int(gen["n_chunks"])
    rng = np.random.default_rng(seed)

    class_names = list(gen["class_names"])
    class_names_cn = list(gen.get("class_names_cn", class_names))
    proportions = np.asarray(gen["class_proportions"], dtype=float)
    proportions = proportions / proportions.sum()
    thresholds = [float(t) for t in gen["thresholds"]]
    boundary_width = float(gen["boundary_width"])
    columns = list(feat_cfg["columns"])

    labels = rng.choice(len(class_names), size=n, p=proportions)
    ripeness = _sample_ripeness(rng, labels, thresholds, boundary_width)
    hard = np.minimum(np.abs(ripeness - thresholds[0]),
                      np.abs(ripeness - thresholds[1])) < boundary_width

    r = ripeness
    cm1 = 92.0 + 138.0 * r + rng.normal(0.0, 6.5 + 10.0 * hard, size=n)
    cm2 = 20.0 + 24.0 * r + rng.normal(0.0, 4.0 + 3.0 * hard, size=n)
    cm3 = -0.5 + 2.0 * r + rng.normal(0.0, 0.30 + 0.25 * hard, size=n)
    texture = 0.62 - 0.30 * r + rng.normal(0.0, 0.045 + 0.05 * hard, size=n)
    size_q = 0.22 + 0.60 * r + rng.normal(0.0, 0.06 + 0.06 * hard, size=n)
    texture = np.clip(texture, 0.01, 0.99)
    size_q = np.clip(size_q, 0.01, 0.99)

    feature_map = {
        "color_moment_1": cm1,
        "color_moment_2": cm2,
        "color_moment_3": cm3,
        "texture_energy": texture,
        "size_quantile": size_q,
    }
    raw = np.column_stack([feature_map[col] for col in columns]).astype(float)
    chunk_ids = [CHUNK_ID_TEMPLATE.format(index=i + 1) for i in range(n)]

    missing_cells: list[dict[str, Any]] = []
    missing_rate = float(gen["missing_rate"])
    n_missing = int(round(n * len(columns) * missing_rate))
    if n_missing > 0:
        flat_choice = rng.choice(n * len(columns), size=n_missing, replace=False)
        for flat in flat_choice:
            row, col = divmod(int(flat), len(columns))
            raw[row, col] = np.nan
            missing_cells.append({"chunk_id": chunk_ids[row], "column": columns[col]})

    injected_illegal: list[dict[str, Any]] = []
    illegal_total = int(gen["illegal_rows"])
    checked_columns = [c for c in feat_cfg["physical_ranges"] if c in columns]
    if illegal_total > 0:
        illegal_idx = rng.choice(n, size=min(illegal_total, n), replace=False)
        out_of_range_values = {
            "color_moment_1": [-12.0, 268.0, 305.0],
            "color_moment_2": [-3.0, 142.0],
            "color_moment_3": [-8.5, 7.2, 9.9],
            "size_quantile": [-0.2, 1.35, 1.7],
        }
        for row in illegal_idx:
            col = str(rng.choice(checked_columns))
            value = float(rng.choice(out_of_range_values[col]))
            col_j = columns.index(col)
            raw[int(row), col_j] = value
            lo, hi = feat_cfg["physical_ranges"][col]
            injected_illegal.append({
                "chunk_id": chunk_ids[int(row)],
                "column": col,
                "value": value,
                "physical_range": [float(lo), float(hi)],
            })

    return GeneratedSample(
        chunk_ids=chunk_ids,
        raw_features=raw,
        labels=labels.astype(int),
        ripeness=ripeness,
        feature_columns=columns,
        generator_seed=seed,
        class_names=class_names,
        class_names_cn=class_names_cn,
        thresholds=thresholds,
        missing_cells=missing_cells,
        injected_illegal=injected_illegal,
    )


def preprocess_sample(sample: GeneratedSample, cfg: dict[str, Any]) -> CleanedDataset:
    """列中位数填补缺失值，剔除颜色矩/尺寸分位超出物理量程的非法行。"""
    columns = list(sample.feature_columns)
    ranges = cfg["features"]["physical_ranges"]
    chunk_ids = list(sample.chunk_ids)
    filled = sample.raw_features.copy()
    n_rows, n_cols = filled.shape

    medians: dict[str, float] = {}
    missing_per_column: dict[str, int] = {}
    for j, col in enumerate(columns):
        column_data = filled[:, j]
        missing_mask = np.isnan(column_data)
        missing_count = int(missing_mask.sum())
        missing_per_column[col] = missing_count
        observed = column_data[~missing_mask]
        if observed.size == 0:
            raise EmptyFeatureColumnError(
                f"特征列 {col!r}（配置键 features.columns[{j}]）在全部 {n_rows} 个分块上均为空，"
                "无法计算列中位数进行填补",
                details={
                    "config_key": f"features.columns[{j}]",
                    "column": col,
                    "chunk_ids": chunk_ids,
                    "missing_per_column": missing_per_column,
                },
            )
        median_value = float(np.median(observed))
        medians[col] = median_value
        if missing_count:
            filled[missing_mask, j] = median_value

    removed_rows: list[dict[str, Any]] = []
    illegal_mask = np.zeros(n_rows, dtype=bool)
    for i, chunk_id in enumerate(chunk_ids):
        violations: list[dict[str, Any]] = []
        for col, range_pair in ranges.items():
            if col not in columns:
                continue
            j = columns.index(col)
            value = float(filled[i, j])
            lo, hi = float(range_pair[0]), float(range_pair[1])
            if not (lo <= value <= hi):
                violations.append({
                    "column": col,
                    "value": value,
                    "physical_range": [lo, hi],
                })
        if violations:
            illegal_mask[i] = True
            removed_rows.append({
                "chunk_id": chunk_id,
                "reason": "out_of_physical_range",
                "violations": violations,
            })

    keep_mask = ~illegal_mask
    if int(keep_mask.sum()) == 0:
        bad_ids = [row["chunk_id"] for row in removed_rows]
        raise AllRowsIllegalError(
            f"按物理量程剔除非法行后剩余 0 个分块：全部 {n_rows} 行均非法；"
            f"涉及分块编号示例 {bad_ids[:10]}",
            details={
                "removed_count": n_rows,
                "chunk_ids": bad_ids,
                "removed_rows": removed_rows,
            },
        )

    return CleanedDataset(
        features=filled[keep_mask],
        chunk_ids=[cid for i, cid in enumerate(chunk_ids) if keep_mask[i]],
        labels=sample.labels[keep_mask].astype(int),
        ripeness=sample.ripeness[keep_mask],
        feature_columns=columns,
        class_names=sample.class_names,
        class_names_cn=sample.class_names_cn,
        thresholds=sample.thresholds,
        medians=medians,
        missing_per_column=missing_per_column,
        missing_cells=sample.missing_cells,
        removed_rows=removed_rows,
        raw_shape=(n_rows, n_cols),
        generator_seed=sample.generator_seed,
    )


def prepare_dataset(cfg: dict[str, Any]) -> CleanedDataset:
    """生成 + 预处理的一站式入口。"""
    sample = generate_sample(cfg)
    return preprocess_sample(sample, cfg)


def select_seed_indices(
    labels: np.ndarray,
    cfg: dict[str, Any],
    *,
    allowed_indices: np.ndarray | None = None,
    rng: np.random.Generator | None = None,
) -> np.ndarray:
    """分层抽取人工确认种子标签，保证每个成熟度类别至少有 min_per_class 个。"""
    seed_cfg = cfg["seeds"]
    ratio = float(seed_cfg["ratio"])
    min_per_class = int(seed_cfg["min_per_class"])
    if rng is None:
        rng = np.random.default_rng(int(seed_cfg["selection_seed"]))
    n_classes = int(labels.max()) + 1
    if allowed_indices is None:
        allowed_indices = np.arange(labels.shape[0])
    allowed_set = set(int(i) for i in allowed_indices)

    chosen: list[int] = []
    for cls in range(n_classes):
        cls_idx = np.array([i for i in allowed_indices if int(labels[i]) == cls], dtype=int)
        if cls_idx.size == 0:
            from .errors import SeedLabelError

            raise SeedLabelError(
                f"种子抽取域中没有类别 {cls}（{cfg['generator']['class_names'][cls]}）的样本，"
                "无法为该成熟度类别提供人工种子标签",
                details={"config_key": "seeds.ratio", "class": cls,
                         "class_name": cfg["generator"]["class_names"][cls]},
            )
        target = max(min_per_class, int(round(cls_idx.size * ratio)))
        target = min(target, cls_idx.size)
        picked = rng.choice(cls_idx, size=target, replace=False)
        chosen.extend(int(i) for i in picked)
    seed_idx = np.array(sorted(chosen), dtype=int)
    assert all(int(i) in allowed_set for i in seed_idx)
    return seed_idx


def stratified_holdout(labels: np.ndarray, ratio: float, seed: int) -> np.ndarray:
    """按类别分层抽取留出集索引（真值仅用于最终评估，不参与训练/伪标签）。"""
    rng = np.random.default_rng(seed)
    n_classes = int(labels.max()) + 1
    picked: list[int] = []
    for cls in range(n_classes):
        cls_idx = np.where(labels == cls)[0]
        target = int(round(cls_idx.size * ratio))
        target = min(target, cls_idx.size - 1) if cls_idx.size > 1 else 0
        if target > 0:
            picked.extend(int(i) for i in rng.choice(cls_idx, size=target, replace=False))
    return np.array(sorted(picked), dtype=int)
