"""Frame manifest loading, anomaly detection and nearest-frame time grid alignment."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import LoaderConfig


def _parse_datetime(value: str | int | float) -> tuple[float, datetime]:
    if isinstance(value, (int, float)):
        timestamp = float(value)
        return timestamp, datetime.fromtimestamp(timestamp, tz=timezone.utc)
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return float(text), datetime.fromtimestamp(float(text), tz=timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp(), parsed


def _iso_from_anchor(anchor: datetime, seconds: float) -> str:
    return (anchor + timedelta(seconds=seconds)).isoformat()


@dataclass
class SourceFrame:
    batch_id: str
    frame_index: int
    timestamp_s: float
    timestamp_iso: str
    path: str
    record_index: int
    timestamp_datetime: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class GridFrame:
    batch_id: str
    grid_index: int
    relative_s: float
    timestamp: str
    source_frame_index: int | None
    source_timestamp: str | None
    source_path: str | None
    source_record_index: int | None
    alignment: str
    fill_distance_s: float
    is_filled: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "grid_index": self.grid_index,
            "relative_s": round(self.relative_s, 6),
            "timestamp": self.timestamp,
            "source_frame_index": self.source_frame_index,
            "source_timestamp": self.source_timestamp,
            "source_path": self.source_path,
            "source_record_index": self.source_record_index,
            "alignment": self.alignment,
            "fill_distance_s": round(self.fill_distance_s, 6),
            "is_filled": self.is_filled,
        }


@dataclass
class BatchSequence:
    batch_id: str
    frames: list[GridFrame]
    warnings: list[dict[str, Any]]
    summary: dict[str, Any]
    environment: list[dict[str, Any]]
    environment_version: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "summary": self.summary,
            "warnings": self.warnings,
            "environment_version": self.environment_version,
            "environment": self.environment,
            "frames": [frame.to_dict() for frame in self.frames],
        }


@dataclass
class LoadResult:
    source_path: str
    batches: list[BatchSequence]
    warnings: list[dict[str, Any]]
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "summary": self.summary,
            "warnings": self.warnings,
            "batches": [batch.to_dict() for batch in self.batches],
        }


def _warning(
    code: str,
    message: str,
    *,
    batch_id: str,
    frame_index: int | None = None,
    record_index: int | None = None,
    timestamp: str | None = None,
    **details: Any,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "batch_id": batch_id,
        "frame_index": frame_index,
        "record_index": record_index,
        "timestamp": timestamp,
        **details,
    }


def _read_records(
    manifest: dict[str, Any],
    manifest_dir: Path,
    default_batch: str,
    batch_filter: str | None,
) -> tuple[dict[str, list[SourceFrame]], list[str]]:
    frames = manifest.get("frames")
    if not isinstance(frames, list) or not frames:
        raise ValueError("manifest 必须包含非空的 frames 数组")
    grouped: dict[str, list[SourceFrame]] = {}
    selected_batches: list[str] = []
    for record_index, record in enumerate(frames):
        if not isinstance(record, dict):
            raise ValueError(f"frames[{record_index}] 不是对象")
        batch_id = str(record.get("batch_id") or default_batch)
        if batch_filter and batch_id != batch_filter:
            continue
        if "frame_index" not in record:
            raise ValueError(f"frames[{record_index}] 缺少 frame_index")
        frame_index = int(record["frame_index"])
        path_value = record.get("path") or record.get("image_path") or record.get("file")
        if not path_value:
            raise ValueError(f"frames[{record_index}] 缺少 path")
        path = str(path_value)
        if "timestamp" in record and record["timestamp"] is not None:
            timestamp_s, timestamp_dt = _parse_datetime(record["timestamp"])
            timestamp_iso = timestamp_dt.isoformat()
        elif "timestamp_s" in record and record["timestamp_s"] is not None:
            timestamp_s, timestamp_dt = _parse_datetime(record["timestamp_s"])
            timestamp_iso = record.get("timestamp_iso") or timestamp_dt.isoformat()
        else:
            raise ValueError(f"frames[{record_index}] 缺少 timestamp 或 timestamp_s")
        source = SourceFrame(
            batch_id=batch_id,
            frame_index=frame_index,
            timestamp_s=timestamp_s,
            timestamp_iso=timestamp_iso,
            path=str(manifest_dir / path),
            record_index=record_index,
            timestamp_datetime=timestamp_dt,
            metadata={key: value for key, value in record.items() if key not in {"path"}},
        )
        grouped.setdefault(batch_id, []).append(source)
        if batch_id not in selected_batches:
            selected_batches.append(batch_id)
    if batch_filter and not grouped:
        raise ValueError(f"manifest 中不存在批次 {batch_filter!r}")
    return grouped, selected_batches


def _deduplicate(
    records: list[SourceFrame], batch_id: str, warnings: list[dict[str, Any]]
) -> list[SourceFrame]:
    by_index: dict[int, list[SourceFrame]] = {}
    for record in records:
        by_index.setdefault(record.frame_index, []).append(record)
    unique: list[SourceFrame] = []
    duplicate_count = 0
    for frame_index, candidates in sorted(by_index.items()):
        candidates.sort(key=lambda item: item.record_index)
        keep = candidates[0]
        unique.append(keep)
        for duplicate in candidates[1:]:
            duplicate_count += 1
            warnings.append(
                _warning(
                    "duplicate_frame_index",
                    f"帧序号 {frame_index} 重复；保留记录位置 {keep.record_index}，忽略位置 {duplicate.record_index}",
                    batch_id=batch_id,
                    frame_index=frame_index,
                    record_index=duplicate.record_index,
                    timestamp=duplicate.timestamp_iso,
                    kept_record_index=keep.record_index,
                    duplicate_path=duplicate.path,
                )
            )
    unique.sort(key=lambda item: item.frame_index)
    return unique


def _validate_timestamps(
    records: list[SourceFrame], batch_id: str, warnings: list[dict[str, Any]]
) -> tuple[list[SourceFrame], int]:
    valid: list[SourceFrame] = []
    regressed_count = 0
    previous: SourceFrame | None = None
    for record in records:
        if previous is not None and record.timestamp_s <= previous.timestamp_s:
            regressed_count += 1
            warnings.append(
                _warning(
                    "timestamp_regression",
                    (
                        f"帧 {record.frame_index} 时间戳 {record.timestamp_iso} 未晚于"
                        f"帧 {previous.frame_index} 的 {previous.timestamp_iso}，该帧不作为有效网格来源"
                    ),
                    batch_id=batch_id,
                    frame_index=record.frame_index,
                    record_index=record.record_index,
                    timestamp=record.timestamp_iso,
                    previous_frame_index=previous.frame_index,
                    previous_timestamp=previous.timestamp_iso,
                )
            )
            continue
        valid.append(record)
        previous = record
    return valid, regressed_count


def _detect_missing_and_irregular(
    records: list[SourceFrame],
    batch_id: str,
    config: LoaderConfig,
    warnings: list[dict[str, Any]],
) -> tuple[int, int]:
    if not records:
        return 0, 0
    missing_count = 0
    irregular_count = 0
    for previous, current in zip(records, records[1:]):
        index_gap = current.frame_index - previous.frame_index
        if index_gap > 1:
            missing_indices = list(range(previous.frame_index + 1, current.frame_index))
            missing_count += len(missing_indices)
            warnings.append(
                _warning(
                    "missing_frames",
                    (
                        f"帧序号 {missing_indices[0]}..{missing_indices[-1]} 缺失，位于"
                        f"帧 {previous.frame_index} 与帧 {current.frame_index} 之间"
                    ),
                    batch_id=batch_id,
                    frame_index=missing_indices[0],
                    record_index=current.record_index,
                    timestamp=current.timestamp_iso,
                    previous_frame_index=previous.frame_index,
                    next_frame_index=current.frame_index,
                    missing_frame_indices=missing_indices,
                )
            )
        delta_s = current.timestamp_s - previous.timestamp_s
        if index_gap == 1 and not (
            config.min_interval_s <= delta_s <= config.max_interval_s
        ):
            irregular_count += 1
            warnings.append(
                _warning(
                    "irregular_interval",
                    (
                        f"帧 {previous.frame_index}->{current.frame_index} 间隔 {delta_s:.3f}s"
                        f" 不在配置区间 [{config.min_interval_s}, {config.max_interval_s}]s"
                    ),
                    batch_id=batch_id,
                    frame_index=current.frame_index,
                    record_index=current.record_index,
                    timestamp=current.timestamp_iso,
                    previous_frame_index=previous.frame_index,
                    interval_s=round(delta_s, 6),
                )
            )
    return missing_count, irregular_count


def _nearest_on_grid(
    valid: list[SourceFrame],
    batch_id: str,
    config: LoaderConfig,
    warnings: list[dict[str, Any]],
) -> list[GridFrame]:
    if not valid:
        return []
    anchor_ts = valid[0].timestamp_s
    anchor_dt = valid[0].timestamp_datetime
    last_ts = valid[-1].timestamp_s
    if last_ts - anchor_ts < 1e-9:
        grid_times = [anchor_ts]
    else:
        count = int(round((last_ts - anchor_ts) / config.expected_interval_s)) + 1
        grid_times = [
            anchor_ts + position * config.expected_interval_s for position in range(count)
        ]
        if grid_times[-1] < last_ts - 1e-6:
            grid_times.append(grid_times[-1] + config.expected_interval_s)

    result: list[GridFrame] = []
    exact_count = 0
    filled_count = 0
    for grid_index, grid_ts in enumerate(grid_times):
        nearest = min(
            valid,
            key=lambda item: (
                abs(item.timestamp_s - grid_ts),
                item.frame_index,
                item.record_index,
            ),
        )
        distance = abs(nearest.timestamp_s - grid_ts)
        if distance > config.max_nearest_gap_s:
            warnings.append(
                _warning(
                    "no_valid_frame_for_grid_point",
                    (
                        f"网格点 {grid_index}（{_iso_from_anchor(anchor_dt, grid_ts - anchor_ts)}）"
                        f"最近有效帧距离 {distance:.3f}s 超过上限 {config.max_nearest_gap_s}s"
                    ),
                    batch_id=batch_id,
                    frame_index=None,
                    record_index=None,
                    timestamp=_iso_from_anchor(anchor_dt, grid_ts - anchor_ts),
                    grid_index=grid_index,
                )
            )
            result.append(
                GridFrame(
                    batch_id=batch_id,
                    grid_index=grid_index,
                    relative_s=grid_ts - anchor_ts,
                    timestamp=_iso_from_anchor(anchor_dt, grid_ts - anchor_ts),
                    source_frame_index=None,
                    source_timestamp=None,
                    source_path=None,
                    source_record_index=None,
                    alignment="missing",
                    fill_distance_s=distance,
                    is_filled=True,
                )
            )
            filled_count += 1
            continue
        if distance <= 1e-6:
            alignment = "exact"
            exact_count += 1
            is_filled = False
        else:
            alignment = "nearest_valid"
            filled_count += 1
            is_filled = True
            warnings.append(
                _warning(
                    "nearest_frame_alignment",
                    (
                        f"网格点 {grid_index} 使用最近有效帧 {nearest.frame_index}，"
                        f"偏移 {distance:.3f}s"
                    ),
                    batch_id=batch_id,
                    frame_index=nearest.frame_index,
                    record_index=nearest.record_index,
                    timestamp=nearest.timestamp_iso,
                    grid_index=grid_index,
                )
            )
        result.append(
            GridFrame(
                batch_id=batch_id,
                grid_index=grid_index,
                relative_s=grid_ts - anchor_ts,
                timestamp=_iso_from_anchor(anchor_dt, grid_ts - anchor_ts),
                source_frame_index=nearest.frame_index,
                source_timestamp=nearest.timestamp_iso,
                source_path=nearest.path,
                source_record_index=nearest.record_index,
                alignment=alignment,
                fill_distance_s=distance,
                is_filled=is_filled,
            )
        )
    return result


def _batch_environment(
    manifest: dict[str, Any], batch_id: str, default_batch: str
) -> tuple[list[dict[str, Any]], str | None]:
    environment = manifest.get("environment") or []
    filtered: list[dict[str, Any]] = []
    for reading in environment:
        if not isinstance(reading, dict):
            continue
        reading_batch = str(reading.get("batch_id") or default_batch)
        if reading_batch == batch_id:
            filtered.append(dict(reading))
    versions = {
        str(reading["version"])
        for reading in filtered
        if reading.get("version") is not None
    }
    manifest_version = manifest.get("environment_version")
    if manifest_version is not None:
        versions.add(str(manifest_version))
    version = sorted(versions)[0] if len(versions) == 1 else None
    return filtered, version


def _load_manifest(path: Path) -> dict[str, Any]:
    if path.is_dir():
        path = path / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest 顶层必须是 JSON 对象")
    return data


def load_frame_sequence(
    source: str | Path,
    config: LoaderConfig | None = None,
    batch_id: str | None = None,
) -> LoadResult:
    """Load a manifest and produce one nearest-valid-frame time grid per batch."""

    config = config or LoaderConfig()
    path = Path(source)
    manifest = _load_manifest(path)
    manifest_dir = path.parent.resolve() if path.is_file() else path.resolve()
    default_batch = str(manifest.get("batch_id") or "default")
    grouped, selected_batches = _read_records(
        manifest, manifest_dir, default_batch, batch_id
    )

    batches: list[BatchSequence] = []
    all_warnings: list[dict[str, Any]] = []
    total_source_records = 0
    total_valid_records = 0
    total_grid_points = 0
    total_filled = 0
    total_duplicates = 0
    total_missing = 0
    total_regressions = 0
    total_irregular = 0
    for current_batch in sorted(grouped):
        records = grouped[current_batch]
        total_source_records += len(records)
        warnings: list[dict[str, Any]] = []
        unique = _deduplicate(records, current_batch, warnings)
        duplicates = sum(1 for warning in warnings if warning["code"] == "duplicate_frame_index")
        valid, regressions = _validate_timestamps(unique, current_batch, warnings)
        missing, irregular = _detect_missing_and_irregular(
            valid, current_batch, config, warnings
        )
        frames = _nearest_on_grid(valid, current_batch, config, warnings)
        environment, environment_version = _batch_environment(
            manifest, current_batch, default_batch
        )
        intervals = [
            round(current.timestamp_s - previous.timestamp_s, 6)
            for previous, current in zip(valid, valid[1:])
        ]
        summary = {
            "source_records": len(records),
            "valid_records": len(valid),
            "duplicate_frame_indexes": duplicates,
            "missing_frames": missing,
            "timestamp_regressions": regressions,
            "irregular_intervals": irregular,
            "grid_points": len(frames),
            "nearest_filled_points": sum(1 for frame in frames if frame.is_filled),
            "missing_grid_points": sum(
                1 for frame in frames if frame.alignment == "missing"
            ),
            "first_timestamp": frames[0].timestamp if frames else None,
            "last_timestamp": frames[-1].timestamp if frames else None,
            "observed_intervals_s": intervals,
            "expected_interval_s": config.expected_interval_s,
            "configured_interval_range_s": [
                config.min_interval_s,
                config.max_interval_s,
            ],
        }
        batches.append(
            BatchSequence(
                batch_id=current_batch,
                frames=frames,
                warnings=warnings,
                summary=summary,
                environment=environment,
                environment_version=environment_version,
            )
        )
        all_warnings.extend(warnings)
        total_valid_records += len(valid)
        total_grid_points += len(frames)
        total_filled += summary["nearest_filled_points"] + summary["missing_grid_points"]
        total_duplicates += duplicates
        total_missing += missing
        total_regressions += regressions
        total_irregular += irregular

    global_summary = {
        "batch_count": len(batches),
        "source_records": total_source_records,
        "valid_records": total_valid_records,
        "duplicate_frame_indexes": total_duplicates,
        "missing_frames": total_missing,
        "timestamp_regressions": total_regressions,
        "irregular_intervals": total_irregular,
        "grid_points": total_grid_points,
        "filled_grid_points": total_filled,
        "warning_count": len(all_warnings),
    }
    return LoadResult(
        source_path=str(path.resolve()),
        batches=batches,
        warnings=all_warnings,
        summary=global_summary,
    )


def iter_grid_frames(load_result: Iterable[BatchSequence]) -> Iterable[GridFrame]:
    for batch in load_result:
        yield from batch.frames
