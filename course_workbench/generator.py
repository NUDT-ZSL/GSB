"""Deterministic synthetic catalogue, prerequisite graph, requests, and labels."""

from __future__ import annotations

import itertools
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .taxonomy import INTEREST_CONCEPTS
from .text_utils import display_text, normalize_text, round_score


DOMAIN_ORDER = ["数学基础", "数据科学", "计算机系统", "人工智能", "数字媒体", "机器人"]

TEACHERS = [
    "张伟老师", "李娜老师", "王强老师", "陈静老师", "刘洋老师", "赵敏老师",
    "周涛老师", "孙悦老师", "吴昊老师", "郑洁老师", "冯磊老师", "许晴老师",
]

SLOTS = [
    {"day": "周一", "start": "08:00", "end": "09:40", "period": "上午"},
    {"day": "周一", "start": "13:30", "end": "15:10", "period": "下午"},
    {"day": "周二", "start": "10:00", "end": "11:40", "period": "上午"},
    {"day": "周二", "start": "18:30", "end": "20:10", "period": "晚上"},
    {"day": "周三", "start": "08:00", "end": "09:40", "period": "上午"},
    {"day": "周三", "start": "15:30", "end": "17:10", "period": "下午"},
    {"day": "周四", "start": "10:00", "end": "11:40", "period": "上午"},
    {"day": "周四", "start": "18:30", "end": "20:10", "period": "晚上"},
    {"day": "周五", "start": "08:00", "end": "09:40", "period": "上午"},
    {"day": "周五", "start": "13:30", "end": "15:10", "period": "下午"},
    {"day": "周六", "start": "10:00", "end": "11:40", "period": "上午"},
    {"day": "周日", "start": "19:00", "end": "20:40", "period": "晚上"},
]


# The catalogue is deliberately domain-structured.  Course ids are stable and
# names/synonyms create both easy and intentionally hard recall cases.
BASE_TEMPLATES: List[dict] = [
    # Mathematics
    {"id": "MATH101", "name": "高等数学", "domain": "数学基础", "stage": 1, "interest": "高等数学", "aliases": ["微积分", "数学分析基础"], "kw": ["高等数学", "微积分", "极限", "数学分析"]},
    {"id": "MATH102", "name": "线性代数", "domain": "数学基础", "stage": 1, "interest": "线性代数", "aliases": ["矩阵理论", "线性代数基础"], "kw": ["线性代数", "矩阵", "向量空间", "特征值"]},
    {"id": "MATH103", "name": "概率论与数理统计", "domain": "数学基础", "stage": 2, "interest": "概率统计", "aliases": ["概率统计", "统计推断"], "kw": ["概率论", "数理统计", "概率统计", "统计推断"]},
    {"id": "MATH104", "name": "离散数学", "domain": "数学基础", "stage": 2, "interest": "图论", "aliases": ["离散结构"], "kw": ["离散数学", "集合论", "图论", "逻辑"]},
    {"id": "MATH105", "name": "最优化方法", "domain": "数学基础", "stage": 3, "interest": "最优化", "aliases": ["凸优化", "优化理论"], "kw": ["最优化", "优化方法", "凸优化", "梯度下降"]},
    {"id": "MATH106", "name": "图论与网络模型", "domain": "数学基础", "stage": 3, "interest": "图论", "aliases": ["图论", "网络模型"], "kw": ["图论", "图算法", "网络模型", "最短路"]},
    {"id": "MATH107", "name": "数值分析", "domain": "数学基础", "stage": 3, "interest": "数值分析", "aliases": ["数值计算", "数值方法"], "kw": ["数值分析", "数值计算", "误差分析", "迭代法"]},
    {"id": "MATH108", "name": "数学建模", "domain": "数学基础", "stage": 4, "interest": "高等数学", "aliases": ["建模实践"], "kw": ["数学建模", "模型", "微积分", "优化"]},

    # Data science
    {"id": "DS101", "name": "程序设计基础", "domain": "数据科学", "stage": 1, "interest": "程序设计", "aliases": ["Python编程", "编程入门"], "kw": ["程序设计", "编程", "Python", "代码实现"]},
    {"id": "DS102", "name": "数据结构与算法", "domain": "数据科学", "stage": 1, "interest": "数据结构", "aliases": ["数据结构", "算法基础"], "kw": ["数据结构", "算法基础", "链表", "二叉搜索树"]},
    {"id": "DS103", "name": "数据库系统", "domain": "数据科学", "stage": 2, "interest": "数据库", "aliases": ["SQL数据库", "关系数据库"], "kw": ["数据库", "SQL", "数据管理", "事务"]},
    {"id": "DS104", "name": "算法设计与分析", "domain": "数据科学", "stage": 2, "interest": "算法", "aliases": ["算法设计", "算法分析"], "kw": ["算法设计", "算法分析", "复杂度", "图算法"]},
    {"id": "DS105", "name": "数据挖掘", "domain": "数据科学", "stage": 3, "interest": "数据挖掘", "aliases": ["知识发现", "KDD"], "kw": ["数据挖掘", "知识发现", "关联规则", "聚类"]},
    {"id": "DS106", "name": "大数据分析", "domain": "数据科学", "stage": 3, "interest": "大数据", "aliases": ["海量数据分析", "分布式数据处理"], "kw": ["大数据", "大数据分析", "海量数据", "分布式数据处理"]},
    {"id": "DS107", "name": "信息检索技术", "domain": "数据科学", "stage": 3, "interest": "信息检索", "aliases": ["搜索引擎技术", "检索系统"], "kw": ["信息检索", "搜索引擎", "检索系统", "倒排索引"]},
    {"id": "DS108", "name": "数据可视化与叙事", "domain": "数据科学", "stage": 4, "interest": "大数据", "aliases": ["可视化分析"], "kw": ["数据可视化", "大数据分析", "图表", "叙事"]},

    # Computer systems
    {"id": "SYS101", "name": "计算机系统导论", "domain": "计算机系统", "stage": 1, "interest": "操作系统", "aliases": ["系统基础"], "kw": ["计算机系统", "操作系统", "硬件", "软件"]},
    {"id": "SYS102", "name": "操作系统", "domain": "计算机系统", "stage": 1, "interest": "操作系统", "aliases": ["OS", "操作系统原理"], "kw": ["操作系统", "进程管理", "内存管理", "文件系统"]},
    {"id": "SYS103", "name": "计算机网络", "domain": "计算机系统", "stage": 2, "interest": "计算机网络", "aliases": ["网络通信", "网络协议"], "kw": ["计算机网络", "网络通信", "TCP/IP", "网络协议"]},
    {"id": "SYS104", "name": "分布式系统", "domain": "计算机系统", "stage": 3, "interest": "分布式系统", "aliases": ["分布式计算", "集群系统"], "kw": ["分布式系统", "分布式", "集群", "共识算法"]},
    {"id": "SYS105", "name": "云计算技术", "domain": "计算机系统", "stage": 3, "interest": "云计算", "aliases": ["云平台", "容器技术"], "kw": ["云计算", "云平台", "容器", "虚拟化"]},
    {"id": "SYS106", "name": "软件工程", "domain": "计算机系统", "stage": 2, "interest": "软件工程", "aliases": ["软件开发流程", "软件测试"], "kw": ["软件工程", "开发流程", "软件测试", "项目管理"]},
    {"id": "SYS107", "name": "信息安全", "domain": "计算机系统", "stage": 3, "interest": "信息安全", "aliases": ["网络安全", "系统安全"], "kw": ["信息安全", "网络安全", "密码学", "系统安全"]},
    {"id": "SYS108", "name": "编译原理", "domain": "计算机系统", "stage": 4, "interest": "编译原理", "aliases": ["编译器设计", "语法分析"], "kw": ["编译原理", "编译器", "语法分析", "代码生成"]},

    # Artificial intelligence
    {"id": "AI101", "name": "人工智能导论", "domain": "人工智能", "stage": 1, "interest": "人工智能", "aliases": ["AI导论", "智能系统导论"], "kw": ["人工智能", "AI", "智能系统", "智能科学"]},
    {"id": "AI102", "name": "机器学习导论", "domain": "人工智能", "stage": 2, "interest": "机器学习", "aliases": ["ML入门", "统计学习导论"], "kw": ["机器学习", "ML", "统计学习", "模型训练"]},
    {"id": "AI103", "name": "深度学习基础", "domain": "人工智能", "stage": 3, "interest": "深度学习", "aliases": ["神经网络基础", "表示学习"], "kw": ["深度学习", "神经网络", "表示学习", "DL"]},
    {"id": "AI104", "name": "计算机视觉", "domain": "人工智能", "stage": 3, "interest": "计算机视觉", "aliases": ["视觉感知", "CV"], "kw": ["计算机视觉", "视觉感知", "图像识别", "图像处理"]},
    {"id": "AI105", "name": "自然语言处理", "domain": "人工智能", "stage": 3, "interest": "自然语言处理", "aliases": ["NLP导论", "语言模型技术"], "kw": ["自然语言处理", "NLP", "语言模型", "文本处理"]},
    {"id": "AI106", "name": "模式识别与智能系统", "domain": "人工智能", "stage": 3, "interest": "机器学习", "aliases": ["模式识别", "智能分类系统"], "kw": ["模式识别", "机器学习", "分类器", "特征工程"]},
    {"id": "AI107", "name": "推荐系统导论", "domain": "人工智能", "stage": 4, "interest": "推荐系统", "aliases": ["个性化推荐", "推荐算法"], "kw": ["推荐系统", "个性化推荐", "推荐算法", "召回排序"]},
    {"id": "AI108", "name": "强化学习基础", "domain": "人工智能", "stage": 4, "interest": "强化学习", "aliases": ["RL入门", "智能决策"], "kw": ["强化学习", "RL", "智能决策", "序贯决策"]},

    # Digital media
    {"id": "MED101", "name": "数字媒体导论", "domain": "数字媒体", "stage": 1, "interest": "交互设计", "aliases": ["数字内容", "媒体技术导论"], "kw": ["数字媒体", "内容创作", "交互设计", "用户体验"]},
    {"id": "MED102", "name": "交互设计基础", "domain": "数字媒体", "stage": 2, "interest": "交互设计", "aliases": ["UX基础", "界面设计"], "kw": ["交互设计", "用户体验", "UX", "界面设计"]},
    {"id": "MED103", "name": "计算机图形学", "domain": "数字媒体", "stage": 3, "interest": "计算机图形学", "aliases": ["图形学", "渲染技术"], "kw": ["计算机图形学", "图形学", "渲染", "三维建模"]},
    {"id": "MED104", "name": "游戏设计", "domain": "数字媒体", "stage": 3, "interest": "游戏设计", "aliases": ["游戏开发", "关卡设计"], "kw": ["游戏设计", "游戏开发", "交互体验", "关卡"]},
    {"id": "MED105", "name": "用户研究与体验", "domain": "数字媒体", "stage": 3, "interest": "人机交互", "aliases": ["用户研究", "体验评估"], "kw": ["用户研究", "人机交互", "HCI", "体验评估"]},
    {"id": "MED106", "name": "虚拟现实技术", "domain": "数字媒体", "stage": 4, "interest": "虚拟现实", "aliases": ["VR技术", "增强现实"], "kw": ["虚拟现实", "VR", "增强现实", "AR"]},
    {"id": "MED107", "name": "三维建模与动画", "domain": "数字媒体", "stage": 4, "interest": "计算机图形学", "aliases": ["三维建模", "动画原理"], "kw": ["三维建模", "动画", "渲染", "计算机图形学"]},
    {"id": "MED108", "name": "视觉计算", "domain": "数字媒体", "stage": 4, "interest": "计算机视觉", "aliases": ["图像处理", "视觉媒体"], "kw": ["视觉计算", "计算机视觉", "图像处理", "渲染"]},

    # Robotics
    {"id": "ROB101", "name": "机器人学导论", "domain": "机器人", "stage": 1, "interest": "机器人", "aliases": ["机器人基础", "机器人技术"], "kw": ["机器人", "机器人学", "运动学", "感知"]},
    {"id": "ROB102", "name": "控制原理", "domain": "机器人", "stage": 2, "interest": "控制原理", "aliases": ["自动控制", "控制理论"], "kw": ["控制原理", "自动控制", "控制理论", "反馈"]},
    {"id": "ROB103", "name": "机器人感知", "domain": "机器人", "stage": 3, "interest": "机器人", "aliases": ["机器人视觉", "感知系统"], "kw": ["机器人", "计算机视觉", "视觉感知", "传感器"]},
    {"id": "ROB104", "name": "运动规划", "domain": "机器人", "stage": 3, "interest": "机器人", "aliases": ["路径规划", "运动控制"], "kw": ["运动规划", "路径规划", "机器人", "算法设计"]},
    {"id": "ROB105", "name": "嵌入式系统", "domain": "机器人", "stage": 3, "interest": "操作系统", "aliases": ["嵌入式开发", "实时系统"], "kw": ["嵌入式系统", "实时系统", "操作系统", "硬件"]},
    {"id": "ROB106", "name": "人机交互", "domain": "机器人", "stage": 3, "interest": "人机交互", "aliases": ["HCI", "交互系统"], "kw": ["人机交互", "HCI", "用户体验", "机器人"]},
    {"id": "ROB107", "name": "自主系统", "domain": "机器人", "stage": 4, "interest": "机器人", "aliases": ["自主机器人", "无人系统"], "kw": ["自主系统", "机器人", "智能决策", "控制"]},
    {"id": "ROB108", "name": "智能控制", "domain": "机器人", "stage": 4, "interest": "控制原理", "aliases": ["智能控制器", "自适应控制"], "kw": ["智能控制", "控制原理", "自动控制", "智能决策"]},
]


EQUIVALENT_PAIRS = [("AI102", "AI106"), ("MED101", "MED102"), ("MED103", "MED107")]


ERROR_CODES = {
    "EMPTY_REQUEST": 1001,
    "COURSE_MISSING_FIELD": 1002,
    "PREREQUISITE_CYCLE": 1003,
    "DUPLICATE_COURSE_ID": 1004,
    "REQUEST_MISSING_FIELD": 1005,
    "INVALID_JSON": 1006,
}


def _course_code(domain: str) -> str:
    return {
        "数学基础": "MATH",
        "数据科学": "DS",
        "计算机系统": "SYS",
        "人工智能": "AI",
        "数字媒体": "MED",
        "机器人": "ROB",
    }[domain]


def _base_courses_ordered() -> List[dict]:
    by_domain: Dict[str, List[dict]] = defaultdict(list)
    for template in BASE_TEMPLATES:
        by_domain[template["domain"]].append(template)
    for domain in by_domain:
        by_domain[domain].sort(key=lambda item: (item["stage"], item["id"]))

    ordered: List[dict] = []
    max_stage = max(template["stage"] for template in BASE_TEMPLATES)
    for stage in range(1, max_stage + 1):
        for domain in DOMAIN_ORDER:
            for template in by_domain[domain]:
                if template["stage"] == stage:
                    ordered.append(dict(template))
    return ordered


def _with_extras(course_count: int) -> List[dict]:
    if course_count < 1:
        raise ValueError("course_count must be at least 1")
    base = _base_courses_ordered()
    result = [dict(item) for item in base[:course_count]]
    if course_count <= len(base):
        return result

    extra_round = 1
    used_ids = {item["id"] for item in result}
    while len(result) < course_count:
        added = 0
        for template in base:
            if len(result) >= course_count:
                break
            prefix = _course_code(template["domain"])
            numeric = int(template["id"][len(prefix):])
            candidate = numeric + 10 * extra_round
            while f"{prefix}{candidate}" in used_ids:
                candidate += 1
            identifier = f"{prefix}{candidate}"
            used_ids.add(identifier)
            clone = dict(template)
            clone["id"] = identifier
            clone["name"] = f"{template['name']}（专题{extra_round + 1}）"
            clone["aliases"] = [f"{alias}专题{extra_round + 1}" for alias in template["aliases"]]
            clone["stage"] = template["stage"] + extra_round * 5
            clone["extra_round"] = extra_round
            result.append(clone)
            added += 1
        if added == 0:
            break
        extra_round += 1
    return result


def _assign_levels(courses: Sequence[dict], prereq_depth: int) -> Dict[str, int]:
    """Map domain-local order to a small number of prerequisite levels."""

    depth = max(2, int(prereq_depth))
    grouped: Dict[str, List[str]] = defaultdict(list)
    for course in courses:
        grouped[course["domain"]].append(course["id"])
    levels: Dict[str, int] = {}
    for domain, identifiers in grouped.items():
        total = len(identifiers)
        for ordinal, identifier in enumerate(identifiers):
            levels[identifier] = 1 + (ordinal * depth) // max(1, total)
    return levels


def _requirements_for_course(
    course: dict,
    courses: Sequence[dict],
    levels: Dict[str, int],
    rng: random.Random,
    prereq_depth: int,
) -> List[dict]:
    if prereq_depth <= 0:
        return []

    current_level = levels[course["id"]]
    earlier_same = [
        item for item in courses
        if item["id"] != course["id"]
        and item["domain"] == course["domain"]
        and levels[item["id"]] <= current_level
        and _course_rank(item["id"], courses) < _course_rank(course["id"], courses)
    ]
    lower_same = [item for item in earlier_same if levels[item["id"]] < current_level]
    main_pool = lower_same or earlier_same

    groups: List[dict] = []
    if main_pool:
        chosen = rng.choice(sorted(main_pool, key=lambda item: item["id"]))
        options = [chosen["id"]]
        if rng.random() < 0.42:
            alternatives = [
                item["id"] for item in main_pool
                if item["id"] != chosen["id"]
            ]
            if alternatives:
                options.append(sorted(alternatives)[0])
        groups.append(
            {
                "group_id": f"{course['id']}-G1",
                "kind": "any_of" if len(options) > 1 else "required",
                "options": sorted(options, key=_course_sort_key),
                "note": "同域先修；任一路径满足即可" if len(options) > 1 else "同域主先修",
            }
        )

    # A second, cross-domain foundation requirement on advanced courses.
    if current_level >= 2 and course["domain"] != "数学基础" and rng.random() < 0.36:
        foundations = [
            item for item in courses
            if item["domain"] in {"数学基础", "数据科学"}
            and _course_rank(item["id"], courses) < _course_rank(course["id"], courses)
            and levels[item["id"]] < current_level
        ]
        if foundations:
            foundation = rng.choice(sorted(foundations, key=lambda item: item["id"]))
            groups.append(
                {
                    "group_id": f"{course['id']}-G2",
                    "kind": "required",
                    "options": [foundation["id"]],
                    "note": "跨域基础先修",
                }
            )
    return groups


def _course_rank(identifier: str, courses: Sequence[dict]) -> int:
    # IDs are ordered by their position in the generated catalogue.
    for index, item in enumerate(courses):
        if item.get("id", item.get("course_id")) == identifier:
            return index
    return -1


def _course_sort_key(identifier: str) -> Tuple[str, str]:
    return (identifier, identifier)


def _prerequisite_satisfied(course_id: str, completed: Set[str], requirements: Dict[str, List[dict]]) -> bool:
    for group in requirements.get(course_id, []):
        if not any(option in completed for option in group.get("options", [])):
            return False
    return True


def _description_for_course(course: dict) -> str:
    domain = course["domain"]
    interest = course["interest"]
    keywords = course["kw"]
    if domain == "数学基础":
        return (
            f"面向应用型人才培养，系统讲授{keywords[0]}的核心方法，"
            f"内容包括{keywords[1]}、{keywords[2]}与{keywords[3]}，为{interest}方向提供数学基础。"
        )
    if domain == "数据科学":
        return (
            f"围绕{interest}与数据分析实践，学习{keywords[0]}、{keywords[1]}、"
            f"{keywords[2]}和{keywords[3]}，通过课程项目训练可复用的数据处理能力。"
        )
    if domain == "计算机系统":
        return (
            f"从原理到工程实践讲授{keywords[0]}，覆盖{keywords[1]}、{keywords[2]}与{keywords[3]}，"
            f"强调系统设计、性能分析和故障定位。"
        )
    if domain == "人工智能":
        return (
            f"聚焦{interest}方向，讲解{keywords[0]}、{keywords[1]}、{keywords[2]}及{keywords[3]}，"
            f"结合真实数据案例训练模型设计与评估。"
        )
    if domain == "数字媒体":
        return (
            f"面向数字内容与体验设计，围绕{interest}学习{keywords[0]}、{keywords[1]}、"
            f"{keywords[2]}和{keywords[3]}，并完成作品集项目。"
        )
    return (
        f"面向智能机器人方向，讲授{keywords[0]}、{keywords[1]}、{keywords[2]}与{keywords[3]}，"
        f"强调感知、决策和系统集成。"
    )


def generate_samples(
    output_dir: Path,
    *,
    seed: int = 20261204,
    course_count: int = 60,
    prereq_depth: int = 4,
    capacity_tight_ratio: float = 0.28,
    request_count: int = 24,
    include_invalid: bool = False,
) -> dict:
    """Write a reproducible sample corpus and return generation metadata."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    course_specs = _with_extras(course_count)
    levels = _assign_levels(course_specs, prereq_depth)

    # Build prerequisite requirements before assigning requests so labels can
    # use exactly the same graph as the runtime.
    requirements: Dict[str, List[dict]] = {}
    for course in course_specs:
        requirements[course["id"]] = _requirements_for_course(
            course, course_specs, levels, rng, prereq_depth
        )

    equivalent_map: Dict[str, List[str]] = defaultdict(list)
    for left, right in EQUIVALENT_PAIRS:
        if left in {item["id"] for item in course_specs} and right in {item["id"] for item in course_specs}:
            equivalent_map[left].append(right)
            equivalent_map[right].append(left)

    teachers = list(TEACHERS)
    slots = list(SLOTS)
    rng.shuffle(teachers)
    rng.shuffle(slots)

    tight_count = int(round(max(0.0, min(1.0, capacity_tight_ratio)) * len(course_specs)))
    tight_ids = set(sorted(rng.sample([item["id"] for item in course_specs], tight_count))) if tight_count else set()

    courses: List[dict] = []
    for index, spec in enumerate(course_specs):
        course_id = spec["id"]
        capacity = rng.choice([24, 28, 30, 32, 36, 40, 48])
        if course_id in tight_ids:
            enrolled = capacity
        else:
            enrolled = rng.randint(max(8, int(capacity * 0.18)), max(8, int(capacity * 0.82)))
            if capacity - enrolled == 0:
                enrolled = max(0, capacity - 1)
        course = {
            "course_id": course_id,
            "name": spec["name"],
            "description": _description_for_course(spec),
            "teacher": teachers[index % len(teachers)],
            "schedule": [dict(slots[index % len(slots)])],
            "credits": rng.choice([2, 3, 3, 3, 4]),
            "capacity": capacity,
            "enrolled": enrolled,
            "category": spec["domain"],
            "primary_concept": spec["interest"],
            "keywords": list(spec["kw"]),
            "aliases": list(spec["aliases"]),
            "level": levels[course_id],
        }
        if equivalent_map.get(course_id):
            course["equivalent_courses"] = sorted(equivalent_map[course_id])
        if spec.get("extra_round"):
            course["original_course_id"] = spec["id"]
        courses.append(course)

    prerequisites = [
        {"course_id": course["id"], "requirements": requirements[course["id"]]}
        for course in course_specs
        if requirements[course["id"]]
    ]

    courses_by_id = {course["course_id"]: course for course in courses}
    requests, completed_records, labels = _generate_requests(
        courses,
        requirements,
        seeds=seed,
        request_count=request_count,
        include_invalid=include_invalid,
    )

    _write_json(output_dir / "courses.json", courses)
    _write_json(output_dir / "prerequisites.json", prerequisites)
    _write_json(output_dir / "completed.json", completed_records)
    _write_json(output_dir / "requests.json", requests)
    _write_json(output_dir / "labels.json", labels)

    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "parameters": {
            "course_count": course_count,
            "prereq_depth": prereq_depth,
            "capacity_tight_ratio": capacity_tight_ratio,
            "request_count": request_count,
            "include_invalid": include_invalid,
        },
        "counts": {
            "courses": len(courses),
            "prerequisite_records": len(prerequisites),
            "students": len(completed_records),
            "requests": len(requests),
            "labeled_requests": len(labels),
            "capacity_tight_courses": len(tight_ids),
        },
        "course_ids": sorted(courses_by_id),
        "files": {},
    }
    _write_json(output_dir / "manifest.json", manifest)

    # Hashes are recorded separately in the runtime manifest; generator keeps
    # file content itself deterministic and free of timestamps.
    return manifest


def _generate_requests(
    courses: Sequence[dict],
    requirements: Dict[str, List[dict]],
    *,
    seeds: int,
    request_count: int,
    include_invalid: bool,
) -> Tuple[List[dict], List[dict], List[dict]]:
    rng = random.Random(seeds * 1000003 + request_count + 17)
    course_ids = [course["course_id"] for course in courses]
    courses_by_id = {course["course_id"]: course for course in courses}
    by_domain: Dict[str, List[str]] = defaultdict(list)
    by_interest: Dict[str, List[str]] = defaultdict(list)
    for course in courses:
        by_domain[course["category"]].append(course["course_id"])
        by_interest[str(course.get("primary_concept", ""))].append(course["course_id"])

    targets: List[str] = []
    advanced = [course["course_id"] for course in courses if int(course.get("level", 1)) >= 2]
    pool = advanced or course_ids
    open_pool = [
        cid for cid in pool
        if int(courses_by_id[cid].get("capacity", 0)) - int(courses_by_id[cid].get("enrolled", 0)) > 0
    ]
    open_set = set(open_pool)
    full_pool = [cid for cid in pool if cid not in open_set]
    if not open_pool:
        open_pool = list(pool)
    for index in range(request_count):
        # Cover different domains before repeating random choices.
        use_full = bool(full_pool) and request_count >= 6 and (index + 1) % 7 == 0
        candidate_pool = full_pool if use_full else open_pool
        candidates = candidate_pool[index % len(candidate_pool):] + candidate_pool[:index % len(candidate_pool)]
        targets.append(rng.choice(candidates))

    requests: List[dict] = []
    completed_records: List[dict] = []
    labels: List[dict] = []

    for index, target_id in enumerate(targets, start=1):
        request_id = f"R{index:03d}"
        student_id = f"S{index:03d}"
        target = courses_by_id[target_id]
        interest = str(target.get("primary_concept") or target.get("category") or "综合")
        if interest not in INTEREST_CONCEPTS:
            interest = target.get("category", "综合")

        completed, missing_group = _choose_completed(target_id, requirements, courses, rng)
        missing_prereq_info = index == max(1, request_count // 7)
        if missing_prereq_info:
            completed = set()

        extra_same_domain = [
            cid for cid in by_domain.get(target["category"], [])
            if cid not in completed and cid != target_id
        ]
        if extra_same_domain and not missing_group:
            for cid in sorted(extra_same_domain)[: rng.randint(0, 2)]:
                completed.add(cid)

        # Prefer courses that appear before the target in the catalogue.
        rank_target = _course_rank(target_id, courses)
        completed = {
            cid for cid in completed
            if _course_rank(cid, courses) < rank_target or cid not in course_ids
        }
        completed_sorted = sorted(completed, key=lambda cid: (_course_rank(cid, courses), cid))

        credit_limit = int(target.get("credits", 3)) + rng.choice([2, 3, 4, 6, 8])
        target_slot = target["schedule"][0]
        mode_roll = rng.random()
        ambiguous_time = False
        teacher_pref: Optional[str] = None

        if index % 11 == 0:
            # No catalogue slot is scheduled for Saturday afternoon.  This
            # request intentionally exercises the uncovered-requirement path.
            time_text = "我周六下午有空，希望安排在这段时间。"
        elif mode_roll < 0.42:
            time_text = (
                f"我{target_slot['day']}{target_slot['period']}有空，希望安排在这段时间。"
            )
        elif mode_roll < 0.68:
            other_slot = rng.choice([slot for slot in SLOTS if slot["day"] != target_slot["day"]])
            time_text = (
                f"我{other_slot['day']}{other_slot['period']}没空，其他时间都可以。"
            )
        elif mode_roll < 0.83:
            time_text = "时间比较灵活，周末也可以。"
            ambiguous_time = True
        else:
            time_text = f"希望安排在工作日{target_slot['period']}。"

        if rng.random() < 0.28:
            teacher_pref = target["teacher"]
            time_text += f"如果由{teacher_pref}授课就更好。"

        credit_text = rng.choice(
            [
                f"总学分不超过{credit_limit}分。",
                f"最好控制在{credit_limit}学分以内。",
                f"最多选{credit_limit}学分的课。",
            ]
        )

        target_name = target["name"]
        if rng.random() < 0.24:
            target_name = rng.choice(target.get("aliases", [target_name]))
        completed_text = "、".join(courses_by_id[cid]["name"] for cid in completed_sorted)
        if completed_text:
            completion_clause = f"已修课程：{completed_text}。"
        else:
            completion_clause = "之前没有修过相关课程，先修情况也不太清楚。"

        template_index = index % 4
        if template_index == 0:
            text = (
                f"{student_id}对{interest}方向感兴趣，想学{target_name}。"
                f"{time_text}{credit_text}{completion_clause}"
            )
        elif template_index == 1:
            text = (
                f"想选{target_name}，兴趣是{interest}。{time_text}{credit_text}"
                f"{completion_clause}"
            )
        elif template_index == 2:
            text = (
                f"希望补强{interest}，优先{target_name}；{time_text}{credit_text}"
                f"{completion_clause}"
            )
        else:
            text = (
                f"目标课程是{target_name}，方向为{interest}。{time_text}{credit_text}"
                f"{completion_clause}"
            )

        request = {
            "request_id": request_id,
            "student_id": student_id,
            "text": text,
            "completed_courses": completed_sorted,
        }
        requests.append(request)
        completed_records.append(
            {
                "student_id": student_id,
                "completed_courses": completed_sorted,
                "completed_credits": sum(int(courses_by_id[cid].get("credits", 0)) for cid in completed_sorted),
            }
        )

        grades = _grade_labels(
            target_id,
            target,
            completed,
            requirements,
            courses,
            interest,
            target_slot,
            credit_limit,
            teacher_pref,
        )
        relevant = sorted([cid for cid, grade in grades.items() if grade >= 2], key=lambda cid: (_rank_for_id(cid, courses), cid))
        labels.append(
            {
                "request_id": request_id,
                "student_id": student_id,
                "target_course": target_id,
                "grades": grades,
                "relevant_courses": relevant,
                "notes": (
                    "确定性人工规则标注：目标课、等价替代、同兴趣可修课程与可满足时段优先。"
                    + ("存在先修缺口。" if missing_group else "")
                    + ("请求未提供先修记录。" if missing_prereq_info else "")
                ),
            }
        )

    if include_invalid and requests:
        requests.append(
            {
                "request_id": "R-EMPTY",
                "student_id": "S-EMPTY",
                "text": "",
                "completed_courses": [],
            }
        )
        completed_records.append(
            {"student_id": "S-EMPTY", "completed_courses": [], "completed_credits": 0}
        )
        labels.append(
            {
                "request_id": "R-EMPTY",
                "student_id": "S-EMPTY",
                "target_course": None,
                "grades": {},
                "relevant_courses": [],
                "notes": "用于验证空请求隔离。",
            }
        )
    return requests, completed_records, labels


def _choose_completed(
    target_id: str,
    requirements: Dict[str, List[dict]],
    courses: Sequence[dict],
    rng: random.Random,
) -> Tuple[Set[str], Optional[str]]:
    completed: Set[str] = set()
    missing_group: Optional[str] = None
    groups = requirements.get(target_id, [])
    omit_index = None
    if groups and rng.random() < 0.22:
        omit_index = rng.randrange(len(groups))
        missing_group = groups[omit_index]["group_id"]
    for group_index, group in enumerate(groups):
        if group_index == omit_index:
            continue
        options = group.get("options", [])
        if options:
            chosen = rng.choice(sorted(options))
            completed.add(chosen)
            _close_prerequisite_chain(chosen, requirements, completed, rng)

    # Add realistic earlier background courses.
    related_domains = {
        course.get("category", "") for course in courses
        if course["course_id"] == target_id
    }
    foundations = [
        course["course_id"]
        for course in courses
        if course["course_id"] != target_id
        and _course_rank(course["course_id"], courses) < _course_rank(target_id, courses)
        and (
            course.get("category") in related_domains
            or course.get("category") in {"数学基础", "数据科学"}
        )
    ]
    if foundations:
        sample_size = min(len(foundations), rng.randint(2, 5))
        for chosen in sorted(rng.sample(foundations, sample_size)):
            completed.add(chosen)
            _close_prerequisite_chain(chosen, requirements, completed, rng)
    return completed, missing_group


def _close_prerequisite_chain(
    course_id: str,
    requirements: Dict[str, List[dict]],
    completed: Set[str],
    rng: random.Random,
    visiting: Optional[Set[str]] = None,
) -> None:
    """Complete a realistic prerequisite closure for an already-taken course."""

    visiting = set(visiting or ())
    if course_id in visiting:
        return
    visiting.add(course_id)
    for group in requirements.get(course_id, []):
        options = list(group.get("options", []))
        if not options:
            continue
        option = rng.choice(sorted(options))
        if option in completed:
            continue
        completed.add(option)
        _close_prerequisite_chain(option, requirements, completed, rng, visiting)


def _grade_labels(
    target_id: str,
    target: dict,
    completed: Set[str],
    requirements: Dict[str, List[dict]],
    courses: Sequence[dict],
    interest: str,
    target_slot: dict,
    credit_limit: int,
    teacher_pref: Optional[str],
) -> Dict[str, int]:
    target_ok = _prerequisite_satisfied(target_id, completed, requirements)
    target_open = int(target["capacity"]) - int(target["enrolled"]) > 0
    equivalents = set(target.get("equivalent_courses", []))
    grades: Dict[str, int] = {}
    for course in courses:
        cid = course["course_id"]
        if cid in completed:
            continue
        ok = _prerequisite_satisfied(cid, completed, requirements)
        open_seat = int(course["capacity"]) - int(course["enrolled"]) > 0
        same_interest = course.get("primary_concept") == interest
        related_interest = any(term in course.get("keywords", []) for term in target.get("keywords", []))
        schedule_match = any(
            slot["day"] == target_slot["day"] and slot["period"] == target_slot["period"]
            for slot in course.get("schedule", [])
        )
        credit_ok = int(course.get("credits", 0)) <= credit_limit
        teacher_ok = not teacher_pref or course.get("teacher") == teacher_pref
        if cid == target_id:
            grade = 4 if target_ok and target_open and credit_ok and teacher_ok else 1
        elif cid in equivalents:
            grade = 3 if ok and open_seat and credit_ok else 1
        elif same_interest and ok and open_seat and credit_ok:
            grade = 2 + (1 if schedule_match or teacher_ok else 0)
        elif related_interest and ok and open_seat and credit_ok:
            grade = 2
        elif ok and open_seat and credit_ok and course.get("category") == target.get("category"):
            grade = 1 + (1 if schedule_match else 0)
        else:
            grade = 0
        if grade > 0:
            grades[cid] = min(4, grade)
    return {cid: grades[cid] for cid in sorted(grades, key=lambda cid: (_rank_for_id(cid, courses), cid))}


def _rank_for_id(identifier: str, courses: Sequence[dict]) -> int:
    return _course_rank(identifier, courses)


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )

