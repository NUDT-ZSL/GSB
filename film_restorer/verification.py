"""Acceptance checks, artifact audit and master-delivery decision."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import sha256_file, write_json


def _check(
    check_id: str,
    title: str,
    passed: bool,
    *,
    evidence: Any = None,
    failures: list[Any] | None = None,
) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "title": title,
        "status": "PASS" if passed else "FAIL",
        "passed": bool(passed),
        "evidence": evidence,
        "failures": failures or [],
    }


def build_verification(
    run_result: dict[str, Any],
    incremental_report: dict[str, Any],
    reproducibility_report: dict[str, Any],
    output_dir: Path | str,
    *,
    query_frame: int,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    report = run_result["report"]
    shots = run_result["shot_reports"]
    audio = report["audio"]
    frame_info = report["frame_map"]
    tolerances = run_result["config"]["tolerances"]

    period_failures = [
        {
            "shot_id": shot["shot_id"],
            "error": shot["period_error_frames"],
            "tolerance": shot["period_tolerance_frames"],
            "deviation_sources": shot["deviation_sources"],
        }
        for shot in shots
        if not shot["period_check_pass"]
    ]
    amplitude_failures = [
        {
            "shot_id": shot["shot_id"],
            "error": shot["amplitude_error"],
            "relative_error": shot["amplitude_relative_error"],
            "deviation_sources": shot["deviation_sources"],
        }
        for shot in shots
        if not shot["amplitude_check_pass"]
    ]
    pure_failures = [
        {
            "shot_id": shot["shot_id"],
            "residual": shot["after_flicker_amplitude"],
            "threshold": shot["pure_sine_residual_threshold"],
        }
        for shot in shots
        if shot["pure_sine"] and not shot["pure_sine_suppression_pass"]
    ]
    delivery_failures = [
        {
            "shot_id": shot["shot_id"],
            "residual": shot["after_flicker_amplitude"],
            "threshold": shot["delivery_residual_threshold"],
        }
        for shot in shots
        if not shot["delivery_residual_pass"]
    ]
    gap_failures = audio["gap_match"]["missing"] + audio["gap_match"]["extra"]
    pop_failures = audio["pop_match"]["missing"] + audio["pop_match"]["extra"]
    fill_failures = [
        item for item in audio["fill_reconciliation"]["checks"] if not item["pass"]
    ]
    frame_failures = frame_info["compare_truth"]["mismatches"]
    sync_failures = []
    if not frame_info["av_sync"]["same_time_base"]:
        sync_failures.append(frame_info["av_sync"])
    if not frame_info["av_sync"]["frame_gap_check_pass"]:
        sync_failures.extend(
            {
                "gap_id": gap_id,
                "detail": value,
            }
            for gap_id, value in frame_info["gap_frame_compare"].items()
            if not value["pass"]
        )
    if not frame_info["av_sync"]["frame_pop_check_pass"]:
        sync_failures.extend(
            {
                "pop_id": pop_id,
                "detail": value,
            }
            for pop_id, value in frame_info["pop_frame_compare"].items()
            if not value["pass"]
        )

    required_artifacts = [
        "report.json",
        "flicker_report.json",
        "flicker_frames.csv",
        "flicker_corrected.npy",
        "audio_report.json",
        "soundtrack_filled.wav",
        "frame_map.json",
        "frame_map.csv",
        "merged_diagnostic.json",
        "diagnostic_timeline.svg",
        "incremental_report.json",
        "reproducibility.json",
        f"frame_queries/frame_{query_frame:05d}.json",
    ]
    required_artifacts.extend(
        f"fill_candidates/{item['gap_id']}.npy" for item in run_result["fill_results"]
    )
    missing_artifacts = [
        relative for relative in required_artifacts if not (output_dir / relative).is_file()
    ]

    checks = [
        _check(
            "F1",
            "逐镜头闪烁周期与内嵌真值一致",
            report["flicker"]["all_period_checks_pass"],
            evidence={
                "tolerance_frames": float(tolerances["period_frames"]),
                "max_error_frames": max(
                    float(shot["period_error_frames"]) for shot in shots
                ),
            },
            failures=period_failures,
        ),
        _check(
            "F2",
            "逐镜头闪烁幅值与内嵌真值一致",
            report["flicker"]["all_amplitude_checks_pass"],
            evidence={
                "max_absolute_error": max(float(shot["amplitude_error"]) for shot in shots),
                "max_relative_error": max(
                    float(shot["amplitude_relative_error"]) for shot in shots
                ),
            },
            failures=amplitude_failures,
        ),
        _check(
            "F3",
            "纯正弦亮度段校正后幅值衰减到阈值以下",
            report["flicker"]["all_pure_sine_checks_pass"],
            evidence={
                "threshold": float(tolerances["pure_sine_residual_amplitude"]),
                "pure_sine_shots": [
                    {
                        "shot_id": shot["shot_id"],
                        "before": shot["estimated_amplitude"],
                        "after": shot["after_flicker_amplitude"],
                    }
                    for shot in shots
                    if shot["pure_sine"]
                ],
            },
            failures=pure_failures,
        ),
        _check(
            "F4",
            "所有镜头闪烁残差达到交付阈值",
            report["flicker"]["all_delivery_residual_checks_pass"],
            evidence={
                "threshold": float(tolerances["max_delivery_flicker_residual"]),
                "max_residual": max(float(shot["after_flicker_amplitude"]) for shot in shots),
            },
            failures=delivery_failures,
        ),
        _check(
            "A1",
            "静音缺口起止采样点与真值一致",
            audio["gap_match"]["all_pass"],
            evidence={
                "tolerance_samples": int(tolerances["audio_sample"]),
                "truth_count": audio["gap_match"]["truth_count"],
                "detected_count": audio["gap_match"]["detected_count"],
                "max_start_error": audio["gap_match"]["max_start_error"],
                "max_end_error": audio["gap_match"]["max_end_error"],
            },
            failures=gap_failures,
        ),
        _check(
            "A2",
            "爆音采样位置与瞬态真值一致",
            audio["pop_match"]["all_pass"],
            evidence={
                "tolerance_samples": int(tolerances["audio_sample"]),
                "truth_count": audio["pop_match"]["truth_count"],
                "detected_count": audio["pop_match"]["detected_count"],
                "max_error": audio["pop_match"]["max_error"],
            },
            failures=pop_failures,
        ),
        _check(
            "A3",
            "锚点填补清单命中不可填补缺口并标注可填锚点",
            audio["fill_reconciliation"]["all_pass"]
            and audio["injected_unfillable_all_detected"],
            evidence={
                "injected_unfillable_gap_ids": audio["injected_unfillable_gap_ids"],
                "detected_unfillable_gap_ids": audio["detected_unfillable_gap_ids"],
                "residual_gaps": audio["residual_gaps"],
                "anchor_tolerance_samples": int(tolerances["anchor_sample"]),
            },
            failures=fill_failures,
        ),
        _check(
            "A4",
            "填补后爆音瞬态不漂移",
            audio["transient_no_drift_pass"],
            evidence={
                "max_shift_samples": audio["transient_max_shift_samples"],
                "post_fill_pop_match": audio["post_fill_pop_match"],
            },
            failures=[] if audio["transient_no_drift_pass"] else [audio["post_fill_pop_match"]],
        ),
        _check(
            "M1",
            "声轨采样点与画面帧号逐帧对照真值",
            frame_info["compare_truth"]["all_pass"],
            evidence={
                "matched_frame_count": frame_info["compare_truth"]["matched_frame_count"],
                "expected_frame_count": frame_info["compare_truth"]["expected_frame_count"],
                "actual_frame_count": frame_info["compare_truth"]["actual_frame_count"],
                "first_mismatch_frame": frame_info["compare_truth"]["first_mismatch_frame"],
            },
            failures=frame_failures,
        ),
        _check(
            "M2",
            "缺口所在帧与爆音所在帧与真值一致",
            frame_info["av_sync"]["frame_gap_check_pass"]
            and frame_info["av_sync"]["frame_pop_check_pass"],
            evidence={
                "gap_frame_compare": frame_info["gap_frame_compare"],
                "pop_frame_compare": frame_info["pop_frame_compare"],
            },
            failures=sync_failures,
        ),
        _check(
            "M3",
            "音画边界同处一个时间基准",
            frame_info["av_sync"]["same_time_base"],
            evidence=frame_info["av_sync"],
            failures=[] if frame_info["av_sync"]["same_time_base"] else [frame_info["av_sync"]],
        ),
        _check(
            "I1",
            "单缺口参数调整后局部重算与全量逐采样一致",
            incremental_report["status"] == "PASS",
            evidence={
                "adjusted_gap_id": incremental_report["adjusted_gap_id"],
                "affected_samples": incremental_report["affected_samples"],
                "first_divergence_sample": incremental_report["sample_comparison"][
                    "first_divergence_sample"
                ],
                "first_divergence_gap_id": incremental_report["sample_comparison"][
                    "first_divergence_gap_id"
                ],
                "affected_max_abs_difference": incremental_report["sample_comparison"][
                    "affected_max_abs_difference"
                ],
                "untouched_vs_baseline_max_abs_difference": incremental_report[
                    "sample_comparison"
                ]["untouched_vs_baseline_max_abs_difference"],
            },
            failures=[] if incremental_report["status"] == "PASS" else [incremental_report],
        ),
        _check(
            "D1",
            "两次固定种子生成逐字节一致",
            reproducibility_report["byte_identical"],
            evidence={
                "file_count": reproducibility_report["file_count"],
                "first_mismatch": reproducibility_report["first_mismatch"],
            },
            failures=reproducibility_report["mismatched_files"],
        ),
        _check(
            "ART",
            "报告、清单、PCM、诊断图与帧查询产物齐全",
            not missing_artifacts,
            evidence={
                "required_count": len(required_artifacts),
                "missing": missing_artifacts,
            },
            failures=missing_artifacts,
        ),
    ]

    technical_pass = all(item["passed"] for item in checks)
    residual_gaps = audio["residual_gaps"]
    blockers: list[dict[str, Any]] = []
    if residual_gaps:
        blockers.append(
            {
                "code": "UNFILLABLE_AUDIO_RESIDUAL",
                "message": "仍存在无法由现有瞬态锚点与可用区间重建的声轨缺口，完整母版交付前必须人工补回。",
                "gap_ids": [item["gap_id"] for item in residual_gaps],
                "residual_spans": residual_gaps,
            }
        )
    if not report["flicker"]["all_delivery_residual_checks_pass"]:
        blockers.append(
            {
                "code": "FLICKER_RESIDUAL_OVER_DELIVERY_THRESHOLD",
                "message": "至少一个镜头校正后的闪烁残差仍高于交付阈值。",
            }
        )
    if not technical_pass:
        blockers.append(
            {
                "code": "TECHNICAL_VERIFICATION_FAILED",
                "message": "至少一个处理一致性验收项未通过，请查看失败项。",
                "failed_checks": [
                    item["check_id"] for item in checks if not item["passed"]
                ],
            }
        )

    master_ready = bool(technical_pass and not residual_gaps)
    decision = (
        "MASTER_READY"
        if master_ready
        else "NOT_MASTER_READY_RESIDUAL_AUDIO_GAP"
        if technical_pass
        else "NOT_MASTER_READY_TECHNICAL_FAILURE"
    )
    report_payload = {
        "schema_version": "1.0",
        "technical_acceptance_pass": bool(technical_pass),
        "master_ready": master_ready,
        "decision": decision,
        "delivery_statement": (
            "可作为修复母版交付。"
            if master_ready
            else "不可作为完整修复母版交付；处理链路已通过技术核验，但仍存在不可填补声轨缺口。"
            if technical_pass
            else "不可作为修复母版交付；处理链路存在未通过的验收项。"
        ),
        "blockers": blockers,
        "residual_audio_gaps": residual_gaps,
        "checks": checks,
        "check_summary": {
            "total": len(checks),
            "passed": sum(1 for item in checks if item["passed"]),
            "failed": sum(1 for item in checks if not item["passed"]),
        },
        "flicker_metrics": {
            shot["shot_id"]: {
                "true_period_frames": shot["true_period_frames"],
                "estimated_period_frames": shot["estimated_period_frames"],
                "period_error_frames": shot["period_error_frames"],
                "true_amplitude": shot["true_amplitude"],
                "estimated_amplitude": shot["estimated_amplitude"],
                "frequency_confidence": shot["frequency_confidence"],
                "after_residual_amplitude": shot["after_flicker_amplitude"],
            }
            for shot in shots
        },
        "audio_metrics": {
            "gaps_matched": len(audio["gap_match"]["matched"]),
            "gap_truth_count": audio["gap_match"]["truth_count"],
            "pops_matched": len(audio["pop_match"]["matched"]),
            "pop_truth_count": audio["pop_match"]["truth_count"],
            "unfillable_gap_ids": audio["detected_unfillable_gap_ids"],
            "residual_gap_count": len(residual_gaps),
            "transient_max_shift_samples": audio["transient_max_shift_samples"],
        },
        "artifact_hashes": {
            relative: sha256_file(output_dir / relative)
            for relative in required_artifacts
            if (output_dir / relative).is_file()
        },
    }
    write_json(output_dir / "verification_report.json", report_payload)
    write_json(output_dir / "verdict.json", {
        "technical_acceptance_pass": report_payload["technical_acceptance_pass"],
        "master_ready": report_payload["master_ready"],
        "decision": report_payload["decision"],
        "delivery_statement": report_payload["delivery_statement"],
        "blockers": report_payload["blockers"],
    })
    _write_markdown(run_result, incremental_report, report_payload, output_dir)
    return report_payload


def _write_markdown(
    run_result: dict[str, Any],
    incremental_report: dict[str, Any],
    verification: dict[str, Any],
    output_dir: Path,
) -> None:
    shots = run_result["shot_reports"]
    audio = run_result["report"]["audio"]
    frame_info = run_result["report"]["frame_map"]
    lines: list[str] = []
    lines.append("# 胶片闪烁与声轨修复验收报告")
    lines.append("")
    lines.append(f"**判定：{verification['delivery_statement']}**")
    lines.append("")
    lines.append(f"- 决策代码：`{verification['decision']}`")
    lines.append(
        f"- 技术核验：`{'PASS' if verification['technical_acceptance_pass'] else 'FAIL'}`"
    )
    lines.append(
        f"- 验收项：{verification['check_summary']['passed']}/"
        f"{verification['check_summary']['total']} 通过"
    )
    lines.append("")
    if verification["blockers"]:
        lines.append("## 交付阻断项")
        lines.append("")
        for blocker in verification["blockers"]:
            gap_text = (
                "，缺口 " + ", ".join(blocker["gap_ids"])
                if blocker.get("gap_ids")
                else ""
            )
            lines.append(f"- `{blocker['code']}`：{blocker['message']}{gap_text}")
        lines.append("")
        lines.append(
            "结论：画面闪烁与声轨处理链路可复现、可核验，但不可填补缺口仍留在声轨中；"
            "完整修复母版必须先用同源段落、人工录音或其他授权素材补回该区间。"
        )
        lines.append("")

    lines.append("## 逐镜头闪烁")
    lines.append("")
    lines.append(
        "| 镜头 | 真值周期 | 估计周期 | 周期误差 | 真值幅值 | 估计幅值 | 频域置信度 | 校正后残差 | 判定 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|:---:|")
    for shot in shots:
        lines.append(
            f"| {shot['shot_id']} | {shot['true_period_frames']:.3f} | "
            f"{shot['estimated_period_frames']:.3f} | {shot['period_error_frames']:.5f} | "
            f"{shot['true_amplitude']:.3f} | {shot['estimated_amplitude']:.3f} | "
            f"{shot['frequency_confidence']:.4f} | {shot['after_flicker_amplitude']:.5f} | "
            f"{shot['status']} |"
        )
    lines.append("")
    lines.append(
        "纯正弦镜头校正后残差分别为："
        + "，".join(
            f"{shot['shot_id']}={shot['after_flicker_amplitude']:.6f}"
            for shot in shots
            if shot["pure_sine"]
        )
        + "。"
    )
    lines.append("")

    lines.append("## 声轨缺口与瞬态")
    lines.append("")
    lines.append(
        f"静音缺口匹配 {len(audio['gap_match']['matched'])}/"
        f"{audio['gap_match']['truth_count']}，最大起点/终点误差 "
        f"{audio['gap_match']['max_start_error']}/"
        f"{audio['gap_match']['max_end_error']} 采样；"
        f"爆音匹配 {len(audio['pop_match']['matched'])}/"
        f"{audio['pop_match']['truth_count']}，最大误差 "
        f"{audio['pop_match']['max_error']} 采样。"
    )
    lines.append("")
    lines.append("| 缺口 | 起止采样 | 状态 | 互相关锚点 | 锚点采样 | 残差区间 |")
    lines.append("|---|---:|---|---|---:|---|")
    for result in run_result["fill_results"]:
        residual_text = (
            "无"
            if not result["residual_spans"]
            else "; ".join(
                f"{item['start_sample']}-{item['end_sample']}"
                for item in result["residual_spans"]
            )
        )
        anchor = "—" if result["anchor_sample"] is None else str(result["anchor_sample"])
        lines.append(
            f"| {result['gap_id']} | {result['start_sample']}-{result['end_sample']} | "
            f"{result['status']} | {result['anchor_pop_id'] or '—'} | {anchor} | "
            f"{residual_text} |"
        )
    lines.append("")
    lines.append(
        f"填补后爆音最大漂移：{audio['transient_max_shift_samples']} 采样；"
        f"不可填补真值：{', '.join(audio['injected_unfillable_gap_ids']) or '无'}；"
        f"检出的残留缺口：{', '.join(item['gap_id'] for item in audio['residual_gaps']) or '无'}。"
    )
    lines.append("")

    lines.append("## 帧号与时间基准")
    lines.append("")
    lines.append(
        f"每帧 {float(frame_info['av_sync']['clock']['samples_per_frame']):g} 采样"
        f"（{frame_info['av_sync']['clock']['rational_clock']}），"
        f"帧号对照逐项一致："
        f"`{frame_info['compare_truth']['matched_frame_count']}/"
        f"{frame_info['compare_truth']['expected_frame_count']}`；"
        f"音画同时间基准：`{frame_info['av_sync']['same_time_base']}`。"
    )
    lines.append("")

    lines.append("## 局部重算")
    lines.append("")
    lines.append(
        f"调整缺口 `{incremental_report['adjusted_gap_id']}`，参数 "
        f"`gain={incremental_report['changed_params']['gain']}`、"
        f"`anchor_offset={incremental_report['changed_params']['anchor_offset_samples']}`；"
        f"受影响帧 {incremental_report['affected_frames']['first']}-"
        f"{incremental_report['affected_frames']['last']}，"
        f"受影响采样 {incremental_report['affected_samples']['start']}-"
        f"{incremental_report['affected_samples']['end']}。"
    )
    comparison = incremental_report["sample_comparison"]
    lines.append(
        f"局部-全量最大差 {comparison['affected_max_abs_difference']:.6f}，"
        f"首个分歧采样 `{comparison['first_divergence_sample']}`，"
        f"未涉及区间最大差 {comparison['untouched_vs_baseline_max_abs_difference']:.6f}。"
    )
    lines.append("")

    lines.append("## 验收项")
    lines.append("")
    lines.append("| 编号 | 项目 | 状态 |")
    lines.append("|---|---|:---:|")
    for check in verification["checks"]:
        lines.append(f"| {check['check_id']} | {check['title']} | {check['status']} |")
    lines.append("")
    lines.append("## 产物")
    lines.append("")
    for name in (
        "report.json",
        "flicker_report.json",
        "flicker_frames.csv",
        "audio_report.json",
        "frame_map.json",
        "frame_map.csv",
        "merged_diagnostic.json",
        "diagnostic_timeline.svg",
        "verification_report.json",
    ):
        lines.append(f"- `{name}`")
    lines.append("")
    (output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")

