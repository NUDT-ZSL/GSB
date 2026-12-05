"""把解析结果导出为可逐条复核的 CSV 清单与控制台摘要。"""
from __future__ import annotations

import csv
import os
from typing import Any, Dict, List

from .conflicts import CONFLICT_TYPE_LABEL
from .util import dump_json


def _write_csv(path: str, fieldnames: List[str], rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def timetable_csv_rows(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for row in result["timetable"]:
        chain = row["chain"]
        versions = []
        if chain["gobo"]["status"] == "resolved":
            versions.append(f"gobo={chain['gobo'].get('version')}")
        if chain["material"]["status"] == "resolved":
            versions.append(f"material={chain['material'].get('version')}")
        fixture_versions = ",".join(
            f"{n['ref']}:{n.get('version') or 'ok'}"
            for n in chain["fixtures"] if n["status"] == "resolved"
        )
        missing_levels = sorted({i["level"] for i in chain["issues"] if i["kind"] == "missing_ref"})
        ambiguous_levels = sorted({i["level"] for i in chain["issues"] if i["kind"] == "ambiguous_ref"})
        rows.append({
            "cue_id": row["cue_id"],
            "name": row["name"],
            "order": row["order"] + 1,
            "time_source": row["time_source"],
            "t_cs": row["t_cs"],
            "timecode": row["timecode"],
            "t_seconds": round(row["t_cs"] / 100.0, 2),
            "cue_state": row["cue_state"],
            "pose_state": row["pose_state"],
            "bpm": row["time_detail"].get("bpm", ""),
            "beat": row["time_detail"].get("beat", ""),
            "beat_offset_ms": row["time_detail"].get("beat_offset_ms", ""),
            "duration_s": row["duration_s"],
            "fade_in_s": row["fade_in_s"],
            "fade_out_s": row["fade_out_s"],
            "fixture_refs": ";".join(row["fixture_refs"]),
            "gobo_ref": row["gobo_ref"] or "",
            "resolved_versions": ";".join(versions + ([f"fixtures[{fixture_versions}]"] if fixture_versions else [])),
            "missing_levels": ";".join(missing_levels),
            "ambiguous_levels": ";".join(ambiguous_levels),
            "conflict_count": row["conflict_count"],
        })
    return rows


def ref_issue_csv_rows(issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for issue in issues:
        candidates = issue.get("candidates", [])
        candidate_text = " | ".join(
            f"{c.get('fixture_id') or c.get('index')}"
            f"@{c.get('version') or c.get('name')}"
            f"[{c.get('status') or c.get('type')}]"
            for c in candidates
        )
        rows.append({
            "kind": issue["kind"],
            "cue_id": issue["cue_id"],
            "cue_name": issue["cue_name"],
            "level": issue["level"],
            "ref": issue["ref"],
            "candidate_count": len(candidates),
            "candidates": candidate_text,
            "detail": issue.get("detail", ""),
        })
    return rows


def param_issue_csv_rows(issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "cue_id": i["cue_id"], "cue_name": i["cue_name"],
            "fixture_id": i["fixture_id"], "field": i["field"],
            "reason": i["reason"], "locator": i["locator"],
        }
        for i in issues
    ]


def conflict_csv_rows(conflicts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for c in conflicts:
        basis_value = ""
        if c["conflict_type"] == "same_time_occupancy":
            basis_value = f"at_cs={c.get('at_cs')}"
        elif c["conflict_type"] == "adjacent_too_close":
            basis_value = (
                f"interval_cs={c.get('interval_cs')} ({c.get('interval_ms')}ms) < "
                f"required_min_cs={c.get('required_min_cs')} ({c.get('required_min_ms')}ms)"
            )
        else:
            wa = c.get("window_a") or {}
            wb = c.get("window_b") or {}
            basis_value = (
                f"overlap_cs={c.get('overlap_cs')} ({c.get('overlap_ms')}ms); "
                f"window_a={wa.get('kind')}[{wa.get('start_cs')},{wa.get('end_cs')}); "
                f"window_b={wb.get('kind')}[{wb.get('start_cs')},{wb.get('end_cs')}]"
            )
        rows.append({
            "conflict_type": c["conflict_type"],
            "type_label": c.get("conflict_type_label", CONFLICT_TYPE_LABEL.get(c["conflict_type"], "")),
            "cue_ids": ";".join(c["cue_ids"]),
            "cue_names": " | ".join(f"{k}={v}" for k, v in c.get("cue_names", {}).items()),
            "fixture_id": c["fixture_id"],
            "basis_value": basis_value,
            "basis": c.get("basis", ""),
        })
    return rows


def pose_csv_rows(samples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for s in samples:
        d = s["direction_unit"]
        rows.append({
            "sample_cs": s["sample_cs"],
            "sample_timecode": _safe_hms(s["sample_cs"]),
            "cue_id": s["cue_id"],
            "fixture_id": s["fixture_id"],
            "pos_x": s["position"]["x"], "pos_y": s["position"]["y"], "pos_z": s["position"]["z"],
            "target_x": s["target"]["x"], "target_y": s["target"]["y"], "target_z": s["target"]["z"],
            "azimuth_deg": round(s["azimuth_deg"], 6),
            "elevation_deg": round(s["elevation_deg"], 6),
            "dir_x": round(d["x"], 9), "dir_y": round(d["y"], 9), "dir_z": round(d["z"], 9),
            "distance_m": round(s["distance_m"], 6),
            "beam_angle_deg": s.get("beam_angle_deg", ""),
        })
    return rows


def _safe_hms(t_cs: int) -> str:
    from .util import cs_to_hms

    return cs_to_hms(t_cs)


def write_all_reports(result: Dict[str, Any], out_dir: str) -> Dict[str, str]:
    """写出全部 CSV 与结果 JSON，返回路径映射。"""
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "timetable_csv": os.path.join(out_dir, "timetable.csv"),
        "missing_refs_csv": os.path.join(out_dir, "missing_refs.csv"),
        "ambiguous_refs_csv": os.path.join(out_dir, "ambiguous_refs.csv"),
        "param_issues_csv": os.path.join(out_dir, "param_issues.csv"),
        "conflicts_csv": os.path.join(out_dir, "conflicts.csv"),
        "pose_samples_csv": os.path.join(out_dir, "pose_samples.csv"),
        "result_json": os.path.join(out_dir, "parse_result.json"),
    }
    _write_csv(paths["timetable_csv"],
               ["cue_id", "name", "order", "time_source", "t_cs", "timecode", "t_seconds",
                "cue_state", "pose_state", "bpm", "beat", "beat_offset_ms", "duration_s",
                "fade_in_s", "fade_out_s", "fixture_refs", "gobo_ref", "resolved_versions",
                "missing_levels", "ambiguous_levels", "conflict_count"],
               timetable_csv_rows(result))
    _write_csv(paths["missing_refs_csv"],
               ["kind", "cue_id", "cue_name", "level", "ref", "candidate_count",
                "candidates", "detail"],
               ref_issue_csv_rows(result["missing_refs"]))
    _write_csv(paths["ambiguous_refs_csv"],
               ["kind", "cue_id", "cue_name", "level", "ref", "candidate_count",
                "candidates", "detail"],
               ref_issue_csv_rows(result["ambiguous_refs"]))
    _write_csv(paths["param_issues_csv"],
               ["cue_id", "cue_name", "fixture_id", "field", "reason", "locator"],
               param_issue_csv_rows(result["param_issues"]))
    _write_csv(paths["conflicts_csv"],
               ["conflict_type", "type_label", "cue_ids", "cue_names", "fixture_id",
                "basis_value", "basis"],
               conflict_csv_rows(result["conflicts"]))
    _write_csv(paths["pose_samples_csv"],
               ["sample_cs", "sample_timecode", "cue_id", "fixture_id",
                "pos_x", "pos_y", "pos_z", "target_x", "target_y", "target_z",
                "azimuth_deg", "elevation_deg", "dir_x", "dir_y", "dir_z",
                "distance_m", "beam_angle_deg"],
               pose_csv_rows(result["pose_samples"]))
    dump_json(paths["result_json"], result)
    return paths


def console_summary(result: Dict[str, Any]) -> str:
    stats = result["stats"]
    lines = [
        "=" * 72,
        "GSB 灯光 cue 解析摘要（统一时间基 1/100 秒）",
        "-" * 72,
        f"cue 总数 {stats['cue_total']}：可执行 {stats['cue_executable']} / "
        f"断链 {stats['cue_broken']} / 歧义 {stats['cue_ambiguous']}；"
        f"姿态缺参 cue {stats['cue_pose_missing_params']}",
        f"引用问题：缺失 {stats['missing_ref_count']} 条，歧义 {stats['ambiguous_ref_count']} 条；"
        f"缺参记录 {stats['param_issue_count']} 条",
        f"冲突 {stats['conflict_total']} 条：同刻争用 {stats['conflict_same_time']} / "
        f"间隔过短 {stats['conflict_adjacent']} / 淡窗重叠 {stats['conflict_fade_overlap']}",
        f"姿态采样点 {stats['pose_sample_count']} 条（步长 {stats['sample_step_cs']}cs），"
        f"被占用灯具 {stats['occupied_fixture_count']} 盏",
        "-" * 72,
        "逐 cue 时刻表：",
    ]
    marker = {"executable": "[OK] ", "broken": "[断链]", "ambiguous": "[歧义]"}
    for row in result["timetable"]:
        lines.append(
            f"  {row['cue_id']} {row['timecode']} t={row['t_cs']:>5}cs "
            f"{marker.get(row['cue_state'], '[?]')} {row['name']:<16} "
            f"fx={','.join(row['fixture_refs']) or '-':<10} gobo={row['gobo_ref'] or '-'}"
            f" 冲突x{row['conflict_count']}"
        )
    lines.append("=" * 72)
    return "\n".join(lines)
