from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class SegmentInput(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    segment_id: str = Field(
        validation_alias=AliasChoices("segment_id", "id"),
        description="片段唯一标识",
    )
    channel: str | None = Field(
        default=None,
        validation_alias=AliasChoices("channel", "channel_id"),
        description="信道标识，例如 landline、mobile、interview_video",
    )
    channels: int | None = Field(
        default=None,
        validation_alias=AliasChoices("channels", "channel_count"),
        description="声道数",
    )
    sample_rate: int | None = Field(
        default=None,
        validation_alias=AliasChoices("sample_rate", "sample_rate_hz"),
        description="采样率（Hz）",
    )
    start_time: float = Field(default=0.0, description="片段内起始秒")
    end_time: float | None = Field(default=None, description="片段内结束秒")
    samples: Any = Field(default=None, description="内联 NumPy/JSON 数值数组")
    audio: Any = Field(default=None, description="音频对象、数组或 WAV 路径")
    wav_path: str | None = None
    path: str | None = None
    wav_base64: str | None = None

    def audio_source(self) -> tuple[Any, str | None, str | None]:
        samples = self.samples
        wav_path = self.wav_path or self.path
        wav_base64 = self.wav_base64
        audio = self.audio
        if isinstance(audio, dict):
            samples = audio.get("samples", samples)
            wav_path = audio.get("wav_path") or audio.get("path") or wav_path
            wav_base64 = audio.get("wav_base64") or audio.get("base64") or wav_base64
        elif isinstance(audio, str):
            wav_path = audio
        elif audio is not None:
            samples = audio
        return samples, wav_path, wav_base64


class RegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker_id: str = Field(min_length=1)
    segments: list[SegmentInput] = Field(min_length=1)


class CalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    impostor_scores: list[float] | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "impostor_scores", "non_target_scores", "negative_scores"
        ),
        description="校准集上的非目标（异人）z 归一化分数",
    )
    target_scores: list[float] | None = Field(
        default=None,
        description="校准集上的目标（同人）z 归一化分数，仅用于置信度尺度",
    )
    target_far: float | None = None


class VerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker_id: str = Field(min_length=1)
    recording_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("recording_id", "record_id"),
        min_length=1,
    )
    task_id: str | None = Field(
        default=None,
        description="追加到已有比对任务时可直接提供 task_id",
    )
    segments: list[SegmentInput] = Field(min_length=1)
    target_far: float | None = None
    calibration: CalibrationInput | None = None
    calibration_scores: list[float] | None = Field(
        default=None,
        description="顶层非目标分数快捷字段",
    )
    impostor_scores: list[float] | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "impostor_scores", "non_target_scores", "negative_scores"
        ),
        description="顶层非目标分数快捷字段",
    )
    target_scores: list[float] | None = Field(
        default=None,
        description="顶层目标分数快捷字段",
    )


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
