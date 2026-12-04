"""Fixed parameter file handling and the canonical deterministic defaults.

The sample directory carries ``params.json`` (the fixed-seed parameter file).
The generator writes :data:`DEFAULT_PARAMS` into that file; the pipeline only
reads the JSON from the sample directory so every run is driven by the sample.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION


DEFAULT_PARAMS: dict[str, Any] = {
    "schema": SCHEMA_VERSION,
    "route_id": "hall_tour_main",
    "master_seed": 20261205,
    "generator_seeds": {
        "layout": 20261205,
        "category_assignment": 20261206,
        "orientation_jitter": 20261207,
        "mesh_shape": 20261208,
    },
    "hall": {
        "length_x_m": 36.0,
        "aisle_half_width_y_m": 0.0,
        "rack_y_m": [2.2, -2.2],
        "rack_z_m": 1.35,
        "zones": [
            {"id": "Z1", "name": "禾谷类展区", "x_start_m": 0.0, "x_end_m": 12.0},
            {"id": "Z2", "name": "豆科展区", "x_start_m": 12.0, "x_end_m": 24.0},
            {"id": "Z3", "name": "油料经济作物展区", "x_start_m": 24.0, "x_end_m": 36.0},
        ],
        "columns_per_zone_per_side": 6,
        "column_spacing_m": 1.85,
        "column_first_offset_m": 1.4,
    },
    "trajectory": {
        "dt_s": 0.1,
        "head_z_m": 1.60,
        "head_start_xy_m": [0.6, 0.0],
        "approach_x_offset_m": 0.45,
        "walk_speed_mps": 1.1,
        "hold_s": 2.0,
        "turn_rate_dps": 220.0,
        "min_move_s": 0.55,
        "max_move_s": 2.8,
        "return_turn_s": 1.0,
        "return_speed_mps": 1.1,
        "return_start_x_m": 34.2,
        "return_end_x_m": 0.8,
        "return_yaw_deg": 180.0,
        "return_pitch_deg": 0.0,
    },
    "render": {
        "channel_count": 6,
        "speaker_azimuth_deg": [0.0, 60.0, 120.0, 180.0, 240.0, 300.0],
        "speaker_elevation_deg": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "distance_ref_m": 1.0,
        "distance_floor_m": 0.5,
        "attenuation_exponent": 1.0,
        "directivity_order": 1.0,
        "directivity_floor": 0.35,
        "energy_tol_rel": 1.0e-6,
        "gain_tol_abs": 1.0e-9,
        "angle_tol_deg": 1.0e-7,
        "az_jump_deg_per_frame": 18.0,
        "pan_jump_deg_per_frame": 20.0,
        "jump_cluster_gap_frames": 2,
        "zone_event_window_s": 1.2,
        "az_bin_count": 12,
        "mismatch_ratio_threshold": 0.5,
    },
    "output": {
        "snapshot_route_dir": "hall_tour_main",
    },
}


@dataclass
class Zone:
    id: str
    name: str
    x_start: float
    x_end: float

    def contains_x(self, x: float) -> bool:
        return self.x_start <= x < self.x_end

    @property
    def boundary_x(self) -> float:
        return self.x_end


@dataclass
class RenderConfig:
    channel_count: int
    speaker_azimuth_deg: list[float]
    speaker_elevation_deg: list[float]
    distance_ref_m: float
    distance_floor_m: float
    attenuation_exponent: float
    directivity_order: float
    directivity_floor: float
    energy_tol_rel: float
    gain_tol_abs: float
    angle_tol_deg: float
    az_jump_deg_per_frame: float
    pan_jump_deg_per_frame: float
    jump_cluster_gap_frames: int
    zone_event_window_s: float
    az_bin_count: int
    mismatch_ratio_threshold: float

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> "RenderConfig":
        r = params["render"]
        return cls(
            channel_count=int(r["channel_count"]),
            speaker_azimuth_deg=[float(v) for v in r["speaker_azimuth_deg"]],
            speaker_elevation_deg=[float(v) for v in r["speaker_elevation_deg"]],
            distance_ref_m=float(r["distance_ref_m"]),
            distance_floor_m=float(r["distance_floor_m"]),
            attenuation_exponent=float(r["attenuation_exponent"]),
            directivity_order=float(r["directivity_order"]),
            directivity_floor=float(r["directivity_floor"]),
            energy_tol_rel=float(r["energy_tol_rel"]),
            gain_tol_abs=float(r["gain_tol_abs"]),
            angle_tol_deg=float(r["angle_tol_deg"]),
            az_jump_deg_per_frame=float(r["az_jump_deg_per_frame"]),
            pan_jump_deg_per_frame=float(r["pan_jump_deg_per_frame"]),
            jump_cluster_gap_frames=int(r["jump_cluster_gap_frames"]),
            zone_event_window_s=float(r["zone_event_window_s"]),
            az_bin_count=int(r["az_bin_count"]),
            mismatch_ratio_threshold=float(r["mismatch_ratio_threshold"]),
        )


@dataclass
class TrajectoryConfig:
    dt_s: float
    head_z_m: float
    head_start_xy_m: tuple[float, float]
    approach_x_offset_m: float
    walk_speed_mps: float
    hold_s: float
    turn_rate_dps: float
    min_move_s: float
    max_move_s: float
    return_turn_s: float
    return_speed_mps: float
    return_start_x_m: float
    return_end_x_m: float
    return_yaw_deg: float
    return_pitch_deg: float

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> "TrajectoryConfig":
        t = params["trajectory"]
        return cls(
            dt_s=float(t["dt_s"]),
            head_z_m=float(t["head_z_m"]),
            head_start_xy_m=(float(t["head_start_xy_m"][0]), float(t["head_start_xy_m"][1])),
            approach_x_offset_m=float(t["approach_x_offset_m"]),
            walk_speed_mps=float(t["walk_speed_mps"]),
            hold_s=float(t["hold_s"]),
            turn_rate_dps=float(t["turn_rate_dps"]),
            min_move_s=float(t["min_move_s"]),
            max_move_s=float(t["max_move_s"]),
            return_turn_s=float(t["return_turn_s"]),
            return_speed_mps=float(t["return_speed_mps"]),
            return_start_x_m=float(t["return_start_x_m"]),
            return_end_x_m=float(t["return_end_x_m"]),
            return_yaw_deg=float(t["return_yaw_deg"]),
            return_pitch_deg=float(t["return_pitch_deg"]),
        )


def load_params(sample_dir: str | Path) -> dict[str, Any]:
    """Load ``params.json`` from a sample directory."""
    path = Path(sample_dir) / "params.json"
    with path.open("r", encoding="utf-8") as handle:
        params = json.load(handle)
    return params


def zones_from_params(params: dict[str, Any]) -> list[Zone]:
    return [
        Zone(
            id=str(z["id"]),
            name=str(z["name"]),
            x_start=float(z["x_start_m"]),
            x_end=float(z["x_end_m"]),
        )
        for z in params["hall"]["zones"]
    ]


def ensure_dirs(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p
