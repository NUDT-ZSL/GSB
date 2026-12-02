"""Partition-mask refinement, connected components and seam conflict resolution."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import CLASS_IDS, CLASS_NAMES
from .validation import column_to_mileage


class _UnionFind:
    def __init__(self) -> None:
        self.parent: list[int] = []

    def add(self) -> int:
        idx = len(self.parent)
        self.parent.append(idx)
        return idx

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def label_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Row-run connected components without SciPy."""
    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    uf = _UnionFind()
    previous_runs: list[tuple[int, int, int]] = []
    for y in range(height):
        row = mask[y]
        if not np.any(row):
            previous_runs = []
            continue
        changes = np.diff(row.astype(np.int8))
        starts = list(np.flatnonzero(changes == 1) + 1)
        ends = list(np.flatnonzero(changes == -1) + 1)
        if row[0]:
            starts.insert(0, 0)
        if row[-1]:
            ends.append(width)
        runs: list[tuple[int, int, int]] = []
        for s, e in zip(starts, ends):
            label = uf.add()
            for ps, pe, plabel in previous_runs:
                if ps < e and pe > s:
                    uf.union(label, plabel)
            labels[y, s:e] = label + 1
            runs.append((s, e, label))
        previous_runs = runs
    roots: dict[int, int] = {}
    out = np.zeros_like(labels)
    for y in range(height):
        row = labels[y]
        if not np.any(row):
            continue
        for label in np.unique(row):
            if label == 0:
                continue
            root = uf.find(label - 1)
            if root not in roots:
                roots[root] = len(roots) + 1
            out[y, row == label] = roots[root]
    return out, len(roots)


def boundary_mask(labels: np.ndarray) -> np.ndarray:
    a = np.asarray(labels)
    b = np.zeros_like(a, dtype=bool)
    b[:, :-1] |= a[:, :-1] != a[:, 1:]
    b[:, 1:] |= a[:, :-1] != a[:, 1:]
    b[:-1, :] |= a[:-1, :] != a[1:, :]
    b[1:, :] |= a[:-1, :] != a[1:, :]
    return b


def _component_bbox(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _neighbor_classes(labels: np.ndarray, comp_mask: np.ndarray, self_class: int) -> dict[int, int]:
    counts: dict[int, int] = {}
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        shifted = np.roll(labels, (dy, dx), axis=(0, 1))
        edge = comp_mask
        vals = shifted[edge]
        for v in np.unique(vals):
            if int(v) != 0 and int(v) != self_class:
                counts[int(v)] = counts.get(int(v), 0) + int(np.count_nonzero(vals == v))
    return counts


def merge_small_components(labels: np.ndarray, min_area: int) -> np.ndarray:
    """Merge sub-threshold components into the dominant adjacent class."""
    out = np.asarray(labels, dtype=np.uint8).copy()
    for _ in range(2):
        changed = False
        for cls_id in range(1, len(CLASS_IDS)):
            mask = out == cls_id
            comps, n = label_components(mask)
            for comp_id in range(1, n + 1):
                comp_mask = comps == comp_id
                area = int(np.count_nonzero(comp_mask))
                if area >= min_area:
                    continue
                neighbor = _neighbor_classes(out, comp_mask, cls_id)
                if not neighbor:
                    out[comp_mask] = 0
                else:
                    target = max(neighbor.items(), key=lambda kv: (kv[1], -kv[0]))[0]
                    out[comp_mask] = target
                changed = True
        if not changed:
            break
    return out


def seam_band_label(measurement: dict[str, Any], local_dominant: str,
                    cfg: dict[str, Any]) -> tuple[str, float, str]:
    """Choose exactly one class for a seam segment band.

    Seam metrology is authoritative when it has a confident physical signature;
    otherwise the dominant local window class is used.  Ties fall back to the
    configured priority order, so adjacent windows cannot leave contradictory
    labels on the same seam segment.
    """
    s = cfg["seams"]
    c = cfg["classification"]
    priority = list(c["seam_conflict_priority"])

    offset = abs(float(measurement["displacement_px"]))
    offset_conf = float(measurement["displacement_confidence"])
    brightness = abs(float(measurement["brightness_delta_luma"]))
    brightness_conf = float(measurement["brightness_confidence"])
    hf = float(measurement["hf_balance_ratio"])

    candidates: dict[str, float] = {}
    if offset >= float(s["min_offset_px"]) and offset_conf >= float(s["min_offset_confidence"]):
        candidates["misalignment"] = float(np.clip(offset / 2.0, 0.0, 1.0)) * offset_conf
    if brightness >= float(c["brightness_min_luma"]) and brightness_conf >= float(s["brightness_confidence_floor"]):
        candidates["brightness"] = float(np.clip(brightness / float(c["brightness_full_scale"]), 0.0, 1.0)) * brightness_conf
    if hf <= float(c["blur_max_hf_ratio"]):
        candidates["blur"] = float(np.clip(
            (float(c["blur_max_hf_ratio"]) - hf) / 0.45, 0.0, 1.0
        ))

    if not candidates:
        if local_dominant in CLASS_IDS and local_dominant != "clear":
            return local_dominant, 0.0, "local_window_majority"
        return "clear", 0.0, "no_physical_or_window_defect"

    best_score = max(candidates.values())
    near = [cls for cls, score in candidates.items() if score >= best_score - 1e-9]
    for cls in priority:
        if cls in near:
            return cls, best_score, "seam_metrology_priority"
    return near[0], best_score, "seam_metrology_priority"


def apply_seam_consistency(labels: np.ndarray, seams: list[dict[str, Any]],
                           measurements: list[dict[str, Any]],
                           cfg: dict[str, Any]) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Snap a thin band around every seam segment to one class."""
    out = np.asarray(labels, dtype=np.uint8).copy()
    half = int(cfg["classification"]["seam_band_half_width"])
    by_segment = {m["segment_id"]: m for m in measurements}
    seam_decisions: list[dict[str, Any]] = []
    height, width = out.shape
    for seam in seams:
        seg_id = str(seam["segment_id"])
        measurement = by_segment.get(seg_id)
        if measurement is None:
            continue
        x = int(seam["x_column"])
        x0, x1 = max(0, x - half), min(width, x + half)
        y0, y1 = int(seam["y_start"]), int(seam["y_end"])
        band = out[y0:y1, x0:x1]
        counts = np.bincount(band.ravel(), minlength=len(CLASS_IDS))
        non_clear = [(CLASS_NAMES[i], int(counts[i])) for i in range(1, len(CLASS_IDS))]
        local_dominant = "clear"
        if non_clear:
            local_dominant = max(non_clear, key=lambda kv: (kv[1], -CLASS_IDS[kv[0]]))[0]
            if counts[CLASS_IDS[local_dominant]] < 0.08 * band.size:
                local_dominant = "clear"
        seam_class, confidence, reason = seam_band_label(measurement, local_dominant, cfg)
        if seam_class == "clear":
            # If the local windows disagree but there is no physical seam
            # signature, settle the band on the local majority to avoid a
            # contradictory label sitting astride the seam.
            if local_dominant != "clear":
                seam_class = local_dominant
                confidence = 0.0
                reason = "local_window_majority"
            else:
                continue
        out[y0:y1, x0:x1] = CLASS_IDS[seam_class]
        seam_decisions.append({
            "seam_id": seam["seam_id"],
            "segment_id": seg_id,
            "x_column": x,
            "y_start": y0,
            "y_end": y1,
            "class": seam_class,
            "confidence": float(confidence),
            "resolution": reason,
        })
    return out, seam_decisions


def build_partition_components(labels: np.ndarray, dataset: Any
                              ) -> list[dict[str, Any]]:
    """Describe connected non-clear partition regions with mileage bounds."""
    components: list[dict[str, Any]] = []
    height, width = labels.shape
    for cls_id in range(1, len(CLASS_IDS)):
        mask = labels == cls_id
        comps, n = label_components(mask)
        for comp_id in range(1, n + 1):
            cm = comps == comp_id
            area = int(np.count_nonzero(cm))
            x0, y0, x1, y1 = _component_bbox(cm)
            mileage0 = round(float(column_to_mileage(dataset, x0)), 3)
            mileage1 = round(float(column_to_mileage(dataset, max(x0, x1 - 1))), 3)
            ys, xs = np.nonzero(cm)
            components.append({
                "component_id": f"{CLASS_NAMES[cls_id]}-{len(components) + 1:03d}",
                "class": CLASS_NAMES[cls_id],
                "class_id": cls_id,
                "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                "width_px": x1 - x0,
                "height_px": y1 - y0,
                "area_px": area,
                "centroid_x": float(np.mean(xs)),
                "centroid_y": float(np.mean(ys)),
                "mileage_start_m": mileage0,
                "mileage_end_m": mileage1,
            })
    components.sort(key=lambda c: (c["x0"], c["y0"], c["class_id"]))
    return components
