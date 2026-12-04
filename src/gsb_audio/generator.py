"""Deterministic specimen-layout and guide-trajectory generator.

Running :func:`generate_sample` reproduces the whole sample directory bit for
bit given the same ``params`` (fixed seeds, seeded NumPy RNGs, no wall clock).
The generated directory is the input contract for the pipeline:

* ``params.json``            - fixed seed / timing / render parameters
* ``categories.csv``         - seed category table with morphology priors
* ``intensity_curve.csv``    - morphology-feature -> emission amplitude curve
* ``layout.csv``             - specimen positions + display orientations + zones
* ``meshes/<id>.obj``        - one deterministic 3D seed mesh per specimen
* ``narration.csv``          - guide script slots (the narration focus label)
* ``head_track.csv``         - frame-accurate head pose sequence (out+return)
* ``trajectory_events.csv``  - zone boundary crossings / leg markers
* ``route.json``             - route frame accounting
* ``sample_manifest.json``   - file hashes for reproducibility/fingerprinting
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .config import DEFAULT_PARAMS, TrajectoryConfig, ensure_dirs, zones_from_params
from .geometry import circular_delta_deg, smoothstep, wrap_deg
from .mesh import generate_seed_mesh, mesh_features, write_obj


# category_id, name, family, length_mm, width_mm, thickness_mm, base_gain
CATEGORY_ROWS: list[dict[str, Any]] = [
    {"category_id": "CAT_RICE", "category_name": "水稻", "family": "禾本科",
     "length_mm": 7.0, "width_mm": 2.6, "thickness_mm": 2.2, "base_gain": 0.90},
    {"category_id": "CAT_WHEAT", "category_name": "小麦", "family": "禾本科",
     "length_mm": 6.5, "width_mm": 3.6, "thickness_mm": 3.0, "base_gain": 0.95},
    {"category_id": "CAT_MAIZE", "category_name": "玉米", "family": "禾本科",
     "length_mm": 12.0, "width_mm": 9.0, "thickness_mm": 8.0, "base_gain": 1.00},
    {"category_id": "CAT_SOYBEAN", "category_name": "大豆", "family": "豆科",
     "length_mm": 8.0, "width_mm": 7.0, "thickness_mm": 6.0, "base_gain": 1.00},
    {"category_id": "CAT_RAPESEED", "category_name": "油菜籽", "family": "油料科",
     "length_mm": 1.8, "width_mm": 1.6, "thickness_mm": 1.6, "base_gain": 0.80},
    {"category_id": "CAT_SUNFLOWER", "category_name": "向日葵", "family": "油料科",
     "length_mm": 12.0, "width_mm": 6.0, "thickness_mm": 4.0, "base_gain": 0.95},
]

# Piecewise-linear sound-intensity mapping: parsed mesh volume (mm^3) -> amplitude.
INTENSITY_CURVE_KNOTS: list[tuple[float, float]] = [
    (1.0, 0.20),
    (5.0, 0.30),
    (25.0, 0.45),
    (45.0, 0.55),
    (120.0, 0.72),
    (200.0, 0.85),
    (500.0, 1.00),
]

# Sharp deterministic head "scan" pulse injected exactly at zone-boundary
# crossings so the head-frame azimuth mutation moment is explicit and
# locatable (triangular yaw excursion, degrees / half-width in frames).
BOUNDARY_SCAN_PULSE_DEG = 45.0
BOUNDARY_SCAN_HALF_WIDTH_FRAMES = 2


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_specimens(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the ordered specimen layout (also the narration order)."""
    hall = params["hall"]
    zones = zones_from_params(params)
    per_side = int(hall["columns_per_zone_per_side"])
    spacing = float(hall["column_spacing_m"])
    first_offset = float(hall["column_first_offset_m"])
    rack_y = [float(v) for v in hall["rack_y_m"]]
    rack_z = float(hall["rack_z_m"])
    seeds = params["generator_seeds"]

    assign_rng = np.random.default_rng(int(seeds["category_assignment"]))
    jitter_rng = np.random.default_rng(int(seeds["orientation_jitter"]))

    category_ids = [row["category_id"] for row in CATEGORY_ROWS]
    total_specimens = 3 * 2 * per_side
    repeats = total_specimens // len(category_ids)
    balanced = category_ids * repeats
    if len(balanced) < total_specimens:
        balanced += category_ids[: total_specimens - len(balanced)]
    assign_rng.shuffle(balanced)

    specimens: list[dict[str, Any]] = []
    seq = 0
    for zone_index, zone in enumerate(zones):
        x0 = float(zone.x_start)
        for k in range(per_side):
            x = x0 + first_offset + k * spacing
            for side_index, y in enumerate(rack_y):
                seq += 1
                specimen_id = f"S{seq:03d}"
                # Rack at +Y faces -Y (yaw -90); rack at -Y faces +Y (yaw +90).
                base_yaw = -90.0 if y > 0 else 90.0
                display_yaw = base_yaw + float(jitter_rng.uniform(-6.0, 6.0))
                display_pitch = float(jitter_rng.uniform(-4.0, 4.0))
                zone_id = zone.id
                specimens.append(
                    {
                        "specimen_id": specimen_id,
                        "category_id": balanced[seq - 1],
                        "zone_id": zone_id,
                        "zone_name": zone.name,
                        "zone_index": zone_index,
                        "column_index": k,
                        "side_index": side_index,
                        "side": "north_rack_plus_y" if y > 0 else "south_rack_minus_y",
                        "x_m": round(x, 6),
                        "y_m": round(y, 6),
                        "z_m": round(rack_z, 6),
                        "display_yaw_deg": round(display_yaw, 6),
                        "display_pitch_deg": round(display_pitch, 6),
                        "mesh_file": f"meshes/{specimen_id}.obj",
                        "sequence": seq,
                    }
                )
    return specimens


def _narration_text(spec: dict[str, Any], category: dict[str, Any], features: dict[str, float]) -> str:
    return (
        f"现在介绍{spec['zone_name']} {spec['specimen_id']} "
        f"{category['category_name']}（{category['family']}）标本："
        f"网格包围盒约 {features['bbox_length_mm']:.1f}×"
        f"{features['bbox_width_mm']:.1f}×{features['bbox_thickness_mm']:.1f} 毫米，"
        f"体积约 {features['volume_mm3']:.1f} 立方毫米，"
        f"陈列朝向 {spec['display_yaw_deg']:.1f} 度，位于 {spec['zone_id']} 分区。"
    )


def build_trajectory(
    params: dict[str, Any], specimens: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Construct frame-accurate head track, narration slots and events."""
    tc = TrajectoryConfig.from_params(params)
    dt = tc.dt_s
    zones = zones_from_params(params)

    track_rows: list[dict[str, Any]] = []
    narration_rows: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []

    frame = 0
    current = {
        "x": tc.head_start_xy_m[0],
        "y": tc.head_start_xy_m[1],
        "z": tc.head_z_m,
        "yaw": 0.0,
        "pitch": 0.0,
    }

    for j, spec in enumerate(specimens):
        target_x = spec["x_m"] - tc.approach_x_offset_m
        target_y = 0.0
        target_z = tc.head_z_m
        move_dist = float(np.hypot(target_x - current["x"], target_y - current["y"]))
        target_yaw = float(
            np.degrees(np.arctan2(spec["y_m"] - target_y, spec["x_m"] - target_x))
        )
        target_pitch = float(
            np.degrees(
                np.arctan2(
                    spec["z_m"] - target_z,
                    float(np.hypot(spec["y_m"] - target_y, spec["x_m"] - target_x)),
                )
            )
        )
        turn_delta = circular_delta_deg(current["yaw"], target_yaw)
        move_dur = max(
            tc.min_move_s,
            move_dist / tc.walk_speed_mps,
            abs(turn_delta) / tc.turn_rate_dps,
        )
        move_dur = min(move_dur, tc.max_move_s)
        n_segment = max(1, int(round((move_dur + tc.hold_s) / dt)))
        n_move = min(n_segment, max(1, int(round(move_dur / dt))))
        start_frame = frame

        for k in range(n_segment):
            if k < n_move:
                u = float(smoothstep((k + 1) / n_move))
                pose_x = current["x"] + (target_x - current["x"]) * u
                pose_y = current["y"] + (target_y - current["y"]) * u
                pose_z = current["z"] + (target_z - current["z"]) * u
                pose_yaw = wrap_deg(current["yaw"] + turn_delta * u)
                pose_pitch = current["pitch"] + (target_pitch - current["pitch"]) * u
            else:
                pose_x, pose_y, pose_z = target_x, target_y, target_z
                pose_yaw, pose_pitch = target_yaw, target_pitch
            track_rows.append(
                {
                    "frame": frame,
                    "t_s": f"{frame * dt:.4f}",
                    "leg": "outbound",
                    "segment_index": j,
                    "narration_specimen_id": spec["specimen_id"],
                    "x_m": f"{pose_x:.6f}",
                    "y_m": f"{pose_y:.6f}",
                    "z_m": f"{pose_z:.6f}",
                    "yaw_deg": f"{float(wrap_deg(pose_yaw)):.6f}",
                    "pitch_deg": f"{pose_pitch:.6f}",
                }
            )
            frame += 1

        narration_rows.append(
            {
                "segment_index": j,
                "specimen_id": spec["specimen_id"],
                "category_id": spec["category_id"],
                "zone_id": spec["zone_id"],
                "start_frame": start_frame,
                "end_frame": frame,
                "settle_frame": start_frame + n_move,
                "start_s": f"{start_frame * dt:.4f}",
                "end_s": f"{frame * dt:.4f}",
                "settle_s": f"{(start_frame + n_move) * dt:.4f}",
                "move_frames": n_move,
                "text": "",  # filled after mesh features are known
            }
        )
        current = {"x": target_x, "y": target_y, "z": target_z, "yaw": target_yaw, "pitch": target_pitch}

    outbound_frames = frame
    event_rows.append(
        {"frame": 0, "t_s": "0.0000", "event_type": "outbound_start", "zone_id": "",
         "from_zone_id": "", "to_zone_id": "", "boundary_x_m": "",
         "detail": "讲解员开始 outbound 讲解路线"}
    )

    x_out = np.asarray([float(r["x_m"]) for r in track_rows[:outbound_frames]])
    t_out = np.asarray([float(r["t_s"]) for r in track_rows[:outbound_frames]])
    cross_frames: list[int] = []
    for zone in zones:
        boundary = float(zone.x_end)
        if boundary >= float(x_out.max() + 1e-9):
            continue
        crossing = np.where((x_out[:-1] < boundary) & (x_out[1:] >= boundary))[0]
        if crossing.size == 0:
            continue
        idx = int(crossing[0]) + 1
        cross_frames.append(idx)
        to_zone = next((z for z in zones if z.contains_x(x_out[idx])), zones[-1])
        event_rows.append(
            {
                "frame": idx,
                "t_s": f"{t_out[idx]:.4f}",
                "event_type": "zone_boundary_cross",
                "zone_id": to_zone.id,
                "from_zone_id": zone.id,
                "to_zone_id": to_zone.id,
                "boundary_x_m": f"{boundary:.3f}",
                "detail": f"头部位置跨越 {zone.id}->{to_zone.id} 分区边界 x={boundary:.1f}m",
            }
        )

    # Inject the sharp boundary head-scan pulse into the yaw sequence.
    for cross_frame in cross_frames:
        for offset in range(
            -BOUNDARY_SCAN_HALF_WIDTH_FRAMES, BOUNDARY_SCAN_HALF_WIDTH_FRAMES + 1
        ):
            target_frame = cross_frame + offset
            if 0 <= target_frame < outbound_frames:
                row = track_rows[target_frame]
                base_yaw = float(row["yaw_deg"])
                pulse = BOUNDARY_SCAN_PULSE_DEG * max(
                    0.0, 1.0 - abs(offset) / BOUNDARY_SCAN_HALF_WIDTH_FRAMES
                )
                row["yaw_deg"] = f"{float(wrap_deg(base_yaw + pulse)):.6f}"
        event_rows.append(
            {
                "frame": cross_frame,
                "t_s": f"{cross_frame * dt:.4f}",
                "event_type": "zone_boundary_head_scan",
                "zone_id": "",
                "from_zone_id": "",
                "to_zone_id": "",
                "boundary_x_m": "",
                "detail": f"跨分区边界处头部快速扫视脉冲 ±{BOUNDARY_SCAN_PULSE_DEG:.0f}°，方位突变标记",
            }
        )

    # Return leg: turn to face -X, then walk the same aisle back.
    return_turn_frames = int(round(tc.return_turn_s / dt))
    return_start_yaw = tc.return_yaw_deg
    turn_delta = circular_delta_deg(current["yaw"], return_start_yaw)
    for k in range(return_turn_frames):
        u = float(smoothstep((k + 1) / return_turn_frames))
        pose_yaw = wrap_deg(current["yaw"] + turn_delta * u)
        pose_pitch = current["pitch"] + (tc.return_pitch_deg - current["pitch"]) * u
        track_rows.append(
            {
                "frame": frame,
                "t_s": f"{frame * dt:.4f}",
                "leg": "return",
                "segment_index": "",
                "narration_specimen_id": "",
                "x_m": f"{current['x']:.6f}",
                "y_m": "0.000000",
                "z_m": f"{tc.head_z_m:.6f}",
                "yaw_deg": f"{float(pose_yaw):.6f}",
                "pitch_deg": f"{pose_pitch:.6f}",
            }
        )
        frame += 1

    return_walk_distance = current["x"] - tc.return_end_x_m
    return_walk_frames = max(1, int(round(return_walk_distance / tc.return_speed_mps / dt)))
    for k in range(return_walk_frames):
        u = k / max(1, return_walk_frames - 1)
        pose_x = current["x"] + (tc.return_end_x_m - current["x"]) * u
        track_rows.append(
            {
                "frame": frame,
                "t_s": f"{frame * dt:.4f}",
                "leg": "return",
                "segment_index": "",
                "narration_specimen_id": "",
                "x_m": f"{pose_x:.6f}",
                "y_m": "0.000000",
                "z_m": f"{tc.head_z_m:.6f}",
                "yaw_deg": f"{tc.return_yaw_deg:.6f}",
                "pitch_deg": f"{tc.return_pitch_deg:.6f}",
            }
        )
        frame += 1

    event_rows.append(
        {
            "frame": outbound_frames,
            "t_s": f"{outbound_frames * dt:.4f}",
            "event_type": "return_start",
            "zone_id": "",
            "from_zone_id": "",
            "to_zone_id": "",
            "boundary_x_m": "",
            "detail": "讲解结束，返程回放同一路线",
        }
    )
    event_rows.append(
        {
            "frame": frame - 1,
            "t_s": f"{(frame - 1) * dt:.4f}",
            "event_type": "route_end",
            "zone_id": "",
            "from_zone_id": "",
            "to_zone_id": "",
            "boundary_x_m": "",
            "detail": "路线结束",
        }
    )
    event_rows.sort(key=lambda r: (int(r["frame"]), r["event_type"]))

    route_info = {
        "route_id": params["route_id"],
        "schema": SCHEMA_VERSION,
        "dt_s": dt,
        "n_frames": frame,
        "outbound_frame_count": outbound_frames,
        "return_turn_frame_count": return_turn_frames,
        "return_walk_frame_count": return_walk_frames,
        "return_frame_count": return_turn_frames + return_walk_frames,
        "zone_boundaries_m": [float(z.x_end) for z in zones[:-1]],
        "narration_order": [s["specimen_id"] for s in specimens],
    }
    return track_rows, narration_rows, event_rows, route_info


def generate_sample(sample_dir: str | Path, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Generate a complete deterministic sample directory. Returns written paths."""
    params = params or DEFAULT_PARAMS
    sample_dir = ensure_dirs(sample_dir)
    meshes_dir = sample_dir / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)

    (sample_dir / "params.json").write_text(
        json.dumps(params, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _write_csv(
        sample_dir / "categories.csv",
        ["category_id", "category_name", "family", "length_mm", "width_mm", "thickness_mm", "base_gain"],
        CATEGORY_ROWS,
    )
    _write_csv(
        sample_dir / "intensity_curve.csv",
        ["knot_index", "feature", "feature_value_mm3", "amplitude"],
        [
            {
                "knot_index": i,
                "feature": "mesh_volume_mm3",
                "feature_value_mm3": f"{value:.6f}",
                "amplitude": f"{amp:.6f}",
            }
            for i, (value, amp) in enumerate(INTENSITY_CURVE_KNOTS)
        ],
    )

    specimens = build_specimens(params)
    layout_rows = [
        {
            "specimen_id": s["specimen_id"],
            "category_id": s["category_id"],
            "zone_id": s["zone_id"],
            "zone_name": s["zone_name"],
            "column_index": s["column_index"],
            "side_index": s["side_index"],
            "side": s["side"],
            "x_m": f"{s['x_m']:.6f}",
            "y_m": f"{s['y_m']:.6f}",
            "z_m": f"{s['z_m']:.6f}",
            "display_yaw_deg": f"{s['display_yaw_deg']:.6f}",
            "display_pitch_deg": f"{s['display_pitch_deg']:.6f}",
            "mesh_file": s["mesh_file"],
        }
        for s in specimens
    ]
    _write_csv(
        sample_dir / "layout.csv",
        [
            "specimen_id", "category_id", "zone_id", "zone_name", "column_index",
            "side_index", "side", "x_m", "y_m", "z_m", "display_yaw_deg",
            "display_pitch_deg", "mesh_file",
        ],
        layout_rows,
    )

    mesh_rng = np.random.default_rng(int(params["generator_seeds"]["mesh_shape"]))
    category_by_id = {row["category_id"]: row for row in CATEGORY_ROWS}
    features_by_id: dict[str, dict[str, float]] = {}
    for spec in specimens:
        category = category_by_id[spec["category_id"]]
        mesh = generate_seed_mesh(
            length_mm=float(category["length_mm"]),
            width_mm=float(category["width_mm"]),
            thickness_mm=float(category["thickness_mm"]),
            rng=mesh_rng,
            name=spec["specimen_id"],
        )
        write_obj(mesh, sample_dir / spec["mesh_file"])
        features_by_id[spec["specimen_id"]] = mesh_features(mesh)

    track_rows, narration_rows, event_rows, route_info = build_trajectory(params, specimens)
    for row in narration_rows:
        spec = specimens[int(row["segment_index"])]
        category = category_by_id[spec["category_id"]]
        row["text"] = _narration_text(spec, category, features_by_id[spec["specimen_id"]])
    _write_csv(
        sample_dir / "narration.csv",
        [
            "segment_index", "specimen_id", "category_id", "zone_id",
            "start_frame", "end_frame", "settle_frame", "start_s", "end_s", "settle_s",
            "move_frames", "text",
        ],
        narration_rows,
    )
    _write_csv(
        sample_dir / "head_track.csv",
        [
            "frame", "t_s", "leg", "segment_index", "narration_specimen_id",
            "x_m", "y_m", "z_m", "yaw_deg", "pitch_deg",
        ],
        track_rows,
    )
    _write_csv(
        sample_dir / "trajectory_events.csv",
        ["frame", "t_s", "event_type", "zone_id", "from_zone_id", "to_zone_id",
         "boundary_x_m", "detail"],
        event_rows,
    )
    (sample_dir / "route.json").write_text(
        json.dumps(route_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    files: dict[str, dict[str, Any]] = {}
    for path in sorted(p for p in sample_dir.rglob("*") if p.is_file() and p.name != "sample_manifest.json"):
        rel = str(path.relative_to(sample_dir))
        files[rel] = {"sha256": _sha256(path), "bytes": path.stat().st_size}
    manifest = {
        "schema": SCHEMA_VERSION,
        "generator": "gsb_audio.generator.generate_sample",
        "master_seed": int(params["master_seed"]),
        "deterministic": True,
        "specimen_count": len(specimens),
        "frame_count": route_info["n_frames"],
        "files": files,
    }
    (sample_dir / "sample_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"sample_dir": str(sample_dir), "specimen_count": len(specimens), **route_info}
