"""Fixed-seed synthetic fixture generation.

Generates a self-contained offline benchmark repository:

* grayscale fragment images rendered from the same vector geometry that is
  exported as contour / fracture-edge annotations (per-fragment random
  rotation / scale / translation);
* bone-part reference templates (distinctive canonical outlines + previews);
* true splice groups built by cutting template outlines with shared, exactly
  complementary fracture curves;
* shape-similar hard negatives (silhouette twins with non-mating edges);
* weathered / dirty texture cases that must be flagged unusable;
* malformed inputs carrying the business error codes;
* a second batch containing new fragments and re-cleaned fragments whose
  geometry is unchanged but whose image/cleaning state changed.

Everything is deterministic given ``SEED``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .geometry import polygon_mask
from .util import dump_json


SEED = 20261204
CANVAS = 640


# ---------------------------------------------------------------------------
# Reference template specs (canonical coordinates, image convention y-down)
# ---------------------------------------------------------------------------

def _build_outline(tpl: dict) -> np.ndarray:
    L = tpl["L"]
    center = tpl["center"]
    width = tpl["width"]
    n_arc = 150
    x_top = np.linspace(0.0, L, n_arc)
    top = np.column_stack([x_top, center(x_top) - width(x_top)])

    rc = tpl["right_cap"]
    if rc["mode"] == "round":
        phi = np.linspace(-np.pi / 2, np.pi / 2, 30)
        right_cap = np.column_stack([
            L + rc["rx"] * np.cos(phi),
            center(L) + width(L) * np.sin(phi),
        ])
    else:
        v = np.linspace(-1.0, 1.0, 30)
        right_cap = np.column_stack([
            L + rc.get("bulge", 5.0) * (1.0 - v ** 2),
            center(L) + v * width(L),
        ])

    x_bot = np.linspace(L, 0.0, n_arc)
    bottom = np.column_stack([x_bot, center(x_bot) + width(x_bot)])

    lc = tpl["left_cap"]
    if lc["mode"] == "round":
        phi = np.linspace(np.pi / 2, 3 * np.pi / 2, 30)
        left_cap = np.column_stack([
            lc["rx"] * np.cos(phi),
            center(0.0) + width(0.0) * np.sin(phi),
        ])
    else:
        v = np.linspace(1.0, -1.0, 30)
        left_cap = np.column_stack([
            -lc.get("bulge", 4.0) * (1.0 - v ** 2),
            center(0.0) + v * width(0.0),
        ])

    parts = [top, right_cap, bottom, left_cap]
    return np.vstack(parts)


def template_specs() -> dict[str, dict]:
    femur = {
        "template_id": "TPL_FEMUR",
        "part_name": "femur",
        "part_name_zh": "股骨",
        "description": "长骨干，一端有不对称膨大的近端髁/头，另一端为较宽远端 flare，整体微弓。",
        "L": 620.0,
        "center": lambda x: 16.0 * np.sin(np.pi * x / 620.0),
        "width": lambda x: 34.0
        + 46.0 * np.exp(-((x - 28.0) / 64.0) ** 2)
        + 14.0 * np.exp(-((x + 10.0) / 30.0) ** 2)
        + 24.0 * np.exp(-((x - (620.0 - 18.0)) / 52.0) ** 2),
        "left_cap": {"mode": "round", "rx": 58.0},
        "right_cap": {"mode": "round", "rx": 30.0},
    }
    humerus = {
        "template_id": "TPL_HUMERUS",
        "part_name": "humerus",
        "part_name_zh": "肱骨",
        "description": "直长骨干，近端为大而圆的肱骨头，远端有对称外展髁部。",
        "L": 560.0,
        "center": lambda x: 0.0 * x,
        "width": lambda x: 28.0
        + 58.0 * np.exp(-((x - 8.0) / 52.0) ** 2)
        + 26.0 * np.exp(-((x - (560.0 - 12.0)) / 42.0) ** 2),
        "left_cap": {"mode": "round", "rx": 52.0},
        "right_cap": {"mode": "round", "rx": 24.0},
    }
    tibia = {
        "template_id": "TPL_TIBIA",
        "part_name": "tibia",
        "part_name_zh": "胫骨",
        "description": "较粗短的骨干，近端为宽而近平直的平台，远端较窄圆。",
        "L": 470.0,
        "center": lambda x: 6.0 * np.sin(np.pi * x / 470.0),
        "width": lambda x: 30.0
        + 62.0 * np.exp(-(x / 85.0) ** 2)
        + 18.0 * np.exp(-((x - (470.0 - 10.0)) / 40.0) ** 2),
        "left_cap": {"mode": "flat", "bulge": 4.0},
        "right_cap": {"mode": "round", "rx": 20.0},
    }
    phalanx = {
        "template_id": "TPL_PHALANX",
        "part_name": "phalanx",
        "part_name_zh": "指(趾)骨",
        "description": "小型沙漏状完整骨，两端膨大、中段收窄。",
        "L": 150.0,
        "center": lambda x: 0.0 * x,
        "width": lambda x: 20.0
        + 9.0 * np.exp(-((x - 18.0) / 22.0) ** 2)
        + 9.0 * np.exp(-((x - (150.0 - 18.0)) / 22.0) ** 2),
        "left_cap": {"mode": "round", "rx": 16.0},
        "right_cap": {"mode": "round", "rx": 16.0},
    }
    rib = {
        "template_id": "TPL_RIB",
        "part_name": "rib",
        "part_name_zh": "肋骨",
        "description": "细薄强弧形条骨，宽度近均匀，两端圆钝。",
        "L": 420.0,
        "center": lambda x: 58.0 * np.sin(np.pi * x / (420.0 * 0.92)),
        "width": lambda x: 15.0 + 2.0 * np.sin(np.pi * x / 420.0),
        "left_cap": {"mode": "round", "rx": 15.0},
        "right_cap": {"mode": "round", "rx": 15.0},
    }
    decoy = {
        "template_id": "TPL_DECOY_SHAFT",
        "part_name": "generic_shaft",
        "part_name_zh": " generic长骨(干扰模板,不用于真值)",
        "description": "生成形似负样本用的通用直骨干外形。",
        "L": 520.0,
        "center": lambda x: 0.0 * x,
        "width": lambda x: 38.0 + 4.0 * np.sin(np.pi * x / 520.0),
        "left_cap": {"mode": "round", "rx": 38.0},
        "right_cap": {"mode": "round", "rx": 38.0},
    }
    for t in (femur, humerus, tibia, phalanx, rib, decoy):
        t["polygon"] = _build_outline(t)
    return {
        "TPL_FEMUR": femur,
        "TPL_HUMERUS": humerus,
        "TPL_TIBIA": tibia,
        "TPL_PHALANX": phalanx,
        "TPL_RIB": rib,
        "TPL_DECOY_SHAFT": decoy,
    }


# ---------------------------------------------------------------------------
# Fracture curves and piece construction
# ---------------------------------------------------------------------------

def make_cut_curve(tpl: dict, xk: float, rng: np.random.Generator,
                   style: str = "wave") -> np.ndarray:
    """Create a fracture curve spanning the outline at x=xk.

    Returns points ordered top -> bottom (v=-1 -> +1) with exact endpoints
    on the template boundary.
    """
    v = np.linspace(-1.0, 1.0, 56)
    y = tpl["center"](xk) + v * tpl["width"](xk)
    envelope = 1.0 - v ** 2
    if style == "wave":
        amp = rng.uniform(10.0, 17.0)
        freq = rng.uniform(1.2, 2.1)
        phase = rng.uniform(0.0, 2 * np.pi)
        h2_amp = rng.uniform(0.25, 0.55)
        h2_freq = freq * rng.uniform(2.0, 2.7)
        h2_phase = rng.uniform(0.0, 2 * np.pi)
        wave = (np.sin(2 * np.pi * freq * v + phase)
                + h2_amp * np.sin(2 * np.pi * h2_freq * v + h2_phase)) / (1 + h2_amp)
        dx = envelope * amp * wave
    elif style == "broad_arc":
        amp = rng.uniform(22.0, 30.0)
        # Smooth symmetric single bulge with a gentle lean.
        dx = envelope * amp * (0.85 + 0.15 * np.sin(np.pi * v + 0.6))
    elif style == "skew_bulge":
        amp = rng.uniform(20.0, 28.0)
        # Strongly asymmetric skewed bulge (distinct curvature signature).
        dx = envelope * amp * (0.35 + 0.85 * (v + 1.0) / 2.0)
    elif style == "double_hump":
        amp = rng.uniform(14.0, 20.0)
        dx = envelope * amp * np.sin(2.0 * np.pi * 1.6 * v + 0.9)
    elif style == "s_curve":
        amp = rng.uniform(16.0, 22.0)
        dx = envelope * amp * np.sin(1.25 * np.pi * v + 0.7)
    elif style == "random_wave":
        amp = rng.uniform(12.0, 20.0)
        freq = rng.uniform(1.6, 2.6)
        phase = rng.uniform(0.0, 2 * np.pi)
        dx = envelope * amp * np.sin(2 * np.pi * freq * v + phase)
    else:
        raise ValueError(style)
    return np.column_stack([xk + dx, y])


def _top_arc(tpl, x0, x1, n=90):
    x = np.linspace(x0, x1, n)
    return np.column_stack([x, tpl["center"](x) - tpl["width"](x)])


def _bottom_arc(tpl, x0, x1, n=90):
    x = np.linspace(x0, x1, n)
    return np.column_stack([x, tpl["center"](x) + tpl["width"](x)])


def _cap_left(tpl, n=28):
    c0, w0 = tpl["center"](0.0), tpl["width"](0.0)
    lc = tpl["left_cap"]
    if lc["mode"] == "round":
        phi = np.linspace(np.pi / 2, 3 * np.pi / 2, n)
        return np.column_stack([lc["rx"] * np.cos(phi), c0 + w0 * np.sin(phi)])
    v = np.linspace(1.0, -1.0, n)
    return np.column_stack([-lc.get("bulge", 4.0) * (1 - v ** 2), c0 + v * w0])


def _cap_right(tpl, n=28):
    L = tpl["L"]
    cL, wL = tpl["center"](L), tpl["width"](L)
    rc = tpl["right_cap"]
    if rc["mode"] == "round":
        phi = np.linspace(-np.pi / 2, np.pi / 2, n)
        return np.column_stack([L + rc["rx"] * np.cos(phi), cL + wL * np.sin(phi)])
    v = np.linspace(-1.0, 1.0, n)
    return np.column_stack([L + rc.get("bulge", 5.0) * (1 - v ** 2), cL + v * wL])


class Piece:
    """A built fragment: canonical contour + named edge segments/ranges."""

    def __init__(self, contour: np.ndarray, edges: list[dict]):
        self.contour = contour
        self.edges = edges


def _assemble(segments: list[np.ndarray], edge_specs: list[tuple[str, np.ndarray]]):
    """Concatenate segments; record contour index ranges for edge segments."""
    contour_parts: list[np.ndarray] = []
    edges: list[dict] = []
    # edge_specs aligns with segments flagged as edges by identity of array.
    edge_arrays = {id(seg): eid for eid, seg in edge_specs}
    cursor = 0
    for seg in segments:
        start = cursor
        contour_parts.append(seg)
        cursor += len(seg)
        end = cursor - 1
        eid = edge_arrays.get(id(seg))
        if eid is not None:
            edges.append({
                "edge_id": eid,
                "points": seg,
                "contour_index_range": [int(start), int(end)],
            })
    return Piece(np.vstack(contour_parts), edges)


def build_left_end(tpl: dict, cut_curve: np.ndarray, edge_id: str) -> Piece:
    xk = float(cut_curve[0, 0])  # dx at v=±1 is zero -> xk exact
    xk = float(np.median(cut_curve[[0, -1], 0]))
    top = _top_arc(tpl, 0.0, xk)
    edge = cut_curve
    bottom = _bottom_arc(tpl, xk, 0.0)
    cap = _cap_left(tpl)
    return _assemble([top, edge, bottom, cap], [(edge_id, edge)])


def build_middle(tpl: dict, cut_left: np.ndarray, cut_right: np.ndarray,
                 id_left: str, id_right: str) -> Piece:
    xl = float(np.median(cut_left[[0, -1], 0]))
    xr = float(np.median(cut_right[[0, -1], 0]))
    top = _top_arc(tpl, xl, xr)
    edge_r = cut_right
    bottom = _bottom_arc(tpl, xr, xl)
    edge_l = cut_left[::-1].copy()
    return _assemble([top, edge_r, bottom, edge_l],
                     [(id_right, edge_r), (id_left, edge_l)])


def build_right_end(tpl: dict, cut_curve: np.ndarray, edge_id: str) -> Piece:
    xk = float(np.median(cut_curve[[0, -1], 0]))
    top = _top_arc(tpl, xk, tpl["L"])
    cap = _cap_right(tpl)
    bottom = _bottom_arc(tpl, tpl["L"], xk)
    edge = cut_curve[::-1].copy()
    return _assemble([top, cap, bottom, edge], [(edge_id, edge)])


def build_full(tpl: dict) -> Piece:
    return Piece(tpl["polygon"].copy(), [])


# ---------------------------------------------------------------------------
# Placement (similarity transform into a canvas) and rendering
# ---------------------------------------------------------------------------

def stable_seed(fid: str, salt: str = "") -> int:
    digest = hashlib.sha256(f"{fid}|{salt}".encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def place_piece(contour_canon: np.ndarray, fid: str, canvas: int = CANVAS) -> dict:
    rng = np.random.default_rng(stable_seed(fid, "placement"))
    mn = contour_canon.min(axis=0)
    mx = contour_canon.max(axis=0)
    pc = (mn + mx) / 2.0
    theta = float(rng.uniform(0.0, 2.0 * np.pi))
    scale = float(rng.uniform(0.82, 1.18))
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    rot = np.array([[cos_t, -sin_t], [sin_t, cos_t]])
    rotated = (contour_canon - pc) @ rot.T * scale
    extent = rotated.max(axis=0) - rotated.min(axis=0)
    fit = min(1.0, (canvas - 130.0) / max(float(extent.max()), 1.0))
    scale *= fit
    rotated = (contour_canon - pc) @ rot.T * scale
    center = np.array([
        canvas / 2.0 + rng.uniform(-22.0, 22.0),
        canvas / 2.0 + rng.uniform(-22.0, 22.0),
    ])
    poly_img = rotated + center
    return {
        "poly_img": poly_img,
        "pcx": float(pc[0]), "pcy": float(pc[1]),
        "theta": theta, "scale": scale,
        "cx": float(center[0]), "cy": float(center[1]),
        "canon_bbox": (float(mn[0]), float(mn[1]), float(mx[0]), float(mx[1])),
    }


def transform_points(points_canon: np.ndarray, placement: dict) -> np.ndarray:
    pts = np.asarray(points_canon, dtype=float)
    theta, s = placement["theta"], placement["scale"]
    cos_t, sin_t = np.cos(theta), np.sin(theta)
    rot = np.array([[cos_t, -sin_t], [sin_t, cos_t]])
    pc = np.array([placement["pcx"], placement["pcy"]])
    center = np.array([placement["cx"], placement["cy"]])
    return (pts - pc) @ rot.T * s + center


def _value_noise_field(x: np.ndarray, y: np.ndarray, rng: np.random.Generator,
                       octaves: int = 3) -> np.ndarray:
    total = np.zeros_like(x)
    amp = 1.0
    norm = 0.0
    for o in range(octaves):
        fx = rng.uniform(0.006, 0.016) * (2 ** o)
        fy = rng.uniform(0.006, 0.016) * (2 ** o)
        p1 = rng.uniform(0, 2 * np.pi)
        p2 = rng.uniform(0, 2 * np.pi)
        p3 = rng.uniform(0, 2 * np.pi)
        field = (0.6 * np.sin(fx * x + p1) * np.sin(fy * y + p2)
                 + 0.4 * np.sin(0.7 * (fx + fy) * x + p3))
        total += amp * field
        norm += amp
        amp *= 0.5
    return total / max(norm, 1e-9)


def render_fragment_image(poly_img: np.ndarray, placement: dict, tex: dict,
                          fid: str, salt: str, canvas: int = CANVAS) -> Image.Image:
    rng = np.random.default_rng(stable_seed(fid, f"texture:{salt}"))
    h = w = canvas
    bg = 96.0 + rng.normal(0.0, 4.0, (h, w))
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    bg += 5.0 * np.sin(xx * 0.011 + 1.7) * np.sin(yy * 0.013 + 0.4)

    mask = polygon_mask((h, w), poly_img)
    dx = xx - placement["cx"]
    dy = yy - placement["cy"]
    th = placement["theta"]
    s = placement["scale"]
    cos_t, sin_t = np.cos(th), np.sin(th)
    lx = (cos_t * dx + sin_t * dy) / s
    ly = (-sin_t * dx + cos_t * dy) / s
    cx = lx + placement["pcx"]
    cy = ly + placement["pcy"]

    bone = float(tex.get("base", 184.0)) + float(tex.get("mottle_amp", 14.0)) \
        * _value_noise_field(cx, cy, rng, 3)
    stria_phase = float(tex.get("stria_phase", 0.0))
    stria_spacing = float(tex.get("stria_spacing", 8.0))
    stria_amp = float(tex.get("stria_amp", 8.0))
    if stria_amp > 0:
        wobble = 2.5 * _value_noise_field(cx * 0.5, cy * 0.5, rng, 2)
        bone += stria_amp * np.sin(2 * np.pi * cy / stria_spacing + stria_phase + wobble)

    xmin, ymin, xmax, ymax = placement["canon_bbox"]
    n_pits = int(tex.get("n_pits", 24))
    for _ in range(n_pits):
        px = rng.uniform(xmin, xmax)
        py = rng.uniform(ymin, ymax)
        pr = rng.uniform(1.4, 3.6) * float(tex.get("pit_scale", 1.0))
        depth = rng.uniform(18.0, 52.0) * float(tex.get("pit_depth_scale", 1.0))
        d2 = (cx - px) ** 2 + (cy - py) ** 2
        bone -= depth * np.exp(-d2 / (2.0 * pr * pr))

    bone += rng.normal(0.0, float(tex.get("noise_amp", 2.5)), (h, w))

    if tex.get("dirt", False):
        dirt = 26.0 * _value_noise_field(cx, cy, rng, 2)
        bone = 0.55 * bone + 0.45 * 118.0 + dirt + rng.normal(0.0, 6.0, (h, w))

    img = bg.copy()
    img[mask] = np.clip(bone[mask], 0, 255)
    img += rng.normal(0.0, 1.8, (h, w))
    img = np.clip(img, 0, 255).astype(np.uint8)
    return Image.fromarray(img, mode="L")


# ---------------------------------------------------------------------------
# Texture profiles
# ---------------------------------------------------------------------------

def tex_clean(seed_phase: float = 0.0, **over) -> dict:
    prof = {
        "base": 185.0, "mottle_amp": 13.0, "stria_amp": 9.0,
        "stria_spacing": 8.0, "stria_phase": seed_phase,
        "n_pits": 22, "noise_amp": 2.2, "dirt": False,
    }
    prof.update(over)
    return prof


def tex_weathered(phase: float = 0.0, dirt: bool = False) -> dict:
    return {
        "base": 176.0, "mottle_amp": 20.0, "stria_amp": 2.5,
        "stria_spacing": 8.0, "stria_phase": phase,
        "n_pits": 170, "pit_scale": 1.5, "pit_depth_scale": 1.15,
        "noise_amp": 7.0, "dirt": dirt,
    }


def tex_raw_dirty(phase: float = 0.0) -> dict:
    return {
        "base": 182.0, "mottle_amp": 15.0, "stria_amp": 4.0,
        "stria_spacing": 8.0, "stria_phase": phase,
        "n_pits": 30, "noise_amp": 8.0, "dirt": True,
    }


# ---------------------------------------------------------------------------
# Generation driver
# ---------------------------------------------------------------------------

def _write_template_files(data_dir: Path, specs: dict[str, dict]) -> list[dict]:
    tpl_dir = data_dir / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for tid, tpl in specs.items():
        payload = {
            "template_id": tid,
            "part_name": tpl["part_name"].strip(),
            "part_name_zh": tpl["part_name_zh"],
            "description": tpl["description"],
            "canonical_units": "canonical-coordinate units (scale normalized by pipeline)",
            "canonical_polygon": np.round(tpl["polygon"], 3).tolist(),
        }
        dump_json(tpl_dir / f"{tid}.json", payload)
        preview = Image.new("L", (520, 520), 245)
        draw = ImageDraw.Draw(preview)
        poly = tpl["polygon"]
        mn = poly.min(axis=0)
        mx = poly.max(axis=0)
        scale = 420.0 / max(mx[0] - mn[0], mx[1] - mn[1])
        mapped = (poly - mn) * scale + 50
        draw.polygon([(float(x), float(y)) for x, y in mapped], fill=210, outline=60)
        preview.save(tpl_dir / f"{tid}_preview.png")
        written.append(tid)
    return written


def _write_fragment(*, data_dir: Path, batch: str, fid: str, layer: str,
                    find_spot: dict, cleaning_state: str, piece: Piece,
                    placement: dict, image: Image.Image) -> dict:
    img_dir = data_dir / "batches" / batch / "images"
    ann_dir = data_dir / "batches" / batch / "annotations"
    img_dir.mkdir(parents=True, exist_ok=True)
    ann_dir.mkdir(parents=True, exist_ok=True)

    image_path = img_dir / f"{fid}.png"
    image.save(image_path)

    contour_img = transform_points(piece.contour, placement)
    edges_out = []
    for edge in piece.edges:
        pts_img = transform_points(edge["points"], placement)
        edges_out.append({
            "edge_id": edge["edge_id"],
            "cut_id": edge.get("cut_id"),
            "contour_index_range": edge["contour_index_range"],
            "points": np.round(pts_img, 2).tolist(),
        })
    annotation = {
        "fragment_id": fid,
        "layer": layer,
        "find_spot": find_spot,
        "cleaning_state": cleaning_state,
        "image": f"images/{fid}.png",
        "contour": np.round(contour_img, 2).tolist(),
        "fracture_edges": edges_out,
        "generator": {"seed": SEED, "synthetic": True},
    }
    dump_json(ann_dir / f"{fid}.json", annotation)
    return {
        "fragment_id": fid,
        "annotation": f"annotations/{fid}.json",
        "image": f"images/{fid}.png",
    }


def _spot(grid: str, x: float, y: float, depth: float) -> dict:
    return {"grid": grid, "x_cm": x, "y_cm": y, "depth_cm": depth}


def generate_all(repo_root: str | Path) -> dict:
    root = Path(repo_root)
    data_dir = root / "data"
    specs = template_specs()
    reference_specs = {k: v for k, v in specs.items() if k != "TPL_DECOY_SHAFT"}
    template_ids = _write_template_files(data_dir, reference_specs)

    rng = np.random.default_rng(SEED)
    fem, hum, tib, pha, rib, decoy = (specs[k] for k in
                                      ("TPL_FEMUR", "TPL_HUMERUS", "TPL_TIBIA",
                                       "TPL_PHALANX", "TPL_RIB", "TPL_DECOY_SHAFT"))

    cut_fem_1 = make_cut_curve(fem, 210.0, rng, "wave")
    cut_fem_2 = make_cut_curve(fem, 400.0, rng, "wave")
    cut_hum_1 = make_cut_curve(hum, 280.0, rng, "wave")
    cut_tib_1 = make_cut_curve(tib, 170.0, rng, "wave")
    cut_tib_2 = make_cut_curve(tib, 320.0, rng, "wave")
    cut_rib_1 = make_cut_curve(rib, 210.0, rng, "wave")

    # Fake edges for look-alike decoys.
    fake_neg1 = make_cut_curve(fem, 210.0, rng, "skew_bulge")
    fake_neg2 = make_cut_curve(hum, 280.0, rng, "s_curve")
    fake_neg3 = make_cut_curve(decoy, 260.0, rng, "random_wave")
    fake_neg4 = make_cut_curve(decoy, 260.0, rng, "double_hump")
    fake_rev = make_cut_curve(decoy, 200.0, rng, "random_wave")

    jobs = []

    def add_job(fid, layer, spot, piece, outputs):
        placement = place_piece(piece.contour, fid)
        jobs.append({"fid": fid, "layer": layer, "spot": spot, "piece": piece,
                     "placement": placement, "outputs": outputs})

    # --- True assembly groups (batch 1) ----------------------------------
    add_job("FEM1", "T3-L2", _spot("G3", 12.4, 5.1, 32.0),
            build_left_end(fem, cut_fem_1, "FEM1-E1"),
            [("batch_001", "raw", tex_raw_dirty(0.3)),
             ("batch_002", "cleaned", tex_clean(0.3))])
    add_job("FEM2", "T3-L2", _spot("G3", 13.1, 5.6, 33.5),
            build_middle(fem, cut_fem_1, cut_fem_2, "FEM2-E1", "FEM2-E2"),
            [("batch_001", "raw", tex_weathered(1.1, dirt=True)),
             ("batch_002", "cleaned", tex_weathered(1.1, dirt=False))])
    add_job("FEM3", "T3-L2", _spot("G3", 14.0, 6.2, 31.0),
            build_right_end(fem, cut_fem_2, "FEM3-E1"),
            [("batch_001", "cleaned", tex_clean(2.2, stria_amp=8.5))])

    add_job("HUM1", "T2-L1", _spot("G2", 8.2, 9.4, 28.0),
            build_left_end(hum, cut_hum_1, "HUM1-E1"),
            [("batch_001", "cleaned", tex_clean(0.9, stria_spacing=7.0, stria_amp=8.0, base=182.0))])
    add_job("HUM2", "T2-L1", _spot("G2", 9.0, 9.0, 29.5),
            build_right_end(hum, cut_hum_1, "HUM2-E1"),
            [("batch_001", "cleaned", tex_clean(1.4, stria_spacing=7.0, stria_amp=8.0, base=182.0))])

    add_job("TIB1", "T4-L3", _spot("G4", 21.5, 3.3, 36.0),
            build_left_end(tib, cut_tib_1, "TIB1-E1"),
            [("batch_001", "cleaned", tex_clean(2.8, stria_spacing=6.0, stria_amp=7.0, base=178.0))])
    add_job("TIB2", "T4-L3", _spot("G4", 22.2, 3.9, 37.5),
            build_middle(tib, cut_tib_1, cut_tib_2, "TIB2-E1", "TIB2-E2"),
            [("batch_001", "cleaned", tex_clean(3.1, stria_spacing=6.0, stria_amp=7.0, base=178.0))])
    add_job("TIB3", "T4-L3", _spot("G4", 23.0, 4.4, 35.0),
            build_right_end(tib, cut_tib_2, "TIB3-E1"),
            [("batch_001", "cleaned", tex_clean(3.6, stria_spacing=6.0, stria_amp=7.0, base=178.0))])

    add_job("PHA1", "T1-L0", _spot("G1", 3.1, 11.2, 18.0),
            build_full(pha),
            [("batch_001", "cleaned", tex_clean(0.0, stria_spacing=5.0, stria_amp=5.0, n_pits=12, base=190.0))])

    # --- Hard-negative look-alikes ---------------------------------------
    add_job("NEG1", "T3-L2", _spot("G3", 15.2, 5.0, 30.0),
            build_left_end(fem, fake_neg1, "NEG1-E1"),
            [("batch_001", "cleaned", tex_clean(0.3, stria_amp=9.0, base=185.0))])
    add_job("NEG2", "T2-L1", _spot("G2", 10.4, 8.8, 27.0),
            build_left_end(hum, fake_neg2, "NEG2-E1"),
            [("batch_001", "cleaned", tex_clean(0.9, stria_spacing=7.0, stria_amp=8.0, base=182.0))])
    add_job("NEG3", "T4-L3", _spot("G4", 24.1, 4.0, 38.0),
            build_left_end(decoy, fake_neg3, "NEG3-E1"),
            [("batch_001", "cleaned", tex_weathered(0.6))])
    add_job("NEG4", "T4-L3", _spot("G4", 24.8, 4.7, 36.5),
            build_left_end(decoy, fake_neg4, "NEG4-E1"),
            [("batch_001", "cleaned", tex_clean(1.9, stria_amp=7.0, n_pits=34))])

    # --- Unmatched / ambiguous review fragment ----------------------------
    add_job("REV1", "T3-L2", _spot("G3", 16.0, 6.8, 34.0),
            build_left_end(decoy, fake_rev, "REV1-E1"),
            [("batch_001", "cleaned", tex_clean(4.2, stria_amp=6.0, n_pits=40, base=176.0))])

    # --- Batch 2 new true pair (rib) --------------------------------------
    add_job("RIB1", "T5-L2", _spot("G5", 31.0, 7.7, 41.0),
            build_left_end(rib, cut_rib_1, "RIB1-E1"),
            [("batch_002", "cleaned", tex_clean(1.7, stria_spacing=6.0, stria_amp=10.0, base=181.0))])
    add_job("RIB2", "T5-L2", _spot("G5", 31.8, 8.2, 40.0),
            build_right_end(rib, cut_rib_1, "RIB2-E1"),
            [("batch_002", "cleaned", tex_clean(2.0, stria_spacing=6.0, stria_amp=10.0, base=181.0))])

    manifests = {"batch_001": [], "batch_002": []}
    for job in jobs:
        for batch, state, tex_profile in job["outputs"]:
            salt = f"{batch}:{state}"
            image = render_fragment_image(
                job["placement"]["poly_img"], job["placement"], tex_profile,
                fid=job["fid"], salt=salt,
            )
            entry = _write_fragment(
                data_dir=data_dir, batch=batch, fid=job["fid"], layer=job["layer"],
                find_spot=job["spot"], cleaning_state=state, piece=job["piece"],
                placement=job["placement"], image=image,
            )
            manifests[batch].append(entry)

    # --- Malformed input fixtures (batch 1) ------------------------------
    error_entries = _write_error_fixtures(data_dir)
    manifests["batch_001"].extend(error_entries)

    for batch, entries in manifests.items():
        dump_json(data_dir / "batches" / batch / "manifest.json", {
            "batch_id": batch,
            "seed": SEED,
            "description": f"{'第一批：清洗台初始摊开碎片（含干扰与缺陷输入）' if batch == 'batch_001' else '第二批：新到肋骨碎片 + FEM1/FEM2 重新清洗影像'}",
            "fragments": entries,
        })

    truth = _build_truth()
    truth_dir = data_dir / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)
    dump_json(truth_dir / "ground_truth.json", truth)

    return {
        "data_dir": str(data_dir),
        "templates": template_ids,
        "batch1_entries": len(manifests["batch_001"]),
        "batch2_entries": len(manifests["batch_002"]),
        "truth_pairs": len(truth["true_pairs"]),
    }


def _write_error_fixtures(data_dir: Path) -> list[dict]:
    """Write the four/five malformed-input cases with expected error codes."""
    entries = []
    b1 = data_dir / "batches" / "batch_001"
    img_dir = b1 / "images"
    ann_dir = b1 / "annotations"
    img_dir.mkdir(parents=True, exist_ok=True)
    ann_dir.mkdir(parents=True, exist_ok=True)

    def simple_blob_image(path: Path, size: int = 220, gray: int = 180):
        yy, xx = np.mgrid[0:size, 0:size]
        arr = np.full((size, size), 95, dtype=np.uint8)
        mask = ((xx - size / 2) / 70) ** 2 + ((yy - size / 2) / 55) ** 2 < 1
        arr[mask] = gray
        rng = np.random.default_rng(7)
        arr = np.clip(arr.astype(int) + rng.normal(0, 3, arr.shape), 0, 255).astype(np.uint8)
        Image.fromarray(arr, "L").save(path)

    # ERR_IMG: annotation valid but image file missing.
    fid = "ERR_IMG"
    dump_json(ann_dir / f"{fid}.json", {
        "fragment_id": fid, "layer": "T1-L1",
        "find_spot": _spot("G1", 1.0, 1.0, 10.0), "cleaning_state": "cleaned",
        "image": f"images/{fid}.png",
        "contour": [[70, 70], [150, 70], [160, 140], [90, 160]],
        "fracture_edges": [],
    })
    entries.append({"fragment_id": fid, "annotation": f"annotations/{fid}.json",
                    "image": f"images/{fid}.png"})

    # ERR_NOPOLY: image present, contour polygon missing.
    fid = "ERR_NOPOLY"
    simple_blob_image(img_dir / f"{fid}.png")
    dump_json(ann_dir / f"{fid}.json", {
        "fragment_id": fid, "layer": "T1-L1",
        "find_spot": _spot("G1", 2.0, 1.0, 11.0), "cleaning_state": "cleaned",
        "image": f"images/{fid}.png",
        "fracture_edges": [{"edge_id": f"{fid}-E1", "points": [[80, 120], [120, 125], [150, 118]]}],
    })
    entries.append({"fragment_id": fid, "annotation": f"annotations/{fid}.json",
                    "image": f"images/{fid}.png"})

    # ERR_FEWPTS: contour has only 4 vertices (< min 6).
    fid = "ERR_FEWPTS"
    simple_blob_image(img_dir / f"{fid}.png", size=200)
    dump_json(ann_dir / f"{fid}.json", {
        "fragment_id": fid, "layer": "T1-L1",
        "find_spot": _spot("G1", 3.0, 1.0, 12.0), "cleaning_state": "raw",
        "image": f"images/{fid}.png",
        "contour": [[60, 60], [140, 60], [140, 140], [60, 140]],
        "fracture_edges": [],
    })
    entries.append({"fragment_id": fid, "annotation": f"annotations/{fid}.json",
                    "image": f"images/{fid}.png"})

    # ERR_INCEDGE: fracture edge annotation without points.
    fid = "ERR_INCEDGE"
    simple_blob_image(img_dir / f"{fid}.png", size=240)
    contour = [[60, 60], [120, 50], [190, 70], [200, 140], [150, 190], [80, 180], [50, 120]]
    dump_json(ann_dir / f"{fid}.json", {
        "fragment_id": fid, "layer": "T1-L1",
        "find_spot": _spot("G1", 4.0, 1.0, 13.0), "cleaning_state": "cleaned",
        "image": f"images/{fid}.png",
        "contour": contour,
        "fracture_edges": [{"edge_id": f"{fid}-E1", "note": "标注中断，缺少坐标点"}],
    })
    entries.append({"fragment_id": fid, "annotation": f"annotations/{fid}.json",
                    "image": f"images/{fid}.png"})

    # ERR_SHORTEDGE: fracture edge far too short.
    fid = "ERR_SHORTEDGE"
    simple_blob_image(img_dir / f"{fid}.png", size=240)
    contour = [[60, 60], [120, 50], [190, 70], [200, 140], [150, 190], [80, 180], [50, 120]]
    dump_json(ann_dir / f"{fid}.json", {
        "fragment_id": fid, "layer": "T1-L1",
        "find_spot": _spot("G1", 5.0, 1.0, 14.0), "cleaning_state": "cleaned",
        "image": f"images/{fid}.png",
        "contour": contour,
        "fracture_edges": [{
            "edge_id": f"{fid}-E1",
            "points": [[110, 110], [112, 111], [114, 110], [116, 111], [118, 110]],
        }],
    })
    entries.append({"fragment_id": fid, "annotation": f"annotations/{fid}.json",
                    "image": f"images/{fid}.png"})
    return entries


def _build_truth() -> dict:
    true_pairs = [
        {"pair_id": "TP-01", "a": "FEM1", "b": "FEM2", "group": "G_FEMUR",
         "part": "femur", "batch": "batch_001", "evidence_cut": "C-FEM-1"},
        {"pair_id": "TP-02", "a": "FEM2", "b": "FEM3", "group": "G_FEMUR",
         "part": "femur", "batch": "batch_001", "evidence_cut": "C-FEM-2"},
        {"pair_id": "TP-03", "a": "HUM1", "b": "HUM2", "group": "G_HUMERUS",
         "part": "humerus", "batch": "batch_001", "evidence_cut": "C-HUM-1"},
        {"pair_id": "TP-04", "a": "TIB1", "b": "TIB2", "group": "G_TIBIA",
         "part": "tibia", "batch": "batch_001", "evidence_cut": "C-TIB-1"},
        {"pair_id": "TP-05", "a": "TIB2", "b": "TIB3", "group": "G_TIBIA",
         "part": "tibia", "batch": "batch_001", "evidence_cut": "C-TIB-2"},
        {"pair_id": "TP-06", "a": "RIB1", "b": "RIB2", "group": "G_RIB",
         "part": "rib", "batch": "batch_002", "evidence_cut": "C-RIB-1"},
    ]
    groups = {
        "G_FEMUR": {"part": "femur", "template": "TPL_FEMUR",
                    "members": ["FEM1", "FEM2", "FEM3"], "batch": "batch_001"},
        "G_HUMERUS": {"part": "humerus", "template": "TPL_HUMERUS",
                      "members": ["HUM1", "HUM2"], "batch": "batch_001"},
        "G_TIBIA": {"part": "tibia", "template": "TPL_TIBIA",
                    "members": ["TIB1", "TIB2", "TIB3"], "batch": "batch_001"},
        "G_PHALANX": {"part": "phalanx", "template": "TPL_PHALANX",
                      "members": ["PHA1"], "batch": "batch_001", "note": "完整骨，无断裂边"},
        "G_RIB": {"part": "rib", "template": "TPL_RIB",
                  "members": ["RIB1", "RIB2"], "batch": "batch_002"},
    }
    part_labels = {}
    for g in groups.values():
        for fid in g["members"]:
            part_labels[fid] = g["part"]
    hard_negatives = [
        {"pair_id": "HN-01", "a": "NEG1", "b": "FEM1",
         "reason": "NEG1 外轮廓是 FEM1 的近似孪生，但断裂边为单一宽弧，与 C-FEM-1 不互补"},
        {"pair_id": "HN-02", "a": "NEG2", "b": "HUM1",
         "reason": "NEG2 外形近似 HUM1（大圆头），断裂边为 S 形假曲线，不咬合"},
        {"pair_id": "HN-03", "a": "NEG3", "b": "NEG4",
         "reason": "NEG3/NEG4 共用近似直骨干外形，两条随机断裂边彼此不互补"},
    ]
    return {
        "schema_version": 1,
        "seed": SEED,
        "description": "固定种子合成的人工标注真值：可拼接对、部位归类、形似硬负样本、风化/清洗标记与输入错误码。",
        "true_pairs": true_pairs,
        "groups": groups,
        "part_labels": part_labels,
        "hard_negative_pairs": hard_negatives,
        "texture_usable_final": {
            "FEM1": True,
            "FEM2": False,
            "NEG3": False,
        },
        "weathered_fragments": ["FEM2", "NEG3"],
        "cleaning_changed": ["FEM1", "FEM2"],
        "batch2_new": ["RIB1", "RIB2"],
        "review_expected": ["REV1"],
        "error_cases": {
            "ERR_IMG": "BONE_E1001_IMAGE_MISSING",
            "ERR_NOPOLY": "BONE_E2001_CONTOUR_POLYGON_MISSING",
            "ERR_FEWPTS": "BONE_E2002_CONTOUR_TOO_FEW_POINTS",
            "ERR_INCEDGE": "BONE_E3001_FRACTURE_ANNOTATION_INCOMPLETE",
            "ERR_SHORTEDGE": "BONE_E3002_FRACTURE_EDGE_TOO_SHORT",
        },
    }
