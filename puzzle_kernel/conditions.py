"""条件表达式语言：求值与依赖引用抽取。

条件节点支持：
  {"op": "all", "conds": [ ... ]}
  {"op": "any", "conds": [ ... ]}
  {"op": "not", "cond": { ... }}
  {"op": "mech", "mech": "M01", "states": ["triggered", "held"]}
  {"op": "clue", "clue": "C_KEY", "held": true}
  {"op": "scene", "scene": "dark_room"}
  {"op": "event_type", "type": "move"}
  {"op": "event", "event": "E05"}
  {"op": "step", "eq": 5}
"""
from __future__ import annotations

from typing import Any, Callable, Iterator

from .errors import LoadIssue, issue


VALID_OPS = {"all", "any", "not", "mech", "clue", "scene", "event_type", "event", "step"}
VALID_STATES = {"untriggered", "triggered", "held", "reset"}


class EvalContext:
    """单次条件求值所需的世界视图。"""

    __slots__ = ("step", "event", "scene", "state_of", "clue_held")

    def __init__(
        self,
        step: int,
        event: dict[str, Any] | None,
        scene: str | None,
        state_of: Callable[[str], str],
        clue_held: Callable[[str], bool],
    ):
        self.step = step
        self.event = event
        self.scene = scene
        self.state_of = state_of
        self.clue_held = clue_held


def eval_condition(cond: dict[str, Any] | None, ctx: EvalContext) -> bool:
    if cond is None:
        return True
    op = cond.get("op")
    if op == "all":
        return all(eval_condition(child, ctx) for child in cond.get("conds", []))
    if op == "any":
        return any(eval_condition(child, ctx) for child in cond.get("conds", []))
    if op == "not":
        return not eval_condition(cond.get("cond"), ctx)
    if op == "mech":
        actual = ctx.state_of(cond["mech"])
        wanted = cond.get("states", [])
        return actual in wanted
    if op == "clue":
        actual = ctx.clue_held(cond["clue"])
        wanted = bool(cond.get("held", True))
        return actual == wanted
    if op == "scene":
        return ctx.scene == cond.get("scene")
    if op == "event_type":
        return bool(ctx.event) and ctx.event.get("type") == cond.get("type")
    if op == "event":
        return bool(ctx.event) and ctx.event.get("id") == cond.get("event")
    if op == "step":
        return ctx.step == int(cond.get("eq", -1))
    raise ValueError(f"未知条件 op: {op!r}")


def validate_condition(
    cond: Any,
    owner: str,
    rule: str,
    issues: list[LoadIssue],
    path: str = "root",
) -> None:
    """结构校验；引用合法性由 model/graph 层结合登记表继续检查。"""
    if not isinstance(cond, dict):
        issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} 条件在 {path} 不是对象", owner=owner, rule=rule, path=path))
        return
    op = cond.get("op")
    if op not in VALID_OPS:
        issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} 条件含非法 op {op!r}", owner=owner, rule=rule, path=path))
        return
    if op in ("all", "any"):
        children = cond.get("conds")
        if not isinstance(children, list) or not children:
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} {op} 需要非空 conds 列表", owner=owner, rule=rule, path=path))
            return
        for index, child in enumerate(children):
            validate_condition(child, owner, rule, issues, f"{path}.{op}[{index}]")
    elif op == "not":
        if "cond" not in cond:
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} not 缺少 cond", owner=owner, rule=rule, path=path))
        else:
            validate_condition(cond["cond"], owner, rule, issues, f"{path}.not")
    elif op == "mech":
        if not isinstance(cond.get("mech"), str) or not cond["mech"]:
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} mech 条件缺少 mech 编号", owner=owner, rule=rule, path=path))
        states = cond.get("states")
        if not isinstance(states, list) or not states or any(s not in VALID_STATES for s in states):
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} mech 条件 states 非法: {states!r}", owner=owner, rule=rule, path=path))
    elif op == "clue":
        if not isinstance(cond.get("clue"), str) or not cond["clue"]:
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} clue 条件缺少 clue 编号", owner=owner, rule=rule, path=path))
    elif op == "scene":
        if not isinstance(cond.get("scene"), str) or not cond["scene"]:
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} scene 条件缺少 scene", owner=owner, rule=rule, path=path))
    elif op == "event_type":
        if not isinstance(cond.get("type"), str):
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} event_type 条件缺少 type", owner=owner, rule=rule, path=path))
    elif op == "event":
        if not isinstance(cond.get("event"), str):
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} event 条件缺少 event", owner=owner, rule=rule, path=path))
    elif op == "step":
        if not isinstance(cond.get("eq"), int):
            issues.append(issue("E_COND_BAD", f"{owner} 的 {rule} step 条件缺少整数 eq", owner=owner, rule=rule, path=path))


def walk_refs(cond: dict[str, Any] | None, path: str = "root") -> Iterator[tuple[str, dict[str, Any], str]]:
    """遍历条件树，产出 (edge_path, leaf_condition, node_path)。"""
    if not isinstance(cond, dict):
        return
    op = cond.get("op")
    if op in ("all", "any"):
        for index, child in enumerate(cond.get("conds", [])):
            yield from walk_refs(child, f"{path}.{op}[{index}]")
    elif op == "not":
        yield from walk_refs(cond.get("cond"), f"{path}.not")
    elif op in ("mech", "clue"):
        yield path, cond, path


def condition_label(cond: dict[str, Any] | None) -> str:
    """把条件叶子渲染成人类可读的条件描述（用于归因定位）。"""
    if not isinstance(cond, dict):
        return "无条件"
    op = cond.get("op")
    if op == "mech":
        return f"机关 {cond.get('mech')} 状态∈{{{', '.join(cond.get('states', []))}}}"
    if op == "clue":
        return f"线索 {cond.get('clue')} {'已持有' if cond.get('held', True) else '未持有'}"
    if op == "scene":
        return f"当前场景={cond.get('scene')}"
    if op == "event_type":
        return f"事件类型={cond.get('type')}"
    if op == "event":
        return f"最近事件={cond.get('event')}"
    if op == "step":
        return f"事件步号={cond.get('eq')}"
    if op in ("all", "any"):
        parts = [condition_label(child) for child in cond.get("conds", [])]
        joiner = " 且 " if op == "all" else " 或 "
        return "(" + joiner.join(parts) + ")"
    if op == "not":
        return "非(" + condition_label(cond.get("cond")) + ")"
    return str(cond)
