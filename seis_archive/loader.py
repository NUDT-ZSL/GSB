"""读取波形记录与压缩块配置，执行引用一致性校验。

输出带 ``field_path``（JSON 路径）与 ``record_id`` 的装载错误清单；
只有零阻断错误的记录会进入归档。同时基于配置与样本长度给出
逐台站逐通道的块起止序号索引预览。
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .index import plan_block_ranges
from .model import (
    ChannelConfig,
    LoadError,
    WaveformRecord,
    load_json,
    parse_iso_time,
)

REQUIRED_RECORD_FIELDS = (
    "record_id",
    "station",
    "channel",
    "sample_rate_hz",
    "start_time",
    "block_frames",
    "n_samples",
    "waveform_file",
    "array_key",
)


@dataclass
class SampleBundle:
    sample_dir: Path
    records: list[WaveformRecord] = field(default_factory=list)
    configs: dict[tuple[str, str], ChannelConfig] = field(default_factory=dict)
    config_list: list[ChannelConfig] = field(default_factory=list)
    errors: list[LoadError] = field(default_factory=list)
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    raw_records: list[dict[str, Any]] = field(default_factory=list)
    block_index_preview: dict[str, Any] = field(default_factory=dict)

    def config_for(self, station: str, channel: str) -> ChannelConfig | None:
        return self.configs.get((station, channel))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _load_block_config(sample_dir: Path, errors: list[LoadError]) -> list[ChannelConfig]:
    config_path = paths.input_dir(sample_dir) / paths.BLOCK_CONFIG_NAME
    payload = load_json(config_path)
    channels = payload.get("channels")
    if not isinstance(channels, list) or not channels:
        errors.append(
            LoadError(
                record_id="<block_config>",
                field_path="block_config.json:channels",
                code="config_missing_channels",
                message="压缩块配置缺少非空 channels 列表",
                source_file=paths.BLOCK_CONFIG_NAME,
            )
        )
        return []
    configs: list[ChannelConfig] = []
    seen: set[tuple[str, str]] = set()
    for i, raw in enumerate(channels):
        base_path = f"block_config.json:channels[{i}]"
        cid = f"channels[{i}]"
        if not isinstance(raw, dict):
            errors.append(
                LoadError(cid, f"{base_path}", "config_entry_not_object", "配置项不是对象",
                          source_file=paths.BLOCK_CONFIG_NAME)
            )
            continue
        entry_errors: list[str] = []
        station = raw.get("station")
        channel = raw.get("channel")
        rate = raw.get("sample_rate_hz")
        frames = raw.get("block_frames")
        overlap = raw.get("overlap_frames", 0)
        if not isinstance(station, str) or not station.strip():
            entry_errors.append("station 缺失或非字符串")
        if not isinstance(channel, str) or not channel.strip():
            entry_errors.append("channel 缺失或非字符串")
        if not _is_int(rate) or rate <= 0:
            entry_errors.append("sample_rate_hz 必须为正整数")
        if not _is_int(frames) or frames <= 0:
            entry_errors.append("block_frames 必须为正整数")
        if not _is_int(overlap) or overlap < 0:
            entry_errors.append("overlap_frames 必须为非负整数")
        if not entry_errors:
            if overlap >= frames:
                entry_errors.append(f"overlap_frames={overlap} 必须小于 block_frames={frames}")
            key = (station.strip(), channel.strip())
            if key in seen:
                entry_errors.append(f"重复的台站通道配置 {key}")
            seen.add(key)
        if entry_errors:
            errors.append(
                LoadError(
                    record_id=f"{station or '?'}:{channel or '?'}",
                    field_path=base_path,
                    code="config_invalid",
                    message="；".join(entry_errors),
                    source_file=paths.BLOCK_CONFIG_NAME,
                )
            )
            continue
        configs.append(
            ChannelConfig(
                station=station.strip(),
                channel=channel.strip(),
                sample_rate_hz=int(rate),
                block_frames=int(frames),
                overlap_frames=int(overlap),
                label=str(raw.get("label", "")),
            )
        )
    return configs


def load_sample(sample_dir: Path | str = paths.DEFAULT_SAMPLE_DIR) -> SampleBundle:
    sample_dir = Path(sample_dir)
    bundle = SampleBundle(sample_dir=sample_dir)
    in_dir = paths.input_dir(sample_dir)

    bundle.config_list = _load_block_config(sample_dir, bundle.errors)
    for cfg in bundle.config_list:
        bundle.configs[cfg.key] = cfg

    records_path = in_dir / paths.WAVEFORM_RECORDS_NAME
    records_payload = load_json(records_path)
    raw_records = records_payload.get("records")
    if not isinstance(raw_records, list):
        raise ValueError(f"{records_path} 缺少 records 列表")
    bundle.raw_records = raw_records

    npz_path = in_dir / paths.WAVEFORMS_NPZ_NAME
    npz_data = np.load(npz_path, allow_pickle=False)
    bundle.arrays = {key: npz_data[key] for key in npz_data.files}

    preview_channels: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_records):
        if not isinstance(raw, dict):
            bundle.errors.append(
                LoadError(
                    record_id=f"records[{index}]",
                    field_path=f"waveform_records.json:records[{index}]",
                    code="record_not_object",
                    message="记录不是 JSON 对象",
                )
            )
            continue
        record_id = str(raw.get("record_id") or f"records[{index}]")
        path_prefix = f"waveform_records.json:records[{index}]"
        record_errors: list[LoadError] = []

        def add(field: str, code: str, message: str) -> None:
            record_errors.append(
                LoadError(record_id, f"{path_prefix}.{field}", code, message)
            )

        # 1) 缺字段 / 空字段
        for field in REQUIRED_RECORD_FIELDS:
            if field not in raw or raw[field] is None or (
                isinstance(raw[field], str) and not raw[field].strip()
            ):
                add(field, "missing_field", f"缺少必填字段 {field} 或其值为空")

        station = raw.get("station")
        channel = raw.get("channel")
        rate = raw.get("sample_rate_hz")
        start_time = raw.get("start_time")
        frames = raw.get("block_frames")
        n_samples = raw.get("n_samples")
        waveform_file = raw.get("waveform_file")
        array_key = raw.get("array_key")

        # 2) 字段类型与取值
        rate_ok = _is_int(rate) and rate > 0
        if "sample_rate_hz" in raw and raw["sample_rate_hz"] is not None and not rate_ok:
            add("sample_rate_hz", "invalid_value", f"采样率必须为正整数，收到 {rate!r}")
        frames_ok = _is_int(frames) and frames > 0
        if "block_frames" in raw and raw["block_frames"] is not None and not frames_ok:
            add("block_frames", "invalid_value", f"分块帧数必须为正整数，收到 {frames!r}")
        n_ok = _is_int(n_samples) and n_samples >= 0
        if "n_samples" in raw and raw["n_samples"] is not None and not n_ok:
            add("n_samples", "invalid_value", f"样本数必须为非负整数，收到 {n_samples!r}")
        time_ok = False
        if isinstance(start_time, str) and start_time.strip():
            try:
                parse_iso_time(start_time)
                time_ok = True
            except ValueError as exc:
                add("start_time", "invalid_start_time", str(exc))

        # 3) 与块配置的引用一致性
        cfg: ChannelConfig | None = None
        if isinstance(station, str) and station.strip() and isinstance(channel, str) and channel.strip():
            cfg = bundle.configs.get((station.strip(), channel.strip()))
            if cfg is None:
                add(
                    "channel",
                    "channel_not_declared",
                    f"台站 {station!r} 通道 {channel!r} 未在 block_config.json 的 channels 中声明",
                )
            else:
                if rate_ok and int(rate) != cfg.sample_rate_hz:
                    add(
                        "sample_rate_hz",
                        "sample_rate_conflict",
                        f"记录采样率 {rate} Hz 与块配置声明的 "
                        f"{cfg.sample_rate_hz} Hz 冲突（台站 {cfg.station} / 通道 {cfg.channel}）",
                    )
                if frames_ok and int(frames) != cfg.block_frames:
                    add(
                        "block_frames",
                        "block_frames_conflict",
                        f"记录分块帧数 {frames} 与块配置声明的 "
                        f"{cfg.block_frames} 帧冲突",
                    )

        # 4) 波形数组引用与长度/摘要
        array: np.ndarray | None = None
        if isinstance(waveform_file, str) and isinstance(array_key, str):
            wf_path = in_dir / waveform_file
            if not wf_path.exists():
                add("waveform_file", "waveform_file_missing", f"波形文件不存在: {waveform_file}")
            elif waveform_file != paths.WAVEFORMS_NPZ_NAME:
                add("waveform_file", "waveform_file_unsupported", f"仅支持 {paths.WAVEFORMS_NPZ_NAME}")
            if array_key not in bundle.arrays:
                add("array_key", "array_key_missing", f"波形 NPZ 中不存在数组键 {array_key!r}")
            else:
                array = bundle.arrays[array_key]
                if n_ok and int(n_samples) != int(array.size):
                    add(
                        "n_samples",
                        "n_samples_mismatch",
                        f"记录 n_samples={n_samples} 与数组长度 {int(array.size)} 不一致",
                    )
                expected_sha = raw.get("raw_sha256")
                if isinstance(expected_sha, str) and expected_sha:
                    import hashlib

                    actual_sha = hashlib.sha256(
                        np.asarray(array, dtype="<i4").tobytes()
                    ).hexdigest()
                    if actual_sha != expected_sha:
                        add("raw_sha256", "raw_digest_mismatch", "内嵌波形摘要与记录声明不一致")

        bundle.errors.extend(record_errors)

        # 存在任何阻断错误的记录不进入归档
        if record_errors:
            continue
        if cfg is None or array is None or not (rate_ok and frames_ok and n_ok and time_ok):
            continue

        record = WaveformRecord(
            record_id=record_id,
            station=station.strip(),
            channel=channel.strip(),
            sample_rate_hz=int(rate),
            start_time=start_time.strip(),
            block_frames=int(frames),
            n_samples=int(n_samples),
            waveform_file=waveform_file,
            array_key=array_key,
            dtype=str(raw.get("dtype", "int32")),
            raw_sha256=raw.get("raw_sha256"),
        )
        bundle.records.append(record)

        ranges = plan_block_ranges(
            record.n_samples, cfg.block_frames, cfg.overlap_frames
        )
        preview_channels.append(
            {
                "station": record.station,
                "channel": record.channel,
                "record_id": record.record_id,
                "sample_rate_hz": record.sample_rate_hz,
                "start_time": record.start_time,
                "block_frames": cfg.block_frames,
                "overlap_frames": cfg.overlap_frames,
                "n_samples": record.n_samples,
                "blocks": [
                    {
                        "block_index": br.block_index,
                        "seq_start": br.seq_start,
                        "seq_end": br.seq_end,
                        "sample_count": br.sample_count,
                    }
                    for br in ranges
                ],
            }
        )

    bundle.block_index_preview = {
        "schema": "gsb-block-index-preview/v1",
        "sample_dir": str(sample_dir),
        "channel_count": len(preview_channels),
        "channels": preview_channels,
    }
    return bundle


def load_report_dict(bundle: SampleBundle) -> dict[str, Any]:
    error_by_code: dict[str, int] = {}
    for err in bundle.errors:
        error_by_code[err.code] = error_by_code.get(err.code, 0) + 1
    return {
        "schema": "gsb-load-report/v1",
        "sample_dir": str(bundle.sample_dir),
        "total_records": len(bundle.raw_records),
        "valid_records": len(bundle.records),
        "load_error_count": len(bundle.errors),
        "error_counts_by_code": error_by_code,
        "errors": [err.to_dict() for err in bundle.errors],
        "valid_record_ids": [rec.record_id for rec in bundle.records],
        "block_index_preview": bundle.block_index_preview,
    }
