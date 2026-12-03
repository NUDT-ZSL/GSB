"""Pydantic request models for the workbench HTTP API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .config import DEFAULT_SEED

ScenarioName = Literal["demo", "short", "long", "turn_stress"]


class GapIntervalIn(BaseModel):
    start: int = Field(ge=0, description="缺帧起始帧号（含）")
    end: int = Field(ge=0, description="缺帧结束帧号（含）")


class GenerateRequest(BaseModel):
    seed: int = Field(default=DEFAULT_SEED, ge=0, description="固定随机种子")
    scenario: ScenarioName = "demo"
    n_frames: int | None = Field(default=None, ge=2, le=500)
    height: int = Field(default=128, ge=32, le=1024)
    width: int = Field(default=160, ge=32, le=1024)
    fps: float = Field(default=10.0, gt=0, le=240)
    diff_threshold: float = Field(default=8.0, gt=0, description="写入掩码使用的相邻帧差阈值")
    gaps: list[GapIntervalIn] | None = Field(
        default=None,
        description="自定义缺帧区间；提供后覆盖场景预设区间",
    )


class ParamsIn(BaseModel):
    seed: int | None = Field(default=None, ge=0)
    fps: float | None = Field(default=None, gt=0, le=240)
    ref_before: int | None = Field(default=None, ge=1, le=20)
    ref_after: int | None = Field(default=None, ge=1, le=20)
    short_gap_max: int | None = Field(default=None, ge=1, le=100)
    short_step: float | None = Field(default=None, gt=0, le=50)
    long_step: float | None = Field(default=2.0, gt=0, le=50)
    angle_tol_deg: float | None = Field(default=20.0, gt=0, lt=90)
    texture_diff_threshold: float | None = Field(default=0.30, gt=0, le=2)
    w_appearance: float | None = Field(default=0.6, ge=0, le=1)
    w_motion: float | None = Field(default=0.4, ge=0, le=1)
    flow_levels: int | None = Field(default=3, ge=1, le=6)
    flow_window: int | None = Field(default=11, ge=3, le=51)
    fg_color_dist: float | None = Field(default=38.0, gt=0, le=255)
    sharp_low_ratio: float | None = Field(default=0.08, gt=0, le=1)
    frame_diff_threshold: float | None = Field(default=8.0, gt=0, le=255)


class InspectionRequest(BaseModel):
    dataset_id: str = Field(description="由 /api/v1/datasets/generate 返回的数据集 ID")
    params: ParamsIn | None = None


class MaskValidateRequest(BaseModel):
    n_frames: int = Field(ge=1, le=10000)
    intervals: list[list[int]] = Field(description="[[start, end], ...] 闭区间")


class AtTimeQuery(BaseModel):
    time_sec: float | None = None
    frame: int | None = None
    dataset_id: str | None = None
