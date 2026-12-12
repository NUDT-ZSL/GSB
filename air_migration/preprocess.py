from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Sequence

import numpy as np


@dataclass
class Preprocessor:
    feature_names: list[str]
    add_missing_indicators: bool = True
    impute: list[float] | None = None
    center: list[float] | None = None
    scale: list[float] | None = None

    def fit(self, X: np.ndarray) -> "Preprocessor":
        values = np.asarray(X, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != len(self.feature_names):
            raise ValueError("Preprocessor feature width does not match feature_names")
        impute = np.nanmedian(values, axis=0)
        impute = np.where(np.isnan(impute), 0.0, impute)
        missing = np.isnan(values)
        filled = np.where(missing, impute, values)
        center = np.median(filled, axis=0)
        scale = np.std(filled, axis=0)
        scale = np.where(scale < 1e-6, 1.0, scale)
        self.impute = impute.astype(float).tolist()
        self.center = center.astype(float).tolist()
        self.scale = scale.astype(float).tolist()
        return self

    def transform(self, X: np.ndarray) -> np.ndarray:
        if self.impute is None or self.center is None or self.scale is None:
            raise RuntimeError("Preprocessor must be fitted before transform")
        values = np.asarray(X, dtype=np.float64)
        missing = np.isnan(values)
        impute = np.asarray(self.impute, dtype=np.float64)
        center = np.asarray(self.center, dtype=np.float64)
        scale = np.asarray(self.scale, dtype=np.float64)
        filled = np.where(missing, impute, values)
        standardized = (filled - center) / scale
        if self.add_missing_indicators:
            return np.concatenate([standardized, missing.astype(np.float64)], axis=1)
        return standardized

    def fit_transform(self, X: np.ndarray) -> np.ndarray:
        return self.fit(X).transform(X)

    @property
    def output_width(self) -> int:
        return len(self.feature_names) * (2 if self.add_missing_indicators else 1)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Preprocessor":
        return cls(
            feature_names=list(payload["feature_names"]),
            add_missing_indicators=bool(payload.get("add_missing_indicators", True)),
            impute=payload.get("impute"),
            center=payload.get("center"),
            scale=payload.get("scale"),
        )

    def save_json(self, path: Path | str) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: Path | str) -> "Preprocessor":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def align_columns(
    X: np.ndarray,
    source_columns: Sequence[str],
    target_columns: Sequence[str],
) -> np.ndarray:
    source_index = {name: index for index, name in enumerate(source_columns)}
    aligned = np.full((X.shape[0], len(target_columns)), np.nan, dtype=np.float64)
    for target_index, name in enumerate(target_columns):
        source_position = source_index.get(name)
        if source_position is not None:
            aligned[:, target_index] = X[:, source_position]
    return aligned


def missing_rate(X: np.ndarray, column_indices: Sequence[int] | None = None) -> float:
    values = np.asarray(X, dtype=np.float64)
    if column_indices is None:
        selected = values
        total = selected.size
        missing = int(np.isnan(selected).sum())
    else:
        selected = values[:, list(column_indices)]
        total = selected.size
        missing = int(np.isnan(selected).sum())
    return float(missing / total) if total else 0.0


def inject_extra_missing(
    X: np.ndarray,
    column_indices: Sequence[int],
    target_rate: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, float]:
    result = np.array(X, dtype=np.float64, copy=True)
    indices = list(column_indices)
    block = result[:, indices]
    total_cells = block.size
    current_missing = int(np.isnan(block).sum())
    target_missing = int(round(target_rate * total_cells))
    add_count = max(0, target_missing - current_missing)
    observed = np.argwhere(~np.isnan(block))
    if add_count and observed.size:
        chosen = rng.choice(observed.shape[0], size=min(add_count, observed.shape[0]), replace=False)
        for row, column in observed[chosen]:
            block[int(row), int(column)] = np.nan
        result[:, indices] = block
    return result, missing_rate(result, indices)


def stratified_subset_indices(
    y: np.ndarray,
    n_samples: int,
    rng: np.random.Generator,
) -> np.ndarray:
    y_arr = np.asarray(y, dtype=int)
    n_samples = min(int(n_samples), y_arr.shape[0])
    if n_samples >= y_arr.shape[0]:
        return np.arange(y_arr.shape[0])
    selected: list[int] = []
    for code in np.unique(y_arr):
        positions = np.flatnonzero(y_arr == code)
        take = int(round(n_samples * len(positions) / len(y_arr)))
        take = max(1, min(len(positions), take))
        chosen = rng.choice(positions, size=take, replace=False)
        selected.extend(chosen.tolist())
    if len(selected) > n_samples:
        selected = list(rng.choice(np.asarray(selected), size=n_samples, replace=False))
    elif len(selected) < n_samples:
        remaining = np.setdiff1d(np.arange(len(y_arr)), np.asarray(selected))
        extra = rng.choice(remaining, size=min(n_samples - len(selected), len(remaining)), replace=False)
        selected.extend(extra.tolist())
    return np.asarray(sorted(selected), dtype=int)
