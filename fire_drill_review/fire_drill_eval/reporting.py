from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

from .util import write_csv, write_json


EVENT_CSV_FIELDS = [
    "event_id", "event_type", "start_s", "end_s", "duration_s", "start_sample", "end_sample",
    "peak_band_label", "peak_band_low_hz", "peak_band_high_hz", "peak_frequency_hz",
    "mean_flatness", "mean_zcr", "mean_centroid_hz", "mean_narrow_ratio", "mean_harmonicity",
    "mean_rms_db", "peak_frame_rms_db", "peak_amplitude", "segment_rms",
    "detection_confidence", "score_mean", "score_peak", "envelope_prominence_db",
    "strong_onset_frames", "review_reason", "loc_solver_azimuth_deg",
    "loc_gcc_phat_azimuth_deg", "loc_independent_azimuth_deg", "loc_cross_check_diff_deg",
    "loc_truth_azimuth_deg", "loc_truth_error_deg", "loc_azimuth_confidence",
    "loc_low_confidence", "loc_residual_rms_ms", "loc_gcc_quality", "loc_valid_pairs",
    "loc_selected_method", "loc_selected_chunk", "loc_band_low_hz", "loc_band_high_hz",
]


def event_csv_row(event: dict[str, Any], truth_by_event: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    loc = event.get("localization", {})
    row = {field: event.get(field) for field in EVENT_CSV_FIELDS if not field.startswith("loc_")}
    row.update({
        "loc_solver_azimuth_deg": loc.get("solver_azimuth_deg"),
        "loc_gcc_phat_azimuth_deg": loc.get("gcc_phat_azimuth_deg"),
        "loc_independent_azimuth_deg": loc.get("independent_azimuth_deg"),
        "loc_cross_check_diff_deg": loc.get("geometry_cross_check_diff_deg"),
        "loc_azimuth_confidence": loc.get("azimuth_confidence"),
        "loc_low_confidence": loc.get("low_confidence"),
        "loc_residual_rms_ms": loc.get("tdoa_residual_rms_ms"),
        "loc_gcc_quality": loc.get("gcc_quality"),
        "loc_valid_pairs": loc.get("valid_pairs"),
        "loc_selected_method": loc.get("selected_method"),
        "loc_selected_chunk": loc.get("selected_chunk"),
        "loc_band_low_hz": loc.get("band_low_hz"),
        "loc_band_high_hz": loc.get("band_high_hz"),
    })
    truth_match = (truth_by_event or {}).get(event["event_id"])
    if truth_match:
        row["loc_truth_azimuth_deg"] = truth_match.get("truth_azimuth_deg")
        row["loc_truth_error_deg"] = truth_match.get("azimuth_error_deg")
    return row


def _distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    def percentile(q: float) -> float:
        index = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
        return round(ordered[index], 3)
    return {
        "count": len(values),
        "min": round(min(values), 3),
        "median": round(statistics.median(values), 3),
        "mean": round(statistics.mean(values), 3),
        "p95": percentile(0.95),
        "max": round(max(values), 3),
    }


def write_bundle_outputs(output_dir: str | Path, bundle: dict[str, Any]) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    features = bundle["features"]
    scores = bundle["scores"]
    events = bundle["events"]
    matching = bundle["matching"]
    findings = bundle["findings"]
    unrecognized = bundle["unrecognized"]
    truth_check = bundle.get("truth_check") or {}
    plan = bundle["plan"]
    annotation = bundle["annotation"]

    truth_by_event = {match["event_id"]: match for match in truth_check.get("matches", [])}
    frame_rows = [
        features.to_row(index, {name: scores[name] for name in ("alarm", "voice", "impact", "water", "unknown")})
        for index in range(len(features.frame_starts_s))
    ]
    paths: dict[str, Path] = {}
    paths["frame_features"] = write_csv(
        out / "frame_features.csv",
        features.csv_fieldnames(["alarm", "voice", "impact", "water", "unknown"]),
        frame_rows,
    )
    paths["events_csv"] = write_csv(out / "events.csv", EVENT_CSV_FIELDS, [event_csv_row(e, truth_by_event) for e in events])
    paths["events_json"] = write_json(out / "events.json", events)
    paths["localization_json"] = write_json(out / "localization.json", [e.get("localization", {}) for e in events])
    loc_fields = [
        "event_id", "method", "selected_method", "selected_chunk", "array_heading_deg",
        "global_azimuth_deg", "band_low_hz", "band_high_hz",
        "solver_azimuth_deg", "gcc_phat_azimuth_deg", "independent_azimuth_deg",
        "geometry_cross_check_diff_deg", "geometry_cross_check_ok", "azimuth_confidence",
        "low_confidence", "tdoa_residual_rms_ms", "gcc_quality", "valid_pairs", "pair_count",
        "ambiguity_second_cost_ratio", "independent_source_x_m", "independent_source_y_m",
    ]
    paths["localization_csv"] = write_csv(
        out / "localization.csv", loc_fields, [e.get("localization", {}) for e in events]
    )

    step_rows = []
    for result in matching["step_results"]:
        az = result.get("azimuth_check") or {}
        step_rows.append({
            "step_id": result["step_id"], "order": result["order"], "step_name": result["step_name"],
            "required_type": result["required_type"], "target_time_s": result["target_time_s"],
            "tolerance_s": result["tolerance_s"], "window_start_s": result["window_start_s"],
            "window_end_s": result["window_end_s"], "matched_event_id": result["matched_event_id"],
            "completion_status": result["completion_status"], "sequence_status": result["sequence_status"],
            "summary_status": result["summary_status"], "reason_code": result["reason_code"],
            "time_offset_s": result["time_offset_s"], "reason": result["reason"],
            "work_point_id": az.get("point_id"), "expected_azimuth_deg": az.get("expected_azimuth_deg"),
            "estimated_azimuth_deg": az.get("estimated_azimuth_deg"),
            "azimuth_error_to_point_deg": az.get("azimuth_error_to_point_deg"),
            "azimuth_tolerance_deg": az.get("azimuth_tolerance_deg"),
            "azimuth_hit": az.get("azimuth_hit"),
            "coordinate_range_hit": az.get("coordinate_range_hit"),
            "order_finding_ids": ",".join(result.get("order_finding_ids", [])),
        })
    paths["step_mapping_csv"] = write_csv(out / "step_mapping.csv", list(step_rows[0].keys()) if step_rows else [], step_rows)
    paths["matching_json"] = write_json(out / "step_matching.json", matching)

    mapping_rows = []
    for mapping in matching["mappings"]:
        az = mapping["azimuth_check"]
        row = {key: value for key, value in mapping.items() if key != "azimuth_check"}
        row.update({f"az_{key}": value for key, value in az.items()})
        mapping_rows.append(row)
    mapping_fields = [
        "mapping_id", "step_id", "step_order", "step_name", "required_type", "event_id", "event_type",
        "event_start_s", "event_end_s", "target_time_s", "tolerance_s", "window_start_s", "window_end_s",
        "time_offset_s", "match_basis", "detection_confidence", "reason",
        "az_point_id", "az_expected_azimuth_deg", "az_estimated_azimuth_deg",
        "az_azimuth_error_to_point_deg", "az_azimuth_tolerance_deg", "az_azimuth_hit",
        "az_coordinate_range_hit", "az_localization_confidence", "az_low_confidence",
    ]
    paths["event_step_mapping_csv"] = write_csv(out / "event_step_mapping.csv", mapping_fields, mapping_rows)
    candidate_fields = list(matching["candidate_rows"][0].keys()) if matching["candidate_rows"] else []
    paths["mapping_candidates_csv"] = write_csv(
        out / "mapping_candidates.csv", candidate_fields, matching["candidate_rows"]
    )

    timeline_rows = []
    for step in plan["steps"]:
        timeline_rows.append({
            "sort_time_s": step["target_time_s"], "row_kind": "plan_target", "id": step["step_id"],
            "label": step["name"], "start_s": step["window_start_s"], "end_s": step["window_end_s"],
            "target_or_value_s": step["target_time_s"], "detail": f"容差 ±{step['tolerance_s']}s；点 {step['work_point']['point_id']}",
        })
    for event in events:
        timeline_rows.append({
            "sort_time_s": event["start_s"], "row_kind": "detected_event", "id": event["event_id"],
            "label": event["event_type"], "start_s": event["start_s"], "end_s": event["end_s"],
            "target_or_value_s": event.get("peak_frequency_hz"),
            "detail": f"频带 {event.get('peak_band_label')}；置信度 {event.get('detection_confidence')}",
        })
    timeline_rows.sort(key=lambda row: (row["sort_time_s"], row["id"]))
    paths["timeline_csv"] = write_csv(
        out / "timeline.csv",
        ["sort_time_s", "row_kind", "id", "label", "start_s", "end_s", "target_or_value_s", "detail"],
        timeline_rows,
    )
    timeline_md = ["# 处置时间轴", "", "| 时间/目标(s) | 类型 | 编号 | 标签 | 区间(s) | 说明 |", "|---:|---|---|---|---|---|"]
    for row in timeline_rows:
        interval = f"{row['start_s']:.2f}–{row['end_s']:.2f}" if row["start_s"] is not None else ""
        timeline_md.append(
            f"| {row['sort_time_s']:.2f} | {row['row_kind']} | `{row['id']}` | {row['label']} | {interval} | {row['detail']} |"
        )
    paths["timeline_md"] = (out / "timeline.md").write_text("\n".join(timeline_md) + "\n", encoding="utf-8")

    issue_rows = [finding for finding in findings if finding["kind"] in ("omission", "out_of_order")]
    issue_fields = [
        "finding_id", "kind", "severity", "step_id", "step_name", "event_id", "related_step_id",
        "related_event_id", "pair_relation", "delta_s", "reason_code", "title", "reason", "evidence",
    ]
    paths["omission_order_csv"] = write_csv(out / "omission_order.csv", issue_fields, issue_rows)
    paths["findings_json"] = write_json(out / "findings.json", findings)
    paths["unrecognized_csv"] = write_csv(
        out / "unrecognized_events.csv",
        ["event_id", "event_type", "start_s", "end_s", "duration_s", "review_basis_text", "spectral_evidence"],
        unrecognized,
    )
    paths["unrecognized_json"] = write_json(out / "unrecognized_events.json", unrecognized)
    paths["truth_check_json"] = write_json(out / "truth_check.json", truth_check)
    paths["truth_matches_csv"] = write_csv(
        out / "truth_matches.csv",
        [
            "truth_event_id", "config_event_id", "event_id", "event_type", "truth_start_s",
            "detected_start_s", "start_error_s", "temporal_iou", "time_within_tolerance",
            "truth_azimuth_deg", "estimated_azimuth_deg", "azimuth_error_deg",
            "azimuth_within_tolerance", "geometry_cross_check_diff_deg", "localization_confidence",
        ],
        truth_check.get("matches", []),
    )
    return paths


def render_summary_markdown(context: dict[str, Any]) -> str:
    events = context["events"]
    matching = context["matching"]
    findings = context["findings"]
    unrecognized = context["unrecognized"]
    truth_check = context.get("truth_check") or {}
    plan = context["plan"]
    run = context["run"]
    consistency = context.get("consistency") or {}
    db_counts = context.get("db_counts") or {}

    cross_errors = [float(e.get("localization", {}).get("geometry_cross_check_diff_deg", 0.0)) for e in events]
    cross_dist = _distribution(cross_errors)
    az_dist = truth_check.get("azimuth_error_distribution", {})
    time_dist = truth_check.get("time_start_error_distribution", {})
    lines: list[str] = []
    lines.append("# 夜间多通道消防演练考评摘要报告")
    lines.append("")
    lines.append(f"- 样本：`{run.get('sample_id')}`；固定种子 `{run.get('seed')}`；"
                 f"{run.get('sample_rate')} Hz、{run.get('channels')} 声道、{run.get('duration_s')} s。")
    lines.append(f"- 录音 SHA256：`{run.get('recording_sha256')}`；标注 SHA256：`{run.get('ground_truth_sha256')}`。")
    lines.append(f"- 预案：`{plan.get('plan_id')}`《{plan.get('name')}》，共 {len(plan['steps'])} 个步骤。")
    lines.append(f"- SQLite：`{run.get('sqlite_path')}`；一致性检查：`{'通过' if consistency.get('ok') else '未通过'}`。")
    lines.append("")

    lines.append("## 一、内嵌真值核对")
    lines.append("")
    lines.append(
        f"- 真值事件 {truth_check.get('truth_count', 0)} 个，检测事件 {truth_check.get('detected_count', 0)} 个，"
        f"配对 {truth_check.get('matched_count', 0)} 个；召回率 {truth_check.get('detection_recall')}，"
        f"精确率 {truth_check.get('detection_precision')}。"
    )
    if time_dist:
        lines.append(
            f"- 起点绝对误差分布(s)：min {time_dist['min']}、中位数 {time_dist['median']}、"
            f"均值 {time_dist['mean']}、P95 {time_dist['p95']}、最大 {time_dist['max']}；"
            f"容差 {truth_check.get('time_tolerance_s')} s。"
        )
    if az_dist:
        lines.append(
            f"- 方位真值误差分布(°)：min {az_dist['min']}、中位数 {az_dist['median']}、"
            f"均值 {az_dist['mean']}、P95 {az_dist['p95']}、最大 {az_dist['max']}；"
            f"超差阈值 {truth_check.get('azimuth_tolerance_deg')}°，超差事件 {len(truth_check.get('azimuth_exceedances', []))} 个。"
        )
    if truth_check.get("azimuth_exceedances"):
        lines.append("- 超差事件：" + "；".join(
            f"{item['event_id']}(真值 {item['truth_event_id']}，误差 {item['azimuth_error_deg']}°)"
            for item in truth_check["azimuth_exceedances"]
        ))
    else:
        lines.append("- 所有已配对事件的方位误差均在超差阈值内。")
    if cross_dist:
        lines.append(
            f"- 主解算与独立坐标/时延网格核算差异(°)：最大 {cross_dist['max']}、均值 {cross_dist['mean']}；"
            f"所有事件交叉核算阈值 8°。"
        )
    lines.append(f"- 预案期望对齐检查：`{'全部一致' if truth_check.get('all_expected_plan_alignment_ok') else '存在不一致'}`。")
    if truth_check.get("missing_truth"):
        lines.append("- 未检出真值：" + "；".join(
            f"{item['truth_event_id']}({item['event_type']}@{item['start_s']:.2f}s)" for item in truth_check["missing_truth"]
        ))
    if truth_check.get("false_detected"):
        lines.append("- 未配对检测：" + "；".join(
            f"{item['event_id']}({item['event_type']}@{item['start_s']:.2f}s)" for item in truth_check["false_detected"]
        ))
    lines.append("")
    lines.append("| 真值 | 事件 | 类型 | 真值起点 | 检测起点 | 起点误差(s) | IoU | 真值方位 | 估计方位 | 方位误差° |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for match in truth_check.get("matches", []):
        lines.append(
            f"| `{match['truth_event_id']}` | `{match['event_id']}` | {match['event_type']} | "
            f"{match['truth_start_s']:.2f} | {match['detected_start_s']:.2f} | {match['start_error_s']:+.3f} | "
            f"{match['temporal_iou']:.3f} | {match['truth_azimuth_deg']:.1f} | "
            f"{match['estimated_azimuth_deg']:.2f} | {match['azimuth_error_deg']:.2f} |"
        )
    lines.append("")

    lines.append("## 二、检测事件与定位")
    lines.append("")
    lines.append("| 事件 | 类型 | 区间(s) | 峰值频带 | 平坦度 | 检测置信 | 方位估计° | 真值误差° | 交叉差° | 定位置信 | 选择方法 |")
    lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---|")
    truth_by_event = {match["event_id"]: match for match in truth_check.get("matches", [])}
    for event in events:
        loc = event.get("localization", {})
        truth_match = truth_by_event.get(event["event_id"], {})
        lines.append(
            f"| `{event['event_id']}` | {event['event_type']} | {event['start_s']:.2f}–{event['end_s']:.2f} | "
            f"{event.get('peak_band_label')} | {event.get('mean_flatness'):.3f} | "
            f"{event.get('detection_confidence'):.2f} | {loc.get('solver_azimuth_deg'):.2f} | "
            f"{truth_match.get('azimuth_error_deg', '')} | {loc.get('geometry_cross_check_diff_deg'):.2f} | "
            f"{loc.get('azimuth_confidence'):.2f} | {loc.get('selected_method')}/{loc.get('selected_chunk')} |"
        )
    lines.append("")

    lines.append("## 三、预案步骤匹配")
    lines.append("")
    lines.append("| 步骤 | 顺序 | 要求类型 | 目标±容差(s) | 容差窗(s) | 匹配事件 | 时刻偏移(s) | 作业点方位命中 | 考评状态 | 依据 |")
    lines.append("|---|---:|---|---|---|---|---:|---|---|---|")
    for result in matching["step_results"]:
        az = result.get("azimuth_check") or {}
        window = f"[{result['window_start_s']:.2f}, {result['window_end_s']:.2f}]"
        target = f"{result['target_time_s']:.2f}±{result['tolerance_s']:.2f}"
        matched = f"`{result['matched_event_id']}`" if result.get("matched_event_id") else "—"
        offset = f"{result['time_offset_s']:+.2f}" if result.get("time_offset_s") is not None else "—"
        if az:
            az_text = f"{az['azimuth_error_to_point_deg']:.2f}°/{'命中' if az['azimuth_hit'] else '超差'}"
        else:
            nearest = result.get("nearest_event_id")
            az_text = f"未匹配；最近 `{nearest}`" if nearest else "无同类事件"
        lines.append(
            f"| `{result['step_id']}` | {result['order']} | {result['required_type']} | {target} | {window} | "
            f"{matched} | {offset} | {az_text} | **{result['summary_status']}** | {result['reason']} |"
        )
    lines.append("")

    lines.append("## 四、遗漏与越序证据")
    lines.append("")
    omissions = [finding for finding in findings if finding["kind"] == "omission"]
    orders = [finding for finding in findings if finding["kind"] == "out_of_order"]
    lines.append(f"### 遗漏步骤（{len(omissions)} 项）")
    lines.append("")
    if not omissions:
        lines.append("- 无遗漏步骤：所有预案步骤均有类型相符且位于容差窗内的唯一匹配事件。")
    for finding in omissions:
        evidence = finding["evidence"]
        lines.append(
            f"- `{finding['finding_id']}`：{finding['title']}。原因代码 `{finding['reason_code']}`；{finding['reason']} "
            f"证据事件 `{finding.get('event_id') or '无'}`，作业点 `{evidence.get('work_point_id')}`。"
        )
    lines.append("")
    lines.append(f"### 越序事件（{len(orders)} 条事件对证据）")
    lines.append("")
    if not orders:
        lines.append("- 未发现违反预案顺序的事件对。")
    for finding in orders:
        pair = finding["evidence"]
        relation = "相邻预案步骤" if pair["adjacent_plan_steps"] else "跨步骤顺序"
        lines.append(
            f"- `{finding['finding_id']}`（{relation}）：`{pair['event_b_id']}`({pair['event_b_type']},"
            f"{pair['event_b_start_s']:.2f}s) 早于 `{pair['event_a_id']}`({pair['event_a_type']},"
            f"{pair['event_a_start_s']:.2f}s)，实际时刻差 Δ={pair['delta_b_minus_a_s']:+.2f}s"
            f"（晚步骤事件减早步骤事件），重叠 {pair['overlap_duration_s']:.2f}s；"
            f"涉及 `{pair['step_a']}` {pair['step_a_name']} → `{pair['step_b']}` {pair['step_b_name']}。"
        )
    lines.append("")

    lines.append("## 五、未识别事件人工复核清单")
    lines.append("")
    if not unrecognized:
        lines.append("- 没有未识别事件。")
    else:
        lines.append("| 事件 | 区间(s) | 主要频带 | 平坦度 | 持续(s) | 平均能量(dB) | 频谱判定依据 |")
        lines.append("|---|---|---|---:|---:|---:|---|")
        for item in unrecognized:
            evidence = item["spectral_evidence"]
            band = evidence["primary_band_label"]
            lines.append(
                f"| `{item['event_id']}` | {item['start_s']:.2f}–{item['end_s']:.2f} | {band} | "
                f"{evidence['mean_spectral_flatness']:.3f} | {item['duration_s']:.2f} | "
                f"{evidence['mean_rms_db']:.1f} | {item['review_basis_text']} |"
            )
    lines.append("")

    lines.append("## 六、考评结论")
    lines.append("")
    for result in matching["step_results"]:
        refs = []
        if result.get("matched_event_id"):
            refs.append(f"匹配事件 `{result['matched_event_id']}`")
        if result.get("nearest_event_id"):
            refs.append(f"最近同类事件 `{result['nearest_event_id']}`")
        if result.get("order_finding_ids"):
            refs.append("越序证据 " + ", ".join(f"`{fid}`" for fid in result["order_finding_ids"]))
        status = result["summary_status"]
        lines.append(
            f"- `{result['step_id']}` {result['step_name']}：结论为**{status}**。"
            f"{result['reason']} 回指编号：{', '.join(refs) if refs else '无事件'}。"
        )
    if orders:
        lines.append("- 顺序裁定：越序结论不依赖人耳排列，已由事件起点时间差和多通道定位/检测编号固化；"
                     "提前事件不会被强行分配给合规步骤，合规同类事件仍独立匹配。")
    if unrecognized:
        lines.append(f"- 人工复核：{', '.join('`' + item['event_id'] + '`' for item in unrecognized)} "
                     "已进入未识别清单并附频谱证据，未静默丢弃或并入预案步骤。")
    lines.append("")
    lines.append("## 七、持久化与复核入口")
    lines.append("")
    lines.append(f"- SQLite 文件：`{run.get('sqlite_path')}`。")
    if db_counts:
        lines.append("- 表行数：" + "；".join(f"`{table}`={count}" for table, count in sorted(db_counts.items())))
    lines.append("- 可按事件编号查询：`SELECT * FROM v_event_step_mapping WHERE event_id='EV-001';`")
    lines.append("- 可按步骤编号查询：`SELECT * FROM step_results WHERE step_id='S3';`")
    lines.append("- 可回看判定依据：`SELECT finding_id,kind,title,evidence_json FROM findings;`")
    lines.append("- 结构化文件：`events.csv`、`step_mapping.csv`、`event_step_mapping.csv`、"
                 "`omission_order.csv`、`unrecognized_events.csv`、`truth_check.json`、`frame_features.csv`。")
    lines.append("")
    return "\n".join(lines)
