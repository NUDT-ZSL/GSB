"""把结果束导出为 JSON / CSV / Markdown 与快照文件。"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .markers import write_issues_csv, write_keypoints_csv, write_keypoints_json


def write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def write_pose_csv(path: Path, bundle: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pose = bundle["pose"]
    joint_ids = pose["joint_ids"]
    rotations = pose["rotations_deg"]
    roots = pose["root_positions"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["frame", "joint_id", "rot_x_deg", "rot_y_deg", "rot_z_deg",
             "root_x", "root_y", "root_z"]
        )
        for f, frame_rot in enumerate(rotations):
            rx, ry, rz = roots[f]
            for j, joint_id in enumerate(joint_ids):
                writer.writerow(
                    [
                        f,
                        joint_id,
                        round(float(frame_rot[j][0]), 6),
                        round(float(frame_rot[j][1]), 6),
                        round(float(frame_rot[j][2]), 6),
                        round(float(rx), 6),
                        round(float(ry), 6),
                        round(float(rz), 6),
                    ]
                )
    return path


def write_diagnosis_markdown(path: Path, bundle: dict[str, Any], snapshot: dict[str, Any]) -> Path:
    summary = bundle["diagnosis_summary"]
    lines: list[str] = []
    lines.append("# 骨骼动画生成与问题归因报告")
    lines.append("")
    lines.append(f"- 记录号/版本：`{bundle['record_id']}` v{snapshot['version']}")
    lines.append(f"- 快照：`{snapshot['snapshot_id']}`")
    lines.append(f"- 骨架版本：`{bundle['inputs']['skeleton_version']}`")
    lines.append(f"- 种子 / 生成步数：`{snapshot['seed']}` / `{snapshot['gen_steps']}`")
    lines.append(f"- 帧数：{bundle['inputs']['marker_frame_count']}（fps {bundle['inputs']['marker_fps']}）")
    lines.append(f"- 骨架哈希：`{bundle['inputs']['skeleton_hash'][:16]}`")
    lines.append(f"- 文本哈希：`{bundle['inputs']['text_hash'][:16]}`")
    lines.append("")
    lines.append("## 文本阶段对齐")
    lines.append("")
    for stage in bundle["alignment"]["stages"]:
        rng = (
            f"帧 {stage['start_frame']}..{stage['end_frame']}"
            if stage["start_frame"] is not None
            else "无帧范围"
        )
        lines.append(
            f"- ordinal {stage['ordinal']} `{stage['stage_id']}`（{stage['label_cn']}）"
            f"：{rng}，朝向 {stage['orientation_word']}（yaw {stage['yaw_deg']}°），"
            f"幅度 {stage['amplitude']}（{stage['amplitude_word']}）"
        )
    if bundle["alignment"]["warnings"]:
        lines.append("")
        lines.append("- 对齐告警：")
        for warning in bundle["alignment"]["warnings"]:
            loc = warning.get("location") or {}
            lines.append(
                f"  - `{warning['code']}` [{warning['severity']}] {warning['message']} "
                f"@ {json.dumps(loc, ensure_ascii=False)}"
            )
    else:
        lines.append("")
        lines.append("- 对齐告警：无（四个阶段齐全且顺序一致）")
    lines.append("")
    lines.append("## 标记点遮挡与噪声")
    lines.append("")
    lines.append(f"- 遮挡区间 {summary['occlusion_count']} 段；噪声标记帧 {summary['noise_count']} 条")
    for issue in bundle["marker_issues"]["occlusion_issues"]:
        lines.append(
            f"  - `{issue['issue_id']}` {issue['marker']} 帧 {issue['start_frame']}.."
            f"{issue['end_frame']}，缺口 {issue['gap_length']} 帧，补全 {issue['filled_count']} 帧"
        )
    for issue in bundle["marker_issues"]["noise_issues"][:20]:
        lines.append(
            f"  - `{issue['issue_id']}` 加速度 {issue['accel_mag_m_per_frame2']}，"
            f"肢段长度偏差 {issue['seg_len_dev']}"
        )
    lines.append("")
    lines.append("## 越限清单归因")
    lines.append("")
    lines.append(f"- 越限行 {summary['violation_count']}；归因计数 {json.dumps(summary['violation_attribution'], ensure_ascii=False)}")
    lines.append("")
    lines.append("| 帧 | 关节 | 指标 | 角度° | 限位° | 超量° | 路径 | 归因 | 交叉遮挡 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in bundle["violations"][:80]:
        lines.append(
            f"| {row['frame']} | {row['joint']} | {row['metric']} | {row['angle_deg']} | "
            f"{row['limit_deg']} | {row['excess_deg']} | {row['source']} | {row['attribution']} | "
            f"{','.join(row.get('occlusion_refs', [])) or '-'} |"
        )
    lines.append("")
    lines.append("## 滑步片段归因")
    lines.append("")
    lines.append(f"- 滑步片段 {summary['slip_count']}；归因计数 {json.dumps(summary['slip_attribution'], ensure_ascii=False)}")
    lines.append("")
    lines.append("| 侧 | 起帧 | 止帧 | 峰值速度 m/帧 | 净位移 m | 路径 | 归因 | 交叉遮挡 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in bundle["slips"]:
        lines.append(
            f"| {row['side']} | {row['start_frame']} | {row['end_frame']} | "
            f"{row['peak_speed_m_per_frame']} | {row['net_disp_m']} | {row['source']} | "
            f"{row['attribution']} | {','.join(row.get('occlusion_refs', [])) or '-'} |"
        )
    lines.append("")
    lines.append("## 生成-标记偏差")
    lines.append("")
    dev = bundle["deviation"]
    lines.append(
        f"- 阈值 {dev['threshold_config']['dev_threshold_m']} m，窗口 "
        f"{dev['threshold_config']['dev_window']}，最小区间长度 "
        f"{dev['threshold_config']['dev_min_run']}"
    )
    lines.append(
        "- 超阈区间 "
        f"{summary['deviation_interval_count']} 个；归因计数 "
        f"{json.dumps(summary['deviation_attribution'], ensure_ascii=False)}；"
        f"互斥校验 {dev['mutual_exclusion']}"
    )
    lines.append("")
    lines.append("| 区间 | 类别 | 帧范围 | 峰值RMS m | 归因 | 证据 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for interval in dev["intervals"][:60]:
        ev = interval["attribution_evidence"]
        evidence = []
        if ev["occlusion_refs"]:
            evidence.append("occ=" + ",".join(ev["occlusion_refs"]))
        if ev["warning_codes"]:
            evidence.append("warn=" + ",".join(ev["warning_codes"]))
        if ev["marker_fault_refs"]:
            evidence.append(f"faults={len(ev['marker_fault_refs'])}")
        lines.append(
            f"| {interval['interval_id']} | {interval['category']} | "
            f"{interval['start_frame']}..{interval['end_frame']} | {interval['max_rms_m']} | "
            f"{interval['attribution']} | {'; '.join(evidence) or '-'} |"
        )
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_outputs(out_dir: Path, bundle: dict[str, Any], marker_result: Any, snapshot: dict[str, Any]) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    result_view = dict(bundle)
    result_view["snapshot_id"] = snapshot["snapshot_id"]
    result_view["version"] = snapshot["version"]
    paths["result_json"] = write_json(out_dir / "result.json", result_view)
    paths["pose_csv"] = write_pose_csv(out_dir / "pose_sequence.csv", bundle)
    paths["keypoints_csv"] = write_keypoints_csv(
        out_dir / "keypoints_normalized.csv", marker_result
    )
    paths["keypoints_json"] = write_keypoints_json(
        out_dir / "keypoints_normalized.json", marker_result
    )
    paths["marker_issues_csv"] = write_issues_csv(out_dir / "marker_issues.csv", marker_result)
    paths["marker_issues_json"] = write_json(
        out_dir / "marker_issues.json", marker_result.to_summary_dict()
    )
    paths["alignment_json"] = write_json(out_dir / "stage_alignment.json", bundle["alignment"])
    paths["violations_json"] = write_json(
        out_dir / "violations.json",
        {"count": len(bundle["violations"]), "attribution_summary": bundle["diagnosis_summary"]["violation_attribution"],
         "violations": bundle["violations"]},
    )
    paths["slips_json"] = write_json(
        out_dir / "slips.json",
        {"count": len(bundle["slips"]), "attribution_summary": bundle["diagnosis_summary"]["slip_attribution"],
         "slips": bundle["slips"]},
    )
    paths["deviations_json"] = write_json(out_dir / "deviations.json", bundle["deviation"])
    snap_dir = out_dir / "snapshots"
    paths["snapshot_json"] = write_json(snap_dir / f"{snapshot['snapshot_id']}.json", snapshot)
    paths["report_md"] = write_diagnosis_markdown(
        out_dir / "diagnosis_report.md", bundle, snapshot
    )
    return paths
