"""固定种子确定性样本生成器。

生成的 samples/generated 工程内置：
- 条件互斥：M02/M03 共享 C_CODE 且互相要求对方保持 untriggered，升序 tie-break 下 M02 先触发；
- 复位吞没：M01 拾取钥匙后触发、进入暗室时一次性复位，M05 依赖 M01 活跃而永远点不亮；
- 多前置：C_MASTER 聚合 C_CODE/C_RUNE/C_LAMP_CLUE/C_TWIN 四条前置；
- 动画错序：M02 动画先于触发、M01 复位后灯光段不收敛、M06 同机关两段触发动画冲突；
- 稳定停机 + 纯缺失前置链：M07->M08->C_GHOST_CLUE。
种子只影响不改变迁移结论的动画时长/错锚偏移量级，保证同种子逐字节复现。
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from . import __version__

DEFAULT_SEED = 20261203


def _dump(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def build_project(seed: int = DEFAULT_SEED) -> dict[str, dict[str, Any]]:
    rng = random.Random(seed)
    glow_duration = rng.choice([5, 6, 7])
    early_start = 4 - rng.choice([1, 2])
    conflict_start = 5 + rng.choice([1, 2])

    scenes_doc = {
        "version": 1,
        "seed": seed,
        "description": "密室演示工程：侧厅钥匙-暗室灯复位吞没 + 双盘条件互斥 + 动画错序",
        "scenes": [
            {"id": "hall", "name": "门厅", "objects": ["notice_board", "door_side", "door_dark"]},
            {"id": "side_hall", "name": "侧厅", "objects": ["side_key", "counter_device", "door_back_side"]},
            {"id": "dark_room", "name": "暗室", "objects": ["dark_lamp", "wall_rune", "door_back_dark"]},
        ],
        "adjacency": [["hall", "side_hall"], ["hall", "dark_room"]],
    }

    clues_doc = {
        "version": 1,
        "seed": seed,
        "initial_held": [],
        "clues": [
            {"id": "C_KEY", "name": "侧厅铜钥匙", "prerequisites": []},
            {"id": "C_CODE", "name": "门厅口诀纸条", "prerequisites": []},
            {"id": "C_RUNE", "name": "壁画拓片", "prerequisites": ["C_CODE"]},
            {"id": "C_LAMP_CLUE", "name": "灯中关键线索", "prerequisites": []},
            {"id": "C_TWIN", "name": "双盘密文", "prerequisites": []},
            {"id": "C_GHOST", "name": "无人持有过的残页", "prerequisites": []},
            {"id": "C_GHOST_CLUE", "name": "空机关宝箱线索", "prerequisites": []},
            {
                "id": "C_MASTER",
                "name": "密室真相总线索",
                "unlock_mode": "prereq",
                "prerequisites": ["C_CODE", "C_RUNE", "C_LAMP_CLUE", "C_TWIN"],
            },
        ],
    }

    mechanisms_doc = {
        "version": 1,
        "seed": seed,
        "mechanisms": [
            {
                "id": "M01",
                "name": "侧厅配重连锁",
                "scene": "side_hall",
                "trigger": {"op": "all", "conds": [
                    {"op": "clue", "clue": "C_KEY", "held": True},
                    {"op": "scene", "scene": "side_hall"},
                ]},
                "reset": {"once": True, "when": {"op": "scene", "scene": "dark_room"}},
                "grants": [],
                "animation": {
                    "track": "ANIM_M01",
                    "segments": [
                        {"id": "A_M01_ON", "name": "配重启动灯", "role": "activate",
                         "anchor": "migration", "maps_to": "triggered", "offset_steps": 0, "duration_steps": 1},
                        {"id": "A_M01_GLOW", "name": "复位后仍播放的触发灯光", "role": "sustain",
                         "anchor": "migration", "maps_to": "triggered", "offset_steps": 0,
                         "duration_steps": glow_duration, "loop": True, "stop_at_reset": False},
                        {"id": "A_M01_OFF", "name": "配重复位收束", "role": "stop",
                         "anchor": "migration", "maps_to": "reset", "offset_steps": 0, "duration_steps": 1},
                    ],
                },
            },
            {
                "id": "M02",
                "name": "左盘枢机（互斥胜方）",
                "scene": "hall",
                "trigger": {"op": "all", "conds": [
                    {"op": "clue", "clue": "C_CODE", "held": True},
                    {"op": "mech", "mech": "M03", "states": ["untriggered"]},
                ]},
                "grants": [],
                "animation": {
                    "track": "ANIM_M02",
                    "segments": [
                        {"id": "A_M02_EARLY", "name": "抢跑的左盘动画", "role": "activate",
                         "anchor": "step", "start_step": early_start, "duration_steps": 2},
                        {"id": "A_M02_ON", "name": "左盘触发动画", "role": "activate",
                         "anchor": "migration", "maps_to": "triggered", "offset_steps": 0, "duration_steps": 1},
                    ],
                },
            },
            {
                "id": "M03",
                "name": "右盘枢机（互斥负方）",
                "scene": "hall",
                "trigger": {"op": "all", "conds": [
                    {"op": "clue", "clue": "C_CODE", "held": True},
                    {"op": "mech", "mech": "M02", "states": ["untriggered"]},
                ]},
                "grants": [],
            },
            {
                "id": "M04",
                "name": "双盘闸门",
                "scene": "hall",
                "trigger": {"op": "all", "conds": [
                    {"op": "mech", "mech": "M02", "states": ["triggered", "held"]},
                    {"op": "mech", "mech": "M03", "states": ["triggered", "held"]},
                ]},
                "grants": ["C_TWIN"],
            },
            {
                "id": "M05",
                "name": "暗室引魂灯（关键线索来源）",
                "scene": "dark_room",
                "trigger": {"op": "all", "conds": [
                    {"op": "scene", "scene": "dark_room"},
                    {"op": "mech", "mech": "M01", "states": ["triggered", "held"]},
                ]},
                "grants": ["C_LAMP_CLUE"],
                "animation": {
                    "track": "ANIM_M05",
                    "segments": [
                        {"id": "A_M05_LAMP", "name": "引魂灯点亮动画", "role": "activate",
                         "anchor": "migration", "maps_to": "triggered", "offset_steps": 0, "duration_steps": 2},
                    ],
                },
            },
            {
                "id": "M06",
                "name": "壁画机关",
                "scene": "dark_room",
                "trigger": {"op": "all", "conds": [
                    {"op": "scene", "scene": "dark_room"},
                    {"op": "clue", "clue": "C_CODE", "held": True},
                ]},
                "grants": ["C_RUNE"],
                "animation": {
                    "track": "ANIM_M06",
                    "segments": [
                        {"id": "A_M06_A", "name": "壁画动画正段", "role": "activate",
                         "anchor": "migration", "maps_to": "triggered", "offset_steps": 0, "duration_steps": 1},
                        {"id": "A_M06_B", "name": "壁画动画错锚段", "role": "activate",
                         "anchor": "step", "start_step": conflict_start, "duration_steps": 1},
                    ],
                },
            },
            {
                "id": "M07",
                "name": "未供能机关",
                "scene": "dark_room",
                "trigger": {"op": "clue", "clue": "C_GHOST", "held": True},
                "grants": [],
            },
            {
                "id": "M08",
                "name": "幽灵宝箱机关",
                "scene": "dark_room",
                "trigger": {"op": "mech", "mech": "M07", "states": ["triggered", "held"]},
                "grants": ["C_GHOST_CLUE"],
            },
        ],
    }

    events_doc = {
        "version": 1,
        "seed": seed,
        "events": [
            {"step": 1, "id": "E01", "type": "move", "scene": "side_hall",
             "from_scene": "hall", "to_scene": "side_hall", "target": "door_back_side",
             "note": "从门厅进入侧厅"},
            {"step": 2, "id": "E02", "type": "pickup", "scene": "side_hall",
             "target": "side_key", "clue": "C_KEY", "note": "拾取侧厅铜钥匙"},
            {"step": 3, "id": "E03", "type": "move", "scene": "hall",
             "from_scene": "side_hall", "to_scene": "hall", "target": "door_back_side",
             "note": "持钥匙返回门厅"},
            {"step": 4, "id": "E04", "type": "inspect", "scene": "hall",
             "target": "notice_board", "clue": "C_CODE", "note": "查看公告栏取得口诀，双盘同时满足"},
            {"step": 5, "id": "E05", "type": "move", "scene": "dark_room",
             "from_scene": "hall", "to_scene": "dark_room", "target": "door_dark",
             "note": "先持钥匙进入暗室：M01 复位与 M05 触发同刻竞争"},
            {"step": 6, "id": "E06", "type": "operate", "scene": "dark_room",
             "target": "dark_lamp", "note": "尝试点亮引魂灯，灯无反应"},
            {"step": 7, "id": "E07", "type": "inspect", "scene": "dark_room",
             "target": "wall_rune", "note": "查看壁画"},
            {"step": 8, "id": "E08", "type": "move", "scene": "hall",
             "from_scene": "dark_room", "to_scene": "hall", "target": "door_back_dark",
             "note": "离开暗室"},
        ],
    }

    adjustments_doc = {
        "version": 1,
        "seed": seed,
        "description": "局部调整序列：移除 M01 复位、解除 M03 互斥负条件、为 C_TWIN 增加壁画前置",
        "adjustments": [
            {"op": "set_reset", "mech": "M01", "reset": None,
             "note": "移除侧厅配重进入暗室即一次性复位的规则"},
            {"op": "set_trigger", "mech": "M03",
             "trigger": {"op": "all", "conds": [
                 {"op": "clue", "clue": "C_CODE", "held": True},
             ]},
             "note": "解除右盘要求左盘未触发的互斥条件"},
            {"op": "set_clue_prerequisites", "clue": "C_TWIN",
             "prerequisites": ["C_RUNE"],
             "note": "双盘密文追加壁画拓片前置线索"},
        ],
    }

    manifest_doc = {
        "format": "puzzle-kernel-sample-manifest/1",
        "kernel_version": __version__,
        "seed": seed,
        "generator": "puzzle_kernel.generator.build_project",
        "files": ["mechanisms.json", "clues.json", "events.json", "scenes.json", "adjustments.json"],
        "anchors": {
            "headline_key_clue": "C_LAMP_CLUE",
            "key_clue": "C_KEY",
            "mutex_winner": "M02",
            "mutex_loser": "M03",
            "mutex_edge": "M03::trigger::root.all[1]",
            "mutex_rival_edge": "M02::trigger::root.all[1]",
            "swallow_source": "M01",
            "swallow_dependent": "M05",
            "swallow_edge": "M05::trigger::root.all[1]",
            "halt_step": 5,
            "stable_untriggered": ["M03", "M04", "M05", "M07", "M08"],
            "animation_error_mechs": {
                "ANIM_BEFORE_TRIGGER": "M02",
                "ANIM_RESET_NOT_CONVERGED": "M01",
                "ANIM_MULTI_SEGMENT_CONFLICT": "M06",
            },
            "adjustment_coverage": {
                "mechanisms": ["M01", "M02", "M03", "M04", "M05"],
                "clues": ["C_LAMP_CLUE", "C_MASTER", "C_TWIN"],
            },
            "adjusted_expectations": {
                "M05_fire_step": 5,
                "M03_fire_step": 4,
                "M04_fire_step": 4,
                "C_LAMP_CLUE_unlock_step": 5,
                "C_TWIN_unlock_step": 5,
                "C_MASTER_unlock_step": 5,
            },
        },
        "seed_variation": {
            "m01_glow_duration_steps": glow_duration,
            "m02_early_start_step": early_start,
            "m06_conflict_start_step": conflict_start,
        },
    }

    return {
        "scenes.json": scenes_doc,
        "clues.json": clues_doc,
        "mechanisms.json": mechanisms_doc,
        "events.json": events_doc,
        "adjustments.json": adjustments_doc,
        "manifest.json": manifest_doc,
    }


def generate_sample(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    out = Path(out_dir)
    docs = build_project(seed)
    written: dict[str, Path] = {}
    for filename, payload in docs.items():
        path = out / filename
        _dump(path, payload)
        written[filename] = path
    return written
