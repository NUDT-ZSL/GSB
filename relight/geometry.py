"""Heightfield relief surface, pinhole cameras and splat rendering helpers.

World frame: the relief backboard lies in the plane z = 0, the relief
protrudes towards +z (towards the viewers).  Units are metres.
"""

import numpy as np

# ---------------------------------------------------------------------------
# Relief surface (heightfield)
# ---------------------------------------------------------------------------

GRID_N = 220            # heightfield samples per axis
RELIEF_W = 0.60         # metres (x extent)
RELIEF_H = 0.40         # metres (y extent)
RELIEF_MAX_H = 0.06     # metres


def make_heightfield():
    """Deterministic relief heightfield (a few gaussian bumps + ridges)."""
    n = GRID_N
    xs = np.linspace(-RELIEF_W / 2, RELIEF_W / 2, n)
    ys = np.linspace(-RELIEF_H / 2, RELIEF_H / 2, n)
    gx, gy = np.meshgrid(xs, ys)                      # (n, n)

    def bump(cx, cy, sx, sy, amp):
        return amp * np.exp(-(((gx - cx) / sx) ** 2 + ((gy - cy) / sy) ** 2))

    h = (
        bump(-0.12, 0.05, 0.10, 0.08, 1.00)
        + bump(0.10, -0.04, 0.07, 0.10, 0.85)
        + bump(0.16, 0.10, 0.05, 0.05, 0.60)
        + bump(-0.02, -0.11, 0.12, 0.05, 0.50)
        + 0.25 * np.cos(gx * 14.0) * np.cos(gy * 11.0) * np.exp(
            -((gx / 0.25) ** 2 + (gy / 0.16) ** 2))
    )
    h = h / h.max() * RELIEF_MAX_H

    # Analytic normals of the heightfield z = h(x, y).  Axis 0 of h is y,
    # axis 1 is x, so np.gradient returns (dh/dy, dh/dx).
    dhy, dhx = np.gradient(h, ys, xs)
    nz = np.ones_like(h)
    n = np.stack([-dhx, -dhy, nz], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)

    points = np.stack([gx, gy, h], axis=-1).reshape(-1, 3)   # (n*n, 3)
    normals = n.reshape(-1, 3)
    return points, normals, h


# ---------------------------------------------------------------------------
# Cameras
# ---------------------------------------------------------------------------

IMG_SIZE = 224
FOCAL_PX = 420.0
CAM_DIST = 1.10

VIEW_DEFS = (
    ("front", 0.0),
    ("left", 28.0),
    ("right", -28.0),
)


def make_camera(yaw_deg):
    """Look-at pinhole camera orbiting the relief centre around the y axis."""
    yaw = np.deg2rad(yaw_deg)
    target = np.array([0.0, 0.0, 0.02])
    pos = target + CAM_DIST * np.array([np.sin(yaw), 0.0, np.cos(yaw)])
    fwd = target - pos
    fwd /= np.linalg.norm(fwd)
    up_world = np.array([0.0, 1.0, 0.0])
    right = np.cross(fwd, up_world)
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    up /= np.linalg.norm(up)
    return {
        "pos": pos,
        "right": right,
        "up": up,
        "fwd": fwd,
        "fx": FOCAL_PX,
        "fy": FOCAL_PX,
        "cx": (IMG_SIZE - 1) / 2.0,
        "cy": (IMG_SIZE - 1) / 2.0,
        "size": IMG_SIZE,
    }


def project(cam, points):
    """Project world points -> (pixel_xy, depth).  z > 0 means in front."""
    d = points - cam["pos"]
    x = d @ cam["right"]
    y = d @ cam["up"]
    z = d @ cam["fwd"]
    px = cam["fx"] * x / z + cam["cx"]
    py = cam["cy"] - cam["fy"] * y / z
    return np.stack([px, py], axis=-1), z


def image_dir_to_world(cam, dx, dy):
    """Lift a 2D image-space direction to a world-space vector on the
    sensor plane (image +y points down, hence the minus on up)."""
    v = dx * cam["right"] - dy * cam["up"]
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


# ---------------------------------------------------------------------------
# Splat rendering of the heightfield into each view
# ---------------------------------------------------------------------------

def render_view(cam, points, point_rgb, point_nrm):
    """Splat surface points into the camera image with a z-buffer, then
    inpaint the few uncovered pixels from filled neighbours.

    Returns image (H,W,3), world-normal map (H,W,3), surface-point index
    map (H,W) int32 and the valid mask (H,W) bool.
    """
    size = cam["size"]
    pxy, z = project(cam, points)
    xi = np.round(pxy[:, 0]).astype(np.int64)
    yi = np.round(pxy[:, 1]).astype(np.int64)
    inside = (xi >= 0) & (xi < size) & (yi >= 0) & (yi < size) & (z > 0)

    zbuf = np.full((size, size), np.inf)
    idx_map = np.full((size, size), -1, dtype=np.int64)
    order = np.where(inside)[0]
    # Keep nearest point per pixel.
    flat = yi[order] * size + xi[order]
    zf = z[order]
    sort = np.argsort(zf, kind="stable")
    flat_s = flat[sort]
    keep = np.ones_like(flat_s, dtype=bool)
    keep[1:] = flat_s[1:] != flat_s[:-1]
    chosen = order[sort][keep]
    zbuf[yi[chosen], xi[chosen]] = z[chosen]
    idx_map[yi[chosen], xi[chosen]] = chosen

    img = np.zeros((size, size, 3))
    nrm = np.zeros((size, size, 3))
    filled = idx_map >= 0
    img[filled] = point_rgb[idx_map[filled]]
    nrm[filled] = point_nrm[idx_map[filled]]

    # Inpaint holes (and a one-pixel margin) by iterative neighbour averaging.
    img = _inpaint(img, filled)
    nrm = _inpaint(nrm, filled)
    nrm_len = np.linalg.norm(nrm, axis=-1, keepdims=True)
    nrm = nrm / np.maximum(nrm_len, 1e-9)
    idx_filled = _inpaint_index(idx_map, filled)

    # Valid mask: pixels whose back-projected ray hits the relief footprint.
    mask = _footprint_mask(cam)
    return img, nrm, idx_filled.astype(np.int32), mask


def _inpaint(arr, filled, iters=40):
    out = arr.copy()
    known = filled.copy()
    for _ in range(iters):
        if known.all():
            break
        acc = np.zeros_like(out)
        cnt = np.zeros(out.shape[:2])
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            shifted_known = np.zeros_like(known)
            shifted_val = np.zeros_like(out)
            sl_dst = [slice(None), slice(None)]
            sl_src = [slice(None), slice(None)]
            sl_dst[0] = slice(max(0, dy), out.shape[0] + min(0, dy))
            sl_src[0] = slice(max(0, -dy), out.shape[0] + min(0, -dy))
            sl_dst[1] = slice(max(0, dx), out.shape[1] + min(0, dx))
            sl_src[1] = slice(max(0, -dx), out.shape[1] + min(0, -dx))
            shifted_known[tuple(sl_dst)] = known[tuple(sl_src)]
            shifted_val[tuple(sl_dst)] = out[tuple(sl_src)]
            take = shifted_known & ~known
            acc[take] += shifted_val[take]
            cnt[take] += 1
        fill = (~known) & (cnt > 0)
        out[fill] = acc[fill] / cnt[fill][:, None]
        known |= fill
    return out


def _inpaint_index(idx_map, filled, iters=40):
    out = idx_map.copy()
    known = filled.copy()
    for _ in range(iters):
        if known.all():
            break
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            dst = (slice(max(0, dy), out.shape[0] + min(0, dy)),
                   slice(max(0, dx), out.shape[1] + min(0, dx)))
            src = (slice(max(0, -dy), out.shape[0] + min(0, -dy)),
                   slice(max(0, -dx), out.shape[1] + min(0, -dx)))
            take = np.zeros_like(known)
            take[dst] = known[src] & ~known[dst]
            out[take] = out[src][take[dst]]
            known |= take
    return out


def _footprint_mask(cam):
    """Pixels whose ray passes through the relief bounding rectangle."""
    size = cam["size"]
    ys, xs = np.mgrid[0:size, 0:size]
    dx = (xs - cam["cx"]) / cam["fx"]
    dy = -(ys - cam["cy"]) / cam["fy"]
    ray = (dx[..., None] * cam["right"] + dy[..., None] * cam["up"]
           + cam["fwd"])
    ray = ray / np.linalg.norm(ray, axis=-1, keepdims=True)
    # Intersect with plane z = 0 (backboard).
    denom = ray[..., 2]
    t = -cam["pos"][2] / np.where(np.abs(denom) < 1e-9, np.nan, denom)
    hit = cam["pos"] + t[..., None] * ray
    inside = ((t > 0)
              & (np.abs(hit[..., 0]) <= RELIEF_W / 2)
              & (np.abs(hit[..., 1]) <= RELIEF_H / 2))
    return inside

