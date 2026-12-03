"""Candidate stroke extraction, connected components and dot discrimination.

Pipeline stage 1 (business requirement 1):
  * Otsu / configured threshold on the unfolded raster;
  * 8-connected component labeling with union-find;
  * per-component area, bounding box, aspect ratio, PCA orientation and a
    chamfer-distance stroke-width estimate;
  * dense small-round components are grouped into halftone zones and excluded;
  * sub-area speckles are removed by the area threshold and counted.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageFilter


def otsu_threshold(gray):
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    total = float(gray.size)
    weight = np.cumsum(hist)
    mean_sum = np.cumsum(hist * np.arange(256))
    global_mean = mean_sum[-1] / max(total, 1.0)
    best_var = -1.0
    best_thr = 128
    for thr in range(256):
        w0 = weight[thr]
        if w0 <= 0 or w0 >= total:
            continue
        w1 = total - w0
        mu0 = mean_sum[thr] / w0
        mu1 = (mean_sum[-1] - mean_sum[thr]) / w1
        between = w0 * w1 * (mu0 - mu1) ** 2
        if between > best_var:
            best_var = between
            best_thr = thr
    return int(best_thr)


def circle_mask(shape, cx, cy, radius):
    mask = np.zeros(shape, dtype=bool)
    h, w = shape
    x0 = max(0, int(cx - radius - 1))
    x1 = min(w, int(cx + radius + 2))
    y0 = max(0, int(cy - radius - 1))
    y1 = min(h, int(cy + radius + 2))
    if x1 <= x0 or y1 <= y0:
        return mask
    yy, xx = np.mgrid[y0:y1, x0:x1]
    mask[y0:y1, x0:x1] = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2
    return mask


def build_exclude_mask(shape, mark_regions):
    """Mask registration mark neighborhoods so marks never become text."""
    mask = np.zeros(shape, dtype=bool)
    for mark in mark_regions or []:
        cx = float(mark["x"])
        cy = float(mark["y"])
        mark_radius = float(mark.get("radius", 12))
        search = float(mark.get("search", mark.get("roi", 0)) or 0)
        radius = mark_radius + 6.0 + 0.7 * search
        mask |= circle_mask(shape, cx, cy, radius)
    return mask


def label_components(mask):
    """Two-pass 8-connected labeling with union-find.

    Returns ``(labels int32, parent list)`` where labels are 1..N and background
    is 0.
    """
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    parent = [0]

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != x:
            nxt = parent[x]
            parent[x] = root
            x = nxt
        return root

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    next_label = 1
    for y in range(h):
        row = mask[y]
        above = labels[y - 1] if y > 0 else None
        cur = labels[y]
        for x in range(w):
            if not row[x]:
                continue
            neighbors = []
            if above is not None:
                if x > 0 and above[x - 1]:
                    neighbors.append(int(above[x - 1]))
                if above[x]:
                    neighbors.append(int(above[x]))
                if x + 1 < w and above[x + 1]:
                    neighbors.append(int(above[x + 1]))
            if x > 0 and cur[x - 1]:
                neighbors.append(int(cur[x - 1]))
            if not neighbors:
                cur[x] = next_label
                parent.append(next_label)
                next_label += 1
            else:
                root = find(neighbors[0])
                cur[x] = root
                for other in neighbors[1:]:
                    union(root, other)
                    cur[x] = find(cur[x])

    remap = {}
    out = np.zeros((h, w), dtype=np.int32)
    next_id = 1
    ys, xs = np.nonzero(labels)
    for y, x in zip(ys.tolist(), xs.tolist()):
        root = find(int(labels[y, x]))
        new_id = remap.get(root)
        if new_id is None:
            new_id = next_id
            remap[root] = new_id
            next_id += 1
        out[y, x] = new_id
    return out, next_id - 1


def chamfer_stroke_width(comp_mask):
    """Estimate stroke width as 2 * max chamfer distance inside a component."""
    if not comp_mask.any():
        return 0.0
    h, w = comp_mask.shape
    big = 1e4
    # Distance from each stroke pixel to the nearest background pixel.
    dist = np.where(comp_mask, big, 0.0).astype(np.float64)
    sqrt2 = np.sqrt(2.0)
    for y in range(h):
        row = dist[y]
        for x in range(w):
            if not comp_mask[y, x]:
                continue
            value = row[x]
            if y > 0:
                value = min(value, dist[y - 1, x] + 1.0)
                if x > 0:
                    value = min(value, dist[y - 1, x - 1] + sqrt2)
                if x + 1 < w:
                    value = min(value, dist[y - 1, x + 1] + sqrt2)
            if x > 0:
                value = min(value, row[x - 1] + 1.0)
            row[x] = value
    for y in range(h - 1, -1, -1):
        row = dist[y]
        for x in range(w - 1, -1, -1):
            if not comp_mask[y, x]:
                continue
            value = row[x]
            if y + 1 < h:
                value = min(value, dist[y + 1, x] + 1.0)
                if x > 0:
                    value = min(value, dist[y + 1, x - 1] + sqrt2)
                if x + 1 < w:
                    value = min(value, dist[y + 1, x + 1] + sqrt2)
            if x + 1 < w:
                value = min(value, row[x + 1] + 1.0)
            row[x] = value
    inside = dist[comp_mask]
    if inside.size == 0:
        return 0.0
    radius = float(np.percentile(inside, 92))
    return round(2.0 * radius, 3)


def pca_orientation(points):
    if len(points) < 2:
        return 0.0
    centered = points - points.mean(axis=0)
    cov = centered.T @ centered / max(1, len(points) - 1)
    eigenvalues, eigenvectors = np.linalg.eigh(cov)
    direction = eigenvectors[:, int(np.argmax(eigenvalues))]
    return float(np.degrees(np.arctan2(direction[1], direction[0])))


@dataclass
class Component:
    cid: int
    area: int
    bbox: list
    centroid: list
    width: float
    height: float
    aspect: float
    stroke_width: float
    orientation_deg: float
    mean_response: float
    classification: str = "text"
    reason: str = ""
    in_halftone_zone: bool = False

    def to_dict(self):
        return {
            "component_id": self.cid,
            "area": self.area,
            "bbox": [round(v, 3) for v in self.bbox],
            "centroid": [round(v, 3) for v in self.centroid],
            "width": round(self.width, 3),
            "height": round(self.height, 3),
            "aspect_ratio": round(self.aspect, 3),
            "stroke_width_px": self.stroke_width,
            "orientation_deg": round(self.orientation_deg, 3),
            "mean_stroke_response": round(self.mean_response, 3),
            "classification": self.classification,
            "classification_reason": self.reason,
            "in_halftone_zone": bool(self.in_halftone_zone),
        }


@dataclass
class ExtractionResult:
    threshold: int
    binary_mask: np.ndarray
    candidate_mask: np.ndarray
    text_label: np.ndarray
    components: list = field(default_factory=list)
    halftone_zones: list = field(default_factory=list)
    noise_removed_count: int = 0
    halftone_component_count: int = 0
    raw_component_count: int = 0
    excluded_mark_pixels: int = 0

    def by_id(self):
        return {comp.cid: comp for comp in self.components}


def _halftone_zone_mask(shape, small_comps, cfg):
    """Density grid of dot-like components; returns boolean zone mask + boxes."""
    h, w = shape
    bin_size = float(cfg.get("halftone_bin_size", 42))
    min_count = int(cfg.get("halftone_bin_min_count", 8))
    cols = int(np.ceil(w / bin_size))
    rows = int(np.ceil(h / bin_size))
    grid = np.zeros((rows, cols), dtype=np.int64)
    for comp in small_comps:
        bx = min(cols - 1, int(comp.centroid[0] / bin_size))
        by = min(rows - 1, int(comp.centroid[1] / bin_size))
        grid[by, bx] += 1
    hot = grid >= min_count
    zone_mask = np.zeros(shape, dtype=bool)
    zones = []
    for by, bx in zip(*np.nonzero(hot)):
        x0 = int(bx * bin_size)
        y0 = int(by * bin_size)
        x1 = min(w, int((bx + 1) * bin_size))
        y1 = min(h, int((by + 1) * bin_size))
        pad_bin = int(bin_size)
        zx0 = max(0, x0 - pad_bin)
        zy0 = max(0, y0 - pad_bin)
        zx1 = min(w, x1 + pad_bin)
        zy1 = min(h, y1 + pad_bin)
        zone_mask[zy0:zy1, zx0:zx1] = True
        zones.append([zx0, zy0, zx1, zy1])
    # Dilate zone by one bin so edge dots are covered.
    if zones:
        zone_img = Image.fromarray((zone_mask * 255).astype(np.uint8))
        zone_img = zone_img.filter(ImageFilter.MaxFilter(3))
        zone_mask = np.asarray(zone_img) > 0
    return zone_mask, zones


def extract_candidates(gray, cfg, exclude_mask=None):
    """Run stage 1 and return an :class:`ExtractionResult`."""
    gray = np.asarray(gray, dtype=np.uint8)
    h, w = gray.shape
    configured = cfg.get("binary_threshold")
    if configured is None:
        threshold = otsu_threshold(gray)
        floor = int(cfg.get("threshold_floor", 170))
        cap = int(cfg.get("threshold_max", 208))
        threshold = int(np.clip(max(threshold, floor), 0, cap))
    else:
        threshold = int(configured)

    binary = gray < threshold
    if exclude_mask is not None:
        excluded_pixels = int(np.count_nonzero(binary & exclude_mask))
        binary = binary & ~exclude_mask
    else:
        excluded_pixels = 0

    labels, count = label_components(binary)
    response = (255.0 - gray).astype(np.float64)
    min_area = int(cfg.get("min_noise_area", 12))
    dot_max_area = float(cfg.get("halftone_max_area", 150))
    aspect_lo, aspect_hi = cfg.get("halftone_dot_aspect", [0.55, 1.85])
    dot_max_sw = float(cfg.get("halftone_dot_max_stroke_width", 13.0))

    components = []
    for cid in range(1, count + 1):
        comp_mask = labels == cid
        ys, xs = np.nonzero(comp_mask)
        area = int(len(xs))
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        width = float(x1 - x0 + 1)
        height = float(y1 - y0 + 1)
        aspect = width / max(height, 1.0)
        centroid = [float(xs.mean()), float(ys.mean())]
        orientation = pca_orientation(np.column_stack([xs, ys]))
        mean_resp = float(response[comp_mask].mean())
        crop = comp_mask[y0 : y1 + 1, x0 : x1 + 1]
        stroke_width = chamfer_stroke_width(crop)
        components.append(Component(
            cid=cid, area=area, bbox=[x0, y0, x1, y1], centroid=centroid,
            width=width, height=height, aspect=aspect,
            stroke_width=stroke_width, orientation_deg=orientation,
            mean_response=mean_resp))

    dot_like = []
    for comp in components:
        is_round = aspect_lo <= comp.aspect <= aspect_hi
        is_small = comp.area <= dot_max_area
        is_thin = comp.stroke_width <= dot_max_sw
        if is_round and is_small and is_thin and comp.area >= min_area:
            dot_like.append(comp)

    zone_mask, zones = _halftone_zone_mask((h, w), dot_like, cfg)

    noise_count = 0
    halftone_count = 0
    candidate_mask = np.zeros((h, w), dtype=bool)
    text_label = np.zeros((h, w), dtype=np.int32)
    for comp in components:
        cx, cy = comp.centroid
        in_zone = bool(zone_mask[int(np.clip(cy, 0, h - 1)),
                                  int(np.clip(cx, 0, w - 1))])
        comp.in_halftone_zone = in_zone
        if comp.area < min_area:
            comp.classification = "noise"
            comp.reason = f"area {comp.area} < min_noise_area {min_area}"
            noise_count += 1
            continue
        aspect_lo_cfg, aspect_hi_cfg = cfg.get(
            "halftone_dot_aspect", [0.55, 1.85])
        round_like = (aspect_lo_cfg <= comp.aspect <= aspect_hi_cfg
                      and comp.area <= dot_max_area
                      and comp.stroke_width <= dot_max_sw)
        # Halftone exclusion requires dense-field context; an isolated small
        # round component may be a break fragment or a glyph dot and must stay
        # a text candidate (sub-area speckles are already removed by the area
        # threshold above and counted as noise).
        if round_like and in_zone:
            comp.classification = "halftone"
            comp.reason = "dot-like component in dense halftone zone"
            halftone_count += 1
            continue
        comp.classification = "text"
        comp.reason = "stroke response and component shape consistent with text"
        candidate_mask |= labels == comp.cid
        text_label[labels == comp.cid] = comp.cid

    return ExtractionResult(
        threshold=threshold,
        binary_mask=binary,
        candidate_mask=candidate_mask,
        text_label=text_label,
        components=components,
        halftone_zones=zones,
        noise_removed_count=noise_count,
        halftone_component_count=halftone_count,
        raw_component_count=count,
        excluded_mark_pixels=excluded_pixels,
    )


def save_binary_mask(path, mask):
    Image.fromarray((mask.astype(np.uint8) * 255), mode="L").save(path)
    return path
