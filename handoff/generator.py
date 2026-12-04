"""固定种子的确定性交接动作与失败注入生成器。

同一种子反复生成的三个工作区文件内容完全一致，供重复复现核对：
  actions.json    交接动作清单（多条容器状态变更声明归并为一个动作）
  ledger.json     容器位置台账（容器状态 + 样本当前归属）
  injections.json 失败注入配置（动作编号 + 阶段 + 失败类型）

生成分两步：先由种子确定性产出原始动作，再按内核裁决语义独立模拟落账，
保证后续动作引用的样本归属与内核/参考实现的真实执行结果一致。
"""

from __future__ import annotations

import json
import os
import random
from typing import Optional

from .models import (
    EVENT_TYPE_STATE,
    EVENT_TYPE_TRANSFER,
    FAILURE_CRASH,
    FAILURE_ERROR,
    FAILURE_SEQ_GAP,
    STAGE_EVENT_PUBLISH,
    STAGE_STAGE,
    STAGE_STATE_COMMIT,
)

DEFAULT_SEED = 42
DEFAULT_CONTAINERS = 8
DEFAULT_SAMPLES = 24
DEFAULT_ACTIONS = 18

CONTAINER_STATES = ("IDLE", "RECEIVING", "PROCESSING", "ARCHIVED")

# 特殊动作槽位（0 基），保证与种子无关的确定性边界用例
SLOT_INVALID = 2       # 引用台账中不存在的容器 -> 整动作无效
SLOT_STALE = 5         # 样本归属已变化 -> 暂存校验失败回滚
SLOT_DUPLICATE = 8     # 同一动作内同容器重复声明 -> 最后一次意图生效
SLOT_STAGE_CRASH = 3
SLOT_STATE_CRASH = 7
SLOT_EVENT_CRASH = 11
SLOT_SEQUENCE = 14
SLOT_STAGE_ERROR = 16


def _cid(index: int) -> str:
    return f"C{index + 1:02d}"


def _aid(index: int) -> str:
    return f"A{index + 1:02d}"


def _sid(index: int) -> str:
    return f"S{index + 1:02d}"


def default_injections() -> list[dict[str, str]]:
    """默认注入覆盖暂存中断、两类部分提交、序号异常与可恢复错误。"""
    return [
        {"action_id": _aid(SLOT_STAGE_CRASH), "stage": STAGE_STAGE,
         "failure_type": FAILURE_CRASH},
        {"action_id": _aid(SLOT_STATE_CRASH), "stage": STAGE_STATE_COMMIT,
         "failure_type": FAILURE_CRASH},
        {"action_id": _aid(SLOT_EVENT_CRASH), "stage": STAGE_EVENT_PUBLISH,
         "failure_type": FAILURE_CRASH},
        {"action_id": _aid(SLOT_SEQUENCE), "stage": STAGE_EVENT_PUBLISH,
         "failure_type": FAILURE_SEQ_GAP},
        {"action_id": _aid(SLOT_STAGE_ERROR), "stage": STAGE_STAGE,
         "failure_type": FAILURE_ERROR},
    ]


def _state_only_decl(rng: random.Random, seq: int, target: str) -> dict:
    return {
        "seq": seq,
        "container_id": target,
        "target_state": rng.choice(CONTAINER_STATES),
        "barcode": None,
        "from_container": None,
        "to_container": None,
        "event_type": EVENT_TYPE_STATE,
    }


def _transfer_decl(seq: int, target: str, barcode: str,
                   source: str) -> dict:
    return {
        "seq": seq,
        "container_id": target,
        "target_state": "RECEIVING",
        "barcode": barcode,
        "from_container": source,
        "to_container": target,
        "event_type": EVENT_TYPE_TRANSFER,
    }


def _pick_sample(sample_loc: dict[str, str], pointer: int,
                 target: str, sample_count: int) -> tuple[Optional[str], int]:
    """轮询挑选一个不在目标容器的样本，保证声明来源与当前归属一致。"""
    for offset in range(sample_count):
        index = (pointer + offset) % sample_count
        barcode = _sid(index)
        if sample_loc[barcode] != target:
            return barcode, (index + 1) % sample_count
    return None, pointer


def surviving_declarations(action: dict) -> list[dict]:
    """同动作内同容器重复声明，按声明顺序保留最后一次意图。"""
    latest: dict[str, dict] = {}
    for decl in action["declarations"]:
        latest[decl["container_id"]] = decl
    return list(latest.values())


def build_raw_actions(rng: random.Random, container_count: int,
                      sample_count: int, action_count: int) -> list[dict]:
    """仅依据种子与当前模拟归属确定性生成原始动作声明。"""
    sample_loc = {
        _sid(i): _cid(i % container_count) for i in range(sample_count)
    }
    pointer = 0
    actions: list[dict] = []

    for index in range(action_count):
        if index == SLOT_INVALID:
            target = _cid(rng.randrange(container_count))
            barcode, pointer = _pick_sample(
                sample_loc, pointer, target, sample_count)
            declarations = [_transfer_decl(
                1, target, barcode, sample_loc[barcode])]
            declarations.append({
                "seq": 2,
                "container_id": "C99",
                "target_state": "RECEIVING",
                "barcode": None,
                "from_container": None,
                "to_container": None,
                "event_type": EVENT_TYPE_STATE,
            })
        elif index == SLOT_STALE:
            target = _cid(rng.randrange(1, container_count))
            # S01 已被先前动作迁移，这里故意写其初始容器作为过期来源
            declarations = [_transfer_decl(1, target, "S01", "C01")]
        elif index == SLOT_DUPLICATE:
            target = _cid(rng.randrange(container_count))
            first_barcode, pointer = _pick_sample(
                sample_loc, pointer, target, sample_count)
            first = _transfer_decl(
                1, target, first_barcode, sample_loc[first_barcode])
            second_barcode, pointer = _pick_sample(
                sample_loc, pointer, target, sample_count)
            if second_barcode is None:
                second = _state_only_decl(rng, 2, target)
            else:
                second = _transfer_decl(
                    2, target, second_barcode, sample_loc[second_barcode])
            declarations = [first, second]
        else:
            decl_count = 1 + rng.randrange(3)  # 1..3 条声明
            targets = rng.sample(
                range(container_count), min(decl_count, container_count))
            declarations = []
            for seq, t_index in enumerate(targets, start=1):
                target = _cid(t_index)
                if rng.random() < 0.85:
                    barcode, pointer = _pick_sample(
                        sample_loc, pointer, target, sample_count)
                    if barcode is None:
                        declarations.append(
                            _state_only_decl(rng, seq, target))
                    else:
                        declarations.append(_transfer_decl(
                            seq, target, barcode, sample_loc[barcode]))
                else:
                    declarations.append(
                        _state_only_decl(rng, seq, target))
            if index == SLOT_SEQUENCE and len(declarations) < 2:
                used = {d["container_id"] for d in declarations}
                spare = next(_cid(i) for i in range(container_count)
                             if _cid(i) not in used)
                barcode, pointer = _pick_sample(
                    sample_loc, pointer, spare, sample_count)
                if barcode is None:
                    declarations.append(
                        _state_only_decl(rng, len(declarations) + 1, spare))
                else:
                    declarations.append(_transfer_decl(
                        len(declarations) + 1, spare, barcode,
                        sample_loc[barcode]))

        action = {"action_id": _aid(index), "declarations": declarations}
        # 与内核模拟同步推进归属，保证后续动作不会引用过期来源
        _simulate_apply(index, action, sample_loc)
        actions.append(action)
    return actions


def _simulate_apply(index: int, action: dict,
                    sample_loc: dict[str, str]) -> None:
    if index == SLOT_INVALID or index == SLOT_STALE:
        return  # 无效动作 / 校验回滚：不落账
    if index == SLOT_EVENT_CRASH:
        return  # 事件先行、状态缺失：恢复回退，不落账
    for decl in surviving_declarations(action):
        if decl.get("barcode"):
            sample_loc[decl["barcode"]] = decl["container_id"]


def generate(seed: int = DEFAULT_SEED,
             container_count: int = DEFAULT_CONTAINERS,
             sample_count: int = DEFAULT_SAMPLES,
             action_count: int = DEFAULT_ACTIONS,
             injections: Optional[list[dict[str, str]]] = None
             ) -> tuple[dict, dict, dict]:
    """生成 (动作清单, 容器台账, 注入配置)，全部由随机种子确定性决定。"""
    rng = random.Random(seed)
    actions = build_raw_actions(
        rng, container_count, sample_count, action_count)

    ledger = {
        "seed": seed,
        "containers": [
            {"container_id": _cid(i), "state": "IDLE"}
            for i in range(container_count)
        ],
        "samples": [
            {"barcode": _sid(i),
             "container_id": _cid(i % container_count)}
            for i in range(sample_count)
        ],
    }
    injection_config = {
        "seed": seed,
        "injections": injections if injections is not None
        else default_injections(),
    }
    return ({"seed": seed, "actions": actions}, ledger, injection_config)


def write_workspace(output_dir: str, seed: int = DEFAULT_SEED,
                    **kwargs) -> dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    actions_doc, ledger, injection_config = generate(seed=seed, **kwargs)
    paths = {
        "actions": os.path.join(output_dir, "actions.json"),
        "ledger": os.path.join(output_dir, "ledger.json"),
        "injections": os.path.join(output_dir, "injections.json"),
    }
    docs = {"actions": actions_doc, "ledger": ledger,
            "injections": injection_config}
    for key, path in paths.items():
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(docs[key], handle, ensure_ascii=False,
                      indent=2, sort_keys=True)
            handle.write("\n")
    return paths

