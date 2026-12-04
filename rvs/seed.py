"""固定种子的多终端并发更新序列生成器。

生成的场景是一份“按逻辑时刻交错”的脚本：每个步骤记录逻辑时间、终端、
对象、终端手中持有的 ``resourceVersion`` 与完整配置内容。生成器同时用
一个与服务端语义一致的纯内存 CAS 模型推演每一步的预期裁决（含冲突后
自动“拉取最新版本并重试”的扩展请求），回放客户端把真实 HTTP 裁决与
预期逐条比对，从而保证同一随机种子下回放结果逐条一致。

种子只影响阈值数值与随机交错顺序；关键叙事节点（A 先写新阈值、B 用
旧版本覆盖被拒、B 重新拉取后重试成功、D 连续过期冲突后拉取）为固定
骨架，因此验收断言不依赖随机结果。
"""

from __future__ import annotations

import copy
import random
from typing import Any

from . import DEFAULT_SEED
from .catalog import (
    TERMINAL_RETRY_POLICY,
    TERMINALS,
    base_parameters,
    object_name,
)

RANDOM_PHASE_STEPS = 24


def build_config(object_id: str, vibration_value: float, temperature_value: float | None = None) -> dict[str, Any]:
    """构造一次完整的监测配置提交内容（整体替换，不做合并）。"""
    parameters = base_parameters(object_id)
    parameters["vibrationThreshold"]["value"] = round(float(vibration_value), 2)
    if temperature_value is not None:
        parameters["bearingTemperatureThreshold"]["value"] = round(float(temperature_value), 1)
    return {"name": object_name(object_id), "monitoringParameters": parameters}


class _ScenarioSimulation:
    """与 VersionStore 裁决语义一致的轻量模型，用于计算预期结果。"""

    def __init__(self, object_ids: list[str]) -> None:
        self.server_version: dict[str, int] = {oid: 1 for oid in object_ids}
        # 每个终端在每个对象上“当前手中持有”的版本（仅由自己的成功写入、
        # 重新拉取或成功重试推进）。
        self.held_version: dict[tuple[str, str], int] = {
            (terminal, oid): 1 for terminal in TERMINALS for oid in object_ids
        }

    def simulate_update(self, step: dict[str, Any]) -> dict[str, Any]:
        oid = step["objectId"]
        tid = step["terminalId"]
        carried = step["resourceVersion"]
        attempts: list[dict[str, Any]] = []
        current = self.server_version[oid]

        if carried == current:
            new_version = current + 1
            self.server_version[oid] = new_version
            self.held_version[(tid, oid)] = new_version
            attempts.append(
                {
                    "attempt": 0,
                    "kind": "primary",
                    "httpStatus": 200,
                    "submittedVersion": carried,
                    "currentVersionAtDecision": current,
                    "effectiveVersion": new_version,
                }
            )
        else:
            attempts.append(
                {
                    "attempt": 0,
                    "kind": "primary",
                    "httpStatus": 409,
                    "submittedVersion": carried,
                    "currentVersionAtDecision": current,
                    "effectiveVersion": current,
                }
            )
            if step.get("retryOnConflict"):
                # 客户端收到 409 后重新 GET 当前版本（无其他写入，版本不变），
                # 再用新版本提交同一内容 -> 必然成功并递增一。
                self.held_version[(tid, oid)] = current
                retry_version = current + 1
                self.server_version[oid] = retry_version
                self.held_version[(tid, oid)] = retry_version
                attempts.append(
                    {
                        "attempt": 1,
                        "kind": "retry",
                        "httpStatus": 200,
                        "submittedVersion": current,
                        "currentVersionAtDecision": current,
                        "effectiveVersion": retry_version,
                        "refetchVersion": current,
                    }
                )
            # 不重试时终端仍持有旧版本，held_version 保持 carried。

        return {"kind": "update", "attempts": attempts, "serverVersionAfter": self.server_version[oid]}

    def simulate_refetch(self, step: dict[str, Any]) -> dict[str, Any]:
        oid = step["objectId"]
        tid = step["terminalId"]
        current = self.server_version[oid]
        self.held_version[(tid, oid)] = current
        return {
            "kind": "refetch",
            "httpStatus": 200,
            "currentVersion": current,
            "serverVersionAfter": current,
        }


def generate_sequence(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """生成确定性回放脚本。相同 seed 与代码版本产出完全相同的 JSON。"""
    rng = random.Random(seed)
    object_ids = ["TURBINE-HL-01", "TURBINE-HL-02", "TURBINE-ZZ-03"]
    sim = _ScenarioSimulation(object_ids)
    steps: list[dict[str, Any]] = []

    def add_update(
        logical_time: float,
        terminal_id: str,
        object_id: str,
        carried_version: int,
        vibration_value: float,
        note: str,
        *,
        temperature_value: float | None = None,
        retry: bool | None = None,
    ) -> dict[str, Any]:
        step = {
            "seq": len(steps),
            "logicalTime": round(float(logical_time), 3),
            "kind": "update",
            "objectId": object_id,
            "terminalId": terminal_id,
            "resourceVersion": carried_version,
            "config": build_config(object_id, vibration_value, temperature_value),
            "retryOnConflict": TERMINAL_RETRY_POLICY[terminal_id] if retry is None else retry,
            "note": note,
        }
        step["expected"] = sim.simulate_update(step)
        steps.append(step)
        return step

    def add_refetch(logical_time: float, terminal_id: str, object_id: str, note: str) -> dict[str, Any]:
        step = {
            "seq": len(steps),
            "logicalTime": round(float(logical_time), 3),
            "kind": "refetch",
            "objectId": object_id,
            "terminalId": terminal_id,
            "resourceVersion": None,
            "config": None,
            "retryOnConflict": False,
            "note": note,
        }
        step["expected"] = sim.simulate_refetch(step)
        steps.append(step)
        return step

    o1, o2, o3 = object_ids

    # ---- 固定叙事骨架（验收主线） ---------------------------------------
    add_update(
        1.0, "terminal-A", o1, 1,
        round(4.6 + rng.random() * 0.8, 2),
        "终端A保存新的振动报警阈值（基线 v1 -> v2）",
        temperature_value=round(64.0 + rng.random() * 2.0, 1),
    )
    add_update(
        2.0, "terminal-B", o1, 1,
        round(3.8 + rng.random() * 0.6, 2),
        "终端B使用半小时前加载的 v1 整体覆盖 o1，被版本校验拦截（409）",
    )
    add_update(
        3.0, "terminal-C", o2, 1,
        round(4.9 + rng.random() * 0.7, 2),
        "终端C更新 2 号水轮机振动阈值（v1 -> v2）",
    )
    add_update(
        4.0, "terminal-A", o2, 1,
        round(4.2 + rng.random() * 0.7, 2),
        "终端A对 o2 携带旧 v1 提交 -> 409，拉取后重试成功（v2 -> v3）",
    )
    add_update(
        5.0, "terminal-D", o3, 1,
        round(5.4 + rng.random() * 0.8, 2),
        "终端D更新 3 号水轮机（v1 -> v2，D 不自动重试）",
    )
    add_update(
        6.0, "terminal-B", o3, 1,
        round(4.7 + rng.random() * 0.6, 2),
        "终端B对 o3 旧版本提交 -> 409，拉取后重试成功（v2 -> v3）",
    )
    add_update(
        7.0, "terminal-D", o3, 2,
        round(5.0 + rng.random() * 0.6, 2),
        "终端D仍持自己的 v2 视图，但 o3 已被 B 推进到 v3 -> 409 且不重试",
    )
    add_refetch(8.0, "terminal-D", o3, "终端D重新拉取 o3 当前版本 v3")
    add_update(
        9.0, "terminal-D", o3, 3,
        round(5.6 + rng.random() * 0.7, 2),
        "终端D用最新 v3 提交 -> 成功 v4，o3 最终内容为 D 的提交",
    )
    add_update(
        10.0, "terminal-D", o1, 1,
        round(4.1 + rng.random() * 0.5, 2),
        "终端D对 o1 使用更早的 v1 覆盖 -> 409（冲突审计第 1 条）",
    )
    add_update(
        11.0, "terminal-D", o1, 1,
        round(4.0 + rng.random() * 0.5, 2),
        "终端D未刷新再次用 v1 覆盖 o1 -> 连续第 2 次 409（审计完整保留序列）",
    )
    add_refetch(12.0, "terminal-D", o1, "终端D重新拉取 o1 当前版本 v3")
    add_update(
        13.0, "terminal-D", o1, 3,
        round(4.9 + rng.random() * 0.6, 2),
        "终端D用 v3 重试 o1 -> 成功 v4，o1 最终内容为 D 的提交",
        temperature_value=round(66.0 + rng.random() * 2.0, 1),
    )

    # ---- 固定种子随机交错阶段 -------------------------------------------
    clock = 13.0
    for index in range(RANDOM_PHASE_STEPS):
        clock += round(rng.uniform(0.4, 1.6), 3)
        oid = rng.choice(object_ids)
        tid = rng.choice(TERMINALS)
        roll = rng.random()
        if roll < 0.22:
            add_refetch(clock, tid, oid, f"随机交错 #{index + 1}：{tid} 拉取 {oid} 最新版本")
        else:
            carried = sim.held_version[(tid, oid)]
            value = round(rng.uniform(3.6, 6.4), 2)
            note = (
                f"随机交错 #{index + 1}：{tid} 对 {oid} 提交"
                f"（携带 v{carried}，策略={'冲突后重试' if TERMINAL_RETRY_POLICY[tid] else '不重试'}）"
            )
            add_update(clock, tid, oid, carried, value, note)

    sequence = {
        "seed": seed,
        "generator": "rvs.seed.generate_sequence",
        "logicalOrder": "steps 按 logicalTime 升序即回放执行顺序（串行发送保证逐条可复现）",
        "terminals": list(TERMINALS),
        "terminalRetryPolicy": dict(TERMINAL_RETRY_POLICY),
        "objectIds": object_ids,
        "stepCount": len(steps),
        "steps": steps,
    }
    return sequence


def sequence_verdict_signature(sequence: dict[str, Any]) -> list[dict[str, Any]]:
    """从脚本预期中提取稳定的裁决指纹（用于两次生成/回放一致性比对）。"""
    signature: list[dict[str, Any]] = []
    for step in sequence["steps"]:
        expected = step["expected"]
        if expected["kind"] == "refetch":
            signature.append(
                {
                    "stepSeq": step["seq"],
                    "kind": "refetch",
                    "httpStatus": expected["httpStatus"],
                    "version": expected["currentVersion"],
                }
            )
        else:
            for attempt in expected["attempts"]:
                signature.append(
                    {
                        "stepSeq": step["seq"],
                        "attempt": attempt["attempt"],
                        "kind": attempt["kind"],
                        "httpStatus": attempt["httpStatus"],
                        "submittedVersion": attempt["submittedVersion"],
                        "currentVersion": attempt["currentVersionAtDecision"],
                        "effectiveVersion": attempt["effectiveVersion"],
                    }
                )
    return signature


def clone_sequence(sequence: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(sequence)
