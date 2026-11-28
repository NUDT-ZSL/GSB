"""Scene project loading and boundary validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import TaaError, first_bad_pixel


@dataclass
class FrameData:
    index: int
    view: np.ndarray
    projection: np.ndarray
    models: np.ndarray
    depth: np.ndarray
    normals: np.ndarray
    color: np.ndarray
    history_color: np.ndarray
    history_depth: np.ndarray
    history_normals: np.ndarray
    reference: np.ndarray
    object_id: np.ndarray
    truth_motion: np.ndarray
    truth_confidence: np.ndarray
    truth_fast_motion: np.ndarray
    path: Path


class Scene:
    def __init__(self, root: str | Path, *, validate_all: bool = False) -> None:
        self.root = Path(root).resolve()
        self.meta = self._read_json(self.root / "scene.json", None)
        self.manifest = self._read_json(self.root / "scene_manifest.json", None)
        if not isinstance(self.meta.get("config"), dict):
            raise TaaError("E_METADATA", "scene.json does not contain a configuration", path=str(self.root / "scene.json"))
        self.config: dict[str, Any] = self.meta["config"]
        self.width = int(self.config["width"])
        self.height = int(self.config["height"])
        self.frame_count = int(self.config["frame_count"])
        self.object_names = list(self.meta.get("object_names", []))
        self.signature = str(self.manifest.get("scene_signature", ""))
        if not self.signature:
            raise TaaError("E_METADATA", "scene manifest has no scene_signature", path=str(self.root))
        self.frames_dir = self.root / "frames"
        if validate_all:
            for frame in range(self.frame_count):
                self.load_frame(frame)

    @staticmethod
    def _read_json(path: Path, frame: int | None) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TaaError("E_METADATA", "required scene metadata is missing", frame=frame, path=str(path)) from exc
        except json.JSONDecodeError as exc:
            raise TaaError(
                "E_METADATA",
                f"scene metadata JSON is invalid: {exc.msg}",
                frame=frame,
                path=str(path),
                details={"line": exc.lineno, "column": exc.colno},
            ) from exc
        if not isinstance(data, dict):
            raise TaaError("E_METADATA", "scene metadata root must be an object", frame=frame, path=str(path))
        return data

    def frame_path(self, frame: int) -> Path:
        return self.frames_dir / f"{frame:06d}"

    def _load(self, path: Path, frame: int) -> np.ndarray:
        try:
            return np.load(path, allow_pickle=False)
        except FileNotFoundError as exc:
            raise TaaError(
                "E_MISSING_FRAME",
                f"required frame file is missing: {path.name}",
                frame=frame,
                path=str(path),
            ) from exc

    def load_frame(self, frame: int) -> FrameData:
        if frame < 0 or frame >= self.frame_count:
            raise TaaError(
                "E_MISSING_FRAME",
                f"frame index {frame} is outside [0, {self.frame_count - 1}]",
                frame=frame,
                path=str(self.frames_dir),
            )
        frame_dir = self.frame_path(frame)
        if not frame_dir.is_dir():
            raise TaaError("E_MISSING_FRAME", "frame directory is missing", frame=frame, path=str(frame_dir))

        view = self._load(frame_dir / "view.npy", frame)
        projection = self._load(frame_dir / "projection.npy", frame)
        models_raw = self._load(frame_dir / "models.npz", frame)
        try:
            model_keys = sorted(models_raw.files, key=lambda item: int(item.rsplit("_", 1)[1]))
            models = np.stack([np.asarray(models_raw[key], dtype=np.float64) for key in model_keys], axis=0)
        finally:
            if hasattr(models_raw, "close"):
                models_raw.close()
        depth = np.asarray(self._load(frame_dir / "depth.npy", frame))
        normals = np.asarray(self._load(frame_dir / "normals.npy", frame))
        color = np.asarray(self._load(frame_dir / "color.npy", frame))
        history_color = np.asarray(self._load(frame_dir / "history_color.npy", frame))
        history_depth = np.asarray(self._load(frame_dir / "history_depth.npy", frame))
        history_normals = np.asarray(self._load(frame_dir / "history_normals.npy", frame))
        reference = np.asarray(self._load(frame_dir / "reference.npy", frame))
        object_id = np.asarray(self._load(frame_dir / "object_id.npy", frame))
        truth_motion = np.asarray(self._load(frame_dir / "motion_truth.npy", frame))
        truth_confidence = np.asarray(self._load(frame_dir / "motion_confidence_truth.npy", frame))
        truth_fast = np.asarray(self._load(frame_dir / "fast_motion_labels.npy", frame))

        self._validate_frame_arrays(
            frame,
            frame_dir,
            view,
            projection,
            models,
            depth,
            normals,
            color,
            history_color,
            history_depth,
            history_normals,
            reference,
            object_id,
            truth_motion,
            truth_confidence,
            truth_fast,
        )
        self._validate_supplied_motion(frame, frame_dir)
        return FrameData(
            index=frame,
            view=view.astype(np.float64),
            projection=projection.astype(np.float64),
            models=models,
            depth=depth.astype(np.float32),
            normals=normals.astype(np.float32),
            color=color.astype(np.float32),
            history_color=history_color.astype(np.float32),
            history_depth=history_depth.astype(np.float32),
            history_normals=history_normals.astype(np.float32),
            reference=reference.astype(np.float32),
            object_id=object_id.astype(np.int16),
            truth_motion=truth_motion.astype(np.float32),
            truth_confidence=truth_confidence.astype(np.float32),
            truth_fast_motion=truth_fast.astype(bool),
            path=frame_dir,
        )

    def _validate_frame_arrays(
        self,
        frame: int,
        frame_dir: Path,
        view: np.ndarray,
        projection: np.ndarray,
        models: np.ndarray,
        depth: np.ndarray,
        normals: np.ndarray,
        color: np.ndarray,
        history_color: np.ndarray,
        history_depth: np.ndarray,
        history_normals: np.ndarray,
        reference: np.ndarray,
        object_id: np.ndarray,
        truth_motion: np.ndarray,
        truth_confidence: np.ndarray,
        truth_fast: np.ndarray,
    ) -> None:
        expected_image = (self.height, self.width)
        expected_color = expected_image + (3,)
        checks = {
            "view.npy": (view.shape, (4, 4)),
            "projection.npy": (projection.shape, (4, 4)),
            "depth.npy": (depth.shape, expected_image),
            "normals.npy": (normals.shape, expected_color),
            "color.npy": (color.shape, expected_color),
            "history_depth.npy": (history_depth.shape, expected_image),
            "history_normals.npy": (history_normals.shape, expected_color),
            "reference.npy": (reference.shape, expected_color),
            "object_id.npy": (object_id.shape, expected_image),
            "motion_truth.npy": (truth_motion.shape, expected_image + (2,)),
            "motion_confidence_truth.npy": (truth_confidence.shape, expected_image),
            "fast_motion_labels.npy": (truth_fast.shape, expected_image),
        }
        for name, (actual, expected) in checks.items():
            if tuple(actual) != tuple(expected):
                raise TaaError(
                    "E_BUFFER_SIZE",
                    f"{name} has shape {tuple(actual)}, expected {tuple(expected)}",
                    frame=frame,
                    path=str(frame_dir / name),
                )
        if history_color.shape != expected_color:
            raise TaaError(
                "E_HISTORY_SIZE",
                f"history color has shape {tuple(history_color.shape)}, expected {tuple(expected_color)}",
                frame=frame,
                path=str(frame_dir / "history_color.npy"),
                details={"history_shape": list(history_color.shape), "current_shape": list(expected_color)},
            )
        if models.ndim != 3 or models.shape[1:] != (4, 4):
            raise TaaError(
                "E_BUFFER_SIZE",
                f"models.npz has invalid transform shape {models.shape}",
                frame=frame,
                path=str(frame_dir / "models.npz"),
            )
        if not np.all(np.isfinite(view)) or not np.all(np.isfinite(projection)):
            raise TaaError(
                "E_BUFFER_SIZE",
                "camera matrices contain non-finite values",
                frame=frame,
                path=str(frame_dir / "view.npy"),
            )
        depth64 = depth.astype(np.float64)
        if not np.any(depth64 != 0.0):
            raise TaaError(
                "E_DEPTH_ZERO",
                "depth buffer is entirely zero",
                frame=frame,
                path=str(frame_dir / "depth.npy"),
            )
        bad_depth = ~np.isfinite(depth64) | (depth64 <= 0.0)
        if np.any(bad_depth):
            row, col = first_bad_pixel(bad_depth)
            raise TaaError(
                "E_DEPTH_INVALID",
                "depth contains NaN, Inf, or non-positive values",
                frame=frame,
                path=str(frame_dir / "depth.npy"),
                row=row,
                col=col,
                details={"invalid_pixel_count": int(np.count_nonzero(bad_depth))},
            )
        for name, arr in (
            ("normals.npy", normals),
            ("color.npy", color),
            ("history_color.npy", history_color),
            ("history_normals.npy", history_normals),
            ("reference.npy", reference),
            ("motion_truth.npy", truth_motion),
            ("motion_confidence_truth.npy", truth_confidence),
        ):
            if not np.all(np.isfinite(arr)):
                raise TaaError(
                    "E_BUFFER_SIZE",
                    f"{name} contains non-finite values",
                    frame=frame,
                    path=str(frame_dir / name),
                )

    def _validate_supplied_motion(self, frame: int, frame_dir: Path) -> None:
        path = frame_dir / "motion_vectors.npy"
        if not path.exists():
            return
        motion = np.load(path, allow_pickle=False)
        if motion.shape != (self.height, self.width, 2):
            raise TaaError(
                "E_BUFFER_SIZE",
                f"supplied motion field has shape {motion.shape}, expected {(self.height, self.width, 2)}",
                frame=frame,
                path=str(path),
            )
        motion64 = motion.astype(np.float64)
        nonfinite = ~np.all(np.isfinite(motion64), axis=-1)
        max_px = float(self.config.get("taa", {}).get("motion_confidence_max_px", 256.0))
        ys, xs = np.indices((self.height, self.width), dtype=np.float64)
        target_x = xs + motion64[..., 0]
        target_y = ys + motion64[..., 1]
        out_of_range = (
            (target_x < -max_px)
            | (target_x > self.width - 1 + max_px)
            | (target_y < -max_px)
            | (target_y > self.height - 1 + max_px)
        )
        bad = nonfinite | out_of_range
        if np.any(bad):
            row, col = first_bad_pixel(bad)
            raise TaaError(
                "E_MOTION_OUT_OF_RANGE",
                "supplied motion vector is non-finite or outside the allowed image range",
                frame=frame,
                path=str(path),
                row=row,
                col=col,
                details={
                    "pixel_count": int(np.count_nonzero(bad)),
                    "allowed_overshoot_px": max_px,
                    "motion_at_pixel": motion[row, col].tolist(),
                },
            )


def load_scene(root: str | Path, *, validate_all: bool = False) -> Scene:
    return Scene(root, validate_all=validate_all)
