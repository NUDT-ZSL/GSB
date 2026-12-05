"""全量解析管线：三份台账 -> 统一时刻表、引用清单、姿态采样、冲突列表。

``build_cue_row`` 暴露单 cue 解析，供增量模块只重解析依赖闭包；
``analyze_project`` 是全量入口。
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Tuple

from .conflicts import detect_conflicts
from .pose import compute_pose, missing_coordinate_fields, resolve_aim_target
from .registry import Registry, resolve_cue_chain
from .timebase import cue_time_detail, cue_time_cs, seconds_to_cs
from .util import cs_to_hms

RESULT_SCHEMA = "lightcue.parse_result/v1"
DEFAULT_SAMPLE_STEP_CS = 50


def build_sample_times(rows: List[Dict[str, Any]], step_cs: int) -> List[int]:
    """采样时刻 = 固定步长网格 ∪ 每条 cue 的起点（cs）。"""
    max_end = 0
    for row in rows:
        max_end = max(max_end, int(row["t_cs"]) + int(row["duration_cs"]))
    return sample_schedule_from_times(
        [int(r["t_cs"]) for r in rows],
        [int(r["duration_cs"]) for r in rows],
        step_cs,
        max_end,
    )


def sample_schedule_from_docs(cues_doc: Dict[str, Any], step_cs: int) -> List[int]:
    """仅做时间换算即可得到采样网格（增量合并时使用）。"""
    default_bpm = float(cues_doc.get("default_bpm", 120.0))
    starts: List[int] = []
    durations: List[int] = []
    max_end = 0
    for cue in cues_doc.get("cues", []):
        t_cs = cue_time_cs(cue, default_bpm)
        dur = seconds_to_cs(cue.get("duration_s", 0))
        starts.append(t_cs)
        durations.append(dur)
        max_end = max(max_end, t_cs + dur)
    return sample_schedule_from_times(starts, durations, step_cs, max_end)


def sample_schedule_from_times(starts: List[int], durations: List[int],
                               step_cs: int, max_end: int) -> List[int]:
    times = set(range(0, max_end + 1, max(1, int(step_cs))))
    times.update(int(t) for t in starts)
    return sorted(times)


def _param_issue(cue: Dict[str, Any], fixture: Dict[str, Any],
                  field: str, reason: str) -> Dict[str, Any]:
    return {
        "kind": "missing_parameter",
        "cue_id": cue["cue_id"],
        "cue_name": cue.get("name", cue["cue_id"]),
        "fixture_id": fixture["fixture_id"],
        "field": field,
        "reason": reason,
        "locator": f"fixtures.json#fixtures[fixture_id={fixture['fixture_id']}].{field}",
        "cue_locator": f"cues.json#cues[cue_id={cue['cue_id']}]",
    }


def build_cue_row(cue: Dict[str, Any], order: int, registry: Registry,
                  default_bpm: float) -> Dict[str, Any]:
    """解析单条 cue：时间基换算 + 引用链 + 缺参检查，返回行与派生记录。"""
    detail = cue_time_detail(cue, default_bpm)
    t_cs = int(detail["t_cs"])
    duration_cs = seconds_to_cs(cue.get("duration_s", 0))
    fade_in_cs = seconds_to_cs(cue.get("fade_in_s", 0))
    fade_out_cs = seconds_to_cs(cue.get("fade_out_s", 0))

    chain = resolve_cue_chain(cue, registry)
    missing_refs = [i for i in chain["issues"] if i["kind"] == "missing_ref"]
    ambiguous_refs = [i for i in chain["issues"] if i["kind"] == "ambiguous_ref"]
    param_issues: List[Dict[str, Any]] = []

    resolved_fixture_ids: List[str] = []
    pose_ok = True
    for fixture in chain["resolved_fixtures"]:
        fid = str(fixture["fixture_id"])
        resolved_fixture_ids.append(fid)
        missing_fields = missing_coordinate_fields(fixture)
        if missing_fields:
            pose_ok = False
            for field in missing_fields:
                param_issues.append(
                    _param_issue(
                        cue, fixture, field,
                        f"灯具 {fid} 缺少坐标字段 {field}，无法计算姿态",
                    )
                )
            continue
        if resolve_aim_target(cue, fixture) is None:
            pose_ok = False
            param_issues.append(
                _param_issue(
                    cue, fixture, "beam.aim_target",
                    f"灯具 {fid} 与 cue {cue['cue_id']} 均未提供瞄准目标",
                )
            )

    row = {
        "cue_id": cue["cue_id"],
        "name": cue.get("name", cue["cue_id"]),
        "order": order,
        "time_source": detail["time_source"],
        "t_cs": t_cs,
        "timecode": cs_to_hms(t_cs),
        "time_detail": detail,
        "duration_s": cue.get("duration_s", 0),
        "fade_in_s": cue.get("fade_in_s", 0),
        "fade_out_s": cue.get("fade_out_s", 0),
        "duration_cs": duration_cs,
        "fade_in_cs": fade_in_cs,
        "fade_out_cs": fade_out_cs,
        "cue_state": chain["cue_state"],
        "has_missing": chain["has_missing"],
        "has_ambiguous": chain["has_ambiguous"],
        "pose_state": "ok" if pose_ok else "missing_params",
        "fixture_refs": [str(ref) for ref in cue.get("fixture_refs", []) or []],
        "gobo_ref": cue.get("gobo_ref"),
        "chain": chain,
        "resolved_fixture_ids": resolved_fixture_ids,
        "conflict_count": 0,
    }
    occupancy = {
        "cue_id": cue["cue_id"],
        "cue_name": row["name"],
        "t_cs": t_cs,
        "duration_cs": duration_cs,
        "fade_in_cs": fade_in_cs,
        "fade_out_cs": fade_out_cs,
        "fixture_ids": resolved_fixture_ids,
    }
    return {
        "row": row,
        "occupancy": occupancy,
        "missing_refs": missing_refs,
        "ambiguous_refs": ambiguous_refs,
        "param_issues": param_issues,
    }


def sample_poses_for_rows(rows: List[Dict[str, Any]], sample_times: List[int],
                          registry: Registry,
                          cue_by_id: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """对给定行集合在采样时刻上计算姿态（NumPy）。"""
    samples: List[Dict[str, Any]] = []
    row_by_id = {r["cue_id"]: r for r in rows}
    for sample_cs in sample_times:
        for row in rows:
            t0 = int(row["t_cs"])
            t1 = t0 + int(row["duration_cs"])
            if not (t0 <= sample_cs <= t1):
                continue
            cue = cue_by_id[row["cue_id"]]
            for fixture in row["chain"]["resolved_fixtures"]:
                fid = str(fixture["fixture_id"])
                if missing_coordinate_fields(fixture):
                    continue
                target = resolve_aim_target(cue, fixture)
                if target is None:
                    continue
                pose = compute_pose(fixture["position"], target)
                samples.append(
                    {
                        "sample_cs": int(sample_cs),
                        "cue_id": row["cue_id"],
                        "fixture_id": fid,
                        "position": {
                            "x": float(fixture["position"]["x"]),
                            "y": float(fixture["position"]["y"]),
                            "z": float(fixture["position"]["z"]),
                        },
                        "target": {
                            "x": float(target["x"]),
                            "y": float(target["y"]),
                            "z": float(target["z"]),
                        },
                        "azimuth_deg": pose["azimuth_deg"],
                        "elevation_deg": pose["elevation_deg"],
                        "direction_unit": pose["direction_unit"],
                        "distance_m": pose["distance_m"],
                        "beam_angle_deg": (fixture.get("beam") or {}).get("beam_angle_deg"),
                    }
                )
    samples.sort(key=lambda s: (s["sample_cs"], s["cue_id"], s["fixture_id"]))
    return samples


def compute_stats(rows: List[Dict[str, Any]], missing_refs: List[Dict[str, Any]],
                  ambiguous_refs: List[Dict[str, Any]],
                  param_issues: List[Dict[str, Any]],
                  conflicts: List[Dict[str, Any]],
                  pose_samples: List[Dict[str, Any]],
                  sample_step_cs: int) -> Dict[str, Any]:
    return {
        "cue_total": len(rows),
        "cue_executable": sum(1 for r in rows if r["cue_state"] == "executable"),
        "cue_broken": sum(1 for r in rows if r["cue_state"] == "broken"),
        "cue_ambiguous": sum(1 for r in rows if r["cue_state"] == "ambiguous"),
        "cue_pose_missing_params": sum(1 for r in rows if r["pose_state"] != "ok"),
        "missing_ref_count": len(missing_refs),
        "ambiguous_ref_count": len(ambiguous_refs),
        "param_issue_count": len(param_issues),
        "conflict_total": len(conflicts),
        "conflict_same_time": sum(
            1 for c in conflicts if c["conflict_type"] == "same_time_occupancy"),
        "conflict_adjacent": sum(
            1 for c in conflicts if c["conflict_type"] == "adjacent_too_close"),
        "conflict_fade_overlap": sum(
            1 for c in conflicts if c["conflict_type"] == "fade_overlap"),
        "pose_sample_count": len(pose_samples),
        "sample_step_cs": int(sample_step_cs),
        "occupied_fixture_count": len(
            {fid for row in rows for fid in row["resolved_fixture_ids"]}),
    }


def analyze_project(
    cues_doc: Dict[str, Any],
    fixtures_doc: Dict[str, Any],
    assets_doc: Dict[str, Any],
    sample_step_cs: int = DEFAULT_SAMPLE_STEP_CS,
) -> Dict[str, Any]:
    """执行一次完整解析，返回可序列化的结果字典。"""
    registry = Registry(fixtures_doc, assets_doc)
    default_bpm = float(cues_doc.get("default_bpm", 120.0))
    cues = cues_doc.get("cues", [])
    cue_by_id = {cue["cue_id"]: cue for cue in cues}

    rows: List[Dict[str, Any]] = []
    occupancies: List[Dict[str, Any]] = []
    missing_refs: List[Dict[str, Any]] = []
    ambiguous_refs: List[Dict[str, Any]] = []
    param_issues: List[Dict[str, Any]] = []

    for order, cue in enumerate(cues):
        built = build_cue_row(cue, order, registry, default_bpm)
        rows.append(built["row"])
        occupancies.append(built["occupancy"])
        missing_refs.extend(built["missing_refs"])
        ambiguous_refs.extend(built["ambiguous_refs"])
        param_issues.extend(built["param_issues"])

    conflicts = detect_conflicts(occupancies, registry.fixtures_by_id)
    apply_conflict_counts(rows, conflicts)

    sample_times = build_sample_times(rows, sample_step_cs)
    pose_samples = sample_poses_for_rows(rows, sample_times, registry, cue_by_id)

    return {
        "schema": RESULT_SCHEMA,
        "time_base": {
            "unit": "centisecond",
            "cs_per_second": 100,
            "conversion": "beat: beat*60000/bpm + offset_ms -> ms; /10 -> cs, ROUND_HALF_UP; "
            "absolute: seconds*100 -> cs, ROUND_HALF_UP",
        },
        "sample_step_cs": int(sample_step_cs),
        "sample_times": sample_times,
        "timetable": rows,
        "missing_refs": missing_refs,
        "ambiguous_refs": ambiguous_refs,
        "param_issues": param_issues,
        "conflicts": conflicts,
        "pose_samples": pose_samples,
        "stats": compute_stats(rows, missing_refs, ambiguous_refs, param_issues,
                               conflicts, pose_samples, sample_step_cs),
    }


def apply_conflict_counts(rows: List[Dict[str, Any]],
                          conflicts: List[Dict[str, Any]]) -> None:
    index: Dict[str, int] = {}
    for record in conflicts:
        for cue_id in record["cue_ids"]:
            index[cue_id] = index.get(cue_id, 0) + 1
    for row in rows:
        row["conflict_count"] = index.get(row["cue_id"], 0)


def clone_result(result: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(result)
