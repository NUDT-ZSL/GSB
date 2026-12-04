"""固定种子的射电观测分片、GPU 资源声明与抢占事件生成器。

同一种子多次运行生成的文件逐字节一致（不读取时钟、不使用系统随机源）。
"""

import os

from .constants import EVENT_FAILURE, EVENT_PREEMPTION, INPUT_VERSION
from .io_utils import write_json


class DeterministicRandom:
    """基于 LCG 的确定性伪随机数（与平台无关，无系统熵）。"""

    def __init__(self, seed):
        self.seed = int(seed) & 0xFFFFFFFF
        self._state = self.seed or 1

    def next_int(self, low, high):
        """返回闭区间 [low, high] 内的整数。"""
        self._state = (self._state * 1103515245 + 12345) & 0x7FFFFFFF
        span = high - low + 1
        return low + (self._state % span)


def _build_valid_shards(rng):
    layer_count = rng.next_int(3, 4)
    shards = []
    layer_of = {}
    sequence = 0
    for layer in range(layer_count):
        count = rng.next_int(2, 3)
        for _ in range(count):
            shard_id = f"S{sequence:03d}"
            if layer == 0:
                deps = []
            else:
                parent_layer = layer - 1
                candidates = [sid for sid, ly in layer_of.items() if ly == parent_layer]
                dep_count = rng.next_int(1, min(2, len(candidates)))
                chosen = []
                pool = list(candidates)
                while len(chosen) < dep_count and pool:
                    index = rng.next_int(0, len(pool) - 1)
                    chosen.append(pool.pop(index))
                deps = sorted(chosen)
            shards.append(
                {
                    "shard_id": shard_id,
                    "deps": deps,
                    "data_units": rng.next_int(20, 100),
                    "priority": rng.next_int(1, 9),
                    "iterations": rng.next_int(8, 14),
                    "gpu_demand": rng.next_int(1, 4),
                    "layer_hint": layer,
                }
            )
            layer_of[shard_id] = layer
            sequence += 1
    return shards, layer_of


def _build_invalid_shards(rng, sequence):
    """构造自依赖与二节点成环两类非法分片，便于循环告警测试。"""
    first = f"S{sequence:03d}"
    second = f"S{sequence + 1:03d}"
    common = lambda sid: {
        "shard_id": sid,
        "data_units": rng.next_int(20, 100),
        "priority": rng.next_int(1, 9),
        "iterations": rng.next_int(8, 14),
        "gpu_demand": rng.next_int(1, 4),
        "layer_hint": -1,
    }
    invalid = [
        {
            **common(first),
            # first -> first 自依赖；first <-> second 成环。
            "deps": [first, second],
        },
        {
            **common(second),
            "deps": [first],
        },
    ]
    return invalid


def _build_shards(seed):
    rng = DeterministicRandom(seed * 7 + 11)
    shards, layer_of = _build_valid_shards(rng)
    invalid = _build_invalid_shards(rng, len(shards))
    return shards + invalid, layer_of


def _build_resources(seed, shards, layer_of):
    rng = DeterministicRandom(seed * 13 + 17)
    max_demand = max(shard["gpu_demand"] for shard in shards)
    total_gpu = max_demand + rng.next_int(5, 8)
    nodes = [f"gpu-node-{index:02d}" for index in range(total_gpu)]
    total_iteration_size = sum(
        (shard["iterations"] // 2 + 1) for shard in shards if shard["layer_hint"] >= 0
    )
    storage_quota = max(4, int(total_iteration_size * 0.7))
    return {
        "version": INPUT_VERSION,
        "total_gpu": total_gpu,
        "warning_threshold": 0.8,
        "nodes": nodes,
        "checkpoint_interval": 2,
        "checkpoint_size": 1,
        "storage_quota_units": storage_quota,
        "itertime_per_unit": 1,
    }


def _select_targets(layer_of):
    layer_one = sorted(sid for sid, layer in layer_of.items() if layer == 1)
    target = layer_one[0] if layer_one else sorted(layer_of)[0]
    return target


def _build_events(seed, shards, layer_of, scenario):
    scenario_index = SCENARIOS.index(scenario)
    rng = DeterministicRandom(seed * 17 + scenario_index * 31 + 23)
    target = _select_targets(layer_of)
    iterations = next(shard["iterations"] for shard in shards if shard["shard_id"] == target)
    events = []
    if scenario == "normal":
        return events
    first_at = max(2, iterations // 2)
    events.append(
        {
            "event_id": "E001",
            "shard_id": target,
            "kind": EVENT_PREEMPTION,
            "iteration": first_at,
            "node": "gpu-node-03",
        }
    )
    if scenario == "double_preempt":
        second_attempt_at = rng.next_int(2, max(2, iterations - first_at))
        events.append(
            {
                "event_id": "E002",
                "shard_id": target,
                "kind": EVENT_FAILURE,
                "iteration": first_at + second_attempt_at,
                "node": "gpu-node-01",
            }
        )
    return events


SCENARIOS = ("normal", "preempt_mid", "double_preempt")


def generate_workspace(root_dir, seed=20261205, scenarios=SCENARIOS):
    """在 root_dir 下按场景子目录生成全部输入文件。"""
    written = []
    for scenario in scenarios:
        shards, layer_of = _build_shards(seed)
        resources = _build_resources(seed, shards, layer_of)
        events = _build_events(seed, shards, layer_of, scenario)
        scenario_dir = os.path.join(root_dir, scenario)
        shard_path = os.path.join(scenario_dir, "shards.json")
        resource_path = os.path.join(scenario_dir, "resources.json")
        event_path = os.path.join(scenario_dir, "events.json")
        write_json(
            shard_path,
            {
                "version": INPUT_VERSION,
                "seed": seed,
                "scenario": scenario,
                "shards": shards,
            },
        )
        write_json(resource_path, resources)
        write_json(event_path, {"version": INPUT_VERSION, "events": events})
        written.extend([shard_path, resource_path, event_path])
    return written
