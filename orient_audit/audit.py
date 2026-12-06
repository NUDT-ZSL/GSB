"""Full audit pipeline: segment analysis, violation adjudication, output."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Dict, List, Optional

from . import KERNEL_NAME, RESULT_FORMAT, __version__
from .events import analyze_checkpoint, circle_segment
from .spatial import (
    min_distance_point_segment,
    query_cell,
    query_cells_within_radius,
    traverse_segment,
)

CLAUSE_ORDER = "R-ORDER-01"
CLAUSE_ORDER_EARLY = "R-ORDER-02"
CLAUSE_SKIP = "R-SKIP-01"
CLAUSE_TERRAIN = "R-TERRAIN-01"

VIOLATION_LABELS = {
    "ZONE_CROSS": "穿越禁入区",
    "OBSTACLE_CROSS": "穿越障碍格",
    "SKIP_CHECKPOINT": "绕行跳过检查点",
    "MISSING_CHECKPOINT": "未到达检查点",
    "ORDER_EARLY": "顺序颠倒/提前到达后续检查点",
}

STATUS_LABELS = {
    "PASSED": "通过",
    "NOT_REACHED": "未到达",
    "BYPASS_SKIP": "绕行跳过",
    "ORDER_REVERSED": "顺序颠倒",
    "INSUFFICIENT_SAMPLES": "无法判定",
}

VERDICT_LABELS = {
    "LEGAL": "合法",
    "VIOLATION": "违规",
    "UNDECIDABLE": "无法判定",
}


class AuditCache:
    """Reusable per-segment evaluation cache keyed by stable sample ids."""

    def __init__(self):
        self.seg_traces: Dict[tuple, dict] = {}
        self.cp_circle: Dict[tuple, dict] = {}
        self.stats = {
            "seg_computed": 0,
            "seg_reused": 0,
            "cpseg_computed": 0,
            "cpseg_reused": 0,
        }

    def seed_from(self, other: "AuditCache") -> None:
        self.seg_traces.update(other.seg_traces)
        self.cp_circle.update(other.cp_circle)


def canonical_json(obj) -> str:
    """Deterministic JSON text used for byte-identity / diff comparisons."""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _time_key(value) -> float:
    if value is None:
        return float("inf")
    return float(value)


def _nearest_segment(cp: dict, points: List[dict]) -> dict:
    best = None
    best_dist = None
    for i in range(len(points) - 1):
        dist = min_distance_point_segment(
            cp["x"], cp["y"], points[i]["x"], points[i]["y"],
            points[i + 1]["x"], points[i + 1]["y"],
        )
        if best_dist is None or dist < best_dist - 1e-12:
            best_dist = dist
            best = {
                "segment_index": i,
                "segment_key": [points[i]["sid"], points[i + 1]["sid"]],
                "time_interval": [points[i]["t"], points[i + 1]["t"]],
                "start": [points[i]["x"], points[i]["y"]],
                "end": [points[i + 1]["x"], points[i + 1]["y"]],
                "min_distance": round(best_dist, 6),
            }
    return best or {
        "segment_index": None,
        "segment_key": [],
        "time_interval": [points[0]["t"], points[-1]["t"]],
        "start": [points[0]["x"], points[0]["y"]],
        "end": [points[-1]["x"], points[-1]["y"]],
        "min_distance": None,
    }


def _build_evidence_fragment(violation: dict) -> dict:
    vtype = violation["type"]
    lines = [
        f"依据片段 {violation['evidence_id']} | 选手 {violation['player_id']} | "
        f"违规类型 {violation['type_label']} | 条款 {violation['clause_id']}",
        f"条款内容: {violation['clause_text']}",
    ]
    if violation.get("segment_index") is not None:
        lines.append(
            f"采样段: 序号 #{violation['segment_index']} "
            f"稳定标识 {violation['segment_key']} "
            f"时间区间 t={violation['time_interval'][0]} -> {violation['time_interval'][1]}"
        )
        seg_geom = violation.get("segment_geometry") or {}
        if seg_geom:
            lines.append(
                f"线段端点: {seg_geom.get('start')} -> {seg_geom.get('end')} "
                f"(中点 {seg_geom.get('midpoint')})"
            )
        cell_sequence = violation.get("grid_cell_sequence", [])
        if cell_sequence:
            lines.append(
                "线段按整数格网精确遍历的格序列 (r,c): "
                + " -> ".join(str(cell) for cell in cell_sequence)
            )
        if violation.get("boundary_cases"):
            for case in violation["boundary_cases"]:
                lines.append(
                    f"格边界情形: 中点 {case.get('midpoint')} 落在 {case.get('axis')} "
                    f"格界线 {case.get('grid_line')} 上, 按规则 {case.get('rule')} "
                    f"归属格 {case.get('attributed_cell')}"
                )
    if vtype in ("ZONE_CROSS",):
        lines.append(
            f"命中禁入区: {violation['subject_id']} "
            f"涉事格坐标 (r,c): {violation['cells']}"
        )
    elif vtype == "OBSTACLE_CROSS":
        lines.append(f"命中障碍格坐标 (r,c): {violation['cells']}")
    elif vtype in ("SKIP_CHECKPOINT", "MISSING_CHECKPOINT", "ORDER_EARLY"):
        lines.append(f"涉事检查点: {violation['subject_id']}")
        if violation.get("detail"):
            lines.append(f"裁决说明: {violation['detail']}")
        if violation.get("actual_sequence"):
            lines.append(
                "实际合格到达序列: "
                + " -> ".join(f"{item['cp_id']}(t={item['time']})" for item in violation["actual_sequence"])
            )
        if violation.get("required_order"):
            lines.append("规则要求顺序: " + " -> ".join(violation["required_order"]))
    return {
        "evidence_id": violation["evidence_id"],
        "violation_id": violation["violation_id"],
        "player_id": violation["player_id"],
        "type": vtype,
        "title": violation["type_label"],
        "snippet": "\n".join(lines),
        "basis": {
            "violation_id": violation["violation_id"],
            "clause_id": violation["clause_id"],
            "subject_type": violation["subject_type"],
            "subject_id": violation["subject_id"],
            "segment_index": violation.get("segment_index"),
            "segment_key": violation.get("segment_key"),
            "time_interval": violation.get("time_interval"),
            "cells": violation.get("cells", []),
            "grid_cell_sequence": violation.get("grid_cell_sequence", []),
            "boundary_cases": violation.get("boundary_cases", []),
            "actual_sequence": violation.get("actual_sequence"),
            "required_order": violation.get("required_order"),
        },
    }


def audit_player(
    player: dict,
    grid,
    rules: dict,
    zone_clause: Optional[Dict[str, str]] = None,
    cache: Optional[AuditCache] = None,
) -> dict:
    """Adjudicate one player's track. Pure-ish: only reads inputs and cache."""
    pid = player["player_id"]
    label = player.get("label", pid)
    points = player["points"]
    params = rules["boundary_rules"]
    clauses = rules["clauses"]
    checkpoints = rules["checkpoints"]
    required_order = rules["required_order"]
    zone_clause = zone_clause or {}
    if cache is None:
        cache = AuditCache()

    n_points = len(points)
    timestamp_anomalies: List[dict] = []
    monotonic = True
    for i in range(n_points - 1):
        if points[i]["t"] > points[i + 1]["t"]:
            monotonic = False
            timestamp_anomalies.append(
                {
                    "segment_index": i,
                    "segment_key": [points[i]["sid"], points[i + 1]["sid"]],
                    "t_from": points[i]["t"],
                    "t_to": points[i + 1]["t"],
                    "coordinates": [[points[i]["x"], points[i]["y"]],
                                   [points[i + 1]["x"], points[i + 1]["y"]]],
                }
            )

    # ---- segment grid traces (incremental cache aware) ----
    segments: List[dict] = []
    for i in range(n_points - 1):
        p0, p1 = points[i], points[i + 1]
        key = (p0["sid"], p1["sid"])
        trace = cache.seg_traces.get(key)
        if trace is None:
            trace = traverse_segment(grid, (p0["x"], p0["y"]), (p1["x"], p1["y"]))
            cache.seg_traces[key] = trace
            cache.stats["seg_computed"] += 1
        else:
            cache.stats["seg_reused"] += 1
        segments.append(
            {
                "segment_index": i,
                "seg_key": [p0["sid"], p1["sid"]],
                "t_start": p0["t"],
                "t_end": p1["t"],
                "grid_trace": trace,
            }
        )

    # ---- segment-level terrain violations (zones / obstacles) ----
    violations: List[dict] = []

    def add_violation(record: dict) -> None:
        record["violation_id"] = f"V-{pid}-{record['type_code']}-{record['id_suffix']}"
        record["evidence_id"] = f"EF-{pid}-{record['id_suffix']}"
        record["player_id"] = pid
        record["type"] = record["type_code"]
        record["type_label"] = VIOLATION_LABELS[record["type_code"]]
        clause_id = record["clause_id"]
        clause = clauses.get(clause_id, {"clause_id": clause_id, "title": clause_id, "text": ""})
        record["clause_id"] = clause_id
        record["clause_title"] = clause.get("title", clause_id)
        record["clause_text"] = clause.get("text", "")
        record["evidence_fragment"] = _build_evidence_fragment(record)
        violations.append(record)

    for seg in segments:
        i = seg["segment_index"]
        trace = seg["grid_trace"]
        zone_cells: Dict[str, List[List[int]]] = {}
        for cell in trace["cells"]:
            if cell.get("in_grid") and cell["terrain"] == "restricted":
                zid = cell["zone_id"]
                bucket = zone_cells.setdefault(zid, [])
                coord = [cell["r"], cell["c"]]
                if coord not in bucket:
                    bucket.append(coord)
        for zid in sorted(zone_cells):
            cells = zone_cells[zid]
            clause_id = zone_clause.get(zid, CLAUSE_ORDER)
            add_violation(
                {
                    "type_code": "ZONE_CROSS",
                    "id_suffix": f"ZONE-{i:04d}-{zid}",
                    "clause_id": clause_id,
                    "subject_type": "restricted_zone",
                    "subject_id": zid,
                    "segment_index": i,
                    "segment_key": seg["seg_key"],
                    "time_interval": [seg["t_start"], seg["t_end"]],
                    "first_violation_time": seg["t_start"],
                    "cells": cells,
                    "grid_cell_sequence": trace["cell_sequence"],
                    "segment_geometry": {
                        "start": trace["start"],
                        "end": trace["end"],
                        "midpoint": trace["midpoint"],
                    },
                    "boundary_cases": trace["boundary_cases"],
                    "detail": (
                        f"采样段 #{i} 线段遍历格序列中包含禁入区 {zid} 的格 {cells}"
                    ),
                }
            )
        if trace["obstacle_cells"]:
            add_violation(
                {
                    "type_code": "OBSTACLE_CROSS",
                    "id_suffix": f"OBS-{i:04d}",
                    "subject_type": "terrain_obstacle",
                    "subject_id": "OBSTACLE",
                    "segment_index": i,
                    "segment_key": seg["seg_key"],
                    "time_interval": [seg["t_start"], seg["t_end"]],
                    "first_violation_time": seg["t_start"],
                    "cells": trace["obstacle_cells"],
                    "grid_cell_sequence": trace["cell_sequence"],
                    "segment_geometry": {
                        "start": trace["start"],
                        "end": trace["end"],
                        "midpoint": trace["midpoint"],
                    },
                    "boundary_cases": trace["boundary_cases"],
                    "detail": (
                        f"采样段 #{i} 线段经过障碍格 {trace['obstacle_cells']}"
                    ),
                    "clause_id": CLAUSE_TERRAIN,
                }
            )

    # ---- checkpoint event evaluation (cp/segment cache aware) ----
    cp_analyses: Dict[str, dict] = {}
    cp_circle_lists: Dict[str, List[dict]] = {}
    for cp in checkpoints:
        circle_list: List[dict] = []
        for i in range(n_points - 1):
            p0, p1 = points[i], points[i + 1]
            key = (cp["cp_id"], (p0["sid"], p1["sid"]))
            cr = cache.cp_circle.get(key)
            if cr is None:
                cr = circle_segment(cp, p0, p1)
                cache.cp_circle[key] = cr
                cache.stats["cpseg_computed"] += 1
            else:
                cache.stats["cpseg_reused"] += 1
            circle_list.append(cr)
        cp_circle_lists[cp["cp_id"]] = circle_list
        cp_analyses[cp["cp_id"]] = analyze_checkpoint(
            cp, points, params, circle_results=circle_list
        )

    # ---- order adjudication ----
    status_by_cp: Dict[str, str] = {}
    status_code_by_cp: Dict[str, str] = {}
    undecidable_cps: List[str] = []
    reach_key: Dict[str, tuple] = {}

    for cp in checkpoints:
        analysis = cp_analyses[cp["cp_id"]]
        if analysis["passed"]:
            run = analysis["qualifying_run"]
            arrival_time = run["arrival"]["time"]
            reach_key[cp["cp_id"]] = (
                _time_key(arrival_time),
                run["start_index"],
            )
            status_code_by_cp[cp["cp_id"]] = "PENDING_ORDER"
        elif analysis["has_disk_contact"]:
            status_by_cp[cp["cp_id"]] = STATUS_LABELS["INSUFFICIENT_SAMPLES"]
            status_code_by_cp[cp["cp_id"]] = "INSUFFICIENT_SAMPLES"
            undecidable_cps.append(cp["cp_id"])
        else:
            nearest = _nearest_segment(cp, points)
            threshold = cp["radius"] + params["skip_proximity_band"]
            if analysis["min_distance_to_center"] is not None and (
                float(analysis["min_distance_to_center"]) <= threshold + 1e-9
            ):
                status_by_cp[cp["cp_id"]] = STATUS_LABELS["BYPASS_SKIP"]
                status_code_by_cp[cp["cp_id"]] = "BYPASS_SKIP"
            else:
                status_by_cp[cp["cp_id"]] = STATUS_LABELS["NOT_REACHED"]
                status_code_by_cp[cp["cp_id"]] = "NOT_REACHED"

    actual_sequence = sorted(
        (cp for cp in checkpoints if cp["cp_id"] in reach_key),
        key=lambda cp: reach_key[cp["cp_id"]],
    )
    actual_sequence_view = [
        {
            "cp_id": cp["cp_id"],
            "order": cp["order"],
            "time": cp_analyses[cp["cp_id"]]["qualifying_run"]["arrival"]["time"],
            "sample_index": cp_analyses[cp["cp_id"]]["qualifying_run"]["start_index"],
        }
        for cp in actual_sequence
    ]

    for cp in checkpoints:
        cid = cp["cp_id"]
        code = status_code_by_cp[cid]
        if code != "PENDING_ORDER":
            continue
        predecessors = [other for other in checkpoints if other["order"] < cp["order"]]
        order_ok = all(
            other["cp_id"] in reach_key
            and reach_key[other["cp_id"]] < reach_key[cid]
            for other in predecessors
        )
        if order_ok:
            status_code_by_cp[cid] = "PASSED"
            status_by_cp[cid] = STATUS_LABELS["PASSED"]
        else:
            status_code_by_cp[cid] = "ORDER_REVERSED"
            status_by_cp[cid] = STATUS_LABELS["ORDER_REVERSED"]

    # ---- order / skip violations ----
    for cp in checkpoints:
        cid = cp["cp_id"]
        code = status_code_by_cp[cid]
        analysis = cp_analyses[cid]
        if code == "ORDER_REVERSED":
            run = analysis["qualifying_run"]
            arrival = run["arrival"]
            arrival_seg_index = arrival.get("segment_index")
            if isinstance(arrival_seg_index, int) and 0 <= arrival_seg_index < len(segments):
                fragment_interval = [
                    points[arrival_seg_index]["t"],
                    points[arrival_seg_index + 1]["t"],
                ]
            else:
                fragment_interval = [
                    points[run["start_index"]]["t"],
                    points[run["end_index"]]["t"],
                ]
            add_violation(
                {
                    "type_code": "ORDER_EARLY",
                    "id_suffix": f"ORDER-EARLY-{cid}",
                    "subject_type": "checkpoint",
                    "subject_id": cid,
                    "segment_index": arrival_seg_index,
                    "segment_key": arrival.get("segment_key", []),
                    "time_interval": fragment_interval,
                    "dwell_interval": [run["start_t"], run["end_t"]],
                    "first_violation_time": arrival["time"]
                    if arrival.get("time") is not None
                    else run["start_t"],
                    "cells": [],
                    "grid_cell_sequence": [],
                    "boundary_cases": [],
                    "actual_sequence": actual_sequence_view,
                    "required_order": required_order,
                    "detail": (
                        f"{cid} 在规定顺序中应晚于前序检查点, 但其合格到达时刻 "
                        f"t={arrival.get('time')} 早于/未等齐前序检查点; "
                        f"实际序列 {[item['cp_id'] for item in actual_sequence_view]} "
                        f"与要求 {required_order} 不符"
                    ),
                    "clause_id": CLAUSE_ORDER_EARLY,
                }
            )
        elif code == "BYPASS_SKIP":
            nearest = _nearest_segment(cp, points)
            add_violation(
                {
                    "type_code": "SKIP_CHECKPOINT",
                    "id_suffix": f"SKIP-{cid}",
                    "subject_type": "checkpoint",
                    "subject_id": cid,
                    "segment_index": nearest["segment_index"],
                    "segment_key": nearest["segment_key"],
                    "time_interval": nearest["time_interval"],
                    "first_violation_time": nearest["time_interval"][0],
                    "cells": [],
                    "grid_cell_sequence": [],
                    "boundary_cases": [],
                    "actual_sequence": actual_sequence_view,
                    "required_order": required_order,
                    "detail": (
                        f"轨迹最近距离 {analysis['min_distance_to_center']} 格 "
                        f"<= 允许半径 {cp['radius']} + 邻近带宽 "
                        f"{params['skip_proximity_band']}, 却无满足连续采样要求的"
                        f"半径内停留, 判定绕行跳过 {cid}"
                    ),
                    "clause_id": CLAUSE_SKIP,
                }
            )
        elif code == "NOT_REACHED":
            nearest = _nearest_segment(cp, points)
            add_violation(
                {
                    "type_code": "MISSING_CHECKPOINT",
                    "id_suffix": f"MISS-{cid}",
                    "subject_type": "checkpoint",
                    "subject_id": cid,
                    "segment_index": nearest["segment_index"],
                    "segment_key": nearest["segment_key"],
                    "time_interval": nearest["time_interval"],
                    "first_violation_time": nearest["time_interval"][0],
                    "cells": [],
                    "grid_cell_sequence": [],
                    "boundary_cases": [],
                    "actual_sequence": actual_sequence_view,
                    "required_order": required_order,
                    "detail": (
                        f"全程轨迹距 {cid} 中心最近 {analysis['min_distance_to_center']} 格, "
                        f"大于判定邻近阈值 {cp['radius'] + params['skip_proximity_band']}, "
                        f"检查点未到达"
                    ),
                    "clause_id": CLAUSE_ORDER,
                }
            )

    # ---- verdict ----
    undecidable_reasons: List[dict] = []
    if not monotonic:
        undecidable_reasons.append(
            {
                "code": "timestamp_non_monotonic",
                "message": "采样时间戳存在逆序, 时间顺序与到达时刻裁决不可靠",
                "anomalies": timestamp_anomalies,
            }
        )
    if undecidable_cps:
        undecidable_reasons.append(
            {
                "code": "insufficient_continuous_sampling",
                "message": (
                    f"检查点 {undecidable_cps} 在半径内缺少至少 "
                    f"{params['min_consecutive_inside']} 个连续采样点, "
                    "无法确认有效通过"
                ),
                "checkpoints": undecidable_cps,
            }
        )
    if undecidable_reasons:
        verdict_code = "UNDECIDABLE"
    elif violations:
        verdict_code = "VIOLATION"
    else:
        verdict_code = "LEGAL"

    # ---- checkpoint output records (rule order) ----
    checkpoint_records = []
    violations_by_cp: Dict[str, List[str]] = {}
    for violation in violations:
        if violation["subject_type"] == "checkpoint":
            violations_by_cp.setdefault(violation["subject_id"], []).append(
                violation["violation_id"]
            )

    for cp in checkpoints:
        cid = cp["cp_id"]
        analysis = cp_analyses[cid]
        code = status_code_by_cp[cid]
        primary = analysis["qualifying_run"]
        if primary is not None:
            arrival = primary["arrival"]
            departure = primary["departure"]
            dwell = {
                "run_start_index": primary["start_index"],
                "run_end_index": primary["end_index"],
                "sample_count": primary["sample_count"],
                "boundary_indices": primary["boundary_indices"],
                "start_t": primary["start_t"],
                "end_t": primary["end_t"],
            }
        else:
            arrival = analysis["overall_arrival"]
            departure = analysis["overall_departure"]
            dwell = None
        checkpoint_records.append(
            {
                "cp_id": cid,
                "label": cp.get("label", cid),
                "order": cp["order"],
                "center": [cp["x"], cp["y"]],
                "radius": cp["radius"],
                "status_code": code,
                "status": STATUS_LABELS[code],
                "passed": code == "PASSED",
                "arrival": arrival,
                "departure": departure,
                "dwell": dwell,
                "dwell_runs": analysis["dwell_runs"],
                "boundary_samples": analysis["boundary_samples"],
                "segment_crossings": analysis["segment_crossings"],
                "min_distance_to_center": analysis["min_distance_to_center"],
                "has_disk_contact": analysis["has_disk_contact"],
                "violation_ids": violations_by_cp.get(cid, []),
            }
        )

    evidence_fragments: Dict[str, dict] = {}
    for violation in violations:
        fragment = violation.pop("evidence_fragment")
        evidence_fragments[fragment["evidence_id"]] = fragment

    public_violations = []
    for violation in violations:
        public_violations.append(
            {
                key: value
                for key, value in violation.items()
                if key not in ("type_code", "id_suffix")
            }
        )

    return {
        "player_id": pid,
        "label": label,
        "sample_count": n_points,
        "segment_count": n_points - 1,
        "timestamp_monotonic": monotonic,
        "timestamp_anomalies": timestamp_anomalies,
        "verdict_code": verdict_code,
        "verdict": VERDICT_LABELS[verdict_code],
        "undecidable_reasons": undecidable_reasons,
        "required_order": required_order,
        "checkpoints": checkpoint_records,
        "segments": [
            {
                "segment_index": seg["segment_index"],
                "seg_key": seg["seg_key"],
                "t_start": seg["t_start"],
                "t_end": seg["t_end"],
                "grid_trace": seg["grid_trace"],
            }
            for seg in segments
        ],
        "violations": public_violations,
        "evidence_fragments": evidence_fragments,
        "cache_stats": cache.stats,
    }


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_spatial_demo(bundle: dict) -> List[dict]:
    grid = bundle["grid"]
    rules = bundle["rules"]
    demo: List[dict] = []

    cell_queries = []
    for cp in rules["checkpoints"]:
        cell_queries.append(
            {"query": "cell_at_integer_coordinate", "args": {"x": cp["x"], "y": cp["y"]},
             "result": query_cell(grid, cp["x"], cp["y"])}
        )
    for zone in bundle["terrain_meta"]["zones"]:
        r, c = zone["cells"][0]
        cell_queries.append(
            {"query": "cell_at_integer_coordinate",
             "args": {"x": c, "y": r},
             "result": query_cell(grid, c, r),
             "note": f"禁入区 {zone['zone_id']} 代表格"}
        )
    obstacle_coord = None
    for r in range(grid.rows):
        for c in range(grid.cols):
            if grid.terrain_at_rc(r, c) == "obstacle":
                obstacle_coord = (c, r)
                break
        if obstacle_coord:
            break
    if obstacle_coord:
        x, y = obstacle_coord
        cell_queries.append(
            {"query": "cell_at_integer_coordinate", "args": {"x": x, "y": y},
             "result": query_cell(grid, x, y), "note": "障碍代表格"}
        )
    demo.append({"kind": "cell_query", "items": cell_queries})

    radius_queries = []
    for cp in rules["checkpoints"]:
        cells = query_cells_within_radius(grid, cp["x"], cp["y"], cp["radius"])
        radius_queries.append(
            {
                "query": "cells_within_radius",
                "args": {"x": cp["x"], "y": cp["y"], "radius": cp["radius"]},
                "cell_count": len(cells),
                "cells": [[cell["r"], cell["c"]] for cell in cells],
                "detailed": cells,
            }
        )
    demo.append({"kind": "radius_query", "items": radius_queries})

    error_probes = []
    try:
        query_cell(grid, grid.cols + 5, 0)
    except Exception as exc:  # ParaError expected
        error_probes.append(
            {"query": f"cell_at({grid.cols + 5},0)", "raised": exc.to_dict()}
        )
    try:
        query_cells_within_radius(grid, 0, 0, 0)
    except Exception as exc:
        error_probes.append({"query": "cells_within_radius(0,0,0)", "raised": exc.to_dict()})
    demo.append({"kind": "error_probe", "items": error_probes})
    return demo


def audit_bundle(bundle: dict) -> dict:
    grid = bundle["grid"]
    rules = bundle["rules"]
    zone_clause = {
        zone["zone_id"]: zone.get("clause_id")
        for zone in bundle["terrain_meta"]["zones"]
        if zone.get("clause_id")
    }

    players = sorted(bundle["players"], key=lambda player: player["player_id"])
    player_results: List[dict] = []
    all_violations: List[dict] = []
    all_evidence: Dict[str, dict] = {}

    for player in players:
        result = audit_player(player, grid, rules, zone_clause=zone_clause)
        player_results.append(result)
        for violation in result["violations"]:
            all_violations.append(violation)
        all_evidence.update(result["evidence_fragments"])

    all_violations.sort(
        key=lambda v: (v["player_id"], _time_key(v.get("first_violation_time")))
    )

    input_files = {}
    for name in ("terrain.json", "rules.json", "tracks.json"):
        path = os.path.join(bundle["data_dir"], name)
        input_files[name] = {"path": path, "sha256": _sha256_file(path)}

    return {
        "tool": KERNEL_NAME,
        "format": RESULT_FORMAT,
        "kernel_version": __version__,
        "seed": bundle["tracks_obj"].get("seed"),
        "boundary_rules": rules["boundary_rules"],
        "input_files": input_files,
        "terrain_summary": {
            "rows": bundle["terrain_meta"]["rows"],
            "cols": bundle["terrain_meta"]["cols"],
            "cell_counts": bundle["terrain_meta"]["cell_counts"],
            "zones": [
                {"zone_id": z["zone_id"], "label": z["label"],
                 "clause_id": z["clause_id"], "cell_count": len(z["cells"])}
                for z in bundle["terrain_meta"]["zones"]
            ],
            "required_order": rules["required_order"],
        },
        "spatial_query_demo": build_spatial_demo(bundle),
        "players": player_results,
        "violations": all_violations,
        "evidence_fragments": all_evidence,
    }
