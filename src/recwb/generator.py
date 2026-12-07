"""固定整数种子的确定性样本生成器。

生成三类业务输入（练习记录、资源目录、曝光日志）以及：
- skill_registry.json：技能点与步骤定义（含“扭矩复紧”关键步骤标记）
- ground_truth.json：内嵌资源-技能点-步骤真值关联，供评价对照
- dataset_meta.json / generator_config.json：样本元信息与注入参数

生成器只依赖标准库 random，同一 seed + 同一 InjectionSpec 产出完全一致。
退化样本通过 InjectionSpec 参数注入（命令行可传 JSON 或 JSON 文件），
不需要修改本模块源码。
"""

from __future__ import annotations

import copy
import json
import random
from dataclasses import dataclass, fields as dc_fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .parsing import EXPOSURE_FIELDS, PRACTICE_FIELDS, RESOURCE_FIELDS
from .timeutil import iso


DEFAULT_SEED = 20261208
GENERATED_AT = "2026-12-08T08:00:00"
WINDOW_START = datetime(2026, 9, 1, 0, 0, 0)
WINDOW_END = datetime(2026, 12, 1, 0, 0, 0)
CRITICAL_STEP_ID = "TQ-RECHECK"


# ---------------------------------------------------------------------------
# 技能点与步骤模型：装配与接线实训场景，4 个技能点包含共同的“扭矩复紧”步骤
# ---------------------------------------------------------------------------

SKILLS: list[dict[str, Any]] = [
    {
        "skill_id": "SK-BOLT-M08",
        "name": "M8螺栓连接装配",
        "steps": [
            {"step_id": "ST-B08-CHECK", "name": "零件与规格核对", "critical": False},
            {"step_id": "ST-B08-CLEAN", "name": "螺纹清洁", "critical": False},
            {"step_id": "ST-B08-HAND", "name": "手动旋入对齐", "critical": False},
            {"step_id": "ST-B08-TORQUE", "name": "扭矩紧固", "critical": False},
            {"step_id": CRITICAL_STEP_ID, "name": "扭矩复紧", "critical": True},
        ],
    },
    {
        "skill_id": "SK-BOLT-M12",
        "name": "M12螺栓连接装配",
        "steps": [
            {"step_id": "ST-B12-CHECK", "name": "零件与规格核对", "critical": False},
            {"step_id": "ST-B12-CLEAN", "name": "螺纹清洁", "critical": False},
            {"step_id": "ST-B12-HAND", "name": "手动旋入对齐", "critical": False},
            {"step_id": "ST-B12-TORQUE", "name": "扭矩紧固", "critical": False},
            {"step_id": CRITICAL_STEP_ID, "name": "扭矩复紧", "critical": True},
        ],
    },
    {
        "skill_id": "SK-TERM-SCREW",
        "name": "螺钉端子接线",
        "steps": [
            {"step_id": "ST-WIRE-STRIP", "name": "线芯剥切", "critical": False},
            {"step_id": "ST-TERM-CRIMP", "name": "端子压接", "critical": False},
            {"step_id": "ST-TERM-SCREW", "name": "螺钉端子紧固", "critical": False},
            {"step_id": CRITICAL_STEP_ID, "name": "扭矩复紧", "critical": True},
            {"step_id": "ST-TERM-CHECK", "name": "接线复核", "critical": False},
        ],
    },
    {
        "skill_id": "SK-BUSBAR",
        "name": "母排搭接装配",
        "steps": [
            {"step_id": "ST-BUS-CLEAN", "name": "搭接面清洁", "critical": False},
            {"step_id": "ST-BUS-ALIGN", "name": "母排对位", "critical": False},
            {"step_id": "ST-BUS-TORQUE", "name": "扭矩紧固", "critical": False},
            {"step_id": CRITICAL_STEP_ID, "name": "扭矩复紧", "critical": True},
            {"step_id": "ST-BUS-INSPECT", "name": "搭接检查", "critical": False},
        ],
    },
    {
        "skill_id": "SK-CRIMP",
        "name": "压接连接实训",
        "steps": [
            {"step_id": "ST-WIRE-STRIP", "name": "线芯剥切", "critical": False},
            {"step_id": "ST-CRIMP-SELECT", "name": "压模与端子选择", "critical": False},
            {"step_id": "ST-CRIMP-PRESS", "name": "压接操作", "critical": False},
            {"step_id": "ST-CRIMP-PULL", "name": "拉力测试", "critical": False},
        ],
    },
    {
        "skill_id": "SK-CABLE-ROUTE",
        "name": "线缆敷设与绑扎",
        "steps": [
            {"step_id": "ST-CABLE-PLAN", "name": "路由规划", "critical": False},
            {"step_id": "ST-CABLE-BEND", "name": "弯曲半径控制", "critical": False},
            {"step_id": "ST-CABLE-TIE", "name": "绑扎固定", "critical": False},
            {"step_id": "ST-CABLE-LABEL", "name": "标识与核对", "critical": False},
        ],
    },
]

TORQUE_SKILL_IDS = [
    "SK-BOLT-M08",
    "SK-BOLT-M12",
    "SK-TERM-SCREW",
    "SK-BUSBAR",
]


# 资源蓝图：links 中给出每个技能点的标注强度与真实覆盖步骤。
# tier/count_range 只用于生成历史曝光热度（长尾分布），分层由评价流程重算。
RESOURCE_BLUEPRINTS: list[dict[str, Any]] = [
    {
        "rid": "RES-HOT-01", "title": "装配接线实操热门合集（上）", "rtype": "video",
        "difficulty": 0.25, "duration": 58, "quality": 0.95, "tier": "hot",
        "count_range": (300, 460),
        "links": {
            "SK-BOLT-M08": (0.90, ["ST-B08-CHECK", "ST-B08-CLEAN", "ST-B08-HAND", "ST-B08-TORQUE"]),
            "SK-BOLT-M12": (0.90, ["ST-B12-CHECK", "ST-B12-CLEAN", "ST-B12-HAND", "ST-B12-TORQUE"]),
            "SK-TERM-SCREW": (0.85, ["ST-WIRE-STRIP", "ST-TERM-CRIMP", "ST-TERM-SCREW", "ST-TERM-CHECK"]),
            "SK-BUSBAR": (0.80, ["ST-BUS-CLEAN", "ST-BUS-ALIGN", "ST-BUS-TORQUE", "ST-BUS-INSPECT"]),
            "SK-CRIMP": (0.70, ["ST-WIRE-STRIP", "ST-CRIMP-SELECT", "ST-CRIMP-PRESS", "ST-CRIMP-PULL"]),
        },
    },
    {
        "rid": "RES-HOT-02", "title": "螺栓连接一分钟速通", "rtype": "video",
        "difficulty": 0.30, "duration": 12, "quality": 0.90, "tier": "hot",
        "count_range": (170, 300),
        "links": {
            "SK-BOLT-M08": (0.95, ["ST-B08-CHECK", "ST-B08-CLEAN", "ST-B08-HAND", "ST-B08-TORQUE"]),
            "SK-BOLT-M12": (0.95, ["ST-B12-CHECK", "ST-B12-CLEAN", "ST-B12-HAND", "ST-B12-TORQUE"]),
        },
    },
    {
        "rid": "RES-HOT-03", "title": "端子压接与螺钉接线热门演示", "rtype": "video",
        "difficulty": 0.35, "duration": 24, "quality": 0.88, "tier": "hot",
        "count_range": (150, 280),
        "links": {
            "SK-TERM-SCREW": (0.95, ["ST-WIRE-STRIP", "ST-TERM-CRIMP", "ST-TERM-SCREW", "ST-TERM-CHECK"]),
            "SK-CRIMP": (0.80, ["ST-WIRE-STRIP", "ST-CRIMP-SELECT", "ST-CRIMP-PRESS"]),
        },
    },
    {
        "rid": "RES-HOT-04", "title": "母排搭接装配全程示范", "rtype": "video",
        "difficulty": 0.45, "duration": 35, "quality": 0.86, "tier": "hot",
        "count_range": (120, 220),
        "links": {
            "SK-BUSBAR": (0.95, ["ST-BUS-CLEAN", "ST-BUS-ALIGN", "ST-BUS-TORQUE", "ST-BUS-INSPECT"]),
        },
    },
    {
        "rid": "RES-HOT-05", "title": "新员工实训入门必看", "rtype": "video",
        "difficulty": 0.15, "duration": 20, "quality": 0.97, "tier": "hot",
        "count_range": (320, 520),
        "links": {
            "SK-BOLT-M08": (0.80, ["ST-B08-CHECK", "ST-B08-CLEAN"]),
            "SK-BOLT-M12": (0.80, ["ST-B12-CHECK", "ST-B12-CLEAN"]),
            "SK-TERM-SCREW": (0.80, ["ST-WIRE-STRIP"]),
            "SK-BUSBAR": (0.70, ["ST-BUS-CLEAN"]),
            "SK-CRIMP": (0.80, ["ST-WIRE-STRIP"]),
            "SK-CABLE-ROUTE": (0.80, ["ST-CABLE-PLAN", "ST-CABLE-LABEL"]),
        },
    },
    {
        "rid": "RES-HOT-06", "title": "扭矩扳手正确使用教程", "rtype": "video",
        "difficulty": 0.50, "duration": 18, "quality": 0.90, "tier": "hot",
        "count_range": (160, 260),
        "links": {
            "SK-BOLT-M08": (0.90, ["ST-B08-TORQUE"]),
            "SK-BOLT-M12": (0.90, ["ST-B12-TORQUE"]),
            "SK-TERM-SCREW": (0.90, ["ST-TERM-SCREW"]),
            "SK-BUSBAR": (0.90, ["ST-BUS-TORQUE"]),
        },
    },
    {
        "rid": "RES-HOT-07", "title": "实训考核高分技巧盘点", "rtype": "video",
        "difficulty": 0.55, "duration": 30, "quality": 0.89, "tier": "hot",
        "count_range": (140, 260),
        "links": {
            "SK-BOLT-M08": (0.70, ["ST-B08-CHECK", "ST-B08-TORQUE"]),
            "SK-BOLT-M12": (0.70, ["ST-B12-CHECK", "ST-B12-TORQUE"]),
            "SK-TERM-SCREW": (0.70, ["ST-TERM-SCREW", "ST-TERM-CHECK"]),
            "SK-BUSBAR": (0.70, ["ST-BUS-TORQUE", "ST-BUS-INSPECT"]),
            "SK-CRIMP": (0.70, ["ST-CRIMP-PRESS", "ST-CRIMP-PULL"]),
            "SK-CABLE-ROUTE": (0.70, ["ST-CABLE-TIE", "ST-CABLE-LABEL"]),
        },
    },
    {
        "rid": "RES-MID-B08-TQ", "title": "M8螺栓扭矩复紧标准动作", "rtype": "video",
        "difficulty": 0.40, "duration": 10, "quality": 0.92, "tier": "mid",
        "count_range": (35, 80),
        "links": {"SK-BOLT-M08": (1.00, ["ST-B08-TORQUE", CRITICAL_STEP_ID])},
    },
    {
        "rid": "RES-MID-B12-TQ", "title": "M12螺栓复紧操作讲解", "rtype": "doc",
        "difficulty": 0.45, "duration": 8, "quality": 0.90, "tier": "mid",
        "count_range": (30, 70),
        "links": {"SK-BOLT-M12": (0.95, ["ST-B12-TORQUE", CRITICAL_STEP_ID])},
    },
    {
        "rid": "RES-MID-TERM-TQ", "title": "螺钉端子扭矩复紧要点", "rtype": "video",
        "difficulty": 0.50, "duration": 12, "quality": 0.90, "tier": "mid",
        "count_range": (28, 65),
        "links": {"SK-TERM-SCREW": (0.90, ["ST-TERM-SCREW", CRITICAL_STEP_ID, "ST-TERM-CHECK"])},
    },
    {
        "rid": "RES-MID-BUS-TQ", "title": "母排连接扭矩复紧规范", "rtype": "simulation",
        "difficulty": 0.55, "duration": 15, "quality": 0.88, "tier": "mid",
        "count_range": (25, 60),
        "links": {"SK-BUSBAR": (0.88, ["ST-BUS-TORQUE", CRITICAL_STEP_ID, "ST-BUS-INSPECT"])},
    },
    {
        "rid": "RES-MID-B08-FULL", "title": "M8螺栓装配完整流程", "rtype": "video",
        "difficulty": 0.35, "duration": 22, "quality": 0.85, "tier": "mid",
        "count_range": (40, 90),
        "links": {"SK-BOLT-M08": (1.00, [
            "ST-B08-CHECK", "ST-B08-CLEAN", "ST-B08-HAND", "ST-B08-TORQUE", CRITICAL_STEP_ID])},
    },
    {
        "rid": "RES-MID-CRIMP", "title": "压接质量与拉力测试", "rtype": "video",
        "difficulty": 0.50, "duration": 16, "quality": 0.84, "tier": "mid",
        "count_range": (20, 55),
        "links": {"SK-CRIMP": (0.90, ["ST-CRIMP-PRESS", "ST-CRIMP-PULL"])},
    },
    {
        "rid": "RES-MID-CABLE", "title": "线缆敷设工艺规范", "rtype": "doc",
        "difficulty": 0.30, "duration": 12, "quality": 0.82, "tier": "mid",
        "count_range": (18, 50),
        "links": {"SK-CABLE-ROUTE": (0.90, ["ST-CABLE-PLAN", "ST-CABLE-BEND", "ST-CABLE-TIE", "ST-CABLE-LABEL"])},
    },
    {
        "rid": "RES-MID-TERM-FULL", "title": "接线端子装配全流程", "rtype": "video",
        "difficulty": 0.40, "duration": 26, "quality": 0.86, "tier": "mid",
        "count_range": (35, 85),
        "links": {"SK-TERM-SCREW": (0.95, [
            "ST-WIRE-STRIP", "ST-TERM-CRIMP", "ST-TERM-SCREW", CRITICAL_STEP_ID, "ST-TERM-CHECK"])},
    },
    {
        "rid": "RES-TAIL-B08-RECHECK", "title": "扭矩复紧：漏检后果与复核手法", "rtype": "doc",
        "difficulty": 0.35, "duration": 6, "quality": 0.95, "tier": "tail",
        "count_range": (2, 12), "sole_pick": True,
        "links": {"SK-BOLT-M08": (0.95, [CRITICAL_STEP_ID, "ST-B08-TORQUE"])},
    },
    {
        "rid": "RES-TAIL-B12-RECHECK", "title": "M12复紧标记与复检记录", "rtype": "doc",
        "difficulty": 0.40, "duration": 7, "quality": 0.93, "tier": "tail",
        "count_range": (1, 10), "sole_pick": True,
        "links": {"SK-BOLT-M12": (0.93, [CRITICAL_STEP_ID, "ST-B12-TORQUE"])},
    },
    {
        "rid": "RES-TAIL-TERM-RECHECK", "title": "端子螺钉复紧核对清单", "rtype": "quiz",
        "difficulty": 0.45, "duration": 5, "quality": 0.90, "tier": "tail",
        "count_range": (0, 9), "sole_pick": True,
        "links": {"SK-TERM-SCREW": (0.90, [CRITICAL_STEP_ID, "ST-TERM-SCREW"])},
    },
    {
        "rid": "RES-TAIL-BUS-RECHECK", "title": "母排复紧力矩与标记实操", "rtype": "simulation",
        "difficulty": 0.60, "duration": 14, "quality": 0.92, "tier": "tail",
        "count_range": (1, 8), "sole_pick": True,
        "links": {"SK-BUSBAR": (0.92, [CRITICAL_STEP_ID, "ST-BUS-TORQUE"])},
    },
    {
        "rid": "RES-TAIL-B08-STEP", "title": "螺栓装配步骤拆解动画", "rtype": "simulation",
        "difficulty": 0.25, "duration": 9, "quality": 0.88, "tier": "tail",
        "count_range": (3, 14),
        "links": {"SK-BOLT-M08": (0.88, ["ST-B08-CHECK", "ST-B08-CLEAN", "ST-B08-HAND"])},
    },
    {
        "rid": "RES-TAIL-B12-STEP", "title": "M12装配常见错误图解", "rtype": "doc",
        "difficulty": 0.30, "duration": 7, "quality": 0.86, "tier": "tail",
        "count_range": (2, 12),
        "links": {"SK-BOLT-M12": (0.86, ["ST-B12-CHECK", "ST-B12-CLEAN", "ST-B12-HAND"])},
    },
    {
        "rid": "RES-TAIL-CRIMP-SELECT", "title": "压模选择对照表", "rtype": "doc",
        "difficulty": 0.30, "duration": 4, "quality": 0.90, "tier": "tail",
        "count_range": (0, 8),
        "links": {"SK-CRIMP": (0.92, ["ST-CRIMP-SELECT"])},
    },
    {
        "rid": "RES-TAIL-CRIMP-PRESS", "title": "压接力度控制训练", "rtype": "simulation",
        "difficulty": 0.55, "duration": 11, "quality": 0.87, "tier": "tail",
        "count_range": (2, 10),
        "links": {"SK-CRIMP": (0.88, ["ST-CRIMP-PRESS"])},
    },
    {
        "rid": "RES-TAIL-CABLE-BEND", "title": "弯曲半径控制演示", "rtype": "video",
        "difficulty": 0.35, "duration": 8, "quality": 0.85, "tier": "tail",
        "count_range": (1, 9),
        "links": {"SK-CABLE-ROUTE": (0.88, ["ST-CABLE-BEND"])},
    },
    {
        "rid": "RES-TAIL-CABLE-TIE", "title": "绑扎间距与工艺要求", "rtype": "doc",
        "difficulty": 0.25, "duration": 5, "quality": 0.88, "tier": "tail",
        "count_range": (0, 7),
        "links": {"SK-CABLE-ROUTE": (0.90, ["ST-CABLE-TIE", "ST-CABLE-LABEL"])},
    },
    {
        "rid": "RES-TAIL-TQ-GENERAL", "title": "扭矩复紧通用规范与力矩表", "rtype": "doc",
        "difficulty": 0.50, "duration": 10, "quality": 0.94, "tier": "tail",
        "count_range": (4, 16),
        "links": {sid: (0.80, [CRITICAL_STEP_ID]) for sid in TORQUE_SKILL_IDS},
    },
    {
        "rid": "RES-TAIL-SAFETY", "title": "漏复紧导致松动事故案例", "rtype": "video",
        "difficulty": 0.40, "duration": 15, "quality": 0.91, "tier": "tail",
        "count_range": (5, 18),
        "links": {sid: (0.75, [CRITICAL_STEP_ID]) for sid in TORQUE_SKILL_IDS},
    },
]


@dataclass
class InjectionSpec:
    """退化样本参数注入；未知字段忽略，保证调用方可以前向兼容。"""

    active_students: int = 24
    cold_students: int = 4
    bad_records: bool = True
    post_split_exposures: bool = True
    single_resource_skill: str | None = None

    @classmethod
    def from_any(cls, value: Any) -> "InjectionSpec":
        if value is None:
            return cls()
        if isinstance(value, InjectionSpec):
            return value
        if isinstance(value, str):
            path = Path(value)
            text = path.read_text(encoding="utf-8") if path.exists() else value
            value = json.loads(text)
        if isinstance(value, dict):
            known = {field.name for field in dc_fields(cls)}
            return cls(**{key: val for key, val in value.items() if key in known})
        raise TypeError(f"无法识别的注入参数: {type(value)!r}")

    def to_dict(self) -> dict[str, Any]:
        return {field.name: getattr(self, field.name) for field in dc_fields(self)}


def skill_by_id() -> dict[str, dict[str, Any]]:
    return {skill["skill_id"]: skill for skill in SKILLS}


def _step_order_index(skill: dict[str, Any]) -> dict[str, int]:
    return {step["step_id"]: index for index, step in enumerate(skill["steps"])}


def _flatten_catalog_row(resource: dict[str, Any], skills: list[dict[str, Any]]) -> dict[str, str]:
    """把蓝图 links 展平为资源目录 CSV 行；覆盖步骤按注册表顺序去重。"""
    tags: list[str] = []
    weights: list[str] = []
    cover_set: set[str] = set()
    for skill in skills:
        sid = skill["skill_id"]
        if sid not in resource["links"]:
            continue
        strength, covers = resource["links"][sid]
        tags.append(sid)
        weights.append(f"{float(strength):.2f}")
        cover_set.update(covers)
    ordered_covers: list[str] = []
    for skill in skills:
        for step in skill["steps"]:
            if step["step_id"] in cover_set and step["step_id"] not in ordered_covers:
                ordered_covers.append(step["step_id"])
    return {
        "resource_id": resource["rid"],
        "title": resource["title"],
        "resource_type": resource["rtype"],
        "difficulty": f"{float(resource['difficulty']):.2f}",
        "duration_min": str(resource["duration"]),
        "skill_tags": ";".join(tags),
        "skill_weights": ";".join(weights),
        "covers_steps": ";".join(ordered_covers),
        "quality_score": f"{float(resource['quality']):.2f}",
    }


def generate_dataset(
    seed: int = DEFAULT_SEED,
    injections: InjectionSpec | dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    """生成完整样本束（结构化数据 + CSV 就绪行 + 真值）。"""
    spec = InjectionSpec.from_any(injections)
    rng = random.Random(int(seed))
    skills = copy.deepcopy(SKILLS)
    skill_index = skill_by_id()
    all_skill_ids = [skill["skill_id"] for skill in skills]

    # 1) 资源蓝图与热度计数（计数流顺序固定）
    resources: list[dict[str, Any]] = []
    for blueprint in RESOURCE_BLUEPRINTS:
        lo, hi = blueprint["count_range"]
        planned_count = rng.randint(lo, hi)
        resource = copy.deepcopy(blueprint)
        resource["event_count_planned"] = planned_count
        resources.append(resource)

    # 2) 参数注入：把指定技能点压缩为唯一一个资源（退化覆盖场景）
    injected_single_skill = spec.single_resource_skill
    if injected_single_skill is not None:
        if injected_single_skill not in skill_index:
            raise ValueError(f"注入的 single_resource_skill 未知: {injected_single_skill}")
        sole_picks = [r for r in resources if r.get("sole_pick") and injected_single_skill in r["links"]]
        if sole_picks:
            sole_rid = sole_picks[0]["rid"]
        else:
            candidates = [r for r in resources if injected_single_skill in r["links"]]
            if not candidates:
                raise ValueError(f"技能点 {injected_single_skill} 没有可保留的唯一覆盖资源")
            chosen = sorted(
                candidates,
                key=lambda r: (
                    -len(r["links"][injected_single_skill][1]),
                    -float(r["links"][injected_single_skill][0]),
                    r["rid"],
                ),
            )[0]
            sole_rid = chosen["rid"]
        for resource in resources:
            if resource["rid"] == sole_rid:
                continue
            resource["links"].pop(injected_single_skill, None)
        resources = [r for r in resources if r["links"]]
        if not any(r["rid"] == sole_rid for r in resources):
            raise RuntimeError("唯一资源在注入后丢失")

    # 3) 内嵌真值关联（按技能点保存强度与真实覆盖步骤）
    true_links: dict[str, Any] = {}
    catalog_rows: list[dict[str, str]] = []
    for resource in resources:
        links_truth: dict[str, Any] = {}
        for sid, (strength, covers) in resource["links"].items():
            links_truth[sid] = {
                "strength": round(float(strength), 4),
                "covers_steps": list(covers),
            }
        true_links[resource["rid"]] = {"title": resource["title"], "links": links_truth}
        catalog_rows.append(_flatten_catalog_row(resource, skills))

    # 4) 学员画像与练习记录（含反复遗漏“扭矩复紧”模式）
    active_ids = [f"STU-{index:03d}" for index in range(1, spec.active_students + 1)]
    cold_ids = [f"STU-C{index:02d}" for index in range(1, spec.cold_students + 1)]
    all_student_ids = active_ids + cold_ids

    student_profiles: dict[str, dict[str, float]] = {}
    skill_students: dict[str, list[str]] = {sid: [] for sid in all_skill_ids}
    practice_rows: list[dict[str, str]] = []
    student_split: dict[str, datetime] = {}

    for student_id in active_ids:
        weakness = rng.uniform(0.45, 0.95)
        n_skills = rng.randint(3, 5)
        weights = [3.0 if sid in TORQUE_SKILL_IDS else 1.0 for sid in all_skill_ids]
        chosen = list(dict.fromkeys(rng.choices(all_skill_ids, weights=weights, k=n_skills)))
        profile: dict[str, float] = {}
        latest_ts: datetime | None = None
        for sid in chosen:
            profile[sid] = weakness
            skill_students[sid].append(student_id)
            skill = skill_index[sid]
            steps = skill["steps"]
            attempts = rng.randint(2, 7)
            for _ in range(attempts):
                ts = WINDOW_START + timedelta(
                    days=rng.randint(1, 89),
                    hours=rng.randint(8, 17),
                    minutes=rng.choice([0, 10, 15, 20, 30, 40, 45, 50]),
                )
                missing: set[str] = set()
                for step in steps:
                    if step["critical"]:
                        omit_prob = min(0.98, max(0.20, weakness * rng.uniform(0.85, 1.08)))
                        if rng.random() < omit_prob:
                            missing.add(step["step_id"])
                    elif rng.random() < 0.06:
                        missing.add(step["step_id"])
                if len(missing) == len(steps):
                    non_critical = [s["step_id"] for s in steps if not s["critical"]]
                    missing.discard(rng.choice(non_critical) if non_critical else rng.choice(list(missing)))
                completed = [s["step_id"] for s in steps if s["step_id"] not in missing]
                row = {
                    "student_id": student_id,
                    "skill_id": sid,
                    "timestamp": iso(ts),
                    "completed_steps": ";".join(completed),
                    "missing_steps": ";".join(sorted(missing, key=lambda x: _step_order_index(skill)[x])),
                    "duration_min": str(rng.randint(15, 90)),
                    "instructor_id": f"INST-{rng.randint(1, 6):02d}",
                    "workstation": f"WS-{rng.randint(1, 12):02d}",
                }
                practice_rows.append(row)
                if latest_ts is None or ts > latest_ts:
                    latest_ts = ts
        student_profiles[student_id] = profile
        if latest_ts is not None:
            student_split[student_id] = latest_ts

    practice_rows.sort(key=lambda row: (row["timestamp"], row["student_id"], row["skill_id"]))
    for index, row in enumerate(practice_rows, start=1):
        row["record_id"] = f"PR-{index:06d}"
    # 固定列顺序
    practice_rows = [{field: row.get(field, "") for field in PRACTICE_FIELDS} for row in practice_rows]

    # 5) 曝光日志：热门资源被推给所有学员（高热），长尾资源主要流向练该技能的学员
    exposure_rows: list[dict[str, str]] = []
    hot_resource_ids = [r["rid"] for r in resources if r.get("tier") == "hot"]

    def random_window_ts() -> datetime:
        span = int((WINDOW_END - WINDOW_START).total_seconds())
        return WINDOW_START + timedelta(seconds=rng.randint(0, span))

    for resource in resources:
        rid = resource["rid"]
        linked_skills = list(resource["links"].keys())
        planned = int(resource["event_count_planned"])
        for _ in range(planned):
            if resource.get("tier") == "hot":
                student_id = rng.choice(all_student_ids)
            else:
                pool: list[str] = []
                for sid in linked_skills:
                    pool.extend(skill_students.get(sid, []))
                if pool and rng.random() < 0.85:
                    student_id = rng.choice(pool)
                else:
                    student_id = rng.choice(active_ids or all_student_ids)

            if student_id in student_split and spec.post_split_exposures and rng.random() < 0.30:
                split_ts = student_split[student_id]
                candidate = split_ts + timedelta(days=rng.randint(1, 20), hours=rng.randint(0, 8))
                ts = min(candidate, WINDOW_END - timedelta(minutes=rng.randint(1, 600)))
                if ts <= split_ts:
                    ts = split_ts + timedelta(minutes=rng.randint(30, 3000))
            else:
                ts = random_window_ts()

            event_type = rng.choices(["view", "impression", "click"], weights=[0.6, 0.3, 0.1])[0]
            watch = rng.randint(5, 600) if event_type in ("view", "click") else 0
            exposure_rows.append({
                "resource_id": rid,
                "student_id": student_id,
                "timestamp": iso(ts),
                "event_type": event_type,
                "watch_seconds": str(watch),
            })

    # 保证每位活跃学员都有切分点之后的曝光事件，使屏蔽计数可核对
    if spec.post_split_exposures and hot_resource_ids:
        for student_id in active_ids:
            split_ts = student_split.get(student_id, WINDOW_START)
            for _ in range(2):
                rid = rng.choice(hot_resource_ids)
                ts = split_ts + timedelta(hours=rng.randint(2, 24 * 20))
                ts = min(ts, WINDOW_END - timedelta(minutes=10))
                if ts <= split_ts:
                    ts = split_ts + timedelta(minutes=rng.randint(60, 6000))
                exposure_rows.append({
                    "resource_id": rid,
                    "student_id": student_id,
                    "timestamp": iso(ts),
                    "event_type": "view",
                    "watch_seconds": str(rng.randint(30, 400)),
                })

    exposure_rows.sort(key=lambda row: (row["timestamp"], row["resource_id"], row["student_id"]))
    for index, row in enumerate(exposure_rows, start=1):
        row["event_id"] = f"EV-{index:06d}"
    exposure_rows = [{field: row.get(field, "") for field in EXPOSURE_FIELDS} for row in exposure_rows]

    # 6) 注入坏记录（追加在文件尾部，供解析器按业务错误码隔离）
    bad_practice_rows: list[dict[str, str]] = []
    bad_resource_rows: list[dict[str, str]] = []
    bad_exposure_rows: list[dict[str, str]] = []
    if spec.bad_records:
        reversal_student = "STU-003" if spec.active_students >= 3 else active_ids[0]
        reversal_student_exp = "STU-005" if spec.active_students >= 5 else active_ids[0]
        bad_practice_rows = [
            {
                "record_id": "PR-BAD-UNKNOWN-SKILL", "student_id": "STU-001",
                "skill_id": "SK-GHOST-9", "timestamp": "2026-10-10T10:00:00",
                "completed_steps": "", "missing_steps": CRITICAL_STEP_ID,
                "duration_min": "20", "instructor_id": "INST-01", "workstation": "WS-01",
            },
            {
                "record_id": "PR-BAD-OUT-OF-RANGE", "student_id": "STU-002",
                "skill_id": "SK-BOLT-M08", "timestamp": "2025-12-31T23:59:00",
                "completed_steps": "ST-B08-CHECK", "missing_steps": CRITICAL_STEP_ID,
                "duration_min": "25", "instructor_id": "INST-02", "workstation": "WS-02",
            },
            {
                "record_id": "PR-BAD-REVERSED", "student_id": reversal_student,
                "skill_id": "SK-BOLT-M08", "timestamp": "2026-09-02T08:00:00",
                "completed_steps": "ST-B08-CHECK;ST-B08-CLEAN;ST-B08-HAND;ST-B08-TORQUE",
                "missing_steps": CRITICAL_STEP_ID,
                "duration_min": "30", "instructor_id": "INST-03", "workstation": "WS-03",
            },
            {
                "record_id": "PR-BAD-BAD-TS", "student_id": "STU-004",
                "skill_id": "SK-BOLT-M08", "timestamp": "not-a-timestamp",
                "completed_steps": "ST-B08-CHECK", "missing_steps": CRITICAL_STEP_ID,
                "duration_min": "18", "instructor_id": "INST-04", "workstation": "WS-04",
            },
            {
                "record_id": "PR-BAD-UNKNOWN-STEP", "student_id": "STU-005",
                "skill_id": "SK-BOLT-M08", "timestamp": "2026-10-12T09:30:00",
                "completed_steps": "ST-B08-CHECK", "missing_steps": "ST-FAKE-STEP",
                "duration_min": "22", "instructor_id": "INST-05", "workstation": "WS-05",
            },
        ]
        bad_resource_rows = [
            {
                "resource_id": "RES-BAD-TAG", "title": "标注了未知技能点的资源",
                "resource_type": "video", "difficulty": "0.50", "duration_min": "5",
                "skill_tags": "SK-GHOST-CAT", "skill_weights": "1.00",
                "covers_steps": "", "quality_score": "0.50",
            },
        ]
        bad_exposure_rows = [
            {
                "event_id": "EV-BAD-UNKNOWN-RES", "resource_id": "RES-GHOST",
                "student_id": "STU-001", "timestamp": "2026-10-11T11:00:00",
                "event_type": "view", "watch_seconds": "120",
            },
            {
                "event_id": "EV-BAD-REVERSED", "resource_id": "RES-HOT-01",
                "student_id": reversal_student_exp, "timestamp": "2026-09-03T09:00:00",
                "event_type": "view", "watch_seconds": "80",
            },
            {
                "event_id": "EV-BAD-OUT-OF-RANGE", "resource_id": "RES-HOT-02",
                "student_id": "STU-006", "timestamp": "2027-01-01T00:00:00",
                "event_type": "click", "watch_seconds": "0",
            },
        ]

    registry = {
        "schema": "recwb.skill_registry/v1",
        "seed": int(seed),
        "generated_at": GENERATED_AT,
        "window_start": iso(WINDOW_START),
        "window_end": iso(WINDOW_END),
        "critical_step_id": CRITICAL_STEP_ID,
        "skills": skills,
    }
    meta = {
        "schema": "recwb.dataset_meta/v1",
        "seed": int(seed),
        "generated_at": GENERATED_AT,
        "window_start": iso(WINDOW_START),
        "window_end": iso(WINDOW_END),
        "injections": spec.to_dict(),
        "counts": {
            "skills": len(skills),
            "resources": len(catalog_rows),
            "active_students": len(active_ids),
            "cold_students": len(cold_ids),
            "practice_rows": len(practice_rows),
            "exposure_rows": len(exposure_rows),
            "bad_practice_rows": len(bad_practice_rows),
            "bad_resource_rows": len(bad_resource_rows),
            "bad_exposure_rows": len(bad_exposure_rows),
        },
    }
    truth = {
        "schema": "recwb.ground_truth/v1",
        "seed": int(seed),
        "generated_at": GENERATED_AT,
        "critical_step_id": CRITICAL_STEP_ID,
        "true_links": true_links,
    }

    return {
        "seed": int(seed),
        "injections": spec.to_dict(),
        "registry": registry,
        "meta": meta,
        "truth": truth,
        "catalog_rows": catalog_rows,
        "practice_rows": practice_rows,
        "exposure_rows": exposure_rows,
        "bad_catalog_rows": bad_resource_rows,
        "bad_practice_rows": bad_practice_rows,
        "bad_exposure_rows": bad_exposure_rows,
    }


def write_dataset(bundle: dict[str, Any], out_dir: str | Path) -> Path:
    """把样本束写入目录：三个 CSV + 三个 JSON 元数据/真值文件。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def write_csv(name: str, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
        with (out / name).open("w", encoding="utf-8", newline="") as handle:
            writer = __import__("csv").DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in fieldnames})

    write_csv("practice_records.csv", PRACTICE_FIELDS,
              bundle["practice_rows"] + bundle["bad_practice_rows"])
    write_csv("resource_catalog.csv", RESOURCE_FIELDS,
              bundle["catalog_rows"] + bundle["bad_catalog_rows"])
    write_csv("exposure_logs.csv", EXPOSURE_FIELDS,
              bundle["exposure_rows"] + bundle["bad_exposure_rows"])

    for name in ("skill_registry.json", "dataset_meta.json", "ground_truth.json"):
        key = {"skill_registry.json": "registry", "dataset_meta.json": "meta",
               "ground_truth.json": "truth"}[name]
        (out / name).write_text(
            json.dumps(bundle[key], ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
    (out / "generator_config.json").write_text(
        json.dumps({"seed": bundle["seed"], "injections": bundle["injections"]},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out
