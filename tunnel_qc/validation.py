"""Dataset loading and business-coded validation.

A dataset is rejected before statistics if geometry, bit depth, source-frame
coverage or mileage calibration are inconsistent.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import default_thresholds


BUSINESS_CODES = {
    "E_INPUT_MISSING": "required input file is missing",
    "E_INPUT_INVALID": "input file cannot be parsed",
    "E_GEOMETRY_MISMATCH": "panorama or source-frame geometry does not match the index",
    "E_BITDEPTH_MISMATCH": "image mode / bit depth does not match the declared 8-bit grayscale contract",
    "E_INDEX_SCHEMA": "source index is malformed",
    "E_INDEX_COVERAGE_GAP": "source-frame coverage has a gap or does not cover the panorama",
    "E_INDEX_OVERLAP_MISMATCH": "declared overlap ranges are inconsistent with frame placement",
    "E_MISSING_SOURCE_FRAME": "a source frame is referenced but absent",
    "E_SEAM_OUT_OF_BOUNDS": "seam coordinate is outside the panorama",
    "E_SEAM_FRAME_REFERENCE": "seam references an unknown source frame",
    "E_MILEAGE_PIXEL_MISMATCH": "mileage calibration is not a consistent linear pixel-column mapping",
    "E_CALIBRATION_INVALID": "mileage calibration table is ordered incorrectly or is too short",
}


@dataclass
class ValidationIssue:
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


@dataclass
class Dataset:
    root: Path
    panorama: np.ndarray
    panorama_mode: str
    source_index: dict[str, Any]
    frames: dict[str, np.ndarray]
    frame_meta: dict[str, dict[str, Any]]
    calibration: dict[str, Any]
    seams: list[dict[str, Any]]
    file_hashes: dict[str, str]
    thresholds: dict[str, Any]


class ValidationRejected(RuntimeError):
    def __init__(self, issues: list[ValidationIssue]):
        self.issues = issues
        super().__init__(issues[0].message if issues else "validation failed")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _reject_result(issues: list[ValidationIssue]) -> dict[str, Any]:
    primary = issues[0]
    return {
        "status": "rejected",
        "code": primary.code,
        "message": primary.message,
        "issues": [issue.as_dict() for issue in issues],
        "statistics_run": False,
        "codes_reference": BUSINESS_CODES,
    }


def _load_gray(path: Path) -> tuple[np.ndarray, str]:
    with Image.open(path) as img:
        mode = img.mode
        arr = np.array(img)
    return arr, mode


def _check_gray_8bit(arr: np.ndarray, mode: str, where: str,
                     issues: list[ValidationIssue], declared_bits: Any = None) -> bool:
    ok = mode == "L" and arr.dtype == np.uint8 and arr.ndim == 2
    if declared_bits is not None and int(declared_bits) != 8:
        ok = False
    if not ok:
        issues.append(ValidationIssue(
            "E_BITDEPTH_MISMATCH",
            f"{where} must be 8-bit single-channel grayscale (mode L)",
            {"where": where, "mode": mode, "dtype": str(arr.dtype),
             "declared_bit_depth": declared_bits},
        ))
    return ok


def _parse_calibration(path: Path, width: int, thresholds: dict[str, Any],
                       issues: list[ValidationIssue],
                       declared: dict[str, Any] | None) -> dict[str, Any] | None:
    if not path.exists():
        issues.append(ValidationIssue("E_INPUT_MISSING", "mileage_calibration.csv is missing",
                                     {"path": str(path)}))
        return None
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for raw in reader:
                rows.append({
                    "mileage_m": float(raw["mileage_m"]),
                    "pixel_column": int(float(raw["pixel_column"])),
                    "mileage_label": raw.get("mileage_label", ""),
                })
    except Exception as exc:
        issues.append(ValidationIssue("E_INPUT_INVALID",
                                     f"cannot parse mileage_calibration.csv: {exc}",
                                     {"path": str(path)}))
        return None
    minimum = int(thresholds["validation"]["min_calibration_rows"])
    if len(rows) < minimum:
        issues.append(ValidationIssue(
            "E_CALIBRATION_INVALID",
            f"mileage calibration needs at least {minimum} rows",
            {"rows": len(rows)},
        ))
        return None
    mileage = np.array([r["mileage_m"] for r in rows], dtype=np.float64)
    pixel = np.array([r["pixel_column"] for r in rows], dtype=np.float64)
    if np.any(np.diff(mileage) <= 0) or np.any(np.diff(pixel) <= 0):
        issues.append(ValidationIssue(
            "E_CALIBRATION_INVALID",
            "mileage and pixel columns must be strictly increasing",
            {"mileage": mileage.tolist(), "pixel_columns": pixel.tolist()},
        ))
        return None
    slope, intercept = np.polyfit(mileage, pixel, 1)
    residual = pixel - (slope * mileage + intercept)
    max_resid = float(np.max(np.abs(residual)))
    tol = float(thresholds["validation"]["calibration_residual_px"])
    if max_resid > tol or slope <= 0:
        issues.append(ValidationIssue(
            "E_MILEAGE_PIXEL_MISMATCH",
            "mileage-to-pixel fit is inconsistent (one or more rows do not follow the linear calibration)",
            {"max_residual_px": max_resid, "tolerance_px": tol, "slope_px_per_m": float(slope),
             "intercept_px": float(intercept)},
        ))
        return None
    cover_tol = float(thresholds["validation"]["pixel_tolerance"])
    if pixel[0] > cover_tol or pixel[-1] < width - 1 - cover_tol:
        issues.append(ValidationIssue(
            "E_MILEAGE_PIXEL_MISMATCH",
            "mileage calibration does not cover the full panorama width",
            {"first_pixel_column": float(pixel[0]), "last_pixel_column": float(pixel[-1]),
             "panorama_width": width},
        ))
        return None
    if declared:
        expected_ppm = float(declared.get("pixels_per_meter", slope))
        expected_origin = float(declared.get("origin_mileage_m", -intercept / slope))
        if abs(slope - expected_ppm) > 0.02:
            issues.append(ValidationIssue(
                "E_MILEAGE_PIXEL_MISMATCH",
                "calibration slope disagrees with source-index metadata",
                {"fit_slope": float(slope), "declared_pixels_per_meter": expected_ppm},
            ))
            return None
        derived_origin = -intercept / slope
        if abs(derived_origin - expected_origin) > 0.25:
            issues.append(ValidationIssue(
                "E_MILEAGE_PIXEL_MISMATCH",
                "calibration origin disagrees with source-index metadata",
                {"fit_origin_m": float(derived_origin), "declared_origin_m": expected_origin},
            ))
            return None
    return {
        "rows": rows,
        "mileage": mileage,
        "pixel": pixel,
        "slope_px_per_m": float(slope),
        "intercept_px": float(intercept),
        "origin_mileage_m": float(-intercept / slope),
    }


def _parse_seams(path: Path, width: int, height: int,
                 frame_meta: dict[str, dict[str, Any]],
                 issues: list[ValidationIssue]) -> list[dict[str, Any]]:
    if not path.exists():
        issues.append(ValidationIssue("E_INPUT_MISSING", "seams.csv is missing",
                                     {"path": str(path)}))
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for raw in reader:
                rows.append({
                    "seam_id": raw["seam_id"],
                    "segment_id": raw["segment_id"],
                    "x_column": int(float(raw["x_column"])),
                    "y_start": int(float(raw["y_start"])),
                    "y_end": int(float(raw["y_end"])),
                    "orientation": raw.get("orientation", "vertical"),
                    "left_frame": raw.get("left_frame", ""),
                    "right_frame": raw.get("right_frame", ""),
                })
    except Exception as exc:
        issues.append(ValidationIssue("E_INPUT_INVALID",
                                     f"cannot parse seams.csv: {exc}", {"path": str(path)}))
        return []
    if not rows:
        issues.append(ValidationIssue("E_INPUT_INVALID", "seams.csv has no rows",
                                     {"path": str(path)}))
        return []
    ids: set[str] = set()
    for row in rows:
        if row["segment_id"] in ids:
            issues.append(ValidationIssue(
                "E_INPUT_INVALID", "duplicate seam segment_id",
                {"segment_id": row["segment_id"]},
            ))
        ids.add(row["segment_id"])
        if row["orientation"] != "vertical":
            issues.append(ValidationIssue(
                "E_INPUT_INVALID", "only vertical stitching seams are supported",
                {"segment_id": row["segment_id"], "orientation": row["orientation"]},
            ))
        if not (0 <= row["x_column"] < width and 0 <= row["y_start"] < row["y_end"] <= height):
            issues.append(ValidationIssue(
                "E_SEAM_OUT_OF_BOUNDS",
                "seam coordinate lies outside the panorama",
                {"segment_id": row["segment_id"], "x_column": row["x_column"],
                 "y_start": row["y_start"], "y_end": row["y_end"],
                 "panorama_width": width, "panorama_height": height},
            ))
        for side in ("left_frame", "right_frame"):
            frame_id = row[side]
            if not frame_id or frame_id not in frame_meta:
                issues.append(ValidationIssue(
                    "E_SEAM_FRAME_REFERENCE",
                    "seam references a frame that is absent from the source index",
                    {"segment_id": row["segment_id"], "side": side, "frame_id": frame_id},
                ))
    return rows


def _check_index_coverage(frames: list[dict[str, Any]], width: int, height: int,
                          issues: list[ValidationIssue]) -> None:
    if not frames:
        issues.append(ValidationIssue("E_INDEX_COVERAGE_GAP", "source index has no frames", {}))
        return
    ordered = sorted(frames, key=lambda f: int(f["x0"]))
    if int(ordered[0]["x0"]) != 0:
        issues.append(ValidationIssue(
            "E_INDEX_COVERAGE_GAP", "first source frame does not start at column 0",
            {"first_x0": int(ordered[0]["x0"])},
        ))
    cursor = 0
    for pos, meta in enumerate(ordered):
        x0 = int(meta["x0"])
        width_f = int(meta["width"])
        cover_end = min(x0 + width_f, width)
        if x0 > cursor:
            issues.append(ValidationIssue(
                "E_INDEX_COVERAGE_GAP", "gap between source-frame coverage",
                {"gap_start": cursor, "gap_end": x0, "frame_id": meta["frame_id"]},
            ))
        if x0 < cursor:
            pass
        cursor = max(cursor, cover_end)
        if pos + 1 < len(ordered):
            nxt = ordered[pos + 1]
            expected_overlap = [int(nxt["x0"]), cover_end]
            if int(nxt["x0"]) > cover_end:
                issues.append(ValidationIssue(
                    "E_INDEX_COVERAGE_GAP", "adjacent frames do not overlap but leave a gap",
                    {"left_frame": meta["frame_id"], "right_frame": nxt["frame_id"],
                     "left_end": cover_end, "right_start": int(nxt["x0"])},
                ))
            if meta.get("overlap_right") != expected_overlap:
                issues.append(ValidationIssue(
                    "E_INDEX_OVERLAP_MISMATCH", "overlap_right is inconsistent",
                    {"frame_id": meta["frame_id"], "declared": meta.get("overlap_right"),
                     "expected": expected_overlap},
                ))
            if nxt.get("overlap_left") != expected_overlap:
                issues.append(ValidationIssue(
                    "E_INDEX_OVERLAP_MISMATCH", "overlap_left is inconsistent",
                    {"frame_id": nxt["frame_id"], "declared": nxt.get("overlap_left"),
                     "expected": expected_overlap},
                ))
            if int(meta.get("stitch_right", -1)) != int(nxt["x0"]):
                issues.append(ValidationIssue(
                    "E_INDEX_OVERLAP_MISMATCH", "stitch_right does not meet the next frame start",
                    {"frame_id": meta["frame_id"], "stitch_right": meta.get("stitch_right"),
                     "next_x0": int(nxt["x0"])},
                ))
    if cursor < width:
        issues.append(ValidationIssue(
            "E_INDEX_COVERAGE_GAP", "source frames do not cover the panorama tail",
            {"covered_until": cursor, "panorama_width": width},
        ))
    for meta in frames:
        if int(meta.get("coverage", [0, -1])[0]) != int(meta["x0"]):
            issues.append(ValidationIssue(
                "E_INDEX_OVERLAP_MISMATCH", "coverage start does not equal x0",
                {"frame_id": meta["frame_id"]},
            ))
        if min(int(meta["x0"]) + int(meta["width"]), width) != int(meta.get("coverage", [-1, -1])[1]):
            issues.append(ValidationIssue(
                "E_INDEX_OVERLAP_MISMATCH", "coverage end does not equal clipped frame end",
                {"frame_id": meta["frame_id"]},
            ))
        if int(meta.get("height", height)) != height:
            issues.append(ValidationIssue(
                "E_GEOMETRY_MISMATCH", "source-frame height does not match panorama height",
                {"frame_id": meta["frame_id"], "height": meta.get("height"),
                 "panorama_height": height},
            ))


def validate_dataset(root: str | Path, thresholds: dict[str, Any] | None = None
                     ) -> tuple[Dataset | None, dict[str, Any]]:
    """Load and validate a dataset.

    Returns ``(dataset, ok_report)`` on success or ``(None, rejected_report)``.
    The report always contains a machine-readable business code on rejection.
    """
    root = Path(root)
    thresholds = thresholds or default_thresholds()
    issues: list[ValidationIssue] = []
    try:
        pano_path = root / "panorama.png"
        index_path = root / "source_index.json"
        cal_path = root / "mileage_calibration.csv"
        seam_path = root / "seams.csv"
        for path in (pano_path, index_path, cal_path, seam_path):
            if not path.exists():
                issues.append(ValidationIssue("E_INPUT_MISSING", f"{path.name} is missing",
                                             {"path": str(path)}))
        if issues:
            return None, _reject_result(issues)

        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(ValidationIssue("E_INPUT_INVALID",
                                         f"cannot parse source_index.json: {exc}",
                                         {"path": str(index_path)}))
            return None, _reject_result(issues)
        if not isinstance(index, dict) or not isinstance(index.get("frames"), list):
            issues.append(ValidationIssue("E_INDEX_SCHEMA", "source index lacks a frames list", {}))
            return None, _reject_result(issues)
        pano_meta = index.get("panorama", {})
        try:
            width = int(pano_meta["width"])
            height = int(pano_meta["height"])
            declared_bits = int(pano_meta.get("bit_depth", 8))
            declared_mode = str(pano_meta.get("mode", "L"))
        except Exception as exc:
            issues.append(ValidationIssue("E_INDEX_SCHEMA",
                                         f"panorama metadata is malformed: {exc}", {}))
            return None, _reject_result(issues)

        try:
            pano, pano_mode = _load_gray(pano_path)
        except Exception as exc:
            issues.append(ValidationIssue("E_INPUT_INVALID", f"cannot read panorama.png: {exc}",
                                         {"path": str(pano_path)}))
            return None, _reject_result(issues)
        _check_gray_8bit(pano, pano_mode, "panorama", issues, declared_bits)
        if pano.shape != (height, width):
            issues.append(ValidationIssue(
                "E_GEOMETRY_MISMATCH",
                "panorama dimensions do not match source-index metadata",
                {"actual": list(pano.shape), "declared": [height, width]},
            ))
        if pano_mode != declared_mode:
            issues.append(ValidationIssue(
                "E_BITDEPTH_MISMATCH", "panorama mode does not match source-index metadata",
                {"actual_mode": pano_mode, "declared_mode": declared_mode},
            ))

        frames: list[dict[str, Any]] = []
        frame_ids: set[str] = set()
        for raw in index["frames"]:
            if not isinstance(raw, dict) or "frame_id" not in raw or "file" not in raw:
                issues.append(ValidationIssue("E_INDEX_SCHEMA",
                                             "source-index frame entry is malformed", {"entry": raw}))
                continue
            if raw["frame_id"] in frame_ids:
                issues.append(ValidationIssue("E_INDEX_SCHEMA", "duplicate frame_id in source index",
                                             {"frame_id": raw["frame_id"]}))
            frame_ids.add(raw["frame_id"])
            frames.append(raw)
        _check_index_coverage(frames, width, height, issues)

        frame_images: dict[str, np.ndarray] = {}
        frame_meta: dict[str, dict[str, Any]] = {}
        hashes: dict[str, str] = {"panorama.png": _sha256(pano_path),
                                  "source_index.json": _sha256(index_path),
                                  "mileage_calibration.csv": _sha256(cal_path),
                                  "seams.csv": _sha256(seam_path)}
        for meta in frames:
            fid = str(meta["frame_id"])
            frame_path = root / str(meta["file"])
            if not frame_path.exists():
                issues.append(ValidationIssue(
                    "E_MISSING_SOURCE_FRAME", "source frame file is missing",
                    {"frame_id": fid, "path": str(frame_path)},
                ))
                continue
            try:
                arr, mode = _load_gray(frame_path)
            except Exception as exc:
                issues.append(ValidationIssue(
                    "E_INPUT_INVALID", f"cannot read source frame {fid}: {exc}",
                    {"frame_id": fid, "path": str(frame_path)},
                ))
                continue
            _check_gray_8bit(arr, mode, f"frame {fid}", issues, declared_bits)
            declared_w = int(meta.get("width", -1))
            declared_h = int(meta.get("height", -1))
            if arr.shape != (declared_h, declared_w):
                issues.append(ValidationIssue(
                    "E_GEOMETRY_MISMATCH",
                    "source-frame image dimensions do not match the source index",
                    {"frame_id": fid, "actual": list(arr.shape), "declared": [declared_h, declared_w]},
                ))
            frame_images[fid] = arr
            frame_meta[fid] = meta
            hashes[str(meta["file"])] = _sha256(frame_path)

        calibration = _parse_calibration(cal_path, width, thresholds, issues,
                                         index.get("calibration"))
        seams = _parse_seams(seam_path, width, height, frame_meta, issues)

        if issues:
            return None, _reject_result(issues)

        report = {
            "status": "accepted",
            "code": "OK",
            "message": "geometry, bit depth, source coverage and mileage calibration passed",
            "checks": {
                "panorama_shape": [height, width],
                "panorama_mode": pano_mode,
                "source_frames": len(frame_images),
                "frame_coverage": [0, width],
                "seam_segments": len(seams),
                "calibration_rows": len(calibration["rows"]) if calibration else 0,
                "calibration_slope_px_per_m": calibration["slope_px_per_m"] if calibration else None,
            },
        }
        assert calibration is not None
        dataset = Dataset(
            root=root,
            panorama=pano,
            panorama_mode=pano_mode,
            source_index=index,
            frames=frame_images,
            frame_meta=frame_meta,
            calibration=calibration,
            seams=seams,
            file_hashes=hashes,
            thresholds=thresholds,
        )
        return dataset, report
    except Exception as exc:  # defensive: never let raw exceptions leak as statistics
        issues.append(ValidationIssue(
            "E_INPUT_INVALID", f"unexpected validation failure: {exc}", {"exception": type(exc).__name__}
        ))
        return None, _reject_result(issues)


def compose_reference(dataset: Dataset) -> np.ndarray:
    """Rebuild the nominal stitched reference from source frames.

    This is not a re-run of the archived stitching program; it is a deterministic
    hard-cut reconstruction using the supplied source index and frame scans.
    """
    width = dataset.panorama.shape[1]
    height = dataset.panorama.shape[0]
    canvas = np.zeros((height, width), dtype=np.uint8)
    for meta in sorted(dataset.frame_meta.values(), key=lambda m: int(m["x0"])):
        fid = str(meta["frame_id"])
        img = dataset.frames[fid]
        x0 = int(meta["x0"])
        x1 = min(x0 + int(meta["width"]), width)
        if x1 <= x0:
            continue
        canvas[:, x0:x1] = img[:, : x1 - x0]
    return canvas


def column_to_mileage(dataset: Dataset, column: np.ndarray | float) -> np.ndarray | float:
    c = np.asarray(column, dtype=np.float64)
    out = (c - dataset.calibration["intercept_px"]) / dataset.calibration["slope_px_per_m"]
    if np.ndim(column) == 0:
        return float(out)
    return out


def mileage_label(mileage_m: float) -> str:
    km = int(mileage_m // 1000)
    metres = int(round(mileage_m - km * 1000))
    if metres == 1000:
        km += 1
        metres = 0
    return f"K{km}+{metres:03d}"
