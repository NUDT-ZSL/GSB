"""Insertion-direction-aware crown measurements.

The crown is represented as sampled axial contour columns.  For a direction
``d = (dx, dy, dz)``, each sample is projected along the insertion plane:

    r_eff(h, theta) = r(h, theta) - h * (dx*cos(theta) + dy*sin(theta)) / dz

The projection is deterministic, uses integer micrometres at the boundary, and
is intentionally reported together with the raw contour so that every number
can be re-checked by hand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .util import clamp, rounded


@dataclass
class AspectMeasurement:
    aspect: str
    angle_deg: float
    height_of_contour_um: int
    contour_radius_um: float
    undercut_depth_um: int
    axial_convergence_deg: float
    effective_stations: list[dict[str, float]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "aspect": self.aspect,
            "angle_deg": self.angle_deg,
            "height_of_contour_um": self.height_of_contour_um,
            "contour_radius_um": rounded(self.contour_radius_um, 3),
            "undercut_depth_um": self.undercut_depth_um,
            "axial_convergence_deg": self.axial_convergence_deg,
        }


@dataclass
class ToothMeasurement:
    tooth_id: str
    label: str
    tooth_type: str
    crown_height_um: int
    undercut_depth_um: int
    axial_convergence_deg: float
    height_of_contour_um: int
    governing_aspect: str
    aspects: dict[str, AspectMeasurement]
    insertion_direction: tuple[float, float, float]
    preparation: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tooth_id": self.tooth_id,
            "label": self.label,
            "tooth_type": self.tooth_type,
            "crown_height_um": self.crown_height_um,
            "undercut_depth_um": self.undercut_depth_um,
            "axial_convergence_deg": self.axial_convergence_deg,
            "height_of_contour_um": self.height_of_contour_um,
            "governing_aspect": self.governing_aspect,
            "aspects": [
                self.aspects[name].to_dict()
                for name in sorted(self.aspects)
            ],
            "preparation": dict(self.preparation),
            "insertion_basis": {
                "direction": [rounded(value, 9) for value in self.insertion_direction],
                "projection": "r_eff(h,theta)=r(h,theta)-h*(dx*cos(theta)+dy*sin(theta))/dz",
                "undercut": "高度轮廓以下各采样点的最大径向退缩",
                "convergence": "2*atan(max(0,-(r_top-r_base)/crown_height))，取各轴面最大值",
                "aggregation": "逐轴面计算后，倒凹与聚合度均取最大值",
            },
        }


def _interpolate_station(
    stations: list[dict[str, float]],
    height_um: float,
) -> float:
    if height_um <= stations[0]["height_um"]:
        return stations[0]["radius_um"]
    if height_um >= stations[-1]["height_um"]:
        return stations[-1]["radius_um"]
    for left, right in zip(stations, stations[1:]):
        if left["height_um"] <= height_um <= right["height_um"]:
            span = right["height_um"] - left["height_um"]
            if span <= 0:
                return left["radius_um"]
            ratio = (height_um - left["height_um"]) / span
            return left["radius_um"] + ratio * (right["radius_um"] - left["radius_um"])
    return stations[-1]["radius_um"]


def _height_of_contour(stations: list[dict[str, float]]) -> int:
    # Ties resolve toward the gingival sample for deterministic contour choice.
    best = max(stations, key=lambda station: station["radius_um"])
    return int(round(best["height_um"]))


def measure_tooth(
    tooth: dict[str, Any],
    preparation: dict[str, Any],
    insertion_direction: tuple[float, float, float],
) -> ToothMeasurement:
    height = tooth["crown_height_um"]
    dx, dy, dz = insertion_direction
    reduction = int(preparation.get("axial_reduction_um", 0))
    convergence_delta = float(preparation.get("convergence_delta_deg", 0.0))
    delta_radius_per_height = math.tan(math.radians(convergence_delta) / 2.0)
    aspects: dict[str, AspectMeasurement] = {}

    for profile in tooth["surface_profiles"]:
        theta = math.radians(float(profile["angle_deg"]))
        radial_tilt = dx * math.cos(theta) + dy * math.sin(theta)
        original = [
            {
                "height_um": float(station["height_um"]),
                "radius_um": float(station["radius_um"]),
            }
            for station in profile["stations"]
        ]
        original_contour_height = _height_of_contour(original)

        effective: list[dict[str, float]] = []
        for station in original:
            station_height = station["height_um"]
            radius = station["radius_um"]
            if original_contour_height > 0 and station_height <= original_contour_height:
                # Preparing the axial wall removes the prominence of the height
                # of contour; the effect is strongest at the contour itself.
                reduction_weight = station_height / original_contour_height
                radius -= reduction * reduction_weight
            elif original_contour_height == 0:
                radius -= reduction
            radius -= station_height * delta_radius_per_height
            radius -= station_height * radial_tilt / dz
            effective.append(
                {
                    "height_um": station_height,
                    "radius_um": max(1.0, radius),
                }
            )

        contour_height = _height_of_contour(effective)
        contour_radius = _interpolate_station(effective, contour_height)
        undercut = max(
            (
                contour_radius - station["radius_um"]
                for station in effective
                if station["height_um"] <= contour_height
            ),
            default=0.0,
        )
        undercut = max(0.0, undercut)
        slope = (effective[-1]["radius_um"] - effective[0]["radius_um"]) / max(1, height)
        convergence = math.degrees(2.0 * math.atan(max(0.0, -slope)))
        aspects[profile["aspect"]] = AspectMeasurement(
            aspect=profile["aspect"],
            angle_deg=float(profile["angle_deg"]),
            height_of_contour_um=contour_height,
            contour_radius_um=contour_radius,
            undercut_depth_um=int(round(undercut)),
            axial_convergence_deg=rounded(convergence),
            effective_stations=effective,
        )

    governing = max(
        aspects.values(),
        key=lambda aspect: (aspect.undercut_depth_um, aspect.aspect),
    )
    maximum_convergence = max(
        aspect.axial_convergence_deg for aspect in aspects.values()
    )
    return ToothMeasurement(
        tooth_id=tooth["id"],
        label=tooth["label"],
        tooth_type=tooth["tooth_type"],
        crown_height_um=height,
        undercut_depth_um=governing.undercut_depth_um,
        axial_convergence_deg=rounded(maximum_convergence),
        height_of_contour_um=governing.height_of_contour_um,
        governing_aspect=governing.aspect,
        aspects=aspects,
        insertion_direction=insertion_direction,
        preparation={
            "axial_reduction_um": reduction,
            "convergence_delta_deg": rounded(convergence_delta),
        },
    )


def engaged_undercut_um(
    measurement: ToothMeasurement,
    aspect: str,
    tip_height_um: int,
) -> int:
    profile = measurement.aspects[aspect]
    if tip_height_um > profile.height_of_contour_um:
        return 0
    tip_radius = _interpolate_station(profile.effective_stations, float(tip_height_um))
    return max(0, int(round(profile.contour_radius_um - tip_radius)))


def radius_at(
    measurement: ToothMeasurement,
    aspect: str,
    height_um: float,
) -> float:
    return _interpolate_station(measurement.aspects[aspect].effective_stations, height_um)


def retention_force_mn(
    arm_length_um: int,
    undercut_um: int,
    convergence_deg: float,
    coefficient: int,
) -> int:
    """Return integer millinewtons using a transparent integer conversion."""
    cosine_permille = int(
        round(clamp(math.cos(math.radians(convergence_deg)), 0.0, 1.0) * 1000)
    )
    numerator = arm_length_um * undercut_um * cosine_permille * coefficient
    return numerator // 1_000_000
