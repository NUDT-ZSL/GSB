from __future__ import annotations

from typing import Any

import numpy as np

from .pcm import read_pcm_s16le


OFFSET_CONVENTION = (
    "offset_ms[c] = T_unified(t_local=0 of c) - T_unified(t_local=0 of reference); "
    "mapping: T_unified = t_local_ms + offset_ms[c]. "
    "FFT cross-correlation peak signed lag m = t_ref(event) - t_cam(event) = offset_ms[c]."
)


def fft_crosscorr_signed_lag(
    reference: np.ndarray,
    camera: np.ndarray,
    sample_rate_hz: float,
    max_lag_ms: float = 10000.0,
    refine: bool = True,
) -> dict[str, Any]:
    """用 FFT 线性互相关求 camera 相对 reference 的有符号滞后。

    采用 ``corr = ifft(fft(ref, N) * conj(fft(cam, N)))``，其输出索引 m
    满足 ``corr[m] = sum_n ref[n] * cam[n - m]``；因此峰值有符号索引
    ``m = n_ref_event - n_cam_event``，换算成毫秒即本工作台的 offset_ms。
    负滞后以 ``N + m`` 的绕回索引出现，这里统一映射回 ``[-N/2, N/2)``。
    """
    ref = np.asarray(reference, dtype=np.float64)
    cam = np.asarray(camera, dtype=np.float64)
    nfft = 1
    needed = ref.shape[0] + cam.shape[0] - 1
    while nfft < needed:
        nfft *= 2
    spectrum = np.fft.rfft(ref, nfft) * np.conj(np.fft.rfft(cam, nfft))
    corr = np.fft.irfft(spectrum, nfft)

    max_lag_samples = int(round(max_lag_ms * sample_rate_hz / 1000.0))
    max_lag_samples = min(max_lag_samples, nfft // 2 - 1)
    lag_index = np.arange(nfft)
    signed = np.where(lag_index <= nfft // 2, lag_index, lag_index - nfft)
    window = np.abs(signed) <= max_lag_samples
    candidates = np.where(window)[0]
    peak_idx = int(candidates[int(np.argmax(corr[candidates]))])
    peak_m = float(signed[peak_idx])
    peak_value = float(corr[peak_idx])

    sub_sample = 0.0
    if refine and 0 < peak_idx < nfft - 1:
        y0 = float(corr[peak_idx - 1])
        y1 = float(corr[peak_idx])
        y2 = float(corr[peak_idx + 1])
        denominator = y0 - 2.0 * y1 + y2
        if abs(denominator) > 1e-12:
            delta = 0.5 * (y0 - y2) / denominator
            delta = max(-1.0, min(1.0, delta))
            sub_sample = delta
    peak_m_refined = peak_m + sub_sample
    lag_ms = peak_m_refined * 1000.0 / sample_rate_hz

    ref_energy = float(np.sqrt(np.mean(ref ** 2)) + 1e-12)
    cam_energy = float(np.sqrt(np.mean(cam ** 2)) + 1e-12)
    normalized_peak = peak_value / (len(ref) * ref_energy * cam_energy)
    return {
        "lag_samples": round(peak_m_refined, 3),
        "lag_ms": round(lag_ms, 3),
        "integer_offset_ms": int(round(lag_ms)),
        "peak_correlation": round(peak_value, 3),
        "normalized_peak": round(normalized_peak, 6),
        "peak_index": peak_idx,
    }


def beat_train_offset_ms(
    ref_beats_ms: list[int],
    cam_beats_ms: list[int],
    horizon_ms: int,
    max_lag_ms: int = 10000,
) -> dict[str, Any]:
    """把两套节拍标记建成 1ms 脉冲串做互相关，返回整数毫秒偏移。"""
    horizon = max(int(horizon_ms), max(ref_beats_ms, default=0), max(cam_beats_ms, default=0)) + 1
    ref_train = np.zeros(horizon, dtype=np.float64)
    cam_train = np.zeros(horizon, dtype=np.float64)
    for t in ref_beats_ms:
        if 0 <= t < horizon:
            ref_train[int(t)] = 1.0
    for t in cam_beats_ms:
        if 0 <= t < horizon:
            cam_train[int(t)] = 1.0
    result = fft_crosscorr_signed_lag(ref_train, cam_train, 1000.0, float(max_lag_ms), refine=False)

    pairs: list[dict[str, int]] = []
    ref_set = {int(t): i for i, t in enumerate(ref_beats_ms)}
    cam_set = {int(t): i for i, t in enumerate(cam_beats_ms)}
    common = sorted(set(ref_beats_ms) & set(cam_beats_ms))
    for t in common:
        pairs.append({"ref_beat_ms": int(t), "cam_beat_ms": int(t), "delta_ms": 0})
    return {
        "integer_offset_ms": result["integer_offset_ms"],
        "lag_ms": result["lag_ms"],
        "peak_correlation": result["peak_correlation"],
        "common_exact_time_pairs": len(common),
        "note": "脉冲串互相关；同一音乐节拍在两套本地标记中的时刻差即偏移",
    }


def beat_pair_deltas(
    ref_beats: dict[str, Any],
    cam_beats: dict[str, Any],
    estimated_offset_ms: int,
) -> dict[str, Any]:
    """按全局节拍索引配对可辨节拍，逐对计算 t_ref_local - t_cam_local。"""
    ref_index = {int(idx): int(t) for idx, t in zip(ref_beats["beat_indices"], ref_beats["beats_ms"])}
    cam_index = {int(idx): int(t) for idx, t in zip(cam_beats["beat_indices"], cam_beats["beats_ms"])}
    common_indices = sorted(set(ref_index) & set(cam_index))
    deltas = [ref_index[i] - cam_index[i] for i in common_indices]
    residuals = [abs(d - estimated_offset_ms) for d in deltas]
    return {
        "paired_beat_count": len(common_indices),
        "delta_min_ms": min(deltas) if deltas else None,
        "delta_max_ms": max(deltas) if deltas else None,
        "delta_median_ms": int(np.median(deltas)) if deltas else None,
        "max_abs_residual_vs_estimate_ms": max(residuals) if residuals else None,
        "pair_sample": [
            {"beat_index": i, "ref_local_ms": ref_index[i], "cam_local_ms": cam_index[i], "delta_ms": ref_index[i] - cam_index[i]}
            for i in common_indices[:8]
        ],
    }


def beat_marker_crosscorrelation(
    ref_beats: dict[str, Any],
    cam_beats: dict[str, Any],
    max_lag_ms: int = 10000,
) -> dict[str, Any]:
    """按节拍标记的全局节拍编号成对匹配，对时延差做直方图互相关。

    均匀节拍网格直接做脉冲串 FFT 互相关会在节拍周期整数倍处产生混叠峰；
    利用节拍标记自带的节拍序号把同一音乐节拍成对配准后，``t_ref_local -
    t_cam_local`` 的众数即无混叠的整数毫秒偏移。这正是“节拍标记成对可辨”
    样本上的互相关时延估计。
    """
    ref_index = {int(idx): int(t) for idx, t in zip(ref_beats["beat_indices"], ref_beats["beats_ms"])}
    cam_index = {int(idx): int(t) for idx, t in zip(cam_beats["beat_indices"], cam_beats["beats_ms"])}
    common = sorted(set(ref_index) & set(cam_index))
    deltas = [ref_index[i] - cam_index[i] for i in common]
    histogram: dict[int, int] = {}
    for delta in deltas:
        if abs(delta) <= max_lag_ms:
            histogram[delta] = histogram.get(delta, 0) + 1
    if histogram:
        peak_delta = max(
            sorted(histogram),
            key=lambda d: (histogram[d], -abs(d), -d),
        )
        peak_count = histogram[peak_delta]
        residuals = [abs(d - peak_delta) for d in deltas]
    else:
        peak_delta = 0
        peak_count = 0
        residuals = []
    return {
        "method": "paired_beat_marker_histogram_crosscorrelation",
        "paired_beat_count": len(common),
        "offset_ms": int(peak_delta),
        "peak_pair_count": int(peak_count),
        "max_abs_residual_ms": max(residuals) if residuals else None,
        "histogram_top": sorted(histogram.items(), key=lambda kv: (-kv[1], kv[0]))[:5],
    }


def direction_label(offset_ms: int) -> str:
    if offset_ms == 0:
        return "reference_zero"
    return "early" if offset_ms < 0 else "late"


def direction_text(offset_ms: int) -> str:
    if offset_ms == 0:
        return "与参考机位同一起录零点（偏移为 0）"
    if offset_ms < 0:
        return f"该机位起录零点比参考机位早 {abs(offset_ms)} ms（负方向）"
    return f"该机位起录零点比参考机位晚 {offset_ms} ms（正方向）"


def estimate_offsets(dataset: dict[str, Any]) -> dict[str, Any]:
    """读取各机位 PCM 与节拍标记，估计相对参考机位的整数毫秒偏移。"""
    cfg = dataset["cfg"]
    data_dir = dataset["data_dir"]
    reference_id = cfg["reference_camera"]
    audio_manifest = dataset["audio_manifest"]
    sample_rate = int(audio_manifest["sample_rate_hz"])

    ref_audio = read_pcm_s16le(data_dir / audio_manifest["tracks"][reference_id])
    ref_beats = dataset["cameras"][reference_id]["beats"]
    horizon_ms = max(int(cam["frames"]["duration_ms"]) for cam in dataset["cameras"].values())

    camera_rows: list[dict[str, Any]] = []
    for cam_cfg in cfg["cameras"]:
        camera_rows.append(
            estimate_one_camera(
                dataset, cam_cfg, ref_audio, ref_beats, horizon_ms, sample_rate
            )
        )

    return {
        "schema": "dance-workbench/offset-table/v1",
        "time_base": "unified_integer_millisecond",
        "reference_camera": reference_id,
        "convention": OFFSET_CONVENTION,
        "tolerance_ms": int(cfg["timeline"]["offset_tolerance_ms"]),
        "cameras": camera_rows,
    }


def estimate_one_camera(
    dataset: dict[str, Any],
    cam_cfg: dict[str, Any],
    ref_audio: np.ndarray,
    ref_beats: dict[str, Any],
    horizon_ms: int,
    sample_rate: int,
) -> dict[str, Any]:
    """估计单个机位相对参考机位的偏移（增量重算时可只调用被修订机位）。"""
    data_dir = dataset["data_dir"]
    audio_manifest = dataset["audio_manifest"]
    reference_id = dataset["cfg"]["reference_camera"]
    cam_id = cam_cfg["id"]
    cam_data = dataset["cameras"][cam_id]
    beats = cam_data["beats"]

    if cam_id == reference_id:
        audio_result = {
            "lag_samples": 0.0,
            "lag_ms": 0.0,
            "integer_offset_ms": 0,
            "peak_correlation": 1.0,
            "normalized_peak": 1.0,
            "peak_index": 0,
        }
        beat_marker = beat_marker_crosscorrelation(ref_beats, beats)
        beat_train = beat_train_offset_ms(ref_beats["beats_ms"], beats["beats_ms"], horizon_ms)
        pairs = beat_pair_deltas(ref_beats, beats, 0)
        final_offset = 0
        methods_agree = True
    else:
        cam_audio = read_pcm_s16le(data_dir / audio_manifest["tracks"][cam_id])
        audio_result = fft_crosscorr_signed_lag(ref_audio, cam_audio, sample_rate)
        beat_marker = beat_marker_crosscorrelation(ref_beats, beats)
        beat_train = beat_train_offset_ms(ref_beats["beats_ms"], beats["beats_ms"], horizon_ms)
        final_offset = int(audio_result["integer_offset_ms"])
        beat_marker_offset = int(beat_marker["offset_ms"])
        methods_agree = abs(final_offset - beat_marker_offset) <= 2
        pairs = beat_pair_deltas(ref_beats, beats, final_offset)

    return {
        "camera_id": cam_id,
        "camera_name": cam_cfg["name"],
        "role": cam_cfg.get("role", ""),
        "estimated_offset_ms": int(final_offset),
        "direction": direction_label(int(final_offset)),
        "direction_text": direction_text(int(final_offset)),
        "audio_xc": audio_result,
        "audio_xc_offset_ms": int(audio_result["integer_offset_ms"]),
        "beat_marker_xc": beat_marker,
        "beat_marker_offset_ms": int(beat_marker["offset_ms"]),
        "beat_train_fft_xc": beat_train,
        "beat_train_xc_offset_ms": int(beat_train["integer_offset_ms"]),
        "audio_beat_agree_within_2ms": bool(methods_agree),
        "beat_pairs": pairs,
        "offset_convention": OFFSET_CONVENTION,
    }


def offsets_as_map(offset_table: dict[str, Any]) -> dict[str, int]:
    return {row["camera_id"]: int(row["estimated_offset_ms"]) for row in offset_table["cameras"]}
