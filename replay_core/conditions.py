"""机关条件表达式求值：支持与 / 或 / 非 / 机关状态引用 / 线索持有引用。"""
from __future__ import annotations

from typing import Dict, List, Set, Tuple

from .model import ACTIVE_STATES, Expr, MechState


def expr_to_str(expr: Expr) -> str:
    op = expr[0]
    if op in ("and", "or"):
        return op + "(" + ", ".join(expr_to_str(e) for e in expr[1:]) + ")"
    if op == "not":
        return "not(" + expr_to_str(expr[1]) + ")"
    if op == "mech":
        return "mech[%d]==%s" % (expr[1], expr[2])
    if op == "clue":
        return "clue[%d] held" % expr[1]
    if op == "const":
        return "const(%s)" % bool(expr[1])
    raise ValueError("未知表达式算子: %r" % (op,))


def expr_refs(expr: Expr) -> Tuple[Set[int], Set[int]]:
    """返回表达式引用到的 (机关编号集合, 线索编号集合)。"""
    op = expr[0]
    if op in ("and", "or"):
        mechs: Set[int] = set()
        clues: Set[int] = set()
        for e in expr[1:]:
            m, c = expr_refs(e)
            mechs |= m
            clues |= c
        return mechs, clues
    if op == "not":
        return expr_refs(expr[1])
    if op == "mech":
        return {int(expr[1])}, set()
    if op == "clue":
        return set(), {int(expr[1])}
    if op == "const":
        return set(), set()
    raise ValueError("未知表达式算子: %r" % (op,))


def _mech_match(state: MechState, state_name: str) -> bool:
    if state_name == "active":
        return state in ACTIVE_STATES
    return state == MechState(state_name)


def eval_expr(
    expr: Expr, mech_states: Dict[int, MechState], held_clues: Set[int]
) -> Tuple[bool, dict]:
    """求值并返回 (结果, 求值轨迹树)，轨迹供诊断视图展示中间结果。"""
    op = expr[0]
    if op in ("and", "or"):
        children = [eval_expr(e, mech_states, held_clues) for e in expr[1:]]
        if op == "and":
            result = all(c[0] for c in children)
        else:
            result = any(c[0] for c in children)
        return result, {
            "expr": expr_to_str(expr),
            "result": result,
            "children": [c[1] for c in children],
        }
    if op == "not":
        value, child = eval_expr(expr[1], mech_states, held_clues)
        return (not value), {
            "expr": expr_to_str(expr),
            "result": not value,
            "children": [child],
        }
    if op == "mech":
        state = mech_states.get(int(expr[1]), MechState.UNTRIGGERED)
        result = _mech_match(state, expr[2])
        return result, {"expr": expr_to_str(expr), "result": result, "children": []}
    if op == "clue":
        result = int(expr[1]) in held_clues
        return result, {"expr": expr_to_str(expr), "result": result, "children": []}
    if op == "const":
        result = bool(expr[1])
        return result, {"expr": expr_to_str(expr), "result": result, "children": []}
    raise ValueError("未知表达式算子: %r" % (op,))


def independent_eval(
    expr: Expr, mech_states: Dict[int, MechState], held_clues: Set[int]
) -> bool:
    """独立条件求值器：仅供验收交叉核对，与引擎内求值互不复用代码。"""
    op = expr[0]
    if op == "and":
        return all(independent_eval(e, mech_states, held_clues) for e in expr[1:])
    if op == "or":
        return any(independent_eval(e, mech_states, held_clues) for e in expr[1:])
    if op == "not":
        return not independent_eval(expr[1], mech_states, held_clues)
    if op == "mech":
        state = mech_states.get(int(expr[1]), MechState.UNTRIGGERED)
        if expr[2] == "active":
            return state in ACTIVE_STATES
        return state.value == expr[2]
    if op == "clue":
        return int(expr[1]) in held_clues
    if op == "const":
        return bool(expr[1])
    raise ValueError("未知表达式算子: %r" % (op,))
