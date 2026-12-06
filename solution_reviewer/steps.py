# 步骤事件抽取：把句流切分为有序解题步骤。
# 每步携带步骤序号、步骤类型、目标公式引用与所引用的前步序号。
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .narrative import Sentence
from .rules import RuleTables

STEP_MARK_RE = re.compile(r"步骤\s*(\d+)")
REF_RE = re.compile(r"由\s*步骤\s*(\d+)")
ANY_REF_RE = re.compile(r"步骤\s*(\d+)")


@dataclass
class StepEvent:
    step_index: int
    step_type: str  # 规则表中的类型名，未知为 UNKNOWN
    type_rule_id: str
    verb: str
    target_formulas: list[str]  # 本步出现的公式引用（有序）
    referenced_steps: list[int]  # 显式引用的前步序号
    start: int
    end: int
    text: str
    has_operation_verb: bool
    explicit_index: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "step_type": self.step_type,
            "type_rule_id": self.type_rule_id,
            "verb": self.verb,
            "target_formulas": self.target_formulas,
            "referenced_steps": self.referenced_steps,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "has_operation_verb": self.has_operation_verb,
            "explicit_index": self.explicit_index,
        }


def extract_steps(sentences: list[Sentence], rules: RuleTables) -> list[StepEvent]:
    verb_to_type = rules.verb_to_type
    groups: list[list[Sentence]] = []
    for sent in sentences:
        has_marker = any(w.pos == "MARKER" for w in sent.words)
        if has_marker or not groups:
            groups.append([sent])
        else:
            groups[-1].append(sent)
    events: list[StepEvent] = []
    auto_index = 0
    for group in groups:
        text = "".join(s.text for s in group)
        start = group[0].start
        end = group[-1].end
        explicit = STEP_MARK_RE.search(text)
        if explicit:
            step_index = int(explicit.group(1))
            auto_index = max(auto_index, step_index)
        else:
            auto_index += 1
            step_index = auto_index
        verb = ""
        step_type = "UNKNOWN"
        for sent in group:
            for w in sent.words:
                if w.pos == "VERB" and w.form in verb_to_type:
                    verb = w.form
                    step_type = verb_to_type[w.form]
                    break
            if verb:
                break
        type_rule_id = ""
        if step_type != "UNKNOWN":
            type_rule_id = rules.step_types["step_types"][step_type].get("rule_id", "")
        formulas: list[str] = []
        for sent in group:
            formulas.extend(f.ref for f in sent.formulas)
        refs = [int(m.group(1)) for m in REF_RE.finditer(text)]
        if not refs:
            for m in ANY_REF_RE.finditer(text):
                num = int(m.group(1))
                if num != step_index:
                    refs.append(num)
        if "上一步" in text and step_index > 1:
            refs.append(step_index - 1)
        refs = sorted(set(refs))
        events.append(StepEvent(
            step_index=step_index,
            step_type=step_type,
            type_rule_id=type_rule_id,
            verb=verb,
            target_formulas=formulas,
            referenced_steps=refs,
            start=start,
            end=end,
            text=text,
            has_operation_verb=bool(verb),
            explicit_index=bool(explicit),
        ))
    return events
