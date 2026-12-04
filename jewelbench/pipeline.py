"""端到端处理台流水线，支持基于依赖关系的局部重算与全量一致性校验。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .alpha import accumulate_alpha, estimate_coverage
from .composite import composite
from .config import Config
from .flatfield import FlatFieldResult, flatfield_correct
from .generator import Sample, generate_sample
from .geometry import bbox_of, dilate
from .masks import MaskReport, build_masks
from .seam import SeamResult, analyze_seams


@dataclass
class FocusResult:
    flat: FlatFieldResult
    alpha_result: object
    composite_result: object
    seam: SeamResult


@dataclass
class PipelineResult:
    sample: Sample
    masks: MaskReport
    focus_results: list
    composites: np.ndarray           # (F,H,W,3) uint8
    misordered: np.ndarray
    diagnostic_bbox: tuple


class Pipeline:
    """带缓存的流水线。掩码/增益修改后仅重算受影响焦面与像素邻域。"""

    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.sample = generate_sample(self.cfg)
        self.masks = build_masks(self.sample)
        self._cache: dict[int, FocusResult] = {}
        # 依赖标记：哪些焦面受掩码/增益影响（本台所有焦面共享同一组 2D 掩码与暗角参数）
        self._dirty_focus = set(range(self.cfg.n_focus))
        self._dirty_pixel_bbox = None

    # ---- 单焦面处理 ----
    def _process_focus(self, k: int) -> FocusResult:
        sample = self.sample
        image = sample.images[k]
        valid = sample.facet_mask | sample.bezel_mask
        flat = flatfield_correct(
            image, self.cfg, valid, sample.gain_truth_peak
        )
        coverage, _ = estimate_coverage(sample, flat.corrected)
        alpha_result = accumulate_alpha(sample, coverage)
        comp = composite(sample, flat.corrected, alpha_result.alpha)
        seam = analyze_seams(
            sample, comp.composite, comp.alpha_effective,
            coverage, flat.gain_field,
        )
        return FocusResult(flat, alpha_result, comp, seam)

    def run_full(self) -> PipelineResult:
        self._cache = {}
        for k in range(self.cfg.n_focus):
            self._cache[k] = self._process_focus(k)
        return self._collect()

    # ---- 局部重算 ----
    def mark_mask_changed(self, extra_mask: np.ndarray | None = None,
                          focus_range: range | None = None):
        """重绘掩码被修改：默认影响全部焦面，传入 focus_range 则只标记该焦面区间。"""
        affected = self.sample.repaint_mask.copy()
        if extra_mask is not None:
            affected |= extra_mask
        neighborhood = dilate(affected, self.cfg.neighborhood)
        self._dirty_pixel_bbox = bbox_of(neighborhood)
        focus = range(self.cfg.n_focus) if focus_range is None else focus_range
        self._dirty_focus = set(focus)

    def mark_gain_changed(self, focus_range: range | None = None):
        """暗角增益参数被修改：默认所有焦面失效，传入 focus_range 则只标记该区间。"""
        self._dirty_pixel_bbox = (0, self.cfg.height, 0, self.cfg.width)
        focus = range(self.cfg.n_focus) if focus_range is None else focus_range
        self._dirty_focus = set(focus)

    def run_incremental(self) -> tuple[PipelineResult, dict]:
        """只重算脏焦面，其余沿用缓存；返回结果与重算说明。"""
        recomputed = sorted(self._dirty_focus)
        for k in recomputed:
            self._cache[k] = self._process_focus(k)
        info = {
            "recomputed_focus": recomputed,
            "reused_focus": [k for k in range(self.cfg.n_focus) if k not in self._dirty_focus],
            "dirty_pixel_bbox": self._dirty_pixel_bbox,
        }
        self._dirty_focus.clear()
        self._dirty_pixel_bbox = None
        return self._collect(), info

    # ---- 全量 vs 局部一致性 ----
    def verify_incremental(self) -> dict:
        """重新全量计算并与当前缓存逐像素比对。"""
        full_cache = {k: self._process_focus(k) for k in range(self.cfg.n_focus)}
        first_diff = None
        per_focus = []
        for k in range(self.cfg.n_focus):
            a = self._cache[k].composite_result.composite.astype(np.int16)
            b = full_cache[k].composite_result.composite.astype(np.int16)
            mismatch = np.argwhere(a != b)
            consistent = mismatch.size == 0
            if not consistent and first_diff is None:
                y, x, c = mismatch[0]
                first_diff = (int(k), int(y), int(x), int(c))
            per_focus.append({
                "focus": k,
                "consistent": bool(consistent),
                "n_diff_pixels": int(mismatch.shape[0]),
            })
        return {
            "all_consistent": all(item["consistent"] for item in per_focus),
            "first_diff": first_diff,
            "per_focus": per_focus,
        }

    def _collect(self) -> PipelineResult:
        ordered = [self._cache[k] for k in range(self.cfg.n_focus)]
        composites = np.stack([r.composite_result.composite for r in ordered], axis=0)
        misordered = np.stack(
            [r.composite_result.misordered_composite for r in ordered], axis=0
        )
        diag_region = self.sample.repaint_mask | self.sample.seam_mask
        return PipelineResult(
            sample=self.sample,
            masks=self.masks,
            focus_results=ordered,
            composites=composites,
            misordered=misordered,
            diagnostic_bbox=bbox_of(diag_region),
        )
