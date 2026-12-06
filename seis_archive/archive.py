"""归档：校验后的记录 -> 定帧分块 -> 双编码择优 -> 写块容器与清单。

归档产物固定在 ``run/demo``：
- ``blocks/<STATION>__<CHANNEL>/b<idx>.blk`` 自描述块容器；
- ``archive_manifest.json`` 块清单（含起止序号、编码、双摘要、相对路径）；
- ``block_index.json`` 紧凑块起止序号索引；
- ``reports/load_report.json`` 装载错误清单；
- ``reports/compression_report.json`` 逐块/逐通道/整体压缩账目；
- ``injection_log.json`` 归档后故障注入执行记录。
"""
from __future__ import annotations
import random
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .codec import (
    BlockFormatError,
    build_block_header,
    bytes_digest,
    content_digest,
    decode_payload,
    encode_block,
    read_block_file,
    write_block_file,
)
from .index import BlockIndex, plan_block_ranges
from .loader import SampleBundle, load_report_dict, load_sample
from .model import dump_json, load_json


@dataclass
class BlockInfo:
    block_id: str
    station: str
    channel: str
    block_index: int
    seq_start: int
    seq_end: int
    sample_count: int
    block_frames: int
    overlap_frames: int
    codec: str
    width: int
    bias: int
    base: int | None
    raw_bytes: int
    encoded_bytes: int
    block_file: str
    content_sha256: str
    payload_sha256: str
    candidate_bytes: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "BlockInfo":
        return cls(
            block_id=str(raw["block_id"]),
            station=str(raw["station"]),
            channel=str(raw["channel"]),
            block_index=int(raw["block_index"]),
            seq_start=int(raw["seq_start"]),
            seq_end=int(raw["seq_end"]),
            sample_count=int(raw["sample_count"]),
            block_frames=int(raw.get("block_frames", 0)),
            overlap_frames=int(raw.get("overlap_frames", 0)),
            codec=str(raw["codec"]),
            width=int(raw["width"]),
            bias=int(raw["bias"]),
            base=raw.get("base"),
            raw_bytes=int(raw["raw_bytes"]),
            encoded_bytes=int(raw["encoded_bytes"]),
            block_file=str(raw["block_file"]),
            content_sha256=str(raw["content_sha256"]),
            payload_sha256=str(raw["payload_sha256"]),
            candidate_bytes=dict(raw.get("candidate_bytes", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "station": self.station,
            "channel": self.channel,
            "block_index": self.block_index,
            "seq_start": self.seq_start,
            "seq_end": self.seq_end,
            "sample_count": self.sample_count,
            "block_frames": self.block_frames,
            "overlap_frames": self.overlap_frames,
            "codec": self.codec,
            "width": self.width,
            "bias": self.bias,
            "base": self.base,
            "raw_bytes": self.raw_bytes,
            "encoded_bytes": self.encoded_bytes,
            "block_file": self.block_file,
            "content_sha256": self.content_sha256,
            "payload_sha256": self.payload_sha256,
            "candidate_bytes": self.candidate_bytes,
        }


@dataclass
class ArchiveManifest:
    run_dir: Path
    payload: dict[str, Any]
    blocks: list[BlockInfo]

    def blocks_for(self, station: str, channel: str) -> list[BlockInfo]:
        return [b for b in self.blocks if b.station == station and b.channel == channel]

    def index_for(self, station: str, channel: str) -> BlockIndex:
        return BlockIndex(self.blocks_for(station, channel))

    def get_block(self, block_id: str) -> BlockInfo | None:
        for block in self.blocks:
            if block.block_id == block_id:
                return block
        return None


def load_archive_manifest(run_dir: Path | str) -> ArchiveManifest:
    run_dir = Path(run_dir)
    payload = load_json(run_dir / paths.ARCHIVE_MANIFEST_NAME)
    blocks = [BlockInfo.from_dict(raw) for raw in payload["blocks"]]
    return ArchiveManifest(run_dir=run_dir, payload=payload, blocks=blocks)


def load_compression_report(run_dir: Path | str) -> dict[str, Any]:
    return load_json(paths.reports_dir(run_dir) / paths.COMPRESSION_REPORT_NAME)


def _ratio(raw_bytes: int, encoded_bytes: int) -> float:
    if encoded_bytes <= 0:
        return 0.0
    return round(raw_bytes / encoded_bytes, 6)


def archive_sample(
    sample_dir: Path | str = paths.DEFAULT_SAMPLE_DIR,
    run_dir: Path | str = paths.DEFAULT_RUN_DIR,
    *,
    apply_injections: bool = True,
    reset: bool = True,
) -> dict[str, Any]:
    """执行完整归档；返回 bundle/manifest/压缩报告/注入日志。"""
    sample_dir = Path(sample_dir)
    run_dir = Path(run_dir)
    if reset and run_dir.exists():
        shutil.rmtree(run_dir)
    paths.ensure_dir(paths.blocks_dir(run_dir))
    paths.ensure_dir(paths.reports_dir(run_dir))
    paths.ensure_dir(paths.outputs_dir(run_dir))
    paths.ensure_dir(paths.baseline_dir(run_dir))
    paths.ensure_dir(paths.fragments_dir(run_dir))

    bundle: SampleBundle = load_sample(sample_dir)
    dump_json(paths.reports_dir(run_dir) / paths.LOAD_REPORT_NAME, load_report_dict(bundle))
    dump_json(
        Path(run_dir) / paths.BLOCK_INDEX_NAME,
        bundle.block_index_preview | {"realized_by": "archive_manifest.json"},
    )

    blocks: list[BlockInfo] = []
    block_rows: list[dict[str, Any]] = []
    channel_stats: dict[tuple[str, str], dict[str, Any]] = {}
    codec_counts: dict[str, int] = {"delta": 0, "bitpack": 0}

    ordered_records = sorted(bundle.records, key=lambda r: (r.station, r.channel, r.record_id))
    for record in ordered_records:
        cfg = bundle.config_for(record.station, record.channel)
        if cfg is None:  # 理论上装载阶段已排除
            continue
        array = bundle.arrays[record.array_key]
        ranges = plan_block_ranges(record.n_samples, cfg.block_frames, cfg.overlap_frames)
        stats = channel_stats.setdefault(
            (record.station, record.channel),
            {
                "station": record.station,
                "channel": record.channel,
                "sample_rate_hz": record.sample_rate_hz,
                "block_frames": cfg.block_frames,
                "overlap_frames": cfg.overlap_frames,
                "label": cfg.label,
                "block_count": 0,
                "raw_bytes": 0,
                "encoded_bytes": 0,
                "codec_counts": {"delta": 0, "bitpack": 0},
            },
        )
        for br in ranges:
            segment = array[br.seq_start : br.seq_end]
            if int(segment.size) != br.sample_count:
                raise RuntimeError(
                    f"块切片长度异常 {record.station}/{record.channel} b{br.block_index}: "
                    f"{segment.size} != {br.sample_count}"
                )
            chosen, candidate_bytes = encode_block(segment)
            content_sha = content_digest(segment)
            block_id = f"{record.station}.{record.channel}.b{br.block_index:04d}"
            rel_file = f"{paths.BLOCKS_DIRNAME}/{record.station}__{record.channel}/b{br.block_index:04d}.blk"
            header = build_block_header(
                block_id=block_id,
                station=record.station,
                channel=record.channel,
                block_index=br.block_index,
                seq_start=br.seq_start,
                seq_end=br.seq_end,
                samples=segment,
                codec_result=chosen,
                content_sha=content_sha,
            )
            write_block_file(run_dir / rel_file, header, chosen.payload)
            info = BlockInfo(
                block_id=block_id,
                station=record.station,
                channel=record.channel,
                block_index=br.block_index,
                seq_start=br.seq_start,
                seq_end=br.seq_end,
                sample_count=int(segment.size),
                block_frames=cfg.block_frames,
                overlap_frames=cfg.overlap_frames,
                codec=chosen.codec,
                width=chosen.width,
                bias=chosen.bias,
                base=chosen.base,
                raw_bytes=int(segment.size) * 4,
                encoded_bytes=chosen.payload_bytes,
                block_file=rel_file,
                content_sha256=content_sha,
                payload_sha256=header["payload_sha256"],
                candidate_bytes=candidate_bytes,
            )
            blocks.append(info)
            codec_counts[chosen.codec] += 1
            stats["block_count"] += 1
            stats["raw_bytes"] += info.raw_bytes
            stats["encoded_bytes"] += info.encoded_bytes
            stats["codec_counts"][chosen.codec] += 1
            block_rows.append(
                {
                    "block_id": info.block_id,
                    "station": info.station,
                    "channel": info.channel,
                    "block_index": info.block_index,
                    "seq_start": info.seq_start,
                    "seq_end": info.seq_end,
                    "sample_count": info.sample_count,
                    "codec": info.codec,
                    "width": info.width,
                    "raw_bytes": info.raw_bytes,
                    "encoded_bytes": info.encoded_bytes,
                    "compression_ratio": _ratio(info.raw_bytes, info.encoded_bytes),
                    "space_saved_pct": round(
                        100.0 * (1.0 - info.encoded_bytes / info.raw_bytes), 4
                    ),
                    "candidate_bytes": candidate_bytes,
                    "selected_by": "min_payload_bytes",
                    "content_sha256": info.content_sha256,
                    "payload_sha256": info.payload_sha256,
                    "block_file": info.block_file,
                }
            )

    blocks.sort(key=lambda b: (b.station, b.channel, b.block_index))
    total_raw = sum(b.raw_bytes for b in blocks)
    total_encoded = sum(b.encoded_bytes for b in blocks)

    channel_rows = []
    for stats in sorted(channel_stats.values(), key=lambda s: (s["station"], s["channel"])):
        channel_rows.append(
            {
                **stats,
                "compression_ratio": _ratio(stats["raw_bytes"], stats["encoded_bytes"]),
                "space_saved_pct": round(
                    100.0 * (1.0 - stats["encoded_bytes"] / stats["raw_bytes"]), 4
                ),
            }
        )

    compression_report = {
        "schema": "gsb-compression-report/v1",
        "overall": {
            "block_count": len(blocks),
            "raw_bytes": total_raw,
            "encoded_payload_bytes": total_encoded,
            "compression_ratio": _ratio(total_raw, total_encoded),
            "space_saved_pct": round(100.0 * (1.0 - total_encoded / total_raw), 4),
            "codec_counts": codec_counts,
            "note": "compression_ratio = 原始采样字节 / 编码载荷字节；块容器头与清单元数据不计入载荷。",
        },
        "channels": channel_rows,
        "blocks": block_rows,
    }
    dump_json(
        paths.reports_dir(run_dir) / paths.COMPRESSION_REPORT_NAME, compression_report
    )

    manifest_payload = {
        "schema": "gsb-archive-manifest/v1",
        "sample_dir": str(sample_dir),
        "run_dir": str(run_dir),
        "block_count": len(blocks),
        "channel_count": len(channel_rows),
        "channels": [
            {
                "station": row["station"],
                "channel": row["channel"],
                "sample_rate_hz": row["sample_rate_hz"],
                "block_frames": row["block_frames"],
                "overlap_frames": row["overlap_frames"],
                "label": row["label"],
            }
            for row in channel_rows
        ],
        "blocks": [b.to_dict() for b in blocks],
    }
    dump_json(run_dir / paths.ARCHIVE_MANIFEST_NAME, manifest_payload)

    compact_index = {
        "schema": "gsb-block-index/v1",
        "channels": [
            {
                "station": row["station"],
                "channel": row["channel"],
                "sample_rate_hz": row["sample_rate_hz"],
                "block_frames": row["block_frames"],
                "overlap_frames": row["overlap_frames"],
                "blocks": [
                    {
                        "block_id": b.block_id,
                        "block_index": b.block_index,
                        "seq_start": b.seq_start,
                        "seq_end": b.seq_end,
                        "sample_count": b.sample_count,
                        "codec": b.codec,
                    }
                    for b in blocks
                    if b.station == row["station"] and b.channel == row["channel"]
                ],
            }
            for row in channel_rows
        ],
    }
    dump_json(run_dir / paths.BLOCK_INDEX_NAME, compact_index)

    injection_log: dict[str, Any] = {"schema": "gsb-injection-log/v1", "actions": []}
    if apply_injections:
        injection_log = apply_configured_injections(sample_dir, run_dir)
    dump_json(run_dir / paths.INJECTION_LOG_NAME, injection_log)

    return {
        "bundle": bundle,
        "manifest": ArchiveManifest(run_dir=run_dir, payload=manifest_payload, blocks=blocks),
        "compression": compression_report,
        "load_report": load_report_dict(bundle),
        "injection_log": injection_log,
    }


def apply_configured_injections(sample_dir: Path | str, run_dir: Path | str) -> dict[str, Any]:
    """按 samples/.../input/injections.json 对已归档块执行损坏/删除。"""
    sample_dir = Path(sample_dir)
    run_dir = Path(run_dir)
    injections_path = paths.input_dir(sample_dir) / paths.INJECTIONS_NAME
    injections = load_json(injections_path) if injections_path.exists() else {
        "corrupt_payload": [],
        "remove_block_file": [],
    }
    manifest = load_archive_manifest(run_dir)
    lookup = {
        (b.station, b.channel, b.block_index): b for b in manifest.blocks
    }
    log: dict[str, Any] = {"schema": "gsb-injection-log/v1", "actions": []}

    for item in injections.get("corrupt_payload", []):
        key = (item["station"], item["channel"], int(item["block_index"]))
        block = lookup.get(key)
        if block is None:
            raise KeyError(f"注入目标块不在清单中: {key}")
        block_path = run_dir / block.block_file
        header, payload = read_block_file(block_path)
        original_payload_sha = bytes_digest(payload)
        rng = random.Random(
            f"gsb-inject-v1-{item.get('mode', 'xor')}-{block.block_id}"
        )
        length = min(int(item.get("mutation_length", 8)), max(1, len(payload)))
        offset = rng.randrange(0, max(1, len(payload) - length + 1))
        mutated = bytearray(payload)
        for j in range(length):
            mutated[offset + j] ^= (0x5A ^ ((j * 37 + offset) & 0xFF)) & 0xFF
        new_payload = bytes(mutated)
        # 保留原块头（含原始 payload_sha256），仅替换载荷，使回取摘要比对必然发现不一致。
        write_block_file(block_path, header, new_payload)
        action = {
            "action": "corrupt_payload",
            "target_key": item.get("target_key"),
            "block_id": block.block_id,
            "station": block.station,
            "channel": block.channel,
            "block_index": block.block_index,
            "mode": item.get("mode", "payload_xor"),
            "payload_offset": offset,
            "mutation_length": length,
            "original_payload_sha256": original_payload_sha,
            "archive_payload_sha256": block.payload_sha256,
            "mutated_payload_sha256": bytes_digest(new_payload),
            "block_file": block.block_file,
        }
        log["actions"].append(action)

    for item in injections.get("remove_block_file", []):
        key = (item["station"], item["channel"], int(item["block_index"]))
        block = lookup.get(key)
        if block is None:
            raise KeyError(f"删除目标块不在清单中: {key}")
        block_path = run_dir / block.block_file
        existed = block_path.exists()
        if existed:
            block_path.unlink()
        log["actions"].append(
            {
                "action": "remove_block_file",
                "target_key": item.get("target_key"),
                "block_id": block.block_id,
                "station": block.station,
                "channel": block.channel,
                "block_index": block.block_index,
                "block_file": block.block_file,
                "existed_before": existed,
            }
        )

    dump_json(run_dir / paths.INJECTION_LOG_NAME, log)
    return log


def decode_block_from_disk(
    run_dir: Path | str, block: BlockInfo
) -> tuple[dict[str, Any] | None, np.ndarray | None, dict[str, Any]]:
    """读取并解码单个块，返回(块头, 采样数组或None, 核验信息)。"""
    run_dir = Path(run_dir)
    block_path = run_dir / block.block_file
    verification: dict[str, Any] = {
        "status": "ok",
        "reasons": [],
        "payload_sha_expected": block.payload_sha256,
        "payload_sha_actual": None,
        "content_sha_expected": block.content_sha256,
        "content_sha_actual": None,
        "payload_bytes_read": 0,
    }
    if not block_path.exists():
        verification["status"] = "missing_file"
        verification["reasons"].append(f"块文件不存在: {block.block_file}")
        return None, None, verification
    try:
        header, payload = read_block_file(block_path)
    except BlockFormatError as exc:
        verification["status"] = "decode_error"
        verification["reasons"].append(f"块容器解析失败: {exc}")
        return None, None, verification
    verification["payload_sha_actual"] = bytes_digest(payload)
    verification["payload_bytes_read"] = len(payload)
    if verification["payload_sha_actual"] != block.payload_sha256:
        verification["status"] = "payload_corrupt"
        verification["reasons"].append(
            "载荷摘要与归档摘要不一致（块内容被损坏或篡改）"
        )
    try:
        samples = decode_payload(header, payload)
    except Exception as exc:  # 损坏载荷可能导致解码异常
        verification["status"] = "decode_error"
        verification["reasons"].append(f"编码解码失败: {type(exc).__name__}: {exc}")
        return header, None, verification
    verification["content_sha_actual"] = content_digest(samples)
    if verification["content_sha_actual"] != block.content_sha256:
        if verification["status"] == "ok":
            verification["status"] = "content_corrupt"
        verification["reasons"].append("解码后内容摘要与归档内容摘要不一致")
    if samples.size != block.sample_count:
        if verification["status"] == "ok":
            verification["status"] = "content_corrupt"
        verification["reasons"].append(
            f"解码采样数 {samples.size} 与块记录 {block.sample_count} 不符"
        )
    return header, samples, verification

