"""A deliberately small SQL parser for the adjudication query subset."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .errors import ParseError
from .model import (
    ColumnRef,
    Conjunct,
    ParsedQuery,
    PredicateBranch,
    Relation,
    SelectItem,
)
from .schema import Schema

_AGGREGATE_FUNCTIONS = {
    "AVG",
    "COUNT",
    "GROUP_CONCAT",
    "MAX",
    "MIN",
    "SUM",
    "TOTAL",
}

_KEYWORDS = {
    "ALL",
    "AND",
    "AS",
    "ASC",
    "BETWEEN",
    "BY",
    "CASE",
    "CAST",
    "COLLATE",
    "CROSS",
    "CURRENT_DATE",
    "CURRENT_TIME",
    "CURRENT_TIMESTAMP",
    "DESC",
    "DISTINCT",
    "ELSE",
    "END",
    "ESCAPE",
    "EXISTS",
    "FALSE",
    "FIRST",
    "FROM",
    "FULL",
    "GLOB",
    "GROUP",
    "HAVING",
    "IN",
    "INNER",
    "IS",
    "JOIN",
    "LAST",
    "LEFT",
    "LIKE",
    "LIMIT",
    "NOT",
    "NULL",
    "NULLS",
    "OFFSET",
    "ON",
    "OR",
    "ORDER",
    "OUTER",
    "RIGHT",
    "SELECT",
    "THEN",
    "TRUE",
    "UNION",
    "USING",
    "WHEN",
    "WHERE",
}

_JOIN_LEAD_WORDS = {"JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER"}
_CLAUSE_WORDS = {"WHERE", "HAVING", "LIMIT", "UNION", "EXCEPT", "INTERSECT"}
_RELATION_STOP_WORDS = _JOIN_LEAD_WORDS | {
    "ON",
    "USING",
    "WHERE",
    "GROUP",
    "HAVING",
    "ORDER",
    "LIMIT",
}


@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    value: str
    pos: int

    @property
    def upper(self) -> str:
        if self.kind in {"WORD", "QIDENT"}:
            return self.value.upper()
        return self.text.upper()

    @property
    def identifier(self) -> bool:
        return self.kind in {"WORD", "QIDENT"}


def _tokenize(sql: str) -> tuple[Token, ...]:
    tokens: list[Token] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char.isspace():
            index += 1
            continue
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            newline = sql.find("\n", index + 2)
            index = length if newline == -1 else newline + 1
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            end = sql.find("*/", index + 2)
            if end == -1:
                raise ParseError("未闭合的块注释")
            index = end + 2
            continue
        if char in {"'", '"', "`", "["}:
            start = index
            if char == "[":
                end = sql.find("]", index + 1)
                if end == -1:
                    raise ParseError("未闭合的方括号标识符")
                value = sql[index + 1 : end]
                index = end + 1
                kind = "QIDENT"
            else:
                quote = char
                index += 1
                pieces: list[str] = []
                while index < length:
                    if sql[index] == quote:
                        if index + 1 < length and sql[index + 1] == quote:
                            pieces.append(quote)
                            index += 2
                            continue
                        index += 1
                        break
                    pieces.append(sql[index])
                    index += 1
                else:
                    raise ParseError("未闭合的字符串或引用标识符")
                value = "".join(pieces)
                kind = "STRING" if quote == "'" else "QIDENT"
            tokens.append(Token(kind, sql[start:index], value, start))
            continue
        if char.isdigit() or (
            char == "." and index + 1 < length and sql[index + 1].isdigit()
        ):
            start = index
            saw_dot = False
            while index < length:
                current = sql[index]
                if current.isdigit():
                    index += 1
                elif current == "." and not saw_dot:
                    saw_dot = True
                    index += 1
                else:
                    break
            tokens.append(Token("NUMBER", sql[start:index], sql[start:index], start))
            continue
        if char.isalpha() or char == "_" or char == "$" or ord(char) > 127:
            start = index
            index += 1
            while index < length and (
                sql[index].isalnum()
                or sql[index] in {"_", "$"}
                or ord(sql[index]) > 127
            ):
                index += 1
            value = sql[start:index]
            tokens.append(Token("WORD", value, value, start))
            continue
        if char == "?" or char == "@" or char == ":":
            start = index
            index += 1
            while index < length and (sql[index].isalnum() or sql[index] in {"_", "$"}):
                index += 1
            tokens.append(Token("PARAM", sql[start:index], sql[start:index], start))
            continue
        two = sql[index : index + 2]
        if two in {"<=", ">=", "<>", "!=", "||", "::"}:
            tokens.append(Token("OP", two, two, index))
            index += 2
            continue
        if char in "=<>+-*/%&|~":
            tokens.append(Token("OP", char, char, index))
            index += 1
            continue
        if char in "(),.;":
            tokens.append(Token("PUNCT", char, char, index))
            index += 1
            continue
        raise ParseError(f"无法识别的字符 {char!r}")
    return tuple(tokens)


def _render(tokens: Sequence[Token]) -> str:
    return " ".join(token.text for token in tokens)


def _strip_outer_parens(tokens: Sequence[Token]) -> list[Token]:
    result = list(tokens)
    while len(result) >= 2 and result[0].text == "(" and result[-1].text == ")":
        depth = 0
        encloses = True
        for index, token in enumerate(result):
            if token.text == "(":
                depth += 1
            elif token.text == ")":
                depth -= 1
                if depth == 0 and index != len(result) - 1:
                    encloses = False
                    break
            if depth < 0:
                raise ParseError("括号不匹配")
        if depth != 0:
            raise ParseError("括号不匹配")
        if not encloses:
            break
        result = result[1:-1]
    return result


def _split_top_level(
    tokens: Sequence[Token],
    separator: str,
    *,
    respect_between: bool = False,
) -> list[list[Token]]:
    pieces: list[list[Token]] = []
    start = 0
    depth = 0
    case_depth = 0
    between_count = 0
    for index, token in enumerate(tokens):
        if token.text == "(":
            depth += 1
            continue
        if token.text == ")":
            depth -= 1
            if depth < 0:
                raise ParseError("括号不匹配")
            continue
        if depth != 0:
            continue
        if token.upper == "CASE":
            case_depth += 1
            continue
        if token.upper == "END" and case_depth > 0:
            case_depth -= 1
            continue
        if case_depth != 0:
            continue
        if respect_between and token.upper == "BETWEEN":
            between_count += 1
            continue
        if respect_between and token.upper == "AND" and between_count > 0:
            between_count -= 1
            continue
        if token.upper == separator and between_count == 0:
            pieces.append(list(tokens[start:index]))
            start = index + 1
    if depth != 0 or case_depth != 0:
        raise ParseError("括号或 CASE 表达式不完整")
    pieces.append(list(tokens[start:]))
    if any(not piece for piece in pieces):
        raise ParseError(f"运算符 {separator} 附近缺少表达式")
    return pieces


def _clause_positions(tokens: Sequence[Token]) -> dict[str, int]:
    positions: dict[str, int] = {}
    depth = 0
    case_depth = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.text == "(":
            depth += 1
            index += 1
            continue
        if token.text == ")":
            depth -= 1
            if depth < 0:
                raise ParseError("括号不匹配")
            index += 1
            continue
        if depth == 0:
            if token.upper == "CASE":
                case_depth += 1
            elif token.upper == "END" and case_depth > 0:
                case_depth -= 1
            elif case_depth == 0:
                upper = token.upper
                if upper in {"UNION", "EXCEPT", "INTERSECT"}:
                    raise ParseError(f"不支持的集合运算 {upper}")
                if upper == "FROM":
                    _record_clause(positions, "FROM", index)
                elif upper in _CLAUSE_WORDS:
                    _record_clause(positions, upper, index)
                elif upper in {"GROUP", "ORDER"}:
                    if index + 1 >= len(tokens) or tokens[index + 1].upper != "BY":
                        raise ParseError(f"{upper} 后缺少 BY")
                    _record_clause(positions, f"{upper} BY", index)
        index += 1
    return positions


def _record_clause(positions: dict[str, int], name: str, index: int) -> None:
    if name in positions:
        raise ParseError(f"重复的 {name} 子句")
    positions[name] = index


def _clause_tokens(
    tokens: Sequence[Token], positions: dict[str, int], name: str
) -> list[Token]:
    start = positions[name]
    if name in {"GROUP BY", "ORDER BY"}:
        start += 2
    else:
        start += 1
    later = [
        (position, clause)
        for clause, position in positions.items()
        if position > positions[name] and clause != name
    ]
    end = min(later)[0] if later else len(tokens)
    return list(tokens[start:end])


def _parse_relation_at(
    tokens: Sequence[Token],
    index: int,
) -> tuple[Relation, int]:
    if index >= len(tokens):
        raise ParseError("FROM/JOIN 后缺少表名")
    first = tokens[index]
    if not first.identifier:
        raise ParseError(f"表名位置出现非法记号 {first.text!r}")
    if first.text == "(":
        raise ParseError("不支持 FROM 子查询")
    table_token = first
    index += 1
    if index + 1 < len(tokens) and tokens[index].text == ".":
        if not tokens[index + 1].identifier:
            raise ParseError("表名限定符后缺少表名")
        table_token = tokens[index + 1]
        index += 2
    alias = table_token.value
    if index < len(tokens) and tokens[index].upper == "AS":
        if index + 1 >= len(tokens) or not tokens[index + 1].identifier:
            raise ParseError("AS 后缺少别名")
        alias = tokens[index + 1].value
        index += 2
    elif (
        index < len(tokens)
        and tokens[index].identifier
        and tokens[index].upper not in _RELATION_STOP_WORDS
    ):
        alias = tokens[index].value
        index += 1
    return Relation(alias=alias, table=table_token.value), index


def _next_join_start(tokens: Sequence[Token], start: int) -> int:
    depth = 0
    case_depth = 0
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif depth == 0:
            if token.upper == "CASE":
                case_depth += 1
            elif token.upper == "END" and case_depth > 0:
                case_depth -= 1
            elif case_depth == 0 and token.upper in _JOIN_LEAD_WORDS:
                return index
        index += 1
    return len(tokens)


def _parse_relations(tokens: Sequence[Token]) -> tuple[list[Relation], list[Token]]:
    if not tokens:
        raise ParseError("FROM 后缺少表")
    relations: list[Relation] = []
    join_tokens: list[Token] = []
    relation, index = _parse_relation_at(tokens, 0)
    relations.append(relation)
    while index < len(tokens):
        join_start = index
        join_type_words: list[str] = []
        while index < len(tokens) and tokens[index].upper in _JOIN_LEAD_WORDS:
            word = tokens[index].upper
            if word == "JOIN":
                index += 1
                break
            join_type_words.append(word)
            index += 1
        else:
            token = tokens[join_start]
            raise ParseError(f"不支持的关系语法 {token.text!r}")
        if index > len(tokens):
            raise ParseError("JOIN 不完整")
        relation, index = _parse_relation_at(tokens, index)
        join_type = "JOIN"
        if join_type_words:
            outer = "OUTER" in join_type_words
            variants = [word for word in join_type_words if word != "OUTER"]
            join_type = (variants[-1] if variants else "INNER") + (" OUTER" if outer else "")
        join_condition: str | None = None
        if index < len(tokens) and tokens[index].upper == "ON":
            end = _next_join_start(tokens, index + 1)
            condition_tokens = list(tokens[index + 1 : end])
            if not condition_tokens:
                raise ParseError("ON 后缺少连接条件")
            join_condition = _render(condition_tokens)
            join_tokens.extend(condition_tokens)
            index = end
        elif index < len(tokens) and tokens[index].upper == "USING":
            end = _next_join_start(tokens, index + 1)
            using_tokens = list(tokens[index + 1 : end])
            if not using_tokens:
                raise ParseError("USING 后缺少列")
            join_condition = "USING " + _render(using_tokens)
            join_tokens.extend(using_tokens)
            index = end
        relations.append(
            Relation(
                alias=relation.alias,
                table=relation.table,
                join_type=join_type,
                join_condition=join_condition,
            )
        )
    aliases = {relation.alias.lower() for relation in relations}
    if len(aliases) != len(relations):
        raise ParseError("表别名重复")
    return relations, join_tokens


def _alias_map(schema: Schema, relations: Sequence[Relation]) -> dict[str, Relation]:
    mapping: dict[str, Relation] = {}
    for relation in relations:
        if schema.table(relation.table) is None:
            raise ParseError(f"未知表 {relation.table!r}")
        for name in (relation.alias, relation.table):
            lowered = name.lower()
            existing = mapping.get(lowered)
            if existing is not None and existing.alias != relation.alias:
                raise ParseError(f"表/别名 {name!r} 在查询中不唯一")
            mapping[lowered] = relation
    return mapping


def _collect_refs(
    tokens: Sequence[Token],
    schema: Schema,
    aliases: dict[str, Relation],
    *,
    selected_aliases: Iterable[str] = (),
) -> tuple[ColumnRef, ...]:
    selected = {name.lower() for name in selected_aliases}
    refs: list[ColumnRef] = []
    seen: set[tuple[str, str]] = set()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.identifier:
            if index + 2 < len(tokens) and tokens[index + 1].text == ".":
                if tokens[index + 2].text == "*":
                    relation = aliases.get(token.value.lower())
                    if relation is None:
                        raise ParseError(f"未知表或别名 {token.value!r}")
                    table = schema.table(relation.table)
                    assert table is not None
                    for column in table.columns:
                        key = (relation.alias.lower(), column.name.lower())
                        if key not in seen:
                            seen.add(key)
                            refs.append(ColumnRef(relation.alias, relation.table, column.name))
                    index += 3
                    continue
                if tokens[index + 2].identifier:
                    relation = aliases.get(token.value.lower())
                    if relation is None:
                        raise ParseError(f"未知表或别名 {token.value!r}")
                    column_name = tokens[index + 2].value
                    table = schema.table(relation.table)
                    assert table is not None
                    if table.column(column_name) is None:
                        raise ParseError(f"未知列 {token.value}.{column_name}")
                    key = (relation.alias.lower(), column_name.lower())
                    if key not in seen:
                        seen.add(key)
                        refs.append(ColumnRef(relation.alias, relation.table, column_name))
                    index += 3
                    continue
            if index + 1 < len(tokens) and tokens[index + 1].text == "(":
                index += 1
                continue
            upper = token.upper
            if upper in _KEYWORDS:
                index += 1
                continue
            owners: list[Relation] = []
            for relation in aliases.values():
                if relation.alias.lower() != token.value.lower() or relation.table:
                    table = schema.table(relation.table)
                    assert table is not None
                    if table.column(token.value) is not None:
                        if relation not in owners:
                            owners.append(relation)
            distinct_owners = sorted(owners, key=lambda item: item.alias)
            if len(distinct_owners) == 1:
                relation = distinct_owners[0]
                key = (relation.alias.lower(), token.value.lower())
                if key not in seen:
                    seen.add(key)
                    refs.append(ColumnRef(relation.alias, relation.table, token.value))
            elif len(distinct_owners) > 1:
                owners_text = ", ".join(relation.alias for relation in distinct_owners)
                raise ParseError(f"列 {token.value!r} 有歧义，可能属于 {owners_text}")
            elif token.value.lower() in selected:
                index += 1
                continue
            else:
                raise ParseError(f"未知列 {token.value!r}")
        index += 1
    return tuple(refs)


def _has_null_comparison(tokens: Sequence[Token]) -> bool:
    for token in tokens:
        upper = token.upper
        if upper in {"NULL", "ISNULL"}:
            return True
        if upper == "NULLIF" and any(
            other.text == "(" for other in tokens
        ):
            return True
    return False


def _tables_from_refs(refs: Sequence[ColumnRef], relations: Sequence[Relation]) -> tuple[str, ...]:
    present = {ref.alias for ref in refs}
    return tuple(relation.alias for relation in relations if relation.alias in present)


def _parse_where(
    tokens: Sequence[Token],
    schema: Schema,
    relations: Sequence[Relation],
    aliases: dict[str, Relation],
) -> tuple[tuple[Conjunct, ...], tuple[ColumnRef, ...]]:
    stripped = _strip_outer_parens(tokens)
    if not stripped:
        return (), ()
    conjunct_token_groups = _split_top_level(stripped, "AND", respect_between=True)
    conjuncts: list[Conjunct] = []
    all_refs: list[ColumnRef] = []
    ref_seen: set[tuple[str, str]] = set()
    for conjunct_index, conjunct_tokens in enumerate(conjunct_token_groups, start=1):
        conjunct_tokens = _strip_outer_parens(conjunct_tokens)
        predicate_id = f"P{conjunct_index}"
        branch_groups = _split_top_level(conjunct_tokens, "OR", respect_between=True)
        branch_data: list[PredicateBranch] = []
        branch_refs: list[tuple[ColumnRef, ...]] = []
        conjunct_refs: list[ColumnRef] = []
        conjunct_ref_seen: set[tuple[str, str]] = set()
        for branch_index, branch_tokens in enumerate(branch_groups, start=1):
            branch_tokens = _strip_outer_parens(branch_tokens)
            if not branch_tokens:
                raise ParseError(f"{predicate_id} 的析取分支为空")
            refs = _collect_refs(branch_tokens, schema, aliases)
            branch_refs.append(refs)
            for ref in refs:
                key = (ref.alias.lower(), ref.column.lower())
                if key not in ref_seen:
                    ref_seen.add(key)
                    all_refs.append(ref)
                if key not in conjunct_ref_seen:
                    conjunct_ref_seen.add(key)
                    conjunct_refs.append(ref)
            branch_data.append(
                PredicateBranch(
                    branch_id=f"{predicate_id}.{branch_index}",
                    text=_render(branch_tokens),
                    tables=_tables_from_refs(refs, relations),
                    null_sensitive=_has_null_comparison(branch_tokens),
                    pushable=False,
                    reason="",
                )
            )
        union_tables = sorted({table for branch in branch_data for table in branch.tables})
        cross_table = len(union_tables) > 1
        finalized_branches: list[PredicateBranch] = []
        reasons: list[str] = []
        for branch in branch_data:
            branch_reason: list[str] = []
            if branch.null_sensitive:
                branch_reason.append("含 NULL 比较，禁止下推")
            if cross_table:
                branch_reason.append(
                    "析取分支跨表(" + ",".join(union_tables) + ")，整枝禁止下推"
                )
            pushable = not branch.null_sensitive and not cross_table and len(branch.tables) <= 1
            if not branch_reason:
                branch_reason.append("单个表访问的可下推分支" if pushable else "无表引用")
            reason = "；".join(branch_reason)
            if reason not in reasons:
                reasons.append(reason)
            finalized_branches.append(
                PredicateBranch(
                    branch_id=branch.branch_id,
                    text=branch.text,
                    tables=branch.tables,
                    null_sensitive=branch.null_sensitive,
                    pushable=pushable,
                    reason=reason,
                )
            )
        overall_pushable = all(branch.pushable for branch in finalized_branches)
        if overall_pushable:
            overall_reason = "合取谓词可整体下推到单表"
        else:
            overall_reason = "；".join(reasons)
        conjuncts.append(
            Conjunct(
                predicate_id=predicate_id,
                text=_render(conjunct_tokens),
                tables=tuple(union_tables),
                branches=tuple(finalized_branches),
                pushable=overall_pushable,
                reason=overall_reason,
                refs=tuple(conjunct_refs),
            )
        )
    return tuple(conjuncts), tuple(all_refs)


def _aggregate_functions_in(tokens: Sequence[Token]) -> list[str]:
    result: list[str] = []
    for index, token in enumerate(tokens):
        if (
            token.upper in _AGGREGATE_FUNCTIONS
            and index + 1 < len(tokens)
            and tokens[index + 1].text == "("
        ):
            if token.upper not in result:
                result.append(token.upper)
    return result


def _parse_select_items(
    tokens: Sequence[Token],
    schema: Schema,
    aliases: dict[str, Relation],
) -> tuple[tuple[SelectItem, ...], tuple[str, ...], tuple[ColumnRef, ...]]:
    item_groups = _split_top_level(tokens, ",")
    items: list[SelectItem] = []
    functions: list[str] = []
    all_refs: list[ColumnRef] = []
    ref_seen: set[tuple[str, str]] = set()
    for index, item_tokens in enumerate(item_groups):
        if not item_tokens:
            raise ParseError("SELECT 列表中存在空项")
        explicit_as: int | None = None
        depth = 0
        for token_index, token in enumerate(item_tokens):
            if token.text == "(":
                depth += 1
            elif token.text == ")":
                depth -= 1
            elif depth == 0 and token.upper == "AS":
                explicit_as = token_index
        output_name: str
        expression_tokens: list[Token]
        if explicit_as is not None:
            if explicit_as + 1 != len(item_tokens) - 1:
                raise ParseError("AS 后只能有一个投影别名")
            alias_token = item_tokens[-1]
            if not alias_token.identifier:
                raise ParseError("投影别名非法")
            output_name = alias_token.value
            expression_tokens = item_tokens[:explicit_as]
        else:
            expression_tokens = item_tokens
            output_name = f"expr_{index + 1}"
            last = item_tokens[-1]
            if last.identifier and last.upper not in _KEYWORDS:
                output_name = last.value
            elif last.text == "*":
                output_name = "*"
        if not expression_tokens:
            raise ParseError("投影表达式为空")
        if (
            len(expression_tokens) == 1 and expression_tokens[0].text == "*"
        ) or (
            len(expression_tokens) == 3
            and expression_tokens[0].identifier
            and expression_tokens[1].text == "."
            and expression_tokens[2].text == "*"
        ):
            refs = _collect_refs(expression_tokens, schema, aliases)
        else:
            refs = _collect_refs(expression_tokens, schema, aliases)
        for ref in refs:
            key = (ref.alias.lower(), ref.column.lower())
            if key not in ref_seen:
                ref_seen.add(key)
                all_refs.append(ref)
        item_functions = _aggregate_functions_in(expression_tokens)
        for function in item_functions:
            if function not in functions:
                functions.append(function)
        has_distinct = any(token.upper == "DISTINCT" for token in expression_tokens)
        items.append(
            SelectItem(
                text=_render(expression_tokens),
                output_name=output_name,
                refs=refs,
                is_aggregate=bool(item_functions),
                has_distinct=has_distinct,
            )
        )
    return tuple(items), tuple(functions), tuple(all_refs)


def _strip_order_modifiers(tokens: Sequence[Token]) -> list[Token]:
    result = list(tokens)
    trailing: list[str] = []
    for token in reversed(result):
        if token.upper in {"ASC", "DESC", "NULLS", "FIRST", "LAST"}:
            trailing.append(token.upper)
            result.pop()
        else:
            break
    return result


def _ephemeral_validation_connection(schema: Schema) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for table in schema.tables:
        columns = ", ".join(f'"{column.name}" TEXT' for column in table.columns)
        conn.execute(f'CREATE TABLE "{table.name}" ({columns})')
    return conn


def _parse_group_and_order(
    group_tokens: Sequence[Token],
    order_tokens: Sequence[Token],
    schema: Schema,
    aliases: dict[str, Relation],
    selected_aliases: Sequence[str],
) -> tuple[
    tuple[str, ...],
    tuple[str, ...],
    tuple[ColumnRef, ...],
    tuple[ColumnRef, ...],
]:
    group_by: list[str] = []
    group_refs: list[ColumnRef] = []
    if group_tokens:
        for piece in _split_top_level(group_tokens, ","):
            stripped = _strip_outer_parens(piece)
            if not stripped:
                raise ParseError("GROUP BY 中存在空表达式")
            group_by.append(_render(stripped))
            group_refs.extend(_collect_refs(stripped, schema, aliases))
    order_by: list[str] = []
    order_refs: list[ColumnRef] = []
    if order_tokens:
        for piece in _split_top_level(order_tokens, ","):
            stripped = _strip_order_modifiers(_strip_outer_parens(piece))
            if not stripped:
                raise ParseError("ORDER BY 中存在空表达式")
            order_by.append(_render(stripped))
            order_refs.extend(
                _collect_refs(
                    stripped,
                    schema,
                    aliases,
                    selected_aliases=selected_aliases,
                )
            )
    return tuple(group_by), tuple(order_by), tuple(group_refs), tuple(order_refs)


def parse_query(
    sql: str,
    schema: Schema,
    query_id: str,
    *,
    validate_conn: sqlite3.Connection | None = None,
) -> ParsedQuery:
    """Parse the supported SELECT subset and raise ``E_PARSE`` on failure."""

    tokens = _tokenize(sql.strip())
    if not tokens:
        raise ParseError("查询为空")
    if tokens[-1].text == ";":
        tokens = tokens[:-1]
    if any(token.text == ";" for token in tokens):
        raise ParseError("不支持多语句查询")
    if not tokens or tokens[0].upper != "SELECT":
        raise ParseError("只支持 SELECT 查询")
    positions = _clause_positions(tokens)
    if "FROM" not in positions:
        raise ParseError("SELECT 查询缺少 FROM 子句")
    clause_order = [
        position for position in positions.values() if position > positions["FROM"]
    ]
    if clause_order != sorted(clause_order):
        raise ParseError("子句顺序不合法")

    select_tokens = list(tokens[1 : positions["FROM"]])
    select_distinct = False
    if select_tokens and select_tokens[0].upper == "DISTINCT":
        select_distinct = True
        select_tokens = select_tokens[1:]
    elif select_tokens and select_tokens[0].upper == "ALL":
        select_tokens = select_tokens[1:]
    if not select_tokens:
        raise ParseError("SELECT 列表为空")

    from_tokens = _clause_tokens(tokens, positions, "FROM")
    relations, join_tokens = _parse_relations(from_tokens)
    aliases = _alias_map(schema, relations)
    select_items, aggregate_functions, select_refs = _parse_select_items(
        select_tokens, schema, aliases
    )
    selected_names = [item.output_name for item in select_items]

    where_tokens = _clause_tokens(tokens, positions, "WHERE") if "WHERE" in positions else []
    where_conjuncts, where_refs = _parse_where(where_tokens, schema, relations, aliases)

    group_tokens = _clause_tokens(tokens, positions, "GROUP BY") if "GROUP BY" in positions else []
    order_tokens = _clause_tokens(tokens, positions, "ORDER BY") if "ORDER BY" in positions else []
    group_by, order_by, group_refs, order_refs = _parse_group_and_order(
        group_tokens,
        order_tokens,
        schema,
        aliases,
        selected_names,
    )

    having_tokens = _clause_tokens(tokens, positions, "HAVING") if "HAVING" in positions else []
    having_text = _render(having_tokens) if having_tokens else None
    having_refs = (
        _collect_refs(
            having_tokens,
            schema,
            aliases,
            selected_aliases=selected_names,
        )
        if having_tokens
        else ()
    )
    join_refs = _collect_refs(join_tokens, schema, aliases) if join_tokens else ()

    limit_tokens = _clause_tokens(tokens, positions, "LIMIT") if "LIMIT" in positions else []
    limit_text = _render(limit_tokens) if limit_tokens else None

    validation_conn = validate_conn
    close_validation = False
    if validation_conn is None:
        validation_conn = _ephemeral_validation_connection(schema)
        close_validation = True
    try:
        statement = sql.strip()
        if statement.endswith(";"):
            statement = statement[:-1]
        try:
            validation_conn.execute("EXPLAIN QUERY PLAN " + statement)
        except sqlite3.Error as exc:
            raise ParseError(f"SQLite 语法/列校验失败: {exc}") from exc
    finally:
        if close_validation:
            validation_conn.close()

    return ParsedQuery(
        query_id=query_id,
        sql=sql,
        schema=schema,
        relations=tuple(relations),
        select_items=select_items,
        where_conjuncts=where_conjuncts,
        group_by=group_by,
        having_text=having_text,
        order_by=order_by,
        limit_text=limit_text,
        select_distinct=select_distinct,
        aggregate_functions=aggregate_functions,
        select_refs=select_refs,
        where_refs=where_refs,
        group_refs=group_refs,
        having_refs=having_refs,
        order_refs=order_refs,
        join_refs=join_refs,
    )


def parse_sql_file(path: str | Path, schema: Schema, query_id: str) -> ParsedQuery:
    return parse_query(Path(path).read_text(encoding="utf-8"), schema, query_id)
