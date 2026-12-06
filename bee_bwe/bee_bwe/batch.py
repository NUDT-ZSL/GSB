"""巡检批次持久化、重载还原与跨批次证据比较。

每个批次目录自包含：manifest 快照、逐帧计划表、频带账目 CSV、
置信度归因 CSV、谐波峰/映射/高频线 CSV、参考误差报告、
``evidence.npz`` 全量数组（包络曲线、逐帧波形、谱、指标）与
重建宽带 WAV。再次载入即可还原账目与置信度；``compare_batches``
对同一录音比较两次批次的增益、对参考谱失真以及两批重建之间的 LSD。
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import TOOL_NAME, __version__
from .config import FrameConfig, _validate_frame_config
from .errors import ErrorCode, fail
from .reference import inter_batch_sd


def write_json(path: Path, obj: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    path.write_text(payload + "\n", encoding="utf-8")
    return path


def write_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return path
    fieldnames: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key, "")) for key in fieldnames})
    return path


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (np.bool_, bool)):
        return "true" if bool(value) else "false"
    if isinstance(value, (np.floating, float)):
        return repr(float(value))
    if isinstance(value, (np.integer, int)):
        return int(value)
    return str(value)


def read_csv_dicts(path: str | Path) -> list[dict[str, str]]:
    path = Path(path)
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@dataclass
class BatchRecordingArtifact:
    recording_id: str
    frame_plan_rows: list[dict[str, Any]]
    bands: list[dict[str, Any]]
    ledger_rows: list[dict[str, Any]]
    peak_rows: list[dict[str, Any]]
    mapping_rows: list[dict[str, Any]]
    high_line_rows: list[dict[str, Any]]
    reference_rows: list[dict[str, Any]]
    reference_summary: dict[str, Any]
    anomaly_features: list[dict[str, Any]]
    npz_arrays: dict[str, np.ndarray]
    recon_wav_name: str = "recon_wb16k_i16_mono.wav"


@dataclass
class BatchRecord:
    batch_dir: Path
    batch_id: str
    summary: dict[str, Any]
    manifest_snapshot: dict[str, Any]
    recordings: dict[str, BatchRecordingArtifact] = field(default_factory=dict)

    def recording(self, recording_id: str) -> BatchRecordingArtifact:
        if recording_id not in self.recordings:
            fail(
                ErrorCode.RECORDING_NOT_IN_BATCH,
                f"批次 {self.batch_id} 中找不到录音 {recording_id}",
                location=str(self.batch_dir),
                expected=list(self.recordings.keys()),
                actual=recording_id,
            )
        return self.recordings[recording_id]


def save_batch(
    batch_root: str | Path,
    batch_id: str,
    manifest_data: dict[str, Any],
    artifacts: list[BatchRecordingArtifact],
    *,
    extra_summary: dict[str, Any] | None = None,
) -> Path:
    batch_dir = Path(batch_root) / batch_id
    rec_root = batch_dir / "recordings"
    batch_dir.mkdir(parents=True, exist_ok=True)
    rec_root.mkdir(parents=True, exist_ok=True)

    write_json(batch_dir / "manifest.snapshot.json", manifest_data)

    summary_recordings = []
    for artifact in artifacts:
        rec_dir = rec_root / artifact.recording_id
        rec_dir.mkdir(parents=True, exist_ok=True)
        write_csv(rec_dir / "frame_plan.csv", artifact.frame_plan_rows)
        write_json(rec_dir / "bands.json", artifact.bands)
        write_csv(rec_dir / "frame_accounts.csv", artifact.ledger_rows)
        confidence_rows = [
            {
                "recording_id": row["recording_id"],
                "frame_index": row["frame_index"],
                "confidence": row["confidence"],
                "confidence_threshold": row["confidence_threshold"],
                "is_low_confidence": row["is_low_confidence"],
                "attribution_labels": row["attribution_labels"],
                "attribution_text": row["attribution_text"],
                "harmonic_score": row["harmonic_score"],
                "envelope_score": row["envelope_score"],
                "gain_score": row["gain_score"],
                "low_conservation_dev_rel": row["low_conservation_dev_rel"],
                "high_gain_ratio": row["high_gain_ratio"],
                "high_gain_db": row["high_gain_db"],
            }
            for row in artifact.ledger_rows
        ]
        write_csv(rec_dir / "confidence.csv", confidence_rows)
        write_csv(rec_dir / "harmonic_peaks.csv", artifact.peak_rows)
        write_csv(rec_dir / "frame_mapping.csv", artifact.mapping_rows)
        write_csv(rec_dir / "high_lines.csv", artifact.high_line_rows)
        write_csv(rec_dir / "reference_report.csv", artifact.reference_rows)
        write_json(rec_dir / "reference_report.json", artifact.reference_summary)
        write_json(rec_dir / "account_anomalies.json", artifact.anomaly_features)
        np.savez_compressed(rec_dir / "evidence.npz", **artifact.npz_arrays)

        low_conf = [int(r["frame_index"]) for r in artifact.ledger_rows if r["is_low_confidence"]]
        anomalies = [int(r["frame_index"]) for r in artifact.ledger_rows if r["account_anomaly"]]
        ref_summary = artifact.reference_summary
        summary_recordings.append(
            {
                "recording_id": artifact.recording_id,
                "recording_dir": str(rec_dir.relative_to(batch_dir)),
                "recon_wav": f"recordings/{artifact.recording_id}/{artifact.recon_wav_name}",
                "frame_count": len(artifact.ledger_rows),
                "low_confidence_frame_count": len(low_conf),
                "low_confidence_frames": low_conf,
                "account_anomaly_frame_count": len(anomalies),
                "account_anomaly_frames": anomalies,
                "label_counts": _label_counts(artifact.ledger_rows),
                "reference": {
                    "has_reference": ref_summary.get("has_reference", False),
                    "mean_sd_overall_db": ref_summary.get("mean_sd_overall_db"),
                    "error_frame_count": ref_summary.get("error_frame_count"),
                    "reference_band_missing_count": ref_summary.get("reference_band_missing_count"),
                    "recon_strategy_failure_count": ref_summary.get("recon_strategy_failure_count"),
                    "reference_band_missing_frames": ref_summary.get("reference_band_missing_frames"),
                    "recon_strategy_failure_frames": ref_summary.get("recon_strategy_failure_frames"),
                },
            }
        )

    summary = {
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "batch_id": batch_id,
        "manifest_source": manifest_data.get("manifest_path") or manifest_data.get("dataset_id"),
        "seed": manifest_data.get("seed"),
        "recording_count": len(artifacts),
        "recordings": summary_recordings,
    }
    if extra_summary:
        summary.update(extra_summary)
    write_json(batch_dir / "batch_summary.json", summary)
    return batch_dir


def _label_counts(ledger_rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in ledger_rows:
        labels = str(row.get("attribution_labels", "")).split(";") if row.get("attribution_labels") else []
        for label in labels:
            if label:
                counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def list_batches(batch_root: str | Path) -> list[dict[str, Any]]:
    root = Path(batch_root)
    if not root.exists():
        return []
    items = []
    for path in sorted(root.iterdir()):
        summary_path = path / "batch_summary.json"
        if path.is_dir() and summary_path.exists():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                items.append({"batch_id": path.name, "path": str(path), "summary": summary})
            except json.JSONDecodeError:
                continue
    return items


def load_batch(batch_dir: str | Path) -> BatchRecord:
    batch_dir = Path(batch_dir)
    summary_path = batch_dir / "batch_summary.json"
    if not summary_path.exists():
        fail(
            ErrorCode.BATCH_NOT_FOUND,
            f"批次目录缺少 batch_summary.json: {batch_dir}",
            location=str(batch_dir),
        )
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    manifest_path = batch_dir / "manifest.snapshot.json"
    manifest_snapshot = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    record = BatchRecord(
        batch_dir=batch_dir,
        batch_id=summary.get("batch_id", batch_dir.name),
        summary=summary,
        manifest_snapshot=manifest_snapshot,
    )
    for rec_summary in summary.get("recordings", []):
        rec_id = rec_summary["recording_id"]
        rec_dir = batch_dir / rec_summary["recording_dir"]
        npz_path = rec_dir / "evidence.npz"
        arrays: dict[str, np.ndarray] = {}
        if npz_path.exists():
            with np.load(npz_path, allow_pickle=False) as handle:
                arrays = {name: handle[name] for name in handle.files}
        artifact = BatchRecordingArtifact(
            recording_id=rec_id,
            frame_plan_rows=read_csv_dicts(rec_dir / "frame_plan.csv"),
            bands=json.loads((rec_dir / "bands.json").read_text(encoding="utf-8"))
            if (rec_dir / "bands.json").exists()
            else [],
            ledger_rows=read_csv_dicts(rec_dir / "frame_accounts.csv"),
            peak_rows=read_csv_dicts(rec_dir / "harmonic_peaks.csv"),
            mapping_rows=read_csv_dicts(rec_dir / "frame_mapping.csv"),
            high_line_rows=read_csv_dicts(rec_dir / "high_lines.csv"),
            reference_rows=read_csv_dicts(rec_dir / "reference_report.csv"),
            reference_summary=json.loads((rec_dir / "reference_report.json").read_text(encoding="utf-8"))
            if (rec_dir / "reference_report.json").exists()
            else {},
            anomaly_features=json.loads((rec_dir / "account_anomalies.json").read_text(encoding="utf-8"))
            if (rec_dir / "account_anomalies.json").exists()
            else [],
            npz_arrays=arrays,
            recon_wav_name=rec_summary.get("recon_wav", f"recordings/{rec_id}/recon_wb16k_i16_mono.wav").split("/")[-1],
        )
        record.recordings[rec_id] = artifact
    return record


def _as_float(row: dict[str, str], key: str, default: float = 0.0) -> float:
    try:
        return float(row.get(key, "") or default)
    except (TypeError, ValueError):
        return default


def compare_batches(
    batch_root: str | Path,
    batch_a: str,
    batch_b: str,
    recording_id: str,
    *,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(batch_root)
    record_a = load_batch(root / batch_a)
    record_b = load_batch(root / batch_b)
    art_a = record_a.recording(recording_id)
    art_b = record_b.recording(recording_id)

    cfg: FrameConfig = _validate_frame_config(record_a.manifest_snapshot.get("frame_config", {}))

    rows_a = art_a.ledger_rows
    rows_b = art_b.ledger_rows
    ref_a = art_a.reference_rows
    ref_b = art_b.reference_rows
    frame_count = min(len(rows_a), len(rows_b), art_a.npz_arrays.get("recon_spectra", np.zeros(0)).shape[0],
                       art_b.npz_arrays.get("recon_spectra", np.zeros(0)).shape[0])

    comp_rows: list[dict[str, Any]] = []
    sd_between_values: list[float] = []
    gain_delta_db_values: list[float] = []
    sd_ref_delta_values: list[float] = []
    improved = 0
    worsened = 0
    gain_changed_frames = 0
    for i in range(frame_count):
        ga = _as_float(rows_a[i], "high_gain_ratio")
        gb = _as_float(rows_b[i], "high_gain_ratio")
        gain_delta_db = 10.0 * np.log10((gb + 1e-12) / (ga + 1e-12))
        gain_delta_db_values.append(gain_delta_db)

        sd_a = _as_float(ref_a[i], "sd_overall_db") if i < len(ref_a) else None
        sd_b = _as_float(ref_b[i], "sd_overall_db") if i < len(ref_b) else None
        sd_ref_delta = (sd_b - sd_a) if (sd_a is not None and sd_b is not None) else 0.0
        sd_ref_delta_values.append(sd_ref_delta)
        if sd_ref_delta < -0.25:
            improved += 1
        elif sd_ref_delta > 0.25:
            worsened += 1
        if abs(gain_delta_db) > 1.0:
            gain_changed_frames += 1

        spec_a = art_a.npz_arrays["recon_spectra"][i]
        spec_b = art_b.npz_arrays["recon_spectra"][i]
        sd_between = inter_batch_sd(spec_a, spec_b, cfg)
        sd_between_values.append(sd_between)

        comp_rows.append(
            {
                "recording_id": recording_id,
                "frame_index": i,
                "gain_a": ga,
                "gain_b": gb,
                "gain_delta_db": gain_delta_db,
                "sd_vs_reference_a_db": sd_a if sd_a is not None else "",
                "sd_vs_reference_b_db": sd_b if sd_b is not None else "",
                "sd_ref_delta_b_minus_a_db": sd_ref_delta,
                "sd_between_batch_recons_db": sd_between,
                "confidence_a": _as_float(rows_a[i], "confidence"),
                "confidence_b": _as_float(rows_b[i], "confidence"),
                "low_conf_a": rows_a[i].get("is_low_confidence", ""),
                "low_conf_b": rows_b[i].get("is_low_confidence", ""),
            }
        )

    comparison = {
        "batch_a": batch_a,
        "batch_b": batch_b,
        "recording_id": recording_id,
        "aligned_frame_count": frame_count,
        "mean_gain_delta_db": float(np.mean(gain_delta_db_values)) if gain_delta_db_values else 0.0,
        "mean_abs_gain_delta_db": float(np.mean(np.abs(gain_delta_db_values))) if gain_delta_db_values else 0.0,
        "gain_changed_frames_gt_1db": gain_changed_frames,
        "mean_sd_vs_ref_a_db": float(np.mean([_as_float(r, "sd_overall_db") for r in ref_a])) if ref_a else None,
        "mean_sd_vs_ref_b_db": float(np.mean([_as_float(r, "sd_overall_db") for r in ref_b])) if ref_b else None,
        "mean_sd_ref_delta_b_minus_a_db": float(np.mean(sd_ref_delta_values)) if sd_ref_delta_values else 0.0,
        "frames_sd_improved_b": improved,
        "frames_sd_worsened_b": worsened,
        "mean_sd_between_recons_db": float(np.mean(sd_between_values)) if sd_between_values else 0.0,
        "max_sd_between_recons_db": float(np.max(sd_between_values)) if sd_between_values else 0.0,
    }

    out_dir = Path(output_dir) if output_dir else root / "_comparisons"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"compare_{batch_a}__vs__{batch_b}__{recording_id}"
    write_csv(out_dir / f"{stem}.csv", comp_rows)
    write_json(out_dir / f"{stem}.json", comparison)
    comparison["csv_path"] = str(out_dir / f"{stem}.csv")
    comparison["json_path"] = str(out_dir / f"{stem}.json")
    return comparison
