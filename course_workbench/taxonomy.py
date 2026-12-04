"""Small, deterministic domain vocabulary shared by generation and parsing."""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Set


# Canonical interest label -> surface forms.  The list is deliberately kept
# compact: it powers lightweight, offline synonym expansion rather than a
# general-purpose NLP model.
INTEREST_CONCEPTS: Dict[str, List[str]] = {
    "人工智能": ["人工智能", "AI", "智能系统", "智能科学"],
    "机器学习": ["机器学习", "ML", "统计学习", "学习算法", "模型训练"],
    "深度学习": ["深度学习", "神经网络", "表示学习", "DL"],
    "计算机视觉": ["计算机视觉", "视觉感知", "图像识别", "CV", "图像处理"],
    "自然语言处理": ["自然语言处理", "NLP", "语言模型", "文本处理", "文本挖掘"],
    "推荐系统": ["推荐系统", "个性化推荐", "推荐算法", "召回排序"],
    "数据挖掘": ["数据挖掘", "知识发现", "KDD", "关联规则"],
    "大数据": ["大数据", "大数据分析", "海量数据", "分布式数据处理"],
    "信息检索": ["信息检索", "搜索引擎", "检索系统"],
    "强化学习": ["强化学习", "RL", "智能决策", "序贯决策"],
    "程序设计": ["程序设计", "编程", "Python", "代码实现", "软件开发"],
    "数据结构": ["数据结构", "算法基础", "链表", "二叉搜索树"],
    "算法": ["算法设计", "算法分析", "复杂度", "图算法"],
    "数据库": ["数据库", "SQL", "数据管理", "关系数据库"],
    "操作系统": ["操作系统", "OS", "进程管理", "内存管理"],
    "计算机网络": ["计算机网络", "网络通信", "TCP/IP", "网络协议"],
    "分布式系统": ["分布式系统", "分布式", "集群", "共识算法"],
    "云计算": ["云计算", "云平台", "容器", "虚拟化"],
    "软件工程": ["软件工程", "开发流程", "软件测试", "项目管理"],
    "信息安全": ["信息安全", "网络安全", "密码学", "系统安全"],
    "编译原理": ["编译原理", "编译器", "语法分析", "代码生成"],
    "高等数学": ["高等数学", "微积分", "数学分析"],
    "线性代数": ["线性代数", "矩阵", "向量空间"],
    "概率统计": ["概率论", "数理统计", "概率统计", "统计推断"],
    "最优化": ["最优化", "优化方法", "凸优化"],
    "图论": ["图论", "图算法"],
    "数值分析": ["数值分析", "数值计算", "数值方法"],
    "计算机图形学": ["计算机图形学", "图形学", "渲染", "三维建模"],
    "交互设计": ["交互设计", "用户体验", "UX", "界面设计"],
    "游戏设计": ["游戏设计", "游戏开发"],
    "虚拟现实": ["虚拟现实", "VR", "增强现实", "AR"],
    "机器人": ["机器人", "机器人学", "智能机器人"],
    "控制原理": ["控制原理", "自动控制", "控制理论"],
    "人机交互": ["人机交互", "HCI", "用户研究"],
}


DOMAIN_INTERESTS: Dict[str, List[str]] = {
    "人工智能": ["人工智能", "机器学习", "深度学习", "计算机视觉", "自然语言处理", "推荐系统", "强化学习"],
    "数据科学": ["数据挖掘", "大数据", "信息检索", "数据库", "数据结构", "算法", "程序设计"],
    "计算机系统": ["操作系统", "计算机网络", "分布式系统", "云计算", "软件工程", "信息安全", "编译原理"],
    "数学基础": ["高等数学", "线性代数", "概率统计", "最优化", "图论", "数值分析"],
    "数字媒体": ["计算机图形学", "交互设计", "游戏设计", "虚拟现实", "人机交互"],
    "机器人": ["机器人", "控制原理", "人机交互", "计算机视觉"],
}


STOP_TERMS: Set[str] = {
    "课程", "学生", "老师", "教师", "时间", "时段", "学分", "方向", "兴趣", "内容",
    "相关", "学习", "选课", "希望", "可以", "最好", "优先", "尽量", "安排", "要求",
    "需要", "目前", "已经", "之前", "还有", "以及", "或者", "比较", "非常", "这个",
    "那个", "什么", "哪些", "没有", "不太", "一点", "一些", "问题", "情况", "方面",
    "时候", "今年", "学期", "上课", "方便", "有空", "没空", "避开", "冲突", "想要",
    "能够", "不能", "不要", "不是", "就是", "如果", "因为", "所以", "但是", "而且",
    "通过", "进行", "了解", "掌握", "提升", "入门", "基础", "导论", "系统", "技术",
    "方法", "应用", "项目", "实践", "优先选择", "考虑", "随缘", "灵活",
}


ASCII_STOPWORDS: Set[str] = {
    "ai", "ml", "cv", "nlp", "rl", "dl", "ux", "hci", "vr", "ar", "os", "sql",
    "the", "and", "or", "of", "to", "in", "is", "a", "an",
}


def all_interest_terms() -> List[str]:
    """Return all known surface forms, longest first for greedy matching."""

    terms: Set[str] = set()
    for forms in INTEREST_CONCEPTS.values():
        terms.update(forms)
    return sorted(terms, key=lambda value: (-len(value), value.casefold()))


def concept_for_course_text(text: str) -> List[str]:
    """Infer canonical interest concepts represented by a short course text."""

    folded = text.casefold()
    concepts: List[str] = []
    for canonical, forms in INTEREST_CONCEPTS.items():
        if any(_contains_term(folded, form) for form in forms):
            concepts.append(canonical)
    return concepts


def _contains_term(folded_text: str, term: str) -> bool:
    folded_term = term.casefold()
    if not folded_term:
        return False
    if folded_term.isascii():
        # Short ASCII terms such as AI must not match inside another word.
        return re.search(rf"(?<![a-z0-9]){re.escape(folded_term)}(?![a-z0-9])", folded_text) is not None
    return folded_term in folded_text


def iter_concept_pairs() -> Iterable[tuple[str, str]]:
    for canonical, forms in INTEREST_CONCEPTS.items():
        for form in forms:
            yield canonical, form

