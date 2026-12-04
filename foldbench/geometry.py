"""Fold geometry model v1.

Coordinate convention
---------------------
Flat artwork pixels use image coordinates (x right, y down), unit = design px.

For every panel-crease registration we build a *crease frame*:

* origin ``O``     = crease segment start (``p0``)
* axis ``eu``      = unit vector along the crease (p0 -> p1); folded ``U`` axis
* axis ``ev``      = unit perpendicular pointing into the panel; folded ``V`` axis

A flat point ``p`` has frame coordinates ``(u, v)`` with ``u=(p-O).eu`` and
``v=(p-O).ev`` (``v >= 0`` inside the panel).

The panel affine maps frame coordinates into the folded panel metric frame:
``U = u``, ``V = k(theta) * v`` where ``k(theta)=1+sensitivity*(90-theta)`` is
the fold-angle calibration (nominal carton fold 90 deg -> 1.0).

Cross-crease / corner art additionally receives a local bend field near the
crease.  The strain component elongates the motif *along* the crease
(``dU/du = 1 + g(v)``) while the drift component shifts features perpendicular
to the datum (positional deviation).  Stretch rates are Jacobian means over
region samples; offsets are mapped anchors minus the generator-provided
nominal datum coordinates.

The preview renderer inverts this map on an output grid and bilinearly samples
the flat artwork, so the visible deformation and the quantified metrics share
one mathematical model.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import numpy as np
from PIL import Image

Point = Tuple[float, float]


# ---------------------------------------------------------------------------
# Basic vector helpers
# ---------------------------------------------------------------------------

def as_xy(value: Any) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    return arr.reshape(2)


def length(a: np.ndarray) -> float:
    return float(np.hypot(a[0], a[1]))


@dataclass
class CreaseFrame:
    crease_id: str
    origin: np.ndarray       # O, shape (2,)
    eu: np.ndarray           # unit along crease, shape (2,)
    ev: np.ndarray           # unit into panel, shape (2,)
    crease_length: float

    def to_uv(self, xy: Any) -> Tuple[float, float]:
        p = as_xy(xy)
        d = p - self.origin
        return float(d @ self.eu), float(d @ self.ev)

    def to_xy(self, u: float, v: float) -> np.ndarray:
        return self.origin + u * self.eu + v * self.ev


def crease_frame(crease: Dict[str, Any], panel_bbox: Any) -> CreaseFrame:
    """Build the crease frame whose ``ev`` points into ``panel_bbox``."""
    p0 = as_xy(crease["p0"])
    p1 = as_xy(crease["p1"])
    direction = p1 - p0
    crease_len = length(direction)
    eu = direction / crease_len if crease_len > 1e-9 else np.array([1.0, 0.0])
    perpendicular = np.array([-eu[1], eu[0]])
    x0, y0, x1, y1 = [float(v) for v in panel_bbox]
    center = np.array([(x0 + x1) * 0.5, (y0 + y1) * 0.5])
    if (center - p0) @ perpendicular < 0.0:
        perpendicular = -perpendicular
    return CreaseFrame(
        crease_id=str(crease["id"]),
        origin=p0,
        eu=eu,
        ev=perpendicular,
        crease_length=crease_len,
    )


def panel_depth_along(frame: CreaseFrame, panel_bbox: Any) -> float:
    """Panel extent perpendicular to the crease (distance of far edge)."""
    x0, y0, x1, y1 = [float(v) for v in panel_bbox]
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return max(abs(frame.to_uv(c)[1]) for c in corners)


# ---------------------------------------------------------------------------
# Fold / bend model
# ---------------------------------------------------------------------------

def fold_intensity(theta_deg: float, bm: Dict[str, Any]) -> float:
    """Bend intensity: 0 when flat (180 deg), 1 at nominal 90 deg, >1 sharper."""
    raw = (180.0 - float(theta_deg)) / 90.0
    lo = float(bm.get("intensity_min", 0.0))
    hi = float(bm.get("intensity_max", 2.0))
    return float(min(hi, max(lo, raw)))


def fold_perp_scale(theta_deg: float, angle_sensitivity: float) -> float:
    """Affine calibration along the perpendicular crease axis."""
    return 1.0 + float(angle_sensitivity) * (90.0 - float(theta_deg))


def band_profile(v: float, band: float) -> float:
    """Smooth profile = 1 on the crease (v=0), 0 at/beyond ``band``."""
    if band <= 1e-9:
        return 0.0
    t = min(1.0, max(0.0, 1.0 - v / band))
    return t * t * (3.0 - 2.0 * t)


@dataclass
class BendField:
    enabled: bool
    band: float
    strain: float          # peak along-crease strain coefficient at v=0
    drift: float           # peak perpendicular drift in design px at v=0
    intensity: float
    center_u: float        # along-crease centre used by the localized strain

    @classmethod
    def for_registration(cls, cfg: Dict[str, Any], crease: Dict[str, Any],
                         region: Optional[Dict[str, Any]], center_u: float,
                         enabled: bool) -> "BendField":
        bm = cfg["bend_model"]
        intensity = fold_intensity(float(crease.get("fold_angle_deg", 90.0)), bm)
        boost = 1.0
        if region is not None and region.get("kind") == "corner_press":
            boost = float(bm.get("corner_boost", 1.0))
        return cls(
            enabled=enabled,
            band=float(bm["band_width_px"]),
            strain=float(bm["strain_base"]) * boost,
            drift=float(bm["drift_px"]) * boost,
            intensity=intensity,
            center_u=center_u,
        )

    def profile(self, v: float) -> float:
        if not self.enabled:
            return 0.0
        return band_profile(v, self.band) * self.intensity

    def map_uv(self, u: float, v: float, perp_scale: float = 1.0) -> Tuple[float, float]:
        """Map crease-frame coords ``(u, v)`` to folded metric coords ``(U,V)``."""
        if not self.enabled:
            return u, perp_scale * v
        prof = self.profile(v)
        g = self.strain * prof
        d = self.drift * prof
        u_b = u + g * (u - self.center_u)
        v_b = v + d
        return u_b, perp_scale * v_b


def affine_matrix(frame: CreaseFrame, perp_scale: float) -> np.ndarray:
    """3x3 homogeneous affine mapping flat xy -> folded metric (U, V).

    U = eu . (p - O)
    V = k * ev . (p - O)
    """
    a = frame.eu[0]
    b = frame.eu[1]
    c = -(frame.eu @ frame.origin)
    d = perp_scale * frame.ev[0]
    e = perp_scale * frame.ev[1]
    f = -perp_scale * (frame.ev @ frame.origin)
    return np.array([[a, b, c], [d, e, f], [0.0, 0.0, 1.0]], dtype=float)


def affine_params(matrix: np.ndarray) -> Dict[str, float]:
    """Six affine parameters ``U=a*x+b*y+c``, ``V=d*x+e*y+f``."""
    return {
        "a": float(matrix[0, 0]), "b": float(matrix[0, 1]), "c": float(matrix[0, 2]),
        "d": float(matrix[1, 0]), "e": float(matrix[1, 1]), "f": float(matrix[1, 2]),
    }


def map_xy_to_uv(xy: Any, frame: CreaseFrame, perp_scale: float,
                 bend: Optional[BendField] = None) -> Tuple[float, float]:
    u, v = frame.to_uv(xy)
    if bend is None:
        return u, perp_scale * v
    return bend.map_uv(u, v, perp_scale)


def jacobian_stretch(u: float, v: float, bend: BendField, perp_scale: float,
                     eps: float = 1e-3) -> Tuple[float, float]:
    """Local stretch factors along crease (``dU/du``) and perpendicular
    (``dV/dv``) via central differences of the total map."""
    def f(uu: float, vv: float) -> Tuple[float, float]:
        return bend.map_uv(uu, vv, perp_scale)

    up, _ = f(u + eps, v)
    um, _ = f(u - eps, v)
    _, vp = f(u, v + eps)
    _, vm = f(u, v - eps)
    ju = (up - um) / (2.0 * eps)
    jv = (vp - vm) / (2.0 * eps)
    return float(ju), float(jv)


# ---------------------------------------------------------------------------
# Shape sampling (region geometry predicates)
# ---------------------------------------------------------------------------

def point_in_shape(x: float, y: float, shape: Dict[str, Any]) -> bool:
    kind = shape.get("type", "rect")
    if kind == "rect":
        x0, y0, x1, y1 = shape["bbox"]
        return x0 <= x <= x1 and y0 <= y <= y1
    if kind == "ellipse":
        cx, cy, rx, ry = shape["cx"], shape["cy"], shape["rx"], shape["ry"]
        return ((x - cx) / max(rx, 1e-9)) ** 2 + ((y - cy) / max(ry, 1e-9)) ** 2 <= 1.0
    if kind == "polygon":
        return _point_in_polygon(x, y, [tuple(p) for p in shape["points"]])
    return False


def _point_in_polygon(x: float, y: float, polygon) -> bool:
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (1e-12 + yj - yi) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def sample_region_points(region: Dict[str, Any], panel_bbox: Any,
                         step: float = 4.0) -> np.ndarray:
    """Deterministic grid sample of region shape clipped to the panel bbox.

    Returns an ``(N, 2)`` array of flat pixel coordinates.
    """
    shape = region["shape"]
    rx0, ry0, rx1, ry1 = _shape_bbox(shape)
    px0, py0, px1, py1 = [float(v) for v in panel_bbox]
    x0 = max(rx0, px0)
    y0 = max(ry0, py0)
    x1 = min(rx1, px1)
    y1 = min(ry1, py1)
    if x1 <= x0 or y1 <= y0:
        return np.zeros((0, 2), dtype=float)
    xs = np.arange(x0 + step * 0.5, x1, step)
    ys = np.arange(y0 + step * 0.5, y1, step)
    if len(xs) == 0 or len(ys) == 0:
        return np.zeros((0, 2), dtype=float)
    grid_x, grid_y = np.meshgrid(xs, ys)
    points = np.column_stack([grid_x.ravel(), grid_y.ravel()])
    keep = [point_in_shape(float(px), float(py), shape) for px, py in points]
    return points[np.asarray(keep, dtype=bool)]


def _shape_bbox(shape: Dict[str, Any]) -> Tuple[float, float, float, float]:
    kind = shape.get("type", "rect")
    if kind == "rect":
        return tuple(float(v) for v in shape["bbox"])  # type: ignore[return-value]
    if kind == "ellipse":
        cx, cy, rx, ry = shape["cx"], shape["cy"], shape["rx"], shape["ry"]
        return cx - rx, cy - ry, cx + rx, cy + ry
    pts = np.asarray(shape["points"], dtype=float)
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def shape_intersects_bbox(shape: Dict[str, Any], bbox: Any) -> bool:
    sx0, sy0, sx1, sy1 = _shape_bbox(shape)
    px0, py0, px1, py1 = [float(v) for v in bbox]
    if sx1 < px0 or sx0 > px1 or sy1 < py0 or sy0 > py1:
        return False
    step = max(2.0, min(sx1 - sx0, sy1 - sy0) / 24.0)
    return len(sample_region_points({"shape": shape}, bbox, step=step)) > 0


# ---------------------------------------------------------------------------
# Image warp (inverse mapping + bilinear sampling)
# ---------------------------------------------------------------------------

def _bilinear_sample(image: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Bilinearly sample ``image`` (H,W,C uint8/float) at float coords."""
    height, width = image.shape[:2]
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    wx = (xs - x0).astype(np.float64)[..., None]
    wy = (ys - y0).astype(np.float64)[..., None]
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y1, 0, height - 1)
    ia = image[y0c, x0c].astype(np.float64)
    ib = image[y0c, x1c].astype(np.float64)
    ic = image[y1c, x0c].astype(np.float64)
    idd = image[y1c, x1c].astype(np.float64)
    top = ia * (1.0 - wx) + ib * wx
    bottom = ic * (1.0 - wx) + idd * wx
    return top * (1.0 - wy) + bottom * wy


def render_panel_tile(image_rgba: np.ndarray, frame: CreaseFrame,
                      panel_bbox: Any, crease: Dict[str, Any], cfg: Dict[str, Any],
                      bend_enabled: bool, center_u: Optional[float] = None,
                      preview_scale: Optional[float] = None) -> Image.Image:
    """Render one folded panel tile: inverse-warp the flat panel image.

    The tile axes are ``X = U`` along the crease and ``Y = V`` into the panel.
    """
    render_cfg = cfg.get("render", {})
    ps = float(preview_scale if preview_scale is not None else render_cfg.get("preview_scale", 1.0))
    pad = int(render_cfg.get("preview_pad_px", 24))
    bm = cfg["bend_model"]
    theta = float(crease.get("fold_angle_deg", 90.0))
    perp_scale = fold_perp_scale(theta, float(bm.get("angle_sensitivity", 0.0)))
    depth = panel_depth_along(frame, panel_bbox)
    length = frame.crease_length
    out_w = int(round(length * ps)) + 2 * pad
    out_h = int(round(depth * ps * max(perp_scale, 1.0))) + 2 * pad
    out_w = max(out_w, 8)
    out_h = max(out_h, 8)

    if center_u is None:
        center_u = length * 0.5
    bend = BendField.for_registration(
        cfg, crease, region=None, center_u=float(center_u), enabled=bool(bend_enabled)
    )
    # for_registration with region=None uses no corner boost; apply base params.
    if bend_enabled:
        bend.strain = float(bm["strain_base"])
        bend.drift = float(bm["drift_px"])

    xs_tile = (np.arange(out_w, dtype=np.float64) + 0.5 - pad) / ps
    ys_tile = (np.arange(out_h, dtype=np.float64) + 0.5 - pad) / ps
    grid_u_out, grid_v_out = np.meshgrid(xs_tile, ys_tile)
    v_target = grid_v_out / perp_scale  # V metric before perp calibration

    # Invert v = v + drift*prof(v)  ->  v_frame via bisection (monotone tuned).
    if bend.enabled and (bend.drift * bend.intensity > 1e-9):
        lo = np.zeros_like(v_target)
        hi = np.maximum(v_target, 1.0) + bend.band
        for _ in range(16):
            mid = (lo + hi) * 0.5
            f_mid = mid + bend.drift * bend.intensity * band_profile_vec(mid, bend.band)
            go_high = f_mid < v_target
            lo = np.where(go_high, mid, lo)
            hi = np.where(go_high, hi, mid)
        v_frame = (lo + hi) * 0.5
    else:
        v_frame = np.clip(v_target, -2.0, depth + 2.0)

    prof = band_profile_vec(v_frame, bend.band) * bend.intensity if bend.enabled else np.zeros_like(v_frame)
    g = bend.strain * prof
    u_frame = (grid_u_out + g * bend.center_u) / (1.0 + g)

    flat_x = frame.origin[0] + u_frame * frame.eu[0] + v_frame * frame.ev[0]
    flat_y = frame.origin[1] + u_frame * frame.eu[1] + v_frame * frame.ev[1]
    sampled = _bilinear_sample(image_rgba, flat_x, flat_y)
    sampled = np.clip(np.round(sampled), 0, 255).astype(np.uint8)
    # Keep only source points strictly inside this panel's crease-frame domain.
    # Boundary bilinear footprints stay on the panel side, so a re-rendered
    # neighbouring panel cannot change a cached clean panel's preview hash.
    valid = ((u_frame >= 0.0) & (u_frame <= length)
             & (v_frame >= 0.0) & (v_frame <= depth))
    sampled[~valid, 3] = 0
    sampled[~valid, :3] = 0
    return Image.fromarray(sampled, mode="RGBA")


def band_profile_vec(v: np.ndarray, band: float) -> np.ndarray:
    if band <= 1e-9:
        return np.zeros_like(v)
    t = np.clip(1.0 - v / band, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)
