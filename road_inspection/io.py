from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from .types import FrameRecord, SampleData
from .utils import station_text


def _read_trajectory(
    path: Path,
) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    result: dict[str, list[list[float | int]]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {
            "frame_id",
            "local_col",
            "station_m",
            "lateral_m",
            "heading_deg",
            "speed_mps",
        }
        if not required.issubset(reader.fieldnames or set()):
            raise ValueError(f"轨迹表字段不完整: {reader.fieldnames}")
        for row in reader:
            frame_id = row["frame_id"]
            result.setdefault(frame_id, []).append(
                [
                    int(row["local_col"]),
                    float(row["station_m"]),
                    float(row["lateral_m"]),
                    float(row["heading_deg"]),
                    float(row["speed_mps"]),
                ]
            )
    packed = {}
    for frame_id, values in result.items():
        array = np.asarray(values, dtype=np.float64)
        order = np.argsort(array[:, 0])
        array = array[order]
        packed[frame_id] = (
            array[:, 0].astype(np.int32),
            array[:, 1],
            array[:, 2],
            array[:, 3],
            array[:, 4],
        )
    return packed


def _read_smoothness(path: Path) -> dict[str, tuple[float, int]]:
    result: dict[str, tuple[float, int]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"frame_id", "iri_m_per_km", "exceedance"}
        if not required.issubset(reader.fieldnames or set()):
            raise ValueError(f"平整度表字段不完整: {reader.fieldnames}")
        for row in reader:
            result[row["frame_id"]] = (
                float(row["iri_m_per_km"]),
                int(row["exceedance"]),
            )
    return result


def _interpolate(
    sample_columns: np.ndarray, sample_values: np.ndarray, width: int
) -> np.ndarray:
    target = np.arange(width, dtype=np.float64)
    return np.interp(target, sample_columns, sample_values)


def load_sample(sample_dir: Path) -> SampleData:
    sample_dir = Path(sample_dir)
    manifest_path = sample_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"找不到样本清单: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest["files"]
    band_data = np.load(sample_dir / files["road_sample"])
    masks_data = np.load(sample_dir / files["masks"])
    trajectory = _read_trajectory(sample_dir / files["trajectory"])
    smoothness = _read_smoothness(sample_dir / files["smoothness"])
    masks = masks_data["masks"].astype(bool)
    if masks.ndim != 3:
        raise ValueError("逐帧掩码必须是 [帧, 高, 宽] 三维数组")
    if masks.shape[0] != len(manifest["frames"]):
        raise ValueError("掩码帧数与清单不一致")

    frames: list[FrameRecord] = []
    for index, info in enumerate(manifest["frames"]):
        frame_id = str(info["frame_id"])
        offset = int(info["offset_px"])
        width = int(manifest["frame"]["width"])
        image = band_data["occluded"][:, offset : offset + width]
        gt_orientation = band_data["gt_orientation"][:, offset : offset + width]
        gt_confidence = band_data["gt_confidence"][:, offset : offset + width]
        gt_channel = band_data["gt_channel"][:, offset : offset + width]
        valid_mask = masks[index]
        if image.shape != valid_mask.shape:
            raise ValueError(f"{frame_id} 图像与掩码尺寸不一致")
        if frame_id not in trajectory:
            raise ValueError(f"轨迹缺少帧 {frame_id}")
        if frame_id not in smoothness:
            raise ValueError(f"平整度缺少帧 {frame_id}")
        sample_cols, station_values, lateral_values, _, _ = trajectory[frame_id]
        station_map = _interpolate(sample_cols, station_values, width)
        lateral_map = _interpolate(sample_cols, lateral_values, width)
        iri, _ = smoothness[frame_id]
        frames.append(
            FrameRecord(
                frame_id=frame_id,
                index=index,
                image=image.copy(),
                valid_mask=valid_mask.copy(),
                station_map=station_map.astype(np.float32),
                lateral_map=lateral_map.astype(np.float32),
                iri_m_per_km=float(iri),
                offset_px=offset,
                gt_orientation=gt_orientation.copy(),
                gt_confidence=gt_confidence.copy(),
                gt_channel=gt_channel.copy(),
            )
        )

    return SampleData(
        root=sample_dir,
        manifest=manifest,
        band=band_data["road"].copy(),
        occlusion_mask=band_data["occlusion_mask"].astype(bool),
        gt_orientation=band_data["gt_orientation"].copy(),
        gt_confidence=band_data["gt_confidence"].copy(),
        gt_patch=band_data["gt_patch"].astype(bool),
        gt_crack=band_data["gt_crack"].astype(bool),
        masks=masks,
        trajectory=trajectory,
        smoothness=smoothness,
        frames=frames,
    )


def frame_unified_index(sample: SampleData) -> list[dict[str, object]]:
    records = []
    for frame in sample.frames:
        records.append(
            {
                "frame_id": frame.frame_id,
                "frame_index": frame.index,
                "image_shape": [frame.height, frame.width],
                "band_offset_px": frame.offset_px,
                "station_start_m": float(frame.station_start),
                "station_end_m": float(frame.station_end),
                "station_start_text": station_text(frame.station_start),
                "station_end_text": station_text(frame.station_end),
                "lateral_mean_m": float(np.mean(frame.lateral_map)),
                "lateral_span_m": [
                    float(np.min(frame.lateral_map)),
                    float(np.max(frame.lateral_map)),
                ],
                "iri_m_per_km": float(frame.iri_m_per_km),
                "missing_pixels": int(np.count_nonzero(frame.missing_mask)),
                "valid_pixels": int(np.count_nonzero(frame.valid_mask)),
            }
        )
    return records
