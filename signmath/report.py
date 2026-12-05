"""生成可复算的渲染一致性报告（JSON + Markdown）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .analysis import write_json


def build_report(ctx: Any, file_manifest: dict[str, str]) -> dict[str, Any]:
    cfg = ctx.cfg
    report = {
        "format": "signmath-render-consistency-report/v1",
        "task": "特殊教育手语数学课时：确定性样本生成、四声道空间声像、遮挡诊断与一致性校验",
        "seed": ctx.sample.seed,
        "config": {
            "fps": cfg.fps,
            "width": cfg.width,
            "height": cfg.height,
            "n_frames": cfg.n_frames,
            "duration_s": cfg.duration_s,
            "audio_sr": cfg.audio_sr,
            "channel_names": list(cfg.channel_names),
            "speaker_az_deg": list(cfg.speaker_az_deg),
            "hfov_deg": cfg.hfov_deg,
            "jump_delta_deg": cfg.jump_delta_deg,
            "gain_tol": cfg.gain_tol,
            "angle_tol_deg": cfg.angle_tol_deg,
            "energy_tol_rel": cfg.energy_tol_rel,
        },
        "determinism": ctx.determinism,
        "sample": {
            "labels": ctx.sample.labels,
            "speech_events": ctx.sample.events,
            "segments": [
                {
                    "segment_id": seg["segment_id"],
                    "label": seg["label"],
                    "start_frame": seg["start_frame"],
                    "end_frame": seg["end_frame"],
                    "gt_frame_box_count": len(seg["gt_boxes"]),
                }
                for seg in ctx.sample.segments
            ],
            "head_trajectory_range_deg": _trajectory_range(ctx.sample.head),
            "subtitle_rect_first": [int(v) for v in ctx.sample.subtitle[0]],
            "subtitle_rect_last": [int(v) for v in ctx.sample.subtitle[-1]],
        },
        "sound_source_objects": ctx.objects,
        "spatial_checks": {
            "azimuth": {
                key: value for key, value in ctx.verification["azimuth"].items()
                if key != "violations"
            },
            "energy": {
                key: value for key, value in ctx.verification["energy"].items()
                if key not in ("violations", "out_of_bounds_times")
            },
        },
        "azimuth_bins": ctx.bins,
        "focus_jumps": ctx.jumps,
        "occlusion_marks": ctx.occlusion["marks"],
        "recompute": ctx.recompute,
        "conservation_out_of_bounds": ctx.verification["energy"]["out_of_bounds_times"],
        "angle_violations": ctx.verification["azimuth"]["violations"],
        "acceptance": ctx.acceptance,
        "artifacts": file_manifest,
        "reproduce": {
            "setup": [
                "uv venv --python 3.10 .venv",
                ".venv/bin/python -m pip install -r requirements.txt",
            ],
            "generate": ".venv/bin/python scripts/generate_samples.py --seed 20261206 --out outputs/sample",
            "render": ".venv/bin/python scripts/render_audio.py --sample outputs/sample --out outputs",
            "full_pipeline": ".venv/bin/python run_pipeline.py",
            "acceptance_test": ".venv/bin/python tests/test_acceptance.py",
        },
    }
    return report


def _trajectory_range(head) -> dict[str, list[float]]:
    return {
        "yaw_deg_min_max": [round(float(head[:, 0].min()), 6), round(float(head[:, 0].max()), 6)],
        "pitch_deg_min_max": [round(float(head[:, 1].min()), 6), round(float(head[:, 1].max()), 6)],
    }


def write_reports(report: dict[str, Any], report_dir: Path | str) -> tuple[Path, Path]:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "consistency_report.json"
    write_json(json_path, report)
    md_path = report_dir / "consistency_report.md"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 手语数学课时空间声像与遮挡诊断一致性报告")
    lines.append("")
    lines.append(f"- 固定种子：`{report['seed']}`")
    cfg = report["config"]
    lines.append(
        f"- 帧规格：`{cfg['width']}x{cfg['height']}@{cfg['fps']}fps`，"
        f"共 `{cfg['n_frames']}` 帧 / `{cfg['duration_s']:.2f}s`"
    )
    lines.append(
        f"- 音频：`{cfg['audio_sr']}Hz` {len(cfg['channel_names'])} 声道 16-bit PCM，"
        f"声道布局 `{'/'.join(cfg['channel_names'])}`，扬声器方位 "
        f"`{cfg['speaker_az_deg']}`"
    )
    acceptance = report["acceptance"]
    status = "PASS" if acceptance["passed"] else "FAIL"
    lines.append(f"- 验收结论：**{status}**（{acceptance['passed_count']}/{acceptance['check_count']} 项通过）")
    det = report.get("determinism") or {}
    lines.append(
        f"- 字节级复现：`{det.get('byte_identical')}`"
        f"（内存帧/真值/轨迹相等：{det.get('in_memory_bytes_equal')}）"
    )
    lines.append("")

    lines.append("## 1. 声源对象")
    lines.append("")
    lines.append("| 对象 | 词汇 | 手势帧区间 | 有效时间(s) | 提取并集框 | 口播事件 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for obj in report["sound_source_objects"]:
        events = ", ".join(
            f"{e['event_id']}@{e['onset_s']:.2f}s" for e in obj["intensity_map"]["events"]
        )
        box = obj["extracted_box_union"]
        lines.append(
            f"| `{obj['object_id']}` | {obj['label']} | "
            f"{obj['gesture_frame_interval'][0]}-{obj['gesture_frame_interval'][1]} | "
            f"{obj['valid_interval_s'][0]:.2f}-{obj['valid_interval_s'][1]:.2f} | "
            f"{box} | {events} |"
        )
    lines.append("")

    lines.append("## 2. 声像跳变时刻")
    lines.append("")
    jumps = report["focus_jumps"]
    if jumps:
        lines.append("| 帧 | 时间(s) | 从 | 到 | 方位从(°) | 方位到(°) | 跳变量(°) | 显著跳变 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for jump in jumps:
            lines.append(
                f"| {jump['frame']} | {jump['time_s']:.2f} | "
                f"{jump['from_object_id']}({jump['from_label']}) | "
                f"{jump['to_object_id']}({jump['to_label']}) | "
                f"{jump['az_from_deg']:.2f} | {jump['az_to_deg']:.2f} | "
                f"{jump['azimuth_delta_deg']:.2f} | {'是' if jump['is_pan_jump'] else '否'} |"
            )
    else:
        lines.append("未检测到焦点切换。")
    lines.append("")

    lines.append("## 3. 方位能量分箱（前 6 箱）")
    lines.append("")
    bins = sorted(report["azimuth_bins"]["rows"], key=lambda row: row["energy"], reverse=True)[:6]
    lines.append("| 方位区间(°) | 能量占比 | 命中帧次 |")
    lines.append("| --- | --- | --- |")
    for row in bins:
        lines.append(
            f"| [{row['az_left_deg']}, {row['az_right_deg']}) | "
            f"{row['energy_share']:.4f} | {row['source_frame_hits']} |"
        )
    lines.append("")

    lines.append("## 4. 字幕安全区遮挡标记")
    lines.append("")
    marks = report["occlusion_marks"]
    if marks:
        lines.append("| 标记 | 声源对象 | 词汇 | 帧区间 | 帧数 | 最大重叠比 | 建议动作 | 关联焦点 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for mark in marks:
            lines.append(
                f"| {mark['mark_index']} | `{mark['sound_source_id']}` | {mark['label']} | "
                f"{mark['start_frame']}-{mark['end_frame']} | {mark['overlap_frame_count']} | "
                f"{mark['max_overlap_ratio_gesture']:.2%} | `{mark['recommended_action']}` | "
                f"{mark['associated_focus']['focus_object_id']} |"
            )
    else:
        lines.append("未发现达到标记阈值的遮挡。")
    lines.append("")

    lines.append("## 5. 局部重算一致性")
    lines.append("")
    for key, title in (("timing_shift", "口播时刻平移"), ("head_orientation", "头部朝向偏移")):
        check = report["recompute"][key]
        lines.append(
            f"- {title}：受影响帧 {check['affected_frame_count']}/{check['total_frame_count']}，"
            f"最大增益差 `{check['max_abs_gain_diff']:.3e}`，容差 `{check['tolerance']:g}`，"
            f"结论：**{'一致' if check['consistent'] else '不一致'}**。"
        )
    lines.append("")

    lines.append("## 6. 解析核对与守恒越界")
    lines.append("")
    spatial_checks = report["spatial_checks"]
    lines.append(
        f"- 方位旋转解析核对：{spatial_checks['azimuth']['rotation_angle_checks']} 组，"
        f"最大角度差 `{spatial_checks['azimuth']['max_rotation_angle_diff_deg']:.3e}°`。"
    )
    lines.append(
        f"- 能量守恒核对：{spatial_checks['energy']['energy_checks']} 项，"
        f"VBAP 平方和最大误差 `{spatial_checks['energy']['pan_sum_squares_max_abs_error']:.3e}`，"
        f"增益能量最大相对误差 `{spatial_checks['energy']['gain_energy_max_rel_error']:.3e}`。"
    )
    oob = report["conservation_out_of_bounds"]
    if oob:
        lines.append("- 越界时刻清单：")
        for item in oob:
            lines.append(f"  - 帧 {item['frame']}（{item['time_s']}s）对象 {item['object_index']}：{item['check']}")
    else:
        lines.append("- 越界时刻清单：**空**（全部时刻满足能量守恒容差）。")
    if report["angle_violations"]:
        lines.append(f"- 方位越界项：{len(report['angle_violations'])} 条，详见 JSON 报告。")
    else:
        lines.append("- 方位越界项：**空**。")
    lines.append("")

    lines.append("## 7. 验收明细")
    lines.append("")
    lines.append("| 检查项 | 结果 |")
    lines.append("| --- | --- |")
    for check in acceptance["checks"]:
        lines.append(f"| {check['id']} | {'PASS' if check['passed'] else 'FAIL'} |")
    lines.append("")
    lines.append("## 8. 复算方式")
    lines.append("")
    lines.append("```bash")
    for command in report["reproduce"]["setup"] + [
        report["reproduce"]["generate"],
        report["reproduce"]["render"],
        report["reproduce"]["full_pipeline"],
        report["reproduce"]["acceptance_test"],
    ]:
        lines.append(command)
    lines.append("```")
    lines.append("")
    return "\n".join(lines)
