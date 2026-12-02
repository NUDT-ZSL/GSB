"""内置确定性对局样本生成器：固定种子产出可复现的输入事件与机关条件表。

样本拓扑覆盖：
- 线索依赖冲突：线索 c2 同时要求互斥机关 m2 与 m3，永远无法达成（线索链断裂样本）；
- 条件互斥：m2 与 m3 的条件各自排除对方，同帧触发时按机关编号升序确定性裁决；
- 复位与再触发交织：m2 触发后被复位、再次触发；m3 在 m2 复位后才有机会触发；
- 人工注入状态分歧：在指定帧强制改写某机关状态，模拟服务端重演分歧。
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List

from .model import (
    OP_HOLD,
    OP_RESET,
    OP_TRIGGER,
    Clue,
    ConditionTable,
    InputEvent,
    Mechanism,
)

DEFAULT_SEED = 42
DEFAULT_FRAME_MS = 100
DEFAULT_FRAME_COUNT = 60
DEFAULT_SNAPSHOT_INTERVAL = 10


@dataclass
class SampleCase:
    seed: int
    frame_ms: int
    frame_count: int
    snapshot_interval: int
    events: List[InputEvent]
    table: ConditionTable            # 基准条件表（rev1）
    revised_table: ConditionTable    # 局部修订后的条件表（rev2）
    revised_mech_ids: List[int]
    injections: Dict[int, Dict[int, str]]  # 帧 -> {机关编号: 强制状态}


def _build_table(version: str, m2_condition) -> ConditionTable:
    mechanisms = {
        0: Mechanism(0, ("const", True)),
        1: Mechanism(1, ("mech", 0, "active")),
        2: Mechanism(2, m2_condition),
        3: Mechanism(3, ("and", ("mech", 1, "active"), ("not", ("mech", 2, "active")))),
        4: Mechanism(4, ("or", ("mech", 2, "active"), ("clue", 1))),
        5: Mechanism(5, ("and", ("mech", 4, "active"), ("not", ("clue", 2)))),
    }
    clues = {
        0: Clue(0, requires_mechs=(0,)),
        1: Clue(1, requires_mechs=(1,), requires_clues=(0,)),
        2: Clue(2, requires_mechs=(2, 3)),  # 依赖冲突：m2 与 m3 互斥，c2 不可达
        3: Clue(3, requires_mechs=(5,), requires_clues=(1,)),
    }
    return ConditionTable(version=version, mechanisms=mechanisms, clues=clues)


def generate_sample(
    seed: int = DEFAULT_SEED,
    frame_ms: int = DEFAULT_FRAME_MS,
    frame_count: int = DEFAULT_FRAME_COUNT,
    snapshot_interval: int = DEFAULT_SNAPSHOT_INTERVAL,
) -> SampleCase:
    rng = random.Random(seed)

    def ts(frame: int) -> int:
        return frame * frame_ms + rng.randint(0, frame_ms // 2 - 1)

    # (帧, 操作, 目标机关)：正常事件，时间戳由种子加抖动
    plan = [
        (2, OP_TRIGGER, 0),
        (5, OP_TRIGGER, 1),
        (9, OP_TRIGGER, 2),
        (9, OP_TRIGGER, 3),   # 与 m2 同帧触发：互斥裁决
        (12, OP_TRIGGER, 0),  # 保持期重复触发（噪声）
        (15, OP_RESET, 2),    # 复位
        (18, OP_TRIGGER, 3),  # m2 已复位，m3 得以触发
        (22, OP_RESET, 3),
        (24, OP_TRIGGER, 2),  # 复位后再触发
        (27, OP_TRIGGER, 4),
        (32, OP_TRIGGER, 5),
        (40, OP_TRIGGER, 1),  # 噪声
    ]
    events: List[InputEvent] = []
    seq = 0
    for frame, op, target in plan:
        events.append(InputEvent(seq=seq, timestamp=ts(frame), op=op, target=target))
        seq += 1

    # 异常事件：缺失 / 回退 / 重复时间戳，全部应被推断到前一有效时间戳所在帧
    last_ts = events[-1].timestamp
    events.append(InputEvent(seq=seq, timestamp=None, op=OP_HOLD, target=1))
    seq += 1
    events.append(InputEvent(seq=seq, timestamp=ts(5), op=OP_TRIGGER, target=0))
    seq += 1
    events.append(InputEvent(seq=seq, timestamp=last_ts, op=OP_HOLD, target=2))
    seq += 1

    table = _build_table(
        "rev1", ("and", ("mech", 1, "active"), ("not", ("mech", 3, "active")))
    )
    # 局部修订：m2 条件去掉对 m3 的互斥条款
    revised_table = _build_table("rev2", ("mech", 1, "active"))
    revised_mech_ids = [2]

    # 人工注入状态分歧：第 30 帧强制 m4 复位，模拟服务端重演分歧
    injections = {30: {4: "reset"}}

    return SampleCase(
        seed=seed,
        frame_ms=frame_ms,
        frame_count=frame_count,
        snapshot_interval=snapshot_interval,
        events=events,
        table=table,
        revised_table=revised_table,
        revised_mech_ids=revised_mech_ids,
        injections=injections,
    )
