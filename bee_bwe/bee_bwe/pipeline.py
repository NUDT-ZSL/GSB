"""端到端流水线：manifest -> 校验 -> 逐帧重建 -> 账目/置信度 -> 参考对照 -> 批次持久化。"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .batch import BatchRecordingArtifact, save_batch
from .config import ManifestPlan, build_plan
from .evidence import Ledger, build_ledger
from .pcm import read_pcm_wav, sha256_file, write_pcm_wav
from .reference import ReferenceReport, compare_with_reference
from .reconstruct import ReconstructionResult, reconstruct_recording


@dataclass
class RecordingRun:
    plan_index: int
    recording_id: str
    result: ReconstructionResult
    ledger: Ledger
    reference: ReferenceReport
    recon_wav_path: Path
    recon_sha256: str


@dataclass
class BatchRun:
    batch_id: str
    batch_dir: Path
    plan: ManifestPlan
    runs: list[RecordingRun]


def apply_overrides(data: dict[str, Any], overrides: list[str] | None) -> dict[str, Any]:
    """把 ``a.b.c=value`` 形式的覆盖写入 frame_config（值按 JSON 标量解析）。"""
    data = copy.deepcopy(data)
    if not overrides:
        return data
    frame_config = data.setdefault("frame_config", {})
    for item in overrides:
        if "=" not in item:
            raise ValueError(f"--set 参数必须是 key.path=value 形式: {item!r}")
        path, raw_value = item.split("=", 1)
        keys = [part for part in path.strip().split(".") if part]
        if not keys:
            raise ValueError(f"--set 路径为空: {item!r}")
        value = _parse_scalar(raw_value)
        target: dict[str, Any] = frame_config
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = value
    return data


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if text.lower() in ("null", "none"):
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


def run_pipeline(
    manifest_path: str | Path,
    batch_id: str,
    batch_root: str | Path = "batches",
    overrides: list[str] | None = None,
) -> BatchRun:
    """执行整批录音的重建分析并持久化，返回内存中的全部结果。"""
    manifest_path = Path(manifest_path)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = apply_overrides(data, overrides or [])
    plan = build_plan(data, manifest_path)
    data = copy.deepcopy(plan.data)
    data["manifest_path"] = str(manifest_path.resolve())

    batch_root = Path(batch_root)
    batch_dir = batch_root / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    runs: list[RecordingRun] = []
    artifacts: list[BatchRecordingArtifact] = []
    pipeline_summary_recordings: list[dict[str, Any]] = []

    for rec_plan in plan.recordings:
        samples_nb, _header = read_pcm_wav(rec_plan.source_path)
        if samples_nb.ndim > 1:  # 校验已保证单声道，这里防御
            samples_nb = samples_nb[:, 0]

        result = reconstruct_recording(rec_plan, plan.config, samples_nb)
        ledger = build_ledger(result, plan.config)

        reference_samples = None
        if rec_plan.reference_path is not None:
            reference_samples, _ref_header = read_pcm_wav(rec_plan.reference_path)
            if reference_samples.ndim > 1:
                reference_samples = reference_samples[:, 0]
        report = compare_with_reference(result, rec_plan, plan.config, reference_samples)

        rec_dir = batch_dir / "recordings" / rec_plan.recording_id
        rec_dir.mkdir(parents=True, exist_ok=True)
        recon_wav_path = rec_dir / "recon_wb16k_i16_mono.wav"
        write_pcm_wav(recon_wav_path, result.recon_wb, plan.config.output_sample_rate, bits=16)
        recon_digest = sha256_file(recon_wav_path)

        npz_arrays: dict[str, np.ndarray] = {
            "frame_index": np.arange(len(result.frames), dtype=np.int64),
            "env_high_curves": result.env_high_curves,
            "env_low_curves": result.env_low_curves,
            "env_shape_curves": result.env_shape_curves,
            "frame_waveforms_wb": result.frame_waveforms,
            "nb_spectra": result.nb_spectra,
            "recon_spectra": result.recon_spectra,
            "energy_low_orig_ms": result.energy_low_orig,
            "energy_low_recon_ms": result.energy_low_recon,
            "energy_high_recon_ms": result.energy_high_recon,
            "low_conservation_dev_rel": result.conservation_dev_rel,
            "high_gain_ratio": result.high_gain_ratio,
            "high_gain_db": result.high_gain_db,
            "frame_sample_delta": np.asarray(
                result.length_audit["per_frame_sample_deltas"], dtype=np.int64
            ),
            "confidence": np.array([row["confidence"] for row in ledger.rows], dtype=np.float64),
            "is_low_confidence": np.array([row["is_low_confidence"] for row in ledger.rows], dtype=bool),
            "account_anomaly": np.array([row["account_anomaly"] for row in ledger.rows], dtype=bool),
        }
        if report.rows:
            npz_arrays.update(
                {
                    "sd_overall_db": np.array([r["sd_overall_db"] for r in report.rows]),
                    "sd_low_db": np.array([r["sd_low_db"] for r in report.rows]),
                    "sd_high_db": np.array([r["sd_high_db"] for r in report.rows]),
                    "d_low_energy_db": np.array([r["d_low_energy_db"] for r in report.rows]),
                    "d_high_energy_db": np.array([r["d_high_energy_db"] for r in report.rows]),
                    "ref_high_low_ratio_db": np.array([r["ref_high_low_ratio_db"] for r in report.rows]),
                    "is_error_frame": np.array([r["is_error_frame"] for r in report.rows], dtype=bool),
                }
            )

        artifact = BatchRecordingArtifact(
            recording_id=rec_plan.recording_id,
            frame_plan_rows=rec_plan.frame_rows(),
            bands=plan.config.band_list(),
            ledger_rows=ledger.rows,
            peak_rows=result.peak_rows(),
            mapping_rows=result.model_rows(),
            high_line_rows=result.high_line_rows(),
            reference_rows=report.rows,
            reference_summary=report.summary,
            anomaly_features=ledger.anomaly_features,
            npz_arrays=npz_arrays,
        )
        artifacts.append(artifact)
        runs.append(
            RecordingRun(
                plan_index=rec_plan.index,
                recording_id=rec_plan.recording_id,
                result=result,
                ledger=ledger,
                reference=report,
                recon_wav_path=recon_wav_path,
                recon_sha256=recon_digest,
            )
        )
        pipeline_summary_recordings.append(
            {
                "recording_id": rec_plan.recording_id,
                "recon_wav_sha256": recon_digest,
                "recon_peak_float": float(np.max(np.abs(result.recon_wb))),
                "length_audit": result.length_audit,
                "cola": result.cola_report,
                "low_confidence_frames": ledger.low_confidence_indices,
                "account_anomaly_frames": ledger.account_anomaly_indices,
                "reference_summary": report.summary,
            }
        )

    save_batch(
        batch_root,
        batch_id,
        data,
        artifacts,
        extra_summary={"pipeline": {"recordings": pipeline_summary_recordings}},
    )

    return BatchRun(batch_id=batch_id, batch_dir=batch_dir, plan=plan, runs=runs)
