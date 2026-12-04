"""确定性样本与训练步事件生成器。

同一种子下生成的分片 .npy、manifest/config/step_script 全部为确定性内容
（不写入时间戳、不使用随机系统源），因此再次生成可逐字节复现。

内置四个覆盖验收分支的场景：
- ``normal``: 常规节奏，深预取 + 可观测的通信尾部重叠缺口
- ``tiny_memory``: 内存预算极小，触发 MEM_BUDGET 背压与恢复
- ``empty_queue``: 生产慢于消费，队列连续为空，归因队列不足
- ``interrupt_mid_accum``: 中断点落在梯度累积组第 2/4 步的桶就绪事件上
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import CONFIG_SCHEMA, MANIFEST_SCHEMA, SCRIPT_SCHEMA
from .workspace import sha256_file, tree_sha256, write_json

DEFAULT_MASTER_SEED = 20261205
GENERATOR_VERSION = "battery-generator/v1"


def scenario_seed(spec: "ScenarioSpec", master_seed: int = DEFAULT_MASTER_SEED) -> int:
    """由主种子与场景偏移确定性派生场景种子。"""
    return (int(master_seed) * 1009 + spec.seed_offset * 7919) % (2**31)


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    title: str
    seed_offset: int
    total_samples: int
    channels: int
    points: int
    shard_samples: int
    samples_per_step: int
    queues: list[dict[str, Any]]
    timing: dict[str, int]
    memory: dict[str, Any]
    comm: dict[str, int]
    compute: dict[str, int]
    bucket_bytes: list[int]
    ready_fractions: list[float]
    accum_size: int
    interrupt: dict[str, Any] | None = None

    @property
    def seed(self) -> int:
        return scenario_seed(self, DEFAULT_MASTER_SEED)


SCENARIO_SPECS: list[ScenarioSpec] = [
    ScenarioSpec(
        name="normal",
        title="常规节奏",
        seed_offset=11,
        total_samples=48,
        channels=8,
        points=256,
        shard_samples=12,
        samples_per_step=4,
        queues=[
            {"name": "io_l0", "level": 0, "stage": "shard_read",
             "capacity_samples": 6, "high_watermark_samples": 5, "low_watermark_samples": 2},
            {"name": "ready_l1", "level": 1, "stage": "decoded_ready",
             "capacity_samples": 8, "high_watermark_samples": 6, "low_watermark_samples": 5},
        ],
        timing={"read_us_per_sample": 5000, "shard_open_us": 200,
                "decode_us_per_sample": 1000, "optimizer_us": 500},
        memory={"budget_bytes": 4 * 1024 * 1024,
                "threshold_bytes": 4 * 1024 * 1024, "resume_ratio": 0.5},
        comm={"bandwidth_bytes_per_us": 2000, "latency_us": 200, "batch_buckets": 1},
        compute={"forward_base": 20000, "backward_base": 40000},
        bucket_bytes=[2_400_000, 3_600_000, 1_800_000],
        ready_fractions=[0.30, 0.65, 0.98],
        accum_size=4,
    ),
    ScenarioSpec(
        name="tiny_memory",
        title="内存预算极小",
        seed_offset=23,
        total_samples=24,
        channels=8,
        points=128,
        shard_samples=8,
        samples_per_step=4,
        queues=[
            {"name": "io_l0", "level": 0, "stage": "shard_read",
             "capacity_samples": 8, "high_watermark_samples": 6, "low_watermark_samples": 2},
            {"name": "ready_l1", "level": 1, "stage": "decoded_ready",
             "capacity_samples": 8, "high_watermark_samples": 6, "low_watermark_samples": 5},
        ],
        timing={"read_us_per_sample": 400, "shard_open_us": 100,
                "decode_us_per_sample": 2500, "optimizer_us": 200},
        memory={"budget_bytes": 6 * 8 * 128 * 4,
                "threshold_bytes": 6 * 8 * 128 * 4, "resume_ratio": 0.5},
        comm={"bandwidth_bytes_per_us": 2000, "latency_us": 150, "batch_buckets": 1},
        compute={"forward_base": 8000, "backward_base": 16000},
        bucket_bytes=[800_000, 1_200_000, 600_000],
        ready_fractions=[0.31, 0.69, 0.97],
        accum_size=4,
    ),
    ScenarioSpec(
        name="empty_queue",
        title="队列连续空",
        seed_offset=37,
        total_samples=32,
        channels=4,
        points=128,
        shard_samples=8,
        samples_per_step=4,
        queues=[
            {"name": "io_l0", "level": 0, "stage": "shard_read",
             "capacity_samples": 4, "high_watermark_samples": 4, "low_watermark_samples": 1},
            {"name": "ready_l1", "level": 1, "stage": "decoded_ready",
             "capacity_samples": 4, "high_watermark_samples": 4, "low_watermark_samples": 2},
        ],
        timing={"read_us_per_sample": 22000, "shard_open_us": 500,
                "decode_us_per_sample": 300, "optimizer_us": 150},
        memory={"budget_bytes": 64 * 1024 * 1024,
                "threshold_bytes": 64 * 1024 * 1024, "resume_ratio": 0.5},
        comm={"bandwidth_bytes_per_us": 4000, "latency_us": 100, "batch_buckets": 1},
        compute={"forward_base": 4000, "backward_base": 12000},
        bucket_bytes=[500_000, 700_000, 400_000],
        ready_fractions=[0.33, 0.67, 0.96],
        accum_size=4,
    ),
    ScenarioSpec(
        name="interrupt_mid_accum",
        title="中断落在梯度累积中间步",
        seed_offset=51,
        total_samples=32,
        channels=8,
        points=128,
        shard_samples=8,
        samples_per_step=4,
        queues=[
            {"name": "io_l0", "level": 0, "stage": "shard_read",
             "capacity_samples": 5, "high_watermark_samples": 4, "low_watermark_samples": 1},
            {"name": "ready_l1", "level": 1, "stage": "decoded_ready",
             "capacity_samples": 6, "high_watermark_samples": 5, "low_watermark_samples": 3},
        ],
        timing={"read_us_per_sample": 2500, "shard_open_us": 200,
                "decode_us_per_sample": 600, "optimizer_us": 300},
        memory={"budget_bytes": 16 * 1024 * 1024,
                "threshold_bytes": 16 * 1024 * 1024, "resume_ratio": 0.5},
        comm={"bandwidth_bytes_per_us": 2000, "latency_us": 150, "batch_buckets": 1},
        compute={"forward_base": 12000, "backward_base": 24000},
        bucket_bytes=[1_500_000, 2_200_000, 1_100_000],
        ready_fractions=[0.29, 0.625, 0.979],
        accum_size=4,
        interrupt={
            "enabled": True,
            "target_step": 1,
            "target_event": "bucket_ready",
            "target_bucket": "grad_bucket_1",
        },
    ),
]

SPEC_BY_NAME = {spec.name: spec for spec in SCENARIO_SPECS}


def _synthesize_sample(rng: np.random.Generator, order_index: int,
                       channels: int, points: int) -> np.ndarray:
    """合成一个多通道高频电池试验样本（确定性物理-ish 信号 + 种子噪声）。"""
    time_axis = np.linspace(0.0, 1.0, points, dtype=np.float64)
    sample = np.empty((channels, points), dtype=np.float32)
    for channel in range(channels):
        freq_low = 18.0 + 6.0 * channel + (order_index % 7) * 1.5
        freq_high = 130.0 + 17.0 * (channel % 3) + (order_index % 5) * 4.0
        amp_low = 0.8 + 0.05 * channel
        amp_high = 0.18 + 0.02 * (channel % 4)
        phase_low = float(rng.uniform(0.0, 2.0 * np.pi))
        phase_high = float(rng.uniform(0.0, 2.0 * np.pi))
        soc_trend = 0.002 * order_index * (channel + 1) * time_axis
        noise = rng.normal(0.0, 0.02, size=points)
        signal = (
            amp_low * np.sin(2.0 * np.pi * freq_low * time_axis + phase_low)
            + amp_high * np.sin(2.0 * np.pi * freq_high * time_axis + phase_high)
            + soc_trend
            + noise
        )
        sample[channel] = signal.astype(np.float32, copy=False)
    return sample


def _build_step_script(spec: ScenarioSpec) -> dict[str, Any]:
    step_count = spec.total_samples // spec.samples_per_step
    steps: list[dict[str, Any]] = []
    for step_index in range(step_count):
        start = step_index * spec.samples_per_step
        indices = list(range(start, start + spec.samples_per_step))
        forward_us = spec.compute["forward_base"] + (step_index % 3) * 500
        backward_us = spec.compute["backward_base"] + ((step_index * 7) % 5) * 1000
        buckets = []
        for bucket_order, (bucket_id, fraction) in enumerate(
            zip([f"grad_bucket_{i}" for i in range(len(spec.bucket_bytes))],
                spec.ready_fractions)
        ):
            ready_offset = int(round(backward_us * fraction))
            buckets.append({"bucket_id": bucket_id, "order": bucket_order,
                            "ready_offset_us": ready_offset})
        group_index = step_index // spec.accum_size
        steps.append({
            "step_index": step_index,
            "step_id": f"step_{step_index:03d}",
            "sample_order_indices": indices,
            "accum_group": f"acc_group_{group_index:02d}",
            "accum_pos": (step_index % spec.accum_size) + 1,
            "accum_size": spec.accum_size,
            "forward_us": int(forward_us),
            "backward_us": int(backward_us),
            "buckets": buckets,
        })
    return {
        "schema": SCRIPT_SCHEMA,
        "scenario": spec.name,
        "seed": spec.seed,
        "generator": GENERATOR_VERSION,
        "step_count": step_count,
        "samples_per_step": spec.samples_per_step,
        "accum_size": spec.accum_size,
        "time_unit": "us",
        "steps": steps,
    }


def generate_scenario(workspace: Path, spec: ScenarioSpec,
                      master_seed: int = DEFAULT_MASTER_SEED) -> dict[str, Any]:
    """生成单个场景的全部工作区文件，返回该场景的文件哈希清单。"""
    scenario_dir = Path(workspace) / "scenarios" / spec.name
    shards_dir = scenario_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)

    seed = scenario_seed(spec, master_seed)
    rng = np.random.default_rng(seed)
    bytes_per_sample = spec.channels * spec.points * np.dtype(np.float32).itemsize
    sample_index: list[dict[str, Any]] = []
    shard_records: list[dict[str, Any]] = []
    consumption_order: list[str] = []

    shard_count = (spec.total_samples + spec.shard_samples - 1) // spec.shard_samples
    for shard_index in range(shard_count):
        order_start = shard_index * spec.shard_samples
        order_end = min(order_start + spec.shard_samples, spec.total_samples)
        shard_n = order_end - order_start
        shard_array = np.empty((shard_n, spec.channels, spec.points), dtype=np.float32)
        for local_index, order_index in enumerate(range(order_start, order_end)):
            sample = _synthesize_sample(rng, order_index, spec.channels, spec.points)
            shard_array[local_index] = sample
            sample_id = f"s{order_index:04d}"
            consumption_order.append(sample_id)
            sample_index.append({
                "order_index": order_index,
                "sample_id": sample_id,
                "shard_id": f"shard_{shard_index:03d}",
                "path": f"shards/shard_{shard_index:003d}.npy",
                "local_index": local_index,
                "channels": spec.channels,
                "points_per_channel": spec.points,
                "dtype": "float32",
                "nbytes": int(bytes_per_sample),
            })
        shard_path = shards_dir / f"shard_{shard_index:003d}.npy"
        np.save(shard_path, shard_array, allow_pickle=False)
        shard_records.append({
            "shard_id": f"shard_{shard_index:003d}",
            "path": f"shards/shard_{shard_index:003d}.npy",
            "shard_index": shard_index,
            "sample_order_range": [order_start, order_end - 1],
            "sample_ids": [f"s{i:04d}" for i in range(order_start, order_end)],
            "n_samples": shard_n,
            "shape": [shard_n, spec.channels, spec.points],
            "dtype": "float32",
            "sha256": sha256_file(shard_path),
            "bytes_on_disk": shard_path.stat().st_size,
        })

    manifest = {
        "schema": MANIFEST_SCHEMA,
        "scenario": spec.name,
        "title": spec.title,
        "seed": seed,
        "generator": GENERATOR_VERSION,
        "time_unit": "us",
        "bytes_unit": "B",
        "sample_schema": {
            "dtype": "float32",
            "channels": spec.channels,
            "points_per_channel": spec.points,
            "item_shape": [spec.channels, spec.points],
            "bytes_per_sample": int(bytes_per_sample),
        },
        "total_samples": spec.total_samples,
        "shards": shard_records,
        "consumption_order": consumption_order,
        "sample_index": sample_index,
        "queues": spec.queues,
        "gradient_buckets": [
            {"bucket_id": f"grad_bucket_{i}", "order": i, "params_bytes": int(nbytes)}
            for i, nbytes in enumerate(spec.bucket_bytes)
        ],
    }
    config = {
        "schema": CONFIG_SCHEMA,
        "scenario": spec.name,
        "title": spec.title,
        "seed": seed,
        "generator": GENERATOR_VERSION,
        "samples_per_step": spec.samples_per_step,
        "queue_depth_policy": "队列层级、容量与水位阈值完全由 manifest.queues 声明决定",
        "timing": spec.timing,
        "memory": spec.memory,
        "communication": {
            "engine": "fifo",
            "order": "ready_time_then_bucket_order",
            **spec.comm,
        },
        "attribution_policy": {
            "sample_wait": "步骤计划起点到样本实际出队时刻",
            "comm_join_wait": "反向区间结束到该步全部桶通信完成（含优化器前汇合）",
            "backpressure_overlap_rule": "样本等待窗口与背压暂停区间有交集即归因背压未及时恢复",
        },
        "interrupt": spec.interrupt or {"enabled": False},
    }
    script = _build_step_script(spec)
    script["seed"] = seed

    write_json(scenario_dir / "manifest.json", manifest)
    write_json(scenario_dir / "config.json", config)
    write_json(scenario_dir / "step_script.json", script)

    return {
        "scenario": spec.name,
        "seed": seed,
        "scenario_dir": f"scenarios/{spec.name}",
        "files": sorted(
            p.relative_to(scenario_dir).as_posix()
            for p in scenario_dir.rglob("*") if p.is_file()
        ),
    }


def generate_workspace(workspace: Path, *,
                       scenarios: list[str] | None = None,
                       master_seed: int = DEFAULT_MASTER_SEED) -> dict[str, Any]:
    """生成完整工作区；``scenarios`` 为 None 时生成全部内置场景。"""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    wanted = set(scenarios) if scenarios else {spec.name for spec in SCENARIO_SPECS}
    meta_scenarios = []
    for spec in SCENARIO_SPECS:
        if spec.name not in wanted:
            continue
        meta_scenarios.append(generate_scenario(workspace, spec, master_seed))
    meta = {
        "schema": "battery-workspace-generation/v1",
        "generator": GENERATOR_VERSION,
        "master_seed": int(master_seed),
        "deterministic": True,
        "note": "所有内容由固定种子确定性生成，不含时间戳；同种子重生成逐字节一致",
        "scenarios": meta_scenarios,
    }
    write_json(workspace / "generation_meta.json", meta)
    return meta


def byte_reproduction_check(workspace: Path,
                           master_seed: int = DEFAULT_MASTER_SEED) -> dict[str, Any]:
    """在 ``workspace/_byte_repro`` 下用相同种子再生成一次并逐文件比对。"""
    workspace = Path(workspace)
    twin_root = workspace / "_byte_repro"
    if twin_root.exists():
        for path in sorted(twin_root.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
    generate_workspace(twin_root, master_seed=master_seed)
    first = tree_sha256(workspace / "scenarios")
    second = tree_sha256(twin_root / "scenarios")
    meta_first = sha256_file(workspace / "generation_meta.json")
    meta_second = sha256_file(twin_root / "generation_meta.json")
    mismatches = []
    for rel in sorted(set(first) | set(second)):
        if first.get(rel) != second.get(rel):
            mismatches.append({"path": rel,
                               "first_sha256": first.get(rel),
                               "regenerated_sha256": second.get(rel)})
    return {
        "master_seed": int(master_seed),
        "compared_files": len(set(first) | set(second)),
        "meta_match": meta_first == meta_second,
        "match": not mismatches and meta_first == meta_second and first == second,
        "mismatches": mismatches,
        "first_tree_sha256": first,
        "regenerated_tree_sha256": second,
    }
