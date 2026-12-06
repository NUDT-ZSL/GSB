"""全量顺序解码基准：解码归档中的每一个块并汇总字节账目。

作为独立基准用于核对：
- 回取命中块集合与每块解码切片；
- 回取解码字节账目相对全量的节省；
- 归档编码的无损性（基准解码数组 vs 内嵌真值切片）。
"""
from __future__ import annotations
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .archive import ArchiveManifest, decode_block_from_disk, load_archive_manifest
from .model import dump_json


def run_baseline(
    run_dir: Path | str = paths.DEFAULT_RUN_DIR,
    *,
    manifest: ArchiveManifest | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = manifest or load_archive_manifest(run_dir)
    baseline_dir = paths.baseline_dir(run_dir)
    baseline_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    decoded_arrays: dict[str, np.ndarray] = {}
    block_rows: list[dict[str, Any]] = []
    channel_stats: dict[tuple[str, str], dict[str, Any]] = {}

    for block in sorted(manifest.blocks, key=lambda b: (b.station, b.channel, b.block_index)):
        _, samples, verification = decode_block_from_disk(run_dir, block)
        key = f"{block.station}__{block.channel}__b{block.block_index:04d}"
        if samples is not None:
            decoded_arrays[key] = samples
        stats = channel_stats.setdefault(
            (block.station, block.channel),
            {
                "station": block.station,
                "channel": block.channel,
                "total_blocks": 0,
                "ok_blocks": 0,
                "bad_blocks": 0,
                "total_compressed_bytes": 0,
                "total_raw_bytes": 0,
                "codec_counts": {"delta": 0, "bitpack": 0},
            },
        )
        stats["total_blocks"] += 1
        stats["total_compressed_bytes"] += int(verification["payload_bytes_read"]) or block.encoded_bytes
        stats["total_raw_bytes"] += block.raw_bytes
        stats["codec_counts"][block.codec] += 1
        if verification["status"] == "ok":
            stats["ok_blocks"] += 1
        else:
            stats["bad_blocks"] += 1
        block_rows.append(
            {
                "block_id": block.block_id,
                "array_key": key,
                "station": block.station,
                "channel": block.channel,
                "block_index": block.block_index,
                "seq_start": block.seq_start,
                "seq_end": block.seq_end,
                "codec": block.codec,
                "encoded_bytes": block.encoded_bytes,
                "raw_bytes": block.raw_bytes,
                "decode_status": verification["status"],
                "reasons": verification["reasons"],
                "content_sha_actual": verification["content_sha_actual"],
                "payload_sha_actual": verification["payload_sha_actual"],
                "decoded_samples": int(samples.size) if samples is not None else 0,
            }
        )

    elapsed = round(time.perf_counter() - started, 6)
    total_compressed = sum(row["encoded_bytes"] for row in block_rows)
    total_raw = sum(row["raw_bytes"] for row in block_rows)
    total_blocks = len(block_rows)
    account = {
        "schema": "gsb-baseline-account/v1",
        "kind": "full_sequential_decode_all_blocks",
        "wall_seconds": elapsed,
        "overall": {
            "total_blocks": total_blocks,
            "ok_blocks": sum(1 for r in block_rows if r["decode_status"] == "ok"),
            "bad_blocks": sum(1 for r in block_rows if r["decode_status"] != "ok"),
            "total_compressed_bytes": total_compressed,
            "total_raw_bytes": total_raw,
            "compression_ratio": round(total_raw / total_compressed, 6) if total_compressed else 0.0,
        },
        "channels": [
            {
                **stats,
                "compression_ratio": round(
                    stats["total_raw_bytes"] / stats["total_compressed_bytes"], 6
                )
                if stats["total_compressed_bytes"]
                else 0.0,
            }
            for stats in sorted(channel_stats.values(), key=lambda s: (s["station"], s["channel"]))
        ],
        "blocks": block_rows,
        "note": "全量顺序解码按归档块序逐块解码全部块；损坏/缺失块按核验状态单独标记，字节账目仍计入其块记录。",
    }
    dump_json(baseline_dir / paths.BASELINE_ACCOUNT_NAME, account)
    np.savez(baseline_dir / paths.BASELINE_DECODED_NPZ_NAME, **decoded_arrays)
    return account
