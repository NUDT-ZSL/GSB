# 运算合法性判定：依据公式结构树与步骤类型规则表。
# 等式变形归一为多项式（Fraction 精确系数），并用 NumPy 在固定采样点
# 做数值核对；判定等式两边变形是否等价、运算是否与声明步骤类型一致。
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import numpy as np

from .formula import FormulaTree, Node, NonPolynomial, equation_to_poly, node_to_poly
from .steps import StepEvent

SAMPLE_POINTS = np.array([2.0, 3.0, 5.0, 7.0, 11.0])

DIVISOR_RE = re.compile(r"除以\s*(\d+)")
MULTIPLIER_RE = re.compile(r"乘以\s*(\d+)")


@dataclass
class LegalityIssue:
    step_index: int
    rule_id: str  # OP-EQUIV | OP-SYNC | OP-TYPE
    category: str
    formula_refs: list[str]
    fragment: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "rule_id": self.rule_id,
            "category": self.category,
            "formula_refs": self.formula_refs,
            "fragment": self.fragment,
            "detail": self.detail,
        }


def _poly_items(poly: dict) -> list[tuple[tuple, Fraction]]:
    return sorted(poly.items())


def compare_polys(p: dict, q: dict) -> tuple[bool, Fraction | None]:
    # 判断 p 与 q 是否相差非零常数倍；返回 (是否等价, 比例 p = scalar * q)
    if not p and not q:
        return True, Fraction(1)
    if not p or not q:
        return False, None
    keys = sorted(set(p) | set(q))
    scalar: Fraction | None = None
    for key in keys:
        a = p.get(key, Fraction(0))
        b = q.get(key, Fraction(0))
        if b == 0:
            if a != 0:
                return False, None
            continue
        ratio = a / b
        if scalar is None:
            scalar = ratio
        elif ratio != scalar:
            return False, None
    if scalar is None or scalar == 0:
        return False, None
    return True, scalar


def numeric_crosscheck(p: dict, q: dict, variables: list[str]) -> bool:
    # NumPy 数值核对：在固定采样点上比较两个多项式的取值序列
    def evaluate(poly: dict) -> np.ndarray:
        out = np.zeros(len(SAMPLE_POINTS))
        for key, coeff in poly.items():
            term = np.full(len(SAMPLE_POINTS), float(coeff))
            for var_idx, exp in enumerate(key):
                if exp:
                    base = SAMPLE_POINTS * (var_idx + 1)  # 多变量时区分采样维度
                    term = term * base ** exp
            out = out + term
        return out

    vp = evaluate(p)
    vq = evaluate(q)
    if np.allclose(vp, 0) and np.allclose(vq, 0):
        return True
    if np.allclose(vq, 0) or np.allclose(vp, 0):
        return False
    denom = float(np.dot(vq, vq))
    if denom == 0.0:
        return False
    scalar = float(np.dot(vp, vq)) / denom
    return bool(np.allclose(vp, scalar * vq))


def _side_polys(root: Node, var_index: dict[str, int]) -> tuple[dict, dict]:
    if root.kind == "equation" and len(root.children) == 2:
        return (node_to_poly(root.children[0], var_index),
                node_to_poly(root.children[1], var_index))
    return node_to_poly(root, var_index), {}


def _type_check(step_type: str, scalar: Fraction | None, text: str) -> str | None:
    # 返回被违反的规则说明；None 表示一致
    if scalar is None:
        return None
    if step_type in ("MOVE_TERMS", "COMBINE", "COMPLETE_SQUARE", "SUBSTITUTE"):
        if scalar != 1:
            return f"声明{step_type}但等式两边被缩放了 {scalar} 倍"
    elif step_type == "DIVIDE_BOTH":
        m = DIVISOR_RE.search(text)
        if m and scalar != Fraction(int(m.group(1))):
            return f"声明两边同除以 {m.group(1)}，实际缩放比例为 {scalar}"
    elif step_type == "MULTIPLY_BOTH":
        m = MULTIPLIER_RE.search(text)
        if m and scalar != Fraction(int(m.group(1))):
            return f"声明两边同乘以 {m.group(1)}，实际缩放比例为 {scalar}"
    return None


def check_legality(
    events: list[StepEvent],
    trees: dict[str, FormulaTree],
    rules: Any,
) -> list[LegalityIssue]:
    issues: list[LegalityIssue] = []
    by_index = {e.step_index: e for e in events}
    ordered = sorted(events, key=lambda e: e.step_index)
    variables: list[str] = []
    for tree in trees.values():
        for var in tree.variables:
            if var not in variables:
                variables.append(var)
    var_index = {v: i for i, v in enumerate(variables)}

    def last_formula_of(step_idx: int) -> str | None:
        event = by_index.get(step_idx)
        if event and event.target_formulas:
            return event.target_formulas[-1]
        return None

    for event in ordered:
        spec = rules.step_types["step_types"].get(event.step_type, {})
        if not spec.get("requires_equivalence", False):
            continue
        if not event.target_formulas:
            continue
        cur_ref = event.target_formulas[-1]
        prev_ref = None
        for ref_idx in sorted(event.referenced_steps, reverse=True):
            prev_ref = last_formula_of(ref_idx)
            if prev_ref:
                break
        if prev_ref is None:
            prev_ref = last_formula_of(event.step_index - 1)
        if prev_ref is None or prev_ref == cur_ref:
            continue
        prev_tree = trees.get(prev_ref)
        cur_tree = trees.get(cur_ref)
        if prev_tree is None or cur_tree is None or prev_tree.root is None or cur_tree.root is None:
            continue
        fragment = f"${prev_tree.raw}$ → ${cur_tree.raw}$"
        try:
            prev_poly = equation_to_poly(prev_tree.root, var_index)
            cur_poly = equation_to_poly(cur_tree.root, var_index)
        except NonPolynomial:
            continue  # 无法精确化简的公式交由复核清单，不在此误判
        equivalent, scalar = compare_polys(prev_poly, cur_poly)
        if equivalent:
            equivalent = numeric_crosscheck(prev_poly, cur_poly, variables)
        if not equivalent:
            prev_l, prev_r = _side_polys(prev_tree.root, var_index)
            cur_l, cur_r = _side_polys(cur_tree.root, var_index)
            dl = compare_polys(prev_l, cur_l)[0]
            dr = compare_polys(prev_r, cur_r)[0]
            if dl != dr:
                rule_id = "OP-SYNC"
                detail = "等式两边未同步变形：仅一侧发生变化，变形不等价"
            else:
                rule_id = "OP-EQUIV"
                detail = "等式两边变形不等价，违反等式基本性质"
            issues.append(LegalityIssue(
                event.step_index, rule_id, "ILLEGAL_OPERATION",
                [prev_ref, cur_ref], fragment, detail,
            ))
            continue
        mismatch = _type_check(event.step_type, scalar, event.text)
        if mismatch:
            issues.append(LegalityIssue(
                event.step_index, "OP-TYPE", "ILLEGAL_OPERATION",
                [prev_ref, cur_ref], fragment,
                f"施加的运算与声明的步骤类型 {event.step_type} 不一致：{mismatch}",
            ))
    return issues
