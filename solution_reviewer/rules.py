# 规则表加载：公式语法规则表与解题步骤类型规则表。
# 规则表为本地 JSON 文件；若路径不存在则使用内置默认表，
# 保证工具开箱可用且可用自定义规则表覆盖。
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

DEFAULT_RULES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rules")

DEFAULT_FORMULA_SYNTAX_RULES: dict[str, Any] = {
    "inline_delimiters": [["$", "$"]],
    "operators": ["+", "-", "*", "/", "^", "="],
    "functions": {"\\frac": 2, "\\sqrt": 1},
    "brackets": {"(": ")", "[": "]", "{": "}"},
    "implicit_multiplication": True,
    "superscript_exponent": True,
    "subscript_index": True,
}

DEFAULT_STEP_TYPE_RULES: dict[str, Any] = {
    "step_types": {
        "GIVEN": {
            "label": "已知/题设",
            "verbs": ["已知", "设", "由题意"],
            "requires_equivalence": False,
            "prerequisites": [],
            "rule_id": "ST-GIVEN",
        },
        "MOVE_TERMS": {
            "label": "移项",
            "verbs": ["移项", "移到"],
            "requires_equivalence": True,
            "prerequisites": [],
            "rule_id": "ST-MOVE",
        },
        "COMBINE": {
            "label": "合并同类项/化简",
            "verbs": ["合并", "化简", "整理"],
            "requires_equivalence": True,
            "prerequisites": [],
            "rule_id": "ST-COMBINE",
        },
        "DIVIDE_BOTH": {
            "label": "两边同除",
            "verbs": ["同除以", "两边除以", "除以"],
            "requires_equivalence": True,
            "prerequisites": [],
            "rule_id": "ST-DIV",
        },
        "MULTIPLY_BOTH": {
            "label": "两边同乘",
            "verbs": ["同乘以", "两边乘以", "乘以"],
            "requires_equivalence": True,
            "prerequisites": [],
            "rule_id": "ST-MUL",
        },
        "COMPLETE_SQUARE": {
            "label": "配方",
            "verbs": ["配方"],
            "requires_equivalence": True,
            "prerequisites": ["MOVE_TERMS"],
            "rule_id": "ST-SQUARE",
        },
        "SOLVE_LINEAR": {
            "label": "系数化为1",
            "verbs": ["系数化为", "解得"],
            "requires_equivalence": True,
            "prerequisites": ["COMBINE"],
            "rule_id": "ST-COEFF1",
        },
        "CONCLUDE": {
            "label": "结论",
            "verbs": ["所以", "故", "综上", "因此"],
            "requires_equivalence": False,
            "prerequisites": [],
            "rule_id": "ST-CONCLUDE",
        },
        "SUBSTITUTE": {
            "label": "代入",
            "verbs": ["代入"],
            "requires_equivalence": True,
            "prerequisites": [],
            "rule_id": "ST-SUBST",
        },
    },
    "legality_rules": [
        {"rule_id": "OP-EQUIV", "desc": "等式两边变形必须保持等价"},
        {"rule_id": "OP-SYNC", "desc": "等式两边必须同步变形"},
        {"rule_id": "OP-TYPE", "desc": "施加的运算必须与声明的步骤类型一致"},
    ],
    "conflict_categories": [
        "REF_MISSING_STEP",
        "REF_UNKNOWN_SYMBOL",
        "MISSING_PREREQUISITE",
        "ILLEGAL_OPERATION",
    ],
}


@dataclass
class RuleTables:
    formula_syntax: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_FORMULA_SYNTAX_RULES))
    step_types: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_STEP_TYPE_RULES))

    @property
    def verb_to_type(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for type_name, spec in self.step_types["step_types"].items():
            for verb in spec.get("verbs", []):
                mapping[verb] = type_name
        return mapping


def _load_json(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_rule_tables(rules_dir: str | None = None) -> RuleTables:
    tables = RuleTables()
    directory = rules_dir or DEFAULT_RULES_DIR
    formula_path = os.path.join(directory, "formula_syntax_rules.json")
    step_path = os.path.join(directory, "step_type_rules.json")
    if os.path.exists(formula_path):
        tables.formula_syntax = _load_json(formula_path)
    if os.path.exists(step_path):
        tables.step_types = _load_json(step_path)
    return tables


def write_default_rules(rules_dir: str) -> None:
    os.makedirs(rules_dir, exist_ok=True)
    with open(os.path.join(rules_dir, "formula_syntax_rules.json"), "w", encoding="utf-8") as fh:
        json.dump(DEFAULT_FORMULA_SYNTAX_RULES, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(rules_dir, "step_type_rules.json"), "w", encoding="utf-8") as fh:
        json.dump(DEFAULT_STEP_TYPE_RULES, fh, ensure_ascii=False, indent=2)
