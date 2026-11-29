from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .errors import ErrorRecord, ProjectValidationError


_LENGTH = {"mm": 0.001, "cm": 0.01, "m": 1.0}
_ANGLE = {"deg": math.pi / 180.0, "rad": 1.0}
_INERTIA = {
    "kg_m2": 1.0,
    "kg_mm2": 1.0e-6,
    "g_cm2": 1.0e-7,
    "g_mm2": 1.0e-9,
}
_STIFFNESS = {
    "N_m_per_rad": 1.0,
    "N_mm_per_rad": 1.0e-3,
    "mN_m_per_rad": 1.0e-3,
}
_TIME = {"s": 1.0, "ms": 1.0e-3, "min": 60.0}

_UNIT_TABLES = {
    "length": _LENGTH,
    "angle": _ANGLE,
    "inertia": _INERTIA,
    "stiffness": _STIFFNESS,
    "time": _TIME,
}


@dataclass(frozen=True)
class UnitSystem:
    length: str
    angle: str
    inertia: str
    stiffness: str
    time: str

    @classmethod
    def from_raw(cls, raw: Any) -> "UnitSystem":
        if not isinstance(raw, dict):
            raise ProjectValidationError(
                [
                    ErrorRecord(
                        "CW1002",
                        "units 必须是一个对象，并声明 length/angle/inertia/stiffness/time",
                        "units",
                    )
                ]
            )
        errors: list[ErrorRecord] = []
        values: dict[str, str] = {}
        for category in _UNIT_TABLES:
            value = raw.get(category)
            if not isinstance(value, str):
                errors.append(
                    ErrorRecord(
                        "CW1002",
                        f"缺少单位类别 {category} 或单位不是字符串",
                        f"units.{category}",
                    )
                )
                continue
            if value not in _UNIT_TABLES[category]:
                errors.append(
                    ErrorRecord(
                        "CW1002",
                        f"不支持的单位 {value!r}（类别 {category}）",
                        f"units.{category}",
                        {"supported": sorted(_UNIT_TABLES[category])},
                    )
                )
                continue
            values[category] = value
        if errors:
            raise ProjectValidationError(errors)
        return cls(
            length=values["length"],
            angle=values["angle"],
            inertia=values["inertia"],
            stiffness=values["stiffness"],
            time=values["time"],
        )

    def scale(self, category: str) -> float:
        return _UNIT_TABLES[category][getattr(self, category)]

    def length_to_m(self, value: float) -> float:
        return float(value) * self.scale("length")

    def angle_to_rad(self, value: float) -> float:
        return float(value) * self.scale("angle")

    def inertia_to_si(self, value: float) -> float:
        return float(value) * self.scale("inertia")

    def stiffness_to_si(self, value: float) -> float:
        return float(value) * self.scale("stiffness")

    def time_to_s(self, value: float) -> float:
        return float(value) * self.scale("time")

    def length_to_m_from(self, value: float, unit: str) -> float:
        return float(value) * _unit_scale("length", unit)

    def angle_to_rad_from(self, value: float, unit: str) -> float:
        return float(value) * _unit_scale("angle", unit)

    def inertia_to_si_from(self, value: float, unit: str) -> float:
        return float(value) * _unit_scale("inertia", unit)

    def stiffness_to_si_from(self, value: float, unit: str) -> float:
        return float(value) * _unit_scale("stiffness", unit)

    def time_to_s_from(self, value: float, unit: str) -> float:
        return float(value) * _unit_scale("time", unit)

    def as_dict(self) -> dict[str, str]:
        return {
            "length": self.length,
            "angle": self.angle,
            "inertia": self.inertia,
            "stiffness": self.stiffness,
            "time": self.time,
        }


def _unit_scale(category: str, unit: str) -> float:
    table = _UNIT_TABLES[category]
    if unit not in table:
        raise ProjectValidationError(
            [
                ErrorRecord(
                    "CW1002",
                    f"不支持的单位 {unit!r}（类别 {category}）",
                    f"revision.unit[{category}]",
                    {"supported": sorted(table)},
                )
            ]
        )
    return table[unit]


def unit_for_field(field: str) -> str | None:
    if field in {"inertia"}:
        return "inertia"
    if field in {"stiffness"}:
        return "stiffness"
    if field in {"module", "position_x", "position_y", "position_z"}:
        return "length"
    if field in {
        "initial_angle",
        "wheel_step_angle",
        "release_phases",
        "target_angle",
    }:
        return "angle"
    if field in {"duration"}:
        return "time"
    return None


def output_unit_summary() -> dict[str, Any]:
    return {
        "length": "mm",
        "angle": "deg",
        "angular_speed": "rpm",
        "time": "s",
        "inertia": "kg*m^2",
        "stiffness": "N*m/rad",
        "ratio": "dimensionless",
    }
