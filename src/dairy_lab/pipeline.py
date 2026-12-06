"""单批次端到端流水线：对齐读取 → 特征 → NMF 分离 → 事件 → 曲线峰读 →
质量判定 → CSV/NPZ/SQLite/诊断 HTML 落盘。"""

from __future__ import annotations

import csv
import json
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import __version__, CONFIG_VERSION
from .config import load_pipeline_config
from .curve_sep import separate_curve
from .events import detect_event_intervals
from .features import (
    downsample_matrix,
    harmonic_energy_map,
    log_magnitude,
    make_grid,
    stft,
    istft_ola,
)
from .io_batch import load_batch
from .nmf import frame_interference_envelope, nmf_basis, separate_spectrum
from .peaks import detect_peaks
from .quality import evaluate_channel
from .synthetic import write_wav
from .storage import now_utc_iso, record_run
from .truth import load_event_truth, load_peak_truth

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "output"
DEFAULT_DB_PATH = DEFAULT_OUTPUT_ROOT / "lab_analysis.db"

FEATURE_HEADER = [
    "batch_id", "channel", "frame", "freq_bin", "freq_hz",
    "log_magnitude", "harmonic_energy",
]
MASK_HEADER = [
    "batch_id", "channel", "frame", "freq_bin", "time_s",
    "freq_hz", "interference_mask", "signal_mask",
]
PEAK_HEADER = [
    "batch_id", "channel", "stage", "peak_index", "time_s", "height",
    "amplitude_above_baseline", "sample_position", "left_valley_s",
    "right_valley_s", "width_valley_s", "width_fwhm_s", "valley_depth",
    "valley_depth_ratio", "resolution_prev", "prominence", "confidence",
]
EVENT_HEADER = [
    "batch_id", "channel", "event_index", "start_frame", "end_frame",
    "start_s", "end_s", "duration_s", "trigger_type", "energy_peak",
    "flatness_peak", "candidate_frames",
]
RATIO_HEADER = [
    "batch_id", "channel", "n_frames", "n_freq_bins", "noise_rank",
    "signal_rank", "interference_energy_ratio", "mask_mean",
    "reconstruction_error", "nmf_iterations", "converged",
]
RETEST_HEADER = [
    "batch_id", "channel", "needs_retest", "reason_codes", "reason_details",
    "snr_pre_db", "snr_post_db", "snr_gain_db", "max_pos_drift_s",
    "max_height_drift_ratio", "n_peaks_pre", "n_peaks_post",
    "unmatched_pre", "unmatched_post", "interference_ratio",
]


def _channel_tag(channel: str) -> int:
    return zlib.crc32(channel.encode("utf-8")) & 0xFFFF


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _peak_rows(batch_id: str, channel: str, stage: str, records: list[Any]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for peak in records:
        data = peak.as_dict()
        rows.append([
            batch_id, channel, stage, data["peak_index"],
            round(data["time_s"], 6), round(data["height"], 6),
            round(data["amplitude_above_baseline"], 6),
            round(data["sample_position"], 4),
            round(data["left_valley_s"], 6), round(data["right_valley_s"], 6),
            round(data["width_valley_s"], 6),
            "" if data["width_fwhm_s"] is None else round(data["width_fwhm_s"], 6),
            "" if data["valley_depth"] is None else round(data["valley_depth"], 6),
            "" if data["valley_depth_ratio"] is None else round(data["valley_depth_ratio"], 6),
            "" if data["resolution_prev"] is None else round(data["resolution_prev"], 6),
            round(data["prominence"], 6), round(data["confidence"], 6),
        ])
    return rows


def run_batch(
    batch_dir: str | Path,
    *,
    pipeline_config_path: str | Path | None = None,
    output_root: str | Path | None = None,
    db_path: str | Path | None = None,
    persist_db: bool = True,
    render_report: bool = True,
    verbose: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """运行单个批次的完整流水线并写出全部产物，返回结果字典。"""

    def log(message: str) -> None:
        if progress is not None:
            progress(message)
        elif verbose:
            print(f"[pipeline] {message}", flush=True)

    batch_dir = Path(batch_dir)
    batch = load_batch(batch_dir)
    cfg = load_pipeline_config(pipeline_config_path, batch.config.raw)
    audio_cfg = cfg.section("audio")
    curve_cfg = cfg.section("curve")
    feature_cfg = cfg.section("features")
    nmf_cfg = cfg.section("nmf")
    event_cfg = cfg.section("events")
    peak_cfg = cfg.section("peaks")
    quality_cfg = cfg.section("quality")
    report_cfg = cfg.section("report")

    output_root = Path(output_root) if output_root else DEFAULT_OUTPUT_ROOT
    out_dir = output_root / "batches" / batch.batch_id
    audio_out_dir = out_dir / "separated_audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    audio_out_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(db_path) if db_path else (output_root / "lab_analysis.db")

    batch_id = batch.batch_id
    timestamp = now_utc_iso()
    log(f"批次 {batch_id} 开始（配置版本 {cfg.config_version}）")

    # ---- 标称本底噪声谱基 -------------------------------------------------
    ref_grid = make_grid(
        batch.ref_audio_fs or int(audio_cfg["sample_rate"]),
        int(audio_cfg["n_fft"]), int(audio_cfg["hop_length"]),
        len(batch.ref_audio), str(audio_cfg.get("window", "hann")),
    )
    ref_spectrum = stft(batch.ref_audio, ref_grid)
    ref_magnitude = np.abs(ref_spectrum)
    log("估计标称本底噪声谱基（参考片段 NMF）")
    noise_basis = nmf_basis(
        ref_magnitude, int(nmf_cfg["noise_rank"]),
        seed=int(nmf_cfg["init_seed"]),
        max_iter=int(nmf_cfg.get("ref_max_iter", 220)),
        tol=float(nmf_cfg.get("tol", 1e-5)),
    )
    ref_curve_sigma: float | None = None
    if batch.ref_curve_y is not None and len(batch.ref_curve_y) > 8:
        ref_median = float(np.median(batch.ref_curve_y))
        ref_curve_sigma = 1.4826 * float(np.median(
            np.abs(batch.ref_curve_y - ref_median))) + 1e-9

    feature_handle = open(out_dir / "features.csv", "w", encoding="utf-8", newline="")
    mask_handle = open(out_dir / "separation_mask.csv", "w", encoding="utf-8", newline="")
    feature_writer = csv.writer(feature_handle, lineterminator="\n")
    mask_writer = csv.writer(mask_handle, lineterminator="\n")
    feature_writer.writerow(FEATURE_HEADER)
    mask_writer.writerow(MASK_HEADER)

    ratio_rows: list[list[Any]] = []
    event_rows: list[list[Any]] = []
    all_pre_peak_rows: list[list[Any]] = []
    all_post_peak_rows: list[list[Any]] = []
    retest_rows: list[list[Any]] = []
    mask_npz_arrays: dict[str, np.ndarray] = {}
    db_mask_summaries: list[dict[str, Any]] = []
    db_pre_peaks: dict[str, list[dict[str, Any]]] = {}
    db_post_peaks: dict[str, list[dict[str, Any]]] = {}
    db_events: dict[str, list[dict[str, Any]]] = {}
    db_qualities: dict[str, dict[str, Any]] = {}
    report_channels: dict[str, dict[str, Any]] = {}

    viz_time_cols = int(report_cfg.get("viz_max_time_cols", 280))
    viz_freq_rows = int(report_cfg.get("viz_max_freq_rows", 120))
    first_audio_fs = batch.channels[batch.ordered_channels()[0]].audio_fs
    freq_bins_hz = np.fft.rfftfreq(int(audio_cfg["n_fft"]), d=1.0 / first_audio_fs)

    try:
        for channel_index, channel in enumerate(batch.ordered_channels()):
            channel_data = batch.channels[channel]
            log(f"通道 {channel}: 特征提取 + NMF 分离")

            grid = make_grid(
                channel_data.audio_fs, int(audio_cfg["n_fft"]),
                int(audio_cfg["hop_length"]), len(channel_data.audio),
                str(audio_cfg.get("window", "hann")),
            )
            spectrum = stft(channel_data.audio, grid)
            magnitude = np.abs(spectrum)
            log_mag = log_magnitude(spectrum, float(feature_cfg.get("log_eps", 1e-12)))
            harmonic_map = harmonic_energy_map(
                magnitude, int(feature_cfg.get("harmonic_max_k", 8)))

            separation = separate_spectrum(
                magnitude, noise_basis, channel,
                signal_rank=int(nmf_cfg["signal_rank"]),
                max_iter=int(nmf_cfg["max_iter"]),
                tol=float(nmf_cfg.get("tol", 1e-5)),
                seed=int(nmf_cfg["init_seed"]),
            )
            separated_magnitude = separation.mask_signal * magnitude
            envelope = frame_interference_envelope(separation)

            for frame in range(grid.n_frames):
                frame_time = float(grid.frame_times[frame])
                for bin_index in range(grid.freq_bins.size):
                    feature_writer.writerow([
                        batch_id, channel, frame, bin_index,
                        f"{float(grid.freq_bins[bin_index]):.3f}",
                        f"{log_mag[bin_index, frame]:.6f}",
                        f"{harmonic_map[bin_index, frame]:.6f}",
                    ])
                    mask_writer.writerow([
                        batch_id, channel, frame, bin_index,
                        f"{frame_time:.6f}",
                        f"{float(grid.freq_bins[bin_index]):.3f}",
                        f"{separation.mask_interf[bin_index, frame]:.6f}",
                        f"{separation.mask_signal[bin_index, frame]:.6f}",
                    ])

            # 分离后信号/干扰波形重建（离线试听与核对产物）
            signal_audio = istft_ola(separation.mask_signal * spectrum, grid,
                                     len(channel_data.audio))
            interf_audio = istft_ola(separation.mask_interf * spectrum, grid,
                                     len(channel_data.audio))
            write_wav(audio_out_dir / f"{channel}_signal.wav", signal_audio,
                      channel_data.audio_fs)
            write_wav(audio_out_dir / f"{channel}_interference.wav", interf_audio,
                      channel_data.audio_fs)

            events, frame_stats = detect_event_intervals(
                channel, grid.frame_times,
                int(audio_cfg["n_fft"]) / channel_data.audio_fs,
                separated_magnitude, event_cfg,
            )
            event_dicts = [event.as_dict() for event in events]
            for event in events:
                row = [batch_id, channel] + [
                    event.event_index, event.start_frame, event.end_frame,
                    round(event.start_s, 6), round(event.end_s, 6),
                    round(event.duration_s, 6), event.trigger_type,
                    round(event.energy_peak, 6), round(event.flatness_peak, 6),
                    event.candidate_frames,
                ]
                event_rows.append(row)
            db_events[channel] = event_dicts

            # ---- 曲线域：分离前/后峰读 -------------------------------------
            curve_t = channel_data.curve_t
            curve_y = channel_data.curve_y
            curve_fs = channel_data.curve_fs
            noise_sigma_for_peaks = ref_curve_sigma or (
                1.4826 * float(np.median(np.abs(
                    curve_y - np.median(curve_y)))) + 1e-9)
            peak_kwargs = dict(
                smooth_window_s=float(curve_cfg["smooth_window_s"]),
                polyorder=int(curve_cfg["smooth_polyorder"]),
                min_prominence_sigma=float(peak_cfg["min_prominence_sigma"]),
                min_prominence_abs=float(peak_cfg["min_prominence_abs"]),
                min_height_abs=float(peak_cfg["min_height_abs"]),
                valley_prominence_frac=float(peak_cfg["valley_prominence_frac"]),
                valley_search_s=float(peak_cfg["valley_search_s"]),
                baseline_level_frac=float(peak_cfg["baseline_level_frac"]),
                noise_sigma=noise_sigma_for_peaks,
                min_fwhm_s=float(peak_cfg.get("min_fwhm_s", 0.0)),
            )
            pre_peaks, pre_smoothed = detect_peaks(
                curve_t, curve_y, return_smoothed=True, **peak_kwargs)
            curve_sep = separate_curve(
                curve_t, curve_y,
                event_intervals=event_dicts,
                smooth_window_s=float(curve_cfg["smooth_window_s"]),
                polyorder=int(curve_cfg["smooth_polyorder"]),
                spike_median_window_s=float(curve_cfg["spike_median_window_s"]),
                spike_sigma=float(curve_cfg["spike_sigma"]),
                event_smooth_window_s=0.60,
            )
            post_peaks, post_smoothed = detect_peaks(
                curve_t, curve_sep.y_separated, return_smoothed=True, **peak_kwargs)

            quality = evaluate_channel(
                channel, curve_t, curve_y, curve_sep.y_separated,
                pre_peaks, post_peaks, separation.interference_ratio,
                quality_cfg, peak_cfg,
                snr_post_curve=post_smoothed,
            )
            quality_dict = quality.as_dict()
            db_qualities[channel] = quality_dict
            retest_rows.append([
                batch_id, channel, 1 if quality.needs_retest else 0,
                quality_dict["reason_codes"], quality_dict["reason_details"],
                round(quality.snr_pre_db, 4), round(quality.snr_post_db, 4),
                round(quality.snr_gain_db, 4), round(quality.max_pos_drift_s, 6),
                round(quality.max_height_drift_ratio, 6),
                quality.n_peaks_pre, quality.n_peaks_post,
                quality.unmatched_pre, quality.unmatched_post,
                round(quality.interference_ratio, 6),
            ])

            all_pre_peak_rows.extend(_peak_rows(batch_id, channel, "pre", pre_peaks))
            all_post_peak_rows.extend(_peak_rows(batch_id, channel, "post", post_peaks))
            db_pre_peaks[channel] = [p.as_dict() for p in pre_peaks]
            db_post_peaks[channel] = [p.as_dict() for p in post_peaks]

            ratio_rows.append([
                batch_id, channel, grid.n_frames, grid.freq_bins.size,
                int(nmf_cfg["noise_rank"]), int(nmf_cfg["signal_rank"]),
                round(separation.interference_ratio, 6),
                round(separation.mask_mean, 6),
                round(separation.reconstruction_error, 6),
                separation.iterations, 1 if separation.converged else 0,
            ])
            db_mask_summaries.append({
                "channel": channel,
                "n_frames": grid.n_frames,
                "n_freq_bins": grid.freq_bins.size,
                "noise_rank": int(nmf_cfg["noise_rank"]),
                "signal_rank": int(nmf_cfg["signal_rank"]),
                "interference_energy_ratio": separation.interference_ratio,
                "mask_mean": separation.mask_mean,
                "reconstruction_error": separation.reconstruction_error,
                "nmf_iterations": separation.iterations,
                "mask_npz_path": str(Path("separation_mask.npz")),
                "features_csv_path": str(Path("features.csv")),
            })

            mask_npz_arrays[f"mask_interf_{channel}"] = separation.mask_interf
            mask_npz_arrays[f"mask_signal_{channel}"] = separation.mask_signal
            mask_npz_arrays[f"frame_envelope_{channel}"] = envelope

            # ---- 报告用降采样时频数据 -------------------------------------
            log_viz = downsample_matrix(log_mag, viz_freq_rows, viz_time_cols)
            mask_viz = downsample_matrix(separation.mask_interf, viz_freq_rows, viz_time_cols)
            row_step = max(1, int(np.ceil(log_mag.shape[0] / viz_freq_rows)))
            col_step = max(1, int(np.ceil(log_mag.shape[1] / viz_time_cols)))
            freq_axis = grid.freq_bins[::row_step][: log_viz.shape[0]]
            time_axis = grid.frame_times[::col_step][: log_viz.shape[1]]

            truth_peaks = [p for p in load_peak_truth(batch_dir) if p["channel"] == channel]
            truth_events = [e for e in load_event_truth(batch_dir) if e["channel"] == channel]
            report_channels[channel] = {
                "channel": channel,
                "curve_t": [round(float(v), 4) for v in curve_t],
                "curve_raw": [round(float(v), 6) for v in curve_y],
                "curve_separated": [round(float(v), 6) for v in curve_sep.y_separated],
                "curve_post_smooth": [round(float(v), 6) for v in post_smoothed],
                "event_weight": [round(float(v), 4) for v in curve_sep.event_weight],
                "truth_peaks": [
                    {"id": p["peak_id"], "t_s": p["true_t_s"], "amplitude": p["true_amplitude"]}
                    for p in truth_peaks if p["true_t_s"] is not None
                ],
                "truth_events": truth_events,
                "viz_freqs": [round(float(v), 2) for v in freq_axis],
                "viz_times": [round(float(v), 4) for v in time_axis],
                "log_mag_viz": [[round(float(v), 4) for v in row] for row in log_viz],
                "mask_interf_viz": [[round(float(v), 4) for v in row] for row in mask_viz],
                "events": event_dicts,
                "frame_thresholds": {
                    "energy_threshold": round(float(frame_stats["energy_threshold"]), 6),
                    "flatness_threshold": round(float(frame_stats["flatness_threshold"]), 6),
                    "hop_s": round(float(frame_stats["hop_s"]), 5),
                    "min_frames": int(frame_stats["min_frames"]),
                    "max_gap_frames": int(frame_stats["max_gap_frames"]),
                },
                "peaks_pre": [p.as_dict() for p in pre_peaks],
                "peaks_post": [p.as_dict() for p in post_peaks],
                "quality": quality_dict,
                "separation": {
                    "interference_ratio": round(separation.interference_ratio, 6),
                    "mask_mean": round(separation.mask_mean, 6),
                    "reconstruction_error": round(separation.reconstruction_error, 6),
                    "iterations": separation.iterations,
                    "converged": bool(separation.converged),
                    "noise_rank": int(nmf_cfg["noise_rank"]),
                    "signal_rank": int(nmf_cfg["signal_rank"]),
                    "n_frames": grid.n_frames,
                    "n_freq_bins": grid.freq_bins.size,
                },
                "curve_diag": {
                    "n_outliers": curve_sep.n_outliers,
                    "noise_sigma_raw": round(curve_sep.noise_sigma_raw, 6),
                    "noise_sigma_separated": round(curve_sep.noise_sigma_separated, 6),
                    "ref_curve_sigma": None if ref_curve_sigma is None else round(ref_curve_sigma, 6),
                },
            }
    finally:
        feature_handle.close()
        mask_handle.close()

    # ---- 表格与矩阵落盘 ----------------------------------------------------
    _write_csv(out_dir / "interference_ratio.csv", RATIO_HEADER, ratio_rows)
    _write_csv(out_dir / "events.csv", EVENT_HEADER, event_rows)
    _write_csv(out_dir / "peaks_pre.csv", PEAK_HEADER, all_pre_peak_rows)
    _write_csv(out_dir / "peaks.csv", PEAK_HEADER, all_post_peak_rows)
    _write_csv(out_dir / "retest_suggestions.csv", RETEST_HEADER, retest_rows)
    np.savez_compressed(
        out_dir / "separation_mask.npz",
        freq_bins=freq_bins_hz,
        **mask_npz_arrays,
    )

    # ---- SQLite ------------------------------------------------------------
    run_id = None
    if persist_db:
        run_id = record_run(
            db_path,
            batch_id=batch_id,
            batch_dir=batch_dir,
            config_version=cfg.config_version,
            tool_version=cfg.tool_version,
            pipeline_sha=cfg.sha256,
            batch_sha=batch.config.sha256,
            input_sample_rates={
                "curve_fs": batch.config.curve_fs,
                "audio_fs": batch.config.audio_fs,
                "n_fft": int(audio_cfg["n_fft"]),
                "hop_length": int(audio_cfg["hop_length"]),
            },
            mask_summaries=db_mask_summaries,
            pre_peaks=db_pre_peaks,
            post_peaks=db_post_peaks,
            events=db_events,
            qualities=db_qualities,
        )
        log(f"结果已写入 SQLite: {db_path} (run_id={run_id})")

    result: dict[str, Any] = {
        "batch_id": batch_id,
        "title": batch.config.raw.get("title", batch_id),
        "batch_dir": str(batch_dir),
        "run_timestamp_utc": timestamp,
        "config_version": cfg.config_version,
        "tool_version": cfg.tool_version or __version__,
        "pipeline_config_sha256": cfg.sha256,
        "batch_config_sha256": batch.config.sha256,
        "sample_rates": {
            "curve_fs": batch.config.curve_fs,
            "audio_fs": batch.config.audio_fs,
            "n_fft": int(audio_cfg["n_fft"]),
            "hop_length": int(audio_cfg["hop_length"]),
        },
        "output_dir": str(out_dir),
        "db_path": str(db_path) if persist_db else None,
        "run_id": run_id,
        "channels": report_channels,
        "truth_peaks": load_peak_truth(batch_dir),
        "truth_events": load_event_truth(batch_dir),
        "artifact_paths": {
            "features_csv": str(out_dir / "features.csv"),
            "separation_mask_csv": str(out_dir / "separation_mask.csv"),
            "separation_mask_npz": str(out_dir / "separation_mask.npz"),
            "interference_ratio_csv": str(out_dir / "interference_ratio.csv"),
            "events_csv": str(out_dir / "events.csv"),
            "peaks_csv": str(out_dir / "peaks.csv"),
            "peaks_pre_csv": str(out_dir / "peaks_pre.csv"),
            "retest_suggestions_csv": str(out_dir / "retest_suggestions.csv"),
            "diagnostic_html": str(out_dir / "diagnostic.html"),
            "results_json": str(out_dir / "results.json"),
        },
    }

    with open(out_dir / "results.json", "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)

    if render_report:
        from .report import render_html
        html_text = render_html(result)
        with open(out_dir / "diagnostic.html", "w", encoding="utf-8") as handle:
            handle.write(html_text)
        log(f"诊断视图: {out_dir / 'diagnostic.html'}")

    retest_count = sum(1 for q in db_qualities.values() if q["needs_retest"])
    log(f"完成：{len(batch.ordered_channels())} 通道，需重测通道 {retest_count} 个")
    return result


def load_result(results_json: str | Path) -> dict[str, Any]:
    with open(results_json, "r", encoding="utf-8") as handle:
        return json.load(handle)
