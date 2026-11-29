"""A deliberately bounded SQL SELECT parser and logical-plan builder.

SQLite remains the syntax and identifier oracle.  This module parses the
SELECT/join/filter/aggregate/subquery subset into the internal plan IR so the
rewrite rules can inspect and transform it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from .data import TABLES, table_columns
from .errors import (
    AmbiguousColumnError,
    ParseError,
    UnknownColumnError,
    UnknownTableError,
    UnsupportedSqlError,
)
from .expr import (
    Expr,
    binary,
    col_key,
    expr_signature,
    func,
    lit,
    star,
    unary,
)
from .plan import PlanNode, plan_columns

AGGREGATE_FUNCTIONS = {"count", "sum", "avg", "min", "max"}


@dataclass
class Token:
    kind: str
    value: Any
    pos: int


class Tokenizer:
    _ident_start = re.compile(r"[A-Za-z_]")
    _ident_body = re.compile(r"[A-Za-z0-9_$]")

    def __init__(self, sql):
        self.sql = sql
        self.pos = 0

    def tokenize(self):
        tokens = []
        length = len(self.sql)
        while self.pos < length:
            ch = self.sql[self.pos]
            if ch.isspace():
                self.pos += 1
                continue
            if self.sql.startswith("--", self.pos):
                end = self.sql.find("\n", self.pos + 2)
                self.pos = length if end < 0 else end + 1
                continue
            if self.sql.startswith("/*", self.pos):
                end = self.sql.find("*/", self.pos + 2)
                if end < 0:
                    raise ParseError("unterminated block comment", detail={"position": self.pos})
                self.pos = end + 2
                continue
            start = self.pos
            if ch == "'":
                tokens.append(Token("STRING", self._read_string(), start))
                continue
            if ch in ('"', "`", "["):
                tokens.append(Token("IDENT", self._read_quoted_ident(), start))
                continue
            if ch.isdigit() or (ch == "." and self.pos + 1 < length and self.sql[self.pos + 1].isdigit()):
                tokens.append(Token("NUMBER", self._read_number(), start))
                continue
            if self._ident_start.match(ch):
                self.pos += 1
                while self.pos < length and self._ident_body.match(self.sql[self.pos]):
                    self.pos += 1
                tokens.append(Token("IDENT", self.sql[start:self.pos], start))
                continue
            matched = False
            for op in ("<=", ">=", "<>", "!=", "==", "||"):
                if self.sql.startswith(op, self.pos):
                    tokens.append(Token("OP", op, start))
                    self.pos += len(op)
                    matched = True
                    break
            if matched:
                continue
            if ch in "+-*/%=<>":
                tokens.append(Token("OP", ch, start))
                self.pos += 1
                continue
            if ch in "(),.;":
                tokens.append(Token("PUNCT", ch, start))
                self.pos += 1
                continue
            raise ParseError("unexpected character %r" % ch, detail={"position": self.pos})
        tokens.append(Token("EOF", "<EOF>", len(self.sql)))
        return tokens

    def _read_string(self):
        start = self.pos
        self.pos += 1
        chars = []
        while self.pos < len(self.sql):
            ch = self.sql[self.pos]
            if ch == "'":
                if self.pos + 1 < len(self.sql) and self.sql[self.pos + 1] == "'":
                    chars.append("'")
                    self.pos += 2
                    continue
                self.pos += 1
                return "".join(chars)
            chars.append(ch)
            self.pos += 1
        raise ParseError("unterminated string literal", detail={"position": start})

    def _read_quoted_ident(self):
        opener = self.sql[self.pos]
        closer = "]" if opener == "[" else opener
        start = self.pos
        self.pos += 1
        chars = []
        while self.pos < len(self.sql):
            ch = self.sql[self.pos]
            if ch == closer:
                if closer != "]" and self.pos + 1 < len(self.sql) and self.sql[self.pos + 1] == closer:
                    chars.append(closer)
                    self.pos += 2
                    continue
                self.pos += 1
                return "".join(chars)
            chars.append(ch)
            self.pos += 1
        raise ParseError("unterminated quoted identifier", detail={"position": start})

    def _read_number(self):
        start = self.pos
        saw_dot = False
        while self.pos < len(self.sql):
            ch = self.sql[self.pos]
            if ch == "." and not saw_dot:
                saw_dot = True
                self.pos += 1
                continue
            if ch.isdigit():
                self.pos += 1
                continue
            if ch in "eE" and self.pos + 1 < len(self.sql):
                self.pos += 1
                if self.sql[self.pos] in "+-":
                    self.pos += 1
                continue
            break
        text = self.sql[start:self.pos]
        try:
            return float(text) if (saw_dot or "e" in text.lower()) else int(text)
        except ValueError as exc:
            raise ParseError("invalid number: %s" % text, detail={"position": start}) from exc


@dataclass
class SelectItemSpec:
    expr: Expr
    alias: Optional[str] = None


@dataclass
class SelectSpec:
    distinct: bool = False
    items: List[SelectItemSpec] = field(default_factory=list)
    from_spec: Any = None
    where: Optional[Expr] = None
    group_by: List[Expr] = field(default_factory=list)
    having: Optional[Expr] = None
    order_by: List[dict] = field(default_factory=list)
    limit: Optional[int] = None
    offset: int = 0


@dataclass
class TableFrom:
    table: str
    alias: Optional[str] = None


@dataclass
class DerivedFrom:
    select: SelectSpec
    alias: str


@dataclass
class JoinFrom:
    left: Any
    right: Any
    join_type: str
    on: Optional[Expr] = None
    using: Optional[List[str]] = None


CLAUSE_WORDS = {
    "FROM",
    "WHERE",
    "GROUP",
    "ORDER",
    "HAVING",
    "LIMIT",
    "OFFSET",
    "JOIN",
    "INNER",
    "LEFT",
    "RIGHT",
    "FULL",
    "CROSS",
    "OUTER",
    "ON",
    "USING",
    "UNION",
    "INTERSECT",
    "EXCEPT",
    "AS",
    "ASC",
    "DESC",
    "NULLS",
}


class SQLParser:
    def __init__(self, sql):
        self.sql = sql.strip()
        self.tokens = Tokenizer(self.sql).tokenize()
        self.index = 0

    def parse(self):
        if self._is_kw("WITH"):
            raise UnsupportedSqlError("CTEs are outside the supported rewrite subset")
        select = self._parse_select()
        if self._match_punct(";"):
            pass
        if self.peek().kind != "EOF":
            raise UnsupportedSqlError(
                "only a single SELECT statement is supported",
                detail={"token": self.peek().value, "position": self.peek().pos},
            )
        return select

    def peek(self, offset=0):
        index = min(self.index + offset, len(self.tokens) - 1)
        return self.tokens[index]

    def consume(self):
        token = self.peek()
        self.index += 1
        return token

    def _is_kw(self, word, offset=0):
        token = self.peek(offset)
        return token.kind == "IDENT" and str(token.value).upper() == word

    def _match_kw(self, word):
        if self._is_kw(word):
            self.index += 1
            return True
        return False

    def _expect_kw(self, word):
        if not self._match_kw(word):
            token = self.peek()
            raise ParseError("expected %s near %r" % (word, token.value), detail={"position": token.pos})

    def _match_punct(self, value):
        token = self.peek()
        if token.kind == "PUNCT" and token.value == value:
            self.index += 1
            return True
        return False

    def _expect_punct(self, value):
        if not self._match_punct(value):
            token = self.peek()
            raise ParseError("expected %r near %r" % (value, token.value), detail={"position": token.pos})

    def _expect_ident(self):
        token = self.peek()
        if token.kind != "IDENT":
            raise ParseError("expected identifier near %r" % token.value, detail={"position": token.pos})
        self.index += 1
        return str(token.value)

    def _parse_select(self):
        self._expect_kw("SELECT")
        distinct = self._match_kw("DISTINCT")
        if not distinct:
            self._match_kw("ALL")
        items = []
        while True:
            expr = self._parse_expr()
            alias = None
            if self._match_kw("AS"):
                alias = self._expect_ident()
            elif self.peek().kind == "IDENT" and str(self.peek().value).upper() not in CLAUSE_WORDS:
                alias = self._expect_ident()
            items.append(SelectItemSpec(expr=expr, alias=alias))
            if not self._match_punct(","):
                break

        from_spec = None
        if self._match_kw("FROM"):
            from_spec = self._parse_from()

        where = None
        if self._match_kw("WHERE"):
            where = self._parse_expr()

        group_by = []
        if self._match_kw("GROUP"):
            self._expect_kw("BY")
            group_by = self._parse_expr_list()

        having = None
        if self._match_kw("HAVING"):
            having = self._parse_expr()

        order_by = []
        if self._match_kw("ORDER"):
            self._expect_kw("BY")
            while True:
                expr = self._parse_expr()
                direction = "asc"
                if self._match_kw("ASC"):
                    direction = "asc"
                elif self._match_kw("DESC"):
                    direction = "desc"
                nulls = "first" if direction == "asc" else "last"
                if self._match_kw("NULLS"):
                    if self._match_kw("FIRST"):
                        nulls = "first"
                    elif self._match_kw("LAST"):
                        nulls = "last"
                    else:
                        token = self.peek()
                        raise ParseError("expected FIRST or LAST", detail={"position": token.pos})
                order_by.append({"expr": expr, "direction": direction, "nulls": nulls})
                if not self._match_punct(","):
                    break

        limit = None
        offset = 0
        if self._match_kw("LIMIT"):
            token = self.consume()
            if token.kind != "NUMBER" or not isinstance(token.value, int):
                raise UnsupportedSqlError("only integer LIMIT values are supported")
            if self._match_punct(","):
                offset = token.value
                token = self.consume()
                if token.kind != "NUMBER" or not isinstance(token.value, int):
                    raise UnsupportedSqlError("only integer LIMIT values are supported")
                limit = token.value
            else:
                limit = token.value
            if limit is not None and self._match_kw("OFFSET"):
                token = self.consume()
                if token.kind != "NUMBER" or not isinstance(token.value, int):
                    raise UnsupportedSqlError("only integer OFFSET values are supported")
                offset = token.value

        return SelectSpec(
            distinct=distinct,
            items=items,
            from_spec=from_spec,
            where=where,
            group_by=group_by,
            having=having,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def _parse_expr_list(self):
        result = [self._parse_expr()]
        while self._match_punct(","):
            result.append(self._parse_expr())
        return result

    def _parse_from(self):
        left = self._parse_from_factor()
        while True:
            if self._match_punct(","):
                right = self._parse_from_factor()
                left = JoinFrom(left=left, right=right, join_type="cross")
                continue
            join_type = None
            if self._match_kw("JOIN"):
                join_type = "inner"
            elif self._match_kw("INNER"):
                self._expect_kw("JOIN")
                join_type = "inner"
            elif self._match_kw("LEFT"):
                self._match_kw("OUTER")
                self._expect_kw("JOIN")
                join_type = "left"
            elif self._match_kw("RIGHT"):
                self._match_kw("OUTER")
                self._expect_kw("JOIN")
                join_type = "right"
            elif self._match_kw("FULL"):
                self._match_kw("OUTER")
                self._expect_kw("JOIN")
                join_type = "full"
            elif self._match_kw("CROSS"):
                self._expect_kw("JOIN")
                join_type = "cross"
            if join_type is None:
                break
            right = self._parse_from_factor()
            on = None
            using = None
            if self._match_kw("ON"):
                on = self._parse_expr()
            elif self._match_kw("USING"):
                self._expect_punct("(")
                using = [self._expect_ident()]
                while self._match_punct(","):
                    using.append(self._expect_ident())
                self._expect_punct(")")
            left = JoinFrom(left=left, right=right, join_type=join_type, on=on, using=using)
        return left

    def _parse_from_factor(self):
        if self._match_punct("("):
            if self._is_kw("SELECT"):
                select = self._parse_select()
                self._expect_punct(")")
                alias = None
                if self._match_kw("AS"):
                    alias = self._expect_ident()
                elif self.peek().kind == "IDENT" and str(self.peek().value).upper() not in CLAUSE_WORDS:
                    alias = self._expect_ident()
                if not alias:
                    raise UnsupportedSqlError("derived tables must have an alias")
                return DerivedFrom(select=select, alias=alias)
            inner = self._parse_from()
            self._expect_punct(")")
            return inner
        table = self._expect_ident()
        alias = None
        if self._match_kw("AS"):
            alias = self._expect_ident()
        elif self.peek().kind == "IDENT" and str(self.peek().value).upper() not in CLAUSE_WORDS:
            alias = self._expect_ident()
        return TableFrom(table=table, alias=alias)

    def _parse_expr(self):
        return self._parse_or()

    def _parse_or(self):
        left = self._parse_and()
        while self._match_kw("OR"):
            left = binary("or", left, self._parse_and())
        return left

    def _parse_and(self):
        left = self._parse_not()
        while self._match_kw("AND"):
            left = binary("and", left, self._parse_not())
        return left

    def _parse_not(self):
        if self._match_kw("NOT"):
            return unary("not", self._parse_not())
        return self._parse_comparison()

    def _parse_comparison(self):
        left = self._parse_additive()
        token = self.peek()
        if token.kind == "OP" and token.value in ("=", "==", "!=", "<>", "<", "<=", ">", ">="):
            self.consume()
            return binary(token.value, left, self._parse_additive())
        if self._match_kw("IS"):
            negated = self._match_kw("NOT")
            if self._match_kw("NULL"):
                expr = Expr("isnull", args=[left], options={"negated": negated})
            elif self._match_kw("TRUE"):
                expr = binary("!=" if negated else "=", left, lit(True))
            elif self._match_kw("FALSE"):
                expr = binary("!=" if negated else "=", left, lit(False))
            else:
                token = self.peek()
                raise UnsupportedSqlError("unsupported IS predicate near %r" % token.value)
            return expr
        negated = False
        if self._is_kw("NOT") and self.peek(1).kind == "IDENT" and str(self.peek(1).value).upper() in (
            "IN",
            "LIKE",
            "BETWEEN",
        ):
            self.consume()
            negated = True
        if self._match_kw("IN"):
            self._expect_punct("(")
            if self._is_kw("SELECT"):
                select = self._parse_select()
                self._expect_punct(")")
                return Expr(
                    "raw_subquery",
                    value="in",
                    args=[left],
                    options={"negated": negated, "select": select},
                )
            values = []
            if not self._match_punct(")"):
                values.append(self._parse_expr())
                while self._match_punct(","):
                    values.append(self._parse_expr())
                self._expect_punct(")")
            return Expr("in_list", args=[left] + values, options={"negated": negated})
        if self._match_kw("LIKE"):
            like_expr = binary("like", left, self._parse_additive())
            return unary("not", like_expr) if negated else like_expr
        if self._match_kw("BETWEEN"):
            low = self._parse_additive()
            self._expect_kw("AND")
            high = self._parse_additive()
            return Expr("between", args=[left, low, high], options={"negated": negated})
        return left

    def _parse_additive(self):
        left = self._parse_multiplicative()
        while self.peek().kind == "OP" and self.peek().value in ("+", "-", "||"):
            op = self.consume().value
            left = binary(op, left, self._parse_multiplicative())
        return left

    def _parse_multiplicative(self):
        left = self._parse_unary()
        while self.peek().kind == "OP" and self.peek().value in ("*", "/", "%"):
            op = self.consume().value
            left = binary(op, left, self._parse_unary())
        return left

    def _parse_unary(self):
        if self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.consume().value
            return unary(op, self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self):
        token = self.peek()
        if token.kind == "OP" and token.value == "*":
            self.consume()
            return star()
        if token.kind == "NUMBER":
            self.consume()
            return lit(token.value)
        if token.kind == "STRING":
            self.consume()
            return lit(token.value)
        if self._match_punct("("):
            if self._is_kw("SELECT"):
                select = self._parse_select()
                self._expect_punct(")")
                return Expr("raw_subquery", value="scalar", options={"select": select})
            expr = self._parse_expr()
            self._expect_punct(")")
            return expr
        if self._match_kw("NULL"):
            return lit(None)
        if self._match_kw("TRUE"):
            return lit(True)
        if self._match_kw("FALSE"):
            return lit(False)
        if self._match_kw("EXISTS"):
            self._expect_punct("(")
            if not self._is_kw("SELECT"):
                raise ParseError("EXISTS requires a SELECT subquery")
            select = self._parse_select()
            self._expect_punct(")")
            return Expr("raw_subquery", value="exists", options={"select": select})
        if self._match_kw("CASE"):
            return self._parse_case()
        if self._match_kw("CAST"):
            self._expect_punct("(")
            inner = self._parse_expr()
            self._expect_kw("AS")
            type_name = self._expect_ident()
            self._expect_punct(")")
            return Expr("cast", value=type_name.lower(), args=[inner])
        if token.kind == "IDENT":
            name = self._expect_ident()
            if self._match_punct("("):
                if str(name).lower() == "cast":
                    inner = self._parse_expr()
                    self._expect_kw("AS")
                    type_name = self._expect_ident()
                    self._expect_punct(")")
                    return Expr("cast", value=type_name.lower(), args=[inner])
                distinct = self._match_kw("DISTINCT")
                if not distinct:
                    self._match_kw("ALL")
                args = []
                if not self._match_punct(")"):
                    if self.peek().kind == "OP" and self.peek().value == "*":
                        self.consume()
                        args.append(star())
                    else:
                        args.append(self._parse_expr())
                        while self._match_punct(","):
                            args.append(self._parse_expr())
                    self._expect_punct(")")
                return func(name, args, distinct=distinct)
            parts = [name]
            while self._match_punct("."):
                if self.peek().kind == "OP" and self.peek().value == "*":
                    self.consume()
                    return star(qualifier=".".join(parts))
                parts.append(self._expect_ident())
            return Expr(
                "col",
                value=parts[-1],
                qualifier=".".join(parts[:-1]) if len(parts) > 1 else None,
                options={"parts": parts},
            )
        raise ParseError("unexpected token %r" % token.value, detail={"position": token.pos})

    def _parse_case(self):
        args = []
        has_base = not self._is_kw("WHEN")
        if has_base:
            args.append(self._parse_expr())
        while self._match_kw("WHEN"):
            condition = self._parse_expr()
            self._expect_kw("THEN")
            result = self._parse_expr()
            args.extend([condition, result])
        if self._match_kw("ELSE"):
            args.append(self._parse_expr())
        self._expect_kw("END")
        return Expr("case", args=args, options={"has_base": has_base})


@dataclass
class SourceBinding:
    alias: str
    table: Optional[str]
    columns: List[str]
    derived: bool = False

    def resolve(self, column):
        for candidate in self.columns:
            if candidate.lower() == column.lower():
                return candidate
        return None


class Scope:
    def __init__(self, sources, parent=None):
        self.sources = list(sources)
        self.parent = parent
        self._by_alias = {}
        for source in self.sources:
            key = source.alias.lower()
            if key in self._by_alias:
                raise AmbiguousColumnError(source.alias, [source.alias])
            self._by_alias[key] = source

    def merge(self, other):
        return Scope(self.sources + other.sources, parent=self.parent)

    def source(self, alias):
        return self._by_alias.get(alias.lower())

    def resolve(self, expr):
        parts = list(expr.options.get("parts") or [expr.value])
        if len(parts) == 1:
            matches = []
            for source in self.sources:
                resolved = source.resolve(parts[0])
                if resolved is not None:
                    matches.append((source, resolved))
            if len(matches) > 1:
                raise AmbiguousColumnError(parts[0], [source.alias for source, _ in matches])
            if len(matches) == 1:
                source, resolved = matches[0]
                return self._make_col(source, resolved, expr), False
            if self.parent is not None:
                outer, is_outer = self.parent.resolve(expr)
                return outer, True
            raise UnknownColumnError(parts[0])

        qualifier = parts[-2]
        column = parts[-1]
        source = self.source(qualifier)
        if source is not None:
            resolved = source.resolve(column)
            if resolved is None:
                raise UnknownColumnError("%s.%s" % (qualifier, column), scope=qualifier)
            return self._make_col(source, resolved, expr), False
        if self.parent is not None:
            outer_expr = Expr(
                "col",
                value=column,
                qualifier=qualifier,
                options={"parts": [qualifier, column]},
            )
            outer, _ = self.parent.resolve(outer_expr)
            return outer, True
        raise UnknownColumnError("%s.%s" % (qualifier, column), scope=qualifier)

    def _make_col(self, source, column, original):
        if source.derived:
            key = "%s.%s" % (source.alias, column)
            binding = source.alias
        else:
            key = "%s.%s" % (source.table, column)
            binding = source.table
        return Expr(
            "col",
            value=column,
            qualifier=source.alias,
            binding=binding,
            options={"parts": list(original.options.get("parts") or [column]), "key": key},
        )

    def expand_star(self, qualifier):
        sources = self.sources
        if qualifier:
            source = self.source(qualifier.split(".")[-1])
            if source is None:
                raise UnknownColumnError(qualifier + ".*", scope=qualifier)
            sources = [source]
        result = []
        for source in sources:
            for column in source.columns:
                result.append((self._make_col(source, column, Expr("col", value=column)), column))
        return result


@dataclass
class SourceBuild:
    plan: PlanNode
    binding: SourceBinding
    scope: Scope
    correlated_refs: List[str] = field(default_factory=list)


@dataclass
class BuildContext:
    subqueries: List[PlanNode] = field(default_factory=list)
    correlated_refs: List[str] = field(default_factory=list)

    def add_correlated(self, key):
        if key not in self.correlated_refs:
            self.correlated_refs.append(key)


@dataclass
class BuildResult:
    plan: PlanNode
    columns: List[str]
    correlated_refs: List[str]


class PlanBuilder:
    def __init__(self, sql):
        self.sql = sql
        self.subquery_counter = 0

    def build(self, select):
        result = self._build_select(select, outer_scope=None)
        return result

    def _build_select(self, spec: SelectSpec, outer_scope=None):
        context = BuildContext()
        if spec.from_spec is None:
            source = SourceBuild(
                plan=PlanNode("single", {"rows": 1}),
                binding=None,
                scope=Scope([], parent=outer_scope),
            )
            scope = source.scope
        else:
            source = self._build_from(spec.from_spec, outer_scope=None)
            scope = source.scope
            scope.parent = outer_scope
            for key in source.correlated_refs:
                context.add_correlated(key)
            plan = source.plan
        if spec.from_spec is None:
            plan = source.plan

        where_ctx = BuildContext()
        where_expr = None
        if spec.where is not None:
            where_expr = self._build_expr(spec.where, scope, where_ctx)
        for key in where_ctx.correlated_refs:
            context.add_correlated(key)
        if where_expr is not None:
            plan = PlanNode("filter", {"predicate": where_expr}, [plan] + where_ctx.subqueries)

        resolved_items = self._resolve_items(spec.items, scope, context)
        alias_map = {}
        for item in resolved_items:
            if item["user_alias"]:
                alias_map[item["user_alias"].lower()] = item["expr"]

        group_by = []
        for expr in spec.group_by:
            resolved = self._resolve_ordinal(expr, resolved_items)
            if resolved is None:
                resolved = self._resolve_alias_or_scope(expr, scope, alias_map)
            group_by.append(resolved)

        having = None
        having_ctx = BuildContext()
        if spec.having is not None:
            having_raw = self._pre_substitute_aliases(spec.having, scope, alias_map)
            having = self._build_expr(having_raw, scope, having_ctx)
            having = self._replace_alias_refs(having, alias_map)
        for key in having_ctx.correlated_refs:
            context.add_correlated(key)

        order_by = []
        order_ctx = BuildContext()
        for order in spec.order_by:
            resolved = self._resolve_ordinal(order["expr"], resolved_items)
            if resolved is None:
                resolved = self._resolve_alias_or_scope(order["expr"], scope, alias_map)
            if resolved.kind != "col" or not resolved.options.get("key"):
                resolved = self._replace_alias_refs(resolved, alias_map)
            order_by.append({"expr": resolved, "direction": order["direction"], "nulls": order["nulls"]})
        for key in order_ctx.correlated_refs:
            context.add_correlated(key)
        if order_ctx.subqueries:
            raise UnsupportedSqlError("subqueries in ORDER BY are not supported")

        select_exprs = [item["expr"] for item in resolved_items]
        all_exprs = select_exprs + ([having] if having is not None else []) + [o["expr"] for o in order_by]
        aggregate_calls = []
        seen_aggregate = set()
        for expr in all_exprs:
            for call in self._find_aggregates(expr):
                signature = expr_signature(call)
                if signature not in seen_aggregate:
                    seen_aggregate.add(signature)
                    aggregate_calls.append(call)

        needs_aggregate = bool(group_by) or bool(aggregate_calls)
        output_items = [dict(item) for item in resolved_items]
        if needs_aggregate:
            group_keys = []
            for index, expr in enumerate(group_by):
                group_keys.append(col_key(expr) if expr.kind == "col" else "__group_%d" % index)
            aggregate_specs = []
            replacements = {}
            for index, call in enumerate(aggregate_calls):
                key = "__agg_%d" % index
                arg = call.args[0] if call.args else None
                aggregate_specs.append(
                    {
                        "key": key,
                        "func": call.value.lower(),
                        "arg": arg,
                        "distinct": bool((call.options or {}).get("distinct")),
                        "star": bool(arg is not None and arg.kind == "star"),
                    }
                )
                replacements[expr_signature(call)] = Expr(
                    "col", value=key, options={"key": key}
                )
            for index, expr in enumerate(group_by):
                if expr.kind != "col" and expr_signature(expr) not in replacements:
                    replacements[expr_signature(expr)] = Expr(
                        "col", value="__group_%d" % index, options={"key": "__group_%d" % index}
                    )
            output_items = [
                {
                    **item,
                    "expr": self._apply_replacements(item["expr"], replacements),
                }
                for item in resolved_items
            ]
            if having is not None:
                having = self._apply_replacements(having, replacements)
            for order in order_by:
                order["expr"] = self._apply_replacements(order["expr"], replacements)
            plan = PlanNode(
                "aggregate",
                {
                    "group_by": group_by,
                    "group_keys": group_keys,
                    "aggregates": aggregate_specs,
                },
                [plan],
            )
        if having is not None:
            plan = PlanNode("filter", {"predicate": having}, [plan] + having_ctx.subqueries)

        output_aliases = []
        seen_aliases = {}
        for item in output_items:
            alias = item["alias"]
            count = seen_aliases.get(alias.lower(), 0) + 1
            seen_aliases[alias.lower()] = count
            unique_alias = alias if count == 1 else "%s__%d" % (alias, count)
            output_aliases.append(unique_alias)

        project_items = []
        for item, alias in zip(output_items, output_aliases):
            project_items.append({"alias": alias, "expr": item["expr"]})
        plan = PlanNode(
            "project",
            {
                "items": project_items,
                "distinct": spec.distinct,
                "order_by": order_by,
                "limit": spec.limit,
                "offset": spec.offset,
            },
            [plan] + context.subqueries,
        )
        columns = [item["alias"] for item in project_items]
        return BuildResult(plan=plan, columns=columns, correlated_refs=context.correlated_refs)

    def _build_from(self, spec, outer_scope=None):
        if isinstance(spec, TableFrom):
            table = spec.table.lower()
            if table not in TABLES:
                raise UnknownTableError(spec.table)
            alias = spec.alias or table
            binding = SourceBinding(alias=alias, table=table, columns=table_columns(table))
            plan = PlanNode("scan", {"table": table, "alias": alias, "columns": table_columns(table)})
            return SourceBuild(plan=plan, binding=binding, scope=Scope([binding]))
        if isinstance(spec, DerivedFrom):
            child = self._build_select(spec.select, outer_scope=None)
            binding = SourceBinding(
                alias=spec.alias,
                table=None,
                columns=list(child.columns),
                derived=True,
            )
            node = PlanNode(
                "subquery",
                {
                    "subquery_id": None,
                    "alias": spec.alias,
                    "mode": "derived",
                    "correlated": False,
                    "columns": list(child.columns),
                },
                [child.plan],
            )
            return SourceBuild(plan=node, binding=binding, scope=Scope([binding]))
        if isinstance(spec, JoinFrom):
            left = self._build_from(spec.left, outer_scope=outer_scope)
            right = self._build_from(spec.right, outer_scope=outer_scope)
            scope = left.scope.merge(right.scope)
            table_bindings = [
                source.table
                for source in scope.sources
                if source.table is not None
            ]
            if len(table_bindings) != len(set(table_bindings)):
                raise UnsupportedSqlError(
                    "self joins are outside the supported alias-elimination subset"
                )
            condition = None
            ctx = BuildContext()
            if spec.on is not None:
                condition = self._build_expr(spec.on, scope, ctx)
            elif spec.using:
                predicates = []
                for column in spec.using:
                    left_col = self._resolve_source_column(left.scope.sources, column)
                    right_col = self._resolve_source_column(right.scope.sources, column)
                    predicates.append(binary("=", left_col, right_col))
                from .expr import make_and

                condition = make_and(predicates)
            node = PlanNode(
                "join",
                {"join_type": spec.join_type, "condition": condition},
                [left.plan, right.plan],
            )
            correlated = left.correlated_refs + right.correlated_refs + ctx.correlated_refs
            return SourceBuild(
                plan=node,
                binding=None,
                scope=scope,
                correlated_refs=correlated,
            )
        raise UnsupportedSqlError("unsupported FROM source")

    def _resolve_source_column(self, sources, column):
        for source in sources:
            resolved = source.resolve(column)
            if resolved is not None:
                temp_scope = Scope([source])
                return temp_scope._make_col(source, resolved, Expr("col", value=column))
        raise UnknownColumnError(column)

    def _resolve_items(self, items, scope, context):
        result = []
        counter = 0
        for item in items:
            if item.expr.kind == "star":
                for expr, column in scope.expand_star(item.expr.qualifier):
                    result.append(
                        {
                            "expr": expr,
                            "alias": column,
                            "user_alias": None,
                            "inferred": column,
                        }
                    )
                continue
            expr = self._build_expr(item.expr, scope, context)
            counter += 1
            alias = item.alias or self._infer_alias(expr, counter)
            result.append(
                {
                    "expr": expr,
                    "alias": alias,
                    "user_alias": item.alias,
                    "inferred": alias,
                }
            )
        return result

    def _infer_alias(self, expr, counter):
        if expr.kind == "col":
            return str(expr.value)
        if expr.kind == "func":
            return str(expr.value)
        return "expr_%d" % counter

    def _build_expr(self, expr: Expr, scope: Scope, context: BuildContext):
        if expr.kind == "col":
            resolved, is_outer = scope.resolve(expr)
            if is_outer:
                context.add_correlated(col_key(resolved))
            return resolved
        if expr.kind == "raw_subquery":
            mode = expr.value
            child = self._build_select(expr.options["select"], outer_scope=scope)
            if mode in ("scalar", "in") and len(child.columns) != 1:
                raise UnsupportedSqlError(
                    "%s subqueries must return exactly one column" % mode
                )
            self.subquery_counter += 1
            subquery_id = "sq%d" % self.subquery_counter
            node = PlanNode(
                "subquery",
                {
                    "subquery_id": subquery_id,
                    "alias": None,
                    "mode": mode,
                    "correlated": bool(child.correlated_refs),
                    "correlated_refs": list(child.correlated_refs),
                    "columns": list(child.columns),
                },
                [child.plan],
            )
            context.subqueries.append(node)
            if mode == "exists":
                return Expr("exists", value=subquery_id, options={"negated": bool(expr.options.get("negated"))})
            if mode == "scalar":
                return Expr("subquery_ref", value=subquery_id)
            if mode == "in":
                return Expr(
                    "in_subquery",
                    args=[self._build_expr(expr.args[0], scope, context)],
                    options={
                        "negated": bool(expr.options.get("negated")),
                        "subquery_id": subquery_id,
                    },
                )
            raise UnsupportedSqlError("unsupported subquery mode: %s" % mode)
        copied = Expr(
            kind=expr.kind,
            value=expr.value,
            qualifier=expr.qualifier,
            binding=expr.binding,
            options=dict(expr.options),
        )
        copied.args = [self._build_expr(arg, scope, context) for arg in expr.args]
        return copied

    def _resolve_alias_or_scope(self, expr, scope, alias_map):
        prepared = self._pre_substitute_aliases(expr, scope, alias_map)
        return self._build_expr(prepared, scope, BuildContext())

    def _resolve_ordinal(self, expr, resolved_items):
        if expr.kind == "lit" and isinstance(expr.value, int) and not isinstance(expr.value, bool):
            index = int(expr.value) - 1
            if 0 <= index < len(resolved_items):
                return resolved_items[index]["expr"].copy()
        return None

    def _pre_substitute_aliases(self, expr, scope, alias_map):
        if (
            expr.kind == "col"
            and not expr.qualifier
            and list(expr.options.get("parts") or [expr.value]) == [expr.value]
        ):
            name = str(expr.value).lower()
            replacement = alias_map.get(name)
            if replacement is not None and not self._scope_has_column(scope, expr.value):
                return replacement.copy()
        copied = Expr(
            kind=expr.kind,
            value=expr.value,
            qualifier=expr.qualifier,
            binding=expr.binding,
            options=dict(expr.options),
        )
        copied.args = [self._pre_substitute_aliases(arg, scope, alias_map) for arg in expr.args]
        return copied

    def _scope_has_column(self, scope, column):
        current = scope
        while current is not None:
            for source in current.sources:
                if source.resolve(column) is not None:
                    return True
            current = current.parent
        return False

    def _replace_alias_refs(self, expr, alias_map):
        if expr.kind == "col" and not expr.qualifier and expr.options.get("parts") in ([expr.value], None):
            replacement = alias_map.get(str(expr.value).lower())
            if replacement is not None:
                return replacement.copy()
        expr.args = [self._replace_alias_refs(arg, alias_map) for arg in expr.args]
        return expr

    def _find_aggregates(self, expr):
        result = []
        if expr is None:
            return result
        if expr.kind == "raw_subquery":
            return result
        if expr.kind == "func" and str(expr.value).lower() in AGGREGATE_FUNCTIONS:
            if str(expr.value).lower() in ("min", "max") and len(expr.args) > 1:
                return result
            result.append(expr)
            return result
        for arg in expr.args:
            result.extend(self._find_aggregates(arg))
        return result

    def _apply_replacements(self, expr, replacements):
        signature = expr_signature(expr)
        if signature in replacements:
            return replacements[signature].copy()
        expr.args = [self._apply_replacements(arg, replacements) for arg in expr.args]
        return expr


def parse_and_build(sql):
    spec = SQLParser(sql).parse()
    return PlanBuilder(sql).build(spec)

