"""Project parsing and validation.

Validation is intentionally non-fatal at the camera level: one malformed camera
is reported and excluded while the remaining cameras continue through the
pipeline.
"""

from __future__ import annotations

import json
import math
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


class ProjectLoadError(RuntimeError):
    """Raised when the project root or a required shared input is unusable."""


@dataclass
class AudioTrack:
    samples: np.ndarray
    sample_rate: int
    start_timestamp_s: float
    path: str

    @property
    def duration_s(self) -> float:
        return float(self.samples.size / self.sample_rate) if self.sample_rate else 0.0


@dataclass
class CameraRecord:
    camera_id: str
    config: dict[str, Any]
    frame_times_local: np.ndarray
    frames: np.ndarray
    first_source_indices: np.ndarray
    audio: AudioTrack
    frame_mean_rgb: np.ndarray
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def fps(self) -> float:
        return float(self.config["fps"])

    @property
    def start_timestamp_s(self) -> float:
        return float(self.frame_times_local[0])

    @property
    def frame_period_s(self) -> float:
        return 1.0 / self.fps


@dataclass
class Project:
    root: Path
    manifest: dict[str, Any]
    cameras: list[CameraRecord]
    reference_audio: AudioTrack
    script_phases: list[dict[str, Any]]
    installations: dict[str, dict[str, Any]]
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]

    @property
    def analysis_window(self) -> tuple[float, float]:
        session = self.manifest.get("session", {})
        start = float(session.get("analysis_start_s", 0.0))
        end = float(session.get("analysis_end_s", 0.0))
        if end <= start and self.script_phases:
            start = min(float(p["expected_start_s"]) for p in self.script_phases)
            end = max(float(p["expected_end_s"]) for p in self.script_phases)
        return start, end


def _rel(path: str | Path) -> str:
    return Path(path).as_posix()


def _error(
    code: str,
    message: str,
    camera_id: str | None = None,
    field_name: str | None = None,
    path: str | None = None,
    **details: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "message": message}
    if camera_id is not None:
        item["camera_id"] = camera_id
    if field_name is not None:
        item["field"] = field_name
    if path is not None:
        item["path"] = path
    item.update(details)
    return item


def read_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def read_wav(path: str | Path) -> tuple[np.ndarray, int, int]:
    """Read a PCM WAV file as float32 and downmix to mono."""

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        sample_rate = handle.getframerate()
        frame_count = handle.getnframes()
        raw = handle.readframes(frame_count)
    if width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
        data = (data - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        byte_data = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        values = (
            byte_data[:, 0].astype(np.int32)
            | (byte_data[:, 1].astype(np.int32) << 8)
            | (byte_data[:, 2].astype(np.int32) << 16)
        )
        values = np.where(values & 0x800000, values - 0x1000000, values)
        data = values.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"{path}: unsupported PCM sample width {width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), sample_rate, channels


def _validate_timestamp_series(
    camera_id: str,
    declared_fps: float,
    declared_start_s: float,
    timestamps: np.ndarray,
    frame_count: int,
    timestamps_path: str,
) -> tuple[np.ndarray, list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if timestamps.ndim != 1:
        errors.append(
            _error(
                "timestamp_not_1d",
                "逐帧时间戳必须是一维数组",
                camera_id,
                "timestamps",
                timestamps_path,
            )
        )
        return np.asarray([], dtype=np.float64), errors, warnings
    if timestamps.size != frame_count:
        errors.append(
            _error(
                "timestamp_count_mismatch",
                "逐帧时间戳数量与帧数量不一致",
                camera_id,
                "timestamps",
                timestamps_path,
                timestamps=len(timestamps),
                frames=frame_count,
            )
        )
        return np.asarray([], dtype=np.float64), errors, warnings
    timestamps = timestamps.astype(np.float64, copy=False)
    if not np.all(np.isfinite(timestamps)):
        bad = np.flatnonzero(~np.isfinite(timestamps)).tolist()
        errors.append(
            _error(
                "timestamp_non_finite",
                "逐帧时间戳存在 NaN 或无穷值",
                camera_id,
                "timestamps",
                timestamps_path,
                indices=bad[:20],
            )
        )
        return np.asarray([], dtype=np.float64), errors, warnings
    differences = np.diff(timestamps)
    bad_steps = np.flatnonzero(differences <= 0.0)
    if bad_steps.size:
        errors.append(
            _error(
                "timestamp_not_monotonic",
                "逐帧时间戳非严格单调递增",
                camera_id,
                "timestamps",
                timestamps_path,
                indices=[int(i) for i in bad_steps[:20]],
            )
        )
        return np.asarray([], dtype=np.float64), errors, warnings
    if timestamps.size < 2:
        errors.append(
            _error(
                "timestamp_too_short",
                "有效帧不足，无法估计帧率",
                camera_id,
                "timestamps",
                timestamps_path,
            )
        )
        return np.asarray([], dtype=np.float64), errors, warnings

    nominal_steps = differences[differences <= 3.5 / declared_fps]
    if nominal_steps.size == 0:
        nominal_steps = differences
    derived_fps = float(1.0 / np.median(nominal_steps))
    tolerance = max(0.35, declared_fps * 0.04)
    if abs(derived_fps - declared_fps) > tolerance:
        errors.append(
            _error(
                "fps_timestamp_inconsistent",
                "声明帧率与逐帧时间戳不一致",
                camera_id,
                "fps",
                timestamps_path,
                declared_fps=declared_fps,
                derived_fps=round(derived_fps, 6),
                tolerance_fps=round(tolerance, 6),
            )
        )
    if abs(float(timestamps[0]) - declared_start_s) > max(0.16, 1.5 / declared_fps):
        warnings.append(
            _error(
                "start_timestamp_mismatch",
                "起始时间戳与首帧时间不一致，按逐帧时间戳继续",
                camera_id,
                "start_timestamp_s",
                timestamps_path,
                declared_start_s=declared_start_s,
                first_frame_timestamp_s=round(float(timestamps[0]), 6),
            )
        )
    return timestamps, errors, warnings


def load_project(project_path: str | Path) -> Project:
    path = Path(project_path)
    if path.is_dir():
        project_file = path / "project.json"
        root = path
    else:
        project_file = path
        root = path.parent
    if not project_file.exists():
        raise ProjectLoadError(f"找不到工程清单: {project_file}")
    try:
        manifest = read_json(project_file)
    except (OSError, ValueError) as exc:
        raise ProjectLoadError(f"无法读取工程清单: {exc}") from exc

    shared_errors: list[dict[str, Any]] = []
    shared_warnings: list[dict[str, Any]] = []
    cameras: list[CameraRecord] = []

    raw_cameras = manifest.get("cameras")
    if not isinstance(raw_cameras, list) or not raw_cameras:
        raise ProjectLoadError("project.json 缺少非空 cameras 数组")

    for position, config in enumerate(raw_cameras):
        if not isinstance(config, dict):
            shared_errors.append(
                _error("camera_entry_invalid", "机位配置不是对象", position=position)
            )
            continue
        camera_id = str(config.get("id") or f"camera_{position}")
        required = (
            "fps",
            "start_timestamp_s",
            "frames_file",
            "timestamps_file",
            "audio_file",
            "audio_sample_rate",
        )
        missing = [name for name in required if name not in config]
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        if missing:
            errors.append(
                _error(
                    "missing_fields",
                    "机位配置缺少必需字段",
                    camera_id,
                    missing_fields=missing,
                )
            )
            shared_errors.extend(errors)
            continue

        try:
            fps = float(config["fps"])
            start_s = float(config["start_timestamp_s"])
            sample_rate = int(config["audio_sample_rate"])
        except (TypeError, ValueError):
            shared_errors.append(
                _error(
                    "invalid_numeric_metadata",
                    "帧率、起始时间戳或音频采样率不是有效数值",
                    camera_id,
                )
            )
            continue
        if fps <= 0 or not math.isfinite(fps):
            shared_errors.append(
                _error("invalid_fps", "帧率必须为正有限数", camera_id, "fps")
            )
            continue
        if not math.isfinite(start_s):
            shared_errors.append(
                _error(
                    "invalid_start_timestamp",
                    "起始时间戳必须为有限数",
                    camera_id,
                    "start_timestamp_s",
                )
            )
            continue
        if sample_rate <= 0:
            shared_errors.append(
                _error(
                    "invalid_audio_sample_rate",
                    "音频采样率必须为正整数",
                    camera_id,
                    "audio_sample_rate",
                )
            )
            continue

        frames_path = root / str(config["frames_file"])
        timestamps_path = root / str(config["timestamps_file"])
        audio_path = root / str(config["audio_file"])
        missing_paths = [
            _rel(p.relative_to(root))
            for p in (frames_path, timestamps_path, audio_path)
            if not p.exists()
        ]
        if missing_paths:
            shared_errors.append(
                _error(
                    "missing_media_files",
                    "机位媒体文件不存在",
                    camera_id,
                    missing_files=missing_paths,
                )
            )
            continue
        try:
            frames = np.load(frames_path, mmap_mode=None)
            timestamps = np.load(timestamps_path, mmap_mode=None)
        except (OSError, ValueError) as exc:
            shared_errors.append(
                _error(
                    "media_read_error",
                    f"无法读取帧序列或时间戳: {exc}",
                    camera_id,
                )
            )
            continue
        if frames.ndim != 4 or frames.shape[-1] != 3:
            shared_errors.append(
                _error(
                    "frame_shape_invalid",
                    "帧序列必须为 (N,H,W,3) 的 RGB 数组",
                    camera_id,
                    "frames",
                    shape=list(frames.shape),
                )
            )
            continue
        if not np.issubdtype(frames.dtype, np.integer):
            shared_errors.append(
                _error(
                    "frame_dtype_not_integer",
                    "帧像素必须为整数类型",
                    camera_id,
                    "frames",
                    dtype=str(frames.dtype),
                )
            )
            continue
        if frames.min() < 0 or frames.max() > 255:
            shared_errors.append(
                _error(
                    "frame_value_out_of_range",
                    "整数像素值必须位于 0..255",
                    camera_id,
                    "frames",
                )
            )
            continue
        validated_times, time_errors, time_warnings = _validate_timestamp_series(
            camera_id,
            fps,
            start_s,
            timestamps,
            int(frames.shape[0]),
            _rel(timestamps_path.relative_to(root)),
        )
        errors.extend(time_errors)
        warnings.extend(time_warnings)
        if time_errors:
            shared_errors.extend(errors)
            shared_warnings.extend(warnings)
            continue
        try:
            audio_samples, actual_rate, channels = read_wav(audio_path)
        except (OSError, ValueError, wave.Error) as exc:
            shared_errors.append(
                _error(
                    "audio_read_error",
                    f"无法读取机位音频: {exc}",
                    camera_id,
                    "audio",
                    _rel(audio_path.relative_to(root)),
                )
            )
            continue
        if actual_rate != sample_rate:
            errors.append(
                _error(
                    "audio_sample_rate_mismatch",
                    "声明音频采样率与 WAV 文件不一致",
                    camera_id,
                    "audio_sample_rate",
                    declared=sample_rate,
                    actual=actual_rate,
                )
            )
            shared_errors.extend(errors)
            shared_warnings.extend(warnings)
            continue
        declared_channels = config.get("audio_channels")
        if declared_channels is not None and int(declared_channels) != channels:
            warnings.append(
                _error(
                    "audio_channel_mismatch",
                    "声明声道数与 WAV 文件不一致，已下混为单声道",
                    camera_id,
                    "audio_channels",
                    declared=int(declared_channels),
                    actual=channels,
                )
            )
        if audio_samples.size == 0:
            shared_errors.append(
                _error("audio_empty", "机位音频没有采样点", camera_id)
            )
            continue

        frame_times = validated_times
        source_indices = np.rint((frame_times - start_s) * fps).astype(np.int64)
        frame_mean = frames.reshape(frames.shape[0], -1, 3).mean(axis=1, dtype=np.float64)
        cameras.append(
            CameraRecord(
                camera_id=camera_id,
                config=config,
                frame_times_local=frame_times,
                frames=frames,
                first_source_indices=source_indices,
                audio=AudioTrack(
                    samples=audio_samples,
                    sample_rate=actual_rate,
                    start_timestamp_s=start_s,
                    path=_rel(audio_path.relative_to(root)),
                ),
                frame_mean_rgb=frame_mean,
                errors=errors,
                warnings=warnings,
            )
        )
        shared_errors.extend(errors)
        shared_warnings.extend(warnings)

    reference_config = manifest.get("reference_recorder")
    if not isinstance(reference_config, dict):
        raise ProjectLoadError("project.json 缺少 reference_recorder 配置")
    reference_required = ("pcm_file", "sample_rate")
    missing_reference = [key for key in reference_required if key not in reference_config]
    if missing_reference:
        raise ProjectLoadError(
            f"reference_recorder 缺少字段: {', '.join(missing_reference)}"
        )
    reference_path = root / str(reference_config["pcm_file"])
    if not reference_path.exists():
        raise ProjectLoadError(f"找不到随行记录仪音频: {reference_path}")
    try:
        reference_samples, reference_rate, reference_channels = read_wav(reference_path)
    except (OSError, ValueError, wave.Error) as exc:
        raise ProjectLoadError(f"无法读取随行记录仪音频: {exc}") from exc
    declared_reference_rate = int(reference_config["sample_rate"])
    if reference_rate != declared_reference_rate:
        raise ProjectLoadError(
            "随行记录仪声明采样率与 WAV 不一致: "
            f"{declared_reference_rate} != {reference_rate}"
        )
    declared_reference_channels = reference_config.get("channels")
    if declared_reference_channels is not None and int(declared_reference_channels) != reference_channels:
        shared_warnings.append(
            _error(
                "reference_channel_mismatch",
                "随行记录仪声明声道数与 WAV 不一致，已下混为单声道",
                "body_recorder",
                "channels",
                declared=int(declared_reference_channels),
                actual=reference_channels,
            )
        )
    reference_audio = AudioTrack(
        samples=reference_samples,
        sample_rate=reference_rate,
        start_timestamp_s=float(reference_config.get("start_timestamp_s", 0.0)),
        path=_rel(reference_path.relative_to(root)),
    )

    script = manifest.get("script")
    if not isinstance(script, dict) or not isinstance(script.get("phases"), list):
        shared_errors.append(
            _error("script_missing", "演练脚本缺少 phases 数组")
        )
        script_phases: list[dict[str, Any]] = []
    else:
        script_phases = []
        required_phase = ("id", "expected_start_s", "expected_end_s")
        for position, phase in enumerate(script["phases"]):
            if not isinstance(phase, dict):
                shared_errors.append(
                    _error(
                        "script_phase_invalid",
                        "脚本阶段不是对象",
                        position=position,
                    )
                )
                continue
            missing = [key for key in required_phase if key not in phase]
            if missing:
                shared_errors.append(
                    _error(
                        "script_phase_missing_fields",
                        "脚本阶段缺少字段",
                        phase_id=str(phase.get("id", position)),
                        missing_fields=missing,
                    )
                )
                continue
            try:
                start = float(phase["expected_start_s"])
                end = float(phase["expected_end_s"])
            except (TypeError, ValueError):
                shared_errors.append(
                    _error(
                        "script_phase_invalid_time",
                        "脚本阶段时间不是有效数值",
                        phase_id=str(phase["id"]),
                    )
                )
                continue
            if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
                shared_errors.append(
                    _error(
                        "script_phase_bad_interval",
                        "脚本阶段起止时间无效或倒置",
                        phase_id=str(phase["id"]),
                    )
                )
                continue
            script_phases.append(
                {
                    **phase,
                    "id": str(phase["id"]),
                    "expected_start_s": start,
                    "expected_end_s": end,
                }
            )

    installations: dict[str, dict[str, Any]] = {}
    for item in manifest.get("installed_cameras", []):
        if isinstance(item, dict) and item.get("camera_id"):
            installations[str(item["camera_id"])] = item
    if not installations:
        shared_warnings.append(
            _error(
                "installation_list_missing",
                "机位安装清单为空，覆盖选择将使用默认角色权重",
            )
        )

    if not cameras:
        raise ProjectLoadError("没有通过校验的机位，无法继续分析")
    return Project(
        root=root,
        manifest=manifest,
        cameras=cameras,
        reference_audio=reference_audio,
        script_phases=script_phases,
        installations=installations,
        errors=shared_errors,
        warnings=shared_warnings,
    )

