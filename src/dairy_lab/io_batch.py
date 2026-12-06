"""批次目录读取、统一时间基准对齐与输入一致性校验。

批次目录约定（由 synthetic.generate_batch 生成，也可手工放置）::

    <batch_dir>/
      batch.json                 # 批次配置（含声明采样率与通道）
      curves/<CHANNEL>.csv       # 表头 time_s,value（或单列 value）
      audio/<CHANNEL>.wav        # 单声道 PCM16 同步采样通道录音
      noise_ref/bg_reference.wav
      noise_ref/bg_reference_curve.csv   # 可选，曲线域本底参考
      truth/...                  # 仅合成样本存在

采样率不一致抛 ``SampleRateMismatchError``；帧长/样本数不一致抛
``FrameLengthMismatchError``；通道集合或时间基准不一致分别抛
``ChannelMismatchError`` / ``TimeBaseMismatchError``。
"""

from __future__ import annotations

import csv
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import BatchConfig, load_batch_config
from .errors import (
    ChannelMismatchError,
    FrameLengthMismatchError,
    MissingInputError,
    SampleRateMismatchError,
    TimeBaseMismatchError,
)

RATE_TOLERANCE = 0.02
DURATION_TOLERANCE_S = 0.10


@dataclass
class ChannelData:
    channel: str
    curve_t: np.ndarray
    curve_y: np.ndarray
    curve_fs: float
    audio: np.ndarray
    audio_fs: int


@dataclass
class BatchData:
    batch_dir: Path
    config: BatchConfig
    channels: dict[str, ChannelData] = field(default_factory=dict)
    ref_audio: np.ndarray | None = None
    ref_audio_fs: int | None = None
    ref_curve_t: np.ndarray | None = None
    ref_curve_y: np.ndarray | None = None
    ref_curve_fs: float | None = None

    @property
    def batch_id(self) -> str:
        return self.config.batch_id

    def ordered_channels(self) -> list[str]:
        return [ch for ch in self.config.channels if ch in self.channels]


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """读取 PCM16/PCM8/PCM32 WAV 为 float64 单声道波形与采样率。"""

    path = Path(path)
    try:
        with wave.open(str(path), "rb") as wav:
            sample_rate = wav.getframerate()
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            raw = wav.readframes(wav.getnframes())
    except FileNotFoundError as exc:
        raise MissingInputError(f"录音文件不存在: {path}", details={"path": str(path)}) from exc
    except wave.Error as exc:
        raise FrameLengthMismatchError(f"WAV 文件无法解析: {path}: {exc}",
                                       details={"path": str(path)}) from exc
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise FrameLengthMismatchError(f"不支持的 WAV 位深 {width * 8}-bit: {path}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, int(sample_rate)


def read_curve_csv(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """读取曲线 CSV；支持 ``time_s,value`` 两列或单列数值序列。"""

    path = Path(path)
    if not path.exists():
        raise MissingInputError(f"曲线文件不存在: {path}", details={"path": str(path)})
    with open(path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    if not rows:
        raise FrameLengthMismatchError(f"曲线文件为空: {path}")
    header = [cell.strip().lower() for cell in rows[0]]
    start = 0
    time_col = None
    value_col = 0
    if any(name in header for name in ("time_s", "time", "t", "时间")):
        start = 1
        for candidate in ("time_s", "time", "t", "时间"):
            if candidate in header:
                time_col = header.index(candidate)
                break
        for candidate in ("value", "y", "value", "信号", "响应"):
            if candidate in header:
                value_col = header.index(candidate)
                break
        else:
            value_col = 1 if len(header) > 1 else 0
    times: list[float] = []
    values: list[float] = []
    for row in rows[start:]:
        try:
            values.append(float(row[value_col]))
            if time_col is not None:
                times.append(float(row[time_col]))
        except (ValueError, IndexError) as exc:
            raise FrameLengthMismatchError(f"曲线 CSV 存在无法解析的数值行: {path}",
                                           details={"row": row}) from exc
    y = np.asarray(values, dtype=np.float64)
    if time_col is not None and len(times) == len(y):
        t = np.asarray(times, dtype=np.float64)
    else:
        t = np.arange(len(y), dtype=np.float64)
    if len(y) < 9:
        raise FrameLengthMismatchError(f"曲线样本数过少 ({len(y)}): {path}")
    return t, y


def _check_rate(actual: float, expected: int, kind: str, channel: str, path: Path) -> float:
    if expected and abs(actual - expected) > max(RATE_TOLERANCE * expected, 1e-6):
        raise SampleRateMismatchError(
            f"{kind}采样率不一致: 通道 {channel} 文件 {path.name} 实测 {actual:.3f} Hz，"
            f"配置声明 {expected} Hz",
            details={"channel": channel, "actual_hz": actual, "expected_hz": expected,
                     "path": str(path), "kind": kind},
        )
    return actual


def load_batch(batch_dir: str | Path, *, config_path: str | Path | None = None) -> BatchData:
    """加载并校验整个批次；任何对齐问题都抛出带 code 的异常。"""

    batch_dir = Path(batch_dir)
    if not batch_dir.is_dir():
        raise MissingInputError(f"批次目录不存在: {batch_dir}", details={"batch_dir": str(batch_dir)})
    cfg_path = Path(config_path) if config_path else batch_dir / "batch.json"
    config = load_batch_config(cfg_path)
    if config.path is None or config.path != cfg_path:
        config.path = cfg_path
        config.sha256 = None

    curve_dir = batch_dir / "curves"
    audio_dir = batch_dir / "audio"
    if not curve_dir.is_dir():
        raise MissingInputError(f"缺少曲线目录: {curve_dir}", details={"path": str(curve_dir)})
    if not audio_dir.is_dir():
        raise MissingInputError(f"缺少录音目录: {audio_dir}", details={"path": str(audio_dir)})

    curve_files = {p.stem: p for p in curve_dir.glob("*.csv")}
    audio_files = {p.stem: p for p in audio_dir.glob("*.wav")}
    config_channels = set(config.channels)
    curve_channels = set(curve_files)
    audio_channels = set(audio_files)

    missing_curves = sorted(config_channels - curve_channels)
    missing_audio = sorted(config_channels - audio_channels)
    if missing_curves or missing_audio:
        raise MissingInputError(
            f"批次 {config.batch_id} 缺少通道文件: 曲线 {missing_curves} / 录音 {missing_audio}",
            details={"missing_curves": missing_curves, "missing_audio": missing_audio},
        )
    if curve_channels != audio_channels:
        raise ChannelMismatchError(
            f"曲线通道集合 {sorted(curve_channels)} 与录音通道集合 "
            f"{sorted(audio_channels)} 不一致",
            details={"curve_channels": sorted(curve_channels),
                     "audio_channels": sorted(audio_channels)},
        )
    extra = (curve_channels | audio_channels) - config_channels
    if extra:
        raise ChannelMismatchError(
            f"存在批次配置未声明的通道: {sorted(extra)}",
            details={"extra_channels": sorted(extra), "declared": sorted(config_channels)},
        )

    data = BatchData(batch_dir=batch_dir, config=config)
    curve_lengths: dict[str, int] = {}
    curve_rates: dict[str, float] = {}
    curve_grids: dict[str, np.ndarray] = {}
    audio_lengths: dict[str, int] = {}
    audio_rates: dict[str, int] = {}
    audio_durations: dict[str, float] = {}

    for channel in config.channels:
        curve_path = curve_files[channel]
        audio_path = audio_files[channel]
        c_t, c_y = read_curve_csv(curve_path)
        if len(c_t) > 1 and np.all(np.diff(c_t) > 0):
            dt_median = float(np.median(np.diff(c_t)))
            curve_fs = 1.0 / dt_median if dt_median > 0 else float(config.curve_fs)
        else:
            curve_fs = float(config.curve_fs)
        _check_rate(curve_fs, config.curve_fs, "检测曲线", channel, curve_path)
        if abs(float(c_t[-1]) - config.duration_s) > DURATION_TOLERANCE_S and len(c_t) > 1:
            raise TimeBaseMismatchError(
                f"通道 {channel} 曲线时间终点 {c_t[-1]:.3f}s 与配置时长 "
                f"{config.duration_s:.3f}s 偏差超过 {DURATION_TOLERANCE_S}s",
                details={"channel": channel, "curve_end_s": float(c_t[-1]),
                         "config_duration_s": config.duration_s},
            )
        curve_lengths[channel] = len(c_y)
        curve_rates[channel] = curve_fs
        curve_grids[channel] = c_t

        audio, audio_fs = read_wav(audio_path)
        _check_rate(float(audio_fs), config.audio_fs, "采样通道录音", channel, audio_path)
        audio_lengths[channel] = len(audio)
        audio_rates[channel] = audio_fs
        audio_durations[channel] = len(audio) / audio_fs
        if abs(audio_durations[channel] - config.duration_s) > DURATION_TOLERANCE_S:
            raise TimeBaseMismatchError(
                f"通道 {channel} 录音时长 {audio_durations[channel]:.3f}s 与配置时长 "
                f"{config.duration_s:.3f}s 偏差超过 {DURATION_TOLERANCE_S}s",
                details={"channel": channel, "audio_duration_s": audio_durations[channel],
                         "config_duration_s": config.duration_s},
            )
        data.channels[channel] = ChannelData(
            channel=channel, curve_t=c_t, curve_y=c_y, curve_fs=curve_fs,
            audio=audio, audio_fs=audio_fs,
        )

    # 跨通道帧长一致性（采样率已一致时，样本数即帧长）。
    if len(set(curve_lengths.values())) > 1:
        raise FrameLengthMismatchError(
            f"各通道曲线样本帧数不一致: {curve_lengths}",
            details={"curve_lengths": curve_lengths},
        )
    if len(set(audio_rates.values())) > 1:
        raise SampleRateMismatchError(
            f"各通道录音采样率不一致: {audio_rates}", details={"audio_rates": audio_rates}
        )
    if len(set(audio_lengths.values())) > 1:
        raise FrameLengthMismatchError(
            f"各通道录音样本帧数不一致（采样率相同但帧长不同）: {audio_lengths}",
            details={"audio_lengths": audio_lengths},
        )
    base_grid = curve_grids[config.channels[0]]
    for channel in config.channels[1:]:
        if curve_grids[channel].shape != base_grid.shape or \
                np.max(np.abs(curve_grids[channel] - base_grid)) > 1e-6:
            raise FrameLengthMismatchError(
                f"通道 {channel} 与 {config.channels[0]} 的曲线时间基准网格不一致",
                details={"channel": channel},
            )

    ref_wav = batch_dir / "noise_ref" / "bg_reference.wav"
    if not ref_wav.exists():
        raise MissingInputError(
            f"缺少标称设备本底噪声参考片段: {ref_wav}", details={"path": str(ref_wav)}
        )
    data.ref_audio, data.ref_audio_fs = read_wav(ref_wav)
    if data.ref_audio_fs != config.audio_fs:
        raise SampleRateMismatchError(
            f"本底参考录音采样率 {data.ref_audio_fs} Hz 与批次录音 "
            f"{config.audio_fs} Hz 不一致",
            details={"ref_fs": data.ref_audio_fs, "batch_fs": config.audio_fs},
        )
    ref_curve = batch_dir / "noise_ref" / "bg_reference_curve.csv"
    if ref_curve.exists():
        rt, ry = read_curve_csv(ref_curve)
        data.ref_curve_t, data.ref_curve_y = rt, ry
        if len(rt) > 1:
            data.ref_curve_fs = 1.0 / float(np.median(np.diff(rt)))
    return data


def align_curve_to_frames(curve_t: np.ndarray, curve_y: np.ndarray,
                          frame_times: np.ndarray) -> np.ndarray:
    """把曲线数值线性插值到 STFT 帧时间格（统一时间基准）。"""

    return np.interp(frame_times, curve_t, curve_y)
