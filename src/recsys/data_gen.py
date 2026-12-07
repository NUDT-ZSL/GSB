"""固定种子合成离线数据。

生成产物（默认写入工作区 ``data/``）：

* ``resources.csv``   服务资源目录（标识、主题标签、适用地区、历史使用、冷启动标记等）
* ``base_scores.csv`` 既有排序模型给出的基础排序分
* ``demands.json``    新服务点需求样本（含人工标注主题真值）
* ``coverage_config.json`` 本次推荐列表的主题覆盖约束配置

所有随机数均来自种子固定的 ``numpy.random.Generator``，重跑逐项一致。
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import CANONICAL_THEMES, DEFAULT_CONFIG, SYNONYM_GROUPS

FIXED_SEED = 20261208

# 候选适用地区：省/市/县三级
REGIONS = (
    ("河北省", "石家庄市", "正定县"),
    ("河北省", "石家庄市", "栾城区"),
    ("河北省", "唐山市", "丰润区"),
    ("河北省", "保定市", "涿州市"),
    ("山西省", "太原市", "小店区"),
    ("山西省", "大同市", "平城区"),
    ("河南省", "郑州市", "中牟县"),
)

# 资源侧服务对象池；general 为通用
RESOURCE_BENEFICIARIES = (
    "general",
    "children",
    "elderly",
    "chronic_patient",
    "disabled",
    "low_income_family",
)

# 刻意不生成法律援助资源，保证“资源不足”归因分支可被验证
THEMES_TO_GENERATE = tuple(t for t in CANONICAL_THEMES if t != "legal_aid")

# 各主题期望资源量；应急/通用热门包数量少但基础分整体偏高
THEME_QUOTA = {
    "heating": 8,
    "child_companion": 7,
    "chronic_care": 8,
    "elderly_care": 7,
    "food_supply": 7,
    "mental_support": 6,
    "disability_aid": 5,
    "medical_general": 7,
    "emergency_relief": 6,
}


@dataclass
class Resource:
    resource_id: str
    themes: tuple[str, ...]
    beneficiaries: tuple[str, ...]
    region: tuple[str, str, str]
    history_usage: int
    is_cold_start: bool
    base_score: float
    title: str = ""

    def region_text(self) -> str:
        return "/".join(self.region)


@dataclass
class GeneratedData:
    resources: list[Resource]
    demands: list[dict]
    config: dict = field(default_factory=dict)


def _make_resource(index: int, rng: np.random.Generator) -> Resource:
    resource_id = f"R{index:04d}"
    primary_theme = THEMES_TO_GENERATE[index % len(THEMES_TO_GENERATE)]

    # 45% 资源带第二个主题，形成多标签资源（覆盖增益的来源）。
    # 第二主题只在同义组近义主题内挑选，避免单资源跨无关主题造成一轮全覆盖。
    themes = [primary_theme]
    if rng.random() < 0.45:
        related = [
            other
            for members in SYNONYM_GROUPS.values()
            if primary_theme in members
            for other in members
            if other != primary_theme
        ]
        if related:
            extra = related[int(rng.integers(len(related)))]
            themes.append(extra)

    # 服务对象：通用占多数，其余按主题相关性抽样
    if rng.random() < 0.55:
        beneficiaries = ["general"]
    else:
        pick = RESOURCE_BENEFICIARIES[1 + int(rng.integers(len(RESOURCE_BENEFICIARIES) - 1))]
        beneficiaries = [pick]
        if rng.random() < 0.3:
            beneficiaries.append("general")

    region = REGIONS[int(rng.integers(len(REGIONS)))]

    is_cold_start = bool(rng.random() < 0.3)
    if is_cold_start:
        history_usage = 0
    else:
        history_usage = int(rng.integers(1, 120))

    # 基础分：热门应急包整体偏高（0.78~0.98），其余资源 0.25~0.8，
    # 模拟“热门通用物资包被基础排序顶到前列”的场景
    if primary_theme == "emergency_relief":
        base_score = float(0.78 + 0.2 * rng.random())
    elif is_cold_start:
        base_score = float(0.25 + 0.4 * rng.random())
    else:
        base_score = float(0.3 + 0.5 * rng.random())
    base_score = round(base_score, 4)

    title = f"{primary_theme}_资源_{index:03d}"
    return Resource(
        resource_id=resource_id,
        themes=tuple(sorted(set(themes))),
        beneficiaries=tuple(sorted(set(beneficiaries))),
        region=region,
        history_usage=history_usage,
        is_cold_start=is_cold_start,
        base_score=base_score,
        title=title,
    )


def generate_catalog(seed: int = FIXED_SEED) -> list[Resource]:
    """按固定种子生成资源目录，配额由 :data:`THEME_QUOTA` 控制。"""
    rng = np.random.default_rng(seed)
    total = sum(THEME_QUOTA.values())
    resources: list[Resource] = []
    for index in range(total):
        resources.append(_make_resource(index + 1, rng))
    return resources


def generate_demands() -> list[dict]:
    """两类人工标注真值样本 + 一个多批次演示服务点。"""
    return [
        {
            "site_id": "S-CONC-01",
            "sample_type": "concentrated",
            "region": "河北省/石家庄市/正定县",
            "description": (
                "正定县新开服务点，冬季取暖物资缺口很大，需要棉衣棉被等御寒保暖用品；"
                "同时面向社区儿童开展课业辅导与陪伴托管，也希望补充应急物资包。"
            ),
            "ground_truth_themes": ["heating", "child_companion", "emergency_relief"],
            "ground_truth_beneficiaries": ["children", "general"],
            "expectation": (
                "主题集中：热门应急包基础分高，但覆盖缺口约束应先补取暖与儿童陪伴，"
                "热门资源被压到后续位次。"
            ),
        },
        {
            "site_id": "S-DISP-01",
            "sample_type": "dispersed",
            "region": "河北省/唐山市/丰润区",
            "description": (
                "丰润区服务点需求较分散：老人慢性病照护与高血压糖尿病随访、"
                "残疾人康复辅具、留守儿童心理疏导，另有居民提出法律援助与维权咨询，"
                "冬季还需要一批粮油食品、取暖棉衣，并面向独居老人补充养老照护志愿者。"
            ),
            "ground_truth_themes": [
                "chronic_care",
                "disability_aid",
                "child_companion",
                "mental_support",
                "legal_aid",
                "food_supply",
                "heating",
                "elderly_care",
            ],
            "ground_truth_beneficiaries": [
                "elderly",
                "chronic_patient",
                "disabled",
                "children",
                "general",
            ],
            "expectation": (
                "主题分散：8 个需求主题超过列表长度，法律援助目录无资源→资源不足；"
                "至少一个有资源的主题因列表容量被热门/其他资源挤出→排序挤压。"
            ),
        },
        {
            "site_id": "S-BATCH-01",
            "sample_type": "concentrated",
            "region": "山西省/大同市/平城区",
            "description": (
                "平城区服务点为独居老人提供养老照护与慢性病随访，"
                "并需要志愿者提供心理疏导与情绪支持。"
            ),
            "ground_truth_themes": ["elderly_care", "chronic_care", "mental_support"],
            "ground_truth_beneficiaries": ["elderly", "chronic_patient"],
            "expectation": "用于演示同一服务点多批次入库，按批次号区分不覆盖历史。",
        },
    ]


def write_dataset(out_dir: str | Path, seed: int = FIXED_SEED) -> GeneratedData:
    """把整套离线数据落盘，返回内存对象供测试直接使用。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    resources = generate_catalog(seed)
    demands = generate_demands()
    config = DEFAULT_CONFIG

    with (out / "resources.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "resource_id",
                "title",
                "themes",
                "beneficiaries",
                "region",
                "history_usage",
                "is_cold_start",
            ]
        )
        for resource in resources:
            writer.writerow(
                [
                    resource.resource_id,
                    resource.title,
                    "|".join(resource.themes),
                    "|".join(resource.beneficiaries),
                    resource.region_text(),
                    resource.history_usage,
                    int(resource.is_cold_start),
                ]
            )

    with (out / "base_scores.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["resource_id", "base_score"])
        for resource in resources:
            writer.writerow([resource.resource_id, f"{resource.base_score:.4f}"])

    with (out / "demands.json").open("w", encoding="utf-8") as handle:
        json.dump(demands, handle, ensure_ascii=False, indent=2)

    with (out / "coverage_config.json").open("w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)

    return GeneratedData(resources=resources, demands=demands, config=config)


def load_dataset(data_dir: str | Path) -> GeneratedData:
    """从磁盘读取合成数据，资源与基础分按资源标识关联。"""
    data_dir = Path(data_dir)
    resources: list[Resource] = []

    score_rows: dict[str, float] = {}
    with (data_dir / "base_scores.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            score_rows[row["resource_id"]] = float(row["base_score"])

    with (data_dir / "resources.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            province, city, county = row["region"].split("/")
            resources.append(
                Resource(
                    resource_id=row["resource_id"],
                    title=row["title"],
                    themes=tuple(row["themes"].split("|")),
                    beneficiaries=tuple(row["beneficiaries"].split("|")),
                    region=(province, city, county),
                    history_usage=int(row["history_usage"]),
                    is_cold_start=bool(int(row["is_cold_start"])),
                    base_score=score_rows[row["resource_id"]],
                )
            )

    demands = json.loads((data_dir / "demands.json").read_text(encoding="utf-8"))
    config = json.loads((data_dir / "coverage_config.json").read_text(encoding="utf-8"))
    return GeneratedData(resources=resources, demands=demands, config=config)
