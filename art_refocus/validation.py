"""Sequence validation and accepted-frame indexing."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .canonical import array_hash, canonical_json, focus_signature
from .config import CameraConfig, FocusConfig
from .imageops import luminance
from .io_utils import read_json, write_json


REQUIRED_FRAME_KEYS = (
    "frame_id",
    "image",
    "depth_masks",
    "layer_depths",
    "radius_truth",
    "focus_candidates_json",
    "camera_fingerprint",
)


@dataclass
class FrameRecord:
    frame_id: int
    manifest_index: int
    path: str
    image: np.ndarray
    depth_masks: np.ndarray
    layer_depths: np.ndarray
    layer_names: tuple[str, ...]
    radius_truth: np.ndarray
    radius_applied: np.ndarray | None
    focus_depth: float
    valid_mask: np.ndarray
    layer_valid_masks: np.ndarray
    mask_version: str
    embedded_mask_version: str | None
    focus_candidates: list[dict[str, Any]]
    injected_mismatch: bool

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def layer_count(self) -> int:
        return int(self.depth_masks.shape[2])


@dataclass
class ValidationIssue:
    manifest_index: int
    frame_id: int | None
    file: str
    code: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest_index": self.manifest_index,
            "frame_id": self.frame_id,
            "file": self.file,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass
class ValidationWarning:
    manifest_index: int
    frame_id: int
    code: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest_index": self.manifest_index,
            "frame_id": self.frame_id,
            "code": self.code,
            "message": self.message,
        }


@dataclass
class ValidationResult:
    sequence_dir: Path
    camera: CameraConfig
    focus: FocusConfig
    accepted: list[FrameRecord] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationWarning] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)

    @property
    def expected_shape(self) -> tuple[int, int]:
        return self.camera.height, self.camera.width

    @property
    def frame_ids(self) -> np.ndarray:
        return np.asarray([frame.frame_id for frame in self.accepted], dtype=np.int64)

    def valid_mask_stack(self) -> np.ndarray:
        return np.stack([frame.valid_mask for frame in self.accepted], axis=0)

    def layer_valid_stack(self) -> np.ndarray:
        return np.stack([frame.layer_valid_masks for frame in self.accepted], axis=0)

    def report(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "sequence_dir": str(self.sequence_dir),
            "camera": self.camera.as_dict(),
            "focus_signature": self.focus.signature,
            "expected_size": {
                "width": self.camera.width,
                "height": self.camera.height,
            },
            "manifest_frame_entries": len(self.manifest.get("frames", [])),
            "accepted_count": len(self.accepted),
            "rejected_count": len(self.issues),
            "accepted_frame_ids": [int(frame.frame_id) for frame in self.accepted],
            "rejected": [issue.as_dict() for issue in self.issues],
            "warnings": [warning.as_dict() for warning in self.warnings],
            "limits": {
                "mask_sum_tolerance": 5e-3,
                "depth_tolerance": 5e-4,
                "border_margin_fraction": 0.025,
            },
        }


def _scalar_text(data: np.lib.npyio.NpzFile, key: str) -> str | None:
    if key not in data:
        return None
    value = data[key]
    if isinstance(value, np.ndarray):
        if value.shape != ():
            return None
        value = value.item()
    return str(value)


def _scalar_int(data: np.lib.npyio.NpzFile, key: str) -> int:
    value = np.asarray(data[key])
    if value.shape != () and value.size != 1:
        raise ValueError(f"{key} must be scalar")
    return int(value.reshape(-1)[0])


def _scalar_float(data: np.lib.npyio.NpzFile, key: str, default: float | None = None) -> float:
    if key not in data:
        if default is None:
            raise KeyError(key)
        return float(default)
    value = float(np.asarray(data[key]).reshape(-1)[0])
    if not np.isfinite(value):
        raise ValueError(f"{key} must be finite")
    return value


def _parse_candidates(data: np.lib.npyio.NpzFile) -> list[dict[str, Any]]:
    raw = _scalar_text(data, "focus_candidates_json")
    if raw is None:
        raw = _scalar_text(data, "focus_candidates")
    if raw is None:
        raise ValueError("missing focus_candidates_json")
    import json

    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("embedded focus candidates must be a JSON list")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(parsed):
        if isinstance(item, dict):
            result.append(item)
        else:
            result.append({"id": f"focus_{index:03d}", "depth": item, "target_layer": index})
    return result


def _eroded_core(mask: np.ndarray, threshold: float = 0.95, radius: int = 2) -> np.ndarray:
    core = np.asarray(mask) >= threshold
    if radius <= 0:
        return core
    result = core.copy()
    height, width = core.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            shifted = np.zeros_like(core)
            y0 = max(0, dy)
            y1 = min(height, height + dy)
            x0 = max(0, dx)
            x1 = min(width, width + dx)
            shifted[y0:y1, x0:x1] = core[y0 - dy : y1 - dy, x0 - dx : x1 - dx]
            result &= shifted
    return result


def _valid_mask(
    image: np.ndarray,
    masks: np.ndarray,
    camera: CameraConfig,
    core_masks: np.ndarray,
) -> np.ndarray:
    height, width = camera.height, camera.width
    margin = max(4, int(round(min(width, height) * 0.025)))
    valid = np.zeros((height, width), dtype=bool)
    valid[margin : height - margin, margin : width - margin] = True
    valid &= np.all(np.isfinite(image), axis=2)
    valid &= np.isfinite(masks).all(axis=2)
    valid &= masks.sum(axis=2) >= 0.995
    valid &= np.max(masks, axis=2) >= 0.55
    # Keep only pixels that can support a meaningful layer-level measurement.
    valid &= np.any(core_masks, axis=2)
    return valid


def validate_sequence(
    sequence_dir: str | Path,
    camera: CameraConfig,
    focus: FocusConfig,
    *,
    write_report: str | Path | None = None,
) -> ValidationResult:
    sequence_path = Path(sequence_dir)
    manifest_path = sequence_path / "manifest.json"
    if manifest_path.exists():
        manifest = read_json(manifest_path)
    else:
        manifest = {
            "schema_version": 1,
            "frames": [
                {"frame_id": None, "file": str(path.relative_to(sequence_path))}
                for path in sorted(sequence_path.glob("*.npz"))
            ],
        }
    if not isinstance(manifest, dict):
        raise ValueError("sequence manifest must be a JSON object")
    entries = manifest.get("frames")
    if not isinstance(entries, list):
        raise ValueError("sequence manifest needs a frames list")

    result = ValidationResult(sequence_dir=sequence_path, camera=camera, focus=focus, manifest=manifest)
    seen_ids: set[int] = set()
    expected_candidate_signature = focus.signature
    expected_candidate_json = canonical_json(
        [
            {
                "id": candidate.id,
                "depth": float(candidate.depth),
                "target_layer": int(candidate.target_layer),
            }
            for candidate in focus.candidates
        ]
    )
    expected_candidate_ids = {candidate.id for candidate in focus.candidates}

    for manifest_index, entry in enumerate(entries):
        file_name = ""
        manifest_frame_id: int | None = None
        try:
            if not isinstance(entry, dict):
                raise ValueError("frame entry must be a JSON object")
            file_name = str(entry.get("file", ""))
            if not file_name:
                raise ValueError("frame entry is missing file")
            if entry.get("frame_id") is not None:
                manifest_frame_id = int(entry["frame_id"])
            frame_path = sequence_path / file_name
            if not frame_path.is_file():
                raise FileNotFoundError(f"frame file not found: {file_name}")
            with np.load(frame_path, allow_pickle=False) as data:
                for key in REQUIRED_FRAME_KEYS:
                    if key not in data:
                        raise ValueError(f"missing required array {key}")
                embedded_frame_id = _scalar_int(data, "frame_id")
                if manifest_frame_id is None:
                    manifest_frame_id = embedded_frame_id
                if manifest_frame_id != embedded_frame_id:
                    raise ValueError(
                        f"frame id conflict: manifest={manifest_frame_id}, embedded={embedded_frame_id}"
                    )
                if embedded_frame_id in seen_ids:
                    raise ValueError(f"duplicate frame id {embedded_frame_id}")

                image_source = np.asarray(data["image"])
                image = image_source.astype(np.float64)
                if np.issubdtype(image_source.dtype, np.integer) or float(np.nanmax(image)) > 1.5:
                    image = image / 255.0
                if image.ndim == 2:
                    image = np.repeat(image[:, :, None], 3, axis=2)
                if image.ndim != 3 or image.shape[2] != 3:
                    raise ValueError(f"image must be HxWx3, got {image.shape}")
                if image.shape[0] != camera.height or image.shape[1] != camera.width:
                    raise ValueError(
                        f"image size {image.shape[1]}x{image.shape[0]} does not match camera "
                        f"{camera.width}x{camera.height}"
                    )
                if not np.isfinite(image).all():
                    raise ValueError("image contains NaN or infinity")

                masks = np.asarray(data["depth_masks"], dtype=np.float64)
                if masks.ndim != 3:
                    raise ValueError(f"depth_masks must be HxWxL, got {masks.shape}")
                if masks.shape[:2] != (camera.height, camera.width):
                    raise ValueError(
                        f"depth_masks size {masks.shape[1]}x{masks.shape[0]} does not match camera"
                    )
                if masks.shape[2] != len(focus.layer_depths):
                    raise ValueError(
                        f"depth layer count {masks.shape[2]} does not match config "
                        f"{len(focus.layer_depths)}"
                    )
                if not np.isfinite(masks).all():
                    raise ValueError("depth_masks contains NaN or infinity")
                if np.any(masks < -1e-6) or np.any(masks > 1.0 + 1e-6):
                    raise ValueError("depth_masks values must be in [0, 1]")
                sums = masks.sum(axis=2)
                if np.any(np.abs(sums - 1.0) > 5e-3):
                    raise ValueError("depth_masks must sum to one at every pixel")
                if float(np.count_nonzero(sums >= 0.999)) < 0.20 * camera.width * camera.height:
                    raise ValueError("depth masks cover less than 20% of the image")

                embedded_depths = np.asarray(data["layer_depths"], dtype=np.float64).reshape(-1)
                expected_depths = np.asarray(focus.layer_depths, dtype=np.float64)
                if embedded_depths.shape != expected_depths.shape or np.any(
                    np.abs(embedded_depths - expected_depths) > 5e-4
                ):
                    raise ValueError("embedded layer depths do not match focus config")

                names = ()
                if "layer_names" in data:
                    names = tuple(str(value) for value in data["layer_names"].reshape(-1))
                if names and names != focus.layer_names:
                    raise ValueError("embedded layer names do not match focus config")

                camera_hash = _scalar_text(data, "camera_fingerprint")
                if camera_hash != camera.fingerprint:
                    raise ValueError(
                        f"camera fingerprint mismatch: frame={camera_hash}, config={camera.fingerprint}"
                    )
                manifest_camera = manifest.get("camera_fingerprint")
                if manifest_camera is not None and str(manifest_camera) != camera.fingerprint:
                    raise ValueError(
                        f"manifest camera fingerprint mismatch: {manifest_camera}"
                    )

                candidates = _parse_candidates(data)
                if len(candidates) < 2:
                    raise ValueError("at least two embedded focus candidates are required")
                normalized_candidates: list[dict[str, Any]] = []
                for candidate_index, candidate in enumerate(candidates):
                    if not isinstance(candidate, dict):
                        raise ValueError(f"embedded candidate {candidate_index} must be an object")
                    candidate_id = str(candidate.get("id", f"focus_{candidate_index:03d}"))
                    candidate_depth = float(candidate.get("depth"))
                    candidate_target = int(candidate.get("target_layer", candidate_index))
                    if not np.isfinite(candidate_depth) or candidate_depth < -0.5 or candidate_depth > 1.5:
                        raise ValueError(
                            f"embedded candidate {candidate_id!r} has invalid depth"
                        )
                    if candidate_target < 0 or candidate_target >= len(focus.layer_depths):
                        raise ValueError(
                            f"embedded candidate {candidate_id!r} has invalid target_layer"
                        )
                    normalized_candidates.append(
                        {
                            "id": candidate_id,
                            "depth": candidate_depth,
                            "target_layer": candidate_target,
                        }
                    )
                embedded_candidate_ids = {
                    candidate["id"] for candidate in normalized_candidates
                }
                missing_ids = expected_candidate_ids - embedded_candidate_ids
                if missing_ids:
                    raise ValueError(
                        "configured focus candidate(s) absent from frame: "
                        + ", ".join(sorted(missing_ids))
                    )
                embedded_signature = _scalar_text(data, "focus_signature")
                parsed_signature = focus_signature(normalized_candidates)
                focus_metadata_adjusted = (
                    parsed_signature != expected_candidate_signature
                    or (
                        embedded_signature is not None
                        and embedded_signature != expected_candidate_signature
                    )
                    or canonical_json(normalized_candidates) != expected_candidate_json
                )
                if focus_metadata_adjusted:
                    result.warnings.append(
                        ValidationWarning(
                            manifest_index=manifest_index,
                            frame_id=embedded_frame_id,
                            code="focus_config_overrides_embedded_candidates",
                            message=(
                                "configured focus depths/targets differ from embedded metadata; "
                                "configured candidate values take precedence"
                            ),
                        )
                    )

                truth = np.asarray(data["radius_truth"], dtype=np.float64).reshape(-1)
                if truth.shape != expected_depths.shape:
                    raise ValueError(
                        f"radius_truth length {truth.size} != layer count {expected_depths.size}"
                    )
                if not np.isfinite(truth).all() or np.any(truth < 0.0):
                    raise ValueError("radius_truth must be finite and non-negative")
                applied = None
                if "radius_applied" in data:
                    candidate_applied = np.asarray(data["radius_applied"], dtype=np.float64).reshape(-1)
                    if candidate_applied.shape == expected_depths.shape:
                        applied = candidate_applied
                focus_depth = _scalar_float(data, "focus_depth", default=float("nan"))
                if not np.isfinite(focus_depth):
                    raise ValueError("focus_depth must be finite")
                if focus_depth < -0.5 or focus_depth > 1.5:
                    raise ValueError("focus_depth outside normalized range")

                core_masks = np.stack(
                    [
                        _eroded_core(masks[:, :, layer], threshold=0.999, radius=8)
                        for layer in range(masks.shape[2])
                    ],
                    axis=2,
                )
                valid = _valid_mask(image, masks, camera, core_masks)
                if int(valid.sum()) < 0.1 * camera.width * camera.height:
                    raise ValueError("effective valid region is smaller than 10% of the image")

                embedded_mask_version = _scalar_text(data, "mask_version")
                mask_version = array_hash(masks, expected_depths)
                injected_mismatch = bool(
                    np.asarray(data["injected_mismatch"]).reshape(-1)[0]
                    if "injected_mismatch" in data
                    else False
                )
                record = FrameRecord(
                    frame_id=embedded_frame_id,
                    manifest_index=manifest_index,
                    path=str(frame_path.relative_to(sequence_path)),
                    image=image.astype(np.float32),
                    depth_masks=masks.astype(np.float32),
                    layer_depths=embedded_depths.astype(np.float32),
                    layer_names=names or focus.layer_names,
                    radius_truth=truth.astype(np.float32),
                    radius_applied=applied.astype(np.float32) if applied is not None else None,
                    focus_depth=float(focus_depth),
                    valid_mask=valid.astype(bool),
                    layer_valid_masks=core_masks.astype(bool),
                    mask_version=mask_version,
                    embedded_mask_version=embedded_mask_version,
                    focus_candidates=normalized_candidates,
                    injected_mismatch=injected_mismatch,
                )
                seen_ids.add(embedded_frame_id)
                result.accepted.append(record)
        except Exception as exc:  # keep the batch alive and report the rejected entry
            issue_frame_id = manifest_frame_id
            result.issues.append(
                ValidationIssue(
                    manifest_index=manifest_index,
                    frame_id=issue_frame_id,
                    file=file_name,
                    code=_issue_code(exc),
                    reason=str(exc),
                )
            )

    result.accepted.sort(key=lambda frame: frame.frame_id)
    if write_report is not None:
        report_path = Path(write_report)
        text = result.report()
        if result.issues:
            text["decision"] = "rejected_entries_present_but_batch_continued"
        elif result.warnings:
            text["decision"] = "accepted_with_focus_configuration_warnings"
        else:
            text["decision"] = "all_frames_accepted"
        write_json(report_path, text)
    return result


def _issue_code(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "missing_file"
    message = str(exc).lower()
    if "conflict" in message or "duplicate" in message:
        return "frame_id_conflict"
    if "size" in message or "shape" in message:
        return "size_or_shape"
    if "camera" in message:
        return "camera_mismatch"
    if "focus" in message:
        return "focus_mismatch"
    if "mask" in message:
        return "mask_invalid"
    if "radius" in message:
        return "radius_truth_invalid"
    return "frame_invalid"

