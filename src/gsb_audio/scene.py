"""Load a generated sample directory and build specimen sound-source objects."""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import load_params
from .mesh import mesh_features, parse_obj


@dataclass
class SourceObject:
    specimen_id: str
    category_id: str
    category_name: str
    family: str
    zone_id: str
    zone_name: str
    position: np.ndarray  # (3,) world metres = known seed center
    display_yaw_deg: float
    display_pitch_deg: float
    mesh_file: str
    mesh_features: dict[str, float]
    curve_id: str
    curve_feature: str
    curve_knots: list[tuple[float, float]]
    curve_feature_value: float
    curve_amplitude: float
    category_base_gain: float
    emission_amplitude: float
    narration_interval: dict[str, Any]
    render_interval_s: tuple[float, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "specimen_id": self.specimen_id,
            "category": {
                "category_id": self.category_id,
                "category_name": self.category_name,
                "family": self.family,
                "category_base_gain": self.category_base_gain,
            },
            "zone": {"zone_id": self.zone_id, "zone_name": self.zone_name},
            "position_world_m": [float(v) for v in self.position],
            "display_orientation_deg": {
                "yaw": self.display_yaw_deg,
                "pitch": self.display_pitch_deg,
            },
            "mesh": {
                "file": self.mesh_file,
                "vertex_count": self.mesh_features["vertex_count"],
                "face_count": self.mesh_features["face_count"],
                "volume_mm3": self.mesh_features["volume_mm3"],
                "surface_area_mm2": self.mesh_features["surface_area_mm2"],
                "bbox_mm": [
                    self.mesh_features["bbox_length_mm"],
                    self.mesh_features["bbox_width_mm"],
                    self.mesh_features["bbox_thickness_mm"],
                ],
                "centroid_local_m": [
                    self.mesh_features["centroid_x_m"],
                    self.mesh_features["centroid_y_m"],
                    self.mesh_features["centroid_z_m"],
                ],
            },
            "intensity_mapping": {
                "curve_id": "seed_volume_to_emission_v1",
                "feature": self.curve_feature,
                "knots": [{"feature_value_mm3": v, "amplitude": a} for v, a in self.curve_knots],
                "feature_value_used_mm3": self.curve_feature_value,
                "curve_amplitude": self.curve_amplitude,
                "category_base_gain": self.category_base_gain,
                "emission_amplitude": self.emission_amplitude,
                "mapping_formula": "emission = clip(piecewise_linear(volume_mm3, knots) * category_base_gain, 0, 1.2)",
            },
            "valid_time_interval": {
                "role": "narration_focus_slot",
                "start_s": self.narration_interval["start_s"],
                "end_s": self.narration_interval["end_s"],
                "start_frame": self.narration_interval["start_frame"],
                "end_frame": self.narration_interval["end_frame"],
                "settle_frame": self.narration_interval["settle_frame"],
            },
            "scene_render_interval_s": {
                "start_s": self.render_interval_s[0],
                "end_s": self.render_interval_s[1],
                "note": "All specimen objects are rendered continuously along the full route; the narration slot is the intended focus interval.",
            },
        }


@dataclass
class Track:
    frame: np.ndarray
    t_s: np.ndarray
    leg: list[str]
    segment_index: np.ndarray  # -1 for return frames
    narration_specimen_id: list[str]
    head_pos: np.ndarray  # (N, 3)
    yaw_deg: np.ndarray
    pitch_deg: np.ndarray


@dataclass
class Scene:
    sample_dir: Path
    params: dict[str, Any]
    sources: list[SourceObject]
    source_ids: list[str]
    source_pos: np.ndarray  # (S, 3)
    emission: np.ndarray  # (S,)
    display_yaw_deg: np.ndarray  # (S,)
    display_pitch_deg: np.ndarray
    track: Track
    narration: list[dict[str, Any]]
    events: list[dict[str, Any]]
    route: dict[str, Any]
    curve_knots: list[tuple[float, float]]


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def piecewise_linear_map(value: float, knots: list[tuple[float, float]]) -> float:
    """Clamped piecewise-linear interpolation through ``(x, y)`` knots."""
    xs = [k[0] for k in knots]
    ys = [k[1] for k in knots]
    if value <= xs[0]:
        return float(ys[0])
    if value >= xs[-1]:
        return float(ys[-1])
    for i in range(len(xs) - 1):
        if xs[i] <= value <= xs[i + 1]:
            u = (value - xs[i]) / (xs[i + 1] - xs[i])
            return float(ys[i] + u * (ys[i + 1] - ys[i]))
    return float(ys[-1])


def load_intensity_curve(sample_dir: Path) -> tuple[str, str, list[tuple[float, float]]]:
    rows = _read_csv_dicts(sample_dir / "intensity_curve.csv")
    rows = sorted(rows, key=lambda r: int(r["knot_index"]))
    knots = [(float(r["feature_value_mm3"]), float(r["amplitude"])) for r in rows]
    feature = rows[0]["feature"] if rows else "mesh_volume_mm3"
    return "seed_volume_to_emission_v1", feature, knots


def load_track(sample_dir: Path) -> Track:
    rows = _read_csv_dicts(sample_dir / "head_track.csv")
    frame = np.asarray([int(r["frame"]) for r in rows], dtype=int)
    t_s = np.asarray([float(r["t_s"]) for r in rows], dtype=float)
    head_pos = np.asarray(
        [[float(r["x_m"]), float(r["y_m"]), float(r["z_m"])] for r in rows], dtype=float
    )
    yaw = np.asarray([float(r["yaw_deg"]) for r in rows], dtype=float)
    pitch = np.asarray([float(r["pitch_deg"]) for r in rows], dtype=float)
    leg = [r["leg"] for r in rows]
    segment_index = np.asarray(
        [int(r["segment_index"]) if r["segment_index"] != "" else -1 for r in rows], dtype=int
    )
    narration_id = [r["narration_specimen_id"] for r in rows]
    return Track(
        frame=frame,
        t_s=t_s,
        leg=leg,
        segment_index=segment_index,
        narration_specimen_id=narration_id,
        head_pos=head_pos,
        yaw_deg=yaw,
        pitch_deg=pitch,
    )


def load_narration(sample_dir: Path) -> list[dict[str, Any]]:
    rows = _read_csv_dicts(sample_dir / "narration.csv")
    out: list[dict[str, Any]] = []
    for r in sorted(rows, key=lambda r: int(r["segment_index"])):
        out.append(
            {
                "segment_index": int(r["segment_index"]),
                "specimen_id": r["specimen_id"],
                "category_id": r["category_id"],
                "zone_id": r["zone_id"],
                "start_frame": int(r["start_frame"]),
                "end_frame": int(r["end_frame"]),
                "settle_frame": int(r["settle_frame"]),
                "start_s": float(r["start_s"]),
                "end_s": float(r["end_s"]),
                "settle_s": float(r["settle_s"]),
                "move_frames": int(r["move_frames"]),
                "text": r["text"],
            }
        )
    return out


def load_events(sample_dir: Path) -> list[dict[str, Any]]:
    path = sample_dir / "trajectory_events.csv"
    if not path.exists():
        return []
    return _read_csv_dicts(path)


def input_fingerprint(sample_dir: str | Path) -> str:
    """SHA-256 over every sample input file except the generated manifest."""
    root = Path(sample_dir)
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.name != "sample_manifest.json"):
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def build_scene(sample_dir: str | Path, params: dict[str, Any] | None = None) -> Scene:
    sample_dir = Path(sample_dir)
    params = params or load_params(sample_dir)
    category_rows = {r["category_id"]: r for r in _read_csv_dicts(sample_dir / "categories.csv")}
    curve_id, curve_feature, knots = load_intensity_curve(sample_dir)
    layout_rows = _read_csv_dicts(sample_dir / "layout.csv")
    narration = load_narration(sample_dir)
    narration_by_id = {n["specimen_id"]: n for n in narration}
    events = load_events(sample_dir)
    route = json.loads((sample_dir / "route.json").read_text(encoding="utf-8"))
    track = load_track(sample_dir)
    route_duration = float(track.t_s[-1]) if track.t_s.size else 0.0

    sources: list[SourceObject] = []
    positions: list[np.ndarray] = []
    emissions: list[float] = []
    yaws: list[float] = []
    pitches: list[float] = []

    for row in layout_rows:
        sid = row["specimen_id"]
        category = category_rows[row["category_id"]]
        mesh = parse_obj(sample_dir / row["mesh_file"])
        features = mesh_features(mesh)
        feature_value = features["volume_mm3"] if curve_feature == "mesh_volume_mm3" else features.get(curve_feature, 0.0)
        curve_amp = piecewise_linear_map(feature_value, knots)
        base_gain = float(category["base_gain"])
        emission = float(np.clip(curve_amp * base_gain, 0.0, 1.2))
        position = np.asarray(
            [float(row["x_m"]), float(row["y_m"]), float(row["z_m"])], dtype=float
        )
        narr = narration_by_id.get(sid, {})
        interval = {
            "start_s": narr.get("start_s", 0.0),
            "end_s": narr.get("end_s", route_duration),
            "start_frame": int(narr.get("start_frame", 0)),
            "end_frame": int(narr.get("end_frame", 0)),
            "settle_frame": int(narr.get("settle_frame", 0)),
        }
        source = SourceObject(
            specimen_id=sid,
            category_id=row["category_id"],
            category_name=category["category_name"],
            family=category["family"],
            zone_id=row["zone_id"],
            zone_name=row["zone_name"],
            position=position,
            display_yaw_deg=float(row["display_yaw_deg"]),
            display_pitch_deg=float(row["display_pitch_deg"]),
            mesh_file=row["mesh_file"],
            mesh_features=features,
            curve_id=curve_id,
            curve_feature=curve_feature,
            curve_knots=knots,
            curve_feature_value=float(feature_value),
            curve_amplitude=curve_amp,
            category_base_gain=base_gain,
            emission_amplitude=emission,
            narration_interval=interval,
            render_interval_s=(0.0, route_duration),
        )
        sources.append(source)
        positions.append(position)
        emissions.append(emission)
        yaws.append(source.display_yaw_deg)
        pitches.append(source.display_pitch_deg)

    return Scene(
        sample_dir=sample_dir,
        params=params,
        sources=sources,
        source_ids=[s.specimen_id for s in sources],
        source_pos=np.asarray(positions, dtype=float),
        emission=np.asarray(emissions, dtype=float),
        display_yaw_deg=np.asarray(yaws, dtype=float),
        display_pitch_deg=np.asarray(pitches, dtype=float),
        track=track,
        narration=narration,
        events=events,
        route=route,
        curve_knots=knots,
    )


def write_source_objects_json(scene: Scene, path: str | Path) -> Path:
    payload = {
        "schema": "gsb-source-objects/1.0",
        "route_id": scene.params["route_id"],
        "master_seed": scene.params["master_seed"],
        "object_count": len(scene.sources),
        "objects": [s.to_dict() for s in scene.sources],
    }
    path = Path(path)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
