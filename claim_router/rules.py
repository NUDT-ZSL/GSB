from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from .util import canonical_digest


KNOWN_FIELDS = (
    "document_id",
    "insurance_type",
    "claim_amount",
    "accident_type",
    "channel",
    "report_time",
)

FIELD_ALIASES = {
    "document_id": "document_id",
    "document_no": "document_id",
    "单证编号": "document_id",
    "insurance_type": "insurance_type",
    "险种代码": "insurance_type",
    "claim_amount": "claim_amount",
    "赔款金额": "claim_amount",
    "accident_type": "accident_type",
    "事故类型": "accident_type",
    "channel": "channel",
    "渠道标识": "channel",
    "report_time": "report_time",
    "报案时间": "report_time",
}

STRING_FIELDS = {
    "document_id",
    "insurance_type",
    "accident_type",
    "channel",
    "report_time",
}

ISO_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?$"
)


class ConditionSyntaxError(ValueError):
    def __init__(self, message: str, position: int):
        super().__init__(message)
        self.message = message
        self.position = position


@dataclass(frozen=True)
class Expr:
    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class Compare(Expr):
    field: str
    operator: str
    value: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "compare",
            "field": self.field,
            "operator": self.operator,
            "value": self.value,
        }


@dataclass(frozen=True)
class Between(Expr):
    field: str
    lower: Any
    upper: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "between",
            "field": self.field,
            "lower": self.lower,
            "upper": self.upper,
        }


@dataclass(frozen=True)
class InSet(Expr):
    field: str
    values: tuple[Any, ...]
    negated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "in",
            "field": self.field,
            "values": list(self.values),
            "negated": self.negated,
        }


@dataclass(frozen=True)
class BoolExpr(Expr):
    operator: str
    operands: tuple[Expr, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.operator,
            "operands": [item.to_dict() for item in self.operands],
        }


@dataclass(frozen=True)
class NotExpr(Expr):
    operand: Expr

    def to_dict(self) -> dict[str, Any]:
        return {"type": "not", "operand": self.operand.to_dict()}


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any
    position: int


KEYWORDS = {
    "AND": "AND",
    "OR": "OR",
    "NOT": "NOT",
    "IN": "IN",
    "BETWEEN": "BETWEEN",
    "TRUE": "TRUE",
    "FALSE": "FALSE",
    "NULL": "NULL",
}

SINGLE_TOKENS = {
    "(": "LPAREN",
    ")": "RPAREN",
    "[": "LBRACKET",
    "]": "RBRACKET",
    ",": "COMMA",
}

DOUBLE_TOKENS = {
    "==": "EQ",
    "!=": "NE",
    ">=": "GE",
    "<=": "LE",
    "&&": "AND",
    "||": "OR",
    "<>": "NE",
}

SINGLE_OPERATORS = {
    "=": "EQ",
    ">": "GT",
    "<": "LT",
    "!": "NOT",
}


def _read_string(text: str, start: int) -> tuple[str, int]:
    quote = text[start]
    index = start + 1
    result: list[str] = []
    while index < len(text):
        char = text[index]
        if char == quote:
            return "".join(result), index + 1
        if char == "\n":
            raise ConditionSyntaxError("字符串不能跨行", start)
        if char != "\\":
            result.append(char)
            index += 1
            continue
        index += 1
        if index >= len(text):
            raise ConditionSyntaxError("字符串转义不完整", start)
        escaped = text[index]
        escapes = {
            "n": "\n",
            "r": "\r",
            "t": "\t",
            "\\": "\\",
            '"': '"',
            "'": "'",
        }
        if escaped == "u":
            digits = text[index + 1 : index + 5]
            if len(digits) != 4 or not re.fullmatch(r"[0-9a-fA-F]{4}", digits):
                raise ConditionSyntaxError("Unicode 转义不合法", index)
            result.append(chr(int(digits, 16)))
            index += 5
            continue
        result.append(escapes.get(escaped, escaped))
        index += 1
    raise ConditionSyntaxError("字符串未闭合", start)


def _lex(text: str) -> list[Token]:
    tokens: list[Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in {'"', "'"}:
            value, next_index = _read_string(text, index)
            tokens.append(Token("STRING", value, index))
            index = next_index
            continue
        pair = text[index : index + 2]
        if pair in DOUBLE_TOKENS:
            tokens.append(Token(DOUBLE_TOKENS[pair], pair, index))
            index += 2
            continue
        if char in SINGLE_TOKENS:
            tokens.append(Token(SINGLE_TOKENS[char], char, index))
            index += 1
            continue
        if char in SINGLE_OPERATORS:
            tokens.append(Token(SINGLE_OPERATORS[char], char, index))
            index += 1
            continue
        if char.isdigit() or (
            char == "-"
            and index + 1 < len(text)
            and text[index + 1].isdigit()
        ):
            start = index
            if char == "-":
                index += 1
            while index < len(text) and text[index].isdigit():
                index += 1
            tokens.append(Token("NUMBER", int(text[start:index]), start))
            continue
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < len(text):
                candidate = text[index]
                if candidate.isalnum() or candidate in {"_", "."}:
                    index += 1
                else:
                    break
            word = text[start:index]
            kind = KEYWORDS.get(word.upper(), "IDENT")
            tokens.append(Token(kind, word, start))
            continue
        raise ConditionSyntaxError(f"无法识别的字符 {char!r}", index)
    tokens.append(Token("EOF", None, len(text)))
    return tokens


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = _lex(text)
        self.index = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.current
        self.index += 1
        return token

    def accept(self, kind: str) -> Token | None:
        if self.current.kind == kind:
            return self.advance()
        return None

    def expect(self, kind: str, description: str) -> Token:
        token = self.accept(kind)
        if token is None:
            raise ConditionSyntaxError(
                f"期望 {description}，实际为 {self.current.value!r}",
                self.current.position,
            )
        return token

    def parse(self) -> Expr:
        if self.current.kind == "EOF":
            raise ConditionSyntaxError("条件不能为空", 0)
        expression = self.parse_or()
        if self.current.kind != "EOF":
            raise ConditionSyntaxError(
                f"多余的内容 {self.current.value!r}", self.current.position
            )
        return expression

    def parse_or(self) -> Expr:
        expression = self.parse_and()
        while self.accept("OR"):
            right = self.parse_and()
            expression = self.combine("or", expression, right)
        return expression

    def parse_and(self) -> Expr:
        expression = self.parse_not()
        while self.accept("AND"):
            right = self.parse_not()
            expression = self.combine("and", expression, right)
        return expression

    def parse_not(self) -> Expr:
        if self.accept("NOT"):
            return NotExpr(self.parse_not())
        return self.parse_primary()

    def parse_primary(self) -> Expr:
        if self.accept("LPAREN"):
            expression = self.parse_or()
            self.expect("RPAREN", "右括号")
            return expression
        token = self.current
        if token.kind != "IDENT":
            raise ConditionSyntaxError(
                f"期望字段名，实际为 {token.value!r}", token.position
            )
        self.advance()
        field = FIELD_ALIASES.get(token.value, token.value)
        if self.accept("BETWEEN"):
            lower = self.parse_literal()
            self.expect("AND", "BETWEEN 中的 AND")
            upper = self.parse_literal()
            return Between(field, lower, upper)
        if self.accept("IN"):
            return InSet(field, self.parse_value_list(), False)
        if self.accept("NOT"):
            self.expect("IN", "NOT 后的 IN")
            return InSet(field, self.parse_value_list(), True)
        operator = self.parse_operator()
        value = self.parse_literal()
        return Compare(field, operator, value)

    def parse_operator(self) -> str:
        mapping = {
            "EQ": "==",
            "NE": "!=",
            "GT": ">",
            "GE": ">=",
            "LT": "<",
            "LE": "<=",
        }
        token = self.current
        if token.kind not in mapping:
            raise ConditionSyntaxError(
                "期望比较运算符", self.current.position
            )
        self.advance()
        return mapping[token.kind]

    def parse_value_list(self) -> tuple[Any, ...]:
        if self.accept("LBRACKET"):
            closing = "RBRACKET"
        elif self.accept("LPAREN"):
            closing = "RPAREN"
        else:
            raise ConditionSyntaxError(
                "IN 后必须是集合", self.current.position
            )
        values: list[Any] = []
        if self.accept(closing):
            return tuple(values)
        while True:
            values.append(self.parse_literal())
            if self.accept(closing):
                return tuple(values)
            self.expect("COMMA", "逗号或集合结束符")

    def parse_literal(self) -> Any:
        token = self.current
        if token.kind == "STRING":
            self.advance()
            return token.value
        if token.kind == "NUMBER":
            self.advance()
            return token.value
        if token.kind == "TRUE":
            self.advance()
            return True
        if token.kind == "FALSE":
            self.advance()
            return False
        if token.kind == "NULL":
            self.advance()
            return None
        raise ConditionSyntaxError(
            f"期望字面量，实际为 {token.value!r}", token.position
        )

    @staticmethod
    def combine(operator: str, left: Expr, right: Expr) -> Expr:
        operands: list[Expr] = []
        for expression in (left, right):
            if isinstance(expression, BoolExpr) and expression.operator == operator:
                operands.extend(expression.operands)
            else:
                operands.append(expression)
        return BoolExpr(operator, tuple(operands))


def parse_condition(text: str) -> Expr:
    if not isinstance(text, str):
        raise ConditionSyntaxError("条件必须是字符串", 0)
    return _Parser(text).parse()


def literal_text(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    return str(value)


def format_expression(expression: Expr) -> str:
    if isinstance(expression, Compare):
        return (
            f"{expression.field} {expression.operator} "
            f"{literal_text(expression.value)}"
        )
    if isinstance(expression, Between):
        return (
            f"{expression.field} BETWEEN {literal_text(expression.lower)} "
            f"AND {literal_text(expression.upper)}"
        )
    if isinstance(expression, InSet):
        values = ", ".join(literal_text(value) for value in expression.values)
        operator = "NOT IN" if expression.negated else "IN"
        return f"{expression.field} {operator} [{values}]"
    if isinstance(expression, BoolExpr):
        separator = " AND " if expression.operator == "and" else " OR "
        return (
            "("
            + separator.join(format_expression(item) for item in expression.operands)
            + ")"
        )
    if isinstance(expression, NotExpr):
        return f"NOT ({format_expression(expression.operand)})"
    raise TypeError(f"unknown expression: {expression!r}")


def expression_fields(expression: Expr) -> list[str]:
    fields: list[str] = []
    if isinstance(expression, (Compare, Between, InSet)):
        fields.append(expression.field)
    elif isinstance(expression, BoolExpr):
        for operand in expression.operands:
            fields.extend(expression_fields(operand))
    elif isinstance(expression, NotExpr):
        fields.extend(expression_fields(expression.operand))
    return fields


@dataclass(frozen=True)
class Evaluation:
    value: bool
    checks: tuple[dict[str, Any], ...]
    failure_detail: str | None


def _leaf_check(
    field: str,
    actual: Any,
    operator: str,
    expected: Any,
    result: bool,
) -> dict[str, Any]:
    return {
        "field": field,
        "actual": actual,
        "operator": operator,
        "expected": expected,
        "result": result,
    }


def evaluate_expression(
    expression: Expr, message: dict[str, Any]
) -> Evaluation:
    checks: list[dict[str, Any]] = []

    def visit(node: Expr) -> tuple[bool, str | None]:
        if isinstance(node, Compare):
            actual = message.get(node.field)
            expected = node.value
            try:
                if node.operator == "==":
                    result = actual == expected
                elif node.operator == "!=":
                    result = actual != expected
                elif node.operator == ">":
                    result = actual > expected
                elif node.operator == ">=":
                    result = actual >= expected
                elif node.operator == "<":
                    result = actual < expected
                elif node.operator == "<=":
                    result = actual <= expected
                else:
                    result = False
            except TypeError:
                result = False
            checks.append(
                _leaf_check(node.field, actual, node.operator, expected, result)
            )
            if result:
                return True, None
            return (
                False,
                f"{format_expression(node)} failed (actual={actual!r})",
            )
        if isinstance(node, Between):
            actual = message.get(node.field)
            try:
                result = node.lower <= actual <= node.upper
            except TypeError:
                result = False
            checks.append(
                _leaf_check(
                    node.field,
                    actual,
                    "between",
                    {"lower": node.lower, "upper": node.upper},
                    result,
                )
            )
            if result:
                return True, None
            return (
                False,
                f"{format_expression(node)} failed (actual={actual!r})",
            )
        if isinstance(node, InSet):
            actual = message.get(node.field)
            try:
                contained = actual in node.values
            except TypeError:
                contained = False
            result = not contained if node.negated else contained
            checks.append(
                _leaf_check(
                    node.field,
                    actual,
                    "not in" if node.negated else "in",
                    list(node.values),
                    result,
                )
            )
            if result:
                return True, None
            return (
                False,
                f"{format_expression(node)} failed (actual={actual!r})",
            )
        if isinstance(node, BoolExpr):
            outcomes = [visit(operand) for operand in node.operands]
            if node.operator == "and":
                failed = [detail for value, detail in outcomes if not value]
                if failed:
                    return False, "AND failed: " + " | ".join(
                        detail or "unknown" for detail in failed
                    )
                return True, None
            if any(value for value, _ in outcomes):
                return True, None
            return (
                False,
                "OR failed: "
                + " | ".join(detail or "unknown" for _, detail in outcomes),
            )
        if isinstance(node, NotExpr):
            value, detail = visit(node.operand)
            if value:
                return (
                    False,
                    f"NOT failed: operand evaluated true: "
                    f"{format_expression(node.operand)}",
                )
            return True, None
        raise TypeError(f"unknown expression: {node!r}")

    value, detail = visit(expression)
    return Evaluation(value, tuple(checks), detail)


def validate_iso_time(value: str) -> bool:
    if not ISO_TIME_RE.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class RoutingRule:
    rule_id: str
    priority: int
    target_queue: str
    condition: str
    expression: Expr
    enabled: bool = True


@dataclass
class RuleSet:
    version: str
    effective_order: int
    digest: str
    rules: tuple[RoutingRule, ...]
    by_id: dict[str, RoutingRule]
    content: dict[str, Any]

    @property
    def active_rules(self) -> tuple[RoutingRule, ...]:
        return tuple(rule for rule in self.rules if rule.enabled)


def _normalise_rule(raw: dict[str, Any]) -> dict[str, Any]:
    expression = parse_condition(raw["condition"])
    return {
        "rule_id": raw["rule_id"],
        "priority": raw["priority"],
        "target_queue": raw["target_queue"],
        "condition": raw["condition"],
        "enabled": raw.get("enabled", True),
        "expression": expression,
    }


def build_ruleset(
    version: str,
    effective_order: int,
    normalised_rules: Iterable[dict[str, Any]],
) -> RuleSet:
    entries = list(normalised_rules)
    content_rules = [
        {
            "rule_id": entry["rule_id"],
            "priority": entry["priority"],
            "target_queue": entry["target_queue"],
            "condition": entry["condition"],
            "enabled": entry.get("enabled", True),
        }
        for entry in sorted(entries, key=lambda item: item["rule_id"])
    ]
    content = {
        "version": version,
        "effective_order": effective_order,
        "rules": content_rules,
    }
    digest = canonical_digest(content)
    rules = tuple(
        RoutingRule(
            rule_id=entry["rule_id"],
            priority=entry["priority"],
            target_queue=entry["target_queue"],
            condition=entry["condition"],
            expression=entry["expression"],
            enabled=entry.get("enabled", True),
        )
        for entry in entries
    )
    ordered = tuple(
        sorted(rules, key=lambda rule: (-rule.priority, rule.rule_id))
    )
    return RuleSet(
        version=version,
        effective_order=effective_order,
        digest=digest,
        rules=ordered,
        by_id={rule.rule_id: rule for rule in rules},
        content=content,
    )


def ruleset_from_content(content: dict[str, Any]) -> RuleSet:
    normalised = [_normalise_rule(raw) for raw in content["rules"]]
    ruleset = build_ruleset(
        content["version"], content["effective_order"], normalised
    )
    return ruleset


def _issue(
    code: str,
    category: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    item = {"code": code, "category": category, "message": message}
    item.update(extra)
    return item


def _validate_leaf_types(
    expression: Expr,
    rule_id: str,
    rule_index: int,
    issues: list[dict[str, Any]],
) -> None:
    nodes: list[Expr]
    if isinstance(expression, BoolExpr):
        for operand in expression.operands:
            _validate_leaf_types(operand, rule_id, rule_index, issues)
        return
    if isinstance(expression, NotExpr):
        _validate_leaf_types(expression.operand, rule_id, rule_index, issues)
        return
    nodes = [expression]
    for node in nodes:
        if isinstance(node, Compare):
            field = node.field
            values = [node.value]
        elif isinstance(node, Between):
            field = node.field
            values = [node.lower, node.upper]
        elif isinstance(node, InSet):
            field = node.field
            values = list(node.values)
        else:
            continue
        if field not in KNOWN_FIELDS:
            continue
        if field == "claim_amount":
            valid = all(type(value) is int for value in values)
            expected = "整数分值"
        elif field in STRING_FIELDS:
            valid = all(isinstance(value, str) for value in values)
            expected = "字符串"
        else:
            valid = True
            expected = ""
        if not valid:
            issues.append(
                _issue(
                    "CONDITION_TYPE_ERROR",
                    "condition_type_error",
                    f"字段 {field} 的条件值必须是{expected}",
                    rule_id=rule_id,
                    rule_index=rule_index,
                    field=field,
                )
            )
            continue
        if field == "report_time":
            invalid = [
                value
                for value in values
                if isinstance(value, str) and not validate_iso_time(value)
            ]
            if invalid:
                issues.append(
                    _issue(
                        "CONDITION_TIME_ERROR",
                        "condition_type_error",
                        "report_time 条件字面量不是合法 ISO-8601 时间",
                        rule_id=rule_id,
                        rule_index=rule_index,
                        field=field,
                        values=invalid,
                    )
                )


def _sort_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    category_order = {
        "rule_file_error": 0,
        "queue_source_error": 1,
        "invalid_rule": 2,
        "syntax_error": 3,
        "unknown_field": 4,
        "unknown_queue": 5,
        "invalid_priority": 6,
        "duplicate_priority": 7,
        "duplicate_rule_id": 8,
        "condition_type_error": 9,
    }
    def sort_key(issue: dict[str, Any]) -> tuple[Any, ...]:
        priority = issue.get("priority")
        if type(priority) is not int:
            priority = 0
        rule_index = issue.get("rule_index")
        if type(rule_index) is not int:
            rule_index = 0
        return (
            rule_index,
            category_order.get(issue.get("category", ""), 99),
            priority,
            str(issue.get("field") or ""),
            str(issue.get("code", "")),
            str(issue.get("message", "")),
        )

    return sorted(issues, key=sort_key)


@dataclass
class RuleValidation:
    version: str | None
    effective_order: int | None
    valid: bool
    issues: list[dict[str, Any]]
    ruleset: RuleSet | None
    rule_count: int

    def to_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for issue in self.issues:
            category = issue.get("category", "unknown")
            counts[category] = counts.get(category, 0) + 1
        return {
            "valid": self.valid,
            "version": self.version,
            "effective_order": self.effective_order,
            "rule_count": self.rule_count,
            "digest": self.ruleset.digest if self.ruleset else None,
            "errors": self.issues,
            "error_counts": counts,
        }


def validate_rules(
    document: Any,
    queue_names: set[str],
    queue_source_ok: bool = True,
    preflight_issues: list[dict[str, Any]] | None = None,
) -> RuleValidation:
    issues: list[dict[str, Any]] = list(preflight_issues or [])
    if not isinstance(document, dict):
        issues.append(
            _issue(
                "RULE_DOCUMENT_ERROR",
                "rule_file_error",
                "规则文件顶层必须是 JSON 对象",
            )
        )
        return RuleValidation(None, None, False, _sort_issues(issues), None, 0)

    version = document.get("version")
    effective_order = document.get("effective_order")
    if not isinstance(version, str) or not version:
        issues.append(
            _issue(
                "MISSING_VERSION",
                "rule_file_error",
                "规则集 version 必须是非空字符串",
            )
        )
        version = None
    if type(effective_order) is not int or effective_order <= 0:
        issues.append(
            _issue(
                "INVALID_EFFECTIVE_ORDER",
                "rule_file_error",
                "effective_order 必须是正整数",
            )
        )
        effective_order = None
    raw_rules = document.get("rules")
    if not isinstance(raw_rules, list):
        issues.append(
            _issue(
                "INVALID_RULES",
                "rule_file_error",
                "rules 必须是数组",
            )
        )
        return RuleValidation(
            version,
            effective_order,
            False,
            _sort_issues(issues),
            None,
            0,
        )
    if not raw_rules:
        issues.append(
            _issue("EMPTY_RULESET", "rule_file_error", "规则集不能为空")
        )

    normalised: list[dict[str, Any]] = []
    valid_priorities: list[tuple[int, str, int]] = []
    valid_ids: list[tuple[str, int]] = []
    for index, raw in enumerate(raw_rules, start=1):
        if not isinstance(raw, dict):
            issues.append(
                _issue(
                    "INVALID_RULE",
                    "invalid_rule",
                    "规则条目必须是 JSON 对象",
                    rule_index=index,
                )
            )
            continue
        rule_id = raw.get("rule_id")
        priority = raw.get("priority")
        target_queue = raw.get("target_queue")
        condition = raw.get("condition")
        enabled = raw.get("enabled", True)
        structural_ok = True
        if not isinstance(rule_id, str) or not rule_id:
            issues.append(
                _issue(
                    "INVALID_RULE_ID",
                    "invalid_rule",
                    "rule_id 必须是非空字符串",
                    rule_index=index,
                )
            )
            structural_ok = False
        if type(priority) is not int or priority <= 0:
            issues.append(
                _issue(
                    "INVALID_PRIORITY",
                    "invalid_priority",
                    "priority 必须是正整数",
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                    priority=priority,
                )
            )
            structural_ok = False
        if not isinstance(target_queue, str) or not target_queue:
            issues.append(
                _issue(
                    "INVALID_TARGET_QUEUE",
                    "invalid_rule",
                    "target_queue 必须是非空字符串",
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                )
            )
            structural_ok = False
        if not isinstance(condition, str) or not condition.strip():
            issues.append(
                _issue(
                    "INVALID_CONDITION",
                    "invalid_rule",
                    "condition 必须是非空字符串",
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                )
            )
            structural_ok = False
        if type(enabled) is not bool:
            issues.append(
                _issue(
                    "INVALID_ENABLED",
                    "invalid_rule",
                    "enabled 必须是布尔值",
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                )
            )
            structural_ok = False

        if isinstance(rule_id, str) and rule_id:
            valid_ids.append((rule_id, index))
        if type(priority) is int and priority > 0:
            valid_priorities.append(
                (priority, rule_id if isinstance(rule_id, str) else "", index)
            )

        if isinstance(target_queue, str) and target_queue:
            if queue_source_ok and target_queue not in queue_names:
                issues.append(
                    _issue(
                        "UNKNOWN_QUEUE",
                        "unknown_queue",
                        f"目标队列 {target_queue!r} 不在队列清单中",
                        rule_id=rule_id if isinstance(rule_id, str) else None,
                        rule_index=index,
                        target_queue=target_queue,
                    )
                )
                structural_ok = False

        if not isinstance(condition, str) or not condition.strip():
            continue
        try:
            expression = parse_condition(condition)
        except ConditionSyntaxError as error:
            issues.append(
                _issue(
                    "RULE_SYNTAX_ERROR",
                    "syntax_error",
                    error.message,
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                    position=error.position,
                )
            )
            continue
        if isinstance(rule_id, str):
            _validate_leaf_types(expression, rule_id, index, issues)
        unknown_fields = sorted(
            {
                field
                for field in expression_fields(expression)
                if field not in KNOWN_FIELDS
            }
        )
        for field in unknown_fields:
            issues.append(
                _issue(
                    "UNKNOWN_FIELD",
                    "unknown_field",
                    f"条件引用了未知字段 {field!r}",
                    rule_id=rule_id if isinstance(rule_id, str) else None,
                    rule_index=index,
                    field=field,
                )
            )
        if unknown_fields:
            structural_ok = False
        if structural_ok:
            normalised.append(
                {
                    "rule_id": rule_id,
                    "priority": priority,
                    "target_queue": target_queue,
                    "condition": condition,
                    "enabled": enabled,
                    "expression": expression,
                }
            )

    priorities: dict[int, list[tuple[str, int]]] = {}
    for priority, rule_id, index in valid_priorities:
        priorities.setdefault(priority, []).append((rule_id, index))
    for priority in sorted(priorities):
        entries = priorities[priority]
        if len(entries) > 1:
            issues.append(
                _issue(
                    "DUPLICATE_PRIORITY",
                    "duplicate_priority",
                    f"优先级 {priority} 被多个规则重复使用",
                    priority=priority,
                    rule_ids=[rule_id for rule_id, _ in entries],
                    rule_indexes=[index for _, index in entries],
                )
            )

    identifiers: dict[str, list[int]] = {}
    for rule_id, index in valid_ids:
        identifiers.setdefault(rule_id, []).append(index)
    for rule_id in sorted(identifiers):
        indexes = identifiers[rule_id]
        if len(indexes) > 1:
            issues.append(
                _issue(
                    "DUPLICATE_RULE_ID",
                    "duplicate_rule_id",
                    f"规则标识 {rule_id!r} 重复",
                    rule_id=rule_id,
                    rule_indexes=indexes,
                )
            )

    sorted_issues = _sort_issues(issues)
    if sorted_issues or version is None or effective_order is None:
        return RuleValidation(
            version,
            effective_order,
            False,
            sorted_issues,
            None,
            len(raw_rules),
        )
    ruleset = build_ruleset(version, effective_order, normalised)
    return RuleValidation(
        version,
        effective_order,
        True,
        [],
        ruleset,
        len(raw_rules),
    )
