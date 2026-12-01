from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


QUERY_INTENT = {
    "skill_terms": [
        {
            "family_id": "F_GRID_STABILITY",
            "canonical": "新能源并网稳定性",
            "aliases": [
                "并网稳定",
                "并网稳定性",
                "new energy grid stability",
                "grid stability",
            ],
            "superset_terms": [
                "高比例新能源并网稳定性分析",
                "新能源并网稳定控制",
            ],
        },
        {
            "family_id": "F_FREQUENCY_SUPPORT",
            "canonical": "电网频率支撑",
            "aliases": ["频率支撑", "frequency support", "电网频率稳定"],
            "superset_terms": ["高比例新能源频率主动支撑"],
        },
        {
            "family_id": "F_HYDROGEN_STORAGE",
            "canonical": "氢能储运安全",
            "aliases": [
                "氢储运安全",
                "hydrogen storage safety",
                "氢能儲運安全",
            ],
            "superset_terms": ["氢能储运安全风险评估"],
        },
        {
            "family_id": "F_LEAK_DETECTION",
            "canonical": "氢气泄漏检测",
            "aliases": ["泄漏检测", "leak detection", "氢泄漏预警", "泄漏预警"],
            "superset_terms": ["氢气泄漏快速检测"],
        },
        {
            "family_id": "F_CARBON_CAPTURE",
            "canonical": "碳捕集封存",
            "aliases": [
                "碳捕集与封存",
                "carbon capture storage",
                "CCS",
                "碳封存",
            ],
            "superset_terms": ["工业碳捕集封存"],
        },
        {
            "family_id": "F_STORAGE_MONITOR",
            "canonical": "封存泄漏监测",
            "aliases": [
                "封存监测",
                "co2监测",
                "carbon storage monitoring",
                "封存泄漏监测",
            ],
            "superset_terms": ["碳封存泄漏长期监测"],
        },
    ],
    "outcome_type_weights": {
        "重点项目": 1.0,
        "软著": 0.75,
        "标准": 0.90,
        "结题报告": 0.60,
        "专利": 0.85,
        "论文": 0.65,
    },
}


def _fullwidth_ascii(text: str) -> str:
    return "".join(
        chr(ord(char) + 0xFEE0)
        if "!" <= char <= "~"
        else char
        for char in text
    )


def _traditional(text: str) -> str:
    replacements = {
        "并": "並",
        "网": "網",
        "稳": "穩",
        "统": "統",
        "术": "術",
        "规": "規",
        "范": "範",
        "储": "儲",
        "运": "運",
        "氢": "氫",
        "测": "測",
        "监": "監",
    }
    return "".join(replacements.get(char, char) for char in text)


def _cosmetic_variant(text: str, rng: random.Random, index: int) -> str:
    """Return a width/Traditional variant that normalizes to the same title."""
    transforms = [text, _traditional(text), _fullwidth_ascii(text)]
    return transforms[rng.randrange(len(transforms))] if index % 3 == 0 else text


def build_input(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    entries = [
        {
            "id": "A01",
            "title": "高比例 新能源 Grid 并网 稳定性 分析",
            "abstract": "面向高比例新能源接入的并网稳定评估与频率主动支撑。",
            "skills": ["高比例新能源并网稳定性分析", "电网频率稳定"],
            "outcome_types": ["重点项目"],
            "source": "项目库",
        },
        {
            "id": "A02",
            "title": "新能源 并网 稳定 控制 软件",
            "abstract": "并网稳定控制软件，包含频率支撑模块。",
            "skills": ["并网稳定", "frequency support"],
            "outcome_types": ["软著"],
            "source": "成果库",
        },
        {
            "id": "A03",
            "title": "新能源 并网 稳定性 技术 规范",
            "abstract": "新能源并网稳定性术语、测试与频率支撑技术要求。",
            "skills": ["新能源并网稳定控制", "电网频率支撑"],
            "outcome_types": ["标准"],
            "source": "标准库",
        },
        {
            "id": "A04",
            "title": "高比例 新能源 GRID 并网 稳定性 分析（修订版）",
            "abstract": "重点项目结题报告的修订版，技能词字段尚未补录。",
            "skills": [],
            "outcome_types": ["结题报告"],
            "source": "结题库",
        },
        {
            "id": "A05",
            "title": "新能源 并网 稳定 监测 平台",
            "abstract": "并网稳定监测平台，成果类型字段待补录。",
            "skills": ["并网稳定性", "频率支撑"],
            "outcome_types": [],
            "source": "平台库",
        },
        {
            "id": "B01",
            "title": "氢能 储运 安全 技术 研究",
            "abstract": "氢能储运安全与泄漏检测技术研究。",
            "skills": ["氢能储运安全", "泄漏检测"],
            "outcome_types": ["重点项目"],
            "source": "项目库",
        },
        {
            "id": "B02",
            "title": "氢能 储运 安全 监测 软件",
            "abstract": "储运安全监测软件，提供泄漏检测告警。",
            "skills": ["氢储运安全", "leak detection"],
            "outcome_types": ["软著"],
            "source": "成果库",
        },
        {
            "id": "B03",
            "title": "氢能 储运 安全 技术 规范",
            "abstract": "氢能储运安全与泄漏检测的标准规范。",
            "skills": ["hydrogen storage safety", "氢泄漏预警"],
            "outcome_types": ["标准"],
            "source": "标准库",
        },
        {
            "id": "B04",
            "title": "氢能 储运 安全 监测 平台",
            "abstract": "储运安全监测平台，成果类型字段缺失。",
            "skills": ["氢能储运安全风险评估", "泄漏检测"],
            "outcome_types": [],
            "source": "平台库",
        },
        {
            "id": "B05",
            "title": "氫能 儲運 安全 技術 研究",
            "abstract": "与 B01 标题相同的繁体重复命中。",
            "skills": ["氢储运安全", "泄漏预警"],
            "outcome_types": ["结题报告"],
            "source": "结题库",
        },
        {
            "id": "B06",
            "title": "氢能 储运 安全 泄漏 预警 系统",
            "abstract": "除氢能主题外还包含电网频率支撑主题面，成果类型不在查询意图内。",
            "skills": ["氢能储运安全", "氢气泄漏检测", "电网频率支撑"],
            "outcome_types": ["会议摘要"],
            "source": "会议库",
        },
        {
            "id": "C01",
            "title": "碳捕集 与 封存 安全 评估",
            "abstract": "工业碳捕集封存安全评估与长期监测。",
            "skills": ["碳捕集与封存", "封存监测"],
            "outcome_types": ["重点项目"],
            "source": "项目库",
        },
        {
            "id": "C02",
            "title": "碳捕集 与 封存 泄漏 监测",
            "abstract": "封存泄漏监测与风险预警。",
            "skills": ["碳封存", "co2监测"],
            "outcome_types": ["结题报告"],
            "source": "结题库",
        },
        {
            "id": "C03",
            "title": "碳捕集 封存 安全 监测 软件",
            "abstract": "封存安全监测软件。",
            "skills": ["CCS", "封存泄漏监测"],
            "outcome_types": ["软著"],
            "source": "成果库",
        },
        {
            "id": "C04",
            "title": "碳捕集 封存 监测 平台",
            "abstract": "封存监测平台，成果类型待补录。",
            "skills": ["carbon capture storage", "carbon storage monitoring"],
            "outcome_types": [],
            "source": "平台库",
        },
        {
            "id": "M01",
            "title": "新能源 材料 待补录 条目",
            "abstract": "技能词和成果类型均未录入，等待人工补录。",
            "skills": [],
            "outcome_types": [],
            "source": "待整理",
        },
        {
            "id": "M02",
            "title": "氢能 标准 待补录 条目（信息不全）",
            "abstract": "技能词和成果类型均未录入，等待人工补录。",
            "skills": [],
            "outcome_types": [],
            "source": "待整理",
        },
    ]

    for index, entry in enumerate(entries):
        entry["title"] = _cosmetic_variant(entry["title"], rng, index)
        if entry["id"] == "A02":
            entry["title"] = "新能源　并网　稳定　控制　软件"

    return {
        "metadata": {
            "generator": "generate_sample.py",
            "seed": seed,
            "scenario": "三个研究方向、缺失字段、重复命中与覆盖缺口",
            "entry_count": len(entries),
        },
        "query_intent": QUERY_INTENT,
        "clustering": {
            "similarity_threshold": 0.37,
            "title_duplicate_threshold": 0.80,
            "threshold_scan": {
                "start": 0.25,
                "stop": 0.65,
                "step": 0.05,
            },
        },
        "entries": entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a deterministic research-entry sample input."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("examples/sample_input.json"),
        help="Output JSON path.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261202,
        help="Fixed pseudo-random seed.",
    )
    args = parser.parse_args()
    data = build_input(args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output} with seed {args.seed}")


if __name__ == "__main__":
    main()
