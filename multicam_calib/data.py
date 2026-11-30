"""Input loading and observation validation."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from .errors import CalibrationError
from .geometry import board_quadrant_counts, hull_area, image_quadrant_counts


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path, error_code, label):
    path = Path(path)
    if not path.exists():
        raise CalibrationError(
            "INPUT_NOT_FOUND",
            f"{label} does not exist: {path}",
            {"path": str(path), "kind": label},
            exit_code=2,
        )
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise CalibrationError(
            error_code,
            f"{label} is not valid JSON: {exc}",
            {"path": str(path), "line": exc.lineno, "column": exc.colno},
            exit_code=3,
        ) from exc
    except OSError as exc:
        raise CalibrationError(
            "INPUT_READ_ERROR",
            f"cannot read {label}: {exc}",
            {"path": str(path)},
            exit_code=2,
        ) from exc


class BoardConfig:
    """Planar target with a regular marker grid."""

    def __init__(self, config, source_path=None):
        if not isinstance(config, dict):
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board configuration must be a JSON object",
                exit_code=3,
            )
        self.raw = config
        self.source_path = str(source_path) if source_path else None
        try:
            self.cols = int(config["cols"])
            self.rows = int(config["rows"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board config requires integer 'cols' and 'rows'",
                exit_code=3,
            ) from exc
        if self.cols < 2 or self.rows < 2:
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board grid must have at least 2 columns and 2 rows",
                exit_code=3,
            )
        spacing = config.get("spacing_mm", config.get("spacing"))
        if isinstance(spacing, (int, float)):
            spacing_x = spacing_y = float(spacing)
        elif isinstance(spacing, (list, tuple)) and len(spacing) == 2:
            spacing_x, spacing_y = float(spacing[0]), float(spacing[1])
        else:
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board config requires positive 'spacing_mm' (scalar or [x, y])",
                exit_code=3,
            )
        if not (math.isfinite(spacing_x) and math.isfinite(spacing_y)):
            raise CalibrationError("BOARD_FORMAT_INVALID", "board spacing must be finite", exit_code=3)
        if spacing_x <= 0 or spacing_y <= 0:
            raise CalibrationError("BOARD_FORMAT_INVALID", "board spacing must be positive", exit_code=3)
        self.spacing_x = spacing_x
        self.spacing_y = spacing_y
        origin = config.get("origin_mm", [0.0, 0.0])
        if not isinstance(origin, (list, tuple)) or len(origin) != 2:
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board 'origin_mm' must be [x, y]",
                exit_code=3,
            )
        self.origin = np.asarray(origin, dtype=float)
        marker_ids = config.get("marker_ids")
        if marker_ids is None:
            marker_ids = [
                [row * self.cols + col for col in range(self.cols)]
                for row in range(self.rows)
            ]
        if not isinstance(marker_ids, list) or len(marker_ids) != self.rows:
            raise CalibrationError(
                "BOARD_FORMAT_INVALID",
                "board 'marker_ids' must be a rows x cols array",
                exit_code=3,
            )
        self.marker_ids = []
        seen = set()
        for row in marker_ids:
            if not isinstance(row, list) or len(row) != self.cols:
                raise CalibrationError(
                    "BOARD_FORMAT_INVALID",
                    "board 'marker_ids' must be a rows x cols array",
                    exit_code=3,
                )
            parsed_row = []
            for value in row:
                try:
                    marker_id = int(value)
                except (TypeError, ValueError) as exc:
                    raise CalibrationError(
                        "BOARD_FORMAT_INVALID",
                        "marker ids must be integers",
                        exit_code=3,
                    ) from exc
                if marker_id in seen:
                    raise CalibrationError(
                        "BOARD_FORMAT_INVALID",
                        f"duplicate marker id in board config: {marker_id}",
                        exit_code=3,
                    )
                seen.add(marker_id)
                parsed_row.append(marker_id)
            self.marker_ids.append(parsed_row)
        self.coords = {}
        for row in range(self.rows):
            for col in range(self.cols):
                self.coords[self.marker_ids[row][col]] = np.array(
                    [
                        self.origin[0] + col * self.spacing_x,
                        self.origin[1] + row * self.spacing_y,
                    ],
                    dtype=float,
                )
        self.expected_ids = set(self.coords)
        self.width_mm = (self.cols - 1) * self.spacing_x
        self.height_mm = (self.rows - 1) * self.spacing_y
        self.bbox_area_mm2 = max(self.width_mm * self.height_mm, 1e-12)
        self.min_corner = np.array([self.origin[0], self.origin[1]], dtype=float)
        self.max_corner = np.array(
            [
                self.origin[0] + self.width_mm,
                self.origin[1] + self.height_mm,
            ],
            dtype=float,
        )

    def all_points(self):
        return np.asarray(
            [self.coords[marker_id] for row in self.marker_ids for marker_id in row],
            dtype=float,
        )

    def points_for_ids(self, marker_ids):
        return np.asarray([self.coords[int(marker_id)] for marker_id in marker_ids], dtype=float)

    def summary(self):
        return {
            "cols": self.cols,
            "rows": self.rows,
            "spacing_mm": [self.spacing_x, self.spacing_y],
            "origin_mm": self.origin.tolist(),
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "marker_count": self.cols * self.rows,
            "marker_ids_row_major": [
                marker_id for row in self.marker_ids for marker_id in row
            ],
            "units": "mm",
        }


def _discover_observations(input_path):
    path = Path(input_path)
    if path.is_file():
        return path
    if not path.exists():
        raise CalibrationError(
            "INPUT_NOT_FOUND",
            f"observation input does not exist: {path}",
            {"path": str(path)},
            exit_code=2,
        )
    direct = path / "observations.json"
    if direct.exists():
        return direct
    camera_dir = path / "cameras"
    if camera_dir.is_dir():
        files = sorted(camera_dir.glob("*.json"))
        if files:
            return camera_dir
    raise CalibrationError(
        "OBSERVATION_FILE_NOT_FOUND",
        "observation directory must contain observations.json or cameras/*.json",
        {"path": str(path)},
        exit_code=2,
    )


def _load_camera_files(directory):
    cameras = []
    tie_points = []
    for camera_file in sorted(Path(directory).glob("*.json")):
        document = load_json(camera_file, "OBSERVATION_FORMAT_INVALID", "camera observation file")
        if isinstance(document, dict) and "camera" in document:
            camera = document["camera"]
            if "tie_points" in document:
                tie_points.extend(document["tie_points"])
        else:
            camera = document
        if not isinstance(camera, dict):
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera file must contain a camera object: {camera_file}",
                {"path": str(camera_file)},
                exit_code=3,
            )
        cameras.append(camera)
    tie_file = Path(directory).parent / "tie_points.json"
    if tie_file.exists():
        document = load_json(tie_file, "OBSERVATION_FORMAT_INVALID", "tie point file")
        if isinstance(document, dict):
            tie_points.extend(document.get("tie_points", []))
        elif isinstance(document, list):
            tie_points.extend(document)
    return {
        "schema_version": "1.0",
        "cameras": cameras,
        "tie_points": tie_points,
    }


def load_observations(input_path):
    discovered = _discover_observations(input_path)
    if discovered.is_dir():
        document = _load_camera_files(discovered)
        source_files = sorted(str(path) for path in discovered.glob("*.json"))
        primary_path = discovered
    else:
        document = load_json(discovered, "OBSERVATION_FORMAT_INVALID", "observation file")
        source_files = [str(discovered)]
        primary_path = discovered
    if not isinstance(document, dict):
        raise CalibrationError(
            "OBSERVATION_FORMAT_INVALID",
            "observation document must be a JSON object",
            {"path": str(primary_path)},
            exit_code=3,
        )
    if not isinstance(document.get("cameras"), list) or not document["cameras"]:
        raise CalibrationError(
            "OBSERVATION_FORMAT_INVALID",
            "observation document requires a non-empty 'cameras' array",
            {"path": str(primary_path)},
            exit_code=3,
        )
    return document, {
        "path": str(primary_path),
        "files": source_files,
        "sha256": sha256_file(discovered if discovered.is_file() else Path(source_files[0])),
        "file_sha256": {path: sha256_file(path) for path in source_files},
    }


def _as_pixel_list(raw_pixels):
    parsed = []
    for value in raw_pixels:
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            parsed.append(None)
            continue
        try:
            x, y = float(value[0]), float(value[1])
        except (TypeError, ValueError):
            parsed.append(None)
            continue
        parsed.append(np.array([x, y], dtype=float))
    return parsed


def validate_dataset(document, board, thresholds):
    require_complete = bool(thresholds.get("require_complete_board", True))
    min_markers = int(thresholds.get("min_markers_per_frame", 8))
    pixel_margin = float(thresholds.get("pixel_bounds_margin_px", 0.0))
    cameras_out = []
    camera_ids = set()
    global_issues = []
    for camera_index, raw_camera in enumerate(document.get("cameras", [])):
        if not isinstance(raw_camera, dict):
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera entry {camera_index} must be an object",
                exit_code=3,
            )
        camera_id = raw_camera.get("id", raw_camera.get("camera_id"))
        if camera_id is None:
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera entry {camera_index} has no 'id'",
                exit_code=3,
            )
        camera_id = str(camera_id)
        if camera_id in camera_ids:
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"duplicate camera id: {camera_id}",
                exit_code=3,
            )
        camera_ids.add(camera_id)
        try:
            width = float(raw_camera["width"])
            height = float(raw_camera["height"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera {camera_id} requires numeric width and height",
                exit_code=3,
            ) from exc
        if width <= 0 or height <= 0:
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera {camera_id} width and height must be positive",
                exit_code=3,
            )
        raw_frames = raw_camera.get("frames", [])
        if not isinstance(raw_frames, list):
            raise CalibrationError(
                "OBSERVATION_FORMAT_INVALID",
                f"camera {camera_id} 'frames' must be an array",
                exit_code=3,
            )
        frames = []
        seen_frame_ids = set()
        valid_pixels_for_coverage = []
        valid_board_points_for_coverage = []
        observed_marker_ids = set()
        for frame_index, raw_frame in enumerate(raw_frames):
            frame_id = str(raw_frame.get("frame_id", f"frame_{frame_index:04d}")) if isinstance(raw_frame, dict) else f"frame_{frame_index:04d}"
            issues = []
            marker_ids = []
            pixels = []
            valid_indices = []
            if not isinstance(raw_frame, dict):
                issues.append(
                    {
                        "code": "UNPARSEABLE_FRAME",
                        "message": "frame entry is not an object",
                    }
                )
            else:
                raw_ids = raw_frame.get("marker_ids", raw_frame.get("ids"))
                raw_pixels = raw_frame.get("pixels", raw_frame.get("pixel_coordinates"))
                if not isinstance(raw_ids, list):
                    issues.append(
                        {
                            "code": "LENGTH_MISMATCH",
                            "message": "frame 'marker_ids' must be an array",
                        }
                    )
                    raw_ids = []
                if not isinstance(raw_pixels, list):
                    issues.append(
                        {
                            "code": "LENGTH_MISMATCH",
                            "message": "frame 'pixels' must be an array",
                        }
                    )
                    raw_pixels = []
                if len(raw_ids) != len(raw_pixels):
                    issues.append(
                        {
                            "code": "LENGTH_MISMATCH",
                            "message": "marker_ids and pixels have different lengths",
                            "metrics": {"marker_id_count": len(raw_ids), "pixel_count": len(raw_pixels)},
                        }
                    )
                for raw_id in raw_ids:
                    try:
                        marker_ids.append(int(raw_id))
                    except (TypeError, ValueError):
                        marker_ids.append(None)
                pixels = _as_pixel_list(raw_pixels)
            duplicate_ids = sorted(
                {
                    marker_id
                    for marker_id in marker_ids
                    if marker_id is not None and marker_ids.count(marker_id) > 1
                }
            )
            unknown_ids = sorted(
                {
                    marker_id
                    for marker_id in marker_ids
                    if marker_id is not None and marker_id not in board.expected_ids
                }
            )
            parsed_ids = [marker_id for marker_id in marker_ids if marker_id is not None]
            missing_ids = sorted(board.expected_ids - set(parsed_ids))
            if duplicate_ids:
                issues.append(
                    {
                        "code": "DUPLICATE_MARKER_IDS",
                        "message": "frame contains duplicate marker ids",
                        "metrics": {"duplicate_marker_ids": duplicate_ids},
                    }
                )
            if unknown_ids:
                issues.append(
                    {
                        "code": "UNKNOWN_MARKER_IDS",
                        "message": "frame contains marker ids not present on the board",
                        "metrics": {"unknown_marker_ids": unknown_ids},
                    }
                )
            if require_complete and missing_ids:
                issues.append(
                    {
                        "code": "MISSING_MARKERS",
                        "message": "frame does not contain every configured board marker",
                        "metrics": {
                            "missing_count": len(missing_ids),
                            "missing_marker_ids": missing_ids,
                        },
                    }
                )
            seen_ids = set()
            out_of_bounds = []
            nonfinite = []
            for index, (marker_id, pixel) in enumerate(zip(marker_ids, pixels)):
                if marker_id is None or pixel is None:
                    continue
                if marker_id in seen_ids or marker_id not in board.expected_ids:
                    continue
                seen_ids.add(marker_id)
                if not np.isfinite(pixel).all():
                    nonfinite.append(marker_id)
                    continue
                if (
                    pixel[0] < -pixel_margin
                    or pixel[0] > width - 1.0 + pixel_margin
                    or pixel[1] < -pixel_margin
                    or pixel[1] > height - 1.0 + pixel_margin
                ):
                    out_of_bounds.append(marker_id)
                    continue
                valid_indices.append(index)
            if nonfinite:
                issues.append(
                    {
                        "code": "NONFINITE_COORDINATES",
                        "message": "frame contains non-finite pixel coordinates",
                        "metrics": {"marker_ids": nonfinite},
                    }
                )
            if out_of_bounds:
                issues.append(
                    {
                        "code": "PIXEL_OUT_OF_BOUNDS",
                        "message": "frame contains pixels outside the image",
                        "metrics": {
                            "image_size": [width, height],
                            "marker_ids": out_of_bounds,
                            "count": len(out_of_bounds),
                        },
                    }
                )
            if len(valid_indices) < min_markers:
                issues.append(
                    {
                        "code": "TOO_FEW_MARKERS",
                        "message": "frame has fewer usable markers than required",
                        "metrics": {"usable_markers": len(valid_indices), "minimum": min_markers},
                    }
                )
            if frame_id in seen_frame_ids:
                issues.append(
                    {
                        "code": "DUPLICATE_FRAME_ID",
                        "message": "frame_id is duplicated within the camera",
                    }
                )
            seen_frame_ids.add(frame_id)
            valid = len(issues) == 0
            frame_board_points = np.empty((0, 2), dtype=float)
            frame_pixels = np.empty((0, 2), dtype=float)
            frame_marker_ids = np.empty((0,), dtype=int)
            if valid_indices:
                frame_marker_ids = np.asarray([marker_ids[i] for i in valid_indices], dtype=int)
                frame_pixels = np.asarray([pixels[i] for i in valid_indices], dtype=float)
                frame_board_points = board.points_for_ids(frame_marker_ids)
            if valid:
                valid_pixels_for_coverage.append(frame_pixels)
                valid_board_points_for_coverage.append(frame_board_points)
                observed_marker_ids.update(frame_marker_ids.tolist())
            frames.append(
                {
                    "frame_id": frame_id,
                    "valid": bool(valid),
                    "issues": issues,
                    "marker_ids": frame_marker_ids,
                    "pixels": frame_pixels,
                    "board_xy": frame_board_points,
                    "reported_marker_count": len(marker_ids),
                    "usable_marker_count": int(len(frame_marker_ids)),
                }
            )
        valid_frames = [frame for frame in frames if frame["valid"]]
        if valid_frames:
            all_pixels = np.concatenate([frame["pixels"] for frame in valid_frames], axis=0)
            all_board_points = np.concatenate([frame["board_xy"] for frame in valid_frames], axis=0)
            image_fraction = hull_area(all_pixels) / max(width * height, 1e-12)
            board_fraction = hull_area(all_board_points) / board.bbox_area_mm2
            image_quadrants = image_quadrant_counts(all_pixels, width, height)
            board_quadrants = board_quadrant_counts(all_board_points)
        else:
            image_fraction = 0.0
            board_fraction = 0.0
            image_quadrants = [0, 0, 0, 0]
            board_quadrants = [0, 0, 0, 0]
        total_image_quadrant = sum(image_quadrants)
        total_board_quadrant = sum(board_quadrants)
        coverage = {
            "valid_frames": len(valid_frames),
            "total_frames": len(frames),
            "unique_markers_observed": len(observed_marker_ids),
            "marker_coverage_fraction": len(observed_marker_ids) / max(len(board.expected_ids), 1),
            "board_area_fraction": float(board_fraction),
            "image_area_fraction": float(image_fraction),
            "image_quadrant_counts": image_quadrants,
            "image_quadrant_fractions": [
                float(value / total_image_quadrant) if total_image_quadrant else 0.0
                for value in image_quadrants
            ],
            "board_quadrant_counts": board_quadrants,
            "board_quadrant_fractions": [
                float(value / total_board_quadrant) if total_board_quadrant else 0.0
                for value in board_quadrants
            ],
        }
        cameras_out.append(
            {
                "id": camera_id,
                "width": width,
                "height": height,
                "frames": frames,
                "coverage": coverage,
                "valid_frame_count": len(valid_frames),
                "invalid_frame_count": len(frames) - len(valid_frames),
            }
        )
    tie_points = []
    seen_point_ids = set()
    raw_tie_points = document.get("tie_points", [])
    if raw_tie_points is None:
        raw_tie_points = []
    if not isinstance(raw_tie_points, list):
        raise CalibrationError(
            "OBSERVATION_FORMAT_INVALID",
            "'tie_points' must be an array",
            exit_code=3,
        )
    for point_index, raw_point in enumerate(raw_tie_points):
        if not isinstance(raw_point, dict):
            global_issues.append(
                {
                    "code": "INVALID_TIE_POINT",
                    "message": f"tie point entry {point_index} is not an object",
                }
            )
            continue
        point_id = raw_point.get("point_id", raw_point.get("id"))
        if point_id is None:
            global_issues.append(
                {
                    "code": "INVALID_TIE_POINT",
                    "message": f"tie point entry {point_index} has no point_id",
                }
            )
            continue
        point_id = str(point_id)
        if point_id in seen_point_ids:
            global_issues.append(
                {
                    "code": "DUPLICATE_TIE_POINT_ID",
                    "message": f"duplicate tie point id: {point_id}",
                }
            )
            continue
        seen_point_ids.add(point_id)
        observations = []
        raw_observations = raw_point.get("observations", [])
        if not isinstance(raw_observations, list):
            raw_observations = []
        for obs_index, raw_obs in enumerate(raw_observations):
            if not isinstance(raw_obs, dict):
                continue
            camera_id = raw_obs.get("camera_id", raw_obs.get("camera"))
            if camera_id is None:
                continue
            camera_id = str(camera_id)
            pixel = raw_obs.get("pixel", raw_obs.get("pixels"))
            if not isinstance(pixel, (list, tuple)) or len(pixel) != 2:
                continue
            try:
                pixel = np.array([float(pixel[0]), float(pixel[1])], dtype=float)
            except (TypeError, ValueError):
                continue
            observations.append(
                {
                    "camera_id": camera_id,
                    "frame_id": str(raw_obs.get("frame_id", raw_point.get("frame_id", ""))),
                    "pixel": pixel,
                    "reported": True,
                }
            )
        tie_points.append(
            {
                "point_id": point_id,
                "observations": observations,
            }
        )
    return {
        "cameras": cameras_out,
        "tie_points": tie_points,
        "global_issues": global_issues,
    }

