# 审阅流水线：切分 → 公式结构树 → 句法分析 → 步骤事件 →
# 运算合法性 → 引用完整性 → 批注解析稿 → 复核清单。
from __future__ import annotations

from typing import Any

from . import annotate, dependencies, legality, review_list, segmentation, steps
from .formula import parse_formula
from .narrative import analyze_narrative
from .rules import RuleTables


def review_solution(
    problem_text: str,
    solution_text: str,
    rules: RuleTables,
) -> dict[str, Any]:
    delimiters = rules.formula_syntax.get("inline_delimiters", [["$", "$"]])
    # 题面公式符号：作为已声明符号集
    problem_seg = segmentation.segment(problem_text, delimiters)
    declared: set[str] = set()
    for region in problem_seg.formulas:
        ptree = parse_formula(region.text, f"P{region.index}")
        declared.update(ptree.variables)
    seg = segmentation.segment(solution_text, delimiters)
    trees = dict()
    for region in seg.formulas:
        trees[region.ref] = parse_formula(region.text, region.ref)
    sentences = analyze_narrative(seg)
    events = steps.extract_steps(sentences, rules)
    issues = legality.check_legality(events, trees, rules)
    conflicts = dependencies.check_dependencies(events, trees, declared, rules)
    annotations = annotate.build_annotations(events, conflicts, issues)
    draft = annotate.render_annotated_draft(solution_text, annotations)
    review_items = review_list.build_review_list(events, trees)
    return {
        "segmentation": seg.to_dict(),
        "formulas": {ref: tree.to_dict() for ref, tree in trees.items()},
        "sentences": [s.to_dict() for s in sentences],
        "step_events": [e.to_dict() for e in events],
        "legality_issues": [i.to_dict() for i in issues],
        "conflicts": [c.to_dict() for c in conflicts] + [i.to_dict() for i in issues],
        "annotations": [a.to_dict() for a in annotations],
        "annotated_draft": draft,
        "review_items": [r.to_dict() for r in review_items],
        "declared_symbols": sorted(declared),
    }
