"""Sample discovery, loading and contract validation (E_SCHEMA).

A sample directory contains:

- ``sample.json``        manifest: sample id, size, strokes (id, polyline in
  ``[x, y]`` pixel coords, half width), overlap pairs with human order,
  generator hole truth (audit only).
- ``stroke_masks.npy``   uint8 ``(K, H, W)`` per-stroke binary bitmaps.
- ``hole_mask.npy``      uint8 ``(H, W)`` single-channel binary void mask.
- ``depth_truth.npy``    float ``(H, W)`` embedded ground-truth depth.
- ``scan_depth.npy``     optional float ``(H, W)`` observed scan with NaN at
  hole pixels; synthesized from truth outside holes when absent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import SchemaError, SchemaIssue
from .geometry import polyline_distance_field, rasterize_polyline

SCHEMA_VERSION = "brushdepth-sample/v1"
SKEL_COVERAGE_MIN = 0.99
MASK_DIST_TOL = 1.5


@dataclass
class StrokeSpec:
    stroke_id: str
    polyline: np.ndarray          # (N, 2) float64, columns = [x, y]
    half_width: float
    center_depth: float | None = None
    cross_gradient: float | None = None
    write_order: int | None = None


@dataclass
class PairSpec:
    pair_id: str
    stroke_a: str
    stroke_b: str
    human_order: str              # "a_later" | "b_later"
    scenario: str = ""


@dataclass
class HoleTruthSpec:
    hole_id: str
    kind_truth: str               # "background_side" | "intra_stroke"
    owner: str | None = None
    shape: str = ""
    center: list[float] = field(default_factory=list)
    radius: float = 0.0


@dataclass
class Sample:
    sample_id: str
    root: Path
    height: int
    width: int
    seed: int
    background_depth: float
    depth_tol: float
    strokes: list[StrokeSpec]
    pairs: list[PairSpec]
    hole_truth: list[HoleTruthSpec]
    stroke_masks: np.ndarray      # (K, H, W) uint8 0/1
    hole_mask: np.ndarray        # (H, W) uint8 0/1
    depth_truth: np.ndarray      # (H, W) float64
    scan_depth: np.ndarray        # (H, W) float64, NaN at holes
    scan_source: str
    manifest: dict[str, Any]

    @property
    def cover_mask(self) -> np.ndarray:
        return self.stroke_masks.any(axis=0)


def discover_sample_dirs(samples_dir: str | Path) -> list[Path]:
    """Return sample directories inside ``samples_dir``.

    A directory containing ``sample.json`` is treated as a single sample;
    otherwise every immediate subdirectory containing ``sample.json`` is a
    sample.
    """
    root = Path(samples_dir)
    if not root.exists():
        raise FileNotFoundError(f"samples directory does not exist: {root}")
    if (root / "sample.json").is_file():
        return [root]
    found = sorted(p for p in root.iterdir() if p.is_dir() and (p / "sample.json").is_file())
    if not found:
        raise FileNotFoundError(f"no sample directories (sample.json) under {root}")
    return found


def _load_json(path: Path, issues: list[SchemaIssue], sample_id: str | None) -> dict | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        issues.append(SchemaIssue("sample.json", f"cannot parse manifest: {exc}"))
        return None
    if not isinstance(data, dict):
        issues.append(SchemaIssue("sample.json", "manifest root must be a JSON object"))
        return None
    return data


def _load_npy(path: Path, field_name: str, issues: list[SchemaIssue]) -> np.ndarray | None:
    if not path.is_file():
        issues.append(SchemaIssue(field_name, f"missing required file: {path.name}"))
        return None
    try:
        return np.load(path, allow_pickle=False)
    except (ValueError, OSError) as exc:
        issues.append(SchemaIssue(field_name, f"cannot read {path.name}: {exc}"))
        return None


def _binary01(arr: np.ndarray, field_name: str, issues: list[SchemaIssue]) -> np.ndarray | None:
    if arr.dtype == bool:
        return arr.astype(np.uint8)
    if not np.issubdtype(arr.dtype, np.number):
        issues.append(SchemaIssue(field_name, f"expected numeric binary array, got dtype {arr.dtype}"))
        return None
    values = np.unique(arr)
    allowed = {0, 1}
    if set(np.asarray(values).tolist()).issubset(allowed):
        return (arr != 0).astype(np.uint8)
    if set(np.asarray(values).tolist()).issubset({0, 255}):
        return (arr == 255).astype(np.uint8)
    issues.append(
        SchemaIssue(field_name, f"mask must be single-channel binary with values in {{0,1}}, "
                                f"found unique values {values[:10].tolist()}")
    )
    return None


def load_sample(sample_dir: str | Path, *, validate: bool = True) -> Sample:
    """Load and validate one sample directory.

    Raises :class:`SchemaError` (code ``E_SCHEMA``) with the sample id and every
    conflicting field when the contract is violated.
    """
    root = Path(sample_dir)
    issues: list[SchemaIssue] = []
    manifest = _load_json(root / "sample.json", "sample.json", issues) if (root / "sample.json").exists() \
        else None
    if manifest is None and not (root / "sample.json").exists():
        issues.append(SchemaIssue("sample.json", f"missing required file: sample.json in {root}"))
        raise SchemaError("sample schema validation failed", sample_id=root.name, issues=issues)

    sample_id = str(manifest.get("sample_id") or root.name) if manifest else root.name

    height = manifest.get("height") if manifest else None
    width = manifest.get("width") if manifest else None
    if not isinstance(height, int) or not isinstance(width, int) or height <= 0 or width <= 0:
        issues.append(SchemaIssue("height/width", "manifest must declare positive integer height and width"))
        height = width = 0

    raw_masks = _load_npy(root / "stroke_masks.npy", "stroke_masks.npy", issues)
    raw_hole = _load_npy(root / "hole_mask.npy", "hole_mask.npy", issues)
    raw_truth = _load_npy(root / "depth_truth.npy", "depth_truth.npy", issues)
    raw_scan = _load_npy(root / "scan_depth.npy", "scan_depth.npy", issues) \
        if (root / "scan_depth.npy").is_file() else None

    stroke_masks = None
    if raw_masks is not None:
        if raw_masks.ndim != 3:
            issues.append(SchemaIssue("stroke_masks.shape",
                                      f"stroke_masks must be 3D (K,H,W), got ndim={raw_masks.ndim}"))
        else:
            k, mh, mw = raw_masks.shape
            if height and (mh != height or mw != width):
                issues.append(SchemaIssue("stroke_masks.shape",
                                          f"size conflict: manifest {height}x{width} vs masks {mh}x{mw}"))
            channels = [_binary01(raw_masks[i], f"stroke_masks[{i}]", issues) for i in range(k)]
            if all(channel is not None for channel in channels):
                stroke_masks = np.stack(channels, axis=0).astype(np.uint8)

    hole_mask = _binary01(raw_hole, "hole_mask", issues) if raw_hole is not None else None
    if hole_mask is not None and hole_mask.ndim != 2:
        issues.append(SchemaIssue("hole_mask.shape", f"hole_mask must be 2D (H,W), got {hole_mask.ndim}D"))
        hole_mask = None
    if hole_mask is not None and height and hole_mask.shape != (height, width):
        issues.append(SchemaIssue("hole_mask.shape",
                                  f"size conflict: manifest {height}x{width} vs hole_mask {hole_mask.shape}"))

    depth_truth = None
    if raw_truth is not None:
        if not np.issubdtype(raw_truth.dtype, np.number):
            issues.append(SchemaIssue("depth_truth", f"expected numeric depth array, got {raw_truth.dtype}"))
        elif raw_truth.ndim != 2:
            issues.append(SchemaIssue("depth_truth.shape", f"depth_truth must be 2D (H,W), got {raw_truth.ndim}D"))
        else:
            depth_truth = raw_truth.astype(np.float64, copy=False)
            if height and depth_truth.shape != (height, width):
                issues.append(SchemaIssue("depth_truth.shape",
                                          f"size conflict: manifest {height}x{width} vs depth_truth {depth_truth.shape}"))
            if not np.all(np.isfinite(depth_truth)):
                issues.append(SchemaIssue("depth_truth", "depth_truth must be finite everywhere"))

    scan_depth = None
    scan_source = "scan_depth.npy"
    if raw_scan is not None:
        shape_ok = raw_scan.ndim == 2 and (not height or raw_scan.shape == (height, width))
        if not shape_ok:
            issues.append(SchemaIssue("scan_depth.shape",
                                      f"scan_depth must be (H,W) matching the sample, got {raw_scan.shape}"))
        else:
            scan_depth = raw_scan.astype(np.float64, copy=False)

    strokes: list[StrokeSpec] = []
    pairs: list[PairSpec] = []
    hole_truth: list[HoleTruthSpec] = []
    if manifest is not None:
        raw_strokes = manifest.get("strokes")
        if not isinstance(raw_strokes, list) or not raw_strokes:
            issues.append(SchemaIssue("strokes", "manifest must contain a non-empty strokes list"))
        else:
            seen_ids: set[str] = set()
            for index, item in enumerate(raw_strokes):
                field = f"strokes[{index}]"
                if not isinstance(item, dict):
                    issues.append(SchemaIssue(field, "stroke entry must be an object"))
                    continue
                sid = str(item.get("stroke_id", ""))
                if not sid:
                    issues.append(SchemaIssue(f"{field}.stroke_id", "missing stroke_id"))
                elif sid in seen_ids:
                    issues.append(SchemaIssue(f"{field}.stroke_id", f"duplicate stroke_id '{sid}'"))
                seen_ids.add(sid)
                poly = _parse_polyline(item.get("polyline"), field, issues)
                half_width = item.get("half_width")
                if not isinstance(half_width, (int, float)) or not np.isfinite(half_width) or half_width <= 0:
                    issues.append(SchemaIssue(f"{field}.half_width", "half_width must be a positive number"))
                    half_width = None
                if sid and poly is not None and half_width is not None:
                    strokes.append(StrokeSpec(
                        stroke_id=sid,
                        polyline=poly,
                        half_width=float(half_width),
                        center_depth=_optional_float(item.get("center_depth")),
                        cross_gradient=_optional_float(item.get("cross_gradient")),
                        write_order=item.get("write_order") if isinstance(item.get("write_order"), int) else None,
                    ))
            if stroke_masks is not None and len(strokes) != stroke_masks.shape[0]:
                issues.append(SchemaIssue("stroke_masks.count",
                                          f"manifest declares {len(strokes)} strokes but "
                                          f"stroke_masks has {stroke_masks.shape[0]} channels"))

            raw_pairs = manifest.get("overlap_pairs", [])
            if not isinstance(raw_pairs, list):
                issues.append(SchemaIssue("overlap_pairs", "overlap_pairs must be a list"))
            else:
                pair_ids: set[str] = set()
                for index, item in enumerate(raw_pairs):
                    field = f"overlap_pairs[{index}]"
                    if not isinstance(item, dict):
                        issues.append(SchemaIssue(field, "pair entry must be an object"))
                        continue
                    pid = str(item.get("pair_id", ""))
                    if not pid:
                        issues.append(SchemaIssue(f"{field}.pair_id", "missing pair_id"))
                    if pid in pair_ids:
                        issues.append(SchemaIssue(f"{field}.pair_id", f"duplicate pair_id '{pid}'"))
                    pair_ids.add(pid)
                    a, b = item.get("stroke_a"), item.get("stroke_b")
                    order = item.get("human_order")
                    if a not in seen_ids or b not in seen_ids:
                        issues.append(SchemaIssue(f"{field}.strokes",
                                                  f"pair {pid} references unknown stroke(s): {a!r}, {b!r}"))
                    if a == b and a is not None:
                        issues.append(SchemaIssue(f"{field}.strokes", f"pair {pid} must reference two distinct strokes"))
                    if order not in ("a_later", "b_later"):
                        issues.append(SchemaIssue(f"{field}.human_order",
                                                  f"human_order must be 'a_later' or 'b_later', got {order!r}"))
                    if pid and a in seen_ids and b in seen_ids and order in ("a_later", "b_later"):
                        pairs.append(PairSpec(pid, str(a), str(b), str(order), str(item.get("scenario", ""))))

            for index, item in enumerate(manifest.get("holes", []) or []):
                if isinstance(item, dict) and item.get("hole_id"):
                    hole_truth.append(HoleTruthSpec(
                        hole_id=str(item["hole_id"]),
                        kind_truth=str(item.get("kind_truth", "")),
                        owner=item.get("owner"),
                        shape=str(item.get("shape", "")),
                        center=[float(v) for v in item.get("center", [])] if isinstance(item.get("center"), list) else [],
                        radius=float(item.get("radius", 0.0) or 0.0),
                    ))

    # Cross-field geometry contract checks (bitmap <-> skeleton coverage).
    if stroke_masks is not None and hole_mask is not None and depth_truth is not None and strokes:
        xs, ys = np.meshgrid(np.arange(width), np.arange(height))
        for k, spec in enumerate(strokes):
            if k >= stroke_masks.shape[0]:
                break
            mask = stroke_masks[k].astype(bool)
            pdist = polyline_distance_field(xs, ys, spec.polyline).distance
            mask_pixels = mask
            if mask_pixels.any():
                max_dist = float(pdist[mask_pixels].max())
                if max_dist > spec.half_width + MASK_DIST_TOL:
                    issues.append(SchemaIssue(
                        f"stroke_masks[{k}].coverage",
                        f"stroke {spec.stroke_id}: bitmap extends to {max_dist:.2f}px from skeleton "
                        f"but half_width={spec.half_width:.1f} (tolerance {MASK_DIST_TOL})"))
            skel = rasterize_polyline(spec.polyline, (height, width))
            if skel.any():
                cover = float((skel & mask).sum() / skel.sum())
                if cover < SKEL_COVERAGE_MIN:
                    issues.append(SchemaIssue(
                        f"skeleton[{k}].coverage",
                        f"stroke {spec.stroke_id}: only {cover:.3f} of rasterized skeleton lies inside bitmap "
                        f"(required >= {SKEL_COVERAGE_MIN})"))
            for endpoint_index, (ex, ey) in enumerate((spec.polyline[0], spec.polyline[-1])):
                rx, ry = int(round(ex)), int(round(ey))
                if not (0 <= rx < width and 0 <= ry < height):
                    issues.append(SchemaIssue(
                        f"skeleton[{k}].endpoint",
                        f"stroke {spec.stroke_id}: endpoint {endpoint_index} ({ex},{ey}) outside image"))
                elif not mask[ry, rx]:
                    issues.append(SchemaIssue(
                        f"skeleton[{k}].endpoint",
                        f"stroke {spec.stroke_id}: {'first' if endpoint_index == 0 else 'last'} polyline point "
                        f"({ex},{ey}) rounds to pixel ({rx},{ry}) outside stroke bitmap"))

    shapes_match = (
        hole_mask is not None and depth_truth is not None
        and hole_mask.shape == depth_truth.shape
        and (scan_depth is None or scan_depth.shape == hole_mask.shape)
    )
    if scan_depth is None and depth_truth is not None and hole_mask is not None and shapes_match:
        scan_depth = depth_truth.copy()
        scan_depth[hole_mask.astype(bool)] = np.nan
        scan_source = "depth_truth.npy@non_hole_fallback"
    elif scan_depth is not None and hole_mask is not None and scan_depth.shape == hole_mask.shape:
        hole = hole_mask.astype(bool)
        if np.any(np.isfinite(scan_depth[hole])):
            issues.append(SchemaIssue("scan_depth", "scan_depth must be NaN at hole_mask pixels (void)"))
        if not np.all(np.isfinite(scan_depth[~hole])):
            issues.append(SchemaIssue("scan_depth", "scan_depth must be finite at non-hole pixels"))
    elif scan_depth is not None and hole_mask is not None and scan_depth.shape != hole_mask.shape:
        issues.append(SchemaIssue("scan_depth.shape",
                                  f"size conflict: scan_depth {scan_depth.shape} vs hole_mask {hole_mask.shape}"))

    if validate and issues:
        raise SchemaError(
            f"sample '{sample_id}' failed schema validation with {len(issues)} issue(s)",
            sample_id=sample_id, issues=issues)

    return Sample(
        sample_id=sample_id,
        root=root,
        height=int(height or (depth_truth.shape[0] if depth_truth is not None else 0)),
        width=int(width or (depth_truth.shape[1] if depth_truth is not None else 0)),
        seed=int(manifest.get("seed", 0)) if manifest else 0,
        background_depth=float(manifest.get("background_depth", 0.0) if manifest else 0.0),
        depth_tol=float(manifest.get("depth_tol", 0.02) if manifest else 0.02),
        strokes=strokes,
        pairs=pairs,
        hole_truth=hole_truth,
        stroke_masks=stroke_masks if stroke_masks is not None else np.zeros((0, 0, 0), np.uint8),
        hole_mask=hole_mask if hole_mask is not None else np.zeros((0, 0), np.uint8),
        depth_truth=depth_truth if depth_truth is not None else np.zeros((0, 0), np.float64),
        scan_depth=scan_depth if scan_depth is not None else np.zeros((0, 0), np.float64),
        scan_source=scan_source,
        manifest=manifest or {},
    )


def _parse_polyline(raw: Any, field: str, issues: list[SchemaIssue]) -> np.ndarray | None:
    if not isinstance(raw, list) or len(raw) < 2:
        issues.append(SchemaIssue(f"{field}.polyline", "polyline must be a list of at least 2 [x, y] points"))
        return None
    points: list[list[float]] = []
    for index, point in enumerate(raw):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            issues.append(SchemaIssue(f"{field}.polyline[{index}]", "each point must be [x, y]"))
            return None
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            issues.append(SchemaIssue(f"{field}.polyline[{index}]", "point coordinates must be numeric"))
            return None
        if not (np.isfinite(x) and np.isfinite(y)):
            issues.append(SchemaIssue(f"{field}.polyline[{index}]", "point coordinates must be finite"))
            return None
        points.append([x, y])
    arr = np.asarray(points, dtype=np.float64)
    lengths = np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1]))
    if np.any(lengths <= 1e-9):
        bad = int(np.argmax(lengths <= 1e-9))
        issues.append(SchemaIssue(f"{field}.polyline[{bad + 1}]",
                                  "polyline point sequence is not strictly ordered: consecutive points coincide"))
        return None
    cumulative = np.cumsum(lengths)
    if np.any(np.diff(cumulative) <= 0):
        issues.append(SchemaIssue(f"{field}.polyline", "cumulative arc length must be strictly increasing"))
        return None
    return arr


def _optional_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and np.isfinite(float(value)):
        return float(value)
    return None
