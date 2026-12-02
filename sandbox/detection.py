"""拼接缝附近的伪连接与断裂候选识别。

判定证据：
- 伪连接：道路与水系（不相容类别）在缝附近直接相邻，且道路像素高程接近水系，
  说明该“连接”由畸变/拉伸伪造成，不应作为可保留的连通关系；
- 断裂：同类水系分量在水平缝两侧仅相隔极小间隙，间隙两侧高程差很小（连续），
  说明本应连通却被截断。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .constants import (ELEV_CONT_TOL, FRACTURE_GAP, HIT_RADIUS,
                        INCOMPATIBLE_PAIRS, ROAD, SEAM_BAND, WATER)
from .graph import label_components


@dataclass
class Candidate:
    candidate_id: str
    kind: str
    seam_index: int
    bbox: tuple[int, int, int, int]
    center: tuple[int, int]
    class_id: int
    evidence: dict = field(default_factory=dict)
    matched_defect: str | None = None

    def to_dict(self) -> dict:
        return {
            "candidate_id": self.candidate_id,
            "kind": self.kind,
            "seam_index": self.seam_index,
            "bbox": list(self.bbox),
            "center": list(self.center),
            "matched_defect": self.matched_defect,
            "evidence": self.evidence,
        }


def _bbox_of(coords):
    rows = [p[0] for p in coords]
    cols = [p[1] for p in coords]
    return (min(rows), min(cols), max(rows) + 1, max(cols) + 1)


def _center(bbox):
    return ((bbox[0] + bbox[2]) // 2, (bbox[1] + bbox[3]) // 2)


def _detect_pseudo(cat, elev, labels, vertical_seams):
    """垂直缝附近道路-水系不相容相邻 -> 伪连接候选。"""
    candidates = []
    for seam_index, position in vertical_seams:
        lo = max(0, position - SEAM_BAND)
        hi = min(cat.shape[1], position + SEAM_BAND)
        coords = []
        road_levels, water_levels = [], []
        comp_pair = set()
        h = cat.shape[0]
        for r in range(h):
            for c in range(lo, hi):
                if cat[r, c] != ROAD:
                    continue
                for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                    rr, cc = r + dr, c + dc
                    if not (0 <= rr < h and 0 <= cc < cat.shape[1]):
                        continue
                    pair = tuple(sorted((int(cat[r, c]), int(cat[rr, cc]))))
                    if pair in INCOMPATIBLE_PAIRS:
                        coords.append((r, c))
                        road_levels.append(float(elev[r, c]))
                        water_levels.append(float(elev[rr, cc]))
                        comp_pair.add((int(labels[r, c]), int(labels[rr, cc])))
                        break
        if not coords:
            continue
        bbox = _bbox_of(coords)
        elev_diff = float(
            np.mean(np.abs(np.array(road_levels) - np.array(water_levels)))
        )
        candidates.append(Candidate(
            candidate_id="", kind="pseudo", seam_index=seam_index,
            bbox=bbox, center=_center(bbox), class_id=ROAD,
            evidence={
                "rule": "road_water_incompatible_adjacency",
                "compatible": False,
                "mean_elev_diff": round(elev_diff, 3),
                "mean_road_elev": round(float(np.mean(road_levels)), 3),
                "mean_water_elev": round(float(np.mean(water_levels)), 3),
                "component_pairs": [list(p) for p in sorted(comp_pair)],
                "pixel_count": len(coords),
            },
        ))
    return candidates


def _detect_fracture(cat, elev, labels, horizontal_seams):
    """水平缝两侧水系被截断（分量不同、小间隙、高程连续）-> 断裂候选。

    畸变会带来横向错位，因此按缝上、下的水系分量分组，
    以列向最近的异分量配对，并以配对像素的行间隙与高程差作为证据。
    """
    candidates = []
    h, w = cat.shape
    for seam_index, position in horizontal_seams:
        upper_cells, lower_cells = [], []
        for c in range(w):
            for r in range(max(0, position - SEAM_BAND), position):
                if cat[r, c] == WATER:
                    upper_cells.append((r, c, int(labels[r, c])))
                    break
            for r in range(position, min(h, position + SEAM_BAND)):
                if cat[r, c] == WATER:
                    lower_cells.append((r, c, int(labels[r, c])))
                    break
        if not upper_cells or not lower_cells:
            continue

        upper_groups: dict[int, list] = {}
        lower_groups: dict[int, list] = {}
        for r, c, comp in upper_cells:
            upper_groups.setdefault(comp, []).append((r, c))
        for r, c, comp in lower_cells:
            lower_groups.setdefault(comp, []).append((r, c))

        # 仅保留跨缝异分量配对（同分量说明本就连通，不是断裂）。
        pair_cells, elev_diffs, comp_pair, max_gap = [], [], set(), 0
        for up_comp, up_list in upper_groups.items():
            if up_comp in lower_groups:
                continue
            up_mean_col = float(np.mean([c for _, c in up_list]))
            target_comp = min(
                (lb for lb in lower_groups if lb != up_comp),
                key=lambda lb: abs(
                    np.mean([c for _, c in lower_groups[lb]]) - up_mean_col
                ),
            )
            up_cell = min(up_list, key=lambda p: abs(p[1] - up_mean_col))
            low_cell = min(
                lower_groups[target_comp],
                key=lambda p: abs(p[1] - up_cell[1]),
            )
            row_gap = low_cell[0] - up_cell[0]
            col_gap = abs(low_cell[1] - up_cell[1])
            diff = abs(float(elev[up_cell]) - float(elev[low_cell]))
            if row_gap > FRACTURE_GAP or col_gap > FRACTURE_GAP \
                    or diff > ELEV_CONT_TOL:
                continue
            pair_cells.extend([up_cell, low_cell])
            elev_diffs.append(diff)
            max_gap = max(max_gap, row_gap, col_gap)
            comp_pair.add((up_comp, target_comp))
        if not pair_cells:
            continue

        rows = [p[0] for p in pair_cells]
        cols = [p[1] for p in pair_cells]
        bbox = (min(rows), min(cols), max(rows) + 1, max(cols) + 1)
        candidates.append(Candidate(
            candidate_id="", kind="fracture", seam_index=seam_index,
            bbox=bbox, center=_center(bbox), class_id=WATER,
            evidence={
                "rule": "same_class_water_gap_with_continuous_elevation",
                "compatible": True,
                "max_elev_diff": round(float(max(elev_diffs)), 3),
                "mean_elev_diff": round(float(np.mean(elev_diffs)), 3),
                "max_gap_px": int(max_gap),
                "component_pairs": [list(p) for p in sorted(comp_pair)],
                "pair_count": len(pair_cells) // 2,
            },
        ))
    return candidates


def detect_candidates(cat, elev, seams):
    """输出确定性排序的缺陷候选清单。"""
    labels, _ = label_components(cat)
    # 同一几何位置的缝会跨越两个分块，按位置归并并保留全部缝编号。
    v_group: dict[int, list[int]] = {}
    h_group: dict[int, list[int]] = {}
    for seam in seams:
        if seam.orientation == "vertical":
            v_group.setdefault(seam.position, []).append(seam.seam_index)
        else:
            h_group.setdefault(seam.position, []).append(seam.seam_index)
    vertical = [(min(ids), pos) for pos, ids in sorted(v_group.items())]
    horizontal = [(min(ids), pos) for pos, ids in sorted(h_group.items())]

    candidates = _detect_pseudo(cat, elev, labels, vertical)
    candidates += _detect_fracture(cat, elev, labels, horizontal)
    candidates.sort(key=lambda cand: (cand.kind, cand.seam_index, cand.bbox))
    for i, cand in enumerate(candidates, start=1):
        cand.candidate_id = f"C-{cand.kind.upper()}-{i:02d}"
    return candidates


def match_ground_truth(candidates, defects):
    """把候选与人工注入缺陷按中心距离匹配，并计算命中率与误报数。"""
    matched = set()
    for cand in candidates:
        best_id, best_dist = None, float("inf")
        for defect in defects:
            dist = abs(cand.center[0] - defect.center[0]) + \
                abs(cand.center[1] - defect.center[1])
            if dist < best_dist:
                best_id, best_dist = defect.defect_id, dist
        if best_id is not None and best_dist <= HIT_RADIUS:
            cand.matched_defect = best_id
            matched.add(best_id)

    hits = {defect.defect_id: (defect.defect_id in matched) for defect in defects}
    false_alarms = [c.candidate_id for c in candidates if c.matched_defect is None]
    hit_rate = sum(hits.values()) / len(defects) if defects else 1.0
    return {
        "hit_radius_px": HIT_RADIUS,
        "defect_hits": hits,
        "hit_rate": round(hit_rate, 4),
        "false_alarm_candidates": false_alarms,
        "all_injected_hit": all(hits.values()) and not false_alarms,
    }
