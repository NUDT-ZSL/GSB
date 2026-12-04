"""Frame pipeline, incremental cache and full-recompute verification."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, Mapping

import numpy as np

from .hierarchy import PaletteResult, build_skinning_palette
from .metrics import (
    CollapseMetrics,
    DQSComparison,
    RingRatioSet,
    classify_collapse,
    compare_with_dqs,
    compute_ring_ratios,
    twist_region_mask,
)
from .model import FramePose, PuppetSample
from .skinning import SkinResult, dual_quaternion_skin, linear_blend_skin
from .weights import (
    WeightNormalizationResult,
    normalize_weight_table,
    strict_degenerate_exclusion,
)


@dataclass
class FrameAnalysis:
    frame_index: int
    pose_signature: str
    pose: FramePose
    palette: PaletteResult
    lbs: SkinResult
    dqs: SkinResult
    lbs_ratios: RingRatioSet
    dqs_ratios: RingRatioSet
    metrics: CollapseMetrics
    comparison: DQSComparison

    def diagnostics(self) -> dict[str, object]:
        return {
            "frame_index": int(self.frame_index),
            "label": self.pose.label,
            "twist_angle_deg": float(self.pose.twist_angle_deg),
            "pose_signature": self.pose_signature,
            "twist_active": bool(self.metrics.twist_active),
            "twist_region_count": int(np.count_nonzero(self.metrics.twist_region_mask)),
            "collapse_count": len(self.metrics.collapsed_vertices),
            "collapsed_vertices": list(self.metrics.collapsed_vertices),
            "max_collapse_ratio": float(self.metrics.max_collapse_ratio),
            "max_twist_region_collapse_ratio": float(
                self.metrics.max_twist_region_collapse_ratio
            ),
            "min_volume_ratio": float(self.metrics.min_volume_ratio),
            "min_perimeter_ratio": float(self.metrics.min_perimeter_ratio),
            "dqs": {
                "positive_improvement_count": int(self.comparison.positive_count),
                "negative_improvement_count": int(self.comparison.negative_count),
                "zero_improvement_count": int(self.comparison.zero_count),
                "mean_position_deviation": float(self.comparison.mean_position_deviation),
                "max_position_deviation": float(self.comparison.max_position_deviation),
                "mean_volume_improvement": float(self.comparison.mean_volume_improvement),
                "max_volume_improvement": float(self.comparison.max_volume_improvement),
                "min_volume_improvement": float(self.comparison.min_volume_improvement),
                "dqs_min_volume_ratio": float(self.comparison.dqs_min_volume_ratio),
                "dqs_min_perimeter_ratio": float(self.comparison.dqs_min_perimeter_ratio),
                "new_outside_bbox_count": int(self.comparison.new_outside_count),
                "new_outside_bbox_vertices": [
                    int(i) for i in np.flatnonzero(self.comparison.new_outside_bbox)
                ],
            },
        }


def _pose_signature(pose: FramePose) -> str:
    digest = hashlib.sha256()
    digest.update(f"{float(pose.twist_angle_deg):.17g}".encode("utf-8"))
    for bone in sorted(pose.rotations):
        digest.update(bone.encode("utf-8"))
        digest.update(np.asarray(pose.rotations[bone], dtype=float).tobytes())
    for bone in sorted(pose.translations):
        digest.update(bone.encode("utf-8"))
        digest.update(np.asarray(pose.translations[bone], dtype=float).tobytes())
    return digest.hexdigest()[:24]


class AnalysisPipeline:
    def __init__(
        self,
        sample: PuppetSample,
        collapse_threshold: float = 0.8,
        frames: Iterable[FramePose] | None = None,
        strict_degenerate: bool = False,
    ) -> None:
        self.sample = sample
        self.collapse_threshold = float(collapse_threshold)
        if not 0.0 <= self.collapse_threshold <= 1.0:
            raise ValueError("collapse_threshold must be in [0, 1]")
        self.frames = [frame.copy() for frame in (frames if frames is not None else sample.frames)]
        fallback_map = {
            name: (info.get("fallback") if isinstance(info, dict) else None)
            for name, info in sample.removed_joints.items()
        }
        self.normalization: WeightNormalizationResult = normalize_weight_table(
            sample.weights,
            sample.bones.keys(),
            fallback_map=fallback_map,
        )
        self.strict_degenerate = bool(strict_degenerate)
        self.deformation_weights = (
            strict_degenerate_exclusion(self.normalization)
            if self.strict_degenerate
            else self.normalization
        )
        self.cache: dict[int, FrameAnalysis] = {}
        self.stats: dict[str, object] = {
            "palette_builds": 0,
            "lbs_evaluations": 0,
            "dqs_evaluations": 0,
            "metric_evaluations": 0,
            "frames_reused": 0,
            "frames_invalidated": 0,
            "frames_recomputed": 0,
            "palette_recomputed_frames": [],
            "deformation_recomputed_frames": [],
            "metric_recomputed_frames": [],
        }

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    def _increment(self, key: str, amount: int = 1) -> None:
        self.stats[key] = int(self.stats[key]) + int(amount)

    def _append_stat(self, key: str, frame_index: int) -> None:
        values = self.stats[key]
        assert isinstance(values, list)
        if int(frame_index) not in values:
            values.append(int(frame_index))

    def _compute_frame(self, frame_index: int) -> FrameAnalysis:
        frame = self.frames[int(frame_index)]
        palette = build_skinning_palette(self.sample.bones, frame, self.sample.inverse_bind)
        if not palette.ok:
            raise ValueError(f"{palette.code}: {palette.message}")
        lbs = linear_blend_skin(
            self.sample.vertices,
            self.sample.bind_normals,
            self.deformation_weights,
            palette,
        )
        dqs = dual_quaternion_skin(
            self.sample.vertices,
            self.sample.bind_normals,
            self.deformation_weights,
            palette,
        )
        lbs_ratios = compute_ring_ratios(lbs.positions, self.sample.vertices, self.sample.rings)
        region = twist_region_mask(
            self.normalization.normalized_weights,
            self.sample.twist_pair,
            self.normalization.metrics_eligible,
        )
        metrics = classify_collapse(
            lbs_ratios,
            region,
            self.collapse_threshold,
            frame.twist_angle_deg,
        )
        dqs_ratios = compute_ring_ratios(dqs.positions, self.sample.vertices, self.sample.rings)
        comparison = compare_with_dqs(
            lbs.positions,
            dqs.positions,
            metrics,
            dqs_ratios,
            self.sample.vertices,
        )
        analysis = FrameAnalysis(
            frame_index=int(frame_index),
            pose_signature=_pose_signature(frame),
            pose=frame.copy(),
            palette=palette,
            lbs=lbs,
            dqs=dqs,
            lbs_ratios=lbs_ratios,
            dqs_ratios=dqs_ratios,
            metrics=metrics,
            comparison=comparison,
        )
        self._increment("palette_builds")
        self._increment("lbs_evaluations")
        self._increment("dqs_evaluations")
        self._increment("metric_evaluations")
        self._increment("frames_recomputed")
        self._append_stat("palette_recomputed_frames", frame_index)
        self._append_stat("deformation_recomputed_frames", frame_index)
        self._append_stat("metric_recomputed_frames", frame_index)
        self.cache[int(frame_index)] = analysis
        return analysis

    def ensure_all(self) -> dict[int, FrameAnalysis]:
        for frame_index in range(self.frame_count):
            if frame_index in self.cache:
                self._increment("frames_reused")
                continue
            self._compute_frame(frame_index)
        return self.cache

    def update_pose(
        self,
        frame_index: int,
        rotations: Mapping[str, np.ndarray] | None = None,
        translations: Mapping[str, np.ndarray] | None = None,
        label: str | None = None,
        twist_angle_deg: float | None = None,
    ) -> FrameAnalysis:
        idx = int(frame_index)
        if idx < 0 or idx >= self.frame_count:
            raise IndexError("frame_index out of range")
        old = self.frames[idx]
        new = old.copy()
        if rotations:
            for bone, q in rotations.items():
                new.rotations[str(bone)] = np.asarray(q, dtype=float).reshape(4)
        if translations:
            for bone, t in translations.items():
                new.translations[str(bone)] = np.asarray(t, dtype=float).reshape(3)
        if label is not None:
            new.label = str(label)
        if twist_angle_deg is not None:
            new.twist_angle_deg = float(twist_angle_deg)
        old_signature = _pose_signature(old)
        new_signature = _pose_signature(new)
        if new_signature == old_signature:
            if idx in self.cache:
                self._increment("frames_reused")
                return self.cache[idx]
            return self._compute_frame(idx)

        self.frames[idx] = new
        if idx in self.cache:
            del self.cache[idx]
        self._increment("frames_invalidated")
        return self._compute_frame(idx)

    def update_poses(
        self,
        frame_indices: Iterable[int],
        rotations_by_frame: Mapping[int, Mapping[str, np.ndarray]] | None = None,
        translations_by_frame: Mapping[int, Mapping[str, np.ndarray]] | None = None,
    ) -> list[int]:
        before_ids = {idx: id(analysis) for idx, analysis in self.cache.items()}
        affected: list[int] = []
        for idx in frame_indices:
            analysis = self.update_pose(
                int(idx),
                rotations=(rotations_by_frame or {}).get(int(idx)),
                translations=(translations_by_frame or {}).get(int(idx)),
            )
            if int(idx) not in before_ids or id(analysis) != before_ids.get(int(idx)):
                affected.append(int(idx))
        return affected

    def set_threshold(self, collapse_threshold: float) -> None:
        new_threshold = float(collapse_threshold)
        if not 0.0 <= new_threshold <= 1.0:
            raise ValueError("collapse_threshold must be in [0, 1]")
        if abs(new_threshold - self.collapse_threshold) < 1e-15:
            return
        self.collapse_threshold = new_threshold
        for idx, analysis in list(self.cache.items()):
            region = twist_region_mask(
                self.normalization.normalized_weights,
                self.sample.twist_pair,
                self.normalization.metrics_eligible,
            )
            metrics = classify_collapse(
                analysis.lbs_ratios,
                region,
                self.collapse_threshold,
                analysis.pose.twist_angle_deg,
            )
            comparison = compare_with_dqs(
                analysis.lbs.positions,
                analysis.dqs.positions,
                metrics,
                analysis.dqs_ratios,
                self.sample.vertices,
            )
            analysis.metrics = metrics
            analysis.comparison = comparison
            self._increment("metric_evaluations")
            self._append_stat("metric_recomputed_frames", idx)

    def verify_against_full_recompute(self) -> dict[str, object]:
        self.ensure_all()
        reference = AnalysisPipeline(
            self.sample,
            self.collapse_threshold,
            frames=[frame.copy() for frame in self.frames],
            strict_degenerate=self.strict_degenerate,
        )
        reference.ensure_all()

        max_lbs = 0.0
        max_dqs = 0.0
        max_lbs_normals = 0.0
        max_dqs_normals = 0.0
        bitwise_lbs = True
        bitwise_dqs = True
        collapse_equal = True
        volume_equal = True
        compared_frames: list[int] = []
        for idx in range(self.frame_count):
            left = self.cache[idx]
            right = reference.cache[idx]
            compared_frames.append(idx)
            diff_lbs = np.abs(left.lbs.positions - right.lbs.positions)
            diff_dqs = np.abs(left.dqs.positions - right.dqs.positions)
            diff_lbs_n = np.abs(left.lbs.normals - right.lbs.normals)
            diff_dqs_n = np.abs(left.dqs.normals - right.dqs.normals)
            max_lbs = max(max_lbs, float(np.max(diff_lbs)))
            max_dqs = max(max_dqs, float(np.max(diff_dqs)))
            max_lbs_normals = max(max_lbs_normals, float(np.max(diff_lbs_n)))
            max_dqs_normals = max(max_dqs_normals, float(np.max(diff_dqs_n)))
            bitwise_lbs = bitwise_lbs and bool(np.array_equal(left.lbs.positions, right.lbs.positions))
            bitwise_dqs = bitwise_dqs and bool(np.array_equal(left.dqs.positions, right.dqs.positions))
            collapse_equal = collapse_equal and bool(
                np.array_equal(left.metrics.collapse_mask, right.metrics.collapse_mask)
            )
            volume_equal = volume_equal and bool(
                np.array_equal(left.metrics.volume_ratio, right.metrics.volume_ratio)
            )

        return {
            "ok": bool(
                max_lbs == 0.0
                and max_dqs == 0.0
                and max_lbs_normals == 0.0
                and max_dqs_normals == 0.0
                and bitwise_lbs
                and bitwise_dqs
                and collapse_equal
                and volume_equal
            ),
            "compared_frames": compared_frames,
            "max_lbs_position_error": max_lbs,
            "max_dqs_position_error": max_dqs,
            "max_lbs_normal_error": max_lbs_normals,
            "max_dqs_normal_error": max_dqs_normals,
            "bitwise_lbs_positions_equal": bitwise_lbs,
            "bitwise_dqs_positions_equal": bitwise_dqs,
            "collapse_masks_equal": collapse_equal,
            "volume_ratios_equal": volume_equal,
            "threshold": self.collapse_threshold,
        }

    def stats_snapshot(self) -> dict[str, object]:
        snapshot: dict[str, object] = {}
        for key, value in self.stats.items():
            if isinstance(value, list):
                snapshot[key] = list(value)
            else:
                snapshot[key] = int(value)
        snapshot["cached_frames"] = sorted(self.cache)
        snapshot["frame_count"] = self.frame_count
        snapshot["collapse_threshold"] = self.collapse_threshold
        return snapshot

    def reset_run_counters(self) -> None:
        for key in (
            "palette_builds",
            "lbs_evaluations",
            "dqs_evaluations",
            "metric_evaluations",
            "frames_reused",
            "frames_invalidated",
            "frames_recomputed",
        ):
            self.stats[key] = 0
        for key in (
            "palette_recomputed_frames",
            "deformation_recomputed_frames",
            "metric_recomputed_frames",
        ):
            self.stats[key] = []

