from __future__ import annotations

import numpy as np

from .generator import sanitize_tiles


class ReferenceScorer:
    """Independent float64 NumPy implementation of the same fixed network.

    Each part is scored alone and never sees another part or a padded position.
    This is the per-serial reference used by every audit record.
    """

    def __init__(self, weights: dict[str, np.ndarray], eps: float = 1e-5) -> None:
        self.w = {key: np.asarray(value, dtype=np.float64) for key, value in weights.items()}
        self.eps = float(eps)

    @staticmethod
    def _conv2d(
        x: np.ndarray,
        weight: np.ndarray,
        bias: np.ndarray,
        stride: int = 1,
        padding: int = 1,
    ) -> np.ndarray:
        channels, height, width = x.shape
        out_c, _, kh, kw = weight.shape
        padded = np.pad(x, ((0, 0), (padding, padding), (padding, padding)), mode="constant")

        windows = np.lib.stride_tricks.sliding_window_view(
            padded, (kh, kw), axis=(1, 2)
        )
        windows = windows[:, ::stride, ::stride]
        out_h = (height + 2 * padding - kh) // stride + 1
        out_w = (width + 2 * padding - kw) // stride + 1
        windows = windows[:, :out_h, :out_w]

        out = np.einsum("chwij,ocij->ohw", windows, weight, optimize=True)
        return out + bias[:, None, None]

    def _bn_eval(
        self,
        x: np.ndarray,
        prefix: str,
    ) -> np.ndarray:
        gamma = self.w[f"{prefix}_gamma"][:, None, None]
        beta = self.w[f"{prefix}_beta"][:, None, None]
        mean = self.w[f"{prefix}_mean"][:, None, None]
        var = self.w[f"{prefix}_var"][:, None, None]
        return (x - mean) / np.sqrt(var + self.eps) * gamma + beta

    def score_part(self, tiles: np.ndarray) -> tuple[float, np.ndarray]:
        arr = sanitize_tiles(tiles).astype(np.float64, copy=False)
        if arr.ndim != 3:
            raise ValueError("part tiles must be (n_tiles, H, W)")

        logits = np.empty(arr.shape[0], dtype=np.float64)
        for idx, tile in enumerate(arr):
            x = tile[None, :, :]
            x = self._conv2d(x, self.w["conv1_w"], self.w["conv1_b"])
            x = self._bn_eval(x, "bn1")
            x = np.maximum(x, 0.0)
            x = self._conv2d(x, self.w["conv2_w"], self.w["conv2_b"], stride=2)
            x = self._bn_eval(x, "bn2")
            x = np.maximum(x, 0.0)
            feat = x.mean(axis=(1, 2))
            h = feat @ self.w["fc1_w"].T + self.w["fc1_b"]
            h = np.maximum(h, 0.0)
            logits[idx] = (h @ self.w["fc2_w"].T + self.w["fc2_b"]).item()

        pooled = float(logits.mean())
        score = 1.0 / (1.0 + np.exp(-pooled))
        return float(score), logits

