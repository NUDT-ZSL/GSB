from collections import Counter, defaultdict
from pathlib import Path

from .errors import TemplateValidationError
from .utils import read_json


REQUIRED_STEP_FIELDS = ("step_no", "name", "allowed_transitions", "criteria")
REQUIRED_CRITERIA_FIELDS = (
    "tool_category",
    "hand_required",
    "contact_level",
    "workpiece_contact_required",
    "min_tool_visible_ratio",
    "min_interaction_strength",
)


def _fail(message, *, code="E_TEMPLATE_INVALID", details=None):
    raise TemplateValidationError(message, code=code, details=details)


def _find_cycle(step_numbers, transitions):
    color = {step: 0 for step in step_numbers}
    stack = []
    stack_index = {}

    def visit(step):
        color[step] = 1
        stack_index[step] = len(stack)
        stack.append(step)
        for target in transitions.get(step, []):
            if color.get(target, 0) == 0:
                cycle = visit(target)
                if cycle:
                    return cycle
            elif color.get(target) == 1:
                start = stack_index[target]
                return list(stack[start:]) + [target]
        stack.pop()
        stack_index.pop(step, None)
        color[step] = 2
        return None

    for step in step_numbers:
        if color[step] == 0:
            cycle = visit(step)
            if cycle:
                return cycle
    return None


def validate_template(template):
    if not isinstance(template, dict):
        _fail("模板根节点必须是 JSON 对象", code="E_TEMPLATE_ROOT")
    template_id = template.get("template_id")
    if not template_id:
        _fail("模板缺少字段 template_id", code="E_TEMPLATE_MISSING_FIELD", details={"field": "template_id"})
    steps = template.get("steps")
    if not isinstance(steps, list) or not steps:
        _fail(
            f"模板 {template_id} 缺少非空 steps 数组",
            code="E_TEMPLATE_MISSING_FIELD",
            details={"field": "steps"},
        )
    declared_required = template.get("required_criteria_fields", list(REQUIRED_CRITERIA_FIELDS))
    if not isinstance(declared_required, list) or not declared_required:
        _fail(
            f"模板 {template_id} 的 required_criteria_fields 必须是非空数组",
            code="E_TEMPLATE_FIELD_TYPE",
            details={"field": "required_criteria_fields"},
        )
    required_criteria = list(
        dict.fromkeys(list(REQUIRED_CRITERIA_FIELDS) + list(declared_required))
    )

    parsed = []
    number_occurrences = Counter()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            _fail(
                f"模板 {template_id} 第 {index + 1} 个步骤必须是对象",
                code="E_TEMPLATE_STEP_TYPE",
                details={"step_index": index},
            )
        missing = [field for field in REQUIRED_STEP_FIELDS if field not in step]
        if missing:
            label = step.get("step_no", f"索引 {index}")
            _fail(
                f"模板 {template_id} 步骤 {label} 缺少字段：{', '.join(missing)}",
                code="E_TEMPLATE_MISSING_FIELD",
                details={"step": label, "fields": missing},
            )
        step_no = step["step_no"]
        if isinstance(step_no, bool) or not isinstance(step_no, int) or step_no <= 0:
            _fail(
                f"模板 {template_id} 步骤序号必须为正整数，实际为 {step_no!r}",
                code="E_TEMPLATE_STEP_NO",
                details={"step": step_no},
            )
        number_occurrences[step_no] += 1
        if not isinstance(step["name"], str) or not step["name"].strip():
            _fail(
                f"模板 {template_id} 步骤 {step_no} 缺少可读名称 name",
                code="E_TEMPLATE_MISSING_FIELD",
                details={"step": step_no, "field": "name"},
            )
        if not isinstance(step["allowed_transitions"], list):
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 allowed_transitions 必须是数组",
                code="E_TEMPLATE_FIELD_TYPE",
                details={"step": step_no, "field": "allowed_transitions"},
            )
        criteria = step["criteria"]
        if not isinstance(criteria, dict):
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 criteria 必须是对象",
                code="E_TEMPLATE_FIELD_TYPE",
                details={"step": step_no, "field": "criteria"},
            )
        missing_criteria = [field for field in required_criteria if field not in criteria]
        if missing_criteria:
            _fail(
                f"模板 {template_id} 步骤 {step_no} 缺少视觉判据字段：{', '.join(missing_criteria)}",
                code="E_TEMPLATE_MISSING_CRITERIA",
                details={"step": step_no, "fields": missing_criteria},
            )
        contact_level = criteria["contact_level"]
        if isinstance(contact_level, bool) or not isinstance(contact_level, int) or contact_level < 0:
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 contact_level 必须为非负整数",
                code="E_TEMPLATE_CRITERIA_TYPE",
                details={"step": step_no, "field": "contact_level"},
            )
        if not isinstance(criteria["hand_required"], bool):
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 hand_required 必须为布尔值",
                code="E_TEMPLATE_CRITERIA_TYPE",
                details={"step": step_no, "field": "hand_required"},
            )
        if not isinstance(criteria["workpiece_contact_required"], bool):
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 workpiece_contact_required 必须为布尔值",
                code="E_TEMPLATE_CRITERIA_TYPE",
                details={"step": step_no, "field": "workpiece_contact_required"},
            )
        if not isinstance(criteria["tool_category"], str) or not criteria["tool_category"]:
            _fail(
                f"模板 {template_id} 步骤 {step_no} 的 tool_category 必须为非空字符串",
                code="E_TEMPLATE_CRITERIA_TYPE",
                details={"step": step_no, "field": "tool_category"},
            )
        for numeric_field in ("min_tool_visible_ratio", "min_interaction_strength"):
            value = criteria[numeric_field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                _fail(
                    f"模板 {template_id} 步骤 {step_no} 的 {numeric_field} 必须为数值",
                    code="E_TEMPLATE_CRITERIA_TYPE",
                    details={"step": step_no, "field": numeric_field},
                )
        parsed.append(step)

    duplicates = sorted(number for number, count in number_occurrences.items() if count > 1)
    if duplicates:
        _fail(
            f"模板 {template_id} 步骤序号重复：{', '.join(map(str, duplicates))}",
            code="E_TEMPLATE_DUPLICATE_STEP",
            details={"steps": duplicates},
        )
    step_numbers = sorted(number_occurrences)
    step_set = set(step_numbers)
    transitions = {}
    for step in parsed:
        source = step["step_no"]
        targets = []
        for target in step["allowed_transitions"]:
            if isinstance(target, bool) or not isinstance(target, int):
                _fail(
                    f"模板 {template_id} 步骤 {source} 的跳转目标必须为整数：{target!r}",
                    code="E_TEMPLATE_TRANSITION_TYPE",
                    details={"step": source, "target": target},
                )
            if target not in step_set:
                _fail(
                    f"模板 {template_id} 步骤 {source} 跳转到不存在的步骤 {target}",
                    code="E_TEMPLATE_UNKNOWN_TRANSITION",
                    details={"step": source, "target": target},
                )
            if target == source:
                _fail(
                    f"模板 {template_id} 步骤 {source} 的 allowed_transitions 自环",
                    code="E_TEMPLATE_CYCLE",
                    details={"cycle": [source, source]},
                )
            targets.append(target)
        transitions[source] = sorted(set(targets))

    cycle = _find_cycle(step_numbers, transitions)
    if cycle:
        _fail(
            f"模板 {template_id} 的 allowed_transitions 形成环：{'→'.join(map(str, cycle))}",
            code="E_TEMPLATE_CYCLE",
            details={"cycle": cycle},
        )

    return {
        "template_id": template_id,
        "title": template.get("title", template_id),
        "required_criteria_fields": list(
            declared_required
        ),
        "steps": parsed,
        "step_numbers": step_numbers,
        "transitions": transitions,
        "step_by_no": {step["step_no"]: step for step in parsed},
        "valid": True,
    }


def load_template(path):
    path = Path(path)
    if not path.exists():
        raise TemplateValidationError(
            f"工序模板不存在：{path}", code="E_TEMPLATE_NOT_FOUND", details={"path": str(path)}
        )
    try:
        raw = read_json(path)
    except Exception as exc:
        raise TemplateValidationError(
            f"工序模板不是合法 JSON：{path}",
            code="E_TEMPLATE_JSON",
            details={"path": str(path)},
        ) from exc
    return validate_template(raw)
