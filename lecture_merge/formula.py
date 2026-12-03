"""Small, dependency-free LaTeX-like formula normalizer and signer.

The parser intentionally supports the compact subset used in teaching
handouts, not the whole LaTeX language. Unsupported input is surfaced as
an anomaly and still receives a deterministic signature.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import hashlib
import json
import re
from typing import Any, Iterable


class FormulaParseError(ValueError):
    pass


@dataclass
class FormulaResult:
    source: str
    normalized: str
    ast: Any
    signature: str
    signature_parts: list[dict[str, Any]]
    shape_signature: str
    independent_signature: str
    literal_values: list[str]
    parse_status: str
    anomalies: list[dict[str, str]] = field(default_factory=list)


_COMMANDS = {
    "frac": "frac",
    "dfrac": "frac",
    "tfrac": "frac",
    "sqrt": "sqrt",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "tg": "tan",
    "cot": "cot",
    "sec": "sec",
    "csc": "csc",
    "log": "log",
    "ln": "ln",
    "exp": "exp",
    "max": "max",
    "min": "min",
    "abs": "abs",
    "operatorname": "operatorname",
    "mathrm": "mathrm",
}

_FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "exp",
    "max", "min", "abs",
}

_GREEK = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta",
    "eta", "theta", "iota", "kappa", "lambda", "mu", "nu", "xi", "pi",
    "rho", "sigma", "tau", "upsilon", "phi", "varphi", "chi", "psi",
    "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
    "Phi", "Psi", "Omega",
}

_RELATION_COMMANDS = {
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠",
    "neq": "≠", "lt": "<", "gt": ">", "in": "∈", "notin": "∉",
    "cup": "∪", "cap": "∩",
}

_SYMBOL_COMMANDS = {
    "cdot": "*", "times": "*", "ast": "*", "div": "/",
    "pm": "±", "mp": "∓", "infty": "∞", "ldots": "…", "cdots": "…",
    "quad": "", "qquad": "", ",": "", ";": "", "!": "", ":": "",
}


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    pos: int


def _strip_outer(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text.startswith("$$") and text.endswith("$$"):
        text = text[2:-2]
    elif len(text) >= 2 and text[0] == "$" and text[-1] == "$":
        text = text[1:-1]
    elif len(text) >= 4 and text.startswith(r"\(") and text.endswith(r"\)"):
        text = text[2:-2]
    elif len(text) >= 4 and text.startswith(r"\[") and text.endswith(r"\]"):
        text = text[2:-2]
    return text


def _preprocess(text: str) -> str:
    text = _strip_outer(text)
    text = text.replace("\u00a0", " ")
    for command in ("\\left", "\\right", "\\big", "\\Big", "\\bigl", "\\bigr"):
        text = text.replace(command, "")
    text = text.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    text = re.sub(r"\\(?:quad|qquad)", " ", text)
    text = re.sub(r"\\[,;!:]", " ", text)
    text = text.replace("\\cdot", "*").replace("\\times", "*")
    text = text.replace("\\div", "/").replace("\\ast", "*")
    return text.strip()


def _read_group_text(text: str, start: int) -> tuple[str, int]:
    """Read a balanced {...} group beginning at *start*."""
    if start >= len(text) or text[start] != "{":
        return "", start
    depth = 1
    i = start + 1
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
        i += 1
    return text[start + 1:], len(text)


def _normalize_function_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"\s+", "", name)
    return {
        "tangent": "tan",
        "arcsin": "asin",
        "arccos": "acos",
        "arctan": "atan",
    }.get(name, name)


def lex_formula(text: str) -> tuple[list[Token], list[dict[str, str]]]:
    text = _preprocess(text)
    tokens: list[Token] = []
    anomalies: list[dict[str, str]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "\\":
            j = i + 1
            if j < n and text[j].isalpha():
                while j < n and text[j].isalpha():
                    j += 1
                command = text[i + 1:j]
            elif j < n:
                command = text[j]
                j += 1
            else:
                anomalies.append({"type": "unknown_symbol", "value": "\\"})
                tokens.append(Token("UNKNOWN", "\\", i))
                i = j
                continue
            if command in ("operatorname", "mathrm"):
                group, end = _read_group_text(text, j)
                if group:
                    name = _normalize_function_name(group)
                    tokens.append(Token("FUNC", name, i))
                    i = end
                    continue
                anomalies.append({"type": "unknown_symbol", "value": "\\" + command})
                tokens.append(Token("UNKNOWN", "\\" + command, i))
                i = j
                continue
            if command in _COMMANDS:
                kind = "FUNC" if _COMMANDS[command] in _FUNCTIONS else "CMD"
                tokens.append(Token(kind, _COMMANDS[command], i))
            elif command in _GREEK:
                tokens.append(Token("IDENT", command, i))
            elif command in _RELATION_COMMANDS:
                tokens.append(Token("REL", _RELATION_COMMANDS[command], i))
            elif command in _SYMBOL_COMMANDS:
                value = _SYMBOL_COMMANDS[command]
                if value:
                    if value in "+-*/":
                        tokens.append(Token("OP", value, i))
                    elif value in "≤≥≠<>∈∉∪∩":
                        tokens.append(Token("REL", value, i))
                    elif value == "±":
                        tokens.append(Token("OP", "±", i))
                    else:
                        tokens.append(Token("IDENT", value, i))
            else:
                anomalies.append({"type": "unknown_symbol", "value": "\\" + command})
                tokens.append(Token("UNKNOWN", "\\" + command, i))
            i = j
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            j = i
            seen_dot = False
            while j < n and (text[j].isdigit() or (text[j] == "." and not seen_dot)):
                seen_dot = seen_dot or text[j] == "."
                j += 1
            tokens.append(Token("NUM", text[i:j], i))
            i = j
            continue
        if ch.isalpha():
            j = i + 1
            while j < n and text[j].isalpha():
                j += 1
            value = text[i:j]
            if value.lower() in _FUNCTIONS:
                tokens.append(Token("FUNC", _normalize_function_name(value), i))
            else:
                for offset, letter in enumerate(value):
                    tokens.append(Token("IDENT", letter, i + offset))
            i = j
            continue
        if ch in "{}":
            tokens.append(Token("LBRACE" if ch == "{" else "RBRACE", ch, i))
        elif ch == "(":
            tokens.append(Token("LPAREN", ch, i))
        elif ch == ")":
            tokens.append(Token("RPAREN", ch, i))
        elif ch == "[":
            tokens.append(Token("LBRACKET", ch, i))
        elif ch == "]":
            tokens.append(Token("RBRACKET", ch, i))
        elif ch == ",":
            tokens.append(Token("COMMA", ch, i))
        elif ch in "+-":
            tokens.append(Token("OP", ch, i))
        elif ch in "*/÷":
            tokens.append(Token("OP", "/" if ch == "÷" else ch, i))
        elif ch == "^":
            tokens.append(Token("CARET", ch, i))
        elif ch == "_":
            tokens.append(Token("UNDERSCORE", ch, i))
        elif ch == "=":
            tokens.append(Token("REL", "=", i))
        elif ch in "<>":
            tokens.append(Token("REL", ch, i))
        elif ch in "≤≥≠∈∉∪∩":
            tokens.append(Token("REL", ch, i))
        elif ch == "|":
            tokens.append(Token("BAR", ch, i))
        elif ch in "±∓":
            tokens.append(Token("OP", ch, i))
        else:
            anomalies.append({"type": "unknown_symbol", "value": ch})
            tokens.append(Token("UNKNOWN", ch, i))
        i += 1
    tokens.append(Token("EOF", "", n))
    return tokens, anomalies


class Parser:
    def __init__(self, tokens: list[Token], anomalies: list[dict[str, str]]):
        self.tokens = tokens
        self.pos = 0
        self.anomalies = anomalies

    def peek(self, offset: int = 0) -> Token:
        idx = min(self.pos + offset, len(self.tokens) - 1)
        return self.tokens[idx]

    def take(self, kind: str | None = None, value: str | None = None) -> Token:
        token = self.peek()
        if kind is not None and token.kind != kind:
            raise FormulaParseError(
                f"expected {kind}, got {token.kind}({token.value!r}) at {token.pos}"
            )
        if value is not None and token.value != value:
            raise FormulaParseError(
                f"expected {value!r}, got {token.value!r} at {token.pos}"
            )
        self.pos += 1
        return token

    def parse(self) -> Any:
        if self.peek().kind == "EOF":
            raise FormulaParseError("empty formula")
        result = self.parse_relation()
        if self.peek().kind != "EOF":
            while self.peek().kind != "EOF" and self.can_start_atom(self.peek()):
                result = ("op", "mul", result, self.parse_unary())
            if self.peek().kind != "EOF":
                token = self.peek()
                self.anomalies.append(
                    {"type": "unconsumed_token", "value": token.value or token.kind}
                )
        return result

    @staticmethod
    def can_start_atom(token: Token) -> bool:
        return token.kind in {
            "NUM", "IDENT", "FUNC", "CMD", "LPAREN", "LBRACE", "LBRACKET",
            "UNKNOWN",
        }

    def parse_relation(self) -> Any:
        left = self.parse_additive()
        while self.peek().kind == "REL":
            op = self.take("REL").value
            right = self.parse_additive()
            left = ("rel", op, left, right)
        return left

    def parse_additive(self) -> Any:
        left = self.parse_multiplicative()
        while self.peek().kind == "OP" and self.peek().value in "+-":
            op = self.take("OP").value
            right = self.parse_multiplicative()
            left = ("op", op, left, right)
        return left

    def parse_multiplicative(self) -> Any:
        left = self.parse_unary()
        while True:
            token = self.peek()
            if token.kind == "OP" and token.value in "*/":
                op = self.take("OP").value
                right = self.parse_unary()
                left = ("op", op, left, right)
            elif self.can_start_atom(token):
                right = self.parse_unary()
                left = ("op", "*", left, right)
            else:
                break
        return left

    def parse_unary(self) -> Any:
        if self.peek().kind == "OP" and self.peek().value in "+-":
            op = self.take("OP").value
            operand = self.parse_unary()
            return ("op", op, operand) if op == "-" else operand
        return self.parse_power()

    def parse_power(self) -> Any:
        base = self.parse_atom()
        while self.peek().kind in ("CARET", "UNDERSCORE"):
            if self.peek().kind == "UNDERSCORE":
                self.take("UNDERSCORE")
                if base[0] == "var":
                    sub = self.parse_atom()
                    base = ("var", render_compact(base) + "_" + render_compact(sub))
                else:
                    self.anomalies.append(
                        {"type": "ignored_subscript", "value": render_compact(base)}
                    )
                    self.parse_atom()
                continue
            self.take("CARET")
            exponent = self.parse_unary()
            base = ("op", "^", base, exponent)
        return base

    def parse_atom(self) -> Any:
        token = self.peek()
        if token.kind == "NUM":
            self.take("NUM")
            return ("num", token.value)
        if token.kind == "IDENT":
            self.take("IDENT")
            name = token.value
            if self.can_start_atom(self.peek()) and self.peek().kind in {
                "LPAREN", "LBRACE"
            }:
                arg = self.parse_argument()
                return ("func", _normalize_function_name(name), arg)
            return ("var", name)
        if token.kind == "FUNC":
            self.take("FUNC")
            if self.can_start_atom(self.peek()):
                arg = self.parse_argument()
            else:
                arg = ("var", "x")
                self.anomalies.append(
                    {"type": "function_without_argument", "value": token.value}
                )
            return ("func", token.value, arg)
        if token.kind == "CMD":
            self.take("CMD")
            if token.value == "frac":
                numerator = self.parse_argument()
                denominator = self.parse_argument()
                return ("op", "/", numerator, denominator)
            if token.value == "sqrt":
                index = None
                if self.peek().kind == "LBRACKET":
                    self.take("LBRACKET")
                    index = self.parse_relation()
                    if self.peek().kind == "RBRACKET":
                        self.take("RBRACKET")
                    else:
                        self.anomalies.append(
                            {"type": "unclosed_sqrt_index", "value": "["}
                        )
                radicand = self.parse_argument()
                if index is None:
                    return ("sqrt", radicand)
                return ("root", index, radicand)
            raise FormulaParseError(f"unknown command {token.value}")
        if token.kind in ("LPAREN", "LBRACE", "LBRACKET"):
            open_kind = token.kind
            self.take(open_kind)
            close_kind = {
                "LPAREN": "RPAREN",
                "LBRACE": "RBRACE",
                "LBRACKET": "RBRACKET",
            }[open_kind]
            items = [self.parse_relation()]
            while self.peek().kind == "COMMA":
                self.take("COMMA")
                items.append(self.parse_relation())
            if self.peek().kind == close_kind:
                self.take(close_kind)
            elif self.peek().kind in ("RPAREN", "RBRACE", "RBRACKET"):
                self.anomalies.append(
                    {"type": "mismatched_delimiter", "value": self.peek().value}
                )
                self.take(self.peek().kind)
            else:
                self.anomalies.append(
                    {"type": "unclosed_group", "value": token.value}
                )
            if len(items) == 1:
                return items[0]
            return ("tuple", *items)
        if token.kind == "UNKNOWN":
            self.take("UNKNOWN")
            return ("unknown", token.value)
        if token.kind == "OP" and token.value in "±∓":
            self.take("OP")
            return ("unary_symbol", token.value)
        raise FormulaParseError(
            f"unexpected {token.kind}({token.value!r}) at {token.pos}"
        )

    def parse_argument(self) -> Any:
        if self.peek().kind in ("LBRACE", "LPAREN", "LBRACKET"):
            return self.parse_atom()
        return self.parse_unary()


def _fraction(value: str) -> Fraction:
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise FormulaParseError(f"invalid number {value!r}") from exc


def _num(value: Fraction) -> tuple[str, str]:
    if value.denominator == 1:
        return ("num", str(value.numerator))
    return ("num", f"{value.numerator}/{value.denominator}")


def _num_value(node: Any) -> Fraction | None:
    if node[0] == "num":
        try:
            return Fraction(node[1])
        except (ValueError, ZeroDivisionError):
            return None
    return None


def _canonical_power(base: Any, exponent: Any) -> Any:
    exp_value = _num_value(exponent)
    base_value = _num_value(base)
    if exp_value is not None and exp_value == 0:
        return ("num", "1")
    if exp_value is not None and exp_value == 1:
        return base
    if base_value is not None and exp_value is not None and exp_value.denominator == 1:
        power = int(exp_value)
        if abs(power) <= 64:
            try:
                return _num(base_value ** power)
            except (OverflowError, ZeroDivisionError):
                pass
    return ("op", "^", base, exponent)


def _canonical_mul(factors: Iterable[Any]) -> Any:
    flat: list[Any] = []
    numeric = Fraction(1)
    for factor in factors:
        if factor[0] == "op" and factor[1] == "mul":
            flat.extend(factor[2:])
        elif factor[0] == "num":
            value = _num_value(factor)
            if value is None:
                flat.append(factor)
            else:
                numeric *= value
        else:
            flat.append(factor)
    if numeric == 0:
        return ("num", "0")
    if numeric != 1 or not flat:
        flat.append(_num(numeric))
    flat.sort(key=compact_key)
    if not flat:
        return ("num", "1")
    if len(flat) == 1:
        return flat[0]
    return ("op", "mul", *flat)


def _canonical_add(terms: Iterable[Any]) -> Any:
    flat: list[Any] = []
    numeric = Fraction(0)
    for term in terms:
        if term[0] == "op" and term[1] == "add":
            flat.extend(term[2:])
        elif term[0] == "num":
            value = _num_value(term)
            if value is None:
                flat.append(term)
            else:
                numeric += value
        else:
            flat.append(term)
    if numeric != 0 or not flat:
        flat.append(_num(numeric))
    flat.sort(key=compact_key)
    if len(flat) == 1:
        return flat[0]
    return ("op", "add", *flat)


def _canonical_neg(node: Any) -> Any:
    if node[0] == "num":
        value = _num_value(node)
        if value is not None:
            return _num(-value)
    if node[0] == "op" and node[1] == "neg":
        return node[2]
    return ("op", "neg", node)


def canonicalize(node: Any) -> Any:
    kind = node[0]
    if kind == "num":
        return _num(_fraction(node[1]))
    if kind in ("var", "unknown", "unary_symbol"):
        return node
    if kind == "func":
        return ("func", _normalize_function_name(node[1]), canonicalize(node[2]))
    if kind == "tuple":
        return ("tuple", *(canonicalize(item) for item in node[1:]))
    if kind == "sqrt":
        radicand = canonicalize(node[1])
        return _canonical_power(radicand, ("num", "1/2"))
    if kind == "root":
        index = canonicalize(node[1])
        radicand = canonicalize(node[2])
        return _canonical_power(radicand, _canonical_power(index, ("num", "-1")))
    if kind == "rel":
        return ("rel", node[1], canonicalize(node[2]), canonicalize(node[3]))
    if kind != "op":
        return node
    op = node[1]
    args = [canonicalize(arg) for arg in node[2:]]
    if op == "+":
        return _canonical_add(args)
    if op == "-":
        if len(args) == 1:
            return _canonical_neg(args[0])
        return _canonical_add([args[0], _canonical_neg(args[1])])
    if op == "neg":
        return _canonical_neg(args[0])
    if op == "*":
        return _canonical_mul(args)
    if op == "/":
        numerator, denominator = args
        reciprocal = _canonical_power(denominator, ("num", "-1"))
        return _canonical_mul([numerator, reciprocal])
    if op == "^":
        return _canonical_power(args[0], args[1])
    if op in ("±", "∓"):
        return ("op", op, *args)
    return ("op", op, *args)


def compact_key(node: Any) -> str:
    return json.dumps(_jsonable(node), ensure_ascii=False, separators=(",", ":"))


def _jsonable(node: Any) -> Any:
    if isinstance(node, tuple):
        return [_jsonable(item) for item in node]
    return node


def _formula_values(node: Any, values: list[str]) -> None:
    if node[0] == "num":
        values.append(node[1])
        return
    for child in node[1:]:
        if isinstance(child, tuple):
            _formula_values(child, values)


def _shape(node: Any) -> Any:
    if node[0] == "num":
        return ("num", "*")
    if isinstance(node, tuple):
        children = [
            _shape(item) if isinstance(item, tuple) else item
            for item in node[1:]
        ]
        return ("type", node[0], *children)
    return node


def _signature_parts(
    node: Any,
    depth: int = 0,
    parts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if parts is None:
        parts = []
    kind = node[0]
    item: dict[str, Any] = {"depth": depth, "node": kind}
    if kind == "op":
        item["operator"] = node[1]
        item["arity"] = len(node) - 2
        item["operand_types"] = [child[0] for child in node[2:]]
    elif kind == "func":
        item["operator"] = node[1]
        item["arity"] = 1
        item["operand_types"] = [node[2][0]]
    elif kind == "rel":
        item["operator"] = node[1]
        item["arity"] = 2
        item["operand_types"] = [node[2][0], node[3][0]]
    elif kind == "num":
        item["operand_type"] = "number"
    elif kind == "var":
        item["operand_type"] = "variable"
    else:
        item["operand_type"] = kind
    parts.append(item)
    for child in node[1:]:
        if isinstance(child, tuple):
            _signature_parts(child, depth + 1, parts)
    return parts


def _independent_signature(node: Any) -> str:
    """A second encoding: post-order typed RPN instead of AST JSON."""
    tokens: list[str] = []

    def emit(current: Any) -> None:
        kind = current[0]
        if kind == "num":
            tokens.append("N" + current[1])
        elif kind == "var":
            tokens.append("V" + current[1])
        elif kind == "unknown":
            tokens.append("U" + current[1])
        elif kind == "func":
            emit(current[2])
            tokens.append("F" + current[1] + "/1")
        elif kind == "tuple":
            for child in current[1:]:
                emit(child)
            tokens.append(f"T/{len(current) - 1}")
        elif kind == "op":
            for child in current[2:]:
                emit(child)
            tokens.append(f"O{current[1]}/{len(current) - 2}")
        elif kind == "rel":
            emit(current[2])
            emit(current[3])
            tokens.append("R" + current[1])
        else:
            tokens.append("X" + repr(current))

    emit(node)
    return "rpn1_" + hashlib.sha256(("\x1f".join(tokens)).encode("utf-8")).hexdigest()


def _hash_json(value: Any) -> str:
    payload = json.dumps(
        _jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def render_compact(node: Any) -> str:
    return render_formula(node)


def render_formula(node: Any, parent_prec: int = 0) -> str:
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        return node[1]
    if kind == "unknown":
        return f"[?{node[1]}]"
    if kind == "unary_symbol":
        return node[1]
    if kind == "func":
        arg = render_formula(node[2], 0)
        if node[2][0] in ("op", "rel") and node[2][1] not in ("^",):
            arg = f"({arg})"
        return f"{node[1]}({arg})"
    if kind == "tuple":
        return "(" + ",".join(render_formula(item) for item in node[1:]) + ")"
    if kind == "rel":
        text = f"{render_formula(node[2], 4)}{node[1]}{render_formula(node[3], 4)}"
        return f"({text})" if parent_prec > 4 else text
    if kind != "op":
        return str(node)
    op = node[1]
    if op == "add":
        pieces: list[str] = []
        for index, term in enumerate(node[2:]):
            negated = term[0] == "op" and term[1] == "neg"
            actual = term[2] if negated else term
            rendered = render_formula(actual, 2)
            if index == 0:
                pieces.append(("-" if negated else "") + rendered)
            else:
                pieces.append(("-" if negated else "+") + rendered)
        text = "".join(pieces)
        return f"({text})" if parent_prec > 1 else text
    if op == "neg":
        text = "-" + render_formula(node[2], 3)
        return f"({text})" if parent_prec > 3 else text
    if op == "mul":
        factors = list(node[2:])
        reciprocals: list[Any] = []
        remaining: list[Any] = []
        for factor in factors:
            if factor[0] == "op" and factor[1] == "^" and factor[3] == ("num", "-1"):
                reciprocals.append(factor[2])
            else:
                remaining.append(factor)
        if reciprocals:
            numerator = "*".join(render_formula(item, 3) for item in remaining) or "1"
            denominator = "*".join(render_formula(item, 3) for item in reciprocals)
            if len(reciprocals) > 1 and any(item[0] == "op" for item in reciprocals):
                denominator = f"({denominator})"
            text = f"{numerator}/{denominator}"
        else:
            text = "*".join(render_formula(item, 3) for item in remaining)
        return f"({text})" if parent_prec > 3 else text
    if op == "^":
        base = render_formula(node[2], 4)
        exponent = node[3]
        if exponent[0] == "num" and exponent[1] == "-1":
            return f"1/{base}"
        exponent_text = render_formula(exponent, 0)
        if exponent[0] == "num" and (
            "/" in exponent[1] or exponent[1].startswith("-")
        ):
            exponent_text = f"({exponent_text})"
        text = f"{base}^{exponent_text}"
        return f"({text})" if parent_prec > 4 else text
    text = f"{node[1]}({','.join(render_formula(item) for item in node[2:])})"
    return f"({text})" if parent_prec > 3 else text


def analyze_formula(source: str) -> FormulaResult:
    raw = str(source or "")
    if not raw.strip() or raw.strip() in ("$", "$$"):
        return FormulaResult(
            source=raw,
            normalized="",
            ast=("unknown", "empty"),
            signature="ast1_" + _hash_json(("unknown", "empty")),
            signature_parts=[{"depth": 0, "node": "unknown", "operand_type": "empty"}],
            shape_signature="shape1_" + _hash_json(("unknown", "empty")),
            independent_signature="rpn1_" + _hash_json(("unknown", "empty")),
            literal_values=[],
            parse_status="empty",
            anomalies=[{"type": "empty_formula", "value": ""}],
        )
    tokens, anomalies = lex_formula(raw)
    status = "ok"
    try:
        ast = Parser(tokens, anomalies).parse()
        canonical = canonicalize(ast)
    except (FormulaParseError, RecursionError) as exc:
        status = "error"
        anomalies.append({"type": "parse_error", "value": str(exc)})
        canonical = ("unknown", _preprocess(raw))
    if anomalies and status == "ok":
        status = "warning"
    parts = _signature_parts(canonical)
    values: list[str] = []
    _formula_values(canonical, values)
    return FormulaResult(
        source=raw,
        normalized=render_formula(canonical),
        ast=canonical,
        signature="ast1_" + _hash_json(canonical),
        signature_parts=parts,
        shape_signature="shape1_" + _hash_json(_shape(canonical)),
        independent_signature=_independent_signature(canonical),
        literal_values=values,
        parse_status=status,
        anomalies=anomalies,
    )
