# 确定性样本生成器：按固定随机种子构造题面与解答，
# 随每份样本输出依赖关系与运算合法性的标注真值。
# 通过 inject 参数注入退化样本（缺前置变形、引用缺失、非法变形、
# 结构歧义、缺运算动词），无需改动工具源码。
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass
from typing import Any

MUTATION_KINDS = [
    "missing_prerequisite",
    "missing_ref",
    "unknown_symbol",
    "illegal_op",
    "ambiguous_bracket",
    "ambiguous_exponent",
    "no_verb",
]


def _frac_or_int(num: int, den: int) -> str:
    if den == 1 or num % den == 0:
        return str(num // den if den != 1 else num)
    return f"\\frac{{{num}}}{{{den}}}"


@dataclass
class Sample:
    solution_id: str
    seed: int
    kind: str
    mutations: list[str]
    problem: str
    solution: str
    truth: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "solution_id": self.solution_id,
            "seed": self.seed,
            "kind": self.kind,
            "mutations": self.mutations,
            "problem": self.problem,
            "solution": self.solution,
            "truth": self.truth,
        }


def _linear_params(rng: random.Random) -> tuple[int, int, int, int]:
    a = rng.randint(2, 5)
    x0 = rng.randint(1, 9)
    b = rng.randint(1, 9)
    c = a * x0 + b
    return a, x0, b, c


def _build_linear(seed: int, solution_id: str, mutations: list[str]) -> Sample:
    rng = random.Random(seed)
    a, x0, b, c = _linear_params(rng)
    use_divide = rng.random() < 0.5
    eq1 = f"{a}x+{b}={c}"
    eq2 = f"{a}x={c}-{b}"
    eq3 = f"{a}x={c - b}"
    eq4 = f"x={x0}"
    steps_text: list[str] = []
    truth_events: list[dict[str, Any]] = []
    truth_conflicts: list[dict[str, Any]] = []
    truth_reviews: list[dict[str, Any]] = []

    if "illegal_op" in mutations:
        # 非法变形：只在左边减去 b，等式两边未同步变形
        eq2 = f"{a}x={c}"
        eq3 = f"{a}x={c}"
        eq4 = f"x={_frac_or_int(c, a)}"
        truth_conflicts.append({"step_index": 2, "category": "ILLEGAL_OPERATION", "rule_id": "OP-SYNC"})
    if "ambiguous_bracket" in mutations:
        eq3 = f"({a}x={c - b}"
        truth_reviews.append({"step_index": 3, "reason_code": "UNMATCHED_BRACKET"})
    if "ambiguous_exponent" in mutations:
        eq4_final = f"x_1={x0}"
    else:
        eq4_final = eq4
    if "unknown_symbol" in mutations:
        eq4_final = f"y={eq4[2:]}" if eq4.startswith("x=") else eq4_final

    drop_combine = "missing_prerequisite" in mutations
    steps_text.append(f"步骤1：已知 ${eq1}$。")
    truth_events.append({"step_index": 1, "step_type": "GIVEN", "referenced_steps": []})
    if "no_verb" in mutations:
        steps_text.append(f"步骤2：${eq2}$。")
        truth_events.append({"step_index": 2, "step_type": "UNKNOWN", "referenced_steps": []})
        truth_reviews.append({"step_index": 2, "reason_code": "MISSING_OPERATION_VERB"})
    else:
        steps_text.append(f"步骤2：由步骤1移项，得 ${eq2}$。")
        truth_events.append({"step_index": 2, "step_type": "MOVE_TERMS", "referenced_steps": [1]})
    n = 2
    combine_ref = 2
    if not drop_combine:
        n += 1
        ref = 9 if "missing_ref" in mutations else n - 1
        steps_text.append(f"步骤{n}：由步骤{ref}合并同类项，得 ${eq3}$。")
        truth_events.append({"step_index": n, "step_type": "COMBINE", "referenced_steps": [ref]})
        if "missing_ref" in mutations:
            truth_conflicts.append({"step_index": n, "category": "REF_MISSING_STEP"})
        combine_ref = n
    n += 1
    if use_divide and not drop_combine:
        steps_text.append(f"步骤{n}：由步骤{combine_ref}两边同除以{a}，得 ${eq4}$。")
        truth_events.append({"step_index": n, "step_type": "DIVIDE_BOTH", "referenced_steps": [combine_ref]})
    else:
        steps_text.append(f"步骤{n}：由步骤{combine_ref}系数化为1，得 ${eq4}$。")
        truth_events.append({"step_index": n, "step_type": "SOLVE_LINEAR", "referenced_steps": [combine_ref]})
        if drop_combine:
            truth_conflicts.append({"step_index": n, "category": "MISSING_PREREQUISITE"})
    n += 1
    steps_text.append(f"步骤{n}：所以方程的解为 ${eq4_final}$。")
    truth_events.append({"step_index": n, "step_type": "CONCLUDE", "referenced_steps": []})
    if "unknown_symbol" in mutations:
        truth_conflicts.append({"step_index": n, "category": "REF_UNKNOWN_SYMBOL"})
    if "ambiguous_exponent" in mutations:
        truth_reviews.append({"step_index": n, "reason_code": "EXP_OR_SUBSCRIPT"})

    problem = f"解方程 ${eq1}$。"
    solution = "\n".join(steps_text) + "\n"
    return Sample(
        solution_id=solution_id,
        seed=seed,
        kind="linear",
        mutations=mutations,
        problem=problem,
        solution=solution,
        truth={
            "step_events": truth_events,
            "conflicts": sorted(truth_conflicts, key=lambda c: c["step_index"]),
            "review_items": truth_reviews,
        },
    )


def _build_quadratic(seed: int, solution_id: str) -> Sample:
    rng = random.Random(seed)
    m = rng.randint(2, 5)
    k = rng.randint(1, m * m - 1)
    const = m * m - k
    eq1 = f"x^2+{2 * m}x+{const}=0"
    eq2 = f"x^2+{2 * m}x={k - m * m}"
    eq3 = f"(x+{m})^2={k}"
    eq4 = f"(x+{m})^2-{k}=0"
    steps_text = [
        f"步骤1：已知 ${eq1}$。",
        f"步骤2：由步骤1移项，得 ${eq2}$。",
        f"步骤3：由步骤2配方，得 ${eq3}$。",
        f"步骤4：由步骤3移项，得 ${eq4}$。",
        f"步骤5：所以方程可化为 ${eq3}$。",
    ]
    truth_events = [
        {"step_index": 1, "step_type": "GIVEN", "referenced_steps": []},
        {"step_index": 2, "step_type": "MOVE_TERMS", "referenced_steps": [1]},
        {"step_index": 3, "step_type": "COMPLETE_SQUARE", "referenced_steps": [2]},
        {"step_index": 4, "step_type": "MOVE_TERMS", "referenced_steps": [3]},
        {"step_index": 5, "step_type": "CONCLUDE", "referenced_steps": []},
    ]
    return Sample(
        solution_id=solution_id,
        seed=seed,
        kind="quadratic",
        mutations=[],
        problem=f"解方程 ${eq1}$。",
        solution="\n".join(steps_text) + "\n",
        truth={"step_events": truth_events, "conflicts": [], "review_items": []},
    )


def generate_samples(
    seed: int,
    count: int,
    inject: dict[int, list[str]] | None = None,
) -> list[Sample]:
    # inject: {样本序号(0基): [mutation, ...]}，通过参数注入退化样本
    inject = inject or {}
    samples: list[Sample] = []
    for i in range(count):
        sample_seed = seed + i
        solution_id = f"S{seed:04d}-{i + 1:02d}"
        mutations = [m for m in inject.get(i, []) if m in MUTATION_KINDS]
        if i % 2 == 1:
            samples.append(_build_quadratic(sample_seed, solution_id))
        else:
            samples.append(_build_linear(sample_seed, solution_id, mutations))
    return samples


def write_samples(samples: list[Sample], out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    manifest = []
    for sample in samples:
        base = os.path.join(out_dir, sample.solution_id)
        with open(base + ".problem.txt", "w", encoding="utf-8") as fh:
            fh.write(sample.problem)
        with open(base + ".solution.txt", "w", encoding="utf-8") as fh:
            fh.write(sample.solution)
        with open(base + ".truth.json", "w", encoding="utf-8") as fh:
            json.dump(sample.to_dict(), fh, ensure_ascii=False, indent=2)
        manifest.append({
            "solution_id": sample.solution_id,
            "kind": sample.kind,
            "mutations": sample.mutations,
        })
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
