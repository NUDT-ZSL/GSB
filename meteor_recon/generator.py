"""Fixed-seed, deterministic two/multi-station meteor frame generator."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .camera import project_point
from .jsonio import sha256_file, write_json


def load_config(path: str | Path | None = None, seed: int | None = None) -> dict[str, Any]:
    from .jsonio import read_json

    if path is None:
        repository_config = (
            Path(__file__).resolve().parent.parent
            / "configs"
            / "two_station_sample.json"
        )
        path = (
            repository_config
            if repository_config.exists()
            else Path(__file__).resolve().parent / "default_config.json"
        )

    config = read_json(path)
    if seed is not None:
        config["seed"] = int(seed)
    return config


def meteor_position(meteor: Mapping[str, Any], true_time_s: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Return position, velocity and relative trajectory age for a meteor."""

    start_time = float(meteor["start_time_s"])
    duration = float(meteor["duration_s"])
    age = min(max(float(true_time_s) - start_time, 0.0), duration)
    start = np.asarray(meteor["start_position_enu_m"], dtype=float)
    velocity = np.asarray(meteor["velocity_enu_mps"], dtype=float)
    return start + velocity * age, velocity, age


def meteor_active(meteor: Mapping[str, Any], true_time_s: float) -> bool:
    start_time = float(meteor["start_time_s"])
    duration = float(meteor["duration_s"])
    return start_time <= float(true_time_s) <= start_time + duration


def _station_camera(
    station: Mapping[str, Any],
    width: int,
    height: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    camera = copy.deepcopy(dict(station["camera"]))
    intrinsics = copy.deepcopy(dict(camera["intrinsics"]))
    intrinsics["width_px"] = int(width)
    intrinsics["height_px"] = int(height)
    camera["intrinsics"] = intrinsics
    camera["station_position_enu_m"] = list(map(float, station["position_enu_m"]))
    camera["center_enu_m"] = list(map(float, station["position_enu_m"]))
    camera["pose_reference"] = (
        f"{station['id']}: yaw={float(camera['yaw_deg']):.6f}deg, "
        f"pitch={float(camera['pitch_deg']):.6f}deg, "
        f"roll={float(camera.get('roll_deg', 0.0)):.6f}deg"
    )
    return camera, intrinsics


def _is_missing(frame_index: int, ranges: list[list[int]]) -> bool:
    for start, stop in ranges:
        if int(start) <= frame_index < int(stop):
            return True
    return False


def _draw_psf(
    image: np.ndarray,
    uv: np.ndarray,
    amplitude: float,
    psf_sigma_px: float,
) -> None:
    """Add a normalized 2-D Gaussian point source at sub-pixel coordinates."""

    height, width = image.shape
    radius = max(2, int(np.ceil(4.0 * psf_sigma_px)))
    u0, v0 = float(uv[0]), float(uv[1])
    u_lo = max(0, int(np.floor(u0)) - radius)
    u_hi = min(width, int(np.floor(u0)) + radius + 2)
    v_lo = max(0, int(np.floor(v0)) - radius)
    v_hi = min(height, int(np.floor(v0)) + radius + 2)
    u_grid, v_grid = np.meshgrid(
        np.arange(u_lo, u_hi, dtype=float),
        np.arange(v_lo, v_hi, dtype=float),
    )
    gaussian = np.exp(
        -((u_grid - u0) ** 2 + (v_grid - v0) ** 2)
        / (2.0 * psf_sigma_px * psf_sigma_px)
    )
    # Normalize peak to amplitude so detector SNR has a clear meaning.
    image[v_lo:v_hi, u_lo:u_hi] += amplitude * gaussian


def _station_truth_observations(
    station: Mapping[str, Any],
    camera: Mapping[str, Any],
    meteors: list[Mapping[str, Any]],
    frame_sequence: Mapping[str, Any],
) -> list[dict[str, Any]]:
    fps = float(frame_sequence["fps"])
    offset_s = float(station.get("timestamp_offset_ms", 0.0)) / 1000.0
    missing_ranges = station.get("missing_frame_ranges", [])
    observations: list[dict[str, Any]] = []
    for frame_index in range(int(frame_sequence["count"])):
        true_time_s = frame_index / fps
        recorded_time_s = true_time_s + offset_s
        for meteor in meteors:
            entry: dict[str, Any] = {
                "frame_index": frame_index,
                "true_time_s": round(true_time_s, 12),
                "recorded_time_s": round(recorded_time_s, 12),
                "time_tag_error_ms": round(float(station.get("timestamp_offset_ms", 0.0)), 9),
                "meteor_id": str(meteor["id"]),
                "active": meteor_active(meteor, true_time_s),
                "missed": _is_missing(frame_index, missing_ranges),
            }
            position, velocity, age = meteor_position(meteor, true_time_s)
            entry["position_3d_enu_m"] = [round(float(x), 9) for x in position]
            entry["velocity_enu_mps"] = [round(float(x), 9) for x in velocity]
            uv, in_front, in_fov = project_point(position, camera)
            entry["in_front"] = in_front
            entry["in_fov"] = in_fov
            entry["rendered"] = bool(entry["active"] and in_fov and not entry["missed"])
            if np.isfinite(uv).all():
                entry["pixel_uv"] = [round(float(uv[0]), 9), round(float(uv[1]), 9)]
            else:
                entry["pixel_uv"] = None
            observations.append(entry)
    return observations


def generate_sample(
    config: Mapping[str, Any],
    output_dir: str | Path,
    *,
    overwrite: bool = False,
    injection_missing: Mapping[str, list[list[int]]] | None = None,
    timestamp_offsets_ms: Mapping[str, float] | None = None,
) -> Path:
    """Render station frame sequences and persist truth metadata.

    Determinism rules:
    - stations are processed in config order;
    - every station has an independent RNG seeded by ``(global seed, index)``;
    - all frames receive background noise before signal/missing injection;
    - JSON uses a canonical sorted-key representation;
    - no wall-clock timestamps are written.
    """

    out = Path(output_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"output directory already exists: {out}")
        import shutil

        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    cfg = copy.deepcopy(dict(config))
    if timestamp_offsets_ms:
        for station in cfg["stations"]:
            station_id = str(station["id"])
            if station_id in timestamp_offsets_ms:
                station["timestamp_offset_ms"] = float(
                    timestamp_offsets_ms[station_id]
                )
    if injection_missing:
        for station in cfg["stations"]:
            station_id = str(station["id"])
            if station_id in injection_missing:
                station["missing_frame_ranges"] = [
                    [int(start), int(stop)]
                    for start, stop in injection_missing[station_id]
                ]
    frame_sequence = cfg["frame_sequence"]
    width = int(frame_sequence["width_px"])
    height = int(frame_sequence["height_px"])
    count = int(frame_sequence["count"])
    fps = float(frame_sequence["fps"])
    background = float(frame_sequence["background_level"])
    noise_sigma = float(frame_sequence["noise_sigma"])
    psf_sigma = float(frame_sequence["psf_sigma_px"])
    peak_counts = float(frame_sequence["peak_signal_counts"])
    meteors = list(cfg["meteors"])
    seed = int(cfg["seed"])

    truth: dict[str, Any] = {
        "schema_version": "1.0",
        "sample_id": str(cfg["sample_id"]),
        "seed": seed,
        "coordinate_frame": "ENU: x=east, y=north, z=up; unit=m",
        "camera_convention": "x=right, y=down, z=forward; azimuth clockwise from north",
        "frame_sequence": {
            "count": count,
            "fps": fps,
            "width_px": width,
            "height_px": height,
        },
        "meteors": copy.deepcopy(meteors),
        "stations": [],
    }

    for station_index, station in enumerate(cfg["stations"]):
        station_id = str(station["id"])
        station_dir = out / "stations" / station_id
        station_dir.mkdir(parents=True, exist_ok=True)
        camera, intrinsics = _station_camera(station, width, height)
        rng = np.random.default_rng(np.random.SeedSequence([seed, station_index]))
        frames = np.empty((count, height, width), dtype=np.uint16)
        for frame_index in range(count):
            true_time_s = frame_index / fps
            image = background + rng.normal(0.0, noise_sigma, size=(height, width))
            if not _is_missing(frame_index, station.get("missing_frame_ranges", [])):
                for meteor in meteors:
                    if not meteor_active(meteor, true_time_s):
                        continue
                    position, _, _ = meteor_position(meteor, true_time_s)
                    uv, in_front, in_fov = project_point(position, camera)
                    if in_front and in_fov:
                        _draw_psf(image, uv, peak_counts, psf_sigma)
            frames[frame_index] = np.clip(np.rint(image), 0, 65535).astype(np.uint16)
        np.save(station_dir / "frames.npy", frames, allow_pickle=False)

        station_camera_truth = {
            "station_id": station_id,
            "position_enu_m": [float(x) for x in station["position_enu_m"]],
            "timestamp_offset_ms": float(station.get("timestamp_offset_ms", 0.0)),
            "missing_frame_ranges": [
                [int(start), int(stop)]
                for start, stop in station.get("missing_frame_ranges", [])
            ],
            "camera": camera,
            "frame_file": f"stations/{station_id}/frames.npy",
            "frame_shape": [count, height, width],
        }
        write_json(station_dir / "camera.json", station_camera_truth)
        observations = _station_truth_observations(
            station, camera, meteors, frame_sequence
        )
        truth["stations"].append(
            {
                **station_camera_truth,
                "observations": observations,
            }
        )

    write_json(out / "config.json", cfg)
    write_json(out / "truth.json", truth)
    manifest = {
        "schema_version": "1.0",
        "sample_id": str(cfg["sample_id"]),
        "seed": seed,
        "coordinate_frame": truth["coordinate_frame"],
        "camera_convention": truth["camera_convention"],
        "frame_sequence": truth["frame_sequence"],
        "station_ids": [str(s["id"]) for s in cfg["stations"]],
        "meteor_ids": [str(m["id"]) for m in meteors],
        "truth_file": "truth.json",
        "config_file": "config.json",
        "checksums_file": "checksums.json",
    }
    write_json(out / "manifest.json", manifest)

    checksum_entries = []
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name != "checksums.json":
            checksum_entries.append(
                {
                    "path": path.relative_to(out).as_posix(),
                    "sha256": sha256_file(path),
                    "bytes": path.stat().st_size,
                }
            )
    write_json(
        out / "checksums.json",
        {"schema_version": "1.0", "algorithm": "sha256", "files": checksum_entries},
    )
    return out


def generate_from_file(
    config_path: str | Path | None,
    output_dir: str | Path,
    *,
    seed: int | None = None,
    overwrite: bool = False,
    injection_missing: Mapping[str, list[list[int]]] | None = None,
    timestamp_offsets_ms: Mapping[str, float] | None = None,
) -> Path:
    return generate_sample(
        load_config(config_path, seed=seed),
        output_dir,
        overwrite=overwrite,
        injection_missing=injection_missing,
        timestamp_offsets_ms=timestamp_offsets_ms,
    )


def compare_tree_bytes(left: str | Path, right: str | Path) -> dict[str, Any]:
    """Compare every relative file path and SHA-256 digest in two trees."""

    left_root, right_root = Path(left), Path(right)
    left_files = {
        p.relative_to(left_root).as_posix(): p
        for p in left_root.rglob("*")
        if p.is_file()
    }
    right_files = {
        p.relative_to(right_root).as_posix(): p
        for p in right_root.rglob("*")
        if p.is_file()
    }
    all_paths = sorted(set(left_files) | set(right_files))
    differences = []
    for rel in all_paths:
        if rel not in left_files or rel not in right_files:
            differences.append({"path": rel, "reason": "missing_file"})
            continue
        left_hash = sha256_file(left_files[rel])
        right_hash = sha256_file(right_files[rel])
        if left_hash != right_hash:
            differences.append(
                {
                    "path": rel,
                    "reason": "byte_mismatch",
                    "left_sha256": left_hash,
                    "right_sha256": right_hash,
                }
            )
    return {
        "identical": not differences,
        "file_count_left": len(left_files),
        "file_count_right": len(right_files),
        "differences": differences,
    }
