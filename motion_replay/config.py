"""运行配置、默认阈值与规范化哈希工具。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any


@dataclass
class PipelineConfig:
    """一次生成/分析运行的全部可调参数（同时写入参数快照）。"""

    record_id: str = "JUMP-SAMPLE-001"
    seed: int = 20261208
    gen_steps: int = 120
    fps: int = 30
    latent_dim: int = 8
    latent_decay: float = 0.72
    latent_gain: float = 0.4
    follow_rate: float = 0.65
    max_step_deg: float = 16.0
    latent_projection_scale_deg: float = 1.1
    root_drift_m: float = 0.012

    # 要求 1：遮挡/噪声清单
    noise_accel_thr_m: float = 0.05
    noise_seg_len_dev_thr: float = 0.06

    # 要求 4：限位与足底接触
    contact_height_m: float = 0.10
    slip_speed_m_per_frame: float = 0.045
    slip_window_frames: int = 6
    slip_window_disp_m: float = 0.12
    slip_min_run: int = 2

    # 要求 5：偏差统计与超阈区间
    dev_threshold_m: float = 0.07
    dev_window: int = 3
    dev_min_run: int = 2

    # 持久化
    db_path: str = "motion_replay.db"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PipelineConfig":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    def with_overrides(self, overrides: dict[str, Any]) -> "PipelineConfig":
        return replace(self, **{k: v for k, v in overrides.items() if v is not None})

    def threshold_config(self) -> dict[str, Any]:
        """写入快照的阈值与统计窗口配置。"""
        keys = [
            "noise_accel_thr_m",
            "noise_seg_len_dev_thr",
            "contact_height_m",
            "slip_speed_m_per_frame",
            "slip_window_frames",
            "slip_window_disp_m",
            "slip_min_run",
            "dev_threshold_m",
            "dev_window",
            "dev_min_run",
        ]
        return {k: getattr(self, k) for k in keys}


def canonical_json(obj: Any) -> str:
    """确定性规范化 JSON（键排序、无多余空白），用于哈希与逐字段核对。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_hash(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def short_hash(value: str, length: int = 8) -> str:
    return value[:length]
