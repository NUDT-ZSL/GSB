from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .errors import PetroError
from .io_utils import read_json


WIDTH_MIN, WIDTH_MAX = 240, 2048
HEIGHT_MIN, HEIGHT_MAX = 240, 2048
MAX_PIXELS = 2_100_000
NOISE_DENSITY_MIN, NOISE_DENSITY_MAX = 0.0, 0.05
THROAT_WIDTH_MIN, THROAT_WIDTH_MAX = 3, 31
SE_SCALE_MIN, SE_SCALE_MAX = 3, 15
GAP_LENGTH_MIN, GAP_LENGTH_MAX = 2, 31
GAP_FRACTION_MIN, GAP_FRACTION_MAX = 0.10, 0.90
KNOWN_THROATS = {"T1", "T2", "T3"}


@dataclass
class InjectionGap:
    gap_id: str
    throat_id: str
    center_fraction: float
    length_px: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ThinSectionConfig:
    sample_id: str
    width: int
    height: int
    seed: int
    noise_density: float
    throat_width: int
    injection_gaps: list[InjectionGap] = field(default_factory=list)
    se_scale: int = 3

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["injection_gaps"] = [gap.to_dict() for gap in self.injection_gaps]
        return payload


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(
    payload: dict[str, Any],
    key: str,
    minimum: int,
    maximum: int,
    field_name: str | None = None,
) -> int:
    name = field_name or key
    if key not in payload:
        raise PetroError("E_PARAM", f"missing required field {name}", name)
    value = payload[key]
    if not _is_int(value):
        raise PetroError(
            "E_PARAM",
            f"{name} must be an integer",
            name,
            {"min": minimum, "max": maximum},
        )
    if value < minimum or value > maximum:
        raise PetroError(
            "E_PARAM",
            f"{name} is outside the allowed interval [{minimum}, {maximum}]",
            name,
            {"min": minimum, "max": maximum},
        )
    return value


def validate_config(payload: dict[str, Any], base_dir: Path | None = None) -> ThinSectionConfig:
    if not isinstance(payload, dict):
        raise PetroError("E_PARAM", "configuration root must be a JSON object", "$")

    raw = copy.deepcopy(payload)
    sample_id = raw.get("sample_id")
    if not isinstance(sample_id, str) or not sample_id.strip():
        raise PetroError("E_PARAM", "sample_id must be a non-empty string", "sample_id")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sample_id):
        raise PetroError(
            "E_PARAM",
            "sample_id may contain only ASCII letters, digits, '_' and '-' (1..64 chars)",
            "sample_id",
        )

    width = _require_int(raw, "width", WIDTH_MIN, WIDTH_MAX)
    height = _require_int(raw, "height", HEIGHT_MIN, HEIGHT_MAX)
    if width * height > MAX_PIXELS:
        raise PetroError(
            "E_PARAM",
            f"width * height must not exceed {MAX_PIXELS} pixels",
            "width",
            {"max_total_pixels": MAX_PIXELS},
        )

    seed = _require_int(raw, "seed", 0, 2**32 - 1)

    noise_density = raw.get("noise_density")
    if not isinstance(noise_density, (int, float)) or isinstance(noise_density, bool):
        raise PetroError(
            "E_PARAM", "noise_density must be a number", "noise_density",
            {"min": NOISE_DENSITY_MIN, "max": NOISE_DENSITY_MAX},
        )
    if not (NOISE_DENSITY_MIN <= float(noise_density) <= NOISE_DENSITY_MAX):
        raise PetroError(
            "E_PARAM",
            "noise_density is outside the allowed interval "
            f"[{NOISE_DENSITY_MIN}, {NOISE_DENSITY_MAX}]",
            "noise_density",
            {"min": NOISE_DENSITY_MIN, "max": NOISE_DENSITY_MAX},
        )

    throat_width = _require_int(
        raw, "throat_width", THROAT_WIDTH_MIN, THROAT_WIDTH_MAX
    )

    se_scale = raw.get("se_scale", 3)
    if not _is_int(se_scale) or se_scale % 2 == 0 or not (
        SE_SCALE_MIN <= se_scale <= SE_SCALE_MAX
    ):
        raise PetroError(
            "E_SE",
            f"se_scale must be an odd integer in [{SE_SCALE_MIN}, {SE_SCALE_MAX}]",
            "se_scale",
            {"min": SE_SCALE_MIN, "max": SE_SCALE_MAX, "odd": True},
        )

    gap_payloads = raw.get("injection_gaps", [])
    if not isinstance(gap_payloads, list):
        raise PetroError(
            "E_PARAM", "injection_gaps must be an array", "injection_gaps"
        )
    gaps: list[InjectionGap] = []
    seen_gap_ids: set[str] = set()
    for index, item in enumerate(gap_payloads):
        prefix = f"injection_gaps[{index}]"
        if not isinstance(item, dict):
            raise PetroError("E_PARAM", f"{prefix} must be an object", prefix)
        gap_id = item.get("gap_id")
        if not isinstance(gap_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,64}", gap_id
        ):
            raise PetroError(
                "E_PARAM",
                f"{prefix}.gap_id must be a safe non-empty identifier",
                f"{prefix}.gap_id",
            )
        if gap_id in seen_gap_ids:
            raise PetroError(
                "E_PARAM", f"duplicate gap_id {gap_id}", f"{prefix}.gap_id"
            )
        seen_gap_ids.add(gap_id)
        throat_id = item.get("throat_id")
        if not isinstance(throat_id, str) or throat_id not in KNOWN_THROATS:
            raise PetroError(
                "E_PARAM",
                f"{prefix}.throat_id must be one of {sorted(KNOWN_THROATS)}",
                f"{prefix}.throat_id",
                {"allowed": sorted(KNOWN_THROATS)},
            )
        center_fraction = item.get("center_fraction")
        if not isinstance(center_fraction, (int, float)) or isinstance(
            center_fraction, bool
        ):
            raise PetroError(
                "E_PARAM",
                f"{prefix}.center_fraction must be a number",
                f"{prefix}.center_fraction",
                {"min": GAP_FRACTION_MIN, "max": GAP_FRACTION_MAX},
            )
        if not (
            GAP_FRACTION_MIN <= float(center_fraction) <= GAP_FRACTION_MAX
        ):
            raise PetroError(
                "E_PARAM",
                f"{prefix}.center_fraction is outside the allowed interval "
                f"[{GAP_FRACTION_MIN}, {GAP_FRACTION_MAX}]",
                f"{prefix}.center_fraction",
                {"min": GAP_FRACTION_MIN, "max": GAP_FRACTION_MAX},
            )
        length_px = _require_int(
            item, "length_px", GAP_LENGTH_MIN, GAP_LENGTH_MAX, f"{prefix}.length_px"
        )
        gaps.append(
            InjectionGap(
                gap_id=gap_id,
                throat_id=throat_id,
                center_fraction=float(center_fraction),
                length_px=length_px,
            )
        )

    return ThinSectionConfig(
        sample_id=sample_id,
        width=width,
        height=height,
        seed=seed,
        noise_density=float(noise_density),
        throat_width=throat_width,
        injection_gaps=gaps,
        se_scale=se_scale,
    )


def load_config(path: Path, base_dir: Path | None = None) -> ThinSectionConfig:
    try:
        payload = read_json(path)
    except FileNotFoundError as exc:
        raise PetroError("E_PARAM", f"configuration file not found: {path}", "config") from exc
    except ValueError as exc:
        raise PetroError("E_PARAM", f"invalid JSON in {path}: {exc}", "config") from exc
    return validate_config(payload, base_dir=base_dir)


def validate_se_scale(value: Any) -> int:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value % 2 == 0
        or not SE_SCALE_MIN <= value <= SE_SCALE_MAX
    ):
        raise PetroError(
            "E_SE",
            f"se_scale must be an odd integer in [{SE_SCALE_MIN}, {SE_SCALE_MAX}]",
            "se_scale",
            {"min": SE_SCALE_MIN, "max": SE_SCALE_MAX, "odd": True},
        )
    return value
