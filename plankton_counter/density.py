"""单位体积密度换算、误差区间与按水层/类别的汇总。

折算链（全部在结果中保留中间量）：
  视野面积 A(mm^2) × 计数池深度 d(mm) = 视野计数体积 V_f(mm^3)=V_f(mL)
  沉降浓缩倍数 C = 原水样体积 / 浓缩液体积
  该视野个体来自的原水样等效体积 V_eq = V_count × C (mL)
  密度 ρ(ind/L) = N / V_eq(mL) × 1000
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import CLASS_KEYS, CLASS_NAMES_ZH
from .config import Config
from .detector import Detection, FieldDetection
from .records import FieldRecord

CANDIDATE_PROB_MIN = 0.15


@dataclass
class FieldDensity:
    field_id: str
    depth_m: float
    field_area_mm2: float
    chamber_depth_mm: float
    derived_field_volume_ml: float
    count_volume_ml: float
    concentration_factor: float
    equiv_volume_ml: float
    volume_consistent: bool
    class_counts: dict[str, int]
    class_density: dict[str, float]
    poisson_low_density: dict[str, float]
    poisson_high_density: dict[str, float]
    review_low_count: dict[str, int]
    review_high_count: dict[str, int]
    review_low_density: dict[str, float]
    review_high_density: dict[str, float]
    total_count: int = 0
    total_density: float = 0.0

    def density_row(self) -> dict:
        row = {
            "field_id": self.field_id,
            "depth_m": self.depth_m,
            "field_area_mm2": round(self.field_area_mm2, 4),
            "chamber_depth_mm": round(self.chamber_depth_mm, 3),
            "derived_field_volume_ml": f"{self.derived_field_volume_ml:.6f}",
            "count_volume_ml": f"{self.count_volume_ml:.6f}",
            "concentration_factor": self.concentration_factor,
            "equiv_original_volume_ml": f"{self.equiv_volume_ml:.6f}",
            "volume_check_ok": self.volume_consistent,
            "total_count": self.total_count,
            "total_density_ind_L": round(self.total_density, 2),
        }
        for cls in CLASS_KEYS:
            zh = CLASS_NAMES_ZH[cls]
            row[f"count_{cls}"] = self.class_counts[cls]
            row[f"density_{cls}_ind_L"] = round(self.class_density[cls], 2)
            row[f"poisson_low_{cls}"] = round(self.poisson_low_density[cls], 2)
            row[f"poisson_high_{cls}"] = round(self.poisson_high_density[cls], 2)
            row[f"review_low_{cls}"] = round(self.review_low_density[cls], 2)
            row[f"review_high_{cls}"] = round(self.review_high_density[cls], 2)
        return row


def _candidate_classes(det: Detection) -> list[str]:
    candidates = {cls for cls in CLASS_KEYS if det.shape_prob.get(cls, 0.0) >= CANDIDATE_PROB_MIN}
    candidates.add(det.class_key)
    return [cls for cls in CLASS_KEYS if cls in candidates]


def compute_field_density(
    record: FieldRecord,
    detections: list[Detection],
    config: Config | None = None,
) -> FieldDensity:
    config = config or Config()
    derived_volume = record.field_area_mm2 * record.chamber_depth_mm / 1000.0
    count_volume = record.count_volume_ml
    volume_tolerance = max(1e-6, 0.02 * max(count_volume, derived_volume))
    volume_consistent = abs(derived_volume - count_volume) <= volume_tolerance

    equiv_volume = count_volume * record.concentration_factor
    scale = 1000.0 / max(1e-12, equiv_volume)
    z = config.poisson_z

    class_counts = {cls: 0 for cls in CLASS_KEYS}
    review_low_count = {cls: 0 for cls in CLASS_KEYS}
    review_high_count = {cls: 0 for cls in CLASS_KEYS}

    for det in detections:
        class_counts[det.class_key] += 1
        candidate_set = set(_candidate_classes(det))
        if not det.review:
            review_low_count[det.class_key] += 1
        for cls in candidate_set:
            review_high_count[cls] += 1

    class_density = {cls: class_counts[cls] * scale for cls in CLASS_KEYS}
    poisson_low = {}
    poisson_high = {}
    for cls, count in class_counts.items():
        margin = z * math.sqrt(count)
        poisson_low[cls] = max(0.0, count - margin) * scale
        poisson_high[cls] = (count + margin) * scale

    review_low_density = {cls: review_low_count[cls] * scale for cls in CLASS_KEYS}
    review_high_density = {cls: review_high_count[cls] * scale for cls in CLASS_KEYS}

    total_count = sum(class_counts.values())
    return FieldDensity(
        field_id=record.field_id,
        depth_m=record.depth_m,
        field_area_mm2=record.field_area_mm2,
        chamber_depth_mm=record.chamber_depth_mm,
        derived_field_volume_ml=derived_volume,
        count_volume_ml=count_volume,
        concentration_factor=record.concentration_factor,
        equiv_volume_ml=equiv_volume,
        volume_consistent=volume_consistent,
        class_counts=class_counts,
        class_density=class_density,
        poisson_low_density=poisson_low,
        poisson_high_density=poisson_high,
        review_low_count=review_low_count,
        review_high_count=review_high_count,
        review_low_density=review_low_density,
        review_high_density=review_high_density,
        total_count=total_count,
        total_density=total_count * scale,
    )


def layer_label(depth_m: float) -> str:
    if abs(depth_m - round(depth_m)) < 1e-9:
        return f"{int(round(depth_m))}m"
    return f"{depth_m:g}m"


def aggregate_layers(
    field_densities: list[FieldDensity],
    kept_field_ids: set[str],
) -> list[dict]:
    """按水层 × 类别汇总：总计数、平均密度、视野间波动、复核不确定区间。"""
    groups: dict[float, list[FieldDensity]] = {}
    for density in field_densities:
        if density.field_id in kept_field_ids:
            groups.setdefault(density.depth_m, []).append(density)

    rows: list[dict] = []
    for depth in sorted(groups):
        fields = sorted(groups[depth], key=lambda item: item.field_id)
        total_equiv_volume = sum(item.equiv_volume_ml for item in fields)
        pooled_scale = 1000.0 / max(1e-12, total_equiv_volume)
        for cls in [*CLASS_KEYS, "ALL"]:
            if cls == "ALL":
                counts = [item.total_count for item in fields]
                total_count = sum(counts)
                mean_density = sum(item.total_density for item in fields) / len(fields)
                densities = [item.total_density for item in fields]
                rev_low = sum(sum(item.review_low_count.values()) for item in fields)
                rev_high = sum(sum(item.review_high_count.values()) for item in fields)
            else:
                counts = [item.class_counts[cls] for item in fields]
                total_count = sum(counts)
                mean_density = sum(item.class_density[cls] for item in fields) / len(fields)
                densities = [item.class_density[cls] for item in fields]
                rev_low = sum(item.review_low_count[cls] for item in fields)
                rev_high = sum(item.review_high_count[cls] for item in fields)

            density_min = min(densities) if densities else 0.0
            density_max = max(densities) if densities else 0.0
            density_std = (
                math.sqrt(sum((value - mean_density) ** 2 for value in densities) / len(densities))
                if densities else 0.0
            )
            rows.append({
                "layer": layer_label(depth),
                "depth_m": depth,
                "class": cls,
                "class_zh": "全部类别" if cls == "ALL" else CLASS_NAMES_ZH[cls],
                "num_fields": len(fields),
                "total_count": total_count,
                "mean_field_density_ind_L": round(mean_density, 2),
                "pooled_density_ind_L": round(total_count * pooled_scale, 2),
                "field_density_min_ind_L": round(density_min, 2),
                "field_density_max_ind_L": round(density_max, 2),
                "field_density_std_ind_L": round(density_std, 2),
                "poisson_ci_low_ind_L": round(
                    max(0.0, total_count - 1.96 * math.sqrt(total_count)) * pooled_scale, 2
                ),
                "poisson_ci_high_ind_L": round(
                    (total_count + 1.96 * math.sqrt(total_count)) * pooled_scale, 2
                ),
                "review_interval_low_ind_L": round(rev_low * pooled_scale, 2),
                "review_interval_high_ind_L": round(rev_high * pooled_scale, 2),
                "review_low_count": rev_low,
                "review_high_count": rev_high,
            })
    return rows
