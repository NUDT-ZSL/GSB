"""教学步骤：应可见集合推导、步骤状态表、实际可见回放与差异归因."""
from __future__ import annotations

from dataclasses import dataclass, field

from .model import Sample, ancestors, validate_hierarchy

REASON_ANCESTOR = "祖先隐藏"
REASON_PLANE = "切面未命中"
REASON_HIER = "层级冲突"


def step_toggles(sample: Sample, step_index: int) -> dict:
    """逐步骤累积开关：默认全开，后续步骤覆盖."""
    toggles = {oid: True for oid in sample.organs}
    for i in range(step_index + 1):
        for k, v in sample.steps[i].get("toggles", {}).items():
            toggles[int(k)] = bool(v)
    return toggles


def expected_visible(sample: Sample, step_index: int) -> set:
    """应可见：开关开 且 所有祖先开关开（层级链合法时传播）."""
    toggles = step_toggles(sample, step_index)
    visible = set()
    for oid in sample.organs:
        if not toggles.get(oid, True):
            continue
        chain = ancestors(sample.organs, oid)
        if chain is None:
            visible.add(oid)  # 链非法，无法传播，按自身开关计入
            continue
        if all(toggles.get(a, True) for a in chain):
            visible.add(oid)
    return visible


def actual_visible(sample: Sample, step_index: int, rendered_pixels: dict) -> set:
    """实际可见：原始开关开 且 层级链合法 且 渲染后有像素."""
    toggles = step_toggles(sample, step_index)
    visible = set()
    for oid in sample.organs:
        if not toggles.get(oid, True):
            continue
        if ancestors(sample.organs, oid) is None:
            continue  # 层级冲突器官被渲染器丢弃
        if rendered_pixels.get(oid, 0) > 0:
            visible.add(oid)
    return visible


def render_candidates(sample: Sample, step_index: int) -> set:
    """实际进入渲染管线的器官：原始开关开 且 层级链合法（不做祖先传播）."""
    toggles = step_toggles(sample, step_index)
    return {oid for oid in sample.organs
            if toggles.get(oid, True) and ancestors(sample.organs, oid) is not None}


@dataclass
class StepDiff:
    step: int
    name: str
    expected: set
    actual: set
    missing: list = field(default_factory=list)
    extra: list = field(default_factory=list)

    @property
    def consistent(self) -> bool:
        return not self.missing and not self.extra


def attribute_missing(sample: Sample, oid: int, plane_offset: float) -> str:
    if ancestors(sample.organs, oid) is None:
        return REASON_HIER
    return REASON_PLANE  # 整体位于切面弃侧或片元被裁尽


def attribute_extra(sample: Sample, oid: int, step_index: int):
    chain = ancestors(sample.organs, oid)
    if chain is None:
        return REASON_HIER, None
    toggles = step_toggles(sample, step_index)
    for a in chain:
        if not toggles.get(a, True):
            return REASON_ANCESTOR, a
    return REASON_HIER, None


def diff_step(sample: Sample, step_index: int, rendered_pixels: dict) -> StepDiff:
    step = sample.steps[step_index]
    plane_offset = float(step.get("plane_offset", sample.plane_offset))
    expected = expected_visible(sample, step_index)
    actual = actual_visible(sample, step_index, rendered_pixels)
    diff = StepDiff(step_index, step.get("name", f"step{step_index}"), expected, actual)
    for oid in sorted(expected - actual):
        diff.missing.append((oid, attribute_missing(sample, oid, plane_offset)))
    for oid in sorted(actual - expected):
        reason, who = attribute_extra(sample, oid, step_index)
        label = f"{reason}(器官 {who})" if who is not None else reason
        diff.extra.append((oid, label))
    return diff


def step_state_table(sample: Sample) -> list:
    errors = validate_hierarchy(sample.organs)
    conflicted = {e.organ for e in errors}
    table = []
    for i, step in enumerate(sample.steps):
        table.append({
            "step": i,
            "name": step.get("name", f"step{i}"),
            "camera": sample.cameras[step.get("camera", 0)].get("name", ""),
            "plane_offset": float(step.get("plane_offset", sample.plane_offset)),
            "expected_visible": sorted(expected_visible(sample, i)),
            "hier_conflicts": sorted(conflicted),
        })
    return table
