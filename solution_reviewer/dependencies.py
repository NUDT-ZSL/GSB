# 引用完整性冲突检测：沿步骤事件的前步引用关系构建依赖链。
# 检出三类冲突：引用不存在的前步序号、引用尚未出现的公式符号、
# 跳过必需前置变形直接给出结论。多条冲突按步骤序号与冲突类别稳定排序。
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .formula import FormulaTree
from .steps import StepEvent

CATEGORY_ORDER = ["REF_MISSING_STEP", "REF_UNKNOWN_SYMBOL", "MISSING_PREREQUISITE", "ILLEGAL_OPERATION"]


@dataclass
class Conflict:
    step_index: int
    category: str
    detail: str
    refs: dict[str, Any] = field(default_factory=dict)

    def sort_key(self) -> tuple[int, int]:
        return (self.step_index, CATEGORY_ORDER.index(self.category))

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "category": self.category,
            "detail": self.detail,
            "refs": self.refs,
        }


def check_dependencies(
    events: list[StepEvent],
    trees: dict[str, FormulaTree],
    declared_symbols: set[str],
    rules: Any,
) -> list[Conflict]:
    conflicts: list[Conflict] = []
    by_index = {e.step_index: e for e in events}
    ordered = sorted(events, key=lambda e: e.step_index)

    for event in ordered:
        # 1) 引用不存在的前步序号
        for ref in event.referenced_steps:
            if ref not in by_index or ref >= event.step_index or ref < 1:
                conflicts.append(Conflict(
                    event.step_index,
                    "REF_MISSING_STEP",
                    f"步骤{event.step_index}引用了不存在的前步序号 步骤{ref}",
                    {"referenced_step": ref},
                ))
        # 2) 引用尚未出现的公式符号
        seen: set[str] = set(declared_symbols)
        for prior in ordered:
            if prior.step_index >= event.step_index:
                break
            for fref in prior.target_formulas:
                tree = trees.get(fref)
                if tree:
                    seen.update(tree.variables)
        for fref in event.target_formulas:
            tree = trees.get(fref)
            if not tree:
                continue
            for var in tree.variables:
                if var not in seen:
                    conflicts.append(Conflict(
                        event.step_index,
                        "REF_UNKNOWN_SYMBOL",
                        f"步骤{event.step_index}的公式 {fref} 引用了此前从未出现的符号 {var}",
                        {"formula_ref": fref, "symbol": var},
                    ))
        # 3) 跳过必需前置变形
        spec = rules.step_types["step_types"].get(event.step_type, {})
        for prereq in spec.get("prerequisites", []):
            done = any(p.step_type == prereq and p.step_index < event.step_index for p in ordered)
            if not done:
                label = rules.step_types["step_types"].get(prereq, {}).get("label", prereq)
                conflicts.append(Conflict(
                    event.step_index,
                    "MISSING_PREREQUISITE",
                    f"步骤{event.step_index}（{event.step_type}）跳过必需前置变形 {label}，直接给出结论",
                    {"missing_type": prereq, "rule_id": spec.get("rule_id", "")},
                ))
    conflicts.sort(key=lambda c: c.sort_key())
    return conflicts
