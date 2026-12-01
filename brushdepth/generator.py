"""Fixed-seed synthetic glyph sample generator (requirement 8).

The forward depth model is a per-stroke linear roof field
``u_k(x, y) = center_depth_k - cross_gradient_k * dist((x, y), P_k)`` inside
the stroke bitmap ``dist <= half_width``.  At crossings the stroke with the
larger ``write_order`` (the later, covering stroke) composites over the
earlier one.  This model is exactly the fixed point of the kernel's
centrally-symmetric anisotropic diffusion, which lets the repair be verified
pixel-by-pixel against the embedded truth.

Holes are placed from explicit geometry primitives so every required case is
covered: close-depth junction pair, background hole hugging a stroke edge with
background-like depth, a stroke truncated into two segments, a junction-core
void and a dense multi-pair glyph.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .geometry import grid_coordinates, polyline_distance_field

MASTER_SEED = 20261202
GENERATOR_VERSION = "brushdepth-generator/1.0"

BACKGROUND_DEPTH = 0.0


@dataclass
class StrokeSpecGen:
    stroke_id: str
    polyline: list[list[float]]
    half_width: float
    center_depth: float
    cross_gradient: float
    write_order: int
    role: str = ""


@dataclass
class PairSpecGen:
    pair_id: str
    stroke_a: str
    stroke_b: str
    scenario: str

    @property
    def human_order(self) -> str:
        return "a_later" if self._a_order > self._b_order else "b_later"

    _a_order: int = 0
    _b_order: int = 0


@dataclass
class HoleSpecGen:
    hole_id: str
    kind_truth: str          # background_side | intra_stroke
    shape: str                # band | ellipse
    center: list[float]
    angle_deg: float
    half_length: float = 0.0
    half_width: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    owner: str | None = None
    note: str = ""


@dataclass
class SampleSpecGen:
    sample_id: str
    title: str
    seed: int
    height: int
    width: int
    depth_tol: float
    scan_noise_sigma: float
    strokes: list[StrokeSpecGen]
    pairs: list[PairSpecGen]
    holes: list[HoleSpecGen]


def _rotation(angle_deg: float) -> tuple[float, float, float, float]:
    rad = np.deg2rad(angle_deg)
    c, s = np.cos(rad), np.sin(rad)
    return c, s, -s, c  # matrix rows for (x', y') = R @ (dx, dy)


def oriented_rectangle_mask(shape: tuple[int, int], center: tuple[float, float],
                            half_length: float, half_width: float, angle_deg: float) -> np.ndarray:
    """Mask of an oriented rectangle; long axis points along ``angle_deg`` in xy."""
    h, w = shape
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64))
    dx = xs - center[0]
    dy = ys - center[1]
    c, s = np.cos(np.deg2rad(angle_deg)), np.sin(np.deg2rad(angle_deg))
    along = c * dx + s * dy
    across = -s * dx + c * dy
    return (np.abs(along) <= half_length) & (np.abs(across) <= half_width)


def oriented_ellipse_mask(shape: tuple[int, int], center: tuple[float, float],
                          rx: float, ry: float, angle_deg: float) -> np.ndarray:
    """Mask of an oriented ellipse with radii ``rx`` (along angle) and ``ry``."""
    h, w = shape
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64))
    dx = xs - center[0]
    dy = ys - center[1]
    c, s = np.cos(np.deg2rad(angle_deg)), np.sin(np.deg2rad(angle_deg))
    along = c * dx + s * dy
    across = -s * dx + c * dy
    return (along / max(rx, 1e-6)) ** 2 + (across / max(ry, 1e-6)) ** 2 <= 1.0


def tangent_angle_at(polyline: list[list[float]], fraction: float) -> float:
    """Angle (deg, xy) of the segment containing an arc-length fraction."""
    pts = np.asarray(polyline, dtype=np.float64)
    seg_len = np.hypot(np.diff(pts[:, 0]), np.diff(pts[:, 1]))
    target = float(np.clip(fraction, 0.0, 1.0)) * seg_len.sum()
    cumulative = np.concatenate([[0.0], np.cumsum(seg_len)])
    index = int(np.searchsorted(cumulative, target, side="right") - 1)
    index = min(max(index, 0), len(seg_len) - 1)
    dx = pts[index + 1, 0] - pts[index, 0]
    dy = pts[index + 1, 1] - pts[index, 1]
    return float(np.degrees(np.arctan2(dy, dx)) % 180.0)


def polyline_point_at_fraction(polyline: list[list[float]], fraction: float) -> tuple[np.ndarray, float]:
    """Return ``(point_xy, oriented_tangent_deg)`` at arc-length fraction."""
    pts = np.asarray(polyline, dtype=np.float64)
    seg_len = np.hypot(np.diff(pts[:, 0]), np.diff(pts[:, 1]))
    total = float(seg_len.sum())
    target = float(np.clip(fraction, 0.0, 1.0)) * total
    cumulative = np.concatenate([[0.0], np.cumsum(seg_len)])
    index = int(np.searchsorted(cumulative, target, side="right") - 1)
    index = min(max(index, 0), len(seg_len) - 1)
    local_t = (target - cumulative[index]) / max(float(seg_len[index]), 1e-9)
    point = pts[index] + (pts[index + 1] - pts[index]) * local_t
    theta = float(np.degrees(np.arctan2(
        pts[index + 1, 1] - pts[index, 1], pts[index + 1, 0] - pts[index, 0])))
    return point, theta


def hug_ellipse(hole_id: str, polyline: list[list[float]], half_width: float,
                fraction: float, side: int, rx: float, ry: float, *,
                gap: float = 0.8, owner: str | None = None, note: str = "") -> HoleSpecGen:
    """Place an elliptical background void just outside a stroke edge.

    The ellipse centre sits at ``skeleton_point + side * normal *
    (half_width + ry + gap)`` so its nearest edge is ``gap`` pixels beyond the
    bitmap boundary: tight adjacency without entering the stroke bitmap.
    """
    point, theta = polyline_point_at_fraction(polyline, fraction)
    rad = np.deg2rad(theta)
    normal_x, normal_y = -np.sin(rad), np.cos(rad)
    centre_x = point[0] + side * normal_x * (half_width + ry + gap)
    centre_y = point[1] + side * normal_y * (half_width + ry + gap)
    return HoleSpecGen(
        hole_id=hole_id, kind_truth="background_side", shape="ellipse",
        center=[round(float(centre_x), 2), round(float(centre_y), 2)],
        angle_deg=round(theta % 180.0, 3), rx=rx, ry=ry, owner=owner, note=note)


def build_sample_specs(master_seed: int = MASTER_SEED) -> list[SampleSpecGen]:
    """Hand-designed scenario layouts; all randomness derives from master seed."""
    specs: list[SampleSpecGen] = []

    # ------------------------------------------------------------------ S01
    a1 = StrokeSpecGen(
        "A", [[18, 86], [50, 84], [82, 82], [112, 80], [142, 78]],
        half_width=11.0, center_depth=0.36, cross_gradient=0.00545, write_order=0,
        role="horizontal early stroke, close depth level")
    b1 = StrokeSpecGen(
        "B", [[88, 18], [86, 48], [83, 80], [80, 112], [76, 142]],
        half_width=11.0, center_depth=0.44, cross_gradient=0.00545, write_order=1,
        role="vertical later stroke, close level vs A (hard pair)")
    p1 = PairSpecGen("P1", "A", "B", "close junction levels; B covers A")
    p1._a_order, p1._b_order = a1.write_order, b1.write_order
    specs.append(SampleSpecGen(
        sample_id="s01_cross_close", title="close-depth crossing + edge-bg hole + truncation",
        seed=master_seed + 101, height=176, width=176, depth_tol=0.02, scan_noise_sigma=0.0,
        strokes=[a1, b1], pairs=[p1],
        holes=[
            HoleSpecGen("H1", "intra_stroke", "band", center=[58, 83.6],
                        angle_deg=tangent_angle_at(a1.polyline, 0.28),
                        half_length=5.0, half_width=9.6, owner="A",
                        note="transverse void truncating A into two segments"),
            hug_ellipse("H2", a1.polyline, a1.half_width, 0.78, +1, 7.0, 4.2, gap=0.8,
                        note="bg void hugging A lower edge; neighbours near background depth"),
            HoleSpecGen("H3", "intra_stroke", "ellipse", center=[85.5, 40.0],
                        angle_deg=tangent_angle_at(b1.polyline, 0.18),
                        rx=4.6, ry=4.6, owner="B", note="compact intra-stroke void on B upper arm"),
            HoleSpecGen("H4", "background_side", "ellipse", center=[30, 146],
                        angle_deg=0.0, rx=5.5, ry=5.5, owner=None,
                        note="open-background void"),
            HoleSpecGen("H5", "intra_stroke", "ellipse", center=[82.5, 81.5],
                        angle_deg=tangent_angle_at(b1.polyline, 0.5),
                        rx=4.2, ry=4.2, owner="B",
                        note="junction-core void inside A/B overlap; source attribution must pick top B"),
        ]))

    # ------------------------------------------------------------------ S02
    c2 = StrokeSpecGen(
        "C", [[16, 122], [52, 120], [90, 119], [120, 118], [146, 117]],
        half_width=13.0, center_depth=0.33, cross_gradient=0.00385, write_order=0,
        role="horizontal base stroke of T junction")
    d2 = StrokeSpecGen(
        "D", [[121, 16], [120, 50], [119, 84], [118, 128]],
        half_width=12.0, center_depth=0.61, cross_gradient=0.005, write_order=1,
        role="vertical later stroke ending on C (T overlap)")
    p2 = PairSpecGen("P2", "C", "D", "clear T-junction order; D covers C")
    p2._a_order, p2._b_order = c2.write_order, d2.write_order
    specs.append(SampleSpecGen(
        sample_id="s02_touch_edge_bg", title="T junction with edge-hugging background void",
        seed=master_seed + 202, height=176, width=176, depth_tol=0.02, scan_noise_sigma=0.0,
        strokes=[c2, d2], pairs=[p2],
        holes=[
            hug_ellipse("H1", c2.polyline, c2.half_width, 0.25, -1, 8.0, 4.0, gap=0.8,
                        note="bg void tight against C top edge, depth-like background"),
            HoleSpecGen("H2", "intra_stroke", "band", center=[119.5, 56],
                        angle_deg=tangent_angle_at(d2.polyline, 0.3),
                        half_length=5.5, half_width=10.4, owner="D",
                        note="truncation band across D"),
            HoleSpecGen("H3", "intra_stroke", "ellipse", center=[40, 121.0],
                        angle_deg=tangent_angle_at(c2.polyline, 0.16),
                        rx=5.0, ry=4.2, owner="C", note="compact intra void on C left arm"),
            HoleSpecGen("H4", "background_side", "ellipse", center=[148, 34],
                        angle_deg=0.0, rx=6.0, ry=5.0, owner=None, note="far background void"),
        ]))

    # ------------------------------------------------------------------ S03
    e3 = StrokeSpecGen(
        "E", [[14, 152], [40, 134], [70, 114], [100, 94], [130, 72], [152, 52]],
        half_width=10.0, center_depth=0.38, cross_gradient=0.006, write_order=0,
        role="long diagonal stroke cut by two void bands into three segments")
    f3 = StrokeSpecGen(
        "F", [[96, 28], [99, 60], [102, 92], [105, 124], [108, 150]],
        half_width=10.0, center_depth=0.555, cross_gradient=0.0055, write_order=1,
        role="crossing vertical-ish later stroke")
    p3 = PairSpecGen("P3", "E", "F", "diagonal crossing; F covers E")
    p3._a_order, p3._b_order = e3.write_order, f3.write_order
    specs.append(SampleSpecGen(
        sample_id="s03_truncated_long", title="long stroke truncated twice",
        seed=master_seed + 303, height=176, width=176, depth_tol=0.02, scan_noise_sigma=0.0,
        strokes=[e3, f3], pairs=[p3],
        holes=[
            HoleSpecGen("H1", "intra_stroke", "band", center=[47, 128.5],
                        angle_deg=tangent_angle_at(e3.polyline, 0.22),
                        half_length=5.0, half_width=8.6, owner="E", note="first truncation of E"),
            HoleSpecGen("H2", "intra_stroke", "band", center=[121, 79.0],
                        angle_deg=tangent_angle_at(e3.polyline, 0.78),
                        half_length=5.0, half_width=8.6, owner="E", note="second truncation of E"),
            HoleSpecGen("H3", "intra_stroke", "ellipse", center=[100.5, 52.0],
                        angle_deg=tangent_angle_at(f3.polyline, 0.2),
                        rx=4.4, ry=4.4, owner="F", note="intra void on F upper arm"),
            hug_ellipse("H4", e3.polyline, e3.half_width, 0.42, +1, 7.0, 4.0, gap=0.8,
                        note="bg void hugging E edge near a bend"),
            HoleSpecGen("H5", "background_side", "ellipse", center=[22, 22],
                        angle_deg=0.0, rx=5.0, ry=5.0, owner=None, note="corner background void"),
        ]))

    # ------------------------------------------------------------------ S04
    g4 = StrokeSpecGen(
        "G", [[14, 36], [60, 35], [110, 36], [178, 37]],
        half_width=11.0, center_depth=0.27, cross_gradient=0.00455, write_order=0,
        role="top horizontal earliest stroke (grid top rail)")
    h4 = StrokeSpecGen(
        "H", [[48, 14], [47, 70], [48, 120], [49, 178]],
        half_width=11.0, center_depth=0.375, cross_gradient=0.005, write_order=1,
        role="left vertical stroke (grid left rail)")
    i4 = StrokeSpecGen(
        "I", [[150, 14], [151, 70], [150, 120], [149, 178]],
        half_width=11.0, center_depth=0.58, cross_gradient=0.00545, write_order=3,
        role="right vertical latest-ish stroke (grid right rail)")
    j4 = StrokeSpecGen(
        "J", [[14, 158], [60, 157], [110, 158], [178, 159]],
        half_width=11.0, center_depth=0.48, cross_gradient=0.00545, write_order=2,
        role="bottom horizontal middle-order stroke (grid bottom rail)")
    pairs4 = [
        PairSpecGen("P4", "G", "H", "top-left crossing; H later"),
        PairSpecGen("P5", "G", "I", "top-right crossing; I later (clear contrast)"),
        PairSpecGen("P6", "H", "J", "bottom-left crossing; J later (close levels)"),
        PairSpecGen("P7", "J", "I", "bottom-right crossing; I later (close levels)"),
    ]
    order_map = {"G": 0, "H": 1, "J": 2, "I": 3}
    for pair in pairs4:
        pair._a_order = order_map[pair.stroke_a]
        pair._b_order = order_map[pair.stroke_b]
    specs.append(SampleSpecGen(
        sample_id="s04_multi_pairs", title="four-stroke 2x2 grid with four isolated overlap pairs",
        seed=master_seed + 404, height=192, width=192, depth_tol=0.02, scan_noise_sigma=0.0,
        strokes=[g4, h4, i4, j4], pairs=pairs4,
        holes=[
            HoleSpecGen("H1", "intra_stroke", "band", center=[48, 96],
                        angle_deg=90.0,
                        half_length=5.0, half_width=9.6, owner="H", note="truncation band on H"),
            HoleSpecGen("H2", "intra_stroke", "band", center=[100, 158],
                        angle_deg=0.0,
                        half_length=5.0, half_width=9.6, owner="J", note="truncation band on J"),
            HoleSpecGen("H3", "intra_stroke", "ellipse", center=[150, 96],
                        angle_deg=90.0,
                        rx=4.6, ry=4.6, owner="I", note="compact void on I"),
            hug_ellipse("H4", g4.polyline, g4.half_width, 0.5, -1, 7.0, 4.0, gap=0.8,
                        note="bg void hugging G top edge"),
            HoleSpecGen("H5", "background_side", "ellipse", center=[100, 98],
                        angle_deg=0.0, rx=6.0, ry=6.0, owner=None, note="central open-background void"),
            HoleSpecGen("H6", "background_side", "ellipse", center=[14, 14],
                        angle_deg=0.0, rx=5.0, ry=5.0, owner=None, note="corner bg void"),
        ]))

    # ------------------------------------------------------------------ S05
    k5 = StrokeSpecGen(
        "K", [[20, 90], [60, 88], [100, 86], [140, 84], [158, 83]],
        half_width=12.0, center_depth=0.40, cross_gradient=0.005, write_order=0,
        role="noisy-scan horizontal stroke")
    l5 = StrokeSpecGen(
        "L", [[100, 18], [101, 55], [102, 90], [103, 125], [104, 158]],
        half_width=12.0, center_depth=0.48, cross_gradient=0.005, write_order=1,
        role="noisy-scan vertical later stroke")
    p5 = PairSpecGen("P8", "K", "L", "slightly noisy scan; L later")
    p5._a_order, p5._b_order = k5.write_order, l5.write_order
    specs.append(SampleSpecGen(
        sample_id="s05_noisy_scan", title="low-noise scan robustness sample",
        seed=master_seed + 505, height=176, width=176, depth_tol=0.03, scan_noise_sigma=0.004,
        strokes=[k5, l5], pairs=[p5],
        holes=[
            HoleSpecGen("H1", "intra_stroke", "band", center=[62, 87.8],
                        angle_deg=tangent_angle_at(k5.polyline, 0.28),
                        half_length=5.0, half_width=10.2, owner="K", note="truncation on K"),
            hug_ellipse("H2", l5.polyline, l5.half_width, 0.72, -1, 7.0, 4.2, gap=0.8,
                        note="bg void hugging L right edge"),
            HoleSpecGen("H3", "intra_stroke", "ellipse", center=[101.5, 48],
                        angle_deg=tangent_angle_at(l5.polyline, 0.2),
                        rx=4.4, ry=4.4, owner="L", note="compact intra void on L"),
        ]))
    return specs


def render_sample(spec: SampleSpecGen) -> dict[str, np.ndarray]:
    """Render masks, truth depth, scan and hole mask from a spec."""
    xs, ys = grid_coordinates(spec.height, spec.width)
    stroke_masks = np.zeros((len(spec.strokes), spec.height, spec.width), dtype=np.uint8)
    depth_models: dict[str, np.ndarray] = {}
    for index, stroke in enumerate(spec.strokes):
        pdist = polyline_distance_field(xs, ys, stroke.polyline).distance
        mask = (pdist <= stroke.half_width).astype(np.uint8)
        stroke_masks[index] = mask
        depth_models[stroke.stroke_id] = (
            stroke.center_depth - stroke.cross_gradient * pdist
        )

    truth = np.full((spec.height, spec.width), BACKGROUND_DEPTH, dtype=np.float64)
    order_index = sorted(range(len(spec.strokes)),
                         key=lambda idx: spec.strokes[idx].write_order)
    for index in order_index:
        stroke = spec.strokes[index]
        mask = stroke_masks[index].astype(bool)
        truth[mask] = depth_models[stroke.stroke_id][mask]

    hole_mask = np.zeros((spec.height, spec.width), dtype=np.uint8)
    hole_records: list[dict[str, Any]] = []
    for hole in spec.holes:
        if hole.shape == "band":
            hmask = oriented_rectangle_mask(
                (spec.height, spec.width), tuple(hole.center),
                hole.half_length, hole.half_width, hole.angle_deg)
        else:
            hmask = oriented_ellipse_mask(
                (spec.height, spec.width), tuple(hole.center),
                hole.rx, hole.ry, hole.angle_deg)
        hole_mask[hmask] = 1
        hole_records.append({
            "hole_id": hole.hole_id,
            "kind_truth": hole.kind_truth,
            "shape": hole.shape,
            "center": [round(float(v), 3) for v in hole.center],
            "angle_deg": round(float(hole.angle_deg), 3),
            "half_length": hole.half_length,
            "half_width": hole.half_width,
            "rx": hole.rx,
            "ry": hole.ry,
            "owner": hole.owner,
            "note": hole.note,
            "pixel_count": int(hmask.sum()),
        })

    rng = np.random.default_rng(spec.seed)
    scan = truth.copy()
    if spec.scan_noise_sigma > 0.0:
        scan = scan + rng.normal(0.0, spec.scan_noise_sigma, size=scan.shape)
    scan[hole_mask.astype(bool)] = np.nan

    manifest = {
        "schema": "brushdepth-sample/v1",
        "sample_id": spec.sample_id,
        "title": spec.title,
        "seed": spec.seed,
        "generator": GENERATOR_VERSION,
        "master_seed": MASTER_SEED,
        "coords": "xy_pixel",
        "height": spec.height,
        "width": spec.width,
        "background_depth": BACKGROUND_DEPTH,
        "depth_tol": spec.depth_tol,
        "scan_noise_sigma": spec.scan_noise_sigma,
        "depth_model": "linear_roof composite by write_order; depth larger = later/on-top",
        "strokes": [
            {
                "stroke_id": s.stroke_id,
                "polyline": [[float(x), float(y)] for x, y in s.polyline],
                "half_width": s.half_width,
                "center_depth": s.center_depth,
                "cross_gradient": s.cross_gradient,
                "write_order": s.write_order,
                "role": s.role,
            }
            for s in spec.strokes
        ],
        "overlap_pairs": [
            {
                "pair_id": p.pair_id,
                "stroke_a": p.stroke_a,
                "stroke_b": p.stroke_b,
                "human_order": p.human_order,
                "scenario": p.scenario,
            }
            for p in spec.pairs
        ],
        "holes": hole_records,
    }
    return {"stroke_masks": stroke_masks, "hole_mask": hole_mask,
            "depth_truth": truth.astype(np.float32), "scan_depth": scan.astype(np.float64),
            "manifest": manifest}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_samples(out_dir: str | Path, *, master_seed: int = MASTER_SEED,
                     only: list[str] | None = None) -> list[Path]:
    """Generate the fixed-seed sample set into ``out_dir`` and return dirs."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    specs = build_sample_specs(master_seed)
    if only:
        wanted = set(only)
        specs = [spec for spec in specs if spec.sample_id in wanted]
        if not specs:
            raise ValueError(f"no samples match filter {only}")

    index_records: list[dict[str, Any]] = []
    sample_dirs: list[Path] = []
    for spec in specs:
        sample_dir = out_root / spec.sample_id
        sample_dir.mkdir(parents=True, exist_ok=True)
        rendered = render_sample(spec)
        np.save(sample_dir / "stroke_masks.npy", rendered["stroke_masks"])
        np.save(sample_dir / "hole_mask.npy", rendered["hole_mask"])
        np.save(sample_dir / "depth_truth.npy", rendered["depth_truth"])
        np.save(sample_dir / "scan_depth.npy", rendered["scan_depth"])
        with (sample_dir / "sample.json").open("w", encoding="utf-8") as handle:
            json.dump(rendered["manifest"], handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
        sample_dirs.append(sample_dir)
        files = ["sample.json", "stroke_masks.npy", "hole_mask.npy",
                 "depth_truth.npy", "scan_depth.npy"]
        index_records.append({
            "sample_id": spec.sample_id,
            "title": spec.title,
            "seed": spec.seed,
            "directory": spec.sample_id,
            "sha256": {name: _sha256_file(sample_dir / name) for name in files},
        })

    index = {
        "generator": GENERATOR_VERSION,
        "master_seed": master_seed,
        "generated_by": "brushdepth.generator.generate_samples",
        "samples": index_records,
    }
    with (out_root / "generation_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return sample_dirs
