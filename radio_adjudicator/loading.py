"""读取频谱批次目录：频率轴、采样时刻轴、强度二维数组、指向与时刻表。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .paths import load_json


@dataclass
class BatchData:
    batch_dir: Path
    batch_id: str
    freq_mhz: np.ndarray
    time_s: np.ndarray
    intensity: np.ndarray
    pointing_ra_deg: np.ndarray | None = None
    pointing_dec_deg: np.ndarray | None = None
    schedule: list[dict[str, Any]] | None = None
    meta: dict[str, Any] | None = None

    @property
    def n_frames(self) -> int:
        return int(self.intensity.shape[0])

    @property
    def n_freq(self) -> int:
        return int(self.intensity.shape[1])

    @property
    def dt_s(self) -> float:
        if self.time_s.size > 1:
            return float(np.median(np.diff(self.time_s)))
        return float((self.meta or {}).get("dt_s", 1.0))

    @property
    def df_mhz(self) -> float:
        if self.freq_mhz.size > 1:
            return float(np.median(np.diff(self.freq_mhz)))
        return 1.0


def load_batch(batch_dir: str | Path) -> BatchData:
    batch_dir = Path(batch_dir)
    spec_path = batch_dir / "spectrum.npz"
    if not spec_path.exists():
        raise FileNotFoundError(f"未找到强度数组 {spec_path}，请先运行 generate")

    with np.load(spec_path) as npz:
        freq_mhz = np.asarray(npz["freq_mhz"], dtype=float)
        time_s = np.asarray(npz["time_s"], dtype=float)
        intensity = np.asarray(npz["intensity"], dtype=float)

    if intensity.ndim != 2:
        raise ValueError(f"强度数组必须是二维 (时间帧, 频率通道)，实际形状 {intensity.shape}")
    if freq_mhz.size != intensity.shape[1]:
        raise ValueError("频率通道轴长度与强度数组第二维不一致")
    if time_s.size != intensity.shape[0]:
        raise ValueError("采样时刻轴长度与强度数组第一维不一致")

    meta = load_json(batch_dir / "batch_meta.json") if (batch_dir / "batch_meta.json").exists() else {}
    batch_id = meta.get("batch_id", batch_dir.name)

    pointing_ra = pointing_dec = None
    pointing_path = batch_dir / "pointing.json"
    if pointing_path.exists():
        pointing = load_json(pointing_path)
        pointing_ra = np.asarray(pointing["ra_deg"], dtype=float)
        pointing_dec = np.asarray(pointing["dec_deg"], dtype=float)
        if pointing_ra.size != intensity.shape[0]:
            raise ValueError("指向序列长度与时间帧数不一致")

    schedule = None
    schedule_path = batch_dir / "schedule.json"
    if schedule_path.exists():
        schedule = load_json(schedule_path).get("blocks", [])

    return BatchData(
        batch_dir=batch_dir,
        batch_id=batch_id,
        freq_mhz=freq_mhz,
        time_s=time_s,
        intensity=intensity,
        pointing_ra_deg=pointing_ra,
        pointing_dec_deg=pointing_dec,
        schedule=schedule,
        meta=meta,
    )


def load_truth(batch_dir: str | Path) -> dict[str, Any]:
    truth_path = Path(batch_dir) / "truth.json"
    if not truth_path.exists():
        raise FileNotFoundError(f"未找到真值标注 {truth_path}")
    return load_json(truth_path)
