from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler


@dataclass
class FoldTransform:
    scaler_mean: np.ndarray
    scaler_scale: np.ndarray
    pca_mean: np.ndarray
    components: np.ndarray
    explained_variance: np.ndarray
    n_components: int
    whiten_scale: np.ndarray | None = None

    @classmethod
    def fit(
        cls, X_train: np.ndarray, n_components: int, whiten: bool = False
    ) -> "FoldTransform":
        scaler = StandardScaler(with_mean=True, with_std=True)
        X_scaled = scaler.fit_transform(X_train)
        n_comp = min(n_components, X_scaled.shape[0], X_scaled.shape[1])
        pca = PCA(n_components=n_comp, svd_solver="full", random_state=None)
        pca.fit(X_scaled)
        whiten_scale = (
            np.sqrt(np.maximum(pca.explained_variance_, 1e-12)).copy() if whiten else None
        )
        return cls(
            scaler_mean=scaler.mean_.copy(),
            scaler_scale=scaler.scale_.copy(),
            pca_mean=pca.mean_.copy(),
            components=pca.components_.copy(),
            explained_variance=pca.explained_variance_.copy(),
            n_components=int(n_comp),
            whiten_scale=whiten_scale,
        )

    def transform(self, X: np.ndarray) -> np.ndarray:
        X_scaled = (X - self.scaler_mean) / self.scaler_scale
        X_centered = X_scaled - self.pca_mean
        scores = X_centered @ self.components.T
        if self.whiten_scale is not None:
            scores = scores / self.whiten_scale
        return scores

    def to_dict(self) -> dict[str, Any]:
        return {
            "scaler_mean": self.scaler_mean.tolist(),
            "scaler_scale": self.scaler_scale.tolist(),
            "pca_mean": self.pca_mean.tolist(),
            "components": self.components.tolist(),
            "explained_variance": self.explained_variance.tolist(),
            "n_components": self.n_components,
            "whiten_scale": (
                self.whiten_scale.tolist() if self.whiten_scale is not None else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FoldTransform":
        whiten = data.get("whiten_scale")
        return cls(
            scaler_mean=np.asarray(data["scaler_mean"], dtype=float),
            scaler_scale=np.asarray(data["scaler_scale"], dtype=float),
            pca_mean=np.asarray(data["pca_mean"], dtype=float),
            components=np.asarray(data["components"], dtype=float),
            explained_variance=np.asarray(data["explained_variance"], dtype=float),
            n_components=int(data["n_components"]),
            whiten_scale=(np.asarray(whiten, dtype=float) if whiten is not None else None),
        )

    def stats_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def rebuild_pca_matrix(X_raw: np.ndarray, stats: dict[str, Any]) -> np.ndarray:
    scaler_mean = np.asarray(stats["scaler_mean"], dtype=float)
    scaler_scale = np.asarray(stats["scaler_scale"], dtype=float)
    pca_mean = np.asarray(stats["pca_mean"], dtype=float)
    components = np.asarray(stats["components"], dtype=float)
    X_scaled = (X_raw - scaler_mean) / scaler_scale
    scores = (X_scaled - pca_mean) @ components.T
    whiten = stats.get("whiten_scale")
    if whiten is not None and np.asarray(whiten).size > 0:
        scores = scores / np.asarray(whiten, dtype=float)
    return scores
