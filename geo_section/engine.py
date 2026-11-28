"""Standard-library geological section engine.

The engine intentionally keeps every decision explicit in the report: input
repairs, candidate rejections, wedge retention, interface offsets and the
incremental/full comparison are all serializable.
"""

from __future__ import annotations

import copy
import math
from collections import defaultdict, deque
from typing import Any, Iterable, Sequence

from .geometry import is_self_intersecting, polygon_area

SEVERITY_RECOVERY = {
    "E1001_DEPTH_INVERTED": "隔离该钻孔：标记 quarantined 并跳过其全部层位，修正层顶/层底顺序后可恢复。",
    "E1002_LITHO_UNREGISTERED": "将未知岩性登记进岩性表与连通表，或由玩家重新解释为已登记岩性后重算。",
    "E1003_DUPLICATE_COORDS": "保留先出现的钻孔，重复坐标钻孔整体隔离，移动坐标后可恢复。",
    "E1004_INVALID_INPUT": "隔离数据结构损坏的钻孔；修正坐标、层深或层记录后重算。",
    "W2001_ZERO_THICKNESS": "自动剔除零厚度层并记录原始层编号，无需玩家干预。",
    "I2002_LAYER_MERGED": "自动合并同岩性相邻层，保留被合并的原始层编号链。",
    "W2003_ISOLATED_HOLE": "孤立单孔仅输出地层柱，不参与匹配；布置邻近钻孔或调小邻接半径后可参与。",
    "W3001_MATCH_REJECTED": "被拒候选保留原因（重叠不足/岩性不连通/唯一裁决让位），玩家可调整阈值或解释。",
    "W3002_LAYER_UNMATCHED": "该层在邻孔无匹配，按尖灭处理并生成楔形判定。",
    "W4001_BREAK_LITHO": "相邻未匹配层在共同深度范围内岩性不连通，标记岩性断裂并保留两侧层位。",
    "W4002_BREAK_DEPTH": "相邻界面深度差超过容差，标记错位断裂点，错位量取两孔界面深度差绝对值。",
    "W4003_BREAK_PINCHOUT": "层位在邻孔尖灭，连通性在此终止，属于透镜体/尖灭的正常断裂。",
    "W4004_POLYGON_DEGENERATE": "多边形面积为零或边界退化，已记录且不参与视觉填充；调整孔位或层深后重算。",
}

SEVERITY_BY_CODE = {
    "E1001_DEPTH_INVERTED": "ERROR",
    "E1002_LITHO_UNREGISTERED": "WARN",
    "E1003_DUPLICATE_COORDS": "ERROR",
    "E1004_INVALID_INPUT": "ERROR",
    "W2001_ZERO_THICKNESS": "WARN",
    "I2002_LAYER_MERGED": "INFO",
    "W2003_ISOLATED_HOLE": "WARN",
    "W3001_MATCH_REJECTED": "WARN",
    "W3002_LAYER_UNMATCHED": "WARN",
    "W4001_BREAK_LITHO": "WARN",
    "W4002_BREAK_DEPTH": "WARN",
    "W4003_BREAK_PINCHOUT": "WARN",
    "W4004_POLYGON_DEGENERATE": "WARN",
}


def _round(value: float | None, places: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value), places)


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _issue(
    code: str,
    message: str,
    *,
    hole_id: str | None = None,
    layer_id: str | None = None,
    pair: Sequence[str] | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "code": code,
        "severity": SEVERITY_BY_CODE[code],
        "message": message,
        "recovery": SEVERITY_RECOVERY[code],
    }
    if hole_id is not None:
        result["hole_id"] = hole_id
    if layer_id is not None:
        result["layer_id"] = layer_id
    if pair is not None:
        result["pair"] = list(pair)
    if data is not None:
        result["data"] = data
    return result


def _default_parameters() -> dict[str, float]:
    return {
        "overlap_threshold": 0.25,
        "depth_tolerance": 2.0,
        "adjacency_radius": 180.0,
        "wedge_area_eps": 1e-6,
        "score_litho_weight": 0.55,
        "score_overlap_weight": 0.45,
    }


class GeologicalEngine:
    """Run normalization, matching, stitching, connectivity and diagnostics."""

    def __init__(self, dataset: dict[str, Any]):
        self.dataset = copy.deepcopy(dataset)
        self.parameters = _default_parameters()
        self.parameters.update(copy.deepcopy(dataset.get("parameters", {})))
        self.lithologies = {
            item["code"]: copy.deepcopy(item)
            for item in dataset.get("lithologies", [])
            if isinstance(item, dict) and isinstance(item.get("code"), str)
        }
        self.connect_rules: dict[frozenset[str], bool] = {}
        for rule in dataset.get("connect_rules", []):
            try:
                left = str(rule["litho_a"])
                right = str(rule["litho_b"])
                self.connect_rules[frozenset((left, right))] = bool(rule.get("compatible", False))
            except (KeyError, TypeError):
                continue
        self.columns: list[dict[str, Any]] = []
        self.columns_by_id: dict[str, dict[str, Any]] = {}
        self.pairs: list[tuple[str, str]] = []
        self.pair_analyses: dict[tuple[str, str], dict[str, Any]] = {}
        self.standardization_issues: list[dict[str, Any]] = []
        self.adjacency_issues: list[dict[str, Any]] = []
        self.report: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Input normalization
    # ------------------------------------------------------------------

    def _litho_similarity(self, left: str, right: str) -> float:
        if left == right:
            return 1.0
        return 0.6 if self.connect_rules.get(frozenset((left, right)), False) else 0.0

    def _coordinate_key(self, hole: dict[str, Any]) -> tuple[float, float]:
        return (round(float(hole["x"]), 10), round(float(hole["y"]), 10))

    def standardize(self) -> list[dict[str, Any]]:
        """Normalize every borehole and quarantine only unsafe columns."""

        issues: list[dict[str, Any]] = []
        columns: list[dict[str, Any]] = []
        first_at_coord: dict[tuple[float, float], str] = {}
        duplicate_of: dict[str, str] = {}

        for hole in self.dataset.get("boreholes", []):
            hole_id = str(hole.get("hole_id", "<missing>"))
            try:
                x = float(hole["x"])
                y = float(hole["y"])
            except (KeyError, TypeError, ValueError):
                columns.append(
                    {
                        "hole_id": hole_id,
                        "x": 0.0,
                        "y": 0.0,
                        "quarantined": True,
                        "isolated": False,
                        "quarantine_reason": "E1004_INVALID_INPUT",
                        "layers": [],
                    }
                )
                issues.append(
                    _issue(
                        "E1004_INVALID_INPUT",
                        f"钻孔 {hole_id} 缺少合法平面坐标，整孔隔离。",
                        hole_id=hole_id,
                    )
                )
                continue
            key = (round(x, 10), round(y, 10))
            if key in first_at_coord:
                duplicate_of[hole_id] = first_at_coord[key]
            else:
                first_at_coord[key] = hole_id

        for hole in self.dataset.get("boreholes", []):
            hole_id = str(hole.get("hole_id", "<missing>"))
            if hole_id in duplicate_of:
                other = duplicate_of[hole_id]
                x = float(hole["x"])
                y = float(hole["y"])
                columns.append(
                    {
                        "hole_id": hole_id,
                        "x": x,
                        "y": y,
                        "quarantined": True,
                        "isolated": False,
                        "quarantine_reason": "E1003_DUPLICATE_COORDS",
                        "layers": [],
                    }
                )
                issues.append(
                    _issue(
                        "E1003_DUPLICATE_COORDS",
                        f"钻孔 {hole_id} 与 {other} 坐标重合 ({x}, {y})，整孔隔离。",
                        hole_id=hole_id,
                        data={"conflicts_with": other, "x": x, "y": y},
                    )
                )
                continue

            try:
                x = float(hole["x"])
                y = float(hole["y"])
            except (KeyError, TypeError, ValueError):
                # Already reported by the coordinate pass.
                continue
            raw_layers = hole.get("raw_layers", [])
            if not isinstance(raw_layers, list):
                columns.append(
                    {
                        "hole_id": hole_id,
                        "x": x,
                        "y": y,
                        "quarantined": True,
                        "isolated": False,
                        "quarantine_reason": "E1004_INVALID_INPUT",
                        "layers": [],
                    }
                )
                issues.append(
                    _issue(
                        "E1004_INVALID_INPUT",
                        f"钻孔 {hole_id} 的 raw_layers 不是数组，整孔隔离。",
                        hole_id=hole_id,
                    )
                )
                continue

            inverted: list[int] = []
            prepared: list[dict[str, Any]] = []
            for raw in raw_layers:
                try:
                    raw_index = int(raw["raw_index"])
                    litho = str(raw["litho"])
                    top = float(raw["top"])
                    bottom = float(raw["bottom"])
                except (KeyError, TypeError, ValueError):
                    issues.append(
                        _issue(
                            "E1004_INVALID_INPUT",
                            f"钻孔 {hole_id} 存在无法解析的分层记录，已剔除该记录。",
                            hole_id=hole_id,
                        )
                    )
                    continue
                if not all(math.isfinite(value) for value in (top, bottom)):
                    issues.append(
                        _issue(
                            "E1004_INVALID_INPUT",
                            f"钻孔 {hole_id} 原始层 {raw_index} 深度不是有限数值，已剔除。",
                            hole_id=hole_id,
                            layer_id=f"{hole_id}-raw{raw_index}",
                            data={"raw_index": raw_index},
                        )
                    )
                    continue
                if bottom < top - 1e-12:
                    inverted.append(raw_index)
                    continue
                if abs(bottom - top) <= 1e-12:
                    issues.append(
                        _issue(
                            "W2001_ZERO_THICKNESS",
                            f"钻孔 {hole_id} 原始层 {raw_index} 厚度为零，已剔除。",
                            hole_id=hole_id,
                            layer_id=f"{hole_id}-raw{raw_index}",
                            data={"raw_index": raw_index, "depth": round(top, 6)},
                        )
                    )
                    continue
                if litho not in self.lithologies:
                    issues.append(
                        _issue(
                            "E1002_LITHO_UNREGISTERED",
                            f"钻孔 {hole_id} 原始层 {raw_index} 岩性 {litho} 未登记，剔除该层。",
                            hole_id=hole_id,
                            layer_id=f"{hole_id}-raw{raw_index}",
                            data={"raw_index": raw_index, "litho": litho},
                        )
                    )
                    continue
                prepared.append(
                    {
                        "raw_index": raw_index,
                        "litho": litho,
                        "top": top,
                        "bottom": bottom,
                    }
                )

            if inverted:
                columns.append(
                    {
                        "hole_id": hole_id,
                        "x": x,
                        "y": y,
                        "quarantined": True,
                        "isolated": False,
                        "quarantine_reason": "E1001_DEPTH_INVERTED",
                        "layers": [],
                    }
                )
                indices = sorted(inverted)
                issues.append(
                    _issue(
                        "E1001_DEPTH_INVERTED",
                        f"钻孔 {hole_id} 原始层 {indices} 出现层底深度小于层顶，整孔隔离。",
                        hole_id=hole_id,
                        data={"raw_indices": indices},
                    )
                )
                continue

            prepared.sort(key=lambda item: (item["top"], item["raw_index"]))
            merged: list[dict[str, Any]] = []
            merge_events: list[tuple[str, int, str]] = []
            for raw in prepared:
                if merged and merged[-1]["litho"] == raw["litho"]:
                    previous = merged[-1]
                    previous["bottom"] = max(previous["bottom"], raw["bottom"])
                    previous["source_raw_indices"].append(raw["raw_index"])
                    previous["corrections"].append(f"同岩性相邻合并：并入原始层 {raw['raw_index']}")
                    merge_events.append((previous["litho"], raw["raw_index"], ""))
                else:
                    merged.append(
                        {
                            "litho": raw["litho"],
                            "top": raw["top"],
                            "bottom": raw["bottom"],
                            "source_raw_indices": [raw["raw_index"]],
                            "corrections": [],
                        }
                    )

            layers = []
            for index, layer in enumerate(merged, start=1):
                layer_id = f"{hole_id}-{index:02d}"
                layers.append(
                    {
                        "layer_id": layer_id,
                        "litho": layer["litho"],
                        "top": _round(layer["top"], 6),
                        "bottom": _round(layer["bottom"], 6),
                        "thickness": _round(layer["bottom"] - layer["top"], 6),
                        "source_raw_indices": list(layer["source_raw_indices"]),
                        "corrections": list(layer["corrections"]),
                    }
                )

            for _litho, raw_index, _placeholder in merge_events:
                issues.append(
                    _issue(
                        "I2002_LAYER_MERGED",
                        f"钻孔 {hole_id} 原始层 {raw_index} 与前层同岩性，已合并。",
                        hole_id=hole_id,
                        data={"raw_index": raw_index, "into_layer": ""},
                    )
                )

            columns.append(
                {
                    "hole_id": hole_id,
                    "x": x,
                    "y": y,
                    "quarantined": False,
                    "isolated": False,
                    "quarantine_reason": "",
                    "layers": layers,
                }
            )

        self.columns = columns
        self.columns_by_id = {column["hole_id"]: column for column in columns}
        self.standardization_issues = issues
        return columns

    def _hole_order(self, column: dict[str, Any]) -> tuple[float, float, str]:
        return (float(column["x"]), float(column["y"]), str(column["hole_id"]))

    def compute_adjacency(self) -> list[tuple[str, str]]:
        active = [
            column
            for column in self.columns
            if not column["quarantined"]
        ]
        for column in active:
            column["isolated"] = True
        neighbor_count: dict[str, int] = defaultdict(int)
        pairs: list[tuple[str, str]] = []
        radius = float(self.parameters["adjacency_radius"])
        ordered = sorted(active, key=self._hole_order)
        for i, left in enumerate(ordered):
            for right in ordered[i + 1 :]:
                distance = math.hypot(float(left["x"]) - float(right["x"]), float(left["y"]) - float(right["y"]))
                if distance <= radius + 1e-9:
                    pairs.append((left["hole_id"], right["hole_id"]))
                    neighbor_count[left["hole_id"]] += 1
                    neighbor_count[right["hole_id"]] += 1
        pairs.sort(key=lambda pair: (self._hole_order(self.columns_by_id[pair[0]]), self._hole_order(self.columns_by_id[pair[1]])))
        adjacency_issues: list[dict[str, Any]] = []
        for column in active:
            if neighbor_count[column["hole_id"]] == 0:
                column["isolated"] = True
                adjacency_issues.append(
                    _issue(
                        "W2003_ISOLATED_HOLE",
                        f"钻孔 {column['hole_id']} 在邻接半径 {radius:.1f} 内无邻居，仅输出地层柱。",
                        hole_id=column["hole_id"],
                    )
                )
            else:
                column["isolated"] = False
        self.pairs = pairs
        self.adjacency_issues = adjacency_issues
        return pairs

    # ------------------------------------------------------------------
    # Pairwise layer matching and stitching
    # ------------------------------------------------------------------

    def _candidate(self, layer_a: dict[str, Any], layer_b: dict[str, Any]) -> dict[str, Any]:
        top = max(float(layer_a["top"]), float(layer_b["top"]))
        bottom = min(float(layer_a["bottom"]), float(layer_b["bottom"]))
        intersection = max(0.0, bottom - top)
        max_thickness = max(
            float(layer_a["bottom"]) - float(layer_a["top"]),
            float(layer_b["bottom"]) - float(layer_b["top"]),
        )
        overlap_ratio = intersection / max_thickness if max_thickness > 1e-12 else 0.0
        similarity = self._litho_similarity(str(layer_a["litho"]), str(layer_b["litho"]))
        threshold = float(self.parameters["overlap_threshold"])
        valid = similarity > 0.0 and overlap_ratio + 1e-12 >= threshold
        if valid:
            score = (
                float(self.parameters["score_litho_weight"]) * similarity
                + float(self.parameters["score_overlap_weight"]) * overlap_ratio
            )
        else:
            score = 0.0
        center_distance = abs(
            (float(layer_a["top"]) + float(layer_a["bottom"]) - float(layer_b["top"]) - float(layer_b["bottom"])) / 2.0
        )
        return {
            "layer_b": layer_b,
            "litho_similarity": _round(similarity, 6),
            "overlap_ratio": _round(overlap_ratio, 6),
            "score": _round(score, 6),
            "_raw_score": score,
            "_raw_overlap": overlap_ratio,
            "_raw_similarity": similarity,
            "_valid": valid,
            "_center_distance": center_distance,
        }

    def _candidate_reason(self, candidate: dict[str, Any]) -> str:
        threshold = float(self.parameters["overlap_threshold"])
        if candidate["_raw_similarity"] <= 0.0:
            return "岩性组合不在连通表内，岩性不连续"
        if candidate["_raw_overlap"] + 1e-12 < threshold:
            return f"深度重叠比例 {candidate['_raw_overlap']:.3f} 低于阈值 {threshold:.2f}"
        return "唯一裁决让位：分数低于中选候选"

    def _analyze_pair(self, hole_a: str, hole_b: str) -> dict[str, Any]:
        column_a = self.columns_by_id[hole_a]
        column_b = self.columns_by_id[hole_b]
        layers_a = list(column_a["layers"])
        layers_b = list(column_b["layers"])
        matches: list[dict[str, Any]] = []
        rejected: dict[str, list[dict[str, Any]]] = {layer["layer_id"]: [] for layer in layers_a}
        issues: list[dict[str, Any]] = []
        chosen_for_a: dict[str, dict[str, Any]] = {}
        used_b: set[str] = set()
        last_b_index = -1

        for index_a, layer_a in enumerate(layers_a):
            candidates = [self._candidate(layer_a, layer_b) for layer_b in layers_b]
            candidate_by_id = {candidate["layer_b"]["layer_id"]: candidate for candidate in candidates}
            available = []
            for index_b, candidate in enumerate(candidates):
                if not candidate["_valid"] or candidate["layer_b"]["layer_id"] in used_b:
                    continue
                if index_b <= last_b_index:
                    continue
                available.append((index_b, candidate))
            chosen_index = -1
            chosen: dict[str, Any] | None = None
            if available:
                # Business priority: highest weighted score, then overlap,
                # then lithology similarity, then shallower target layer.
                chosen_index, chosen = max(
                    available,
                    key=lambda item: (
                        item[1]["_raw_score"],
                        item[1]["_raw_overlap"],
                        item[1]["_raw_similarity"],
                        -item[0],
                    ),
                )
            if chosen is not None:
                chosen_for_a[layer_a["layer_id"]] = chosen
                chosen_id = chosen["layer_b"]["layer_id"]
                used_b.add(chosen_id)
                last_b_index = chosen_index
                match: dict[str, Any] = {
                    "hole_a": hole_a,
                    "layer_a": layer_a["layer_id"],
                    "hole_b": hole_b,
                    "layer_b": chosen_id,
                    "litho_similarity": chosen["litho_similarity"],
                    "overlap_ratio": chosen["overlap_ratio"],
                    "score": chosen["score"],
                    "rejected_candidates": [],
                }
                matches.append(match)
            else:
                valid_count = sum(1 for candidate in candidates if candidate["_valid"])
                detail = "全部候选均已被占用" if valid_count else "无合格候选"
                issues.append(
                    _issue(
                        "W3002_LAYER_UNMATCHED",
                        f"{layer_a['layer_id']} 在邻孔 {hole_b} {detail}，按尖灭处理。",
                        hole_id=hole_a,
                        layer_id=layer_a["layer_id"],
                        pair=(hole_a, hole_b),
                    )
                )

            valid_candidate_count = sum(1 for item in candidates if item["_valid"])
            for candidate in candidates:
                candidate_id = candidate["layer_b"]["layer_id"]
                if chosen is not None and candidate_id == chosen["layer_b"]["layer_id"]:
                    continue
                reason = self._candidate_reason(candidate)
                rejected_entry = {
                    "candidate_layer_id": candidate_id,
                    "litho_similarity": candidate["litho_similarity"],
                    "overlap_ratio": candidate["overlap_ratio"],
                    "score": candidate["score"],
                    "rejected_reason": reason,
                }
                rejected.setdefault(layer_a["layer_id"], []).append(rejected_entry)
                # When a source layer has no winner at all, valid-but-used
                # candidates are reported by W3002 rather than duplicated as
                # W3001.  Invalid candidates remain individually locatable.
                if chosen is not None or (
                    not candidate["_valid"] and valid_candidate_count == 0
                ):
                    issues.append(
                        _issue(
                            "W3001_MATCH_REJECTED",
                            f"{layer_a['layer_id']} -> {candidate_id} 被拒：{reason}。",
                            hole_id=hole_a,
                            layer_id=layer_a["layer_id"],
                            pair=(hole_a, hole_b),
                            data=copy.deepcopy(rejected_entry),
                        )
                    )

        for match in matches:
            match["rejected_candidates"] = rejected.get(match["layer_a"], [])

        matched_layer_ids_a = {match["layer_a"] for match in matches}
        matched_layer_ids_b = {match["layer_b"] for match in matches}
        unmatched_a = [layer for layer in layers_a if layer["layer_id"] not in matched_layer_ids_a]
        unmatched_b = [layer for layer in layers_b if layer["layer_id"] not in matched_layer_ids_b]
        for full_side, other_hole, unmatched, matched_ids in (
            (hole_b, hole_a, unmatched_b, matched_layer_ids_b),
            (hole_a, hole_b, unmatched_a, matched_layer_ids_a),
        ):
            for layer in unmatched:
                if full_side == hole_a:
                    continue
                issues.append(
                    _issue(
                        "W3002_LAYER_UNMATCHED",
                        f"{layer['layer_id']} 在邻孔 {other_hole} 无匹配，按尖灭处理。",
                        hole_id=full_side,
                        layer_id=layer["layer_id"],
                        pair=(hole_a, hole_b),
                    )
                )

        polygons: list[dict[str, Any]] = []
        for sequence, match in enumerate(matches, start=1):
            layer_a = next(layer for layer in layers_a if layer["layer_id"] == match["layer_a"])
            layer_b = next(layer for layer in layers_b if layer["layer_id"] == match["layer_b"])
            vertices = [
                [float(column_a["x"]), float(layer_a["top"])],
                [float(column_a["x"]), float(layer_a["bottom"])],
                [float(column_b["x"]), float(layer_b["bottom"])],
                [float(column_b["x"]), float(layer_b["top"])],
            ]
            area = _round(polygon_area(vertices), 3)
            intersecting = is_self_intersecting(vertices)
            polygon = {
                "polygon_id": f"P-{hole_a}-{hole_b}-{sequence:02d}",
                "hole_a": hole_a,
                "hole_b": hole_b,
                "layer_a": layer_a["layer_id"],
                "layer_b": layer_b["layer_id"],
                "litho_a": layer_a["litho"],
                "litho_b": layer_b["litho"],
                "vertices": vertices,
                "area": area,
                "self_intersecting": intersecting,
            }
            polygons.append(polygon)
            if intersecting or float(area or 0.0) <= 1e-9:
                issues.append(
                    _issue(
                        "W4004_POLYGON_DEGENERATE",
                        f"多边形 {polygon['polygon_id']} 自相交或面积退化，面积 {area}。",
                        hole_id=hole_a,
                        layer_id=layer_a["layer_id"],
                        pair=(hole_a, hole_b),
                        data={"polygon_id": polygon["polygon_id"], "area": area},
                    )
                )

        wedges: list[dict[str, Any]] = []
        for full_hole, tip_hole, unmatched in (
            (hole_a, hole_b, unmatched_a),
            (hole_b, hole_a, unmatched_b),
        ):
            full_column = self.columns_by_id[full_hole]
            tip_column = self.columns_by_id[tip_hole]
            tip_layers = tip_column["layers"]
            if tip_layers:
                tip_min = min(float(layer["top"]) for layer in tip_layers)
                tip_max = max(float(layer["bottom"]) for layer in tip_layers)
            else:
                tip_min, tip_max = 0.0, 0.0
            for layer in unmatched:
                midpoint = (float(layer["top"]) + float(layer["bottom"])) / 2.0
                tip_depth = _round(_clamp(midpoint, tip_min, tip_max), 6)
                vertices = [
                    [float(full_column["x"]), float(layer["top"])],
                    [float(full_column["x"]), float(layer["bottom"])],
                    [float(tip_column["x"]), float(tip_depth)],
                ]
                area = _round(polygon_area(vertices), 3)
                kept = bool(area is not None and area > float(self.parameters["wedge_area_eps"]))
                if kept:
                    reason = f"楔形面积 {float(area):.4f} 达到保留阈值，作为尖灭单元保留"
                else:
                    reason = f"楔形面积 {float(area or 0.0):.4f} 未达到保留阈值，丢弃退化楔形"
                wedge = {
                    "wedge_id": f"W-{hole_a}-{hole_b}-{layer['layer_id']}",
                    "litho": layer["litho"],
                    "full_hole_id": full_hole,
                    "tip_hole_id": tip_hole,
                    "full_layer_id": layer["layer_id"],
                    "tip_depth": tip_depth,
                    "full_top": _round(layer["top"], 6),
                    "full_bottom": _round(layer["bottom"], 6),
                    "vertices": vertices,
                    "area": area,
                    "status": "KEPT" if kept else "DISCARDED",
                    "reason": reason,
                }
                wedges.append(wedge)
                if not kept:
                    issues.append(
                        _issue(
                            "W4004_POLYGON_DEGENERATE",
                            f"楔形 {wedge['wedge_id']} 面积 {area} 未达到保留阈值，已丢弃。",
                            hole_id=full_hole,
                            layer_id=layer["layer_id"],
                            pair=(hole_a, hole_b),
                            data={"wedge_id": wedge["wedge_id"], "area": area, "status": "DISCARDED"},
                        )
                    )

        validation, validation_issues = self._validate_pair(
            hole_a,
            hole_b,
            matches,
            unmatched_a,
            unmatched_b,
            polygons,
            wedges,
        )
        issues.extend(validation_issues)
        return {
            "pair": (hole_a, hole_b),
            "matches": matches,
            "polygons": polygons,
            "wedges": wedges,
            "validation": validation,
            "issues": issues,
        }

    def _validate_pair(
        self,
        hole_a: str,
        hole_b: str,
        matches: list[dict[str, Any]],
        unmatched_a: list[dict[str, Any]],
        unmatched_b: list[dict[str, Any]],
        polygons: list[dict[str, Any]],
        wedges: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        layer_by_id = {
            layer["layer_id"]: layer
            for layer in self.columns_by_id[hole_a]["layers"] + self.columns_by_id[hole_b]["layers"]
        }
        tolerance = float(self.parameters["depth_tolerance"])
        breaks: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        max_delta = 0.0
        for match in matches:
            layer_a = layer_by_id[match["layer_a"]]
            layer_b = layer_by_id[match["layer_b"]]
            top_delta = _round(abs(float(layer_b["top"]) - float(layer_a["top"])), 3)
            bottom_delta = _round(abs(float(layer_b["bottom"]) - float(layer_a["bottom"])), 3)
            max_delta = max(max_delta, abs(float(top_delta)), abs(float(bottom_delta)))
            if abs(float(top_delta)) > tolerance + 1e-12 or abs(float(bottom_delta)) > tolerance + 1e-12:
                mark_depth = _round(
                    (float(layer_a["top"]) + float(layer_a["bottom"]) + float(layer_b["top"]) + float(layer_b["bottom"])) / 4.0,
                    3,
                )
                break_item = {
                    "code": "W4002_BREAK_DEPTH",
                    "hole_a": hole_a,
                    "hole_b": hole_b,
                    "layer_a": match["layer_a"],
                    "layer_b": match["layer_b"],
                    "litho_a": layer_a["litho"],
                    "litho_b": layer_b["litho"],
                    "top_delta": top_delta,
                    "bottom_delta": bottom_delta,
                    "offset": _round(max(abs(float(top_delta)), abs(float(bottom_delta))), 3),
                    "mark_depth": mark_depth,
                    "message": (
                        f"深度错位超限：层顶差 {abs(float(top_delta)):.3f}m、"
                        f"层底差 {abs(float(bottom_delta)):.3f}m，容差 {tolerance:.3f}m"
                    ),
                }
                breaks.append(break_item)
                issues.append(
                    _issue(
                        "W4002_BREAK_DEPTH",
                        break_item["message"],
                        hole_id=hole_a,
                        layer_id=match["layer_a"],
                        pair=(hole_a, hole_b),
                        data={
                            "layer_b": match["layer_b"],
                            "top_delta": top_delta,
                            "bottom_delta": bottom_delta,
                            "offset": break_item["offset"],
                            "tolerance": tolerance,
                        },
                    )
                )

        # Lithology discontinuities between two unmatched layers occupying
        # the same depth interval are distinct from a pinch-out.
        for left in unmatched_a:
            for right in unmatched_b:
                top = max(float(left["top"]), float(right["top"]))
                bottom = min(float(left["bottom"]), float(right["bottom"]))
                if bottom > top + 1e-12 and self._litho_similarity(left["litho"], right["litho"]) <= 0.0:
                    message = (
                        f"岩性断裂：{left['layer_id']}（{left['litho']}）与 "
                        f"{right['layer_id']}（{right['litho']}）在共同深度段不连通"
                    )
                    breaks.append(
                        {
                            "code": "W4001_BREAK_LITHO",
                            "hole_a": hole_a,
                            "hole_b": hole_b,
                            "layer_a": left["layer_id"],
                            "layer_b": right["layer_id"],
                            "litho_a": left["litho"],
                            "litho_b": right["litho"],
                            "top_delta": None,
                            "bottom_delta": None,
                            "offset": None,
                            "mark_depth": _round((top + bottom) / 2.0, 3),
                            "message": message,
                        }
                    )
                    issues.append(
                        _issue(
                            "W4001_BREAK_LITHO",
                            message,
                            hole_id=hole_a,
                            layer_id=left["layer_id"],
                            pair=(hole_a, hole_b),
                            data={
                                "layer_b": right["layer_id"],
                                "litho_a": left["litho"],
                                "litho_b": right["litho"],
                            },
                        )
                    )

        for full_side, unmatched, other in (
            (hole_a, unmatched_a, hole_b),
            (hole_b, unmatched_b, hole_a),
        ):
            for layer in unmatched:
                matching_wedge = next(
                    (
                        wedge
                        for wedge in wedges
                        if wedge["full_layer_id"] == layer["layer_id"] and wedge["full_hole_id"] == full_side
                    ),
                    None,
                )
                mark_depth = matching_wedge["tip_depth"] if matching_wedge else _round((layer["top"] + layer["bottom"]) / 2.0, 3)
                message = f"尖灭断裂：{layer['layer_id']}（{layer['litho']}）在 {other} 尖灭。"
                breaks.append(
                    {
                        "code": "W4003_BREAK_PINCHOUT",
                        "hole_a": hole_a,
                        "hole_b": hole_b,
                        "layer_a": layer["layer_id"] if full_side == hole_a else None,
                        "layer_b": layer["layer_id"] if full_side == hole_b else None,
                        "litho_a": layer["litho"] if full_side == hole_a else None,
                        "litho_b": layer["litho"] if full_side == hole_b else None,
                        "top_delta": None,
                        "bottom_delta": None,
                        "offset": None,
                        "mark_depth": mark_depth,
                        "message": message,
                    }
                )
                if full_side == hole_a:
                    issues.append(
                        _issue(
                            "W4003_BREAK_PINCHOUT",
                            message,
                            hole_id=full_side,
                            layer_id=layer["layer_id"],
                            pair=(hole_a, hole_b),
                        )
                    )

        interface_issues = self._validate_polygon_interfaces(
            polygons, wedges, layer_by_id, hole_a, hole_b
        )
        issues.extend(interface_issues)
        validation = {
            "pair": [hole_a, hole_b],
            "matched_layers": len(matches),
            "max_abs_depth_delta": _round(max_delta, 3),
            "breaks": breaks,
        }
        return validation, issues

    def _validate_polygon_interfaces(
        self,
        polygons: list[dict[str, Any]],
        wedges: list[dict[str, Any]],
        layer_by_id: dict[str, dict[str, Any]],
        hole_a: str,
        hole_b: str,
    ) -> list[dict[str, Any]]:
        """Report interface-contract violations without losing the section."""

        issues: list[dict[str, Any]] = []
        x_a = float(self.columns_by_id[hole_a]["x"])
        x_b = float(self.columns_by_id[hole_b]["x"])
        for polygon in polygons:
            layer_a = layer_by_id[polygon["layer_a"]]
            layer_b = layer_by_id[polygon["layer_b"]]
            expected = [
                (x_a, float(layer_a["top"])),
                (x_a, float(layer_a["bottom"])),
                (x_b, float(layer_b["bottom"])),
                (x_b, float(layer_b["top"])),
            ]
            for expected_point, point in zip(expected, polygon["vertices"]):
                if abs(expected_point[0] - point[0]) > 1e-7 or abs(expected_point[1] - point[1]) > 1e-7:
                    issues.append(
                        _issue(
                            "W4004_POLYGON_DEGENERATE",
                            f"多边形 {polygon['polygon_id']} 顶点未落在钻孔分层界面上。",
                            hole_id=hole_a,
                            layer_id=polygon["layer_a"],
                            pair=(hole_a, hole_b),
                            data={"polygon_id": polygon["polygon_id"], "vertex": point},
                        )
                    )
                    break
        for wedge in wedges:
            layer = layer_by_id[wedge["full_layer_id"]]
            expected_x = x_a if wedge["full_hole_id"] == hole_a else x_b
            if abs(float(wedge["vertices"][0][0]) - expected_x) > 1e-7:
                issues.append(
                    _issue(
                        "W4004_POLYGON_DEGENERATE",
                        f"楔形 {wedge['wedge_id']} 未从全层钻孔界面起始。",
                        hole_id=wedge["full_hole_id"],
                        layer_id=wedge["full_layer_id"],
                        pair=(hole_a, hole_b),
                        data={"wedge_id": wedge["wedge_id"]},
                    )
                )
            if abs(float(wedge["vertices"][1][1]) - float(layer["bottom"])) > 1e-7:
                issues.append(
                    _issue(
                        "W4004_POLYGON_DEGENERATE",
                        f"楔形 {wedge['wedge_id']} 底端与全层底界不一致。",
                        hole_id=wedge["full_hole_id"],
                        layer_id=wedge["full_layer_id"],
                        pair=(hole_a, hole_b),
                        data={"wedge_id": wedge["wedge_id"]},
                    )
                )
        return issues

    # ------------------------------------------------------------------
    # Connectivity units
    # ------------------------------------------------------------------

    def _build_units(
        self,
        polygons: list[dict[str, Any]],
        wedges: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        nodes: dict[str, dict[str, Any]] = {}
        layer_nodes: dict[str, list[str]] = defaultdict(list)
        for polygon in polygons:
            nodes[polygon["polygon_id"]] = {
                "kind": "polygon",
                "lithologies": {polygon["litho_a"], polygon["litho_b"]},
                "data": polygon,
            }
            layer_nodes[polygon["layer_a"]].append(polygon["polygon_id"])
            layer_nodes[polygon["layer_b"]].append(polygon["polygon_id"])
        for wedge in wedges:
            if wedge["status"] != "KEPT":
                continue
            nodes[wedge["wedge_id"]] = {
                "kind": "wedge",
                "lithologies": {wedge["litho"]},
                "data": wedge,
            }
            layer_nodes[wedge["full_layer_id"]].append(wedge["wedge_id"])

        graph: dict[str, set[str]] = {node_id: set() for node_id in nodes}
        for node_ids in layer_nodes.values():
            for index, left in enumerate(node_ids):
                for right in node_ids[index + 1 :]:
                    if left != right:
                        graph[left].add(right)
                        graph[right].add(left)

        components: list[list[str]] = []
        visited: set[str] = set()
        for node_id in sorted(nodes):
            if node_id in visited:
                continue
            queue = deque([node_id])
            visited.add(node_id)
            component: list[str] = []
            while queue:
                current = queue.popleft()
                component.append(current)
                for neighbor in sorted(graph[current]):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        queue.append(neighbor)
            components.append(component)

        units: list[dict[str, Any]] = []
        for component in components:
            polygon_ids = sorted(node_id for node_id in component if node_id.startswith("P-"))
            wedge_ids = sorted(node_id for node_id in component if node_id.startswith("W-"))
            lithologies = sorted(
                {
                    litho
                    for node_id in component
                    for litho in nodes[node_id]["lithologies"]
                }
            )
            root = min(component)
            paths: list[list[str]] = []
            parent: dict[str, str | None] = {root: None}
            queue = deque([root])
            while queue:
                current = queue.popleft()
                path: list[str] = []
                cursor: str | None = current
                while cursor is not None:
                    path.append(cursor)
                    cursor = parent[cursor]
                paths.append(list(reversed(path)))
                for neighbor in sorted(graph[current]):
                    if neighbor not in parent:
                        parent[neighbor] = current
                        queue.append(neighbor)
            units.append(
                {
                    "unit_id": "",
                    "polygon_ids": polygon_ids,
                    "wedge_ids": wedge_ids,
                    "lithologies": lithologies,
                    "multi_hop_paths": paths,
                }
            )
        units.sort(
            key=lambda unit: (
                tuple(unit["lithologies"]),
                min(unit["polygon_ids"] + unit["wedge_ids"]),
            )
        )
        for index, unit in enumerate(units, start=1):
            unit["unit_id"] = f"U{index:02d}"
        return units

    # ------------------------------------------------------------------
    # Report assembly
    # ------------------------------------------------------------------

    def _assemble_report(
        self,
        pair_analyses: dict[tuple[str, str], dict[str, Any]],
        extra_pair_issues: Iterable[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        polygons: list[dict[str, Any]] = []
        wedges: list[dict[str, Any]] = []
        validations: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = list(self.standardization_issues) + list(self.adjacency_issues)
        for pair in self.pairs:
            pair_analysis = pair_analyses[pair]
            matches.extend(copy.deepcopy(pair_analysis["matches"]))
            polygons.extend(copy.deepcopy(pair_analysis["polygons"]))
            wedges.extend(copy.deepcopy(pair_analysis["wedges"]))
            validations.append(copy.deepcopy(pair_analysis["validation"]))
            issues.extend(copy.deepcopy(pair_analysis["issues"]))
        if extra_pair_issues:
            issues.extend(copy.deepcopy(list(extra_pair_issues)))
        units = self._build_units(polygons, wedges)

        self_intersecting = [
            polygon["polygon_id"] for polygon in polygons if polygon["self_intersecting"]
        ]
        kept_wedges = [wedge for wedge in wedges if wedge["status"] == "KEPT"]
        discarded_wedges = [wedge for wedge in wedges if wedge["status"] == "DISCARDED"]
        issue_counts: dict[str, int] = defaultdict(int)
        for issue in issues:
            issue_counts[issue["code"]] += 1
            issue_counts[issue["severity"]] += 1

        report = {
            "summary": {
                "borehole_count": len(self.columns),
                "active_holes": sum(1 for column in self.columns if not column["quarantined"]),
                "quarantined_holes": [
                    column["hole_id"] for column in self.columns if column["quarantined"]
                ],
                "isolated_holes": [
                    column["hole_id"] for column in self.columns if column["isolated"]
                ],
                "adjacent_pairs": [[left, right] for left, right in self.pairs],
                "polygon_count": len(polygons),
                "self_intersecting_polygons": self_intersecting,
                "wedge_kept": len(kept_wedges),
                "wedge_discarded": len(discarded_wedges),
                "connected_units": len(units),
                "issue_counts": dict(sorted(issue_counts.items())),
            },
            "parameters": copy.deepcopy(self.parameters),
            "standardized_columns": copy.deepcopy(self.columns),
            "layer_matches": matches,
            "polygons": polygons,
            "wedges": wedges,
            "connected_units": units,
            "pair_validations": validations,
            "diagnostic_issues": issues,
        }
        self.report = report
        return report

    def run(self) -> dict[str, Any]:
        self.standardize()
        self.compute_adjacency()
        self.pair_analyses = {}
        for hole_a, hole_b in self.pairs:
            self.pair_analyses[(hole_a, hole_b)] = self._analyze_pair(hole_a, hole_b)
        return self._assemble_report(self.pair_analyses)

    # ------------------------------------------------------------------
    # Incremental analysis
    # ------------------------------------------------------------------

    def _column_fingerprint(self, column: dict[str, Any]) -> tuple[Any, ...]:
        return (
            column["hole_id"],
            round(float(column["x"]), 9),
            round(float(column["y"]), 9),
            column["quarantined"],
            tuple(
                (
                    layer["layer_id"],
                    layer["litho"],
                    round(float(layer["top"]), 9),
                    round(float(layer["bottom"]), 9),
                    tuple(layer["source_raw_indices"]),
                )
                for layer in column["layers"]
            ),
        )

    def state(self) -> dict[str, Any]:
        if self.report is None:
            self.run()
        return {
            "dataset": copy.deepcopy(self.dataset),
            "pair_analyses": [
                copy.deepcopy(self.pair_analyses[pair])
                for pair in self.pairs
                if pair in self.pair_analyses
            ],
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "GeologicalEngine":
        engine = cls(state["dataset"])
        engine.standardize()
        engine.compute_adjacency()
        raw_pair_analyses = state.get("pair_analyses", [])
        if isinstance(raw_pair_analyses, dict):
            raw_pair_analyses = list(raw_pair_analyses.values())
        engine.pair_analyses = {
            tuple(pair_analysis["pair"]): pair_analysis
            for pair_analysis in raw_pair_analyses
            if isinstance(pair_analysis, dict) and isinstance(pair_analysis.get("pair"), (list, tuple))
        }
        engine._assemble_report(engine.pair_analyses)
        return engine

    def incremental_analyze(
        self,
        edited_dataset: dict[str, Any],
        edit: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Reuse unaffected pair geometry and rebuild the global unit graph.

        Connectivity can legitimately span many pairs, so the unit graph is
        always rebuilt while only affected pair polygons/matches/wedges are
        recomputed.  The returned report contains a fresh full recompute for
        unit-by-unit comparison.
        """

        if self.report is None:
            self.run()
        baseline = self
        current = GeologicalEngine(edited_dataset)
        current.standardize()
        current.compute_adjacency()

        edited_hole: str | None = None
        if edit and isinstance(edit.get("hole_id"), str):
            edited_hole = edit["hole_id"]
        changed_holes = {
            column["hole_id"]
            for column in current.columns
            if column["hole_id"] not in baseline.columns_by_id
            or current._column_fingerprint(column)
            != baseline._column_fingerprint(baseline.columns_by_id[column["hole_id"]])
        }
        if edited_hole:
            changed_holes.add(edited_hole)

        baseline_pairs = set(baseline.pairs)
        current_pairs = set(current.pairs)
        affected_pairs = {
            pair for pair in baseline_pairs | current_pairs if edited_hole in pair or pair not in baseline_pairs or pair not in current_pairs
        }
        if not edited_hole:
            affected_pairs.update(
                pair for pair in baseline_pairs | current_pairs if changed_holes.intersection(pair)
            )
        # A changed hole can add/remove an edge without the edit field naming
        # the same endpoint (defensive path for imported edit scripts).
        affected_pairs.update(
            pair for pair in baseline_pairs | current_pairs if changed_holes.intersection(pair)
        )
        reused_pairs = sorted(current_pairs - affected_pairs)
        recomputed_pairs = sorted(current_pairs.intersection(affected_pairs))

        pair_analyses: dict[tuple[str, str], dict[str, Any]] = {}
        for pair in reused_pairs:
            source = baseline.pair_analyses[pair]
            if source["pair"] != pair:
                source = copy.deepcopy(source)
                source["pair"] = pair
            pair_analyses[pair] = source
        for pair in recomputed_pairs:
            pair_analyses[pair] = current._analyze_pair(pair[0], pair[1])

        incremental_report = current._assemble_report(pair_analyses)
        full_engine = GeologicalEngine(edited_dataset)
        full_report = full_engine.run()

        def canonical_unit(unit: dict[str, Any], include_id: bool = False) -> tuple[Any, ...]:
            payload = (
                tuple(unit["polygon_ids"]),
                tuple(unit["wedge_ids"]),
                tuple(unit["lithologies"]),
                tuple(tuple(path) for path in unit["multi_hop_paths"]),
            )
            return ((unit["unit_id"],) + payload) if include_id else payload

        incremental_units = [canonical_unit(unit) for unit in incremental_report["connected_units"]]
        full_units = [canonical_unit(unit) for unit in full_report["connected_units"]]
        differences: list[dict[str, Any]] = []
        if incremental_units == full_units:
            consistent = True
        else:
            consistent = False
            incremental_by_key = {
                canonical_unit(unit): unit for unit in incremental_report["connected_units"]
            }
            full_by_key = {
                canonical_unit(unit): unit for unit in full_report["connected_units"]
            }
            for key, unit in full_by_key.items():
                if key not in incremental_by_key:
                    differences.append(
                        {
                            "kind": "missing_in_incremental",
                            "unit_id": unit["unit_id"],
                            "polygon_ids": unit["polygon_ids"],
                            "wedge_ids": unit["wedge_ids"],
                        }
                    )
            for key, unit in incremental_by_key.items():
                if key not in full_by_key:
                    differences.append(
                        {
                            "kind": "missing_in_full",
                            "unit_id": unit["unit_id"],
                            "polygon_ids": unit["polygon_ids"],
                            "wedge_ids": unit["wedge_ids"],
                        }
                    )
            if not differences:
                for incremental_unit, full_unit in zip(
                    incremental_report["connected_units"], full_report["connected_units"]
                ):
                    if canonical_unit(incremental_unit) != canonical_unit(full_unit):
                        differences.append(
                            {
                                "kind": "unit_payload_mismatch",
                                "incremental": incremental_unit,
                                "full": full_unit,
                            }
                        )

        incremental_report["incremental"] = {
            "edit": copy.deepcopy(edit) if edit is not None else {"type": "dataset_replacement"},
            "affected_pairs": [[left, right] for left, right in sorted(affected_pairs)],
            "reused_pairs": [[left, right] for left, right in reused_pairs],
            "recomputed_pairs": [[left, right] for left, right in recomputed_pairs],
            "consistent": consistent,
            "differences": differences,
            "incremental_units": copy.deepcopy(incremental_report["connected_units"]),
            "full_units": copy.deepcopy(full_report["connected_units"]),
        }
        return incremental_report


def analyze_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    return GeologicalEngine(dataset).run()


def incremental_analyze(
    baseline: GeologicalEngine,
    edited_dataset: dict[str, Any],
    edit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return baseline.incremental_analyze(edited_dataset, edit)


__all__ = [
    "GeologicalEngine",
    "SEVERITY_BY_CODE",
    "SEVERITY_RECOVERY",
    "analyze_dataset",
    "incremental_analyze",
]
