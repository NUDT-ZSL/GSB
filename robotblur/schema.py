"""Load and validate a generated sample bundle."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import HEIGHT, WIDTH
from .errors import (
    AngularSpeedError,
    BaselineOrderError,
    MissingBufferError,
    SchemaError,
)
from .generator import REQUIRED_FILES, sha256_bytes


@dataclass
class Bundle:
    root: Path
    manifest: dict[str, Any]
    baseline: dict[str, Any]
    k: np.ndarray
    rotations: np.ndarray
    translations: np.ndarray
    eyes: np.ndarray
    times: np.ndarray
    theta: np.ndarray
    omega: np.ndarray
    exposures: np.ndarray
    exposure: float
    frame_dt: float
    n_frames: int
    width: int
    height: int
    joint_origin: np.ndarray
    joint_axis: np.ndarray
    color: np.ndarray
    depth: np.ndarray
    normals: np.ndarray
    dynamic: np.ndarray
    flow_expected: np.ndarray
    path_expected: np.ndarray
    truth: np.ndarray

    @property
    def t_open(self) -> np.ndarray:
        return self.times - self.exposures / 2.0

    @property
    def t_close(self) -> np.ndarray:
        return self.times + self.exposures / 2.0


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise SchemaError(f"cannot read JSON file {path.name}: {exc}",
                          issues=[{"field": path.name, "message": str(exc)}]) from exc
    if not isinstance(data, dict):
        raise SchemaError(f"JSON file {path.name} must contain an object",
                          issues=[{"field": path.name, "message": "not an object"}])
    return data


def load_bundle(samples_dir: str | Path, *, validate: bool = True) -> Bundle:
    root = Path(samples_dir)
    if not root.exists() or not root.is_dir():
        raise MissingBufferError(
            f"samples directory does not exist: {root}",
            missing=["samples_dir"],
            details={"samples_dir": str(root)})

    missing = [name for name in REQUIRED_FILES if not (root / name).is_file()]
    if missing:
        raise MissingBufferError(
            f"sample bundle under {root} is missing required file(s): {', '.join(missing)}",
            missing=missing,
            details={"samples_dir": str(root)})

    manifest = _read_json(root / "manifest.json")
    baseline = _read_json(root / "baseline.json")

    issues: list[dict[str, Any]] = []
    try:
        camera = np.load(root / "camera.npz")
        trajectory = np.load(root / "joint_trajectory.npz")
        k_matrix = np.asarray(camera["k"], dtype=np.float64)
        rotations = np.asarray(camera["rotation"], dtype=np.float64)
        translations = np.asarray(camera["translation"], dtype=np.float64)
        eyes = np.asarray(camera["eye"], dtype=np.float64)
        times = np.asarray(trajectory["t"], dtype=np.float64)
        theta = np.asarray(trajectory["theta"], dtype=np.float64)
        omega = np.asarray(trajectory["omega"], dtype=np.float64)
        exposures = np.asarray(trajectory["exposure"], dtype=np.float64)
        joint_origin = np.asarray(trajectory["joint_origin"], dtype=np.float64)
        joint_axis = np.asarray(trajectory["joint_axis"], dtype=np.float64)
    except (OSError, KeyError, ValueError) as exc:
        raise SchemaError(f"cannot load camera/trajectory archives: {exc}",
                          issues=[{"field": "camera.npz/joint_trajectory.npz",
                                   "message": str(exc)}]) from exc

    color = np.load(root / "color.npy", allow_pickle=False)
    depth = np.load(root / "depth.npy", allow_pickle=False)
    normals = np.load(root / "normals.npy", allow_pickle=False)
    dynamic = np.load(root / "dynamic_mask.npy", allow_pickle=False)
    flow_expected = np.load(root / "flow_expected.npy", allow_pickle=False)
    path_expected = np.load(root / "path_expected.npy", allow_pickle=False)
    truth = np.load(root / "truth_blur.npy", allow_pickle=False)

    n_frames = int(manifest.get("n_frames", len(times)))
    width = int(manifest.get("width", WIDTH))
    height = int(manifest.get("height", HEIGHT))

    def check_shape(name: str, array: np.ndarray, expected: tuple[int, ...],
                    dtype: type | None = None) -> None:
        if array.shape != expected:
            issues.append({"field": name,
                          "message": f"shape {array.shape} != expected {expected}"})
        if dtype is not None and not np.issubdtype(array.dtype, dtype):
            issues.append({"field": name,
                          "message": f"dtype {array.dtype} not compatible with {dtype}"})

    check_shape("color.npy", color, (n_frames, height, width, 3), np.uint8)
    check_shape("depth.npy", depth, (n_frames, height, width), np.floating)
    check_shape("normals.npy", normals, (n_frames, height, width, 3), np.floating)
    check_shape("dynamic_mask.npy", dynamic, (n_frames, height, width), np.bool_)
    check_shape("flow_expected.npy", flow_expected, (n_frames, height, width, 2),
                np.floating)
    check_shape("path_expected.npy", path_expected, (n_frames, height, width),
                np.floating)
    check_shape("truth_blur.npy", truth, (n_frames, height, width, 3), np.uint8)
    check_shape("camera.npz:k", k_matrix, (3, 3), np.floating)
    check_shape("camera.npz:rotation", rotations, (n_frames, 3, 3), np.floating)
    check_shape("camera.npz:translation", translations, (n_frames, 3), np.floating)
    check_shape("joint_trajectory:t", times, (n_frames,), np.floating)
    check_shape("joint_trajectory:theta", theta, (n_frames,), np.floating)
    check_shape("joint_trajectory:omega", omega, (n_frames,), np.floating)
    check_shape("joint_trajectory:exposure", exposures, (n_frames,), np.floating)
    check_shape("joint_origin", joint_origin, (3,))
    check_shape("joint_axis", joint_axis, (3,))

    if validate and issues:
        raise SchemaError("sample bundle buffer contract validation failed",
                          issues=issues, details={"samples_dir": str(root)})

    # --- angular velocity must be finite and strictly positive -------------
    if validate:
        bad_omega = np.where(~np.isfinite(omega) | (omega <= 0.0))[0]
        if bad_omega.size:
            f = int(bad_omega[0])
            raise AngularSpeedError(
                f"frame {f} has non-positive/non-finite joint angular velocity "
                f"omega={omega[f]!r}; the swing sequence requires omega > 0",
                details={"field": "omega", "frame": f, "value": float(omega[f]),
                         "offending_frames": bad_omega.tolist()})
        if not np.all(np.isfinite(theta)) or not np.all(np.isfinite(times)):
            raise SchemaError("trajectory contains non-finite time/angle values",
                              issues=[{"field": "t/theta", "message": "non-finite"}])
        if np.any(exposures <= 0) or not np.all(np.isfinite(exposures)):
            bad = np.where(~np.isfinite(exposures) | (exposures <= 0))[0]
            raise SchemaError("per-frame exposure must be positive finite seconds",
                              issues=[{"field": "exposure", "frames": bad.tolist()}])
        frame_dt = float(manifest.get("frame_dt_s",
                                      float(np.median(np.diff(times))) if len(times) > 1 else 0.12))
        if np.any(exposures > frame_dt + 1e-9):
            raise SchemaError("exposure exceeds frame interval",
                              issues=[{"field": "exposure",
                                       "max_exposure": float(exposures.max()),
                                       "frame_dt_s": frame_dt}])

    # --- ordered baseline verification (misordering injection) -------------
    if validate:
        _validate_baseline(root, baseline, n_frames, times, color)

    return Bundle(
        root=root, manifest=manifest, baseline=baseline, k=k_matrix,
        rotations=rotations, translations=translations, eyes=eyes,
        times=times, theta=theta, omega=omega, exposures=exposures,
        exposure=float(exposures[0]), frame_dt=float(manifest.get("frame_dt_s", 0.12)),
        n_frames=n_frames, width=width, height=height,
        joint_origin=joint_origin, joint_axis=joint_axis,
        color=color, depth=depth, normals=normals, dynamic=dynamic,
        flow_expected=flow_expected, path_expected=path_expected, truth=truth,
    )


def _validate_baseline(root: Path, baseline: dict[str, Any], n_frames: int,
                       times: np.ndarray, color: np.ndarray) -> None:
    if baseline.get("schema") != "robotblur-baseline/v1":
        raise BaselineOrderError("baseline.json has an unsupported schema",
                                 details={"schema": baseline.get("schema")})
    order = baseline.get("frame_order")
    frames = baseline.get("frames")
    if not isinstance(order, list) or order != list(range(n_frames)):
        raise BaselineOrderError(
            "baseline frame_order is not the canonical ordered sequence "
            f"[0..{n_frames - 1}]; baseline is mis-ordered",
            details={"field": "frame_order", "observed": order,
                     "expected": list(range(n_frames))})
    if not isinstance(frames, list) or len(frames) != n_frames:
        raise BaselineOrderError(
            f"baseline frames must be a list of {n_frames} records",
            details={"field": "frames", "length": len(frames) if isinstance(frames, list) else None})
    frame_ids = [record.get("frame") for record in frames]
    if frame_ids != order:
        raise BaselineOrderError("baseline frames list order does not match frame_order",
                                 details={"frame_ids": frame_ids, "frame_order": order})
    timestamps = [float(record.get("t_frame", float("nan"))) for record in frames]
    if any(not np.isfinite(t) for t in timestamps) or any(
            timestamps[i + 1] <= timestamps[i] for i in range(len(timestamps) - 1)):
        raise BaselineOrderError("baseline timestamps are not strictly increasing",
                                 details={"timestamps": timestamps})
    for f, record in enumerate(frames):
        if abs(float(record.get("t_frame", -1)) - float(times[f])) > 1e-9:
            raise BaselineOrderError(
                f"baseline frame {f} timestamp does not match trajectory",
                details={"frame": f, "baseline_t": record.get("t_frame"),
                         "trajectory_t": float(times[f])})
        expected_hash = sha256_bytes(color[f].tobytes())
        if record.get("color_sha256") != expected_hash:
            raise BaselineOrderError(
                f"baseline colour hash mismatch for frame {f}; baseline/colour "
                "identity is stale or the baseline was reordered/tampered",
                details={"frame": f,
                         "baseline_sha256": record.get("color_sha256"),
                         "actual_sha256": expected_hash})
