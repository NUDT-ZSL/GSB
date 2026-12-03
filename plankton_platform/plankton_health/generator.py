"""固定种子样本生成器。

产出节点清单、逐逻辑时刻探测记录、任务到达流、边界工况与内嵌通断真值。
所有随机性来自显式种子 ``config.SEED`` 派生的 NumPy 随机发生器，重复运行逐字节一致。
探测成败（failed）严格遵循确定性场景时刻表，随机只影响失败形态（超时/错误码）
与健康应答时延，因此内嵌真值可复现。
"""

from __future__ import annotations

import json
import os
from typing import Optional

import numpy as np

from . import config
from .models import BoundaryCase, NodeSpec, ParamChange, ProbeRecord, TaskArrival


# ---------------------------------------------------------------------------
# 确定性场景：每个节点的强制失败时刻、强制宕机区间与内嵌通断真值区间
# ---------------------------------------------------------------------------
def _scenarios() -> dict:
    return {
        # 偶发单次超时的健康节点：任何时刻都不应被降级
        "n01": {
            "forced_fail": {8},
            "down": set(),
            "force_timeout": {8},
            "truth": [],
        },
        # 间歇抖动：两次三连失败，应短暂降级后自动恢复，绝不摘除
        "n02": {
            "forced_fail": set(range(10, 14)) | set(range(20, 24)),
            "down": set(),
            "force_timeout": set(),  # 以错误码形态失败，由连败阈值驱动降级
            "force_error_code": set(range(10, 14)) | set(range(20, 24)),
            "truth": [
                {"start": 12, "end": 13, "state": config.DEGRADED},
                {"start": 22, "end": 23, "state": config.DEGRADED},
            ],
        },
        # 真故障：持续宕机后摘除，恢复后在摘除恢复边界之下回归
        "n03": {
            "forced_fail": set(range(14, 30)),
            "down": set(range(14, 30)),
            "force_timeout": set(range(14, 30)),
            "truth": [
                {"start": 16, "end": 17, "state": config.DEGRADED},
                {"start": 18, "end": 33, "state": config.REMOVED},
            ],
        },
        # 预算先于阈值耗尽：第 16 次探测后预算归零，被强制摘除（此时仅 4 连败）
        "n04": {
            "forced_fail": set(range(13, config.T_TOTAL + 1)),
            "down": set(range(13, config.T_TOTAL + 1)),
            "force_timeout": set(),
            "truth": [
                {"start": 15, "end": 15, "state": config.DEGRADED},
                {"start": 16, "end": config.T_TOTAL, "state": config.REMOVED},
            ],
            "forced_cause": config.CAUSE_BUDGET,
        },
        # 探测参数变更节点：t=20 起周期 2->1、超时预算 300->180，之后持续超时
        "n05": {
            "forced_fail": set(range(24, 37)),
            "down": set(range(24, 37)),
            "force_timeout": set(range(24, 37)),
            "truth": [
                {"start": 26, "end": 27, "state": config.DEGRADED},
                {"start": 28, "end": 40, "state": config.REMOVED},
            ],
        },
        # 超时占比驱动：隔次失败，占比越过 0.40 进入降级，从不摘除
        "n06": {
            "forced_fail": {6, 8, 10, 12, 14, 16},
            "down": set(),
            "force_timeout": {6, 8, 10, 12, 14, 16},
            "truth": [
                {"start": 10, "end": 19, "state": config.DEGRADED},
            ],
        },
    }


def build_nodes() -> list[NodeSpec]:
    scenarios = _scenarios()
    nodes = [
        NodeSpec("n01", tier=1, period=1, timeout_budget_ms=200,
                 probe_budget=config.T_TOTAL, scenario="n01"),
        NodeSpec("n02", tier=2, period=1, timeout_budget_ms=220,
                 probe_budget=config.T_TOTAL, scenario="n02"),
        NodeSpec("n03", tier=3, period=1, timeout_budget_ms=250,
                 probe_budget=config.T_TOTAL, scenario="n03"),
        NodeSpec("n04", tier=2, period=1, timeout_budget_ms=210,
                 probe_budget=16, scenario="n04"),
        NodeSpec("n05", tier=1, period=2, timeout_budget_ms=300,
                 probe_budget=config.T_TOTAL, scenario="n05",
                 param_changes=[ParamChange(20, new_period=1,
                                            new_timeout_budget_ms=180)]),
        NodeSpec("n06", tier=2, period=1, timeout_budget_ms=230,
                 probe_budget=config.T_TOTAL, scenario="n06"),
    ]
    assert {node.node_id for node in nodes} == set(scenarios)
    return nodes


def effective_params(node: NodeSpec, tick: int) -> tuple[int, int]:
    """返回某时刻生效的（探测周期, 超时预算 ms），处理参数变更。"""
    period = node.period
    budget = node.timeout_budget_ms
    for change in sorted(node.param_changes, key=lambda item: item.effective_tick):
        if tick >= change.effective_tick:
            period = change.new_period
            budget = change.new_timeout_budget_ms
    return period, budget


def _is_probe_tick(node: NodeSpec, tick: int, period: int) -> bool:
    changed = bool(node.param_changes) and tick >= node.param_changes[0].effective_tick
    if changed:
        return True  # 变更后周期为 1，逐时刻探测
    return tick % period == 0


def generate_probes(nodes: list[NodeSpec]) -> list[ProbeRecord]:
    scenarios = _scenarios()
    records: list[ProbeRecord] = []
    for node in nodes:
        rng = np.random.default_rng(config.SEED + sum(ord(ch) for ch in node.node_id))
        scenario = scenarios[node.scenario]
        used = 0
        for tick in range(1, config.T_TOTAL + 1):
            period, budget = effective_params(node, tick)
            probed = used < node.probe_budget and _is_probe_tick(node, tick, period)
            if not probed:
                records.append(ProbeRecord(node.node_id, tick, False, None, None,
                                           False, False, period, budget))
                continue
            used += 1
            forced_fail = tick in scenario["forced_fail"]
            if forced_fail:
                if tick in scenario.get("force_error_code", set()):
                    code = int(rng.choice([500, 503]))
                    latency = float(rng.uniform(budget * 0.6, budget * 0.95))
                    record = ProbeRecord(node.node_id, tick, True, code, latency,
                                         False, True, period, budget)
                elif tick in scenario["force_timeout"] or rng.random() < 0.5:
                    record = ProbeRecord(node.node_id, tick, True, None, None,
                                         True, True, period, budget)
                else:
                    code = int(rng.choice([500, 503]))
                    latency = float(rng.uniform(budget * 0.6, budget * 0.95))
                    record = ProbeRecord(node.node_id, tick, True, code, latency,
                                         False, True, period, budget)
            else:
                latency = float(rng.uniform(budget * 0.15, budget * 0.7))
                record = ProbeRecord(node.node_id, tick, True, 200, latency,
                                     False, False, period, budget)
            records.append(record)
    return records


def generate_tasks() -> list[TaskArrival]:
    rng = np.random.default_rng(config.SEED + 777)
    arrival_ticks = [4, 9, 14, 19, 23, 27, 30, 35, 39, 41]
    tasks = []
    for index, tick in enumerate(arrival_ticks):
        required = int(rng.integers(config.MIN_TIER, config.MAX_TIER + 1))
        tasks.append(TaskArrival(f"task-{index + 1:02d}", tick, required))
    return tasks


def build_boundary_cases() -> list[BoundaryCase]:
    # expected_states 与 fail_sequence 等长，period=1、窗口长度 6、阈值取 config
    return [
        BoundaryCase(
            "bc_exact_degrade",
            "5 个健康样本后恰好 3 连败进入降级，随后健康样本压回恢复边界",
            "synthetic",
            [False, False, False, False, False,
             True, True, True, False, False, False, False, False],
            [config.HEALTHY, config.HEALTHY, config.HEALTHY,
             config.HEALTHY, config.HEALTHY,
             config.HEALTHY, config.HEALTHY, config.DEGRADED,
             config.DEGRADED, config.DEGRADED, config.DEGRADED,
             config.DEGRADED, config.HEALTHY],
            "降级进入 streak=3；恢复需 streak<=1 且 ratio<=0.25",
        ),
        BoundaryCase(
            "bc_remove_then_recover",
            "5 连败触发摘除，恢复仅在摘除恢复边界之下发生",
            "synthetic",
            [False, False, False, False, False,
             True, True, True, True, True,
             False, False, False, False, False],
            [config.HEALTHY, config.HEALTHY, config.HEALTHY,
             config.HEALTHY, config.HEALTHY,
             config.HEALTHY, config.HEALTHY, config.DEGRADED,
             config.DEGRADED, config.REMOVED,
             config.REMOVED, config.REMOVED, config.REMOVED,
             config.REMOVED, config.HEALTHY],
            "摘除进入 streak=5；恢复需 streak<=1 且 ratio<=0.30",
        ),
        BoundaryCase(
            "bc_single_blip",
            "仅一次失败的健康节点不得被降级",
            "synthetic",
            [False, False, False, False, False, True, False, False, False, False],
            [config.HEALTHY] * 10,
            "单次超时占比与连败均未触及降级进入边界",
        ),
    ]


def ground_truth(nodes: list[NodeSpec]) -> dict:
    """把内嵌真值区间展开为逐节点逐时刻标签，并标注 n04 的预算摘除原因。"""
    scenarios = _scenarios()
    truth: dict[str, dict] = {}
    for node in nodes:
        labels = {tick: config.HEALTHY for tick in range(1, config.T_TOTAL + 1)}
        intervals = scenarios[node.scenario]["truth"]
        for interval in intervals:
            for tick in range(interval["start"], interval["end"] + 1):
                labels[tick] = interval["state"]
        entry = {"labels": labels, "intervals": intervals}
        if scenarios[node.scenario].get("forced_cause") == config.CAUSE_BUDGET:
            entry["forced_remove_tick"] = 16
            entry["forced_remove_cause"] = config.CAUSE_BUDGET
        truth[node.node_id] = entry
    return truth


def generate_and_save(out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    nodes = build_nodes()
    probes = generate_probes(nodes)
    tasks = generate_tasks()
    cases = build_boundary_cases()
    truth = ground_truth(nodes)

    payloads = {
        "nodes.json": [node.to_dict() for node in nodes],
        "probes.json": [record.to_dict() for record in probes],
        "tasks.json": [task.to_dict() for task in tasks],
        "boundary_cases.json": [case.to_dict() for case in cases],
        "ground_truth.json": {
            node_id: {
                "labels": {str(tick): state for tick, state in entry["labels"].items()},
                "intervals": entry["intervals"],
                **({"forced_remove_tick": entry["forced_remove_tick"],
                    "forced_remove_cause": entry["forced_remove_cause"]}
                   if "forced_remove_tick" in entry else {}),
            }
            for node_id, entry in truth.items()
        },
    }
    for filename, payload in payloads.items():
        with open(os.path.join(out_dir, filename), "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)

    manifest = {
        "seed": config.SEED,
        "numpy_version": np.__version__,
        "t_total": config.T_TOTAL,
        "window_period_multiple": config.WINDOW_PERIOD_MULTIPLE,
        "thresholds": config.hysteresis_bands(),
        "sample_sizes": {
            "nodes": len(nodes),
            "probe_records": len(probes),
            "probed_events": sum(1 for record in probes if record.probed),
            "timeout_events": sum(1 for record in probes if record.timed_out),
            "failed_events": sum(1 for record in probes if record.failed),
            "tasks": len(tasks),
            "boundary_cases": len(cases),
            "param_changes": sum(len(node.param_changes) for node in nodes),
        },
        "files": list(payloads.keys()),
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return manifest


def load_samples(out_dir: str):
    """从磁盘重新装载样本，供运行入口与测试使用。"""
    def _read(filename: str):
        with open(os.path.join(out_dir, filename), "r", encoding="utf-8") as handle:
            return json.load(handle)

    nodes = [node_from_dict_payload(item) for item in _read("nodes.json")]
    probes = [ProbeRecord(**item) for item in _read("probes.json")]
    tasks = [TaskArrival(**item) for item in _read("tasks.json")]
    cases = [BoundaryCase(**item) for item in _read("boundary_cases.json")]
    truth_raw = _read("ground_truth.json")
    manifest = _read("manifest.json")
    truth = {
        node_id: {
            "labels": {int(tick): state for tick, state in entry["labels"].items()},
            "intervals": entry["intervals"],
            **({"forced_remove_tick": entry["forced_remove_tick"],
                "forced_remove_cause": entry["forced_remove_cause"]}
               if "forced_remove_tick" in entry else {}),
        }
        for node_id, entry in truth_raw.items()
    }
    return nodes, probes, tasks, cases, truth, manifest


def node_from_dict_payload(data: dict) -> NodeSpec:
    from .models import node_from_dict

    return node_from_dict(data)
