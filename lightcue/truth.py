"""独立真值 oracle（生成 ``truth.json`` 并用於验收比对）。

与解析侧 ``timebase.py`` / ``pose.py`` / ``analyzer.py`` 刻意分开实现：
* 时间换算用 ``fractions.Fraction`` 做精确有理运算 + 手算半入；
* 姿态用标准库 ``math``（atan2/asin/sqrt）而非 NumPy；
* 引用解析与三类冲突按同一书面规则重新实现，输出规范化签名。

这样 ``verify`` 对解析结果与真值清单的逐项比对才构成真正的独立核对，
而不是同一套代码的自我复述。
"""
from __future__ import annotations

import math
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

from .util import cs_to_hms

TRUTH_SCHEMA = "lightcue.truth/v1"


# ---------------------------------------------------------------------------
# 独立时间换算（手算参考）
# ---------------------------------------------------------------------------

def _half_up(value: Fraction) -> int:
    """非负有理数四舍五入到整数（ROUND_HALF_UP）。"""
    return math.floor(value + Fraction(1, 2))


def _timecode_seconds(text: str) -> Fraction:
    parts = str(text).strip().split(":")
    nums = [Fraction(p) for p in parts]
    if len(nums) == 2:
        minutes, seconds = nums
        hours = Fraction(0)
    elif len(nums) == 3:
        hours, minutes, seconds = nums
    else:
        raise ValueError(text)
    return hours * 3600 + minutes * 60 + seconds


def truth_cue_time(cue: Dict[str, Any], default_bpm: float) -> Dict[str, Any]:
    source = cue.get("time_source", "absolute")
    check: Dict[str, Any] = {"cue_id": cue["cue_id"], "name": cue.get("name", cue["cue_id"]),
                             "source": source}
    if source == "beat":
        bpm = cue.get("bpm", default_bpm)
        beat = cue.get("beat", 0)
        offset_ms = cue.get("beat_offset_ms", 0) or 0
        beat_ms = Fraction(60000) / Fraction(str(bpm))
        total_ms = Fraction(str(beat)) * beat_ms + Fraction(str(offset_ms))
        expected_cs = _half_up(total_ms / 10)
        check.update(
            {
                "formula": "t_cs = round_half_up( beat * (60000/bpm) + beat_offset_ms  / 10 )",
                "inputs": {"bpm": bpm, "beat": beat, "beat_offset_ms": offset_ms},
                "beat_duration_ms": float(beat_ms),
                "raw_time_ms": float(total_ms),
                "raw_time_cs": float(total_ms / 10),
                "expected_cs": expected_cs,
                "expected_timecode": cs_to_hms(expected_cs),
            }
        )
        return check
    if cue.get("absolute_timecode") is not None:
        raw_s = _timecode_seconds(cue["absolute_timecode"])
        origin = cue["absolute_timecode"]
    else:
        raw_s = Fraction(str(cue.get("absolute_time_s", 0)))
        origin = cue.get("absolute_time_s", 0)
    expected_cs = _half_up(raw_s * 100)
    check.update(
        {
            "formula": "t_cs = round_half_up( absolute_seconds * 100 )",
            "inputs": {"absolute": origin},
            "raw_time_s": float(raw_s),
            "raw_time_cs": float(raw_s * 100),
            "expected_cs": expected_cs,
            "expected_timecode": cs_to_hms(expected_cs),
        }
    )
    return check


# ---------------------------------------------------------------------------
# 独立姿态计算（纯 math）
# ---------------------------------------------------------------------------

def pose_independent(position: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, float]:
    dx = float(target["x"]) - float(position["x"])
    dy = float(target["y"]) - float(position["y"])
    dz = float(target["z"]) - float(position["z"])
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    ux, uy, uz = dx / norm, dy / norm, dz / norm
    azimuth = math.degrees(math.atan2(uy, ux)) % 360.0
    elevation = math.degrees(math.asin(max(-1.0, min(1.0, uz))))
    return {
        "azimuth_deg": azimuth,
        "elevation_deg": elevation,
        "direction_unit": {"x": ux, "y": uy, "z": uz},
    }


# ---------------------------------------------------------------------------
# 独立引用解析
# ---------------------------------------------------------------------------

def _build_maps(docs: Tuple[Dict[str, Any], Dict[str, Any]]):
    fixtures_doc, assets_doc = docs
    fixtures: Dict[str, List[Dict[str, Any]]] = {}
    for item in fixtures_doc.get("fixtures", []):
        fixtures.setdefault(str(item["fixture_id"]), []).append(item)
    assets: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for item in assets_doc.get("assets", []):
        assets.setdefault((str(item.get("type")), str(item.get("index"))), []).append(item)
    return fixtures, assets


def _candidate_ids(entries: List[Dict[str, Any]], level: str) -> List[str]:
    if level == "fixture":
        return [f"{e.get('fixture_id')}@{e.get('name')}" for e in entries]
    return [f"{e.get('index')}:{e.get('version')}:{e.get('status')}" for e in entries]


def _resolve_chain(cue: Dict[str, Any], fixtures: Dict[str, List[Dict[str, Any]]],
                   assets: Dict[Tuple[str, str], List[Dict[str, Any]]]):
    missing: List[Dict[str, Any]] = []
    ambiguous: List[Dict[str, Any]] = []
    resolved_fixture_ids: List[str] = []

    for ref in cue.get("fixture_refs", []) or []:
        hits = fixtures.get(str(ref), [])
        if not hits:
            missing.append({"cue_id": cue["cue_id"], "level": "fixture", "ref": str(ref)})
        elif len(hits) > 1:
            ambiguous.append({"cue_id": cue["cue_id"], "level": "fixture", "ref": str(ref),
                              "candidate_ids": _candidate_ids(hits, "fixture")})
        else:
            resolved_fixture_ids.append(str(ref))

    gobo_ref = cue.get("gobo_ref")
    gobo_unique: Optional[Dict[str, Any]] = None
    if gobo_ref is not None:
        hits = assets.get(("gobo", str(gobo_ref)), [])
        if not hits:
            missing.append({"cue_id": cue["cue_id"], "level": "gobo", "ref": str(gobo_ref)})
        elif len(hits) > 1:
            ambiguous.append({"cue_id": cue["cue_id"], "level": "gobo", "ref": str(gobo_ref),
                              "candidate_ids": _candidate_ids(hits, "gobo")})
        else:
            gobo_unique = hits[0]

    if gobo_unique is not None:
        mat_ref = gobo_unique.get("material_ref")
        if mat_ref is None:
            pass
        else:
            hits = assets.get(("material", str(mat_ref)), [])
            if not hits:
                missing.append({"cue_id": cue["cue_id"], "level": "material", "ref": str(mat_ref)})
            elif len(hits) > 1:
                ambiguous.append({"cue_id": cue["cue_id"], "level": "material", "ref": str(mat_ref),
                                  "candidate_ids": _candidate_ids(hits, "material")})

    has_amb = bool(ambiguous)
    has_miss = bool(missing)
    state = "ambiguous" if has_amb else ("broken" if has_miss else "executable")
    return state, missing, ambiguous, resolved_fixture_ids


# ---------------------------------------------------------------------------
# 独立冲突检测（签名输出）
# ---------------------------------------------------------------------------

def _windows(t0: int, dur: int, fi: int, fo: int) -> List[Dict[str, Any]]:
    t1 = t0 + dur
    out = []
    if fi > 0:
        out.append({"kind": "fade_in", "s": t0, "e": t0 + fi})
    if fo > 0 and t1 - fo >= t0:
        out.append({"kind": "fade_out", "s": t1 - fo, "e": t1})
    return out


def truth_conflicts(cues: List[Dict[str, Any]], time_of: Dict[str, int],
                    dur_of: Dict[str, int], fi_of: Dict[str, int], fo_of: Dict[str, int],
                    fixture_ids_of: Dict[str, List[str]],
                    fixtures: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    by_fx: Dict[str, List[str]] = {}
    for cue_id, fids in fixture_ids_of.items():
        for fid in fids:
            by_fx.setdefault(fid, []).append(cue_id)

    records: List[Dict[str, Any]] = []
    for fid, cue_ids in by_fx.items():
        ordered = sorted(cue_ids, key=lambda c: (time_of[c], c))
        min_ms = fixtures.get(fid, [{}])[0].get("min_interval_ms") if fixtures.get(fid) else None
        req = int(round(float(min_ms) / 10.0)) if min_ms is not None else None

        groups: Dict[int, List[str]] = {}
        for cid in ordered:
            groups.setdefault(time_of[cid], []).append(cid)
        for t, group in groups.items():
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = sorted([group[i], group[j]])
                    records.append({"conflict_type": "same_time_occupancy",
                                    "cue_ids": [a, b], "fixture_id": fid,
                                    "values": {"at_cs": t, "interval_cs": 0}})

        for prev, nxt in zip(ordered, ordered[1:]):
            delta = time_of[nxt] - time_of[prev]
            if delta > 0 and req is not None and delta < req:
                records.append({"conflict_type": "adjacent_too_close",
                                "cue_ids": sorted([prev, nxt]), "fixture_id": fid,
                                "values": {"interval_cs": delta, "required_min_cs": req}})

        wins = {cid: _windows(time_of[cid], dur_of[cid], fi_of[cid], fo_of[cid])
                for cid in ordered}
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                a, b = ordered[i], ordered[j]
                for wa in wins[a]:
                    for wb in wins[b]:
                        ov = min(wa["e"], wb["e"]) - max(wa["s"], wb["s"])
                        if ov > 0:
                            records.append({
                                "conflict_type": "fade_overlap",
                                "cue_ids": sorted([a, b]), "fixture_id": fid,
                                "values": {"overlap_cs": ov,
                                           "window_a": f"{wa['kind']}:{wa['s']}-{wa['e']}",
                                           "window_b": f"{wb['kind']}:{wb['s']}-{wb['e']}"}})
    records.sort(key=lambda r: (r["conflict_type"], r["fixture_id"],
                                tuple(r["cue_ids"]), str(r["values"])))
    return records


# ---------------------------------------------------------------------------
# 真值清单总装
# ---------------------------------------------------------------------------

def build_truth(cues_doc: Dict[str, Any], fixtures_doc: Dict[str, Any],
                assets_doc: Dict[str, Any], seed: int,
                sample_step_cs: int = 50) -> Dict[str, Any]:
    default_bpm = float(cues_doc.get("default_bpm", 120.0))
    cues = cues_doc.get("cues", [])
    fixtures_map, assets_map = _build_maps((fixtures_doc, assets_doc))

    hand_checks = [truth_cue_time(cue, default_bpm) for cue in cues]
    time_of = {c["cue_id"]: int(check["expected_cs"]) for c, check in zip(cues, hand_checks)}

    timetable: List[Dict[str, Any]] = []
    missing_refs: List[Dict[str, Any]] = []
    ambiguous_refs: List[Dict[str, Any]] = []
    param_issues: List[Dict[str, Any]] = []
    fixture_ids_of: Dict[str, List[str]] = {}
    dur_of: Dict[str, int] = {}
    fi_of: Dict[str, int] = {}
    fo_of: Dict[str, int] = {}

    for cue in cues:
        cid = cue["cue_id"]
        state, miss, amb, resolved_fids = _resolve_chain(cue, fixtures_map, assets_map)
        missing_refs.extend(miss)
        ambiguous_refs.extend(amb)
        timetable.append({"cue_id": cid, "name": cue.get("name", cid),
                          "t_cs": time_of[cid], "timecode": cs_to_hms(time_of[cid]),
                          "cue_state": state})
        fixture_ids_of[cid] = resolved_fids
        dur_of[cid] = int(round(float(cue.get("duration_s", 0) or 0) * 100))
        fi_of[cid] = int(round(float(cue.get("fade_in_s", 0) or 0) * 100))
        fo_of[cid] = int(round(float(cue.get("fade_out_s", 0) or 0) * 100))

        for fid in resolved_fids:
            fx = fixtures_map[fid][0]
            pos = fx.get("position")
            if pos is None:
                param_issues.append({"cue_id": cid, "fixture_id": fid,
                                     "field": "position"})
                continue
            for axis in ("x", "y", "z"):
                if pos.get(axis) is None:
                    param_issues.append({"cue_id": cid, "fixture_id": fid,
                                         "field": f"position.{axis}"})

    conflicts = truth_conflicts(cues, time_of, dur_of, fi_of, fo_of,
                                fixture_ids_of, fixtures_map)

    # 独立采样姿态（采样时刻构造规则与解析侧一致：网格 ∪ cue 起点）
    max_end = max((time_of[c["cue_id"]] + dur_of[c["cue_id"]] for c in cues), default=0)
    sample_times = set(range(0, max_end + 1, max(1, sample_step_cs)))
    sample_times.update(time_of.values())
    sample_times = sorted(sample_times)

    cue_by_id = {c["cue_id"]: c for c in cues}
    pose_samples: List[Dict[str, Any]] = []
    for sample_cs in sample_times:
        for cue in cues:
            cid = cue["cue_id"]
            t0 = time_of[cid]
            t1 = t0 + dur_of[cid]
            if not (t0 <= sample_cs <= t1):
                continue
            for fid in fixture_ids_of[cid]:
                fx = fixtures_map[fid][0]
                pos = fx.get("position")
                if pos is None:
                    continue
                overrides = cue.get("aim_overrides") or {}
                target = overrides.get(fid) or cue.get("aim_target") or (fx.get("beam") or {}).get("aim_target")
                if target is None:
                    continue
                pose = pose_independent(pos, target)
                pose_samples.append({"sample_cs": sample_cs, "cue_id": cid,
                                     "fixture_id": fid, **pose})
    pose_samples.sort(key=lambda s: (s["sample_cs"], s["cue_id"], s["fixture_id"]))

    return {
        "schema": TRUTH_SCHEMA,
        "seed": seed,
        "conventions": {
            "time_base": "centisecond (1/100 s integer ticks)",
            "rounding": "ROUND_HALF_UP",
            "axes": {"x": "stage-right", "y": "toward-audience", "z": "up"},
            "azimuth": "degrees atan2(dy,dx) mod 360",
            "elevation": "degrees asin(dz/|d|)",
        },
        "hand_time_checks": hand_checks,
        "timetable": timetable,
        "missing_refs": missing_refs,
        "ambiguous_refs": ambiguous_refs,
        "param_issues": param_issues,
        "conflicts": conflicts,
        "pose_samples": pose_samples,
        "stats": {
            "cue_total": len(cues),
            "missing_ref_count": len(missing_refs),
            "ambiguous_ref_count": len(ambiguous_refs),
            "param_issue_count": len(param_issues),
            "conflict_total": len(conflicts),
            "pose_sample_count": len(pose_samples),
            "sample_step_cs": sample_step_cs,
        },
    }
