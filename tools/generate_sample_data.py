#!/usr/bin/env python3
"""Generate deterministic offline sample data for the germplasm review demo."""

from __future__ import annotations

import json
import random
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

LABELS = [
    {"name": "豆科", "type": "parent", "aliases": ["豆科作物", "豆类", "豆类作物"]},
    {"name": "禾本科", "type": "parent", "aliases": ["禾本科作物", "禾谷类", "谷类作物"]},
    {"name": "茄科", "type": "parent", "aliases": ["茄科作物", "茄果类"]},
    {"name": "十字花科", "type": "parent", "aliases": ["十字花科作物", "十字花菜类"]},
    {"name": "大豆", "type": "seed", "parent": "豆科", "aliases": ["黄豆", "毛豆", "黑大豆"]},
    {"name": "菜豆", "type": "seed", "parent": "豆科", "aliases": ["芸豆", "四季豆", "普通菜豆", "菜豆角"]},
    {"name": "绿豆", "type": "seed", "parent": "豆科", "aliases": ["明绿豆", "绿小豆"]},
    {"name": "豌豆", "type": "seed", "parent": "豆科", "aliases": ["青豌豆", "白豌豆"]},
    {"name": "玉米", "type": "seed", "parent": "禾本科", "aliases": ["苞谷", "包谷", "玉蜀黍", "棒子"]},
    {"name": "高粱", "type": "seed", "parent": "禾本科", "aliases": ["蜀黍", "红粮", "红高粱"]},
    {"name": "番茄", "type": "seed", "parent": "茄科", "aliases": ["西红柿", "洋柿子"]},
    {"name": "辣椒", "type": "seed", "parent": "茄科", "aliases": ["海椒", "辣子"]},
    {"name": "油菜", "type": "seed", "parent": "十字花科", "aliases": ["菜籽", "油菜籽"]},
    {"name": "白菜", "type": "seed", "parent": "十字花科", "aliases": ["大白菜", "小白菜"]},
    {"name": "发芽率", "type": "trait", "predictable": False, "aliases": ["出苗率", "萌发率", "发芽"]},
    {"name": "含水率", "type": "trait", "predictable": False, "aliases": ["含水量", "水分", "含水"]},
    {"name": "杂质率", "type": "trait", "predictable": False, "aliases": ["含杂量", "杂质"]},
    {"name": "净度", "type": "trait", "predictable": False, "aliases": ["洁净度"]},
    {"name": "千粒重", "type": "trait", "predictable": False, "aliases": ["粒重"]},
    {"name": "发芽率偏低", "type": "quality", "aliases": ["发芽率偏低", "发芽率低", "发芽偏低", "发芽较差", "出苗率偏低", "萌发率偏低"]},
    {"name": "发芽正常", "type": "quality", "aliases": ["发芽正常", "发芽率正常", "出苗正常", "发芽良好", "出苗率正常"]},
    {"name": "含水率偏高", "type": "quality", "aliases": ["含水率偏高", "含水率较高", "含水偏高", "水分偏高", "水分较高", "含水高"]},
    {"name": "含水正常", "type": "quality", "aliases": ["含水率正常", "含水正常", "水分正常", "含水率适中", "水分适中"]},
    {"name": "杂质率超标", "type": "quality", "aliases": ["杂质率超标", "杂质超标", "含杂量超标", "杂质较多"]},
    {"name": "杂质率正常", "type": "quality", "aliases": ["杂质率正常", "杂质正常", "含杂量正常"]},
    {"name": "千粒重偏低", "type": "quality", "aliases": ["千粒重偏低", "千粒重低", "粒重偏低"]},
    {"name": "千粒重正常", "type": "quality", "aliases": ["千粒重正常", "千粒重达标", "粒重正常"]},
]

PARENT_RULES = [
    ("H101", "豆科", "大豆"),
    ("H102", "豆科", "菜豆"),
    ("H103", "豆科", "绿豆"),
    ("H104", "豆科", "豌豆"),
    ("H111", "禾本科", "玉米"),
    ("H112", "禾本科", "高粱"),
    ("H121", "茄科", "番茄"),
    ("H122", "茄科", "辣椒"),
    ("H131", "十字花科", "油菜"),
    ("H132", "十字花科", "白菜"),
]

EXCLUSIONS = [
    ("X101", "发芽率偏低", "发芽正常"),
    ("X102", "发芽正常", "发芽率偏低"),
    ("X111", "含水率偏高", "含水正常"),
    ("X112", "含水正常", "含水率偏高"),
    ("X121", "杂质率超标", "杂质率正常"),
    ("X122", "杂质率正常", "杂质率超标"),
    ("X131", "千粒重偏低", "千粒重正常"),
    ("X132", "千粒重正常", "千粒重偏低"),
]

SEEDS = {
    "大豆": ("豆科", ["大豆", "黄豆", "毛豆", "黑大豆"]),
    "菜豆": ("豆科", ["菜豆", "芸豆", "四季豆", "普通菜豆"]),
    "绿豆": ("豆科", ["绿豆", "明绿豆"]),
    "豌豆": ("豆科", ["豌豆", "青豌豆"]),
    "玉米": ("禾本科", ["玉米", "苞谷", "包谷", "玉蜀黍"]),
    "高粱": ("禾本科", ["高粱", "蜀黍", "红粮"]),
    "番茄": ("茄科", ["番茄", "西红柿", "洋柿子"]),
    "辣椒": ("茄科", ["辣椒", "海椒", "辣子"]),
    "油菜": ("十字花科", ["油菜", "菜籽", "油菜籽"]),
    "白菜": ("十字花科", ["白菜", "大白菜", "小白菜"]),
}

QUALITY_GROUPS = [
    ("发芽率偏低", ["发芽率偏低", "发芽偏低", "出苗率偏低", "发芽率78%", "发芽率72%"]),
    ("发芽正常", ["发芽正常", "发芽率正常", "出苗率正常", "发芽率95%"]),
    ("含水率偏高", ["含水率偏高", "含水偏高", "水分偏高", "含水率14.2%"]),
    ("含水正常", ["含水正常", "水分正常", "含水率11%", "水分适中"]),
    ("杂质率超标", ["杂质率超标", "杂质超标", "含杂量超标", "杂质较多", "杂质率2.4%"]),
    ("杂质率正常", ["杂质率正常", "杂质正常", "含杂量正常", "杂质率0.6%"]),
    ("千粒重偏低", ["千粒重偏低", "粒重偏低", "千粒重18克"]),
    ("千粒重正常", ["千粒重正常", "千粒重达标", "千粒重32克"]),
]

PREFIXES = ["现收到", "本批", "申请人提交", "库房收到", "这批"]


def catalog_json() -> dict:
    return {
        "version": "seed-catalog-v1",
        "description": "种子类别、质量性状、地方别名、父子关系与互斥关系",
        "labels": LABELS,
        "parent_relations": [
            {"rule_id": rule_id, "parent": parent, "child": child}
            for rule_id, parent, child in PARENT_RULES
        ],
        "mutual_exclusions": [
            {"rule_id": rule_id, "from": left, "to": right}
            for rule_id, left, right in EXCLUSIONS
        ],
    }


def hierarchy_json(invalid: bool = False) -> dict:
    parent_rules = [
        {"rule_id": rule_id, "parent": parent, "child": child}
        for rule_id, parent, child in PARENT_RULES
    ]
    exclusions = [
        {"rule_id": rule_id, "from": left, "to": right}
        for rule_id, left, right in EXCLUSIONS
    ]
    if invalid:
        parent_rules.insert(1, {"rule_id": "H990", "parent": "不存在的豆科亚门", "child": "大豆"})
        parent_rules.append({"rule_id": "H991", "parent": "大豆", "child": "豆科"})
        exclusions = [item for item in exclusions if item["rule_id"] != "X102"]
    return {
        "version": "hierarchy-invalid-v1" if invalid else "hierarchy-v1",
        "labels": [item["name"] for item in LABELS],
        "parent_rules": parent_rules,
        "exclusion_rules": exclusions,
    }


def make_labels(seed_names: list[str], quality_labels: list[str]) -> list[str]:
    labels = set(quality_labels)
    for seed in seed_names:
        labels.add(seed)
        labels.add(SEEDS[seed][0])
    return sorted(labels)


def generate_historical(count: int = 120) -> list[dict]:
    rng = random.Random(20261207)
    seed_names = list(SEEDS)
    quality_pairs = [
        ("发芽率偏低", "发芽正常"),
        ("含水率偏高", "含水正常"),
        ("杂质率超标", "杂质率正常"),
        ("千粒重偏低", "千粒重正常"),
    ]
    surface_by_label = {label: surfaces for label, surfaces in QUALITY_GROUPS}
    applications = []
    for index in range(1, count + 1):
        chosen_seeds = rng.sample(seed_names, rng.choice([1, 1, 2, 2, 3]))
        chosen_qualities = []
        for left, right in quality_pairs:
            if rng.random() < 0.45:
                chosen_qualities.append(rng.choice([left, right]))
        if not chosen_qualities:
            chosen_qualities = [rng.choice(QUALITY_GROUPS)[0]]

        first_alias = rng.choice(SEEDS[chosen_seeds[0]][1])
        prefix = rng.choice(PREFIXES)
        trait_surfaces = [rng.choice(surface_by_label[label]) for label in chosen_qualities]
        body = f"{prefix}{first_alias}保存申请"
        if trait_surfaces:
            body += "，" + "、".join(trait_surfaces)
        if len(chosen_seeds) == 2:
            body += f"，另附{rng.choice(SEEDS[chosen_seeds[1]][1])}一份"
        elif len(chosen_seeds) == 3:
            body += (
                f"，另附{rng.choice(SEEDS[chosen_seeds[1]][1])}与"
                f"{rng.choice(SEEDS[chosen_seeds[2]][1])}各一份"
            )
        body += "。"
        applications.append(
            {
                "application_id": f"H-{index:04d}",
                "text": body,
                "labels": make_labels(chosen_seeds, chosen_qualities),
                "metadata": {"source": "historical", "cohort": index % 5},
            }
        )
    return applications


PENDING_TEXT = [
    ("P-001", "现收到黄豆发芽率偏低、含水偏高，另附苞谷与红粮各一份。"),
    ("P-002", "本批芸豆与菜豆各一份，水分正常，杂质率0.6%。"),
    ("P-003", "申请人提交大豆与玉米，发芽情况待检，水分适中。"),
    ("P-004", "这批黑大豆发芽率72%，含水率14.2%，另附高粱一份。"),
    ("P-005", "现收到西红柿与辣子各一份，杂质较多，需复检。"),
    ("P-006", "小白菜和油菜籽各一份，千粒重正常，出苗正常。"),
    ("P-007", "本批绿豆发芽正常、含水率偏高，附豌豆一份。"),
    ("P-008", "申请人提交玉米、高粱和大豆各一份，发芽率偏低、杂质率超标、千粒重偏低。"),
    ("P-009", "这批豆类作物保存申请，发芽率正常，水分正常，具体种名待核。"),
    ("P-010", "现收到黄豆与芸豆各一份，水分正常、含水率偏高，请复检。"),
    ("P-011", "苞谷发芽率95%，红粮含水正常，另附黑大豆一份。"),
    ("P-012", "本批菜籽杂质率2.4%，粒重偏低，出苗率偏低。"),
]


def generate_pending() -> list[dict]:
    return [
        {
            "application_id": application_id,
            "text": text,
            "labels": [],
            "metadata": {"source": "pending"},
        }
        for application_id, text in PENDING_TEXT
    ]


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    outputs = {
        "seed_catalog.json": catalog_json(),
        "hierarchy_constraints.json": hierarchy_json(False),
        "hierarchy_invalid.json": hierarchy_json(True),
        "historical_applications.json": generate_historical(),
        "pending_applications.json": generate_pending(),
    }
    for name, value in outputs.items():
        with (DATA / name).open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    print(f"wrote {len(outputs)} files to {DATA}")


if __name__ == "__main__":
    main()
