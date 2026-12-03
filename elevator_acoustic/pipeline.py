"""Staged, atomic generation and analysis pipeline."""

from __future__ import annotations

import copy
import csv
import json
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from .analysis import analyze_signal, validate_audio_and_truth
from .config import default_config, load_config, validate_config
from .errors import BusinessError
from .evaluation import aggregate_scenarios
from .generator import generate_scene, write_truth_json, write_wav


def _json_dump(path: Path, payload: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _template_payload(templates: list[dict]) -> dict:
    return {"version": 1, "templates": templates}


def load_template_file(path: Path) -> list[dict]:
    if not path.exists():
        raise BusinessError(
            "E_TEMPLATE_MISSING", "参考事件模板文件不存在", {"path": str(path)}
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BusinessError(
            "E_TEMPLATE_INVALID", f"参考模板文件无法解析: {exc}", {"path": str(path)}
        ) from exc
    templates = payload.get("templates") if isinstance(payload, dict) else payload
    if not isinstance(templates, list) or not templates:
        raise BusinessError("E_TEMPLATE_MISSING", "参考事件模板集合为空", {"path": str(path)})
    synthetic = default_config()
    synthetic["templates"] = copy.deepcopy(templates)
    synthetic["events"] = []
    synthetic["calibration_noise_tiers"] = ["medium"]
    synthetic = validate_config(synthetic)
    return synthetic["templates"]


def _output_dirs(root: Path, config: dict) -> tuple[Path, Path, Path, Path]:
    outputs = config.get("outputs", {})
    samples = root / outputs.get("samples_dir", "samples")
    truth = root / outputs.get("truth_dir", "truth")
    results = root / outputs.get("results_dir", "results")
    configs = root / outputs.get("configs_dir", "configs")
    return samples, truth, results, configs


def _commit_stage(stage: Path, root: Path) -> list[str]:
    committed = []
    for source in sorted(stage.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(stage)
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        committed.append(str(relative))
    return committed


def _render_frame_csv(path: Path, features: dict, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    starts = features["starts"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "frame",
                "start_sample",
                "start_seconds",
                "energy_db",
                "spectral_flatness",
                "harmonicity",
                "noise_floor_db",
                "threshold_on_db",
                "threshold_off_db",
                "active",
                "timeline_active",
                "event_index",
                "band_0_250",
                "band_250_800",
                "band_800_2000",
                "band_2000_plus",
            ]
        )
        for index, start in enumerate(starts):
            writer.writerow(
                [
                    index,
                    int(start),
                    round(float(start) / sample_rate, 6),
                    round(float(features["energy_db"][index]), 5),
                    round(float(features["flatness"][index]), 6),
                    round(float(features["harmonicity"][index]), 6),
                    round(float(features["noise_floor_db"][index]), 5),
                    round(float(features["threshold_on_db"][index]), 5),
                    round(float(features["threshold_off_db"][index]), 5),
                    int(bool(features["active"][index])),
                    int(bool(features["timeline_active"][index])),
                    int(features["event_index_per_frame"][index]),
                    round(float(features["band_profile"][index, 0]), 6),
                    round(float(features["band_profile"][index, 1]), 6),
                    round(float(features["band_profile"][index, 2]), 6),
                    round(float(features["band_profile"][index, 3]), 6),
                ]
            )


def _render_events_csv(path: Path, events: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "order",
                "event_id",
                "start_seconds",
                "end_seconds",
                "start_sample",
                "end_sample",
                "event_type",
                "modulation_type",
                "confidence",
                "template_id",
                "dominant_band",
                "rhythm_period_s",
                "harmonicity",
                "energy_contrast_db",
            ]
        )
        for event in events:
            writer.writerow(
                [
                    event["timeline_order"],
                    event["detected_id"],
                    event["start_seconds"],
                    event["end_seconds"],
                    event["start_sample"],
                    event["end_sample"],
                    event["event_type"],
                    event["modulation_type"],
                    event["confidence"],
                    event["template_id"],
                    event["dominant_band"],
                    event["rhythm_period_s"],
                    event["harmonicity"],
                    event["energy_contrast_db"],
                ]
            )


def _render_verification_markdown(path: Path, report: dict) -> None:
    lines = [
        "# 电梯声学核对报告",
        "",
        "## 结论",
        "",
        f"- 主分析噪声档：`{report['primary_noise_tier']}`",
        f"- 可信事件范围：`{report['trusted_scope_text']}`",
        f"- 敲击异响误检集中档：`{report['impact_false_positive_concentration']['noise_tier'] or '未出现'}`",
        "",
        "## 按事件类型与噪声档",
        "",
        "| 事件类型 | 噪声档 | 真值数 | 检出数 | 漏检 | 误检 | 召回率 | 精确率 | 调制准确率 | 边界中位数(ms) | 可信 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for row in report["group_matrix"]:
        lines.append(
            f"| {row['event_type']} | {row['noise_tier']} | {row['truth_count']} | "
            f"{row['detected_count']} | {row['false_negatives']} | {row['false_positives']} | "
            f"{row['recall']:.3f} | {row['precision']:.3f} | {row['modulation_accuracy']:.3f} | "
            f"{row['boundary_median_ms'] if row['boundary_median_ms'] is not None else '-'} | "
            f"{'是' if row['trusted'] else '否'} |"
        )
    lines.extend(
        [
            "",
            "## 门限检测与独立参考检测器",
            "",
            "| 噪声档 | 匹配事件 | 仅门限检出 | 仅参考检出 | 边界中位数(ms) | 一致率 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for scenario in report["scenarios"]:
        cross = scenario["threshold_vs_reference"]
        lines.append(
            f"| {scenario['noise_tier']} | {cross['matched_events']} | {cross['primary_only']} | "
            f"{cross['reference_only']} | {cross['boundary_median_ms'] or '-'} | "
            f"{cross['agreement_ratio']:.3f} |"
        )
    lines.extend(
        [
            "",
            "## 逐帧核对（主噪声档）",
            "",
            f"- 时间线活动标记：precision={report['primary_frame_metrics']['timeline_active']['precision']:.3f}，"
            f"recall={report['primary_frame_metrics']['timeline_active']['recall']:.3f}",
            f"- 原始双门限活动标记：precision={report['primary_frame_metrics']['raw_gate_activity']['precision']:.3f}，"
            f"recall={report['primary_frame_metrics']['raw_gate_activity']['recall']:.3f}",
            "",
            "## 可信条件说明",
            "",
            "- 可信判定要求：召回率与精确率均不低于 0.80，类型/调制准确率不低于 0.75，边界误差中位数不超过 200 ms。",
            "- 未列出的“事件类型 + 噪声档”组合，不应仅凭本工具输出直接派单。",
            "- 参考检测器采用全段分位底噪与包络滞回，独立于主检测器的因果滑动分位门限。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _render_analysis_markdown(path: Path, result: dict, evidence: list[dict]) -> None:
    lines = [
        "# 电梯异响分析结果",
        "",
        f"- 录音时长：{result['audio']['duration_seconds']:.3f} s",
        f"- 采样率：{result['audio']['sample_rate']} Hz",
        f"- 噪声档：{result['audio']['noise_tier']}（{result['audio']['noise_description']}）",
        "",
        "## 事件时间线",
        "",
        "| 序号 | 起(s) | 止(s) | 类型 | 调制 | 置信度 | 匹配模板 | 主频段 |",
        "|---:|---:|---:|---|---|---:|---|---|",
    ]
    for event in result["events"]:
        lines.append(
            f"| {event['timeline_order']} | {event['start_seconds']:.3f} | "
            f"{event['end_seconds']:.3f} | {event['label_zh']} | {event['modulation_type']} | "
            f"{event['confidence']:.3f} | {event['template_id']} | {event['dominant_band']} |"
        )
    lines.extend(["", "## 敲击异响证据", ""])
    if evidence:
        for item in evidence:
            interval = item["recording_interval"]
            lines.append(
                f"- `{item['evidence_id']}`：回看 {interval['start_seconds']:.3f}–"
                f"{interval['end_seconds']:.3f} s；重复周期 "
                f"{item['rhythm_evidence']['repetition_period_s']:.3f} s；"
                f"峰值高于背景 {item['energy_evidence']['peak_to_background_db']:.1f} dB；"
                f"置信度 {item['confidence']:.3f}。"
            )
            lines.append(f"  - {item['recommended_action']}")
    else:
        lines.append("- 本次未检出需派单的敲击类瞬态异响。")
    lines.extend(
        [
            "",
            "## 判定依据",
            "",
            "- 稳态与瞬态由能量包络起伏速率、包络峰值因子和谐波性共同判定；模板再按频段分布、节奏周期和时长匹配。",
            "- `results/frame_features.csv` 保留逐帧能量、谱平坦度、谐波性、历史噪声底与双门限，可逐帧复核。",
            "- 置信度不是检修结论；请结合 `results/impact_evidence.json` 中的可回看区间和可信噪声范围使用。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _public_event(event: dict) -> dict:
    keys = (
        "timeline_order",
        "detected_id",
        "start_seconds",
        "end_seconds",
        "start_sample",
        "end_sample",
        "start_frame",
        "end_frame",
        "peak_frame",
        "peak_seconds",
        "event_type",
        "label_zh",
        "modulation_type",
        "confidence",
        "modulation_confidence",
        "template_id",
        "template_match_cost",
        "template_cost_components",
        "dominant_band",
        "band_profile",
        "duration_s",
        "rhythm_period_s",
        "modulation_rate_hz",
        "harmonicity",
        "flatness",
        "crest_db",
        "energy_contrast_db",
        "background_db",
        "envelope_peak_count",
        "evidence",
    )
    return {key: event[key] for key in keys if key in event}


def _execute_full(config: dict, root: Path) -> dict:
    sample_rate = int(config["sample_rate"])
    frame_length = int(config["analysis"]["frame_length"])
    if frame_length > int(config["duration_samples"]):
        raise BusinessError(
            "E_FRAME_LONGER_THAN_CLIP",
            "帧长大于生成片段长度",
            {"frame_length": frame_length, "duration_samples": int(config["duration_samples"])},
        )
    tiers = list(config["calibration_noise_tiers"])
    primary_tier = config["noise_tier"]
    scenes = {}
    for tier in tiers:
        audio, truth = generate_scene(config, tier)
        validate_audio_and_truth(
            np.asarray(audio),
            sample_rate,
            truth,
            config["analysis"],
            expected_sample_rate=sample_rate,
        )
        scenes[tier] = (audio, truth)

    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".elevator_stage_", dir=str(root)))
    samples_dir, truth_dir, results_dir, _configs_dir = _output_dirs(root, config)
    try:
        sample_rel = samples_dir.relative_to(root)
        truth_rel = truth_dir.relative_to(root)
        results_rel = results_dir.relative_to(root)
        hashes = {}
        stage_audio_paths = {}
        for tier in tiers:
            audio, truth = scenes[tier]
            wav_path = stage / sample_rel / f"elevator_run_{tier}.wav"
            truth_path = stage / truth_rel / f"elevator_truth_{tier}.json"
            hash_info = write_wav(wav_path, audio, sample_rate)
            hashes[tier] = hash_info
            write_truth_json(truth_path, truth)
            stage_audio_paths[tier] = wav_path
        primary_audio_path = stage_audio_paths[primary_tier]
        shutil.copyfile(primary_audio_path, stage / sample_rel / "elevator_run.wav")
        shutil.copyfile(
            stage / truth_rel / f"elevator_truth_{primary_tier}.json",
            stage / truth_rel / "elevator_truth.json",
        )

        analyses = {}
        for tier in tiers:
            audio_read, audio_rate = sf.read(stage_audio_paths[tier], dtype="float64")
            if audio_read.ndim != 1:
                raise BusinessError("E_AUDIO_READ", "录音必须为单声道", {"noise_tier": tier})
            analyses[tier] = analyze_signal(
                audio_read,
                int(audio_rate),
                scenes[tier][1],
                config["templates"],
                config["analysis"],
                expected_sample_rate=sample_rate,
            )
        primary = analyses[primary_tier]
        evaluations = [analyses[tier]["evaluation"] for tier in tiers]
        aggregate = aggregate_scenarios(evaluations)

        trusted_scopes = aggregate["trusted_scopes"]
        if trusted_scopes:
            trusted_scope_text = "；".join(
                f"{item['event_type']}@{item['noise_tier']}" for item in trusted_scopes
            )
        else:
            trusted_scope_text = "当前没有同时满足精度、召回和边界要求的组合"
        aggregate["trusted_scope_text"] = trusted_scope_text
        aggregate["primary_noise_tier"] = primary_tier
        aggregate["primary_frame_metrics"] = primary["evaluation"]["frame_metrics"]

        events = [_public_event(event) for event in primary["events"]]
        reference_events = [_public_event(event) for event in primary["reference_events"]]
        evidence = primary["impact_evidence"]
        summary = {
            "ok": True,
            "primary_noise_tier": primary_tier,
            "calibration_noise_tiers": tiers,
            "recording": primary["audio"],
            "generated_files": {
                tier: {
                    "audio": str(sample_rel / f"elevator_run_{tier}.wav"),
                    "truth": str(truth_rel / f"elevator_truth_{tier}.json"),
                    "sha256": hashes[tier]["sha256"],
                    "bytes": hashes[tier]["bytes"],
                }
                for tier in tiers
            },
            "event_count": len(events),
            "impact_event_count": sum(
                1 for event in events if event["event_type"] == "impact"
            ),
            "timeline_seconds": [
                {
                    "event_id": event["detected_id"],
                    "start_s": event["start_seconds"],
                    "end_s": event["end_seconds"],
                    "type": event["event_type"],
                    "modulation_type": event["modulation_type"],
                    "confidence": event["confidence"],
                }
                for event in events
            ],
            "trusted_scope_text": trusted_scope_text,
            "impact_false_positive_concentration": aggregate[
                "impact_false_positive_concentration"
            ],
        }
        report = {
            "ok": True,
            "primary_noise_tier": primary_tier,
            "trusted_scope_text": trusted_scope_text,
            "trusted_scopes": trusted_scopes,
            "trusted_noise_tiers_by_type": aggregate["trusted_noise_tiers_by_type"],
            "impact_false_positive_concentration": aggregate[
                "impact_false_positive_concentration"
            ],
            "group_matrix": aggregate["group_matrix"],
            "primary_frame_metrics": primary["evaluation"]["frame_metrics"],
            "scenarios": evaluations,
            "aggregate": aggregate,
            "recordings": summary["generated_files"],
        }

        _json_dump(stage / results_rel / "analysis_summary.json", summary)
        _json_dump(stage / results_rel / "detected_events.json", events)
        _json_dump(
            stage / results_rel / "event_timeline.json",
            {
                "primary_noise_tier": primary_tier,
                "events": events,
                "reference_events": reference_events,
            },
        )
        _json_dump(stage / results_rel / "impact_evidence.json", evidence)
        _json_dump(stage / results_rel / "verification_report.json", report)
        _json_dump(stage / results_rel / "calibration_matrix.json", aggregate)
        _json_dump(
            stage / results_rel / "reference_templates.json",
            _template_payload(config["templates"]),
        )
        _render_frame_csv(
            stage / results_rel / "frame_features.csv",
            primary["frame_features"],
            sample_rate,
        )
        _render_events_csv(stage / results_rel / "events.csv", primary["events"])
        _render_analysis_markdown(stage / results_rel / "analysis_report.md", primary, evidence)
        _render_verification_markdown(
            stage / results_rel / "verification_report.md", report
        )
        committed = _commit_stage(stage, root)
        return {
            "ok": True,
            "summary": summary,
            "report": report,
            "committed_files": committed,
            "stage_cleanup": True,
        }
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def run_full(
    config_path: Path | None,
    output_root: Path,
    templates_path: Path | None = None,
) -> dict:
    config = load_config(config_path)
    if templates_path is not None:
        config["templates"] = load_template_file(templates_path)
    return _execute_full(config, output_root.resolve())


def run_generation(
    config_path: Path | None, output_root: Path
) -> dict:
    config = load_config(config_path)
    sample_rate = int(config["sample_rate"])
    tiers = list(config["calibration_noise_tiers"])
    scenes = {tier: generate_scene(config, tier) for tier in tiers}
    for tier in tiers:
        validate_audio_and_truth(
            np.asarray(scenes[tier][0]),
            sample_rate,
            scenes[tier][1],
            config["analysis"],
            expected_sample_rate=sample_rate,
        )
    output_root = output_root.resolve()
    root = output_root
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".elevator_stage_", dir=str(root)))
    samples_dir, truth_dir, _, _ = _output_dirs(root, config)
    try:
        sample_rel = samples_dir.relative_to(root)
        truth_rel = truth_dir.relative_to(root)
        hashes = {}
        for tier in tiers:
            audio, truth = scenes[tier]
            wav_path = stage / sample_rel / f"elevator_run_{tier}.wav"
            truth_path = stage / truth_rel / f"elevator_truth_{tier}.json"
            hashes[tier] = write_wav(wav_path, audio, sample_rate)
            write_truth_json(truth_path, truth)
        committed = _commit_stage(stage, root)
        return {"ok": True, "hashes": hashes, "committed_files": committed}
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def run_analysis(
    audio_path: Path,
    truth_path: Path,
    output_root: Path,
    templates_path: Path | None = None,
    config_path: Path | None = None,
    expected_sample_rate: int | None = None,
) -> dict:
    config = load_config(config_path)
    templates = config["templates"]
    if templates_path is not None:
        templates = load_template_file(templates_path)
    if not Path(audio_path).exists():
        raise BusinessError(
            "E_AUDIO_READ", "录音文件不存在", {"path": str(audio_path)}
        )
    if not Path(truth_path).exists():
        raise BusinessError(
            "E_TRUTH_READ", "真值标注文件不存在", {"path": str(truth_path)}
        )
    try:
        audio, sample_rate = sf.read(audio_path, dtype="float64")
    except Exception as exc:
        raise BusinessError(
            "E_AUDIO_READ", f"无法读取录音: {exc}", {"path": str(audio_path)}
        ) from exc
    try:
        truth = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BusinessError(
            "E_TRUTH_READ", f"无法读取真值标注: {exc}", {"path": str(truth_path)}
        ) from exc
    result = analyze_signal(
        np.asarray(audio).reshape(-1),
        int(sample_rate),
        truth,
        templates,
        config["analysis"],
        expected_sample_rate=expected_sample_rate,
    )
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    results_dir = output_root / config.get("outputs", {}).get("results_dir", "results")
    stage = Path(tempfile.mkdtemp(prefix=".elevator_stage_", dir=str(output_root)))
    try:
        results_rel = results_dir.relative_to(output_root)
        events = [_public_event(event) for event in result["events"]]
        evidence = result["impact_evidence"]
        _json_dump(stage / results_rel / "detected_events.json", events)
        _json_dump(stage / results_rel / "event_timeline.json", events)
        _json_dump(stage / results_rel / "impact_evidence.json", evidence)
        _json_dump(stage / results_rel / "verification_report.json", result["evaluation"])
        _json_dump(
            stage / results_rel / "analysis_summary.json",
            {"ok": True, "audio": result["audio"], "event_count": len(events)},
        )
        _render_frame_csv(
            stage / results_rel / "frame_features.csv",
            result["frame_features"],
            int(sample_rate),
        )
        _render_analysis_markdown(stage / results_rel / "analysis_report.md", result, evidence)
        committed = _commit_stage(stage, output_root)
        return {"ok": True, "result": result, "committed_files": committed}
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
