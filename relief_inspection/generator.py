"""Fixed-seed synthetic inspection dataset generator with embedded metric truth."""

import json
import os

import numpy as np

from .common import FORMAT_VERSION, to_native
from .depth import gaussian_blur

H = W = 64
FX = FY = 120.0
CX = CY = 31.5

ARTWORK_ID = "relief_01"
BATCH_ID = "batch_001"
CALIB_ID = "calib_relief_01_2026Q4"

REFERENCE_POINTS = {
    "R0": (6.0, 6.0), "R1": (30.0, 5.0), "R2": (57.0, 7.0), "R3": (8.0, 32.0),
    "R4": (58.0, 33.0), "R5": (14.0, 46.0), "R6": (34.0, 58.0), "R7": (56.0, 56.0),
}
HOLDOUT_POINTS = {
    "H0": (24.0, 10.0), "H1": (40.0, 16.0), "H2": (24.0, 52.0), "H3": (50.0, 48.0),
}
ANNOTATED_POINTS = {
    "A0": (10.0, 10.0), "A1": (40.0, 8.0), "A2": (20.0, 22.0), "A3": (23.0, 25.0),
    "A4": (17.0, 19.0), "A5": (44.0, 40.0), "A6": (47.0, 43.0), "A7": (6.0, 44.0),
    "A8": (30.0, 34.0), "A9": (52.0, 20.0), "A10": (28.0, 48.0), "A11": (58.0, 50.0),
}

REFERENCE_PAIRS = [
    ("RP01", "R0", "R1"), ("RP02", "R1", "R2"), ("RP03", "R0", "R3"),
    ("RP04", "R3", "R5"), ("RP05", "R5", "R7"), ("RP06", "R6", "R7"),
    ("RP07", "R2", "R4"), ("RP08", "R4", "R7"), ("RP09", "R1", "R6"),
    ("RP10", "R3", "R6"),
]
HOLDOUT_PAIRS = [("HP01", "H0", "H1"), ("HP02", "H2", "H3"), ("HP03", "H0", "H2")]
ANNOTATED_PAIRS = [
    ("AP01", "A0", "A1"), ("AP02", "A1", "A9"), ("AP03", "A2", "A3"),
    ("AP04", "A2", "A4"), ("AP05", "A3", "A4"), ("AP06", "A5", "A6"),
    ("AP07", "A7", "A10"), ("AP08", "A8", "A9"), ("AP09", "A10", "A11"),
    ("AP10", "A2", "A8"), ("AP11", "A5", "A8"), ("AP12", "A0", "A2"),
    ("AP13", "A6", "A11"), ("AP14", "A4", "A7"),
]

REGIONS = [
    {"region_id": "REG_BULGE", "rect": [14, 16, 27, 29], "tolerance_m": 0.003},
    {"region_id": "REG_SPALL", "rect": [39, 35, 50, 46], "tolerance_m": 0.003},
    {"region_id": "REG_CLEAN", "rect": [28, 48, 40, 60], "tolerance_m": 0.003},
]

LOW_TEXTURE_PATCHES = [(8, 40, 20, 52), (48, 8, 58, 18)]
BULGE_CENTER = (20.0, 22.0)
BULGE_AMP = 0.008
BULGE_SIGMA = 5.0
SPALL_CENTER = (44.0, 40.0)
SPALL_AMP = -0.010
SPALL_SIGMA = 4.0


def _grid():
    v, u = np.mgrid[0:H, 0:W].astype(np.float64)
    return u, v


def _gauss(u, v, center, amp, sigma):
    return amp * np.exp(-(((u - center[0]) ** 2 + (v - center[1]) ** 2) / (2 * sigma**2)))


def baseline_surface():
    u, v = _grid()
    z = 2.0 + 0.01 * np.sin(2 * np.pi * u / 31.0) * np.cos(2 * np.pi * v / 37.0)
    z = z + _gauss(u, v, (45.0, 14.0), 0.008, 8.0)
    z = z + _gauss(u, v, (12.0, 50.0), 0.006, 6.0)
    return z


def current_surface(z_base):
    u, v = _grid()
    z = z_base + _gauss(u, v, BULGE_CENTER, BULGE_AMP, BULGE_SIGMA)
    z = z + _gauss(u, v, SPALL_CENTER, SPALL_AMP, SPALL_SIGMA)
    return z


def _bilinear(img, u, v):
    x0 = int(np.floor(u))
    y0 = int(np.floor(v))
    x1 = min(x0 + 1, img.shape[1] - 1)
    y1 = min(y0 + 1, img.shape[0] - 1)
    dx, dy = u - x0, v - y0
    return float(
        img[y0, x0] * (1 - dx) * (1 - dy) + img[y0, x1] * dx * (1 - dy)
        + img[y1, x0] * (1 - dx) * dy + img[y1, x1] * dx * dy
    )


def _backproject(u, v, z):
    return [(u - CX) * z / FX, (v - CY) * z / FY, z]


def _points_3d(points, z_map):
    out = {}
    for pid, (u, v) in points.items():
        out[pid] = _backproject(u, v, _bilinear(z_map, u, v))
    return out


def _pair_distances(pairs, points_3d):
    out = []
    for pair_id, a, b in pairs:
        pa = np.array(points_3d[a])
        pb = np.array(points_3d[b])
        out.append({"pair_id": pair_id, "a": a, "b": b, "distance_m": float(np.linalg.norm(pa - pb))})
    return out


def _damp_map():
    damp = np.ones((H, W))
    for u0, v0, u1, v1 in LOW_TEXTURE_PATCHES:
        damp[v0:v1, u0:u1] = 0.3
    return damp


def _texture(rng):
    tex = gaussian_blur(rng.standard_normal((H, W)), 0.8)
    tex = tex / tex.std() * 0.0015
    for u0, v0, u1, v1 in LOW_TEXTURE_PATCHES:
        tex[v0:v1, u0:u1] *= 0.05
    return tex


def _shading(z_cur):
    dv, du = np.gradient(z_cur)
    norm = np.sqrt(du**2 + dv**2 + 1.0)
    light = np.array([0.25, -0.35, 0.9])
    light = light / np.linalg.norm(light)
    sh = (-du * light[0] - dv * light[1] + light[2]) / norm
    return 0.03 * (sh - sh.mean())


def render_image(z_cur, rng):
    z0 = 2.0
    damp = _damp_map()
    z_eff = z0 + damp * (z_cur - z0)
    tex = _texture(rng)
    img = (z_eff / z0) * (1.0 + tex) * (1.0 + _shading(z_cur))
    img = img + rng.normal(0.0, 0.0004, (H, W))
    return img


def _keypoints_meta(extra_out_of_bounds=False):
    kps = {}
    for pid, (u, v) in sorted(REFERENCE_POINTS.items()):
        kps[pid] = {"u": u, "v": v, "kind": "reference"}
    for pid, (u, v) in sorted(HOLDOUT_POINTS.items()):
        kps[pid] = {"u": u, "v": v, "kind": "holdout"}
    for pid, (u, v) in sorted(ANNOTATED_POINTS.items()):
        kps[pid] = {"u": u, "v": v, "kind": "annotated"}
    if extra_out_of_bounds:
        kps["A12"] = {"u": 70.0, "v": -3.0, "kind": "annotated"}
    return kps


def generate_dataset(out_dir, seed):
    """Generate the full dataset; returns the manifest path."""
    rng = np.random.default_rng(seed)
    z_base = baseline_surface()
    z_cur = current_surface(z_base)

    all_points = {}
    all_points.update(REFERENCE_POINTS)
    all_points.update(HOLDOUT_POINTS)
    all_points.update(ANNOTATED_POINTS)
    base_3d = _points_3d(all_points, z_base)
    cur_3d = _points_3d(all_points, z_cur)

    art_dir = os.path.join(out_dir, ARTWORK_ID)
    photo_dir = os.path.join(art_dir, "batches", BATCH_ID, "photos")
    meta_dir = os.path.join(art_dir, "batches", BATCH_ID, "meta")
    truth_dir = os.path.join(art_dir, "truth", BATCH_ID)
    for d in (photo_dir, meta_dir, truth_dir):
        os.makedirs(d, exist_ok=True)

    np.save(os.path.join(art_dir, "baseline_depth.npy"), z_base)
    baseline = {
        "format_version": FORMAT_VERSION,
        "artwork_id": ARTWORK_ID,
        "camera": {"fx": FX, "fy": FY, "cx": CX, "cy": CY},
        "depth_file": "baseline_depth.npy",
        "keypoints_3d": base_3d,
        "regions": REGIONS,
    }
    with open(os.path.join(art_dir, "baseline.json"), "w", encoding="utf-8") as fh:
        json.dump(to_native(baseline), fh, sort_keys=True, indent=2)
        fh.write("\n")

    calibration = {
        "calib_id": CALIB_ID,
        "source": "calibration_log_2026Q4",
        "reference_pairs": _pair_distances(REFERENCE_PAIRS, base_3d),
        "holdout_pairs": _pair_distances(HOLDOUT_PAIRS, base_3d),
    }
    with open(os.path.join(art_dir, "calibration.json"), "w", encoding="utf-8") as fh:
        json.dump(to_native(calibration), fh, sort_keys=True, indent=2)
        fh.write("\n")

    photo_ids = ["img_001", "img_002"]
    for idx, photo_id in enumerate(photo_ids):
        img = render_image(z_cur, rng)
        np.save(os.path.join(photo_dir, f"{photo_id}.npy"), img)
        meta = {
            "format_version": FORMAT_VERSION,
            "photo_id": photo_id,
            "artwork_id": ARTWORK_ID,
            "batch_id": BATCH_ID,
            "image_file": f"photos/{photo_id}.npy",
            "calib_id": CALIB_ID,
            "intrinsics": {"fx": FX, "fy": FY, "cx": CX, "cy": CY},
            "pose": {"R": np.eye(3).tolist(), "t": [0.0, 0.0, 0.0]},
            "keypoints": _keypoints_meta(extra_out_of_bounds=(photo_id == "img_002")),
            "reference_pairs": [p[0] for p in REFERENCE_PAIRS],
            "holdout_pairs": [p[0] for p in HOLDOUT_PAIRS],
            "annotated_pairs": [
                {"pair_id": p, "a": a, "b": b} for p, a, b in ANNOTATED_PAIRS
            ],
        }
        with open(os.path.join(meta_dir, f"{photo_id}.json"), "w", encoding="utf-8") as fh:
            json.dump(to_native(meta), fh, sort_keys=True, indent=2)
            fh.write("\n")

        depth_name = f"{photo_id}_depth.npy"
        np.save(os.path.join(truth_dir, depth_name), z_cur)
        region_truth = []
        for region in REGIONS:
            u0, v0, u1, v1 = region["rect"]
            disp = float(np.mean((z_cur - z_base)[v0:v1, u0:u1]))
            region_truth.append(
                {
                    "region_id": region["region_id"],
                    "mean_displacement_m": disp,
                    "deformed": bool(abs(disp) > region["tolerance_m"]),
                }
            )
        truth = {
            "format_version": FORMAT_VERSION,
            "photo_id": photo_id,
            "depth_file": depth_name,
            "keypoints_3d": cur_3d,
            "reference_pairs": _pair_distances(REFERENCE_PAIRS, cur_3d),
            "holdout_pairs": _pair_distances(HOLDOUT_PAIRS, cur_3d),
            "annotated_pairs": _pair_distances(ANNOTATED_PAIRS, cur_3d),
            "regions": region_truth,
        }
        with open(os.path.join(truth_dir, f"{photo_id}.json"), "w", encoding="utf-8") as fh:
            json.dump(to_native(truth), fh, sort_keys=True, indent=2)
            fh.write("\n")

    manifest = {
        "format_version": FORMAT_VERSION,
        "seed": seed,
        "artworks": [
            {"artwork_id": ARTWORK_ID, "batches": [BATCH_ID], "photos": photo_ids}
        ],
    }
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(to_native(manifest), fh, sort_keys=True, indent=2)
        fh.write("\n")
    return manifest_path
