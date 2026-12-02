"""Multi-level Gaussian pyramid and its exact (float) Laplacian-style reconstruction.

Definitions (k=0 is the finest level):
    A_0 = input image (float64)
    A_{k+1} = downsample(GaussianBlur(A_k, sigma), scale)
    D_k = A_k - expand(A_{k+1})

Reconstruction is the algebraic fold
    R_N = A_N,  R_k = E_k + expand(R_{k+1}),
so with E_k = D_k the float result is exactly A_0; integer quantization then
reproduces the original uint8 pixels bit-for-bit.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import PyramidConfig
from .imaging import downsample_decimate, upsample_bilinear


@dataclass
class LevelInfo:
    level: int
    scale: float
    approx_shape: tuple[int, int]
    next_approx_shape: tuple[int, int]
    downsample_method: str
    upsample_method: str
    blur_sigma: float
    boundary: str
    stride: int

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "scale": self.scale,
            "approx_size": {"width": self.approx_shape[1], "height": self.approx_shape[0]},
            "next_approx_size": {"width": self.next_approx_shape[1],
                                 "height": self.next_approx_shape[0]},
            "downsample": {
                "method": self.downsample_method,
                "gaussian_sigma": self.blur_sigma,
                "stride": self.stride,
                "boundary": self.boundary,
            },
            "upsample": {
                "method": self.upsample_method,
                "coordinate_map": "fine_j -> coarse_j / scale",
                "boundary": "edge_clamp" if self.boundary == "edge" else self.boundary,
            },
            "detail_size": {"width": self.approx_shape[1], "height": self.approx_shape[0]},
        }


@dataclass
class Pyramid:
    approxs: list[np.ndarray]   # length levels+1, A_0 .. A_N
    details: list[np.ndarray]  # length levels, D_0 .. D_{N-1}
    infos: list[LevelInfo]      # length levels


def expected_shape(shape: tuple[int, int], scale: int, steps: int) -> tuple[int, int]:
    h, w = shape
    for _ in range(steps):
        h = (h + scale - 1) // scale
        w = (w + scale - 1) // scale
    return h, w


def build_pyramid(image: np.ndarray, cfg: PyramidConfig) -> Pyramid:
    cfg.validate()
    current = np.asarray(image, dtype=np.float64)
    approxs = [current]
    infos: list[LevelInfo] = []
    for k in range(cfg.levels):
        nxt = downsample_decimate(
            approxs[k],
            scale=cfg.scale_factor,
            sigma=cfg.blur_sigma,
            boundary=cfg.boundary,
        )
        infos.append(LevelInfo(
            level=k,
            scale=float(cfg.scale_factor),
            approx_shape=tuple(approxs[k].shape),
            next_approx_shape=tuple(nxt.shape),
            downsample_method=cfg.downsample_method,
            upsample_method=cfg.upsample_method,
            blur_sigma=cfg.blur_sigma,
            boundary=cfg.boundary,
            stride=cfg.scale_factor,
        ))
        approxs.append(nxt)

    details: list[np.ndarray] = []
    for k in range(cfg.levels):
        expanded = upsample_bilinear(
            approxs[k + 1],
            out_shape=approxs[k].shape,
            boundary=cfg.boundary,
        )
        details.append(np.ascontiguousarray(approxs[k] - expanded))
    return Pyramid(approxs=approxs, details=details, infos=infos)


def expand_like(coarse: np.ndarray, target_shape: tuple[int, int], cfg: PyramidConfig) -> np.ndarray:
    return upsample_bilinear(coarse, out_shape=target_shape, boundary=cfg.boundary)


def reconstruct(enhanced_details: list[np.ndarray], top_approx: np.ndarray,
                cfg: PyramidConfig) -> np.ndarray:
    """Fold reconstruction from the coarsest approximation upward."""
    if len(enhanced_details) != cfg.levels:
        raise ValueError("enhanced details count must equal pyramid.levels")
    rebuilt = np.asarray(top_approx, dtype=np.float64)
    for k in range(cfg.levels - 1, -1, -1):
        target_shape = enhanced_details[k].shape
        up = expand_like(rebuilt, target_shape, cfg)
        rebuilt = np.asarray(enhanced_details[k], dtype=np.float64) + up
    return rebuilt


def quantize_output(reconstructed: np.ndarray, boundary: str = "edge") -> np.ndarray:
    """Integer output pixels with clipping; boundary mode is recorded for the chain."""
    _ = boundary  # boundary handling belongs to the resampling operators above
    return np.clip(np.rint(np.asarray(reconstructed, dtype=np.float64)), 0, 255).astype(np.uint8)


def identity_baseline(image_u8: np.ndarray, cfg: PyramidConfig) -> dict:
    """Baseline chain: raw details, no filtering, no gain -> must equal source."""
    pyramid = build_pyramid(image_u8.astype(np.float64), cfg)
    rebuilt = reconstruct(pyramid.details, pyramid.approxs[-1], cfg)
    out = quantize_output(rebuilt, cfg.boundary)
    source = np.asarray(image_u8, dtype=np.uint8)
    diff = out.astype(np.int64) - source.astype(np.int64)
    mismatch = int(np.count_nonzero(diff))
    return {
        "exact_match": mismatch == 0,
        "differing_pixels": mismatch,
        "max_abs_diff": int(np.abs(diff).max()) if diff.size else 0,
        "output_shape": list(out.shape),
        "boundary": cfg.boundary,
        "levels": cfg.levels,
        "scale_factor": cfg.scale_factor,
        "reconstructed_float_max_roundtrip_error": float(
            np.max(np.abs(rebuilt - source.astype(np.float64)))
        ),
    }
