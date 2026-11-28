"""Deterministic synthetic catalog, ephemeris, interaction, and mutation data."""

from __future__ import annotations

import math
import random
import zlib
from datetime import date
from pathlib import Path
from typing import Any

from .astronomy import iter_dates, make_body_position
from .io_utils import sha256_file, write_json
from .model import MODEL_SPEC, SCHEMA_VERSION

DEFAULT_SEED = 20261115


# Centre coordinates are approximate real-sky anchors.  Seasons and
# representative strengths are exhibit metadata, not an authoritative
# astronomical classification.
CONSTELLATIONS: list[dict[str, Any]] = [
    {"id": "LEO", "name_zh": "狮子座", "season": "spring", "strength": 0.95, "ra": 164.5, "dec": 18.0},
    {"id": "VIR", "name_zh": "室女座", "season": "spring", "strength": 0.88, "ra": 201.3, "dec": -6.0},
    {"id": "UMA", "name_zh": "大熊座", "season": "spring", "strength": 0.82, "ra": 169.6, "dec": 50.0},
    {"id": "SCO", "name_zh": "天蝎座", "season": "summer", "strength": 0.96, "ra": 253.3, "dec": -28.0},
    {"id": "SGR", "name_zh": "人马座", "season": "summer", "strength": 0.90, "ra": 285.0, "dec": -25.0},
    {"id": "LYR", "name_zh": "天琴座", "season": "summer", "strength": 0.86, "ra": 283.0, "dec": 37.0},
    {"id": "PEG", "name_zh": "飞马座", "season": "autumn", "strength": 0.94, "ra": 345.0, "dec": 20.0},
    {"id": "AND", "name_zh": "仙女座", "season": "autumn", "strength": 0.90, "ra": 12.0, "dec": 37.0},
    {"id": "CAS", "name_zh": "仙后座", "season": "autumn", "strength": 0.87, "ra": 10.0, "dec": 60.0},
    {"id": "PER", "name_zh": "英仙座", "season": "autumn", "strength": 0.84, "ra": 51.0, "dec": 46.0},
    {"id": "TRI", "name_zh": "三角座", "season": "autumn", "strength": 0.78, "ra": 28.6, "dec": 31.0},
    {"id": "ARI", "name_zh": "白羊座", "season": "autumn", "strength": 0.76, "ra": 32.5, "dec": 18.0},
    {"id": "PSC", "name_zh": "双鱼座", "season": "autumn", "strength": 0.74, "ra": 15.0, "dec": 7.0},
    {"id": "CYG", "name_zh": "天鹅座", "season": "autumn", "strength": 0.71, "ra": 310.0, "dec": 40.0},
    {"id": "HER", "name_zh": "武仙座", "season": "autumn", "strength": 0.70, "ra": 250.0, "dec": 31.0},
    {"id": "SER", "name_zh": "巨蛇座", "season": "autumn", "strength": 0.68, "ra": 236.0, "dec": 10.0},
    {"id": "OPH", "name_zh": "蛇夫座", "season": "autumn", "strength": 0.66, "ra": 260.0, "dec": -8.0},
    {"id": "AQR", "name_zh": "宝瓶座", "season": "autumn", "strength": 0.62, "ra": 334.0, "dec": -3.0},
    {"id": "OCT", "name_zh": "南极座", "season": "autumn", "strength": 0.55, "ra": 330.0, "dec": -80.0},
    {"id": "ORI", "name_zh": "猎户座", "season": "winter", "strength": 0.97, "ra": 83.0, "dec": 2.0},
    {"id": "TAU", "name_zh": "金牛座", "season": "winter", "strength": 0.91, "ra": 65.0, "dec": 17.0},
    {"id": "GEM", "name_zh": "双子座", "season": "winter", "strength": 0.84, "ra": 105.0, "dec": 25.0},
]


BODY_DEFINITIONS = [
    {"id": "MOON", "name_zh": "月球", "period": 27.32, "phase": 218.0, "amp": 24.0, "bias": 0.0, "mag": -12.4},
    {"id": "MERCURY", "name_zh": "水星", "period": 87.97, "phase": 282.0, "amp": 18.0, "bias": 2.0, "mag": -0.2},
    {"id": "VENUS", "name_zh": "金星", "period": 224.70, "phase": 141.0, "amp": 12.0, "bias": 1.0, "mag": -4.1},
    {"id": "MARS", "name_zh": "火星", "period": 686.98, "phase": 31.0, "amp": 16.0, "bias": 0.0, "mag": 1.2},
    {"id": "JUPITER", "name_zh": "木星", "period": 4332.59, "phase": 103.0, "amp": 9.0, "bias": 0.0, "mag": -2.2},
    {"id": "SATURN", "name_zh": "土星", "period": 10759.22, "phase": 319.0, "amp": 8.0, "bias": 0.0, "mag": 0.8},
]


INTERACTION_SCRIPT = [
    ("PEG", "dwell", 12.0, None, 52.0),
    ("CAS", "drag", 2.0, None, 60.0),
    ("CAS", "dwell", 8.0, None, 48.0),
    ("PEG", "drag", 2.0, None, 60.0),
    ("PEG", "dwell", 8.0, None, 46.0),
    ("AND", "drag", 2.0, None, 60.0),
    ("AND", "select", 10.0, "AND", 44.0),
    ("CAS", "drag", 2.0, None, 60.0),
    ("CAS", "dwell", 6.0, None, 46.0),
    ("PEG", "zoom", 1.5, None, 34.0),
    ("PEG", "dwell", 6.0, None, 42.0),
    ("AND", "drag", 2.0, None, 60.0),
    ("AND", "dwell", 8.0, None, 46.0),
    ("PEG", "drag", 2.0, None, 60.0),
    ("PEG", "dwell", 7.0, None, 44.0),
    ("CAS", "drag", 2.0, None, 60.0),
    ("CAS", "dwell", 9.0, None, 46.0),
    ("AND", "drag", 2.0, None, 60.0),
    ("AND", "dwell", 7.0, None, 44.0),
    ("PEG", "zoom", 1.5, None, 32.0),
    ("PEG", "dwell", 8.0, None, 42.0),
    ("AND", "drag", 2.0, None, 60.0),
    ("AND", "dwell", 6.0, None, 45.0),
    ("CAS", "drag", 2.0, None, 60.0),
    ("CAS", "dwell", 8.0, None, 46.0),
    ("PEG", "drag", 2.0, None, 60.0),
    ("PEG", "dwell", 8.0, None, 43.0),
    ("AND", "zoom", 2.0, None, 32.0),
    ("AND", "dwell", 10.0, None, 42.0),
    ("PEG", "drag", 2.0, None, 60.0),
    ("PEG", "dwell", 8.0, None, 44.0),
    ("AND", "drag", 2.0, None, 60.0),
]


def _stable_random(seed: int, token: str) -> random.Random:
    return random.Random(seed * 1000003 + zlib.crc32(token.encode("utf-8")))


def _make_catalog(seed: int) -> dict[str, Any]:
    constellations: list[dict[str, Any]] = []
    stars: list[dict[str, Any]] = []
    for definition in CONSTELLATIONS:
        constellation_id = definition["id"]
        constellations.append(
            {
                "id": constellation_id,
                "name_zh": definition["name_zh"],
                "season": definition["season"],
                "representative_strength": definition["strength"],
                "center_ra_deg": definition["ra"],
                "center_dec_deg": definition["dec"],
            }
        )
        rng = _stable_random(seed, constellation_id)
        for index in range(5):
            delta_ra = rng.uniform(-7.0, 7.0) / max(
                0.25, abs(math.cos(math.radians(definition["dec"])))
            )
            delta_dec = rng.uniform(-7.0, 7.0)
            if constellation_id == "AQR":
                magnitude = rng.uniform(6.1, 6.8)
            else:
                magnitude = rng.uniform(1.2, 4.6)
            stars.append(
                {
                    "id": f"{constellation_id}-{index + 1:02d}",
                    "constellation": constellation_id,
                    "ra_deg": round((definition["ra"] + delta_ra) % 360.0, 6),
                    "dec_deg": round(max(-85.0, min(85.0, definition["dec"] + delta_dec)), 6),
                    "mag": round(magnitude, 3),
                    "is_primary": index == 0,
                }
            )
    return {
        "schema_version": SCHEMA_VERSION,
        "catalog_id": "synthetic-celestial-catalog-v1",
        "coordinate_frame": "synthetic equatorial J2026.0",
        "visible_magnitude_limit": 5.0,
        "minimum_altitude_deg": 5.0,
        "body_association_radius_deg": 18.0,
        "constellations": sorted(constellations, key=lambda item: item["id"]),
        "stars": sorted(stars, key=lambda item: item["id"]),
    }


def _make_positions() -> dict[str, Any]:
    start = date(2026, 1, 1)
    end = date(2026, 12, 31)
    dates = iter_dates(start, end)
    bodies: list[dict[str, Any]] = []
    for body in BODY_DEFINITIONS:
        positions: list[dict[str, Any]] = []
        for day_offset, current_date in enumerate(dates):
            position = make_body_position(
                body_id=body["id"],
                period_days=body["period"],
                phase_deg=body["phase"],
                dec_amplitude=body["amp"],
                dec_bias=body["bias"],
                magnitude=body["mag"],
                day_offset=day_offset,
            )
            positions.append({"date": current_date.isoformat(), **position})
        bodies.append(
            {
                "id": body["id"],
                "name_zh": body["name_zh"],
                "positions": positions,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "time_scale": "UTC",
        "date_start": start.isoformat(),
        "date_end": end.isoformat(),
        "bodies": bodies,
    }


def _view(
    center: dict[str, Any], fov_deg: float, jitter_id: str, seed: int
) -> dict[str, float]:
    rng = _stable_random(seed, f"view-{jitter_id}")
    return {
        "ra_deg": round((center["ra"] + rng.uniform(-0.8, 0.8)) % 360.0, 6),
        "dec_deg": round(center["dec"] + rng.uniform(-0.8, 0.8), 6),
        "fov_deg": fov_deg,
    }


def _make_interactions(seed: int) -> dict[str, Any]:
    lookup = {item["id"]: item for item in CONSTELLATIONS}
    interactions: list[dict[str, Any]] = []
    logical_t = 0.0
    for index, (target, action, duration, selected, fov) in enumerate(INTERACTION_SCRIPT):
        interactions.append(
            {
                "step": index,
                "logical_t_s": round(logical_t, 3),
                "action": action,
                "duration_s": duration,
                "view": _view(lookup[target], fov, f"{index}-{target}", seed),
                "select_constellation": selected,
            }
        )
        logical_t += duration
    return {
        "schema_version": SCHEMA_VERSION,
        "session": {
            "session_id": "autumn-shanghai-2026-11-15",
            "season": "autumn",
            "latitude_deg": 31.23,
            "longitude_deg": 121.47,
            "observation_time_utc": "2026-11-15T13:00:00+00:00",
        },
        "interactions": interactions,
    }


def _make_mutations() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "base_session_id": "autumn-shanghai-2026-11-15",
        "description": "局部修改、插入与删除，用于验证受注意度依赖区间影响的增量重算。",
        "mutations": [
            {
                "op": "modify",
                "index": 8,
                "interaction": {"action": "zoom", "duration_s": 2.0, "view": {"fov_deg": 34.0}},
            },
            {
                "op": "insert",
                "index": 12,
                "interaction": {
                    "logical_t_s": 60.5,
                    "action": "drag",
                    "duration_s": 1.0,
                    "view": {"ra_deg": 11.5, "dec_deg": 59.4, "fov_deg": 58.0},
                    "select_constellation": None,
                },
            },
            {"op": "delete", "index": 20},
        ],
    }


def _make_truth(seed: int) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "truth_id": "autumn-shanghai-reference-v1",
        "seed": seed,
        "model": MODEL_SPEC,
        "sample_expectations": {
            "session_id": "autumn-shanghai-2026-11-15",
            "observable_candidate_ids": ["AND", "ARI", "CAS", "CYG", "PEG", "PER", "PSC", "TRI"],
            "observed_ids": ["AND", "CAS", "PEG"],
            "prompt_count": 3,
            "prompt_levels": ["light", "emphasis", "closing"],
            "unguided_ids": ["AND", "CAS", "CYG", "PEG", "PSC"],
            "missed_ids": ["CYG", "PSC"],
            "missed_reason": "budget_exhausted",
            "notes": [
                "AQR is excluded because all synthetic stars are fainter than the visible limit.",
                "OCT is excluded by the horizon test at the sample latitude.",
                "HER, SER and OPH are expected to fail the sample-time horizon test.",
            ],
        }
        if seed == DEFAULT_SEED
        else {},
    }


def generate_sample(output_dir: str | Path, *, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    catalog = _make_catalog(seed)
    positions = _make_positions()
    interactions = _make_interactions(seed)
    mutations = _make_mutations()
    truth = _make_truth(seed)

    paths = {
        "catalog.json": write_json(output / "catalog.json", catalog),
        "positions.json": write_json(output / "positions.json", positions),
        "interactions.json": write_json(output / "interactions.json", interactions),
        "mutations.json": write_json(output / "mutations.json", mutations),
        "truth.json": write_json(output / "truth.json", truth),
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generator": "star_guide.generator",
        "seed": seed,
        "deterministic": True,
        "files": {
            name: {"sha256": sha256_file(path), "bytes": path.stat().st_size}
            for name, path in sorted(paths.items())
        },
    }
    write_json(output / "manifest.json", manifest)
    return {
        "output_dir": str(output),
        "seed": seed,
        "files": sorted(manifest["files"]),
    }
