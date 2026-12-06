# 公式区符号级切分与结构树构造。
# 支持等号两边区分、分式(\frac{a}{b} 或 a/b)、根式(\sqrt{x})、
# 指数(x^2)、括号嵌套层级；同时输出符号项清单与结构歧义标记。
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any


@dataclass
class Token:
    kind: str  # NUM VAR OP LPAREN RPAREN LBRACE RBRACE FUNC CARET UNDER
    text: str
    pos: int  # 在公式串内的字符偏移


@dataclass
class Node:
    kind: str  # num var add mul div pow sqrt neg group equation
    value: str = ""
    children: list["Node"] = field(default_factory=list)
    node_id: str = ""
    depth: int = 0  # 括号嵌套层级
    pos: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "kind": self.kind,
            "value": self.value,
            "depth": self.depth,
            "children": [c.to_dict() for c in self.children],
        }


@dataclass
class Ambiguity:
    code: str  # UNMATCHED_BRACKET | EXP_OR_SUBSCRIPT
    detail: str
    node_id: str
    pos: int


@dataclass
class FormulaTree:
    formula_ref: str
    raw: str
    tokens: list[Token]
    root: Node | None
    variables: list[str]
    ambiguities: list[Ambiguity]

    def to_dict(self) -> dict[str, Any]:
        return {
            "formula_ref": self.formula_ref,
            "raw": self.raw,
            "symbols": [{"kind": t.kind, "text": t.text, "pos": t.pos} for t in self.tokens],
            "variables": self.variables,
            "tree": self.root.to_dict() if self.root else None,
            "ambiguities": [
                {"code": a.code, "detail": a.detail, "node_id": a.node_id, "pos": a.pos}
                for a in self.ambiguities
            ],
        }


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < len(text) and text[i + 1].isdigit()):
            j = i
            while j < len(text) and (text[j].isdigit() or text[j] == "."):
                j += 1
            tokens.append(Token("NUM", text[i:j], i))
            i = j
            continue
        if ch == "\\":
            j = i + 1
            while j < len(text) and text[j].isalpha():
                j += 1
            name = text[i:j]
            tokens.append(Token("FUNC", name, i))
            i = j
            continue
        if ch.isalpha():
            tokens.append(Token("VAR", ch, i))
            i += 1
            continue
        if ch in "+-*/=":
            tokens.append(Token("OP", ch, i))
        elif ch == "^":
            tokens.append(Token("CARET", ch, i))
        elif ch == "_":
            tokens.append(Token("UNDER", ch, i))
        elif ch in "([":
            tokens.append(Token("LPAREN", ch, i))
        elif ch in ")]":
            tokens.append(Token("RPAREN", ch, i))
        elif ch == "{":
            tokens.append(Token("LBRACE", ch, i))
        elif ch == "}":
            tokens.append(Token("RBRACE", ch, i))
        i += 1
    return tokens


class _Parser:
    def __init__(self, tokens: list[Token], formula_ref: str):
        self.tokens = tokens
        self.i = 0
        self.counter = 0
        self.formula_ref = formula_ref
        self.ambiguities: list[Ambiguity] = []
        self.variables: list[str] = []
        self.depth = 0

    def new_node(self, kind: str, value: str = "", children: list[Node] | None = None, pos: int = 0) -> Node:
        self.counter += 1
        return Node(kind, value, children or [], f"{self.formula_ref}.n{self.counter}", self.depth, pos)

    def peek(self) -> Token | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def next(self) -> Token | None:
        tok = self.peek()
        if tok:
            self.i += 1
        return tok

    def parse_equation(self) -> Node:
        sides: list[Node] = [self.parse_expr()]
        while self.peek() and self.peek().kind == "OP" and self.peek().text == "=":
            eq = self.next()
            sides.append(self.parse_expr())
        if len(sides) == 1:
            return sides[0]
        node = self.new_node("equation", "=", sides, pos=sides[0].pos)
        return node

    def parse_expr(self) -> Node:
        node = self.parse_term()
        while self.peek() and self.peek().kind == "OP" and self.peek().text in "+-":
            op = self.next()
            rhs = self.parse_term()
            if op.text == "-":
                rhs = self.new_node("neg", "-", [rhs], pos=op.pos)
            node = self.new_node("add", "+", [node, rhs], pos=op.pos)
        return node

    def _starts_atom(self, tok: Token | None) -> bool:
        return tok is not None and tok.kind in ("NUM", "VAR", "LPAREN", "FUNC")

    def parse_term(self) -> Node:
        node = self.parse_factor()
        while True:
            tok = self.peek()
            if tok and tok.kind == "OP" and tok.text in "*/":
                self.next()
                rhs = self.parse_factor()
                kind = "mul" if tok.text == "*" else "div"
                node = self.new_node(kind, tok.text, [node, rhs], pos=tok.pos)
            elif self._starts_atom(tok):
                # 隐式乘法，如 2x 或 (x+1)(x-1)
                rhs = self.parse_factor()
                node = self.new_node("mul", "*", [node, rhs], pos=rhs.pos)
            else:
                break
        return node

    def parse_factor(self) -> Node:
        tok = self.peek()
        if tok and tok.kind == "OP" and tok.text == "-":
            self.next()
            inner = self.parse_factor()
            return self.new_node("neg", "-", [inner], pos=tok.pos)
        node = self.parse_atom()
        while self.peek() and self.peek().kind in ("CARET", "UNDER"):
            mark = self.next()
            exponent = self.parse_atom()
            if mark.kind == "UNDER":
                # 下标：若变量后紧跟数字也可能被读作指数，记录歧义
                self.ambiguities.append(Ambiguity(
                    "EXP_OR_SUBSCRIPT",
                    f"符号 {mark.text} 后的项既可按下标也可按指数解释",
                    exponent.node_id,
                    mark.pos,
                ))
                node = self.new_node("subscript", "_", [node, exponent], pos=mark.pos)
            else:
                node = self.new_node("pow", "^", [node, exponent], pos=mark.pos)
        return node

    def parse_atom(self) -> Node:
        tok = self.next()
        if tok is None:
            return self.new_node("num", "0")
        if tok.kind == "NUM":
            return self.new_node("num", tok.text, pos=tok.pos)
        if tok.kind == "VAR":
            if tok.text not in self.variables:
                self.variables.append(tok.text)
            # 变量后紧跟数字且规则同时允许上标/下标解释时记录歧义
            nxt = self.peek()
            if nxt and nxt.kind == "NUM" and nxt.pos == tok.pos + 1:
                self.ambiguities.append(Ambiguity(
                    "EXP_OR_SUBSCRIPT",
                    f"符号项 {tok.text}{nxt.text} 缺少运算符，既可按指数也可按下标解释",
                    "",
                    nxt.pos,
                ))
            return self.new_node("var", tok.text, pos=tok.pos)
        if tok.kind == "LPAREN":
            self.depth += 1
            inner = self.parse_expr()
            closing = self.peek()
            if closing and closing.kind == "RPAREN":
                self.next()
            else:
                self.ambiguities.append(Ambiguity(
                    "UNMATCHED_BRACKET",
                    f"同层括号 {tok.text} 缺少配对右括号",
                    inner.node_id,
                    tok.pos,
                ))
            self.depth -= 1
            return self.new_node("group", "()", [inner], pos=tok.pos)
        if tok.kind == "RPAREN":
            self.ambiguities.append(Ambiguity(
                "UNMATCHED_BRACKET",
                f"右括号 {tok.text} 缺少配对左括号",
                "",
                tok.pos,
            ))
            return self.new_node("num", "0", pos=tok.pos)
        if tok.kind == "FUNC":
            if tok.text == "\\frac":
                num = self._parse_group_or_atom()
                den = self._parse_group_or_atom()
                return self.new_node("div", "\\frac", [num, den], pos=tok.pos)
            if tok.text == "\\sqrt":
                arg = self._parse_group_or_atom()
                return self.new_node("sqrt", "\\sqrt", [arg], pos=tok.pos)
            arg = self._parse_group_or_atom()
            return self.new_node("func", tok.text, [arg], pos=tok.pos)
        if tok.kind == "LBRACE":
            inner = self.parse_expr()
            if self.peek() and self.peek().kind == "RBRACE":
                self.next()
            return inner
        return self.new_node("num", "0", pos=tok.pos)

    def _parse_group_or_atom(self) -> Node:
        tok = self.peek()
        if tok and tok.kind == "LBRACE":
            self.next()
            inner = self.parse_expr()
            if self.peek() and self.peek().kind == "RBRACE":
                self.next()
            else:
                self.ambiguities.append(Ambiguity(
                    "UNMATCHED_BRACKET", "花括号缺少配对", inner.node_id, tok.pos))
            return inner
        return self.parse_atom()


def parse_formula(text: str, formula_ref: str) -> FormulaTree:
    tokens = tokenize(text)
    parser = _Parser(tokens, formula_ref)
    root = parser.parse_equation() if tokens else None
    return FormulaTree(formula_ref, text, tokens, root, parser.variables, parser.ambiguities)


# ---------- 多项式表示（供运算合法性数值核对） ----------

class NonPolynomial(Exception):
    pass


Poly = dict  # dict[tuple[int, ...], Fraction]


def _poly_num(value: Fraction, nvars: int) -> Poly:
    return {tuple([0] * nvars): value} if value != 0 else {}


def _poly_var(idx: int, nvars: int) -> Poly:
    key = [0] * nvars
    key[idx] = 1
    return {tuple(key): Fraction(1)}


def poly_add(a: Poly, b: Poly) -> Poly:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, Fraction(0)) + v
        if out[k] == 0:
            del out[k]
    return out


def poly_neg(a: Poly) -> Poly:
    return {k: -v for k, v in a.items()}


def poly_mul(a: Poly, b: Poly) -> Poly:
    out: Poly = {}
    for ka, va in a.items():
        for kb, vb in b.items():
            key = tuple(x + y for x, y in zip(ka, kb))
            out[key] = out.get(key, Fraction(0)) + va * vb
    return {k: v for k, v in out.items() if v != 0}


def poly_scale(a: Poly, factor: Fraction) -> Poly:
    return {k: v * factor for k, v in a.items() if v * factor != 0}


def node_to_poly(node: Node, var_index: dict[str, int]) -> Poly:
    nvars = len(var_index)
    if node.kind == "num":
        return _poly_num(Fraction(node.value), nvars)
    if node.kind == "var":
        if node.value not in var_index:
            raise NonPolynomial(f"未声明变量 {node.value}")
        return _poly_var(var_index[node.value], nvars)
    if node.kind == "group":
        return node_to_poly(node.children[0], var_index)
    if node.kind == "add":
        return poly_add(node_to_poly(node.children[0], var_index), node_to_poly(node.children[1], var_index))
    if node.kind == "neg":
        return poly_neg(node_to_poly(node.children[0], var_index))
    if node.kind == "mul":
        return poly_mul(node_to_poly(node.children[0], var_index), node_to_poly(node.children[1], var_index))
    if node.kind == "div":
        num = node_to_poly(node.children[0], var_index)
        den = node_to_poly(node.children[1], var_index)
        if len(den) == 1 and next(iter(den)) == tuple([0] * nvars):
            return poly_scale(num, Fraction(1, 1) / next(iter(den.values())))
        raise NonPolynomial("分母含变量")
    if node.kind == "pow":
        base = node_to_poly(node.children[0], var_index)
        exp_node = node.children[1]
        if exp_node.kind != "num":
            raise NonPolynomial("指数非常数")
        exp = int(Fraction(exp_node.value))
        if exp < 0 or exp > 8:
            raise NonPolynomial("指数超出可核对范围")
        result = _poly_num(Fraction(1), nvars)
        for _ in range(exp):
            result = poly_mul(result, base)
        return result
    if node.kind == "sqrt":
        arg = node_to_poly(node.children[0], var_index)
        if len(arg) == 1 and next(iter(arg)) == tuple([0] * nvars):
            value = next(iter(arg.values()))
            if value < 0:
                raise NonPolynomial("根式内为负")
            root = value ** Fraction(1, 2) if value.denominator == 1 else None
            if root is not None and root * root == value:
                return _poly_num(root, nvars)
        raise NonPolynomial("根式无法精确化简")
    raise NonPolynomial(f"不支持的节点 {node.kind}")


def equation_to_poly(root: Node, var_index: dict[str, int]) -> Poly:
    # 等式归一为 lhs - rhs 的多项式；非等式按表达式处理
    if root.kind == "equation" and len(root.children) == 2:
        lhs = node_to_poly(root.children[0], var_index)
        rhs = node_to_poly(root.children[1], var_index)
        return poly_add(lhs, poly_neg(rhs))
    return node_to_poly(root, var_index)
