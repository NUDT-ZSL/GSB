"""固定种子样本生成入口。

生成内容（全部位于仓库内固定样本目录 ``samples/demo/input``）：
- ``waveforms.npz``：每个台站通道的 int32 连续波形，即内嵌原始真值；
- ``waveform_records.json``：波形记录元数据（含 6 条故意构造的装载错误记录）；
- ``block_config.json``：压缩块配置（台站/通道/采样率/分块帧数/重叠帧数）；
- ``queries.json``：区间查询请求，覆盖跨块边界、重叠、校验失败、缺口与修复；
- ``injections.json``：块损坏与块文件缺失注入清单（重叠由分块配置注入）；
- ``sample_manifest.json``：种子、规格与文件摘要。

所有随机量来自 ``numpy.random.default_rng(固定种子)``，重复生成得到相同波形。
"""
from __future__ import annotations
import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from . import paths
from .model import dump_json, load_json, sample_index_to_time

DEFAULT_SEED = 20261207
START_TIME = "2026-01-01T00:00:00+08:00"
RATE_HZ = 100


# 五个台站通道：normal / overlap / corrupt / corrupt_repair / missing_gap
DEMO_SPECS: list[dict[str, Any]] = [
    {
        "station": "STA01",
        "channel": "BHZ",
        "sample_rate_hz": RATE_HZ,
        "duration_s": 180,
        "block_frames": 4096,
        "overlap_frames": 0,
        "character": "signal",
        "label": "正常连续记录，含跨块边界查询与真实阶跃/尖峰特征",
        "features": [
            {"type": "ricker", "at": 6000, "freq_hz": 1.1, "amplitude": 900_000},
            {"type": "spike", "at": 9000, "value": 2_600_000},
            {"type": "spike", "at": 14000, "value": 2_200_000},
            {"type": "step", "at": 17000, "delta": 1_400_000},
        ],
        "corrupt_blocks": [],
        "remove_blocks": [],
    },
    {
        "station": "STA02",
        "channel": "BHZ",
        "sample_rate_hz": RATE_HZ,
        "duration_s": 90,
        "block_frames": 2000,
        "overlap_frames": 256,
        "character": "signal",
        "label": "相邻块重叠 256 帧（重叠注入样本）",
        "features": [
            {"type": "ricker", "at": 1950, "freq_hz": 1.4, "amplitude": 700_000},
        ],
        "corrupt_blocks": [],
        "remove_blocks": [],
    },
    {
        "station": "STA03",
        "channel": "BHZ",
        "sample_rate_hz": RATE_HZ,
        "duration_s": 60,
        "block_frames": 1500,
        "overlap_frames": 0,
        "character": "noisy",
        "label": "第 2 块载荷注入损坏（块校验失败，无相邻覆盖）",
        "features": [
            {"type": "ricker", "at": 3600, "freq_hz": 1.8, "amplitude": 650_000},
        ],
        "corrupt_blocks": [{"block_index": 2, "mode": "payload_xor"}],
        "remove_blocks": [],
    },
    {
        "station": "STA04",
        "channel": "BHZ",
        "sample_rate_hz": RATE_HZ,
        "duration_s": 120,
        "block_frames": 2000,
        "overlap_frames": 400,
        "character": "signal",
        "label": "重叠布局且第 1 块损坏，重叠邻块可补齐",
        "features": [
            {"type": "ricker", "at": 3400, "freq_hz": 1.2, "amplitude": 800_000},
        ],
        "corrupt_blocks": [{"block_index": 1, "mode": "payload_xor"}],
        "remove_blocks": [],
    },
    {
        "station": "STA05",
        "channel": "BHZ",
        "sample_rate_hz": RATE_HZ,
        "duration_s": 40,
        "block_frames": 1000,
        "overlap_frames": 0,
        "character": "noisy",
        "label": "第 2 块文件被移除（缺口标记样本）",
        "features": [],
        "corrupt_blocks": [],
        "remove_blocks": [2],
    },
]


# 区间查询：序号窗口在生成时按规格精确构造，时刻由序号反算，保证落在采样网格上。
QUERY_SPECS: list[dict[str, Any]] = [
    {
        "query_id": "q01_sta01_short_inside",
        "station": "STA01", "channel": "BHZ",
        "idx_start": 1000, "idx_end": 1600,
        "scenario": "short_window",
        "description": "单块内部短窗（块内偏移 1000，600 点）",
        "tags": ["single_block", "offset"],
    },
    {
        "query_id": "q02_sta01_cross_boundary",
        "station": "STA01", "channel": "BHZ",
        "idx_start": 3800, "idx_end": 4500,
        "scenario": "cross_block_boundary",
        "description": "跨 4096 块边界：b0 偏移 3800 取 296 点，b1 偏移 0 取 404 点",
        "tags": ["required", "cross_block_boundary"],
    },
    {
        "query_id": "q03_sta01_boundary_aligned",
        "station": "STA01", "channel": "BHZ",
        "idx_start": 4096, "idx_end": 5096,
        "scenario": "boundary_aligned",
        "description": "窗口起点与块边界 4096 严格对齐",
        "tags": ["boundary_aligned"],
    },
    {
        "query_id": "q04_sta01_multi_block",
        "station": "STA01", "channel": "BHZ",
        "idx_start": 3000, "idx_end": 12000,
        "scenario": "multi_block",
        "description": "跨 3 个块的长窗，用于解码量与压缩账目对照",
        "tags": ["multi_block", "accounting"],
    },
    {
        "query_id": "q05_sta02_overlap",
        "station": "STA02", "channel": "BHZ",
        "idx_start": 1900, "idx_end": 2100,
        "scenario": "adjacent_overlap",
        "description": "相邻块重叠区 [1744,2000)：窗口含重叠 [1900,2000)，先写入的 b0 取舍",
        "tags": ["required", "adjacent_overlap", "first_writer_wins"],
    },
    {
        "query_id": "q06_sta03_corrupt_inner",
        "station": "STA03", "channel": "BHZ",
        "idx_start": 3200, "idx_end": 4200,
        "scenario": "checksum_failure",
        "description": "窗口完全位于被损坏的 b2 [3000,4500)，校验失败且无邻块覆盖 -> 缺口标记",
        "tags": ["required", "checksum_failure", "gap"],
    },
    {
        "query_id": "q07_sta03_corrupt_edge",
        "station": "STA03", "channel": "BHZ",
        "idx_start": 4300, "idx_end": 4700,
        "scenario": "checksum_failure_boundary",
        "description": "跨损坏块尾部与正常 b3：[4300,4500) 不可信缺口，[4500,4700) 正常",
        "tags": ["checksum_failure", "mixed_fragment"],
    },
    {
        "query_id": "q08_sta04_repair",
        "station": "STA04", "channel": "BHZ",
        "idx_start": 3300, "idx_end": 3500,
        "scenario": "corrupt_with_neighbor_repair",
        "description": "损坏 b1 与可信 b2 的重叠区，由 b2 同序号采样补齐并标注来源",
        "tags": ["corruption", "repair", "overlap"],
    },
    {
        "query_id": "q09_sta04_unrepaired_core",
        "station": "STA04", "channel": "BHZ",
        "idx_start": 2400, "idx_end": 2800,
        "scenario": "corrupt_no_coverage",
        "description": "损坏 b1 的非重叠核心区，无相邻块覆盖 -> 不可信缺口清单",
        "tags": ["corruption", "gap", "untrusted"],
    },
    {
        "query_id": "q10_sta05_missing_inner",
        "station": "STA05", "channel": "BHZ",
        "idx_start": 2200, "idx_end": 2800,
        "scenario": "missing_block_gap",
        "description": "命中块 b2 文件被移除，窗口完全落在缺口 [2000,3000)",
        "tags": ["missing_block", "gap_marker"],
    },
    {
        "query_id": "q11_sta05_gap_cross",
        "station": "STA05", "channel": "BHZ",
        "idx_start": 1800, "idx_end": 3200,
        "scenario": "gap_with_valid_edges",
        "description": "窗口跨 b1 正常尾段、b2 缺失缺口、b3 正常头段",
        "tags": ["missing_block", "mixed_fragment"],
    },
]


def _ricker(n: int, center: int, freq_hz: float, rate: int, amplitude: float) -> np.ndarray:
    """以 center 为中心的 Ricker 子波（模拟震相事件）。"""
    t = (np.arange(n, dtype=np.float64) - center) / rate
    pi_f = np.pi * freq_hz
    return amplitude * (1.0 - (pi_f * t) ** 2) * np.exp(-0.5 * (pi_f * t) ** 2)


def generate_waveform(spec: dict[str, Any], seed: int) -> np.ndarray:
    """按规格生成一条 int32 连续波形（固定种子，可复现）。"""
    n = int(spec["duration_s"]) * int(spec["sample_rate_hz"])
    rate = int(spec["sample_rate_hz"])
    # 种子由调用方按数据集序号派生；不使用 Python 内置 hash（字符串哈希每进程盐化），
    # 保证不同进程重复生成的波形逐点一致。
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) / rate
    signal = (
        420_000.0 * np.sin(2.0 * np.pi * 0.35 * t + 0.7)
        + 180_000.0 * np.sin(2.0 * np.pi * 1.70 * t + 2.1)
        + 60_000.0 * np.sin(2.0 * np.pi * 6.50 * t + 0.3)
    )
    character = spec.get("character", "signal")
    if character == "broadband":
        noise_sigma = 260_000.0
    elif character == "noisy":
        noise_sigma = 90_000.0
    else:
        noise_sigma = 28_000.0
    signal += rng.normal(0.0, noise_sigma, size=n)

    for feature in spec.get("features", []):
        ftype = feature["type"]
        at = int(feature["at"])
        if ftype == "ricker":
            signal += _ricker(
                n, at, float(feature["freq_hz"]), rate, float(feature["amplitude"])
            )
        elif ftype == "spike":
            signal[at] += float(feature["value"])
        elif ftype == "step":
            signal[at:] += float(feature["delta"])
        else:
            raise ValueError(f"未知波形特征类型: {ftype!r}")

    samples = np.rint(signal).astype(np.int32)
    if int(samples.min()) < np.iinfo(np.int32).min or int(samples.max()) > np.iinfo(np.int32).max:
        raise OverflowError("生成波形超出 int32 范围")
    return samples


def _build_bad_records() -> list[dict[str, Any]]:
    """六条故意构造的装载错误记录（覆盖缺字段/未声明通道/采样率冲突/坏时刻/缺帧数）。"""
    return [
        {
            "record_id": "REC-ERR-001",
            "station": "STA07",
            # 故意缺少 channel 字段
            "sample_rate_hz": 100,
            "start_time": START_TIME,
            "block_frames": 1024,
            "n_samples": 1024,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA07__BHZ",
        },
        {
            "record_id": "REC-ERR-002",
            "station": "STA01",
            "channel": "BXX",  # 块配置未声明该通道
            "sample_rate_hz": 100,
            "start_time": START_TIME,
            "block_frames": 4096,
            "n_samples": 18000,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA01__BXX",
        },
        {
            "record_id": "REC-ERR-003",
            "station": "STA01",
            "channel": "BHZ",
            "sample_rate_hz": 200,  # 与块配置声明的 100Hz 冲突
            "start_time": START_TIME,
            "block_frames": 4096,
            "n_samples": 18000,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA01__BHZ",
        },
        {
            "record_id": "REC-ERR-004",
            # 故意缺少 station 字段
            "channel": "BHZ",
            "sample_rate_hz": 100,
            "start_time": START_TIME,
            "block_frames": 1000,
            "n_samples": 4000,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA05__BHZ",
        },
        {
            "record_id": "REC-ERR-005",
            "station": "STA02",
            "channel": "BHZ",
            "sample_rate_hz": 100,
            "start_time": "2026-01-01T00:00:00",  # 缺少时区，无法定位绝对时刻
            "block_frames": 2000,
            "n_samples": 9000,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA02__BHZ",
        },
        {
            "record_id": "REC-ERR-006",
            "station": "STA05",
            "channel": "BHZ",
            "sample_rate_hz": 100,
            "start_time": START_TIME,
            # 故意缺少 block_frames 字段
            "n_samples": 4000,
            "dtype": "int32",
            "waveform_file": paths.WAVEFORMS_NPZ_NAME,
            "array_key": "STA05__BHZ",
        },
    ]


def generate_sample(
    sample_dir: Path | str = paths.DEFAULT_SAMPLE_DIR,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """生成整套固定样本，返回样本清单摘要。"""
    sample_dir = Path(sample_dir)
    in_dir = paths.input_dir(sample_dir)
    in_dir.mkdir(parents=True, exist_ok=True)

    arrays: dict[str, np.ndarray] = {}
    valid_records: list[dict[str, Any]] = []
    config_channels: list[dict[str, Any]] = []
    injections: dict[str, Any] = {
        "schema": "gsb-injections/v1",
        "seed": seed,
        "description": "归档后由 archive 应用：payload_xor 翻转块载荷字节；remove_block_file 删除块文件。",
        "corrupt_payload": [],
        "remove_block_file": [],
    }

    for spec_index, spec in enumerate(DEMO_SPECS):
        key = f"{spec['station']}__{spec['channel']}"
        samples = generate_waveform(spec, seed=seed + spec_index * 7919)
        arrays[key] = samples
        raw_sha = hashlib.sha256(
            np.asarray(samples, dtype="<i4").tobytes()
        ).hexdigest()
        valid_records.append(
            {
                "record_id": f"REC-{spec['station']}-{spec['channel']}",
                "station": spec["station"],
                "channel": spec["channel"],
                "sample_rate_hz": spec["sample_rate_hz"],
                "start_time": START_TIME,
                "block_frames": spec["block_frames"],
                "overlap_frames": spec["overlap_frames"],
                "n_samples": int(samples.size),
                "dtype": "int32",
                "waveform_file": paths.WAVEFORMS_NPZ_NAME,
                "array_key": key,
                "raw_sha256": raw_sha,
                "label": spec["label"],
            }
        )
        config_channels.append(
            {
                "station": spec["station"],
                "channel": spec["channel"],
                "sample_rate_hz": spec["sample_rate_hz"],
                "block_frames": spec["block_frames"],
                "overlap_frames": spec["overlap_frames"],
                "label": spec["label"],
            }
        )
        for corrupt in spec.get("corrupt_blocks", []):
            injections["corrupt_payload"].append(
                {
                    "target_key": key,
                    "station": spec["station"],
                    "channel": spec["channel"],
                    "block_index": int(corrupt["block_index"]),
                    "mode": corrupt.get("mode", "payload_xor"),
                    "mutation_length": 8,
                }
            )
        for removed in spec.get("remove_blocks", []):
            injections["remove_block_file"].append(
                {
                    "target_key": key,
                    "station": spec["station"],
                    "channel": spec["channel"],
                    "block_index": int(removed),
                }
            )

    npz_path = in_dir / paths.WAVEFORMS_NPZ_NAME
    np.savez(npz_path, **arrays)

    records_payload = {
        "schema": "gsb-waveform-records/v1",
        "seed": seed,
        "start_time": START_TIME,
        "records": valid_records + _build_bad_records(),
    }
    dump_json(in_dir / paths.WAVEFORM_RECORDS_NAME, records_payload)

    config_payload = {
        "schema": "gsb-block-config/v1",
        "seed": seed,
        "default_block_frames": 4096,
        "channels": config_channels,
    }
    dump_json(in_dir / paths.BLOCK_CONFIG_NAME, config_payload)

    queries: list[dict[str, Any]] = []
    for qspec in QUERY_SPECS:
        start_time = sample_index_to_time(
            START_TIME, int(qspec["idx_start"]), RATE_HZ
        )
        end_time = sample_index_to_time(
            START_TIME, int(qspec["idx_end"]), RATE_HZ
        )
        queries.append(
            {
                "query_id": qspec["query_id"],
                "station": qspec["station"],
                "channel": qspec["channel"],
                "start_time": start_time,
                "end_time": end_time,
                "idx_start_ground_truth": int(qspec["idx_start"]),
                "idx_end_ground_truth": int(qspec["idx_end"]),
                "sample_rate_hz": RATE_HZ,
                "scenario": qspec["scenario"],
                "description": qspec["description"],
                "tags": qspec["tags"],
            }
        )
    dump_json(in_dir / paths.QUERIES_NAME, {"schema": "gsb-queries/v1", "queries": queries})
    dump_json(in_dir / paths.INJECTIONS_NAME, injections)

    npz_sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()
    manifest = {
        "schema": "gsb-sample-manifest/v1",
        "seed": seed,
        "start_time": START_TIME,
        "sample_rate_hz": RATE_HZ,
        "sample_dir": str(sample_dir),
        "files": {
            paths.WAVEFORMS_NPZ_NAME: {
                "sha256": npz_sha,
                "bytes": npz_path.stat().st_size,
                "arrays": {
                    key: {
                        "samples": int(arr.size),
                        "raw_sha256": hashlib.sha256(
                            np.asarray(arr, dtype="<i4").tobytes()
                        ).hexdigest(),
                    }
                    for key, arr in arrays.items()
                },
            },
            paths.WAVEFORM_RECORDS_NAME: {"records": len(records_payload["records"])},
            paths.BLOCK_CONFIG_NAME: {"channels": len(config_channels)},
            paths.QUERIES_NAME: {"queries": len(queries)},
            paths.INJECTIONS_NAME: {
                "corrupt_payload": len(injections["corrupt_payload"]),
                "remove_block_file": len(injections["remove_block_file"]),
            },
        },
        "datasets": [
            {
                "station": spec["station"],
                "channel": spec["channel"],
                "array_key": f"{spec['station']}__{spec['channel']}",
                "n_samples": int(arrays[f"{spec['station']}__{spec['channel']}"].size),
                "block_frames": spec["block_frames"],
                "overlap_frames": spec["overlap_frames"],
                "label": spec["label"],
            }
            for spec in DEMO_SPECS
        ],
        "note": "waveforms.npz 内嵌的 int32 原始波形即逐采样真值；queries 中 idx_*_ground_truth 仅用于生成自检，回取程序只允许使用起止时刻。",
    }
    dump_json(in_dir / paths.SAMPLE_MANIFEST_NAME, manifest)
    return manifest


def load_queries(sample_dir: Path | str) -> list[dict[str, Any]]:
    payload = load_json(paths.input_dir(sample_dir) / paths.QUERIES_NAME)
    return list(payload["queries"])


def load_query_dicts(sample_dir: Path | str) -> list[dict[str, Any]]:
    return load_queries(sample_dir)


def load_injections(sample_dir: Path | str) -> dict[str, Any]:
    return load_json(paths.input_dir(sample_dir) / paths.INJECTIONS_NAME)
