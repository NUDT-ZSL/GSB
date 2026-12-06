# 复核清单：公式结构切分歧义与步骤类型判定依据不足的条目。
# 每条给出触发复核的具体依据，并通过步骤序号与公式节点标识
# 与解析稿批注相互对应。
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .formula import FormulaTree
from .steps import StepEvent


@dataclass
class ReviewItem:
    item_id: str
    step_index: int
    formula_ref: str
    node_id: str
    reason_code: str  # UNMATCHED_BRACKET | EXP_OR_SUBSCRIPT | MISSING_OPERATION_VERB
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "step_index": self.step_index,
            "formula_ref": self.formula_ref,
            "node_id": self.node_id,
            "reason_code": self.reason_code,
            "detail": self.detail,
        }


def build_review_list(
    events: list[StepEvent],
    trees: dict[str, FormulaTree],
) -> list[ReviewItem]:
    items: list[ReviewItem] = []
    counter = 0
    formula_to_step: dict[str, int] = {}
    for event in events:
        for fref in event.target_formulas:
            formula_to_step.setdefault(fref, event.step_index)
    for fref, tree in sorted(trees.items(), key=lambda kv: int(kv[0][1:])):
        step_index = formula_to_step.get(fref, 0)
        for amb in tree.ambiguities:
            counter += 1
            items.append(ReviewItem(
                item_id=f"R{counter:03d}",
                step_index=step_index,
                formula_ref=fref,
                node_id=amb.node_id,
                reason_code=amb.code,
                detail=amb.detail,
            ))
    for event in events:
        if not event.has_operation_verb:
            counter += 1
            items.append(ReviewItem(
                item_id=f"R{counter:03d}",
                step_index=event.step_index,
                formula_ref=event.target_formulas[-1] if event.target_formulas else "",
                node_id="",
                reason_code="MISSING_OPERATION_VERB",
                detail=f"步骤{event.step_index}叙述缺少明确的运算动词，步骤类型判定依据不足",
            ))
    return items
