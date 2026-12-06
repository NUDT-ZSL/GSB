"""确定性相位重建 + ISTFT + 重叠相加合成宽带 PCM。

跨速率网格对齐：窄带帧 ``N_nb=frame_length`` @8kHz 与宽带帧
``N_wb=frame_length*ratio`` @16kHz 物理时长相同、频率刻度相同
（默认均为 10 Hz/bin），因此低频 bin 下标一一对应。构造宽带谱时
把窄带复系数乘以 ``ratio``，补偿 FFT 长度与采样密度带来的归一化
差异，使低频带在 WB ISTFT/OLA 链路中幅度守恒。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import FrameConfig, RecordingPlan
from .envelope import FrameModel, build_frame_model
from .framing import check_ola_cola, extract_frames, get_window
from .spectrum import band_mean_square, rfft_spectrum


@dataclass
class FrameReconstruction:
    frame_index: int
    model: FrameModel
    spectrum_nb: np.ndarray
    spectrum_wb_built: np.ndarray
    frame_waveform_wb: np.ndarray
    spectrum_recon_wb: np.ndarray
    energy_low_orig: float
    energy_low_recon: float
    energy_high_recon: float
    conservation_dev_rel: float
    high_gain_ratio: float
    high_gain_db: float


@dataclass
class ReconstructionResult:
    recording_id: str
    recon_wb: np.ndarray
    frames: list[FrameReconstruction]
    env_high_curves: np.ndarray
    env_low_curves: np.ndarray
    env_shape_curves: np.ndarray
    frame_waveforms: np.ndarray
    nb_spectra: np.ndarray
    recon_spectra: np.ndarray
    energy_low_orig: np.ndarray
    energy_low_recon: np.ndarray
    energy_high_recon: np.ndarray
    conservation_dev_rel: np.ndarray
    high_gain_ratio: np.ndarray
    high_gain_db: np.ndarray
    length_audit: dict[str, Any]
    cola_report: dict[str, Any]

    def model_rows(self) -> list[dict[str, Any]]:
        return [frame.model.mapping_record() for frame in self.frames]

    def peak_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for frame in self.frames:
            for peak in frame.model.peaks:
                row = {"recording_id": self.recording_id, "frame_index": frame.frame_index}
                row.update(peak.as_dict())
                matched_order = ""
                for hp in frame.model.harmonic_peaks:
                    if hp["peak_bin"] == peak.bin_index:
                        matched_order = hp["harmonic_order"]
                        break
                row["harmonic_order"] = matched_order
                rows.append(row)
            for hp in frame.model.harmonic_peaks:
                rows.append(
                    {
                        "recording_id": self.recording_id,
                        "frame_index": frame.frame_index,
                        "bin_index": hp["peak_bin"],
                        "freq_hz": hp["freq_hz"],
                        "amplitude": hp["amplitude"],
                        "db": hp["db"],
                        "prominence_db": hp["prominence_db"],
                        "harmonic_order": hp["harmonic_order"],
                        "role": "participating_harmonic",
                    }
                )
        return rows

    def high_line_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for frame in self.frames:
            for line in frame.model.high_lines:
                row = {"recording_id": self.recording_id, "frame_index": frame.frame_index}
                row.update(line.as_dict())
                rows.append(row)
        return rows


def high_bin_range(cfg: FrameConfig) -> tuple[int, int]:
    """高频重建实际写入/统计的 bin 区间（共享边界 bin 归低频）。"""
    lo = max(cfg.k_high_lo, cfg.k_low_hi + 1)
    hi = cfg.k_high_hi
    return lo, hi


def reconstruct_recording(
    plan: RecordingPlan,
    cfg: FrameConfig,
    samples_nb: np.ndarray,
) -> ReconstructionResult:
    cola = check_ola_cola(cfg.window, cfg.frame_length_out, cfg.frame_shift_out)
    if not cola.ok:  # 配置加载阶段已拦截，这里是运行期防御
        from .errors import BusinessError, ErrorCode

        raise BusinessError(ErrorCode.COLA_FAIL, cola.reason, location="frame_config.window")

    n_nb = cfg.frame_length
    h_nb = cfg.frame_shift
    n_wb = cfg.frame_length_out
    h_wb = cfg.frame_shift_out
    ratio = cfg.rate_ratio
    k_low_hi = cfg.k_low_hi
    high_lo, high_hi = high_bin_range(cfg)

    w_nb = get_window(cfg.window, n_nb)
    w_wb = get_window(cfg.window, n_wb)

    starts_nb = plan.starts
    starts_wb = starts_nb.astype(np.int64) * ratio
    frames_nb = extract_frames(samples_nb, starts_nb, n_nb)

    frame_count = int(len(starts_nb))
    grid_wb = int(n_wb + (frame_count - 1) * h_wb)
    accumulator = np.zeros(grid_wb, dtype=np.float64)
    denominator = np.zeros(grid_wb, dtype=np.float64)

    frame_recons: list[FrameReconstruction] = []
    env_high = np.zeros((frame_count, n_wb // 2 + 1), dtype=np.float64)
    env_low = np.zeros((frame_count, n_nb // 2 + 1), dtype=np.float64)
    env_shape = np.zeros((frame_count, n_wb // 2 + 1), dtype=np.float64)
    frame_waveforms = np.zeros((frame_count, n_wb), dtype=np.float64)
    nb_spectra = np.zeros((frame_count, n_nb // 2 + 1), dtype=np.complex128)
    recon_spectra = np.zeros((frame_count, n_wb // 2 + 1), dtype=np.complex128)
    e_low_orig_arr = np.zeros(frame_count)
    e_low_rec_arr = np.zeros(frame_count)
    e_high_rec_arr = np.zeros(frame_count)
    dev_arr = np.zeros(frame_count)
    gain_arr = np.zeros(frame_count)
    gain_db_arr = np.zeros(frame_count)

    for i in range(frame_count):
        spectrum_nb = rfft_spectrum(frames_nb[i], w_nb)
        model = build_frame_model(i, spectrum_nb, cfg)
        env_high[i] = model.env_high_curve
        env_low[i] = model.env_low_curve
        if model.env_shape_curve is not None:
            env_shape[i] = model.env_shape_curve
        nb_spectra[i] = spectrum_nb

        spectrum_wb = np.zeros(n_wb // 2 + 1, dtype=np.complex128)
        spectrum_wb[: k_low_hi + 1] = ratio * spectrum_nb[: k_low_hi + 1]
        if model.high_spectrum is not None:
            spectrum_wb[high_lo : high_hi + 1] = model.high_spectrum[high_lo : high_hi + 1]

        frame_wave = np.fft.irfft(spectrum_wb, n=n_wb)
        frame_waveforms[i] = frame_wave

        pos = int(starts_wb[i])
        weighted = w_wb * frame_wave
        accumulator[pos : pos + n_wb] += weighted
        denominator[pos : pos + n_wb] += w_wb * w_wb

        frame_recons.append(
            FrameReconstruction(
                frame_index=i,
                model=model,
                spectrum_nb=spectrum_nb,
                spectrum_wb_built=spectrum_wb,
                frame_waveform_wb=frame_wave,
                spectrum_recon_wb=np.zeros_like(spectrum_wb),
                energy_low_orig=0.0,
                energy_low_recon=0.0,
                energy_high_recon=0.0,
                conservation_dev_rel=0.0,
                high_gain_ratio=0.0,
                high_gain_db=0.0,
            )
        )

    recon_wb = np.divide(
        accumulator,
        denominator,
        out=np.zeros_like(accumulator),
        where=denominator > 1e-300,
    )

    recon_frames = extract_frames(recon_wb, starts_wb, n_wb)
    for i in range(frame_count):
        spectrum_recon = rfft_spectrum(recon_frames[i], w_wb)
        recon_spectra[i] = spectrum_recon

        e_low_orig = band_mean_square(nb_spectra[i], n_nb, 0, k_low_hi)
        e_low_rec = band_mean_square(spectrum_recon, n_wb, 0, k_low_hi)
        e_high_rec = band_mean_square(spectrum_recon, n_wb, high_lo, high_hi)
        dev = (e_low_rec - e_low_orig) / max(e_low_orig, 1e-12)
        gain = e_high_rec / max(e_low_orig, 1e-12)
        gain_db = 10.0 * np.log10(max(gain, 1e-12))

        fr = frame_recons[i]
        fr.spectrum_recon_wb = spectrum_recon
        fr.energy_low_orig = e_low_orig
        fr.energy_low_recon = e_low_rec
        fr.energy_high_recon = e_high_rec
        fr.conservation_dev_rel = dev
        fr.high_gain_ratio = gain
        fr.high_gain_db = gain_db

        e_low_orig_arr[i] = e_low_orig
        e_low_rec_arr[i] = e_low_rec
        e_high_rec_arr[i] = e_high_rec
        dev_arr[i] = dev
        gain_arr[i] = gain
        gain_db_arr[i] = gain_db

    duration_nb = plan.length_nb / 8000.0
    duration_wb = recon_wb.shape[0] / cfg.output_sample_rate
    length_audit: dict[str, Any] = {
        "narrowband_input_samples": int(plan.length_nb),
        "narrowband_frame_grid_samples": int(plan.grid_nb),
        "wideband_output_samples": int(recon_wb.shape[0]),
        "wideband_frame_grid_samples": int(grid_wb),
        "rate_ratio": ratio,
        "frame_samples_nb": n_nb,
        "frame_samples_wb": n_wb,
        "frame_shift_samples_nb": h_nb,
        "frame_shift_samples_wb": h_wb,
        "frame_sample_point_delta": int(n_wb - n_nb),
        "per_frame_sample_deltas": [int(n_wb - n_nb)] * frame_count,
        "total_sample_points_added_vs_nb_grid": int(recon_wb.shape[0] - plan.grid_nb),
        "narrowband_duration_s": duration_nb,
        "wideband_duration_s": duration_wb,
        "duration_abs_error_s": abs(duration_wb - duration_nb),
        "grid_mapping_consistent": bool(grid_wb == ratio * plan.grid_nb),
        "ola_length_matches_grid": bool(recon_wb.shape[0] == grid_wb),
        "length_consistent": bool(
            recon_wb.shape[0] == grid_wb
            and grid_wb == ratio * plan.grid_nb
            and abs(duration_wb - duration_nb) < 1.0 / 8000.0
        ),
    }
    if not length_audit["length_consistent"]:
        from .errors import BusinessError, ErrorCode

        raise BusinessError(
            ErrorCode.FRAME_PARAM_INVALID,
            "合成信号长度与帧移叠加网格不一致",
            location="reconstruct.ola",
            expected=length_audit,
            actual={"recon_samples": recon_wb.shape[0]},
        )

    cola_report = {
        "window": cola.window,
        "frame_length_wb": cola.frame_length,
        "frame_shift_wb": cola.frame_shift,
        "cola_constant": cola.cola_constant,
        "max_relative_deviation": cola.max_relative_deviation,
        "ok": cola.ok,
        "reason": cola.reason,
    }

    return ReconstructionResult(
        recording_id=plan.recording_id,
        recon_wb=recon_wb,
        frames=frame_recons,
        env_high_curves=env_high,
        env_low_curves=env_low,
        env_shape_curves=env_shape,
        frame_waveforms=frame_waveforms,
        nb_spectra=nb_spectra,
        recon_spectra=recon_spectra,
        energy_low_orig=e_low_orig_arr,
        energy_low_recon=e_low_rec_arr,
        energy_high_recon=e_high_rec_arr,
        conservation_dev_rel=dev_arr,
        high_gain_ratio=gain_arr,
        high_gain_db=gain_db_arr,
        length_audit=length_audit,
        cola_report=cola_report,
    )
