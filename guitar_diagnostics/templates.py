"""Paired phoneme template library and deterministic template persistence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

OCTAVE_CENTERS_HZ = (125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0)


def _track(values: tuple[tuple[float, float, float], ...]) -> list[list[float]]:
    return [[float(v) for v in row] for row in values]


def _octave_profile(
    formants: tuple[tuple[float, float, float], ...],
    *,
    low_tilt_db: float,
    high_tilt_db: float,
    prominence: tuple[float, float, float],
) -> list[float]:
    """Create an octave profile from a forward power-envelope approximation."""

    mean_formants = np.mean(np.asarray(formants, dtype=np.float64), axis=0)
    frequencies = np.linspace(40.0, 7600.0, 4096)
    base_power = (500.0 / frequencies) ** 0.62
    tilt_start = float(low_tilt_db)
    tilt_end = float(high_tilt_db)
    tilt_db = tilt_start + (tilt_end - tilt_start) * (
        np.log2(frequencies / 125.0) / np.log2(4000.0 / 125.0)
    )
    base_power *= 10.0 ** (tilt_db / 10.0)
    envelope_power = base_power.copy()
    for formant, strength in zip(mean_formants, prominence, strict=True):
        bandwidth = max(90.0, formant * 0.14)
        envelope_power += strength * np.exp(
            -0.5 * ((frequencies - formant) / bandwidth) ** 2
        )
    bands = np.zeros(len(OCTAVE_CENTERS_HZ), dtype=np.float64)
    for band_index, center in enumerate(OCTAVE_CENTERS_HZ):
        lower = center / np.sqrt(2.0)
        upper = center * np.sqrt(2.0)
        mask = (frequencies >= lower) & (frequencies < upper)
        bands[band_index] = float(np.mean(envelope_power[mask]))
    bands_db = 10.0 * np.log10(bands + 1e-12)
    bands_db -= np.mean(bands_db)
    return [round(float(value), 5) for value in bands_db]


def build_template_library(sample_rate: int = 16000) -> dict[str, Any]:
    """Build the canonical four-pair library.

    ``side_a`` and ``side_b`` are not merely labels: each carries a distinct
    formant trajectory, octave profile and duration prototype.  The generator,
    forced aligner and diagnosis stage all consume these fields.
    """

    raw_pairs: list[dict[str, Any]] = [
        {
            "pair_id": "voicing_qz",
            "category_id": "voicing",
            "category": "清浊",
            "side_a": {
                "id": "A",
                "phoneme": "清音",
                "template_id": "voicing_qz_A",
                "formants_hz": _track(
                    (
                        (430.0, 1720.0, 2810.0),
                        (395.0, 1600.0, 2740.0),
                        (360.0, 1500.0, 2680.0),
                    )
                ),
                "formant_bandwidths_hz": [110.0, 180.0, 250.0],
                "expected_duration_s": 0.19,
                "octave_bands_db": _octave_profile(
                    (
                        (430.0, 1720.0, 2810.0),
                        (395.0, 1600.0, 2740.0),
                        (360.0, 1500.0, 2680.0),
                    ),
                    low_tilt_db=-4.0,
                    high_tilt_db=7.0,
                    prominence=(4.0, 6.0, 5.0),
                ),
                "voicing_strength": 0.28,
                "aspiration_strength": 0.18,
            },
            "side_b": {
                "id": "B",
                "phoneme": "浊音",
                "template_id": "voicing_qz_B",
                "formants_hz": _track(
                    (
                        (320.0, 1880.0, 2860.0),
                        (305.0, 1970.0, 2920.0),
                        (290.0, 2050.0, 2960.0),
                    )
                ),
                "formant_bandwidths_hz": [100.0, 170.0, 240.0],
                "expected_duration_s": 0.22,
                "octave_bands_db": _octave_profile(
                    (
                        (320.0, 1880.0, 2860.0),
                        (305.0, 1970.0, 2920.0),
                        (290.0, 2050.0, 2960.0),
                    ),
                    low_tilt_db=6.0,
                    high_tilt_db=-3.0,
                    prominence=(7.0, 5.0, 4.0),
                ),
                "voicing_strength": 1.0,
                "aspiration_strength": 0.03,
            },
            "feature_weights": {"spectral": 0.15, "formant": 0.75, "duration": 0.10},
        },
        {
            "pair_id": "aspiration_bs",
            "category_id": "aspiration",
            "category": "送气",
            "side_a": {
                "id": "A",
                "phoneme": "不送气",
                "template_id": "aspiration_bs_A",
                "formants_hz": _track(
                    (
                        (460.0, 1650.0, 2730.0),
                        (440.0, 1580.0, 2660.0),
                        (420.0, 1510.0, 2600.0),
                    )
                ),
                "formant_bandwidths_hz": [120.0, 190.0, 260.0],
                "expected_duration_s": 0.16,
                "octave_bands_db": _octave_profile(
                    (
                        (460.0, 1650.0, 2730.0),
                        (440.0, 1580.0, 2660.0),
                        (420.0, 1510.0, 2600.0),
                    ),
                    low_tilt_db=5.0,
                    high_tilt_db=-1.0,
                    prominence=(7.0, 5.0, 4.0),
                ),
                "voicing_strength": 0.92,
                "aspiration_strength": 0.04,
            },
            "side_b": {
                "id": "B",
                "phoneme": "送气",
                "template_id": "aspiration_bs_B",
                "formants_hz": _track(
                    (
                        (500.0, 1480.0, 2510.0),
                        (525.0, 1420.0, 2440.0),
                        (550.0, 1370.0, 2380.0),
                    )
                ),
                "formant_bandwidths_hz": [170.0, 280.0, 370.0],
                "expected_duration_s": 0.25,
                "octave_bands_db": _octave_profile(
                    (
                        (500.0, 1480.0, 2510.0),
                        (525.0, 1420.0, 2440.0),
                        (550.0, 1370.0, 2380.0),
                    ),
                    low_tilt_db=-2.0,
                    high_tilt_db=9.0,
                    prominence=(4.0, 6.0, 6.0),
                ),
                "voicing_strength": 0.48,
                "aspiration_strength": 0.95,
            },
            "feature_weights": {"spectral": 0.35, "formant": 0.40, "duration": 0.25},
        },
        {
            "pair_id": "rounding_yc",
            "category_id": "rounding",
            "category": "圆唇",
            "side_a": {
                "id": "A",
                "phoneme": "不圆唇",
                "template_id": "rounding_yc_A",
                "formants_hz": _track(
                    (
                        (520.0, 2210.0, 3000.0),
                        (500.0, 2290.0, 3040.0),
                        (480.0, 2360.0, 3080.0),
                    )
                ),
                "formant_bandwidths_hz": [120.0, 210.0, 270.0],
                "expected_duration_s": 0.19,
                "octave_bands_db": _octave_profile(
                    (
                        (520.0, 2210.0, 3000.0),
                        (500.0, 2290.0, 3040.0),
                        (480.0, 2360.0, 3080.0),
                    ),
                    low_tilt_db=-2.0,
                    high_tilt_db=5.0,
                    prominence=(5.0, 7.0, 5.0),
                ),
                "voicing_strength": 0.95,
                "aspiration_strength": 0.05,
            },
            "side_b": {
                "id": "B",
                "phoneme": "圆唇",
                "template_id": "rounding_yc_B",
                "formants_hz": _track(
                    (
                        (370.0, 950.0, 2350.0),
                        (340.0, 880.0, 2290.0),
                        (310.0, 820.0, 2230.0),
                    )
                ),
                "formant_bandwidths_hz": [95.0, 160.0, 230.0],
                "expected_duration_s": 0.21,
                "octave_bands_db": _octave_profile(
                    (
                        (370.0, 950.0, 2350.0),
                        (340.0, 880.0, 2290.0),
                        (310.0, 820.0, 2230.0),
                    ),
                    low_tilt_db=8.0,
                    high_tilt_db=-2.0,
                    prominence=(8.0, 7.0, 4.0),
                ),
                "voicing_strength": 0.95,
                "aspiration_strength": 0.05,
            },
            "feature_weights": {"spectral": 0.30, "formant": 0.60, "duration": 0.10},
        },
        {
            "pair_id": "fronting_qh",
            "category_id": "front_back",
            "category": "前后位",
            "side_a": {
                "id": "A",
                "phoneme": "前位",
                "template_id": "fronting_qh_A",
                "formants_hz": _track(
                    (
                        (410.0, 2310.0, 3120.0),
                        (390.0, 2400.0, 3180.0),
                        (370.0, 2480.0, 3230.0),
                    )
                ),
                "formant_bandwidths_hz": [105.0, 220.0, 280.0],
                "expected_duration_s": 0.18,
                "octave_bands_db": _octave_profile(
                    (
                        (410.0, 2310.0, 3120.0),
                        (390.0, 2400.0, 3180.0),
                        (370.0, 2480.0, 3230.0),
                    ),
                    low_tilt_db=-1.0,
                    high_tilt_db=5.0,
                    prominence=(5.0, 7.0, 5.0),
                ),
                "voicing_strength": 0.96,
                "aspiration_strength": 0.04,
            },
            "side_b": {
                "id": "B",
                "phoneme": "后位",
                "template_id": "fronting_qh_B",
                "formants_hz": _track(
                    (
                        (470.0, 1010.0, 2470.0),
                        (500.0, 960.0, 2410.0),
                        (530.0, 910.0, 2350.0),
                    )
                ),
                "formant_bandwidths_hz": [135.0, 180.0, 240.0],
                "expected_duration_s": 0.20,
                "octave_bands_db": _octave_profile(
                    (
                        (470.0, 1010.0, 2470.0),
                        (500.0, 960.0, 2410.0),
                        (530.0, 910.0, 2350.0),
                    ),
                    low_tilt_db=7.0,
                    high_tilt_db=-2.0,
                    prominence=(7.0, 6.0, 4.0),
                ),
                "voicing_strength": 0.96,
                "aspiration_strength": 0.04,
            },
            "feature_weights": {"spectral": 0.20, "formant": 0.70, "duration": 0.10},
        },
    ]

    pairs: list[dict[str, Any]] = []
    templates: dict[str, dict[str, Any]] = {}
    for pair in raw_pairs:
        enriched = dict(pair)
        for side_key in ("side_a", "side_b"):
            side = dict(pair[side_key])
            side["side_key"] = side_key
            side["pair_id"] = pair["pair_id"]
            side["category_id"] = pair["category_id"]
            side["category"] = pair["category"]
            enriched[side_key] = side
            templates[side["template_id"]] = side
        pairs.append(enriched)

    return {
        "schema_version": "1.0",
        "sample_rate": int(sample_rate),
        "octave_centers_hz": list(OCTAVE_CENTERS_HZ),
        "feature_weights_global": {"spectral": 0.30, "formant": 0.55, "duration": 0.15},
        "pairs": pairs,
        "templates": templates,
    }


def canonical_json_bytes(value: Any) -> bytes:
    """Stable JSON encoding used for hashes and deterministic sidecars."""

    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def library_hash(library: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(library)).hexdigest()


def write_template_library(path: Path, sample_rate: int = 16000) -> dict[str, Any]:
    library = build_template_library(sample_rate)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json_bytes(library))
    return library


def load_template_library(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        library = json.load(handle)
    validate_template_library(library)
    return library


def validate_template_library(library: dict[str, Any]) -> None:
    if not isinstance(library, dict):
        raise ValueError("模板库根节点必须是对象")
    if library.get("schema_version") != "1.0":
        raise ValueError("模板库 schema_version 必须为 1.0")
    pairs = library.get("pairs")
    templates = library.get("templates")
    if not isinstance(pairs, list) or not isinstance(templates, dict):
        raise ValueError("模板库缺少 pairs/templates")
    category_ids = {"voicing", "aspiration", "rounding", "front_back"}
    seen_categories: set[str] = set()
    for pair_number, pair in enumerate(pairs):
        if not isinstance(pair, dict):
            raise ValueError(f"模板库 pairs[{pair_number}] 必须是对象")
        if pair.get("category_id") not in category_ids:
            raise ValueError(f"模板库 pairs[{pair_number}] 类别非法")
        seen_categories.add(pair["category_id"])
        for side_key in ("side_a", "side_b"):
            side = pair.get(side_key)
            if not isinstance(side, dict):
                raise ValueError(f"模板库 {pair.get('pair_id')}.{side_key} 缺失")
            template_id = side.get("template_id")
            if not isinstance(template_id, str) or not template_id:
                raise ValueError(f"模板库 {pair.get('pair_id')}.{side_key} 编号缺失")
            if template_id not in templates:
                raise ValueError(f"模板库引用不存在模板 {template_id}")
            _validate_template_side(side, f"{pair.get('pair_id')}.{side_key}")
    if seen_categories != category_ids:
        raise ValueError("模板库必须覆盖清浊、送气、圆唇、前后位四类")
    for template_id, side in templates.items():
        _validate_template_side(side, f"templates.{template_id}")


def _validate_template_side(side: dict[str, Any], path: str) -> None:
    formants = np.asarray(side.get("formants_hz"), dtype=np.float64)
    if formants.shape != (3, 3) or not np.all(np.isfinite(formants)):
        raise ValueError(f"{path}.formants_hz 必须是 3x3 有限数值")
    if np.any(formants <= 0):
        raise ValueError(f"{path}.formants_hz 必须为正")
    profile = np.asarray(side.get("octave_bands_db"), dtype=np.float64)
    if profile.shape != (len(OCTAVE_CENTERS_HZ),) or not np.all(np.isfinite(profile)):
        raise ValueError(f"{path}.octave_bands_db 长度必须为 {len(OCTAVE_CENTERS_HZ)}")
    duration = float(side.get("expected_duration_s", 0))
    if duration <= 0:
        raise ValueError(f"{path}.expected_duration_s 必须为正")

