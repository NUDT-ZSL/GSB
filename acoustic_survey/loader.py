from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import wave

import numpy as np

from .utils import read_csv, safe_float, sha256_file


@dataclass
class LoadIssue:
    code: str
    field_path: str
    message: str
    station_id: str | None = None
    severity: str = "error"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "field_path": self.field_path,
            "station_id": self.station_id,
            "message": self.message,
        }


@dataclass
class StationInfo:
    station_id: str
    x_m: float
    y_m: float
    height_m: float | None = None
    role: str = ""
    notes: str = ""


@dataclass
class RecordingInfo:
    station_id: str
    audio_path: Path
    relative_audio_path: str
    sample_rate: int
    channels: int
    sample_width: int
    frames: int
    duration_s: float
    manifest_sample_rate: int | None
    manifest_channels: int | None
    sha256: str

    def as_inventory(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "audio_path": self.relative_audio_path,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "sample_width": self.sample_width,
            "frames": self.frames,
            "duration_s": round(self.duration_s, 6),
            "sha256": self.sha256,
        }


@dataclass
class SurveyData:
    data_dir: Path
    config: dict[str, Any]
    stations: dict[str, StationInfo] = field(default_factory=dict)
    recordings: dict[str, RecordingInfo] = field(default_factory=dict)
    levels: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)
    issues: list[LoadIssue] = field(default_factory=list)
    file_paths: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def issue_dicts(self) -> list[dict[str, Any]]:
        return [issue.as_dict() for issue in self.issues]


def _read_wav_header(path: Path) -> tuple[int, int, int, int]:
    with wave.open(str(path), "rb") as reader:
        return (
            int(reader.getframerate()),
            int(reader.getnchannels()),
            int(reader.getsampwidth()),
            int(reader.getnframes()),
        )


def load_survey(data_dir: str | Path, config: dict[str, Any]) -> SurveyData:
    root = Path(data_dir).resolve()
    survey = SurveyData(data_dir=root, config=config)
    expected_sr = int(config.get("sample_rate", 0))

    recordings_path = root / "recordings.csv"
    stations_path = root / "stations.csv"
    levels_path = root / "sound_levels.csv"
    survey.file_paths = {
        "recordings_csv": str(recordings_path.relative_to(root)) if recordings_path.exists() else "recordings.csv",
        "stations_csv": str(stations_path.relative_to(root)) if stations_path.exists() else "stations.csv",
        "sound_levels_csv": str(levels_path.relative_to(root)) if levels_path.exists() else "sound_levels.csv",
    }

    recording_rows: list[dict[str, str]] = []
    if not recordings_path.is_file():
        survey.issues.append(LoadIssue("MISSING_FILE", "recordings.csv", "缺少录音清单文件"))
    else:
        try:
            recording_rows = read_csv(recordings_path)
        except Exception as exc:  # noqa: BLE001 - loader must report parse errors
            survey.issues.append(LoadIssue("CSV_PARSE_ERROR", "recordings.csv", f"无法解析 CSV: {exc}"))

    station_rows: list[dict[str, str]] = []
    if not stations_path.is_file():
        survey.issues.append(LoadIssue("MISSING_FILE", "stations.csv", "缺少测点坐标表"))
    else:
        try:
            station_rows = read_csv(stations_path)
        except Exception as exc:  # noqa: BLE001
            survey.issues.append(LoadIssue("CSV_PARSE_ERROR", "stations.csv", f"无法解析 CSV: {exc}"))

    level_rows: list[dict[str, str]] = []
    if not levels_path.is_file():
        survey.issues.append(LoadIssue("MISSING_FILE", "sound_levels.csv", "缺少声级时序记录"))
    else:
        try:
            level_rows = read_csv(levels_path)
        except Exception as exc:  # noqa: BLE001
            survey.issues.append(LoadIssue("CSV_PARSE_ERROR", "sound_levels.csv", f"无法解析 CSV: {exc}"))

    required_recording_cols = {"station_id", "audio_path", "sample_rate", "channels"}
    if recording_rows:
        missing_cols = required_recording_cols - set(recording_rows[0].keys())
        if missing_cols:
            survey.issues.append(
                LoadIssue(
                    "MISSING_COLUMN",
                    "recordings.csv#columns",
                    f"录音清单缺少字段: {sorted(missing_cols)}",
                )
            )

    seen_recording_ids: set[str] = set()
    expected_channels: int | None = None
    for row_index, row in enumerate(recording_rows, start=2):
        station_id = (row.get("station_id") or "").strip()
        row_path = f"recordings.csv#rows/{row_index}"
        if not station_id:
            survey.issues.append(LoadIssue("EMPTY_STATION_ID", f"{row_path}/station_id", "测点编号为空"))
            continue
        if station_id in seen_recording_ids:
            survey.issues.append(
                LoadIssue("DUPLICATE_STATION_ID", f"{row_path}/station_id", f"录音清单中测点编号重复: {station_id}", station_id)
            )
        seen_recording_ids.add(station_id)

        audio_rel = (row.get("audio_path") or "").strip()
        if not audio_rel:
            survey.issues.append(LoadIssue("EMPTY_AUDIO_PATH", f"{row_path}/audio_path", "音频路径为空", station_id))
            continue
        audio_path = (root / audio_rel).resolve()
        try:
            audio_path.relative_to(root.resolve())
        except ValueError:
            survey.issues.append(
                LoadIssue("PATH_ESCAPE", f"{row_path}/audio_path", "音频路径越出数据目录", station_id)
            )
        if not audio_path.is_file():
            survey.issues.append(
                LoadIssue("AUDIO_NOT_FOUND", f"{row_path}/audio_path", f"音频文件不存在: {audio_rel}", station_id)
            )
            continue

        manifest_sr = safe_float(row.get("sample_rate"))
        manifest_channels = safe_float(row.get("channels"))
        if manifest_sr is None or int(manifest_sr) <= 0:
            survey.issues.append(
                LoadIssue("INVALID_SAMPLE_RATE", f"{row_path}/sample_rate", "清单采样率不是正整数", station_id)
            )
            manifest_sr = None
        if manifest_channels is None or int(manifest_channels) <= 0:
            survey.issues.append(
                LoadIssue("INVALID_CHANNELS", f"{row_path}/channels", "清单通道数不是正整数", station_id)
            )
            manifest_channels = None

        try:
            actual_sr, actual_channels, sample_width, frames = _read_wav_header(audio_path)
        except Exception as exc:  # noqa: BLE001
            survey.issues.append(
                LoadIssue("WAV_READ_ERROR", f"{audio_rel}#wav_header", f"无法读取 WAV 头: {exc}", station_id)
            )
            continue

        audio_field = f"{audio_rel}#sample_rate"
        if manifest_sr is not None and int(manifest_sr) != actual_sr:
            survey.issues.append(
                LoadIssue(
                    "SAMPLE_RATE_MISMATCH",
                    f"{row_path}/sample_rate;{audio_field}",
                    f"清单采样率 {int(manifest_sr)} 与音频实际 {actual_sr} 不一致",
                    station_id,
                )
            )
        if expected_sr and actual_sr != expected_sr:
            survey.issues.append(
                LoadIssue(
                    "CONFIG_SAMPLE_RATE_MISMATCH",
                    f"config/survey_config.json#sample_rate;{audio_field}",
                    f"音频采样率 {actual_sr} 与配置 {expected_sr} 不一致",
                    station_id,
                )
            )
        channel_field = f"{audio_rel}#channels"
        if manifest_channels is not None and int(manifest_channels) != actual_channels:
            survey.issues.append(
                LoadIssue(
                    "CHANNELS_MISMATCH",
                    f"{row_path}/channels;{channel_field}",
                    f"清单通道数 {int(manifest_channels)} 与音频实际 {actual_channels} 不一致",
                    station_id,
                )
            )
        if expected_channels is None:
            expected_channels = actual_channels
        elif actual_channels != expected_channels:
            survey.issues.append(
                LoadIssue(
                    "CHANNEL_CONFIG_INCONSISTENT",
                    f"{audio_field};{channel_field}",
                    f"测点 {station_id} 通道数 {actual_channels} 与首个录音 {expected_channels} 不一致",
                    station_id,
                )
            )

        duration_s = frames / float(actual_sr)
        manifest_duration = safe_float(row.get("duration_s"))
        if manifest_duration is not None and abs(manifest_duration - duration_s) > 0.05:
            survey.issues.append(
                LoadIssue(
                    "DURATION_MISMATCH",
                    f"{row_path}/duration_s;{audio_rel}#frames",
                    f"清单时长 {manifest_duration:.3f}s 与 WAV 时长 {duration_s:.3f}s 偏差过大",
                    station_id,
                    severity="warning",
                )
            )

        try:
            digest = sha256_file(audio_path)
        except OSError as exc:
            survey.issues.append(LoadIssue("HASH_ERROR", audio_field, f"无法计算哈希: {exc}", station_id))
            digest = ""

        survey.recordings[station_id] = RecordingInfo(
            station_id=station_id,
            audio_path=audio_path,
            relative_audio_path=audio_rel,
            sample_rate=actual_sr,
            channels=actual_channels,
            sample_width=sample_width,
            frames=frames,
            duration_s=duration_s,
            manifest_sample_rate=int(manifest_sr) if manifest_sr is not None else None,
            manifest_channels=int(manifest_channels) if manifest_channels is not None else None,
            sha256=digest,
        )

    required_station_cols = {"station_id", "x_m", "y_m"}
    if station_rows:
        missing_cols = required_station_cols - set(station_rows[0].keys())
        if missing_cols:
            survey.issues.append(
                LoadIssue("MISSING_COLUMN", "stations.csv#columns", f"坐标表缺少字段: {sorted(missing_cols)}")
            )

    seen_station_ids: set[str] = set()
    for row_index, row in enumerate(station_rows, start=2):
        station_id = (row.get("station_id") or "").strip()
        row_path = f"stations.csv#rows/{row_index}"
        if not station_id:
            survey.issues.append(LoadIssue("EMPTY_STATION_ID", f"{row_path}/station_id", "坐标表测点编号为空"))
            continue
        if station_id in seen_station_ids:
            survey.issues.append(
                LoadIssue("DUPLICATE_STATION_ID", f"{row_path}/station_id", f"坐标表测点编号重复: {station_id}", station_id)
            )
        seen_station_ids.add(station_id)
        x_m = safe_float(row.get("x_m"))
        y_m = safe_float(row.get("y_m"))
        if x_m is None:
            survey.issues.append(LoadIssue("INVALID_COORDINATE", f"{row_path}/x_m", "x_m 不是有限数值", station_id))
            x_m = 0.0
        if y_m is None:
            survey.issues.append(LoadIssue("INVALID_COORDINATE", f"{row_path}/y_m", "y_m 不是有限数值", station_id))
            y_m = 0.0
        survey.stations[station_id] = StationInfo(
            station_id=station_id,
            x_m=x_m,
            y_m=y_m,
            height_m=safe_float(row.get("height_m")),
            role=(row.get("role") or "").strip(),
            notes=(row.get("notes") or "").strip(),
        )

    for station_id in sorted(seen_recording_ids - seen_station_ids):
        survey.issues.append(
            LoadIssue(
                "STATION_NOT_IN_COORDINATES",
                f"recordings.csv#station_id;stations.csv#station_id",
                f"录音清单测点 {station_id} 在坐标表中不存在",
                station_id,
            )
        )
    for station_id in sorted(seen_station_ids - seen_recording_ids):
        survey.issues.append(
            LoadIssue(
                "RECORDING_NOT_IN_MANIFEST",
                f"stations.csv#station_id;recordings.csv#station_id",
                f"坐标表测点 {station_id} 在录音清单中不存在",
                station_id,
            )
        )

    level_columns_present = bool(level_rows) and {"station_id", "time_s", "laeq_db"} <= set(level_rows[0].keys())
    if level_rows and not level_columns_present:
        survey.issues.append(
            LoadIssue(
                "MISSING_COLUMN",
                "sound_levels.csv#columns",
                "声级时序缺少 station_id/time_s/laeq_db 字段",
            )
        )
    if level_columns_present:
        level_rows_by_station: dict[str, list[tuple[float, float, int]]] = {}
        for row_index, row in enumerate(level_rows, start=2):
            station_id = (row.get("station_id") or "").strip()
            time_s = safe_float(row.get("time_s"))
            level_db = safe_float(row.get("laeq_db"))
            row_path = f"sound_levels.csv#rows/{row_index}"
            if not station_id:
                survey.issues.append(LoadIssue("EMPTY_STATION_ID", f"{row_path}/station_id", "声级记录测点编号为空"))
                continue
            if station_id not in survey.stations:
                survey.issues.append(
                    LoadIssue(
                        "LEVEL_STATION_UNKNOWN",
                        f"{row_path}/station_id",
                        f"声级记录测点 {station_id} 不在坐标表中",
                        station_id,
                    )
                )
            if time_s is None or time_s < 0:
                survey.issues.append(LoadIssue("INVALID_TIME", f"{row_path}/time_s", "时间不是非负数值", station_id))
                continue
            if level_db is None:
                survey.issues.append(LoadIssue("INVALID_LEVEL", f"{row_path}/laeq_db", "声级不是有限数值", station_id))
                continue
            level_rows_by_station.setdefault(station_id, []).append((time_s, level_db, row_index))

        for station_id, records in level_rows_by_station.items():
            records.sort(key=lambda item: item[0])
            times = np.asarray([item[0] for item in records], dtype=float)
            levels = np.asarray([item[1] for item in records], dtype=float)
            if np.any(np.diff(times) <= 0):
                bad = records[int(np.argmax(np.diff(times) <= 0)) + 1][2]
                survey.issues.append(
                    LoadIssue(
                        "LEVEL_TIME_NOT_MONOTONIC",
                        f"sound_levels.csv#rows/{bad}/time_s",
                        f"测点 {station_id} 声级时间未严格递增",
                        station_id,
                        severity="warning",
                    )
                )
            survey.levels[station_id] = {"time_s": times, "laeq_db": levels}

    return survey


def recording_inventory_rows(survey: SurveyData) -> list[dict[str, Any]]:
    return [survey.recordings[station_id].as_inventory() for station_id in sorted(survey.recordings)]


def station_rows(survey: SurveyData) -> list[dict[str, Any]]:
    return [
        {
            "station_id": station.station_id,
            "x_m": station.x_m,
            "y_m": station.y_m,
            "height_m": station.height_m,
            "role": station.role,
            "notes": station.notes,
            "audio_path": survey.recordings[station.station_id].relative_audio_path
            if station.station_id in survey.recordings
            else None,
        }
        for station_id, station in sorted(survey.stations.items())
    ]
