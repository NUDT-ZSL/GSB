"""带分区依赖缓存的局部重算工作台核心。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .analysis import (
    AnalysisConfig,
    _as_linear_rgb,
    analyze_region_only,
    analyze_sample,
    region_median_area,
    thickness_map_for,
)
from .models import (
    LIGHT_NAMES,
    GeneratedSample,
    SampleInput,
)


@dataclass
class VerificationResult:
    ok: bool
    first_mismatch: tuple[int, int] | None = None
    mismatch_region: int | None = None
    message: str = ""
    differing_pixels: int = 0
    differing_region_results: tuple[int, ...] = ()

    @property
    def coordinate_text(self) -> str:
        if self.first_mismatch is None:
            return "-"
        return f"(x={self.first_mismatch[0]}, y={self.first_mismatch[1]})"


@dataclass
class RecomputeEvent:
    action: str
    regions: tuple[int, ...]
    verification_ok: bool
    detail: str


class WorkbenchSession:
    """一个试片的分析与增量更新会话。"""

    def __init__(
        self,
        sample: SampleInput,
        config: AnalysisConfig | None = None,
    ) -> None:
        self.sample = sample
        self.config = config or AnalysisConfig()
        self.analysis, self.artifacts = analyze_sample(sample, self.config)
        self.events: list[RecomputeEvent] = []
        self.last_verification: VerificationResult | None = None
        self._version = 0

    @classmethod
    def from_generated(
        cls,
        generated: GeneratedSample,
        config: AnalysisConfig | None = None,
    ) -> "WorkbenchSession":
        recipes = {spec.id: np.asarray(spec.design_lab, dtype=np.float64) for spec in generated.region_specs}
        names = {spec.id: spec.name for spec in generated.region_specs}
        sample = SampleInput(
            sample_id=generated.sample_id,
            images_srgb=generated.image_dict(),
            object_mask=generated.object_mask.copy(),
            region_mask=generated.region_mask.copy(),
            recipes=recipes,
            region_names=names,
        )
        return cls(sample, config)

    @property
    def region_ids(self) -> list[int]:
        return sorted(self.analysis.region_results)

    def update_recipe(
        self,
        region_id: int,
        recipe_lab: Iterable[float],
        verify: bool = True,
    ) -> VerificationResult | None:
        self._validate_region(region_id)
        recipe = np.asarray(list(recipe_lab), dtype=np.float64)
        if recipe.shape != (3,) or not np.all(np.isfinite(recipe)):
            raise ValueError("配方参考色必须是 3 个有限数值（L*, a*, b*）。")
        if not (0.0 <= recipe[0] <= 100.0):
            raise ValueError("配方 L* 必须在 0–100 范围内。")
        previous = np.asarray(self.sample.recipes[region_id], dtype=np.float64).copy()
        self.sample.recipes[region_id] = recipe
        try:
            self._recompute_regions((region_id,), "修改配方参考色")
        except Exception:
            self.sample.recipes[region_id] = previous
            raise
        if verify:
            self.last_verification = self._verify_against_full()
            self.events[-1].verification_ok = self.last_verification.ok
        return self.last_verification if verify else None

    def replace_region_images(
        self,
        region_id: int,
        new_images: dict[str, np.ndarray],
        verify: bool = True,
    ) -> VerificationResult | None:
        """用补拍图替换指定分区；补拍图在分区外的像素会被忽略。"""
        self._validate_region(region_id)
        shape = self.analysis.shape
        validated: dict[str, np.ndarray] = {}
        for name in LIGHT_NAMES:
            if name not in new_images:
                raise ValueError(f"补拍缺少{LIGHT_LABEL(name)}图。")
            image = np.asarray(new_images[name])
            if image.ndim == 2:
                image = np.repeat(image[:, :, None], 3, axis=2)
            if image.ndim != 3 or image.shape[2] not in (3, 4):
                raise ValueError(f"{LIGHT_LABEL(name)}补拍图必须为 RGB/RGBA 图像。")
            image = image[:, :, :3]
            if image.shape[:2] != shape:
                raise ValueError(
                    f"{LIGHT_LABEL(name)}补拍图尺寸 {image.shape[1]}×{image.shape[0]} "
                    f"与原图 {shape[1]}×{shape[0]} 不符。"
                )
            if image.dtype != np.uint8:
                image = np.rint(np.clip(image.astype(np.float64), 0.0, 255.0)).astype(np.uint8)
            validated[name] = image

        region = self.analysis.region_mask == region_id
        for name in LIGHT_NAMES:
            merged = np.asarray(self.sample.images_srgb[name]).copy()
            merged[region] = validated[name][region]
            self.sample.images_srgb[name] = merged

            new_linear = _as_linear_rgb(validated[name])
            gain = self.analysis.gains[name]
            self.analysis.corrected_linear[name][region] = new_linear[region] * gain[None, :]
            corrected = np.clip(
                self.analysis.corrected_linear[name][region],
                0.0,
                1.0,
            )
            srgb = np.where(
                corrected <= 0.0031308,
                corrected * 12.92,
                1.055 * corrected ** (1.0 / 2.4) - 0.055,
            )
            self.analysis.corrected_srgb8[name][region] = np.rint(srgb * 255.0).astype(np.uint8)

        self._recompute_regions((region_id,), "单分区补拍替换")
        if verify:
            self.last_verification = self._verify_against_full()
            self.events[-1].verification_ok = self.last_verification.ok
        return self.last_verification if verify else None

    def replace_sample_images(
        self,
        new_images: dict[str, np.ndarray],
        verify: bool = True,
    ) -> VerificationResult | None:
        """整试片换图时，所有分区失效；其他 WorkbenchSession 不受影响。"""
        shape = self.analysis.shape
        validated: dict[str, np.ndarray] = {}
        for name in LIGHT_NAMES:
            if name not in new_images:
                raise ValueError(f"整试片替换缺少{LIGHT_LABEL(name)}图。")
            image = np.asarray(new_images[name])
            if image.ndim == 2:
                image = np.repeat(image[:, :, None], 3, axis=2)
            if image.ndim != 3 or image.shape[2] not in (3, 4):
                raise ValueError(f"{LIGHT_LABEL(name)}图必须为 RGB/RGBA 图像。")
            image = image[:, :, :3]
            if image.shape[:2] != shape:
                raise ValueError(
                    f"{LIGHT_LABEL(name)}图尺寸 {image.shape[1]}×{image.shape[0]} "
                    f"与原图 {shape[1]}×{shape[0]} 不符。"
                )
            if image.dtype != np.uint8:
                image = np.rint(np.clip(image.astype(np.float64), 0.0, 255.0)).astype(np.uint8)
            validated[name] = image

        self.sample.images_srgb = {name: validated[name].copy() for name in LIGHT_NAMES}
        self.analysis, self.artifacts = analyze_sample(self.sample, self.config)
        self._version += 1
        self.analysis.timestamp_token = f"v{self._version}"
        verification = (
            self._verify_against_full(compare_region_objects=True)
            if verify
            else VerificationResult(ok=True, message="整试片换图已全量重算。")
        )
        self.events.append(
            RecomputeEvent(
                "整试片换图",
                tuple(self.region_ids),
                verification.ok,
                "三光源与全部分区重算。",
            )
        )
        self.last_verification = verification
        return verification if verify else None

    def _validate_region(self, region_id: int) -> None:
        if region_id not in self.analysis.region_results:
            raise ValueError(f"未知釉色分区：{region_id}。")

    def _recompute_regions(self, region_ids: tuple[int, ...], action: str) -> tuple[int, ...]:
        self._version += 1
        median_area = region_median_area(self.analysis.region_mask)
        thickness = thickness_map_for(self.analysis.region_mask)
        corrected = self.analysis.corrected_linear
        unified_base = np.median(
            np.stack([corrected[name] for name in LIGHT_NAMES], axis=0),
            axis=0,
        )

        for region_id in region_ids:
            result, artifact, warnings = analyze_region_only(
                region_id,
                self.sample,
                corrected,
                unified_base,
                thickness,
                median_area,
                self.config,
            )
            old = self.analysis.region_results[region_id]
            self.analysis.region_results[region_id] = result
            self.artifacts[region_id] = artifact
            region = self.analysis.region_mask == region_id
            self.analysis.unified_linear[region] = unified_base[region]
            self.analysis.unified_linear[artifact.repair_mask] = artifact.fit_linear[artifact.repair_mask]
            self.analysis.highlight_mask[region] = artifact.highlight_mask[region]
            self.analysis.residual_mask[region] = artifact.residual_mask[region]
            self.analysis.repaired_mask[region] = artifact.repair_mask[region]
            rgb = np.clip(self.analysis.unified_linear[region], 0.0, 1.0)
            srgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1.0 / 2.4) - 0.055)
            self.analysis.unified_srgb8[region] = np.rint(srgb * 255.0).astype(np.uint8)
            if warnings:
                self.analysis.warnings = [
                    warning
                    for warning in self.analysis.warnings
                    if not warning.startswith(f"分区 {region_id} ")
                ]
                self.analysis.warnings.extend(warnings)
            self.events.append(
                RecomputeEvent(
                    action,
                    (region_id,),
                    False,
                    f"仅重算分区 {region_id}；原 ΔE={old.delta_e:.3f}，新 ΔE={result.delta_e:.3f}。",
                )
            )

        self.analysis.timestamp_token = f"v{self._version}"
        return region_ids

    def _verify_against_full(self, compare_region_objects: bool = False) -> VerificationResult:
        full, _ = analyze_sample(self.sample, self.config)
        arrays = [
            ("warm 校正图", self.analysis.corrected_linear["warm"], full.corrected_linear["warm"]),
            ("cool 校正图", self.analysis.corrected_linear["cool"], full.corrected_linear["cool"]),
            ("neutral 校正图", self.analysis.corrected_linear["neutral"], full.corrected_linear["neutral"]),
            ("warm 校正显示图", self.analysis.corrected_srgb8["warm"], full.corrected_srgb8["warm"]),
            ("cool 校正显示图", self.analysis.corrected_srgb8["cool"], full.corrected_srgb8["cool"]),
            ("neutral 校正显示图", self.analysis.corrected_srgb8["neutral"], full.corrected_srgb8["neutral"]),
            ("统一取色图", self.analysis.unified_linear, full.unified_linear),
            ("统一显示图", self.analysis.unified_srgb8, full.unified_srgb8),
            ("反光标记", self.analysis.highlight_mask, full.highlight_mask),
            ("残余反光标记", self.analysis.residual_mask, full.residual_mask),
            ("重建掩码", self.analysis.repaired_mask, full.repaired_mask),
        ]
        any_pixel_diff = np.zeros(self.analysis.shape, dtype=bool)
        for _, local, reference in arrays:
            if local.shape != reference.shape:
                any_pixel_diff[:] = True
                continue
            diff = local != reference
            if diff.ndim == 3:
                diff = np.any(diff, axis=2)
            any_pixel_diff |= diff

        differing = np.argwhere(any_pixel_diff)
        result_diffs: list[int] = []
        if compare_region_objects or differing.size == 0:
            for rid in sorted(self.analysis.region_results):
                local = self.analysis.region_results[rid].to_report_dict()
                reference = full.region_results[rid].to_report_dict()
                if local != reference:
                    result_diffs.append(rid)

        if differing.size:
            y, x = int(differing[0, 0]), int(differing[0, 1])
            region_id = int(full.pixel_region_owner[y, x])
            return VerificationResult(
                ok=False,
                first_mismatch=(x, y),
                mismatch_region=region_id,
                message=(
                    f"局部重算与全量重算不一致：首个分歧像素 (x={x}, y={y})，"
                    f"所属分区 {region_id if region_id else '器型/背景'}。"
                ),
                differing_pixels=int(any_pixel_diff.sum()),
                differing_region_results=tuple(result_diffs),
            )
        if result_diffs:
            rid = result_diffs[0]
            return VerificationResult(
                ok=False,
                mismatch_region=rid,
                message=f"像素一致，但分区 {rid} 的统计结果与全量重算不一致。",
                differing_region_results=tuple(result_diffs),
            )
        return VerificationResult(
            ok=True,
            message="局部重算与全量重算逐像素一致。",
            differing_pixels=0,
        )

    def verify_current(self) -> VerificationResult:
        self.last_verification = self._verify_against_full(compare_region_objects=True)
        return self.last_verification


class WorkbenchStore:
    """多试片会话仓库；单个试片变化不会触发其他试片重算。"""

    def __init__(self) -> None:
        self.sessions: dict[str, WorkbenchSession] = {}

    def add(self, session: WorkbenchSession) -> None:
        sample_id = session.analysis.sample_id
        if sample_id in self.sessions:
            raise ValueError(f"试片 {sample_id} 已存在。")
        self.sessions[sample_id] = session

    def get(self, sample_id: str) -> WorkbenchSession:
        try:
            return self.sessions[sample_id]
        except KeyError as exc:
            raise KeyError(f"未知试片：{sample_id}") from exc

    def update_recipe(
        self,
        sample_id: str,
        region_id: int,
        recipe_lab: Iterable[float],
        verify: bool = True,
    ) -> VerificationResult | None:
        return self.get(sample_id).update_recipe(region_id, recipe_lab, verify=verify)

    def replace_region_images(
        self,
        sample_id: str,
        region_id: int,
        new_images: dict[str, np.ndarray],
        verify: bool = True,
    ) -> VerificationResult | None:
        return self.get(sample_id).replace_region_images(region_id, new_images, verify=verify)

    def replace_sample_images(
        self,
        sample_id: str,
        new_images: dict[str, np.ndarray],
        verify: bool = True,
    ) -> VerificationResult | None:
        return self.get(sample_id).replace_sample_images(new_images, verify=verify)


def LIGHT_LABEL(name: str) -> str:
    return {"warm": "暖光", "cool": "冷光", "neutral": "中性光"}.get(name, name)

