"""Expression AST, stable serialization, normalization helpers and folding."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Expr:
    kind: str
    value: Any = None
    args: List["Expr"] = field(default_factory=list)
    qualifier: Optional[str] = None
    binding: Optional[str] = None
    options: Dict[str, Any] = field(default_factory=dict)

    def copy(self):
        return Expr(
            kind=self.kind,
            value=self.value,
            args=[a.copy() for a in self.args],
            qualifier=self.qualifier,
            binding=self.binding,
            options=dict(self.options),
        )


def lit(value):
    return Expr("lit", value=value)


def col(column, *, qualifier=None, binding=None, key=None):
    options = {}
    if key is not None:
        options["key"] = key
    return Expr("col", value=column, qualifier=qualifier, binding=binding, options=options)


def star(qualifier=None):
    return Expr("star", value="*", qualifier=qualifier)


def unary(op, arg):
    return Expr("unary", value=op.lower(), args=[arg])


def binary(op, left, right):
    return Expr("binary", value=op.lower(), args=[left, right])


def func(name, args, *, distinct=False):
    return Expr("func", value=name.lower(), args=args, options={"distinct": bool(distinct)})


def col_key(expr):
    if expr.kind != "col":
        raise ValueError("not a column expression")
    key = expr.options.get("key")
    if key:
        return key
    if expr.binding:
        return "%s.%s" % (expr.binding, expr.value)
    return str(expr.value)


def expr_to_dict(expr: Optional[Expr]):
    if expr is None:
        return None
    result = {"kind": expr.kind}
    if expr.value is not None:
        if isinstance(expr.value, float) and not math.isfinite(expr.value):
            result["value"] = repr(expr.value)
        else:
            result["value"] = expr.value
    if expr.args:
        result["args"] = [expr_to_dict(a) for a in expr.args]
    if expr.binding is not None:
        result["binding"] = expr.binding
        result["column"] = expr.value if expr.kind == "col" else None
    elif expr.qualifier is not None and expr.kind == "col":
        result["qualifier"] = expr.qualifier
        result["column"] = expr.value
    if expr.options:
        result["options"] = expr.options
    return result


def canonical_expr(expr: Optional[Expr]):
    """Return a stable, alias-independent representation used by signatures."""
    if expr is None:
        return None
    kind = expr.kind
    if kind == "lit":
        value = expr.value
        if isinstance(value, bool):
            typed = ["bool", value]
        elif value is None:
            typed = ["null", None]
        elif isinstance(value, int):
            typed = ["int", value]
        elif isinstance(value, float):
            typed = ["float", format(value, ".17g")]
        else:
            typed = ["str", str(value)]
        return ["lit", typed]
    if kind == "col":
        return ["col", expr.binding or expr.qualifier or "", str(expr.value)]
    if kind == "star":
        return ["star", expr.qualifier or "*"]
    if kind in ("unary", "binary"):
        return [kind, expr.value] + [canonical_expr(a) for a in expr.args]
    if kind == "func":
        options = expr.options or {}
        return ["func", expr.value, bool(options.get("distinct")), [canonical_expr(a) for a in expr.args]]
    if kind == "case":
        return ["case", [canonical_expr(a) for a in expr.args], expr.options]
    if kind in ("in_list", "in_subquery"):
        return [kind, bool(expr.options.get("negated")), canonical_expr(expr.args[0])] + [
            canonical_expr(a) for a in expr.args[1:]
        ]
    if kind == "between":
        return [
            "between",
            bool(expr.options.get("negated")),
            canonical_expr(expr.args[0]),
            canonical_expr(expr.args[1]),
            canonical_expr(expr.args[2]),
        ]
    if kind in ("isnull", "exists", "subquery_ref", "cast"):
        return [kind] + [canonical_expr(a) for a in expr.args] + [expr.value, expr.options]
    return [kind, expr.value, [canonical_expr(a) for a in expr.args], expr.options]


def expr_signature(expr: Optional[Expr]):
    return json.dumps(canonical_expr(expr), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _quote(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def render_expr(expr: Optional[Expr]):
    if expr is None:
        return "TRUE"
    kind = expr.kind
    if kind == "lit":
        return _quote(expr.value)
    if kind == "col":
        prefix = expr.binding or expr.qualifier
        return ("%s.%s" % (prefix, expr.value)) if prefix else str(expr.value)
    if kind == "star":
        return (expr.qualifier + ".*") if expr.qualifier else "*"
    if kind == "unary":
        return "%s %s" % (expr.value.upper(), render_expr(expr.args[0]))
    if kind == "binary":
        return "(%s %s %s)" % (
            render_expr(expr.args[0]),
            expr.value.upper(),
            render_expr(expr.args[1]),
        )
    if kind == "func":
        distinct = "DISTINCT " if (expr.options or {}).get("distinct") else ""
        return "%s(%s%s)" % (expr.value.upper(), distinct, ", ".join(render_expr(a) for a in expr.args))
    if kind == "case":
        args = expr.args
        idx = 0
        out = ["CASE"]
        if (expr.options or {}).get("has_base"):
            out.append(render_expr(args[idx]))
            idx += 1
        while idx + 1 < len(args):
            out.append("WHEN %s THEN %s" % (render_expr(args[idx]), render_expr(args[idx + 1])))
            idx += 2
        if idx < len(args):
            out.append("ELSE %s" % render_expr(args[idx]))
        out.append("END")
        return " ".join(out)
    if kind == "in_list":
        neg = "NOT " if (expr.options or {}).get("negated") else ""
        return "%s %sIN (%s)" % (
            render_expr(expr.args[0]),
            neg,
            ", ".join(render_expr(a) for a in expr.args[1:]),
        )
    if kind == "in_subquery":
        neg = "NOT " if (expr.options or {}).get("negated") else ""
        return "%s %sIN (SUBQUERY:%s)" % (
            render_expr(expr.args[0]),
            neg,
            expr.options.get("subquery_id", "?"),
        )
    if kind == "between":
        neg = "NOT " if (expr.options or {}).get("negated") else ""
        return "%s %sBETWEEN %s AND %s" % (
            render_expr(expr.args[0]),
            neg,
            render_expr(expr.args[1]),
            render_expr(expr.args[2]),
        )
    if kind == "isnull":
        neg = "NOT " if (expr.options or {}).get("negated") else ""
        return "%s IS %sNULL" % (render_expr(expr.args[0]), neg)
    if kind == "exists":
        neg = "NOT " if (expr.options or {}).get("negated") else ""
        return "%sEXISTS(SUBQUERY:%s)" % (neg, expr.value)
    if kind == "cast":
        return "CAST(%s AS %s)" % (render_expr(expr.args[0]), expr.value)
    if kind == "subquery_ref":
        return "SUBQUERY:%s" % expr.value
    return "%s(%s)" % (kind.upper(), ", ".join(render_expr(a) for a in expr.args))


def sql_truth(value):
    if value is None:
        return None
    return bool(value)


def sql_and(values):
    saw_null = False
    for value in values:
        truth = sql_truth(value)
        if truth is False:
            return False
        if truth is None:
            saw_null = True
    return None if saw_null else True


def sql_or(values):
    saw_null = False
    for value in values:
        truth = sql_truth(value)
        if truth is True:
            return True
        if truth is None:
            saw_null = True
    return None if saw_null else False


def sql_not(value):
    truth = sql_truth(value)
    return None if truth is None else (not truth)


def sql_compare(op, left, right):
    if left is None or right is None:
        return None
    try:
        if op in ("=", "=="):
            return left == right
        if op in ("!=", "<>"):
            return left != right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
    except TypeError:
        return None
    return None


def sql_divide(left, right):
    if right == 0:
        return None
    if (
        isinstance(left, int)
        and not isinstance(left, bool)
        and isinstance(right, int)
        and not isinstance(right, bool)
    ):
        return int(left / right)
    return left / right


def sql_modulo(left, right):
    if right == 0:
        return None
    if (
        isinstance(left, int)
        and not isinstance(left, bool)
        and isinstance(right, int)
        and not isinstance(right, bool)
    ):
        quotient = int(left / right)
        return left - quotient * right
    return math.fmod(left, right)


def _fold_binary(op, left, right):
    try:
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            return sql_divide(left, right)
        if op == "%":
            return sql_modulo(left, right)
        if op == "||":
            if left is None or right is None:
                return None
            return str(left) + str(right)
        if op in ("=", "==", "!=", "<>", "<", "<=", ">", ">="):
            return sql_compare(op, left, right)
        if op == "and":
            return sql_and([left, right])
        if op == "or":
            return sql_or([left, right])
    except (TypeError, ValueError, OverflowError):
        return None
    return None


def fold_expr(expr: Expr):
    """Fold deterministic constant-only expression nodes."""
    original = expr_signature(expr)
    expr.args = [fold_expr(a) for a in expr.args]
    changed = False
    if expr.kind == "unary" and expr.args and expr.args[0].kind == "lit":
        value = expr.args[0].value
        if expr.value == "not":
            expr = lit(sql_not(value))
            changed = True
        elif expr.value == "-" and value is not None:
            try:
                expr = lit(-value)
                changed = True
            except TypeError:
                pass
        elif expr.value == "+" and value is not None:
            expr = lit(value)
            changed = True
    elif expr.kind == "binary" and len(expr.args) == 2 and all(a.kind == "lit" for a in expr.args):
        expr = lit(_fold_binary(expr.value, expr.args[0].value, expr.args[1].value))
        changed = True
    elif expr.kind == "func" and (expr.value or "").lower() in ("coalesce", "ifnull") and expr.args:
        if expr.value.lower() == "ifnull" and len(expr.args) == 2:
            first = expr.args[0]
            if first.kind == "lit":
                expr = first if first.value is not None else expr.args[1]
                changed = True
        elif expr.value.lower() == "coalesce":
            for arg in expr.args:
                if arg.kind != "lit":
                    break
                if arg.value is not None:
                    expr = arg
                    changed = True
                    break
    if not changed and expr_signature(expr) != original:
        return expr
    return expr


def expr_columns(expr: Optional[Expr]):
    """Return referenced column keys in stable order, without duplicates."""
    seen = set()
    result = []

    def visit(node):
        if node is None:
            return
        if node.kind == "col":
            key = col_key(node)
            if key not in seen:
                seen.add(key)
                result.append(key)
            return
        for arg in node.args:
            visit(arg)

    visit(expr)
    return result


def expr_has_kind(expr: Optional[Expr], kinds):
    if expr is None:
        return False
    if expr.kind in kinds:
        return True
    return any(expr_has_kind(a, kinds) for a in expr.args)


def flatten_and(expr: Optional[Expr]):
    if expr is None:
        return []
    if expr.kind == "binary" and expr.value == "and":
        return flatten_and(expr.args[0]) + flatten_and(expr.args[1])
    return [expr]


def make_and(exprs):
    exprs = [e for e in exprs if e is not None]
    if not exprs:
        return None
    result = exprs[0]
    for expr in exprs[1:]:
        result = binary("and", result, expr)
    return result


def substitute(expr: Expr, replacements: Dict[str, Expr]):
    """Replace complete expression subtrees by canonical signature."""
    signature = expr_signature(expr)
    if signature in replacements:
        return replacements[signature].copy()
    expr.args = [substitute(a, replacements) for a in expr.args]
    return expr


def expr_matches(expr: Expr, other: Expr):
    return expr_signature(expr) == expr_signature(other)

