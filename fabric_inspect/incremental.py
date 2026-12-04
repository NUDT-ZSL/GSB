"""陷波参数调整后的增量重算与全量逐像素对照。

核心恒等式（线性 DFT 滤波）：
    new_image = IFFT(F * M_new)
              = IFFT(F * M_old) + IFFT(F * (M_new - M_old))
              = cached_image + delta_image
其中 ``M_new - M_old`` 只在掩码发生变化的频点非零，因此只需重算这些受影响
频率分量的贡献；增量结果再与全量重算逐像素比较，任何不一致都给出位置。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .notch import NotchCenter, build_notch_mask, centers_from_detection


@dataclass
class IncrementalNotch:
    image_u8: np.ndarray
    analysis: Dict
    bandwidth: float = 3.0
    harmonic_orders: Tuple[int, ...] = (1, 2)

    def __post_init__(self) -> None:
        self.img_float = self.image_u8.astype(np.float64)
        self.h, self.w = self.img_float.shape
        self.fft = np.fft.fft2(self.img_float)
        self.centers: List[NotchCenter] = centers_from_detection(
            self.analysis, self.harmonic_orders)
        self.mask, self.coverages = build_notch_mask(
            (self.h, self.w), self.centers, radius_bins=self.bandwidth)
        self.destriped = np.fft.ifft2(self.fft * self.mask).real
        self.scenario_log: List[Dict] = []

    def _mask_for(self, bandwidth: float, orders: Sequence[int]):
        centers = centers_from_detection(self.analysis, tuple(orders))
        mask, coverages = build_notch_mask((self.h, self.w), centers,
                                          radius_bins=float(bandwidth))
        return mask, centers, coverages

    def update(self, bandwidth: Optional[float] = None,
               harmonic_orders: Optional[Sequence[int]] = None,
               label: str = "update",
               float_tol: float = 1e-8,
               change_eps: float = 0.05) -> Dict:
        """应用新参数，返回增量/全量对照结果（不修改缓存外的图像文件）。"""
        new_bw = self.bandwidth if bandwidth is None else float(bandwidth)
        new_orders = self.harmonic_orders if harmonic_orders is None else tuple(harmonic_orders)
        old_mask = self.mask
        old_image = self.destriped

        new_mask, new_centers, new_coverages = self._mask_for(new_bw, new_orders)
        changed = np.argwhere(new_mask != old_mask)

        delta_fft = np.zeros_like(self.fft)
        changed_components = []
        for uy, ux in changed:
            delta_value = float(new_mask[uy, ux] - old_mask[uy, ux])
            delta_fft[uy, ux] = self.fft[uy, ux] * delta_value
            changed_components.append({
                "coord_unshifted_yx": [int(uy), int(ux)],
                "coord_shifted_yx": [(int(uy) + self.h // 2) % self.h,
                                     (int(ux) + self.w // 2) % self.w],
                "old_mask": float(old_mask[uy, ux]),
                "new_mask": float(new_mask[uy, ux]),
                "fft_magnitude": float(np.abs(self.fft[uy, ux])),
            })

        delta_image = np.fft.ifft2(delta_fft).real
        local_result = old_image + delta_image
        full_result = np.fft.ifft2(self.fft * new_mask).real

        pixel_diff = np.abs(local_result - full_result)
        max_diff = float(pixel_diff.max()) if pixel_diff.size else 0.0
        mismatch_coords = np.argwhere(pixel_diff > float_tol)
        worst = np.argsort(pixel_diff.ravel())[::-1][:5]
        worst_locations = []
        for flat in worst:
            y, x = np.unravel_index(int(flat), pixel_diff.shape)
            worst_locations.append({
                "coord_yx": [int(y), int(x)],
                "abs_diff": float(pixel_diff[y, x]),
                "local_value": float(local_result[y, x]),
                "full_value": float(full_result[y, x]),
            })

        changed_pixels = np.argwhere(np.abs(delta_image) > change_eps)
        if changed_pixels.size:
            bbox = [int(changed_pixels[:, 0].min()), int(changed_pixels[:, 1].min()),
                    int(changed_pixels[:, 0].max()), int(changed_pixels[:, 1].max())]
        else:
            bbox = None

        local_u8 = np.clip(np.round(local_result), 0, 255).astype(np.uint8)
        full_u8 = np.clip(np.round(full_result), 0, 255).astype(np.uint8)
        u8_diff = np.abs(local_u8.astype(np.int16) - full_u8.astype(np.int16))

        result = {
            "label": label,
            "old_params": {"bandwidth_bins": self.bandwidth,
                           "harmonic_orders": list(self.harmonic_orders)},
            "new_params": {"bandwidth_bins": new_bw,
                           "harmonic_orders": list(new_orders)},
            "affected_frequency_bin_count": int(len(changed_components)),
            "affected_frequency_bins": changed_components[:200],
            "affected_frequency_bins_truncated": len(changed_components) > 200,
            "delta_image_stats": {
                "max_abs_gray": float(np.abs(delta_image).max()),
                "rms_gray": float(np.sqrt((delta_image ** 2).mean())),
                "p99_abs_gray": float(np.percentile(np.abs(delta_image), 99)),
            },
            "affected_image_pixels_above_eps": int(changed_pixels.shape[0]),
            "change_bbox_yx_minmax": bbox,
            "pixel_comparison_float": {
                "max_abs_diff": max_diff,
                "tolerance": float_tol,
                "mismatch_pixel_count": int(len(mismatch_coords)),
                "consistent": bool(max_diff <= float_tol),
                "worst_locations": worst_locations,
            },
            "pixel_comparison_uint8": {
                "max_abs_diff": int(u8_diff.max()) if u8_diff.size else 0,
                "changed_pixel_count": int((u8_diff > 0).sum()),
                "identical": bool(np.array_equal(local_u8, full_u8)),
            },
            "_local_float": local_result,
            "_full_float": full_result,
            "_delta": delta_image,
            "_local_u8": local_u8,
            "_full_u8": full_u8,
        }

        self.mask = new_mask
        self.centers = new_centers
        self.coverages = new_coverages
        self.destriped = full_result
        self.bandwidth = new_bw
        self.harmonic_orders = tuple(new_orders)
        self.scenario_log.append({k: v for k, v in result.items()
                                  if not k.startswith("_")})
        return result
