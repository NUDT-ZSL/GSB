"""Result files, CSV ledgers and human-readable summaries."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .audio import Recording, write_wav
from .diagnostics import write_diagnostics
from .errors import output_error


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_wav_outputs(
    output_dir: Path,
    state: dict[str, Any],
    repaired_recordings: dict[str, Recording],
) -> None:
    repaired_dir = output_dir / "repaired"
    repaired_dir.mkdir(parents=True, exist_ok=True)
    for file_result in state.get("files", []):
        file_id = str(file_result.get("file_id"))
        repaired = repaired_recordings.get(file_id)
        if repaired is None:
            continue
        original = Path(file_result.get("recording_path", file_id))
        output_name = f"{original.stem}_repaired.wav"
        repaired_path = repaired_dir / output_name
        try:
            write_wav(repaired_path, repaired)
        except Exception as exc:
            raise output_error(f"无法写入修复音频: {exc}", path=str(repaired_path)) from exc
        file_result.setdefault("outputs", {})["repaired_audio"] = str(
            Path("repaired") / output_name
        )
        rounds_dir = repaired_dir / "rounds"
        rounds_dir.mkdir(parents=True, exist_ok=True)
        for round_result in file_result.get("rounds", []):
            if not isinstance(round_result.get("detection"), dict):
                continue
            start = int(round_result["start_sample"])
            end = int(round_result["end_sample"])
            round_recording = Recording(
                repaired.sample_rate,
                [channel[start:end] for channel in repaired.channels],
            )
            safe_round = "".join(
                character if character.isalnum() or character in "-_." else "_"
                for character in str(round_result["round_id"])
            )
            round_name = f"{original.stem}_{safe_round}.wav"
            write_wav(rounds_dir / round_name, round_recording)
            round_result.setdefault("outputs", {})["repaired_audio"] = str(
                Path("repaired") / "rounds" / round_name
            )


def _write_csv_ledgers(
    output_dir: Path,
    state: dict[str, Any],
) -> None:
    round_rows = []
    pulse_rows = []
    cue_rows = []
    quality_rows = []
    failed_rows = []
    for file_result in state.get("files", []):
        file_id = file_result.get("file_id")
        for round_manifest in file_result.get("round_manifest", []):
            round_rows.append(
                {
                    "file_id": file_id,
                    "round_id": round_manifest.get("round_id"),
                    "speaker": round_manifest.get("speaker"),
                    "start_sample": round_manifest.get("start_sample"),
                    "end_sample": round_manifest.get("end_sample"),
                    "sample_count": round_manifest.get("sample_count"),
                    "start_time_sec": round_manifest.get("start_time_sec"),
                    "end_time_sec": round_manifest.get("end_time_sec"),
                    "initial_snr_db": round_manifest.get("snr_before_db"),
                    "snr_truth_db": round_manifest.get("snr_truth_before_db"),
                    "measurement_source": round_manifest.get("measurement_source"),
                }
            )
        for round_result in file_result.get("rounds", []):
            detection = round_result.get("detection", {})
            for interval in detection.get("intervals", []):
                pulse_rows.append(
                    {
                        "file_id": file_id,
                        "round_id": round_result.get("round_id"),
                        "interval_id": interval.get("interval_id"),
                        "start_sample": interval.get("start_sample"),
                        "end_sample": interval.get("end_sample"),
                        "length_samples": interval.get("length_samples"),
                        "peak_sample": interval.get("peak_sample"),
                        "peak_amplitude": interval.get("peak_amplitude"),
                        "energy_ratio": interval.get("energy_ratio"),
                        "zero_crossing_density": interval.get("zero_crossing_density"),
                        "selected_method": interval.get("selected_method"),
                        "residual_energy": interval.get("residual_energy"),
                        "residual_mean_energy": interval.get("residual_mean_energy"),
                    }
                )
            quality = round_result.get("quality")
            if quality:
                reasons = "；".join(
                    f"{item.get('code')}: {item.get('message')}"
                    for item in quality.get("reasons", [])
                )
                quality_rows.append(
                    {
                        "file_id": file_id,
                        "round_id": round_result.get("round_id"),
                        "speaker": round_result.get("speaker"),
                        "status": quality.get("status"),
                        "snr_before_db": round_result.get("repair", {}).get("snr_before_db"),
                        "snr_after_db": round_result.get("repair", {}).get("snr_after_db"),
                        "snr_improvement_db": quality.get("snr_improvement_db"),
                        "snr_gain_threshold_db": quality.get("snr_gain_threshold_db"),
                        "start_boundary_bias_samples": quality.get("start_boundary_bias_samples"),
                        "end_boundary_bias_samples": quality.get("end_boundary_bias_samples"),
                        "max_abs_boundary_bias_samples": quality.get("max_abs_boundary_bias_samples"),
                        "max_abs_boundary_bias_ms": quality.get("max_abs_boundary_bias_ms"),
                        "triggering_truth_pulse_ids": " ".join(
                            str(item) for item in quality.get("triggering_truth_pulse_ids", [])
                        ),
                        "triggering_interval_ids": " ".join(
                            str(item) for item in quality.get("triggering_interval_ids", [])
                        ),
                        "reasons": reasons,
                    }
                )
                if quality.get("status") == "fail":
                    failed_rows.append(
                        {
                            "file_id": file_id,
                            "round_id": round_result.get("round_id"),
                            "speaker": round_result.get("speaker"),
                            "triggering_truth_pulse_ids": " ".join(
                                str(item) for item in quality.get("triggering_truth_pulse_ids", [])
                            ),
                            "triggering_interval_ids": " ".join(
                                str(item) for item in quality.get("triggering_interval_ids", [])
                            ),
                            "max_abs_boundary_bias_samples": quality.get("max_abs_boundary_bias_samples"),
                            "reasons": reasons,
                        }
                    )
        for cue in file_result.get("cues", []):
            cue_rows.append(
                {
                    "file_id": file_id,
                    "cue_id": cue.get("cue_id"),
                    "speaker": cue.get("speaker"),
                    "start_sample": cue.get("start_sample"),
                    "end_sample": cue.get("end_sample"),
                    "duration_samples": cue.get("duration_samples"),
                    "duration_ms": cue.get("duration_ms"),
                    "start_time_sec": cue.get("start_time_sec"),
                    "end_time_sec": cue.get("end_time_sec"),
                    "round_ids": " ".join(cue.get("round_ids", [])),
                }
            )
    _write_csv(output_dir / "round_samples.csv", round_rows)
    _write_csv(output_dir / "pulses.csv", pulse_rows)
    _write_csv(output_dir / "cues.csv", cue_rows)
    _write_csv(output_dir / "quality_ledger.csv", quality_rows)
    _write_csv(output_dir / "failed_rounds.csv", failed_rows)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else ["status"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        if rows:
            writer.writerows(rows)
        else:
            writer.writerow({"status": "empty"})


def _summary_lines(state: dict[str, Any]) -> list[str]:
    summary = state.get("summary", {})
    lines = [
        "口述历史录音修复与字幕对齐质量摘要",
        f"运行类型: {state.get('kind')}",
        f"配置摘要: {state.get('config_digest')}",
        f"退出码: {state.get('exit_code', 0)}",
        (
            f"文件: 共 {summary.get('file_count', 0)}，正常 {summary.get('ok_files', 0)}，"
            f"部分完成 {summary.get('partial_files', 0)}，失败 {summary.get('failed_files', 0)}"
        ),
        (
            f"轮次: 已处理 {summary.get('rounds_processed', 0)}，复用 {summary.get('rounds_reused', 0)}，"
            f"重算 {summary.get('rounds_recomputed', 0)}，未达标 {summary.get('failed_rounds', 0)}"
        ),
        (
            f"脉冲: 真值 {summary.get('truth_pulses', 0)}，命中 {summary.get('pulse_hits', 0)}，"
            f"漏检 {summary.get('pulse_misses', 0)}，虚警 {summary.get('pulse_false_alarms', 0)}"
        ),
        (
            f"字幕: 生成 {summary.get('cues_generated', 0)} 条，缺失 {summary.get('cue_missing', 0)}，"
            f"多余 {summary.get('cue_extra', 0)}"
        ),
        (
            f"一致性: 确认一致 {summary.get('consistency_confirmed', 0)}，发现不一致 "
            f"{summary.get('consistency_failed', 0)}"
        ),
        "",
        "未达标轮次:",
    ]
    failed_any = False
    for file_result in state.get("files", []):
        quality = file_result.get("quality") or {}
        for failed in quality.get("failed_rounds", []):
            failed_any = True
            reason_text = "；".join(
                f"{reason.get('code')}: {reason.get('message')}"
                for reason in failed.get("reasons", [])
            )
            lines.append(
                f"- {file_result.get('file_id')} / {failed.get('round_id')}: {reason_text}"
            )
        for error in file_result.get("errors", []):
            if error.get("category") in {"parameter", "data"}:
                failed_any = True
                lines.append(
                    f"- {file_result.get('file_id')}: {error.get('code')}: {error.get('message')}"
                )
    if not failed_any:
        lines.append("- 无")
    consistency = []
    for file_result in state.get("files", []):
        item = file_result.get("incremental_full_consistency")
        if item:
            consistency.append(
                f"- {file_result.get('file_id')}: {item.get('confirmed')}"
            )
    if consistency:
        lines.extend(["", "增量/全量一致性:", *consistency])
    lines.extend(
        [
            "",
            f"逐轮诊断索引: {Path('diagnostics') / 'index.html'}",
            f"完整结果: {Path('result.json')}",
        ]
    )
    return lines


def write_result_assets(
    output_dir: str | Path,
    state: dict[str, Any],
    repaired_recordings: dict[str, Recording],
    config: dict[str, Any],
) -> None:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_wav_outputs(output_dir, state, repaired_recordings)
    diagnostics = write_diagnostics(output_dir, state, repaired_recordings)
    state["diagnostics"] = {
        "index": str(Path("diagnostics") / "index.html"),
        "data": str(Path("diagnostics") / "diagnostics.json"),
        "round_count": len(diagnostics.get("rounds", [])),
    }
    _write_csv_ledgers(output_dir, state)
    _write_json(output_dir / "result.json", state)
    (output_dir / "summary.txt").write_text(
        "\n".join(_summary_lines(state)) + "\n",
        encoding="utf-8",
    )
    errors = []
    for file_result in state.get("files", []):
        for error in file_result.get("errors", []):
            errors.append(
                {
                    "file_id": file_result.get("file_id"),
                    **error,
                }
            )
    _write_json(output_dir / "errors.json", {"errors": errors})
