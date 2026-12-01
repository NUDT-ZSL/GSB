from __future__ import annotations

from typing import Any

from .util import angle_diff_deg


def build_findings(events: list[dict[str, Any]], plan: dict[str, Any], matching: dict[str, Any]) -> list[dict[str, Any]]:
    event_by_id = {event["event_id"]: event for event in events}
    step_by_id = {step["step_id"]: step for step in plan["steps"]}
    result_by_step = {item["step_id"]: item for item in matching["step_results"]}
    findings: list[dict[str, Any]] = []

    for step_result in matching["step_results"]:
        if step_result["completion_status"] == "omitted":
            step = step_by_id[step_result["step_id"]]
            evidence = {
                "required_type": step["required_type"],
                "target_time_s": step["target_time_s"],
                "tolerance_s": step["tolerance_s"],
                "window_start_s": step["window_start_s"],
                "window_end_s": step["window_end_s"],
                "reason_code": step_result["reason_code"],
                "nearest_event_id": step_result.get("nearest_event_id"),
                "nearest_event_start_s": step_result.get("nearest_event_start_s"),
                "nearest_time_offset_s": step_result.get("nearest_time_offset_s"),
                "work_point_id": step["work_point"]["point_id"],
            }
            findings.append({
                "finding_id": f"F-OM-{step_result['step_id']}",
                "kind": "omission",
                "severity": "critical",
                "step_id": step_result["step_id"],
                "step_name": step_result["step_name"],
                "event_id": step_result.get("nearest_event_id"),
                "related_step_id": None,
                "related_event_id": None,
                "pair_relation": None,
                "delta_s": step_result.get("nearest_time_offset_s"),
                "reason_code": step_result["reason_code"],
                "title": f"步骤 {step_result['step_id']} {step_result['step_name']} 未满足",
                "reason": step_result["reason"],
                "evidence": evidence,
            })

    order_pairs: list[dict[str, Any]] = []
    ordered_steps = sorted(plan["steps"], key=lambda item: item["order"])
    for index_a, step_a in enumerate(ordered_steps):
        for step_b in ordered_steps[index_a + 1:]:
            events_a = [event for event in events if event["event_type"] == step_a["required_type"]]
            events_b = [event for event in events if event["event_type"] == step_b["required_type"]]
            adjacent = int(step_b["order"] - step_a["order"]) == 1
            for event_a in events_a:
                for event_b in events_b:
                    delta = float(event_b["start_s"]) - float(event_a["start_s"])
                    if delta < -0.05:
                        overlap_start = max(float(event_a["start_s"]), float(event_b["start_s"]))
                        overlap_end = min(float(event_a["end_s"]), float(event_b["end_s"]))
                        overlap_duration = max(0.0, overlap_end - overlap_start)
                        pair = {
                            "step_a": step_a["step_id"],
                            "step_a_name": step_a["name"],
                            "step_b": step_b["step_id"],
                            "step_b_name": step_b["name"],
                            "adjacent_plan_steps": adjacent,
                            "event_a_id": event_a["event_id"],
                            "event_a_type": event_a["event_type"],
                            "event_a_start_s": event_a["start_s"],
                            "event_a_end_s": event_a["end_s"],
                            "event_b_id": event_b["event_id"],
                            "event_b_type": event_b["event_type"],
                            "event_b_start_s": event_b["start_s"],
                            "event_b_end_s": event_b["end_s"],
                            "delta_b_minus_a_s": round(delta, 6),
                            "violation_magnitude_s": round(-delta, 6),
                            "overlap_duration_s": round(overlap_duration, 6),
                        }
                        order_pairs.append(pair)
                        finding_id = f"F-OO-{step_a['step_id']}-{step_b['step_id']}-{event_b['event_id']}"
                        findings.append({
                            "finding_id": finding_id,
                            "kind": "out_of_order",
                            "severity": "major",
                            "step_id": step_a["step_id"],
                            "step_name": step_a["name"],
                            "event_id": event_a["event_id"],
                            "related_step_id": step_b["step_id"],
                            "related_event_id": event_b["event_id"],
                            "pair_relation": "adjacent_plan_pair" if adjacent else "cross_step_pair",
                            "delta_s": round(delta, 6),
                            "reason_code": "sequence_reversed",
                            "title": (
                                f"越序：{step_b['step_id']} 类事件 {event_b['event_id']} 早于 "
                                f"{step_a['step_id']} 类事件 {event_a['event_id']}"
                            ),
                            "reason": (
                                f"预案要求 {step_a['step_id']}({step_a['name']}) 先于 "
                                f"{step_b['step_id']}({step_b['name']})；实际 {event_b['event_id']} 起点 "
                                f"{event_b['start_s']:.2f}s，比 {event_a['event_id']} 起点 "
                                f"{event_a['start_s']:.2f}s 早 {abs(delta):.2f}s"
                                + ("，两事件时间窗重叠。" if overlap_duration > 0.05 else "，两事件未重叠。")
                            ),
                            "evidence": pair,
                        })

    for step_result in matching["step_results"]:
        step_id = step_result["step_id"]
        if step_result["completion_status"] != "completed":
            step_result["sequence_status"] = "missing_or_out_of_tolerance"
            step_result["summary_status"] = "遗漏"
            continue
        owning_violations = [
            finding for finding in findings
            if finding["kind"] == "out_of_order"
            and finding.get("related_step_id") == step_id
            and any(
                event["event_id"] == finding.get("related_event_id")
                and event["event_type"] == step_result["required_type"]
                for event in events
            )
        ]
        if owning_violations:
            step_result["sequence_status"] = "violation_present"
            step_result["summary_status"] = "越序"
            step_result["order_violation_event_ids"] = sorted({
                finding["related_event_id"] for finding in owning_violations if finding.get("related_event_id")
            })
            step_result["order_finding_ids"] = [finding["finding_id"] for finding in owning_violations]
        else:
            step_result["sequence_status"] = "on_order"
            step_result["summary_status"] = "已完成"

    unrecognized: list[dict[str, Any]] = []
    for event in events:
        if event["event_type"] != "unknown":
            continue
        localization = event.get("localization", {})
        evidence = {
            "primary_band_label": event.get("peak_band_label"),
            "primary_band_hz": [event.get("peak_band_low_hz"), event.get("peak_band_high_hz")],
            "peak_frequency_hz": event.get("peak_frequency_hz"),
            "mean_spectral_flatness": event.get("mean_flatness"),
            "mean_zero_crossing_rate": event.get("mean_zcr"),
            "duration_s": event.get("duration_s"),
            "mean_rms_db": event.get("mean_rms_db"),
            "peak_frame_rms_db": event.get("peak_frame_rms_db"),
            "peak_amplitude": event.get("peak_amplitude"),
            "segment_rms": event.get("segment_rms"),
            "detection_confidence": event.get("detection_confidence"),
            "azimuth_estimate_deg": localization.get("solver_azimuth_deg"),
            "azimuth_confidence": localization.get("azimuth_confidence"),
            "review_reason": event.get("review_reason", "频谱不满足四类动作声先验，需人工复核"),
        }
        unrecognized.append({
            "event_id": event["event_id"],
            "event_type": "unknown",
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "duration_s": event["duration_s"],
            "spectral_evidence": evidence,
            "review_basis_text": (
                f"主要频带 {event.get('peak_band_label')} "
                f"({event.get('peak_band_low_hz'):g}-{event.get('peak_band_high_hz'):g}Hz)，"
                f"峰值频率 {event.get('peak_frequency_hz'):g}Hz，平均谱平坦度 "
                f"{event.get('mean_flatness'):.3f}，过零率 {event.get('mean_zcr'):.3f}，"
                f"持续 {event.get('duration_s'):.2f}s，平均能量 {event.get('mean_rms_db'):.1f}dBFS、"
                f"峰值帧 {event.get('peak_frame_rms_db'):.1f}dBFS；"
                f"{event.get('review_reason', '未匹配已知动作声频谱先验')}。"
            ),
        })
        findings.append({
            "finding_id": f"F-UR-{event['event_id']}",
            "kind": "unrecognized",
            "severity": "review",
            "step_id": None,
            "step_name": None,
            "event_id": event["event_id"],
            "related_step_id": None,
            "related_event_id": None,
            "pair_relation": None,
            "delta_s": None,
            "reason_code": "needs_manual_review",
            "title": f"未识别事件 {event['event_id']} 需人工复核",
            "reason": evidence["review_reason"] if isinstance(evidence["review_reason"], str) else "频谱证据不足",
            "evidence": evidence,
        })

    return findings


def order_pair_rows(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [finding["evidence"] for finding in findings if finding["kind"] == "out_of_order"]


def build_unrecognized_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unrecognized: list[dict[str, Any]] = []
    for event in events:
        if event["event_type"] != "unknown":
            continue
        localization = event.get("localization", {})
        evidence = {
            "primary_band_label": event.get("peak_band_label"),
            "primary_band_hz": [event.get("peak_band_low_hz"), event.get("peak_band_high_hz")],
            "peak_frequency_hz": event.get("peak_frequency_hz"),
            "mean_spectral_flatness": event.get("mean_flatness"),
            "mean_zero_crossing_rate": event.get("mean_zcr"),
            "duration_s": event.get("duration_s"),
            "mean_rms_db": event.get("mean_rms_db"),
            "peak_frame_rms_db": event.get("peak_frame_rms_db"),
            "peak_amplitude": event.get("peak_amplitude"),
            "segment_rms": event.get("segment_rms"),
            "detection_confidence": event.get("detection_confidence"),
            "azimuth_estimate_deg": localization.get("solver_azimuth_deg"),
            "azimuth_confidence": localization.get("azimuth_confidence"),
            "review_reason": event.get("review_reason", "频谱不满足四类动作声先验，需人工复核"),
        }
        review_text = (
            f"主要频带 {event.get('peak_band_label')} "
            f"({event.get('peak_band_low_hz'):g}-{event.get('peak_band_high_hz'):g}Hz)，"
            f"峰值频率 {event.get('peak_frequency_hz'):g}Hz，平均谱平坦度 "
            f"{event.get('mean_flatness'):.3f}，过零率 {event.get('mean_zcr'):.3f}，"
            f"持续 {event.get('duration_s'):.2f}s，平均能量 {event.get('mean_rms_db'):.1f}dBFS、"
            f"峰值帧 {event.get('peak_frame_rms_db'):.1f}dBFS；"
            f"{event.get('review_reason', '未匹配已知动作声频谱先验')}。"
        )
        unrecognized.append({
            "event_id": event["event_id"],
            "event_type": "unknown",
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "duration_s": event["duration_s"],
            "spectral_evidence": evidence,
            "review_basis_text": review_text,
        })
    return unrecognized
