"""窄带录音描述文件（manifest）与分帧配置的加载、校验。

校验覆盖业务要求 1 的全部硬约束：

* 窄带采样率必须为 8000 Hz；
* 必须是整型 PCM 位宽且位宽/声道数与描述一致（本工具处理单声道）；
* 帧长必须能被帧移整除（``frame_length % frame_shift == 0``）；
* 频带边界不得越出对应采样率的奈奎斯特范围，且必须落在声明的
  整型频率刻度上；
* 输出宽带采样率与 8000 成整数比，两侧帧长/帧移按同一物理时长映射；
* 窗口在输出网格上必须满足 COLA，否则拒绝输出。

任何冲突都抛 :class:`BusinessError`（带错误码与位置），不做静默截断。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ErrorCode, fail
from .framing import WINDOW_FAMILIES, check_ola_cola, frame_starts, grid_length
from .pcm import SUPPORTED_BITS, read_wav_header

NARROWBAND_SAMPLE_RATE = 8000


def _as_int(value: Any, location: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        fail(ErrorCode.MANIFEST_SCHEMA, f"字段必须是整数: {value!r}", location=location, actual=value)
    if isinstance(value, float) and not value.is_integer():
        fail(
            ErrorCode.MANIFEST_SCHEMA,
            f"字段必须是整型频率/采样计数: {value}",
            location=location,
            actual=value,
        )
    result = int(value)
    if minimum is not None and result < minimum:
        fail(
            ErrorCode.MANIFEST_SCHEMA,
            f"字段 {location} 必须 >= {minimum}",
            location=location,
            expected=f">= {minimum}",
            actual=result,
        )
    return result


@dataclass(frozen=True)
class BandSpec:
    key: str
    band_id: str
    lo_hz: int
    hi_hz: int
    role: str

    @property
    def center_hz(self) -> float:
        return (self.lo_hz + self.hi_hz) / 2.0

    @property
    def bandwidth_hz(self) -> int:
        return self.hi_hz - self.lo_hz

    def bin_range(self, tick_hz: int) -> tuple[int, int]:
        return self.lo_hz // tick_hz, self.hi_hz // tick_hz

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "id": self.band_id,
            "role": self.role,
            "lo_hz": self.lo_hz,
            "hi_hz": self.hi_hz,
            "center_hz": self.center_hz,
            "bandwidth_hz": self.bandwidth_hz,
        }


@dataclass
class FrameConfig:
    raw: dict[str, Any]
    frame_length: int
    frame_shift: int
    window: str
    output_sample_rate: int
    frequency_scale_hz: int
    low_band: BandSpec
    high_band: BandSpec
    harmonic: dict[str, Any]
    phase: dict[str, Any]
    energy_budget: dict[str, Any]
    confidence: dict[str, Any]
    reference: dict[str, Any]
    rate_ratio: int
    frame_length_out: int
    frame_shift_out: int
    k_low_lo: int
    k_low_hi: int
    k_high_lo: int
    k_high_hi: int
    cola_ok: bool
    cola_reason: str

    def band_list(self) -> list[dict[str, Any]]:
        tick = self.frequency_scale_hz
        rows = []
        for band, n_fft, rate in (
            (self.low_band, self.frame_length, NARROWBAND_SAMPLE_RATE),
            (self.high_band, self.frame_length_out, self.output_sample_rate),
        ):
            k_lo, k_hi = band.bin_range(tick)
            rows.append(
                {
                    **band.to_dict(),
                    "sample_rate_hz": rate,
                    "fft_frame_samples": n_fft,
                    "frequency_tick_hz": tick,
                    "bin_lo": k_lo,
                    "bin_hi": k_hi,
                    "nyquist_hz": rate // 2,
                }
            )
        return rows


@dataclass
class RecordingPlan:
    index: int
    recording_id: str
    source_path: Path
    source_description: str
    declared_sample_rate: int
    declared_bits: int
    declared_channels: int
    header: Any
    reference_path: Path | None
    reference_header: Any | None
    truth_metadata_path: Path | None
    length_nb: int
    starts: np.ndarray
    frame_count: int
    grid_nb: int
    grid_wb: int
    reference_expected_samples: int

    def frame_rows(self) -> list[dict[str, Any]]:
        rows = []
        for i, start in enumerate(self.starts):
            start = int(start)
            span_end = start + self.frame_length_nb
            rows.append(
                {
                    "recording_id": self.recording_id,
                    "source_path": str(self.source_path),
                    "source_description": self.source_description,
                    "frame_index": i,
                    "start_sample": start,
                    "end_sample_exclusive": span_end,
                    "valid_end_sample": min(span_end, self.length_nb),
                    "padded_samples": max(0, span_end - self.length_nb),
                    "start_time_s": round(start / NARROWBAND_SAMPLE_RATE, 9),
                    "end_time_s": round(span_end / NARROWBAND_SAMPLE_RATE, 9),
                }
            )
        return rows

    frame_length_nb: int = field(default=0)


@dataclass
class ManifestPlan:
    manifest_path: Path
    manifest_dir: Path
    data: dict[str, Any]
    config: FrameConfig
    recordings: list[RecordingPlan]
    seed: int | None


def _parse_band(raw: Any, key: str, location: str) -> BandSpec:
    if not isinstance(raw, dict):
        fail(ErrorCode.MANIFEST_SCHEMA, f"频带配置必须是对象: {raw!r}", location=location)
    band_id = str(raw.get("id", key))
    role = str(raw.get("role", ""))
    lo = _as_int(raw.get("lo_hz"), f"{location}.lo_hz", minimum=0)
    hi = _as_int(raw.get("hi_hz"), f"{location}.hi_hz", minimum=1)
    if lo >= hi:
        fail(
            ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE,
            f"频带 {key} 边界要求 lo_hz < hi_hz",
            location=location,
            expected="lo_hz < hi_hz",
            actual={"lo_hz": lo, "hi_hz": hi},
        )
    return BandSpec(key=key, band_id=band_id, lo_hz=lo, hi_hz=hi, role=role)


def _validate_frame_config(raw: Any) -> FrameConfig:
    if not isinstance(raw, dict):
        fail(ErrorCode.MANIFEST_SCHEMA, "frame_config 必须是对象", location="frame_config")

    frame_length = _as_int(raw.get("frame_length"), "frame_config.frame_length", minimum=2)
    frame_shift = _as_int(raw.get("frame_shift"), "frame_config.frame_shift", minimum=1)
    if frame_shift > frame_length:
        fail(
            ErrorCode.FRAME_PARAM_INVALID,
            "帧移不得大于帧长",
            location="frame_config.frame_shift",
            expected=f"frame_shift <= frame_length ({frame_length})",
            actual=frame_shift,
        )
    if frame_length % frame_shift != 0:
        fail(
            ErrorCode.FRAME_DIVISIBILITY,
            f"帧长 {frame_length} 不能被帧移 {frame_shift} 整除"
            f"（{frame_length} mod {frame_shift} = {frame_length % frame_shift}），"
            "无法形成整数倍重叠的帧网格，拒绝该录音配置。",
            location="frame_config.frame_length/frame_shift",
            expected="frame_length % frame_shift == 0",
            actual={"frame_length": frame_length, "frame_shift": frame_shift, "remainder": frame_length % frame_shift},
        )

    window = str(raw.get("window", "sqrt_periodic_hann"))
    if window not in WINDOW_FAMILIES:
        fail(
            ErrorCode.FRAME_PARAM_INVALID,
            f"未知窗口类型 {window!r}",
            location="frame_config.window",
            expected=list(WINDOW_FAMILIES),
            actual=window,
        )

    output_sr = _as_int(
        raw.get("output_sample_rate", 16000),
        "frame_config.output_sample_rate",
        minimum=NARROWBAND_SAMPLE_RATE,
    )
    if output_sr % NARROWBAND_SAMPLE_RATE != 0:
        fail(
            ErrorCode.RATE_RATIO_CONFLICT,
            f"输出采样率 {output_sr} 与窄带采样率 {NARROWBAND_SAMPLE_RATE} 不成整数比，"
            "无法建立 1:1 帧映射网格。",
            location="frame_config.output_sample_rate",
            expected=f"{NARROWBAND_SAMPLE_RATE} 的整数倍",
            actual=output_sr,
        )
    rate_ratio = output_sr // NARROWBAND_SAMPLE_RATE
    frame_length_out = frame_length * rate_ratio
    frame_shift_out = frame_shift * rate_ratio
    if output_sr % frame_length_out != 0:
        fail(
            ErrorCode.RATE_RATIO_CONFLICT,
            f"输出采样率 {output_sr} 不能被输出帧长 {frame_length_out} 整除",
            location="frame_config.output_sample_rate/frame_length",
            actual={"output_sample_rate": output_sr, "frame_length_out": frame_length_out},
        )

    tick = _as_int(
        raw.get("frequency_scale_hz", NARROWBAND_SAMPLE_RATE // frame_length),
        "frame_config.frequency_scale_hz",
        minimum=1,
    )
    nb_tick = NARROWBAND_SAMPLE_RATE // frame_length
    if NARROWBAND_SAMPLE_RATE % frame_length != 0 or nb_tick != tick:
        fail(
            ErrorCode.FREQ_SCALE_CONFLICT,
            "声明的整型频率刻度与窄带 FFT 网格不一致："
            f"8000 / frame_length={frame_length} 应为整数 {nb_tick if NARROWBAND_SAMPLE_RATE % frame_length == 0 else 'N/A'}，"
            f"但 frequency_scale_hz={tick}。谐波峰必须在声明的整型频率刻度上判定。",
            location="frame_config.frequency_scale_hz",
            expected=f"frequency_scale_hz == 8000 / frame_length == {nb_tick}",
            actual=tick,
        )
    wb_tick = output_sr // frame_length_out
    if wb_tick != tick:
        fail(
            ErrorCode.FREQ_SCALE_CONFLICT,
            f"宽带网格频率刻度 {wb_tick} 与声明刻度 {tick} 不一致",
            location="frame_config.frequency_scale_hz",
            actual={"wb_tick": wb_tick, "declared_tick": tick},
        )

    bands_raw = raw.get("bands")
    if not isinstance(bands_raw, dict) or "low" not in bands_raw or "high" not in bands_raw:
        fail(
            ErrorCode.MANIFEST_SCHEMA,
            "frame_config.bands 必须包含 low 与 high 两个频带定义",
            location="frame_config.bands",
        )
    low_band = _parse_band(bands_raw["low"], "low", "frame_config.bands.low")
    high_band = _parse_band(bands_raw["high"], "high", "frame_config.bands.high")

    if low_band.hi_hz > NARROWBAND_SAMPLE_RATE // 2:
        fail(
            ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE,
            "低频锚定带上界越过 8kHz 窄带奈奎斯特频率 4000Hz",
            location="frame_config.bands.low.hi_hz",
            expected=f"<= {NARROWBAND_SAMPLE_RATE // 2}",
            actual=low_band.hi_hz,
        )
    if high_band.lo_hz < low_band.hi_hz:
        fail(
            ErrorCode.BAND_OVERLAP,
            "待重建高频带下界不得低于低频锚定带上界（频带划分冲突）",
            location="frame_config.bands.high.lo_hz",
            expected=f">= low.hi_hz ({low_band.hi_hz})",
            actual=high_band.lo_hz,
        )
    if high_band.hi_hz > output_sr // 2:
        fail(
            ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE,
            "待重建高频带上界越过宽带输出奈奎斯特频率 "
            f"{output_sr // 2}Hz",
            location="frame_config.bands.high.hi_hz",
            expected=f"<= {output_sr // 2}",
            actual=high_band.hi_hz,
        )
    for band, where in ((low_band, "low"), (high_band, "high")):
        for edge_name, edge in (("lo_hz", band.lo_hz), ("hi_hz", band.hi_hz)):
            if edge % tick != 0:
                fail(
                    ErrorCode.BAND_EDGE_NOT_ON_GRID,
                    f"{where}.{edge_name}={edge} 未落在声明的整型频率刻度 {tick}Hz 上"
                    f"（{edge} mod {tick} = {edge % tick}），无法对齐 FFT 频点。",
                    location=f"frame_config.bands.{where}.{edge_name}",
                    expected=f"{edge_name} % {tick} == 0",
                    actual=edge,
                )

    k_low_lo, k_low_hi = low_band.bin_range(tick)
    k_high_lo, k_high_hi = high_band.bin_range(tick)
    if k_high_hi > frame_length_out // 2:
        fail(
            ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE,
            "高频带最高频点超出宽带 rfft  bin 范围",
            location="frame_config.bands.high.hi_hz",
            actual={"k_high_hi": k_high_hi, "rfft_max_bin": frame_length_out // 2},
        )

    cola = check_ola_cola(window, frame_length_out, frame_shift_out)
    if not cola.ok:
        fail(
            ErrorCode.COLA_FAIL,
            cola.reason,
            location="frame_config.window",
            expected="COLA 常数重叠相加",
            actual={
                "max_relative_deviation": cola.max_relative_deviation,
                "interior_min": cola.interior_min,
                "interior_max": cola.interior_max,
            },
        )

    return FrameConfig(
        raw=raw,
        frame_length=frame_length,
        frame_shift=frame_shift,
        window=window,
        output_sample_rate=output_sr,
        frequency_scale_hz=tick,
        low_band=low_band,
        high_band=high_band,
        harmonic=dict(raw.get("harmonic", {})),
        phase=dict(raw.get("phase", {})),
        energy_budget=dict(raw.get("energy_budget", {})),
        confidence=dict(raw.get("confidence", {})),
        reference=dict(raw.get("reference", {})),
        rate_ratio=rate_ratio,
        frame_length_out=frame_length_out,
        frame_shift_out=frame_shift_out,
        k_low_lo=k_low_lo,
        k_low_hi=k_low_hi,
        k_high_lo=k_high_lo,
        k_high_hi=k_high_hi,
        cola_ok=cola.ok,
        cola_reason=cola.reason,
    )


def _resolve(base_dir: Path, value: Any) -> Path | None:
    if value is None:
        return None
    path = Path(str(value))
    if not path.is_absolute():
        path = base_dir / path
    return path


def build_plan(data: dict[str, Any], manifest_path: Path) -> ManifestPlan:
    manifest_path = Path(manifest_path).resolve()
    base_dir = manifest_path.parent
    config = _validate_frame_config(data.get("frame_config"))

    recordings_raw = data.get("recordings")
    if not isinstance(recordings_raw, list) or not recordings_raw:
        fail(
            ErrorCode.MANIFEST_SCHEMA,
            "manifest 必须包含非空 recordings 列表",
            location="recordings",
        )

    plans: list[RecordingPlan] = []
    seen_ids: set[str] = set()
    for index, rec in enumerate(recordings_raw):
        loc = f"recordings[{index}]"
        if not isinstance(rec, dict):
            fail(ErrorCode.MANIFEST_SCHEMA, "录音描述必须是对象", location=loc)
        recording_id = str(rec.get("recording_id") or f"recording_{index:02d}")
        if recording_id in seen_ids:
            fail(ErrorCode.MANIFEST_SCHEMA, f"recording_id 重复: {recording_id}", location=f"{loc}.recording_id")
        seen_ids.add(recording_id)

        source_desc = rec.get("source_description")
        if not isinstance(source_desc, str) or not source_desc.strip():
            fail(
                ErrorCode.MANIFEST_SCHEMA,
                "每条录音必须提供非空 source_description（来源说明，逐帧标注用）",
                location=f"{loc}.source_description",
            )

        source_path = _resolve(base_dir, rec.get("source_path"))
        if source_path is None:
            fail(ErrorCode.MANIFEST_SCHEMA, "缺少 source_path", location=f"{loc}.source_path")
        header = read_wav_header(source_path)

        declared_sr = _as_int(
            rec.get("sample_rate", NARROWBAND_SAMPLE_RATE),
            f"{loc}.sample_rate",
            minimum=1,
        )
        declared_bits = _as_int(
            rec.get("sample_width_bits", 16),
            f"{loc}.sample_width_bits",
            minimum=1,
        )
        declared_channels = _as_int(
            rec.get("channels", 1),
            f"{loc}.channels",
            minimum=1,
        )

        if declared_sr != NARROWBAND_SAMPLE_RATE:
            fail(
                ErrorCode.SR_MISMATCH,
                f"窄带录音描述采样率必须为 {NARROWBAND_SAMPLE_RATE}Hz",
                location=f"{loc}.sample_rate",
                expected=NARROWBAND_SAMPLE_RATE,
                actual=declared_sr,
            )
        if header.sample_rate != NARROWBAND_SAMPLE_RATE:
            fail(
                ErrorCode.SR_MISMATCH,
                f"窄带 WAV 实际采样率为 {header.sample_rate}Hz，业务要求 {NARROWBAND_SAMPLE_RATE}Hz",
                location=f"{loc}.source_path (WAV header sample_rate)",
                expected=NARROWBAND_SAMPLE_RATE,
                actual=header.sample_rate,
            )
        if declared_bits not in SUPPORTED_BITS:
            fail(
                ErrorCode.PCM_WIDTH_UNSUPPORTED,
                f"声明的整型 PCM 位宽 {declared_bits} 不受支持",
                location=f"{loc}.sample_width_bits",
                expected=list(SUPPORTED_BITS),
                actual=declared_bits,
            )
        if header.sample_width_bits != declared_bits:
            fail(
                ErrorCode.PCM_WIDTH_MISMATCH,
                "描述的 PCM 位宽与 WAV 头不一致",
                location=f"{loc}.sample_width_bits",
                expected=declared_bits,
                actual=header.sample_width_bits,
            )
        if header.sample_width_bits not in SUPPORTED_BITS:
            fail(
                ErrorCode.PCM_WIDTH_UNSUPPORTED,
                f"WAV 实际位宽 {header.sample_width_bits} 不受支持",
                location=f"{loc}.source_path (WAV header sampwidth)",
                expected=list(SUPPORTED_BITS),
                actual=header.sample_width_bits,
            )
        if header.channels != declared_channels:
            fail(
                ErrorCode.CHANNEL_MISMATCH,
                "描述声道数与 WAV 头不一致",
                location=f"{loc}.channels",
                expected=declared_channels,
                actual=header.channels,
            )
        if header.channels != 1:
            fail(
                ErrorCode.CHANNEL_NOT_MONO,
                "本重建流水线当前仅处理单声道窄带录音；请先按声道拆分或提供单声道 PCM",
                location=f"{loc}.source_path (WAV header nchannels)",
                expected=1,
                actual=header.channels,
            )

        reference_path = _resolve(base_dir, rec.get("reference_path"))
        reference_header = None
        reference_expected = 0
        if reference_path is not None:
            reference_header = read_wav_header(reference_path)
            if reference_header.sample_rate != config.output_sample_rate:
                fail(
                    ErrorCode.SR_MISMATCH,
                    "同步宽带参考录音采样率必须等于 frame_config.output_sample_rate",
                    location=f"{loc}.reference_path (WAV header sample_rate)",
                    expected=config.output_sample_rate,
                    actual=reference_header.sample_rate,
                )
            if reference_header.channels != 1:
                fail(
                    ErrorCode.CHANNEL_NOT_MONO,
                    "宽带参考录音必须为单声道",
                    location=f"{loc}.reference_path (WAV header nchannels)",
                    expected=1,
                    actual=reference_header.channels,
                )
            if reference_header.sample_width_bits not in SUPPORTED_BITS:
                fail(
                    ErrorCode.PCM_WIDTH_UNSUPPORTED,
                    "宽带参考位宽不受支持",
                    location=f"{loc}.reference_path (WAV header sampwidth)",
                    expected=list(SUPPORTED_BITS),
                    actual=reference_header.sample_width_bits,
                )
            reference_expected = int(
                round(header.frame_count * config.output_sample_rate / NARROWBAND_SAMPLE_RATE)
            )
            tolerance = config.frame_shift_out
            if abs(reference_header.frame_count - reference_expected) > tolerance:
                fail(
                    ErrorCode.REFERENCE_ALIGNMENT,
                    "宽带参考与窄带录音时长/帧网格未对齐（差值超过一个输出帧移），"
                    "无法逐帧同步对照，拒绝处理。",
                    location=f"{loc}.reference_path (WAV header nframes)",
                    expected=f"约 {reference_expected} 个 {config.output_sample_rate}Hz 采样"
                    f"（容差 ±{tolerance}）",
                    actual=reference_header.frame_count,
                )

        truth_path = _resolve(base_dir, rec.get("truth_metadata"))
        if truth_path is not None and not truth_path.exists():
            fail(
                ErrorCode.AUDIO_NOT_FOUND,
                f"真值元数据文件不存在: {truth_path}",
                location=f"{loc}.truth_metadata",
            )

        length_nb = int(header.frame_count)
        starts = frame_starts(length_nb, config.frame_length, config.frame_shift)
        frame_count = int(len(starts))
        grid_nb = grid_length(frame_count, config.frame_length, config.frame_shift)
        grid_wb = grid_length(frame_count, config.frame_length_out, config.frame_shift_out)

        plan = RecordingPlan(
            index=index,
            recording_id=recording_id,
            source_path=source_path,
            source_description=source_desc.strip(),
            declared_sample_rate=declared_sr,
            declared_bits=declared_bits,
            declared_channels=declared_channels,
            header=header,
            reference_path=reference_path,
            reference_header=reference_header,
            truth_metadata_path=truth_path,
            length_nb=length_nb,
            starts=starts,
            frame_count=frame_count,
            grid_nb=grid_nb,
            grid_wb=grid_wb,
            reference_expected_samples=reference_expected,
        )
        plan.frame_length_nb = config.frame_length
        plans.append(plan)

    seed = data.get("seed")
    return ManifestPlan(
        manifest_path=manifest_path,
        manifest_dir=base_dir,
        data=data,
        config=config,
        recordings=plans,
        seed=int(seed) if isinstance(seed, (int, float)) and not isinstance(seed, bool) else None,
    )


def load_manifest(path: str | Path) -> ManifestPlan:
    path = Path(path)
    if not path.exists():
        fail(ErrorCode.MANIFEST_NOT_FOUND, f"清单文件不存在: {path}", location=str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(
            ErrorCode.MANIFEST_SCHEMA,
            f"manifest JSON 解析失败: {exc}",
            location=f"{path}:line {exc.lineno}:col {exc.colno}",
        )
    if not isinstance(data, dict):
        fail(ErrorCode.MANIFEST_SCHEMA, "manifest 顶层必须是 JSON 对象", location=str(path))
    return build_plan(data, path)


def plan_overview(plan: ManifestPlan) -> dict[str, Any]:
    cfg = plan.config
    return {
        "manifest": str(plan.manifest_path),
        "seed": plan.seed,
        "frame_config": {
            "frame_length_nb": cfg.frame_length,
            "frame_shift_nb": cfg.frame_shift,
            "frame_length_wb": cfg.frame_length_out,
            "frame_shift_wb": cfg.frame_shift_out,
            "window": cfg.window,
            "sample_rate_nb": NARROWBAND_SAMPLE_RATE,
            "output_sample_rate": cfg.output_sample_rate,
            "frequency_scale_hz": cfg.frequency_scale_hz,
            "rate_ratio": cfg.rate_ratio,
            "cola": {
                "ok": cfg.cola_ok,
                "reason": cfg.cola_reason,
            },
        },
        "bands": cfg.band_list(),
        "recordings": [
            {
                "recording_id": rec.recording_id,
                "source_path": str(rec.source_path),
                "source_description": rec.source_description,
                "sample_rate": rec.header.sample_rate,
                "pcm_bits": rec.header.sample_width_bits,
                "channels": rec.header.channels,
                "nb_samples": rec.length_nb,
                "frame_count": rec.frame_count,
                "grid_nb_samples": rec.grid_nb,
                "grid_wb_samples": rec.grid_wb,
                "reference_path": str(rec.reference_path) if rec.reference_path else None,
                "reference_samples": rec.reference_header.frame_count if rec.reference_header else None,
                "truth_metadata": str(rec.truth_metadata_path) if rec.truth_metadata_path else None,
                "frames": rec.frame_rows(),
            }
            for rec in plan.recordings
        ],
    }
