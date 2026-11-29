"""Deterministic mechanical-component image generator.

A fixed seed produces, for every component type:

* ``clean``      - the undamaged grayscale component image (0-255 float)
* ``damaged``    - the same image with defect regions overwritten
* ``mask``       - boolean defect mask
* ``orientation``- analytic texture direction field (line angles, radians)
* ``orient_conf``- analytic confidence (1 inside textured material, 0 outside)
* ``edges``      - analytic geometric edge annotation (boolean)
* ``edge_meta``  - geometric primitives (lines / circles) describing the edges
* ``defects``    - list of defect descriptors

Three material families are covered:

* ``brushed_metal`` - strongly directional brushed aluminium plate
* ``casting``        - randomly distributed casting pits (isotropic)
* ``rubber_seal``    - concentric ring texture of an elastomer seal
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import util

CANVAS = 256


@dataclass
class ComponentSample:
    component_id: str
    kind: str
    seed: int
    clean: np.ndarray
    damaged: np.ndarray
    mask: np.ndarray
    orientation: np.ndarray
    orient_conf: np.ndarray
    edges: np.ndarray
    edge_meta: list
    defects: list = field(default_factory=list)

    def as_payload(self) -> dict:
        return {
            "component_id": self.component_id,
            "kind": self.kind,
            "seed": self.seed,
            "shape": list(self.clean.shape),
            "defects": self.defects,
            "edge_meta": self.edge_meta,
        }


# ---------------------------------------------------------------------------
# Texture primitives
# ---------------------------------------------------------------------------

def _brushed_texture(seed: int, angle: float, shape=(CANVAS, CANVAS)):
    rng = util.rng_for(seed, 11)
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    # Coordinate along the brush normal - brushing lines are parallel to
    # ``angle``; brightness varies mainly in the normal direction.
    nx, ny = -np.sin(angle), np.cos(angle)
    normal_coord = xx * nx + yy * ny
    long_coord = xx * np.cos(angle) + yy * np.sin(angle)

    base = 150.0 * np.ones(shape)
    # Multi-frequency deterministic brushing striations.
    striations = (
        18.0 * np.sin(2 * np.pi * normal_coord / 7.5 + 0.7)
        + 9.0 * np.sin(2 * np.pi * normal_coord / 3.1 + 2.1)
        + 4.0 * np.sin(2 * np.pi * normal_coord / 1.9 + 1.3)
    )
    # Slow along-line illumination drift keeps lines from looking periodic.
    drift = 6.0 * np.sin(2 * np.pi * long_coord / 130.0)
    # Fine grain, lightly stretched along the brushing direction.
    grain = rng.normal(0.0, 5.0, shape)
    grain = util.gaussian_blur(grain, sigma=0.8)
    image = base + striations + drift + grain

    # A machined diagonal edge crossing the plate (geometric structure).
    line_value = (xx * np.cos(angle + np.pi / 2)
                  + yy * np.sin(angle + np.pi / 2))
    edge_line = np.abs(line_value - 62.0) <= 1.4
    image[edge_line] -= 55.0
    edge_meta = [{
        "type": "line",
        "angle": float(np.mod(angle + np.pi / 2, np.pi)),
        "rho": 62.0,
        "thickness": 2.8,
    }]
    return image, edge_line, edge_meta


def _casting_texture(seed: int, shape=(CANVAS, CANVAS)):
    rng = util.rng_for(seed, 23)
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    base = 118.0 + 7.0 * np.sin(2 * np.pi * (xx + yy) / 220.0)
    grain = rng.normal(0.0, 4.5, shape)
    image = base + util.gaussian_blur(grain, sigma=1.1)

    # Randomly distributed rounded casting pits with random depth/radius.
    pits = rng.uniform(0.0, 1.0, (140, 2))
    radii = rng.uniform(1.6, 4.2, 140)
    depths = rng.uniform(12.0, 34.0, 140)
    inside = (xx - 128.0) ** 2 + (yy - 128.0) ** 2 <= 118.0 ** 2
    edge_circle = np.abs(np.sqrt((xx - 128.0) ** 2 + (yy - 128.0) ** 2)
                         - 118.0) <= 1.6
    for (px, py), radius, depth in zip(pits, radii, depths):
        cx, cy = px * w, py * h
        d2 = (xx - cx) ** 2 + (yy - cy) ** 2
        pit = np.exp(-d2 / (radius * radius)) * depth
        image -= pit
    image[~inside] = 40.0
    edge_meta = [{
        "type": "circle",
        "center": [128.0, 128.0],
        "radius": 118.0,
        "thickness": 3.2,
    }]
    return image, inside, edge_circle, edge_meta


def _rubber_texture(seed: int, shape=(CANVAS, CANVAS)):
    rng = util.rng_for(seed, 37)
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    cx = cy = 128.0
    radius = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    angle = np.arctan2(yy - cy, xx - cx)

    base = 70.0 + 10.0 * np.sin(2 * np.pi * radius / 9.0)
    base += 4.0 * np.sin(2 * np.pi * radius / 3.4 + 0.6)
    base += 3.0 * np.sin(4.0 * angle + 1.0)
    grain = rng.normal(0.0, 3.2, shape)
    image = base + util.gaussian_blur(grain, sigma=0.7)

    annulus = (radius >= 52.0) & (radius <= 120.0)
    image[~annulus] = 32.0
    inner = np.abs(radius - 52.0) <= 1.6
    outer = np.abs(radius - 120.0) <= 1.6
    edges = inner | outer
    edge_meta = [
        {"type": "circle", "center": [cx, cy], "radius": 52.0,
         "thickness": 3.2},
        {"type": "circle", "center": [cx, cy], "radius": 120.0,
         "thickness": 3.2},
    ]
    # Ring texture lines are tangential to the circle.
    orientation = np.mod(angle + np.pi / 2, np.pi)
    return image, annulus, edges, edge_meta, orientation


# ---------------------------------------------------------------------------
# Defect masks
# ---------------------------------------------------------------------------

def _rect_mask(shape, cy, cx, rh, rw, angle=0.0):
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    dx, dy = xx - cx, yy - cy
    ca, sa = np.cos(angle), np.sin(angle)
    lx = ca * dx + sa * dy
    ly = -sa * dx + ca * dy
    return (np.abs(lx) <= rw) & (np.abs(ly) <= rh)


def _disk_mask(shape, cy, cx, radius):
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]]
    return (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2


def _line_mask(shape, cy, cx, length, thickness, angle):
    return _rect_mask(shape, cy, cx, thickness / 2.0, length / 2.0, angle)


def _apply_defects(component_id, clean, material_mask, rng):
    """Return (damaged_image, mask, defect_descriptors)."""
    h, w = clean.shape
    damaged = clean.copy()
    mask = np.zeros((h, w), dtype=bool)
    defects: list[dict] = []

    if component_id == "brushed_metal":
        # Missing block that breaks the machined edge (structural defect).
        missing = _rect_mask((h, w), 96, 128, 22, 30, angle=np.deg2rad(8))
        scratch = _line_mask((h, w), 178, 92, 74, 3,
                             angle=np.deg2rad(-28))
        overlap = _rect_mask((h, w), 205, 178, 12, 26)
        specs = [
            ("missing_block", missing, True),
            ("scratch", scratch, False),
            ("annotation_overlap", overlap, False),
        ]
    elif component_id == "casting":
        missing = _disk_mask((h, w), 118, 104, 24)
        oil = _disk_mask((h, w), 176, 180, 18)
        overlap = _rect_mask((h, w), 88, 186, 14, 20,
                             angle=np.deg2rad(12))
        specs = [
            ("missing_block", missing, True),
            ("oil_stain", oil, False),
            ("annotation_overlap", overlap, False),
        ]
    else:
        missing = _rect_mask((h, w), 128, 128, 20, 26,
                             angle=np.deg2rad(-15))
        oil = _disk_mask((h, w), 196, 110, 15)
        scratch = _line_mask((h, w), 92, 188, 56, 3,
                             angle=np.deg2rad(40))
        specs = [
            ("missing_block", missing, True),
            ("oil_stain", oil, False),
            ("scratch", scratch, False),
        ]

    for index, (kind, local_mask, structural) in enumerate(specs):
        local_mask &= material_mask
        if not local_mask.any():
            continue
        if kind == "oil_stain":
            shade = rng.uniform(28.0, 40.0)
            damaged[local_mask] = shade + rng.normal(
                0.0, 1.5, int(local_mask.sum()))
        elif kind == "annotation_overlap":
            damaged[local_mask] = 235.0
        else:
            damaged[local_mask] = rng.uniform(18.0, 30.0)
        mask |= local_mask
        ys, xs = np.where(local_mask)
        defects.append({
            "kind": kind,
            "structural": structural,
            "bbox": [int(xs.min()), int(ys.min()),
                     int(xs.max()), int(ys.max())],
            "pixels": int(local_mask.sum()),
            "order": index,
        })
    return damaged, mask, defects


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_component(component_id: str, seed: int = 20261129) -> ComponentSample:
    """Generate one deterministic component sample."""
    # Stable integer label: never use Python's salted built-in hash here.
    label = int.from_bytes(
        component_id.encode("utf-8").ljust(8, b"\0")[:8], "little")
    rng = util.rng_for(seed, label)
    shape = (CANVAS, CANVAS)

    if component_id == "brushed_metal":
        angle = np.deg2rad(32.0)
        clean, edges, edge_meta = _brushed_texture(seed, angle)
        material = np.ones(shape, dtype=bool)
        orientation = np.full(shape, angle, dtype=np.float64)
        orient_conf = np.ones(shape, dtype=np.float64)
    elif component_id == "casting":
        clean, material, edges, edge_meta = _casting_texture(seed)
        # Isotropic pitted texture: no preferred analytic line direction.
        orientation = np.zeros(shape, dtype=np.float64)
        orient_conf = np.where(material, 0.12, 0.0)
    elif component_id == "rubber_seal":
        clean, material, edges, edge_meta, orientation = _rubber_texture(seed)
        orient_conf = np.where(material, 1.0, 0.0)
    else:
        raise ValueError(f"unknown component_id: {component_id}")

    damaged, mask, defects = _apply_defects(component_id, clean, material, rng)
    return ComponentSample(
        component_id=component_id,
        kind=component_id,
        seed=seed,
        clean=clean,
        damaged=damaged,
        mask=mask,
        orientation=orientation,
        orient_conf=orient_conf,
        edges=edges,
        edge_meta=edge_meta,
        defects=defects,
    )


def generate_all(seed: int = 20261129) -> list[ComponentSample]:
    return [generate_component(cid, seed)
            for cid in ("brushed_metal", "casting", "rubber_seal")]
