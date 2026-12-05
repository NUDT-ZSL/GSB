"""验收核对：解析结果 vs 固定种子真值清单 + 独立姿态复算。"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from .analyzer import analyze_project
from .truth import build_truth, pose_independent
from .util import dump_json, load_json

POSE_TOL = 1e-8


def _conflict_signature(record: Dict[str, Any]) -> Tuple[Any, ...]:
    ctype = record["conflict_type"]
    base = (ctype, record["fixture_id"], tuple(sorted(record["cue_ids"])))
    if ctype == "same_time_occupancy":
        return base + (int(record.get("at_cs", -1)),)
    if ctype == "adjacent_too_close":
        return base + (int(record["interval_cs"]), int(record["required_min_cs"]))
    wa = record.get("window_a") or {}
    wb = record.get("window_b") or {}
    wa_s = f"{wa.get('kind')}:{wa.get('start_cs')}-{wa.get('end_cs')}"
    wb_s = f"{wb.get('kind')}:{wb.get('start_cs')}-{wb.get('end_cs')}"
    return base + (int(record["overlap_cs"]), wa_s, wb_s)


def _truth_conflict_signature(record: Dict[str, Any]) -> Tuple[Any, ...]:
    values = record["values"]
    base = (record["conflict_type"], record["fixture_id"], tuple(sorted(record["cue_ids"])))
    if record["conflict_type"] == "same_time_occupancy":
        return base + (int(values["at_cs"]),)
    if record["conflict_type"] == "adjacent_too_close":
        return base + (int(values["interval_cs"]), int(values["required_min_cs"]))
    return base + (int(values["overlap_cs"]), values["window_a"], values["window_b"])


def _multiset_diff(actual: List[Any], expected: List[Any]) -> Dict[str, Any]:
    """顺序无关的多重集比对，返回缺失/多余条目。"""
    from collections import Counter

    ca, ce = Counter(actual), Counter(expected)
    missing = list((ce - ca).elements())
    extra = list((ca - ce).elements())
    return {"match": not missing and not extra, "missing": missing, "extra": extra}


def verify_result(result: Dict[str, Any], truth: Dict[str, Any],
                  cues_doc: Dict[str, Any], fixtures_doc: Dict[str, Any],
                  assets_doc: Dict[str, Any]) -> Dict[str, Any]:
    errors: List[str] = []

    # 0) 真值清单可由同一输入独立重算（防止真值文件与样本不一致）
    oracle = build_truth(cues_doc, fixtures_doc, assets_doc,
                         seed=truth.get("seed", 0),
                         sample_step_cs=result.get("sample_step_cs", 50))
    oracle_time_match = all(
        c["expected_cs"] == t["t_cs"]
        for c, t in zip(oracle["hand_time_checks"], oracle["timetable"])
    )
    if not oracle_time_match:
        errors.append("独立 oracle 内部时间换算不一致")

    # 1) 逐 cue 时间基与状态
    truth_by_id = {t["cue_id"]: t for t in truth["timetable"]}
    time_checks = []
    for row in result["timetable"]:
        expected = truth_by_id.get(row["cue_id"])
        if expected is None:
            errors.append(f"真值缺少 cue {row['cue_id']}")
            continue
        t_match = row["t_cs"] == expected["t_cs"]
        state_match = row["cue_state"] == expected["cue_state"]
        hand = next((h for h in truth["hand_time_checks"]
                     if h["cue_id"] == row["cue_id"]), None)
        hand_match = hand is not None and hand["expected_cs"] == row["t_cs"]
        if not t_match:
            errors.append(
                f"[{row['cue_id']}] 时刻不一致: 解析={row['t_cs']}cs 真值={expected['t_cs']}cs"
            )
        if not state_match:
            errors.append(
                f"[{row['cue_id']}] 状态不一致: 解析={row['cue_state']} 真值={expected['cue_state']}"
            )
        if not hand_match:
            errors.append(f"[{row['cue_id']}] 与手算检查值不一致")
        time_checks.append({
            "cue_id": row["cue_id"], "name": row["name"],
            "parser_cs": row["t_cs"], "truth_cs": expected["t_cs"],
            "hand_cs": hand["expected_cs"] if hand else None,
            "time_match": t_match and hand_match,
            "state_match": state_match,
            "parser_state": row["cue_state"], "truth_state": expected["cue_state"],
            "formula": hand["formula"] if hand else None,
        })

    # 2) 缺失/歧义引用清单（键多重集）
    actual_missing_keys = [
        (i["cue_id"], i["level"], str(i["ref"])) for i in result["missing_refs"]
    ]
    truth_missing_keys = [
        (i["cue_id"], i["level"], str(i["ref"])) for i in truth["missing_refs"]
    ]
    missing_cmp = _multiset_diff(actual_missing_keys, truth_missing_keys)
    if not missing_cmp["match"]:
        errors.append(f"缺失引用清单不一致: missing={missing_cmp['missing']} extra={missing_cmp['extra']}")

    actual_amb_keys = [
        (i["cue_id"], i["level"], str(i["ref"]), len(i.get("candidates", [])))
        for i in result["ambiguous_refs"]
    ]
    truth_amb_keys = [
        (i["cue_id"], i["level"], str(i["ref"]), len(i.get("candidate_ids", [])))
        for i in truth["ambiguous_refs"]
    ]
    amb_cmp = _multiset_diff(actual_amb_keys, truth_amb_keys)
    if not amb_cmp["match"]:
        errors.append(f"歧义引用清单不一致: {amb_cmp}")

    # 3) 缺参记录
    actual_param_keys = [
        (i["cue_id"], i["fixture_id"], i["field"]) for i in result["param_issues"]
    ]
    truth_param_keys = [
        (i["cue_id"], i["fixture_id"], i["field"]) for i in truth["param_issues"]
    ]
    param_cmp = _multiset_diff(actual_param_keys, truth_param_keys)
    if not param_cmp["match"]:
        errors.append(f"缺参记录不一致: {param_cmp}")

    # 4) 冲突清单（签名多重集）
    actual_conf_sigs = [_conflict_signature(c) for c in result["conflicts"]]
    truth_conf_sigs = [_truth_conflict_signature(c) for c in truth["conflicts"]]
    conflict_cmp = _multiset_diff(actual_conf_sigs, truth_conf_sigs)
    if not conflict_cmp["match"]:
        errors.append(f"冲突清单不一致: missing={conflict_cmp['missing']} extra={conflict_cmp['extra']}")

    # 5) 姿态采样：逐点与纯 math 独立复算比对
    truth_pose_index = {
        (s["sample_cs"], s["cue_id"], s["fixture_id"]): s for s in truth["pose_samples"]
    }
    pose_checks = []
    max_abs_diff = 0.0
    pose_mismatch = []
    cues_by_id = {c["cue_id"]: c for c in cues_doc["cues"]}
    fixtures_by_id: Dict[str, List[Dict[str, Any]]] = {}
    for fx in fixtures_doc.get("fixtures", []):
        fixtures_by_id.setdefault(str(fx["fixture_id"]), []).append(fx)

    for sample in result["pose_samples"]:
        key = (sample["sample_cs"], sample["cue_id"], sample["fixture_id"])
        expected_pose = truth_pose_index.get(key)
        if expected_pose is None:
            pose_mismatch.append({"key": key, "problem": "真值中无此采样点"})
            continue
        diffs = [
            abs(sample["azimuth_deg"] - expected_pose["azimuth_deg"]),
            abs(sample["elevation_deg"] - expected_pose["elevation_deg"]),
            abs(sample["direction_unit"]["x"] - expected_pose["direction_unit"]["x"]),
            abs(sample["direction_unit"]["y"] - expected_pose["direction_unit"]["y"]),
            abs(sample["direction_unit"]["z"] - expected_pose["direction_unit"]["z"]),
        ]
        max_abs_diff = max(max_abs_diff, max(diffs))
        if max(diffs) > POSE_TOL:
            pose_mismatch.append({"key": key, "diffs": diffs})
        # 再用纯 math 从原始坐标独立复算一次（不经过真值文件）
        cue = cues_by_id[sample["cue_id"]]
        fx = fixtures_by_id[sample["fixture_id"]][0]
        overrides = cue.get("aim_overrides") or {}
        target = overrides.get(sample["fixture_id"]) or cue.get("aim_target") \
            or (fx.get("beam") or {}).get("aim_target")
        independent = pose_independent(fx["position"], target)
        ind_diffs = [
            abs(sample["azimuth_deg"] - independent["azimuth_deg"]),
            abs(sample["elevation_deg"] - independent["elevation_deg"]),
            abs(sample["direction_unit"]["x"] - independent["direction_unit"]["x"]),
            abs(sample["direction_unit"]["y"] - independent["direction_unit"]["y"]),
            abs(sample["direction_unit"]["z"] - independent["direction_unit"]["z"]),
        ]
        max_abs_diff = max(max_abs_diff, max(ind_diffs))
        if max(ind_diffs) > POSE_TOL:
            pose_mismatch.append({"key": key, "problem": "与独立 math 复算不符", "diffs": ind_diffs})
        pose_checks.append({"key": key, "max_diff": max(diffs + ind_diffs)})

    missing_pose_keys = sorted(set(truth_pose_index) - {
        (s["sample_cs"], s["cue_id"], s["fixture_id"]) for s in result["pose_samples"]})
    if missing_pose_keys:
        errors.append(f"姿态采样缺失 {len(missing_pose_keys)} 个，示例 {missing_pose_keys[:3]}")
    if pose_mismatch:
        errors.append(f"姿态数值不一致 {len(pose_mismatch)} 点，示例 {pose_mismatch[:3]}")

    ok = not errors
    report = {
        "ok": ok,
        "tolerance_pose": POSE_TOL,
        "max_pose_abs_diff": max_abs_diff,
        "counts": {
            "cues_checked": len(time_checks),
            "missing_refs_parser": len(actual_missing_keys),
            "missing_refs_truth": len(truth_missing_keys),
            "ambiguous_refs_parser": len(actual_amb_keys),
            "ambiguous_refs_truth": len(truth_amb_keys),
            "param_issues_parser": len(actual_param_keys),
            "param_issues_truth": len(truth_param_keys),
            "conflicts_parser": len(actual_conf_sigs),
            "conflicts_truth": len(truth_conf_sigs),
            "pose_samples_parser": len(result["pose_samples"]),
            "pose_samples_truth": len(truth["pose_samples"]),
        },
        "time_checks": time_checks,
        "list_checks": {
            "missing_refs": missing_cmp,
            "ambiguous_refs": amb_cmp,
            "param_issues": param_cmp,
            "conflicts": conflict_cmp,
        },
        "pose_check_summary": {
            "checked": len(pose_checks),
            "max_abs_diff": max_abs_diff,
            "mismatch_count": len(pose_mismatch),
        },
        "errors": errors,
    }
    return report


def format_verification_text(report: Dict[str, Any]) -> str:
    lines = ["=" * 72, "验收核对报告（解析结果 vs 固定种子真值清单）", "-" * 72]
    lines.append(f"结论：{'PASS ✅ 全部一致' if report['ok'] else 'FAIL ❌ 存在差异'}")
    lines.append(
        f"姿态独立复算最大绝对偏差：{report['max_pose_abs_diff']:.3e}（容差 {report['tolerance_pose']:g}）"
    )
    c = report["counts"]
    lines.append(
        f"核对计数：cue {c['cues_checked']}；缺失 {c['missing_refs_parser']}/{c['missing_refs_truth']}；"
        f"歧义 {c['ambiguous_refs_parser']}/{c['ambiguous_refs_truth']}；"
        f"缺参 {c['param_issues_parser']}/{c['param_issues_truth']}；"
        f"冲突 {c['conflicts_parser']}/{c['conflicts_truth']}；"
        f"姿态点 {c['pose_samples_parser']}/{c['pose_samples_truth']}"
    )
    lines.append("-" * 72)
    lines.append("逐 cue 时间基手算核对：")
    for check in report["time_checks"]:
        flag = "OK " if check["time_match"] and check["state_match"] else "BAD"
        lines.append(
            f"  [{flag}] {check['cue_id']} {check['name']:<18} "
            f"parser={check['parser_cs']:>5}cs hand={check['hand_cs']:>5}cs "
            f"state={check['parser_state']}"
        )
    lines.append("-" * 72)
    for name, cmp in report["list_checks"].items():
        lines.append(f"清单 {name}: {'一致' if cmp['match'] else '不一致'}")
        if not cmp["match"]:
            lines.append(f"  真值有/解析无: {cmp['missing']}")
            lines.append(f"  解析有/真值无: {cmp['extra']}")
    if report["errors"]:
        lines.append("-" * 72)
        lines.append("错误明细：")
        for err in report["errors"]:
            lines.append(f"  - {err}")
    lines.append("=" * 72)
    return "\n".join(lines)


def run_verification(data_dir: str, out_dir: str,
                     sample_step_cs: int = 50) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    cues_doc = load_json(os.path.join(data_dir, "cues.json"))
    fixtures_doc = load_json(os.path.join(data_dir, "fixtures.json"))
    assets_doc = load_json(os.path.join(data_dir, "assets.json"))
    truth = load_json(os.path.join(data_dir, "truth.json"))
    result = analyze_project(cues_doc, fixtures_doc, assets_doc,
                             sample_step_cs=sample_step_cs)
    report = verify_result(result, truth, cues_doc, fixtures_doc, assets_doc)
    os.makedirs(out_dir, exist_ok=True)
    dump_json(os.path.join(out_dir, "verification_report.json"), report)
    with open(os.path.join(out_dir, "verification_report.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(format_verification_text(report) + "\n")
    return report, result
