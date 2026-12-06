# 批注解析稿生成：保留违规步骤原文片段与字符偏移，
# 插入冲突类别标签与原因说明；未违规步骤原文逐字符不变。
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .dependencies import Conflict
from .legality import LegalityIssue
from .steps import StepEvent


@dataclass
class Annotation:
    step_index: int
    labels: list[str]
    reasons: list[str]
    insert_at: int  # 在该原文偏移之后插入批注

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "labels": self.labels,
            "reasons": self.reasons,
            "insert_at": self.insert_at,
        }


def build_annotations(
    events: list[StepEvent],
    conflicts: list[Conflict],
    issues: list[LegalityIssue],
) -> list[Annotation]:
    by_step: dict[int, Annotation] = {}
    spans = {e.step_index: e.end for e in events}
    for conflict in conflicts:
        ann = by_step.setdefault(conflict.step_index, Annotation(
            conflict.step_index, [], [], spans.get(conflict.step_index, 0)))
        if conflict.category not in ann.labels:
            ann.labels.append(conflict.category)
        ann.reasons.append(conflict.detail)
    for issue in issues:
        ann = by_step.setdefault(issue.step_index, Annotation(
            issue.step_index, [], [], spans.get(issue.step_index, 0)))
        if issue.category not in ann.labels:
            ann.labels.append(issue.category)
        ann.reasons.append(f"[{issue.rule_id}] {issue.detail}；公式片段 {issue.fragment}")
    return [by_step[k] for k in sorted(by_step)]


def render_annotated_draft(source: str, annotations: list[Annotation]) -> str:
    # 自后向前插入，保证未违规片段逐字符不变
    out = source
    for ann in sorted(annotations, key=lambda a: a.insert_at, reverse=True):
        labels = ",".join(ann.labels)
        reasons = "；".join(ann.reasons)
        marker = f"⟦批注|步骤{ann.step_index}|{labels}|{reasons}⟧"
        out = out[:ann.insert_at] + marker + out[ann.insert_at:]
    return out
