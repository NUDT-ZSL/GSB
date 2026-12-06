from __future__ import annotations

from pathlib import Path
from typing import Any

from .analysis import build_constraints, parse_observations, parse_sketch
from .constants import DEFAULT_SEED, MORPHOLOGY_LABELS
from .evolution import classify_offset, reference_offsets
from .io_utils import write_json


def _normal_sample(seed: int) -> dict[str, Any]:
    points = [
        {"id": "V01", "x": 45, "y": 235},
        {"id": "V02", "x": 140, "y": 205},
        {"id": "V03", "x": 235, "y": 225},
        {"id": "V04", "x": 330, "y": 185},
        {"id": "V05", "x": 430, "y": 225},
        {"id": "V06", "x": 525, "y": 195},
        {"id": "V07", "x": 600, "y": 212},
    ]
    annotations = [
        _annotation("S01", "V01", "V02", "tidal_flat", ["tide", "wave"]),
        _annotation("S02", "V02", "V03", "salt_marsh", ["wave"]),
        _annotation("S03", "V03", "V04", "beach", ["wave"]),
        _annotation("S04", "V04", "V05", "mudflat", ["tide"]),
        _annotation("S05", "V05", "V06", "salt_marsh", ["tide", "wave"]),
        _annotation("S06", "V06", "V07", "beach", ["tide", "wave"]),
    ]
    observations = {
        "tide_level_m": 3.0,
        "tide_range_m": [0.5, 4.2],
        "wave_direction_deg": 272.0,
        "wave_energy": 0.78,
        "wave_period_s": 8.4,
        "observed_at": "2026-12-07T09:20:00+08:00",
    }
    return {
        "format_version": 1,
        "sample_id": "normal",
        "name": "全有效基准样本",
        "seed": seed,
        "sketch": {
            "image_size": [640, 400],
            "points": points,
            "annotations": annotations,
        },
        "observations": observations,
    }


def _conflict_sample(seed: int) -> dict[str, Any]:
    points = [
        {"id": "C01", "x": 48, "y": 228},
        {"id": "C02", "x": 142, "y": 203},
        {"id": "C03", "x": 245, "y": 190},
        {"id": "C04", "x": 190, "y": 255},
        {"id": "C05", "x": 330, "y": 235},
        {"id": "C06", "x": 460, "y": 205},
        {"id": "C07", "x": 590, "y": 222},
    ]
    annotations = [
        _annotation("S01", "C01", "C02", "tidal_flat", ["tide", "wave"]),
        _annotation("S02", "C02", "C04", "salt_marsh", ["tide", "wave"]),
        # C04-C05 deliberately left unannotated.
        _annotation(
            "S04",
            "C05",
            "C06",
            "salt_marsh",
            ["tide", "wave"],
            process_bias_px=10.0,
        ),
        _annotation("S05", "C06", "C07", "rocky_reef", ["tide", "wave"]),
    ]
    observations = {
        "tide_level_m": 3.55,
        "tide_range_m": [0.5, 4.2],
        "wave_direction_deg": 272.0,
        "wave_energy": 0.85,
        "wave_period_s": 9.1,
        "observed_at": "2026-12-07T15:40:00+08:00",
    }
    return {
        "format_version": 1,
        "sample_id": "conflict",
        "name": "冲突与缺标样本",
        "seed": seed,
        "sketch": {
            "image_size": [640, 400],
            "points": points,
            "annotations": annotations,
        },
        "observations": observations,
        "expected_conflict_causes": [
            {"segment_id": "S02", "cause": "contour_deviation"},
            {"segment_id": "S04", "cause": "morphology_class_inconsistent"},
        ],
    }


def _invalid_sample(seed: int) -> dict[str, Any]:
    points = [
        {"id": "I01", "x": 55, "y": 225},
        {"id": "I02", "x": 155, "y": 200},
        {"id": "I03", "x": 300, "y": 250},
        {"id": "I04", "x": 160, "y": 250},
        {"id": "I05", "x": 300, "y": 200},
        {"id": "I06", "x": 300, "y": 200},
        {"id": "I07", "x": 460, "y": 220},
        {"id": "I08", "x": 570, "y": 205},
    ]
    annotations = [
        _annotation("S01", "I01", "I02", "tidal_flat", ["tide", "wave"]),
        _annotation("S02", "I02", "I05", "salt_marsh", ["tide", "wave"]),
        _annotation("S03", "I05", "I06", "tidal_flat", ["tide", "wave"]),
        _annotation("S05", "I07", "I08", "rocky_reef", ["tide", "wave"]),
    ]
    observations = {
        "tide_level_m": 2.4,
        "tide_range_m": [0.5, 4.2],
        "wave_direction_deg": 268.0,
        "wave_energy": 0.61,
        "wave_period_s": 7.6,
        "observed_at": "2026-12-07T11:10:00+08:00",
    }
    return {
        "format_version": 1,
        "sample_id": "invalid",
        "name": "无效几何与数据缺口样本",
        "seed": seed,
        "sketch": {
            "image_size": [640, 400],
            "points": points,
            "annotations": annotations,
        },
        "observations": observations,
        "expected_invalid_reasons": [
            {"segment_id": "S02", "reason": "self_intersection"},
            {"segment_id": "S03", "reason": "zero_spacing"},
            {"segment_id": "AUTO01", "reason": "missing_morphology"},
            {"segment_id": "S05", "reason": "unknown_morphology"},
        ],
    }


def _annotation(
    segment_id: str,
    start_vertex: str,
    end_vertex: str,
    morphology: str,
    channels: list[str],
    *,
    process_bias_px: float = 0.0,
) -> dict[str, Any]:
    return {
        "segment_id": segment_id,
        "start_vertex": start_vertex,
        "end_vertex": end_vertex,
        "morphology": morphology,
        "horizontal_band": [-22.0, 22.0],
        "vertical_band": [-22.0, 22.0],
        "response_channels": channels,
        "process_bias_px": process_bias_px,
    }


def _attach_truth(sample: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_sketch(sample["sketch"])
    observations = parse_observations(sample["observations"])
    constraints = build_constraints(parsed, observations)
    evolutions = reference_offsets(constraints, observations, int(sample["seed"]))
    evolution_map = {item.section_id: item for item in evolutions}
    truth_segments: list[dict[str, Any]] = []
    for section in parsed.sections:
        evolution = evolution_map.get(section.id)
        truth_segments.append(
            {
                "segment_id": section.id,
                "start_vertex": section.start_vertex_id,
                "end_vertex": section.end_vertex_id,
                "vertex_ids": list(section.vertex_ids),
                "morphology": section.morphology,
                "morphology_label": MORPHOLOGY_LABELS.get(
                    section.morphology or "", section.morphology
                ),
                "length_px": round(section.length_px, 6),
                "geometry_valid": section.geometry_valid,
                "morphology_valid": section.morphology_valid,
                "generated": section.generated,
                "invalid_reasons": list(section.invalid_reasons),
                "offset_px": None if evolution is None else round(evolution.offset_px, 6),
                "class": None if evolution is None else evolution.change_class,
                "class_label": None
                if evolution is None
                else {
                    "stable": "稳定",
                    "slight_erosion": "轻微侵蚀",
                    "significant_erosion": "显著侵蚀",
                    "accretion": "淤涨",
                }[classify_offset(evolution.offset_px)],
                "key_vertices": [
                    section.start_vertex_id,
                    section.end_vertex_id,
                ],
            }
        )
    sample["truth"] = {
        "seed": int(sample["seed"]),
        "observations": dict(sample["observations"]),
        "control_vertex_ids": [point.id for point in parsed.points],
        "segments": truth_segments,
        "generation_policy": {
            "same_input_requires_pixel_identical": True,
            "invalid_geometry_excluded": True,
            "missing_or_unknown_morphology_excluded": True,
            "sparse_vertices_retained": True,
        },
    }
    return sample


def generate_sample_payload(kind: str, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    if kind == "normal":
        payload = _normal_sample(seed)
    elif kind == "conflict":
        payload = _conflict_sample(seed)
    elif kind == "invalid":
        payload = _invalid_sample(seed)
    else:
        raise ValueError(f"未知样本类型: {kind!r}")
    return _attach_truth(payload)


def generate_samples(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    overwrite: bool = True,
) -> dict[str, str]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    for kind in ("normal", "conflict", "invalid"):
        path = output / f"{kind}.json"
        if path.exists() and not overwrite:
            raise FileExistsError(f"样本已存在: {path}")
        payload = generate_sample_payload(kind, seed)
        write_json(path, payload)
        paths[kind] = str(path)
    manifest = {
        "format_version": 1,
        "generator": "coastline.generator",
        "seed": seed,
        "samples": paths,
    }
    write_json(output / "manifest.json", manifest)
    return paths
