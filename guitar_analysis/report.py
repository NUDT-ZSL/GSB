"""Deterministic JSON and Markdown report writers."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        numeric = float(value)
        return numeric if math.isfinite(numeric) else None
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    return value


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(
            _json_safe(value),
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        handle.write("\n")


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        numeric = float(value)
        if not math.isfinite(numeric):
            return "-"
        return f"{numeric:.{digits}f}"
    return str(value)


def _diagnosis_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "# 吉他逐音诊断报告",
        "",
        f"- 分析音符: {report['summary']['analysed_note_count']}",
        f"- 跳过音符: {report['summary']['skipped_note_count']}",
        f"- 归因状态计数: {report['summary']['status_counts']}",
        "",
    ]
    profile = report.get("reference_profile", {})
    lines.extend(
        [
            "## 同型号参考",
            "",
            f"- 参考琴: `{profile.get('guitar_id')}`",
            f"- 参考 F1/F2/F3: "
            f"{_fmt(profile.get('formants_hz', [None, None, None])[0])} / "
            f"{_fmt(profile.get('formants_hz', [None, None, None])[1])} / "
            f"{_fmt(profile.get('formants_hz', [None, None, None])[2])} Hz",
            f"- 参考谐波衰减: "
            f"{_fmt(profile.get('decay_magnitude_db_per_harmonic'))} dB/harmonic",
            "",
        ]
    )

    for guitar in report.get("guitars", []):
        lines.extend(
            [
                f"## {guitar.get('guitar_id')} ({guitar.get('model', '-')})",
                "",
                f"- 角色: {guitar.get('role', '-')}",
                f"- 状态计数: {guitar.get('status_counts', {})}",
            ]
        )
        feature = guitar.get("feature_record", {})
        if feature:
            lines.extend(
                [
                    f"- 面板厚度: {_fmt(feature.get('panel_thickness_mm'), 3)} mm "
                    f"(参考 {_fmt(feature.get('reference_panel_thickness_mm'), 3)} mm)",
                    f"- 面板含水率: {_fmt(feature.get('panel_moisture_pct'), 3)}% "
                    f"(参考 {_fmt(feature.get('reference_panel_moisture_pct'), 3)}%)",
                ]
            )
        lines.extend(
            [
                "",
                "| 音 | 音区 | 目标 Hz | 平均音分偏差 | F1/F2/F3 Hz | 衰减 dB/谐波 | 归因 |",
                "|---|---|---:|---:|---|---:|---|",
            ]
        )
        for note in guitar.get("notes", []):
            formants = "/".join(
                _fmt(item["frequency_hz"], 1) for item in note.get("formants", [])
            )
            lines.append(
                f"| {note['note_id']} | {note['register_label']} | "
                f"{_fmt(note['target_hz'])} | "
                f"{_fmt(note['pitch']['mean_cents_from_target'])} | {formants} | "
                f"{_fmt(note['harmonics']['decay_magnitude_db_per_harmonic'])} | "
                f"{note['diagnosis']['label']} |"
            )
        worklist = guitar.get("worklist", {})
        carving_items = worklist.get("carving_worklist", [])
        if carving_items:
            lines.extend(["", "### 修削/音梁清单", ""])
            for item in carving_items:
                lines.append(
                    f"- {item['note_id']} {item['target_formant']}: "
                    f"{item['type']} @ {item['location']}；"
                    f"预期 {item['expected_direction']}。"
                )
        material_items = worklist.get("material_control_list", [])
        if material_items:
            lines.extend(["", "### 材料控制清单", ""])
            for item in material_items:
                lines.append(
                    f"- {item['note_id']} {item['target_formant']}: "
                    f"控制含水率，预期 {item['expected_direction']}。"
                )
        review_items = worklist.get("review_list", [])
        if review_items:
            lines.extend(["", "### 待复核（不进入修削清单）", ""])
            for item in review_items:
                lines.append(
                    f"- {item['note_id']} ({item['register']}): {item['reason']}。"
                )
        lines.append("")

    skipped = report.get("skipped_notes", [])
    if skipped:
        lines.extend(
            [
                "## 跳过音符与业务码",
                "",
                "| 琴 | 音 | 业务码 | 说明 | 阶段 |",
                "|---|---|---|---|---|",
            ]
        )
        for item in skipped:
            lines.append(
                f"| {item['guitar_id']} | {item['note_id']} | `{item['code']}` | "
                f"{item['message']}: {item['detail']} | {item['stage']} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _precision_markdown(evaluation: dict[str, Any]) -> str:
    accuracy = evaluation.get("synthetic_accuracy", {})
    pairs = evaluation.get("paired_validation", {})
    metrics = accuracy.get("metrics", {})
    lines: list[str] = [
        "# 精度与配对验收报告",
        "",
        f"- 总体验收: {_fmt(evaluation.get('passed'))}",
        f"- 合成音逐音精度: {_fmt(accuracy.get('passed'))}",
        f"- 修削/材料配对验收: {_fmt(pairs.get('passed'))}",
        "",
        "## 合成样本误差",
        "",
        "| 指标 | 平均绝对误差 | 最大绝对误差 | 平均有符号误差 |",
        "|---|---:|---:|---:|",
    ]
    for key, label in (
        ("pitch_cents_error", "基频音分偏差"),
        ("f0_hz_error", "基频 Hz"),
        ("formant_hz_error_all_ranks", "共振峰 Hz（全部）"),
        ("harmonic_decay_db_per_harmonic_error", "谐波衰减 dB/谐波"),
    ):
        item = metrics.get(key, {})
        lines.append(
            f"| {label} | {_fmt(item.get('mean_abs'), 3)} | "
            f"{_fmt(item.get('max_abs'), 3)} | {_fmt(item.get('mean_signed'), 3)} |"
        )
    lines.extend(
        [
            "",
            "### 超出容差的音",
            "",
        ]
    )
    exceeded = accuracy.get("exceeded_notes", [])
    if exceeded:
        lines.extend(
            [
                "| 琴 | 音 | 原因 | 音分误差 | 共振峰 Hz 误差 | 衰减误差 |",
                "|---|---|---|---:|---|---:|",
            ]
        )
        for item in exceeded:
            lines.append(
                f"| {item['guitar_id']} | {item['note_id']} | "
                f"{', '.join(item['reasons'])} | "
                f"{_fmt(item.get('pitch_cents_error'), 3)} | "
                f"{item.get('formant_hz_errors', '-')} | "
                f"{_fmt(item.get('decay_db_per_harmonic_error'), 3)} |"
            )
    else:
        lines.append("无。")

    lines.extend(["", "## 修削前后配对", ""])
    pair_items = pairs.get("pairs", [])
    if pair_items:
        lines.extend(
            [
                "| 配对 | 共振峰方向 | 归因 | 建议方向 | 通过 |",
                "|---|---|---|---|---|",
            ]
        )
        for item in pair_items:
            directions = []
            for shift in item.get("estimated_formant_shifts", []):
                if shift:
                    directions.append(
                        f"F{shift['rank']}:{shift['direction']}"
                        f"({shift['delta_pct']:.2f}%)"
                    )
            lines.append(
                f"| {item['pair_id']} | {', '.join(directions)} | "
                f"{item['attribution_matches']} | "
                f"{item['recommendations_match_expected_direction']} | "
                f"{_fmt(item['passes'])} |"
            )
    else:
        lines.append("没有配对样本。")

    lines.extend(["", "## 纯材料变化对照", ""])
    material_items = pairs.get("material_control_checks", [])
    if material_items:
        lines.extend(
            [
                "| 样本 | 归因 | 低频共振方向 | 未误判为修削 | 通过 |",
                "|---|---|---|---|---|",
            ]
        )
        for item in material_items:
            lines.append(
                f"| {item['sample']} | {item['attribution_statuses']} | "
                f"{item['low_formant_directions']} | "
                f"{_fmt(item['no_carving_attribution'])} | {_fmt(item['passes'])} |"
            )
    else:
        lines.append("没有材料对照样本。")
    failures = pairs.get("failures", [])
    if failures:
        lines.extend(["", "### 失败项", ""])
        lines.extend([f"- {failure}" for failure in failures])
    return "\n".join(lines).rstrip() + "\n"


def write_reports(
    analysis: dict[str, Any],
    evaluation: dict[str, Any] | None,
    out_dir: Path,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    diagnosis_json = out_dir / "diagnosis.json"
    diagnosis_md = out_dir / "diagnosis.md"
    _write_json(diagnosis_json, analysis)
    diagnosis_md.write_text(_diagnosis_markdown(analysis), encoding="utf-8")
    written.extend([diagnosis_json, diagnosis_md])

    for guitar in analysis.get("guitars", []):
        guitar_id = guitar["guitar_id"]
        guitar_json = out_dir / "guitars" / f"{guitar_id}.json"
        _write_json(
            guitar_json,
            {
                "schema_version": analysis.get("schema_version"),
                "reference_profile": analysis.get("reference_profile"),
                "guitar": guitar,
            },
        )
        written.append(guitar_json)
        for register, register_report in guitar.get("registers", {}).items():
            register_json = out_dir / "registers" / f"{guitar_id}-{register}.json"
            _write_json(
                register_json,
                {
                    "schema_version": analysis.get("schema_version"),
                    "guitar_id": guitar_id,
                    "reference_profile": analysis.get("reference_profile"),
                    "register_report": register_report,
                    "notes": [
                        note
                        for note in guitar.get("notes", [])
                        if note.get("register") == register
                    ],
                },
            )
            written.append(register_json)

    if evaluation is not None:
        precision_json = out_dir / "precision.json"
        precision_md = out_dir / "precision.md"
        pair_json = out_dir / "pair_validation.json"
        _write_json(precision_json, evaluation)
        precision_md.write_text(_precision_markdown(evaluation), encoding="utf-8")
        _write_json(pair_json, evaluation.get("paired_validation", {}))
        written.extend([precision_json, precision_md, pair_json])
    return written
