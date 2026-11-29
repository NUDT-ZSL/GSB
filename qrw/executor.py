"""Small deterministic relational-plan evaluator with per-operator accounting."""

from __future__ import annotations

import math
import re
from functools import cmp_to_key

from .data import open_data
from .expr import (
    col_key,
    sql_and,
    sql_compare,
    sql_divide,
    sql_modulo,
    sql_not,
    sql_or,
    sql_truth,
)
from .plan import PlanNode, plan_columns


def _json_value(value):
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    return value


def stable_value_key(value):
    if value is None:
        return (0, 0, "")
    if isinstance(value, bool):
        return (1, int(value), "")
    if isinstance(value, (int, float)):
        return (2, float(value), "")
    return (3, 0, str(value))


def stable_row_key(row, columns):
    return tuple(stable_value_key(row.get(column)) for column in columns)


class PlanExecutor:
    def __init__(self, data_dir):
        self.conn = open_data(data_dir)
        self.conn.row_factory = None
        self.trace = {}

    def close(self):
        self.conn.close()

    def execute(self, plan: PlanNode):
        self.trace = {}
        rows = self._eval(plan, outer_env=None, path="0")
        columns = plan_columns(plan)
        normalized_rows = []
        for row in rows:
            normalized_rows.append({column: _json_value(row.get(column)) for column in columns})
        ordered = sorted(normalized_rows, key=lambda row: stable_row_key(row, columns))
        return {
            "columns": columns,
            "rows": ordered,
            "row_count": len(ordered),
            "accounts": [self.trace[path] for path in sorted(self.trace, key=_trace_sort_key)],
            "summary": self._summary(),
        }

    def _account(self, path, kind):
        if path not in self.trace:
            self.trace[path] = {
                "path": path,
                "kind": kind,
                "invocations": 0,
                "rows_read": 0,
                "rows_in": 0,
                "rows_out": 0,
                "filtered_rows": 0,
                "left_rows": 0,
                "right_rows": 0,
                "join_output": 0,
                "group_count": 0,
            }
        return self.trace[path]

    def _summary(self):
        result = {
            "rows_read": 0,
            "filtered_rows": 0,
            "join_output_rows": 0,
            "aggregate_groups": 0,
        }
        for account in self.trace.values():
            result["rows_read"] += account["rows_read"]
            result["filtered_rows"] += account["filtered_rows"]
            result["join_output_rows"] += account["join_output"]
            result["aggregate_groups"] += account["group_count"]
        return result

    def _eval(self, node: PlanNode, outer_env=None, path="0"):
        kind = node.kind
        if kind == "scan":
            return self._eval_scan(node, path)
        if kind == "single":
            account = self._account(path, kind)
            account["invocations"] += 1
            account["rows_out"] = node.props.get("rows", 1)
            return [{}]
        if kind == "filter":
            return self._eval_filter(node, outer_env, path)
        if kind == "project":
            return self._eval_project(node, outer_env, path)
        if kind == "aggregate":
            return self._eval_aggregate(node, outer_env, path)
        if kind == "join":
            return self._eval_join(node, outer_env, path)
        if kind == "subquery":
            return self._eval_subquery(node, outer_env, path)
        raise ValueError("unsupported plan node: %s" % kind)

    def _eval_scan(self, node, path):
        account = self._account(path, "scan")
        account["invocations"] += 1
        table = node.props["table"]
        columns = list(node.props.get("columns") or [])
        if not columns:
            sql = "SELECT 1 FROM %s" % table
        else:
            sql = "SELECT %s FROM %s" % (", ".join(columns), table)
        rows = []
        for values in self.conn.execute(sql).fetchall():
            if columns:
                rows.append(
                    {
                        "%s.%s" % (table, column): values[index]
                        for index, column in enumerate(columns)
                    }
                )
            else:
                rows.append({})
        account["rows_read"] += len(rows)
        account["rows_out"] += len(rows)
        return rows

    def _eval_filter(self, node, outer_env, path):
        account = self._account(path, "filter")
        account["invocations"] += 1
        rows = self._eval(node.children[0], outer_env=outer_env, path=path + ".0")
        account["rows_in"] += len(rows)
        subqueries = {
            child.props.get("subquery_id"): child
            for child in node.children[1:]
            if child.kind == "subquery"
        }
        output = []
        for row in rows:
            env = self._merge_env(outer_env, row)
            value = self._eval_expr(node.props.get("predicate"), env, subqueries, path)
            if sql_truth(value) is True:
                output.append(row)
        account["rows_out"] += len(output)
        account["filtered_rows"] += len(output)
        return output

    def _eval_project(self, node, outer_env, path):
        account = self._account(path, "project")
        account["invocations"] += 1
        rows = self._eval(node.children[0], outer_env=outer_env, path=path + ".0")
        account["rows_in"] += len(rows)
        items = node.props.get("items", [])
        subqueries = {
            child.props.get("subquery_id"): child
            for child in node.children[1:]
            if child.kind == "subquery"
        }
        projected = []
        for row in rows:
            out = {}
            for item in items:
                out[item["alias"]] = self._eval_expr(
                    item["expr"], row, subqueries, path
                )
            order_env = dict(row)
            order_env.update(out)
            order_keys = [
                self._eval_expr(item["expr"], order_env, subqueries, path)
                for item in (node.props.get("order_by") or [])
            ]
            projected.append((out, order_keys))
        if node.props.get("distinct"):
            seen = set()
            unique = []
            for row, order_keys in projected:
                key = tuple(stable_value_key(row.get(item["alias"])) for item in items)
                if key not in seen:
                    seen.add(key)
                    unique.append((row, order_keys))
            projected = unique

        order_by = node.props.get("order_by") or []
        if order_by:
            projected.sort(
                key=cmp_to_key(
                    lambda left, right: _compare_order_entries(left[1], right[1], order_by)
                )
            )
        projected = [row for row, _order_keys in projected]

        offset = int(node.props.get("offset") or 0)
        limit = node.props.get("limit")
        if offset:
            projected = projected[offset:]
        if limit is not None:
            projected = projected[: int(limit)]
        account["rows_out"] += len(projected)
        return projected

    def _eval_aggregate(self, node, outer_env, path):
        account = self._account(path, "aggregate")
        account["invocations"] += 1
        rows = self._eval(node.children[0], outer_env=outer_env, path=path + ".0")
        account["rows_in"] += len(rows)
        group_by = node.props.get("group_by", [])
        group_keys = node.props.get("group_keys", [])
        specs = node.props.get("aggregates", [])
        groups = {}
        if not group_by:
            groups[()] = list(rows)
        else:
            for row in rows:
                values = tuple(self._eval_expr(expr, row, {}, path) for expr in group_by)
                groups.setdefault(values, []).append(row)
        account["group_count"] += len(groups)
        output = []
        for group_values, group_rows in groups.items():
            result = {}
            for index, value in enumerate(group_values):
                result[group_keys[index]] = value
            for spec in specs:
                result[spec["key"]] = self._aggregate_value(spec, group_rows, path)
            output.append(result)
        account["rows_out"] += len(output)
        return output

    def _aggregate_value(self, spec, rows, path):
        name = spec["func"]
        arg = spec.get("arg")
        distinct = bool(spec.get("distinct"))
        star = bool(spec.get("star"))
        if star or arg is None:
            values = [1 for _ in rows]
        else:
            values = [self._eval_expr(arg, row, {}, path) for row in rows]
        if distinct:
            seen = set()
            distinct_values = []
            for value in values:
                key = (type(value).__name__, value)
                if key not in seen:
                    seen.add(key)
                    distinct_values.append(value)
            values = distinct_values
        if name == "count":
            return len(values) if star else sum(1 for value in values if value is not None)
        non_null = [value for value in values if value is not None]
        if not non_null:
            return None
        if name == "sum":
            return sum(non_null)
        if name == "avg":
            return sum(non_null) / float(len(non_null))
        if name == "min":
            return min(non_null, key=stable_value_key)
        if name == "max":
            return max(non_null, key=stable_value_key)
        raise ValueError("unknown aggregate: %s" % name)

    def _eval_join(self, node, outer_env, path):
        account = self._account(path, "join")
        account["invocations"] += 1
        join_type = str(node.props.get("join_type", "inner")).lower()
        left = self._eval(node.children[0], outer_env=outer_env, path=path + ".0")
        right = self._eval(node.children[1], outer_env=outer_env, path=path + ".1")
        account["left_rows"] += len(left)
        account["right_rows"] += len(right)
        condition = node.props.get("condition")
        null_right = {column: None for column in plan_columns(node.children[1])}
        null_left = {column: None for column in plan_columns(node.children[0])}
        output = []
        matched_right = set()
        for left_row in left:
            matched = False
            for right_index, right_row in enumerate(right):
                env = dict(left_row)
                env.update(right_row)
                value = True if condition is None else self._eval_expr(condition, env, {}, path)
                if sql_truth(value) is True:
                    matched = True
                    matched_right.add(right_index)
                    if join_type not in ("semi", "anti"):
                        merged = dict(left_row)
                        merged.update(right_row)
                        output.append(merged)
                    if join_type == "semi":
                        output.append(left_row)
                        break
            if not matched and join_type in ("left", "full"):
                merged = dict(left_row)
                merged.update(null_right)
                output.append(merged)
            if not matched and join_type == "anti":
                output.append(left_row)
        if join_type in ("right", "full"):
            for right_index, right_row in enumerate(right):
                if right_index not in matched_right:
                    merged = dict(null_left)
                    merged.update(right_row)
                    output.append(merged)
        account["join_output"] += len(output)
        return output

    def _eval_subquery(self, node, outer_env, path):
        account = self._account(path, "subquery")
        account["invocations"] += 1
        rows = self._eval(node.children[0], outer_env=outer_env, path=path + ".0")
        if node.props.get("mode") == "derived" and node.props.get("alias"):
            alias = node.props["alias"]
            rows = [
                {"%s.%s" % (alias, key): value for key, value in row.items()}
                for row in rows
            ]
        account["rows_out"] += len(rows)
        return rows

    def _merge_env(self, outer_env, row):
        if not outer_env:
            return dict(row)
        env = dict(outer_env)
        env.update(row)
        return env

    def _eval_expr(self, expr, env, subqueries, path):
        if expr is None:
            return True
        kind = expr.kind
        if kind == "lit":
            return expr.value
        if kind == "col":
            return env.get(col_key(expr))
        if kind == "star":
            return None
        if kind == "unary":
            value = self._eval_expr(expr.args[0], env, subqueries, path)
            if expr.value == "not":
                return sql_not(value)
            if value is None:
                return None
            try:
                if expr.value == "-":
                    return -value
                if expr.value == "+":
                    return value
            except TypeError:
                return None
            return None
        if kind == "binary":
            op = expr.value
            left = self._eval_expr(expr.args[0], env, subqueries, path)
            if op == "and":
                if sql_truth(left) is False:
                    return False
                right = self._eval_expr(expr.args[1], env, subqueries, path)
                return sql_and([left, right])
            if op == "or":
                if sql_truth(left) is True:
                    return True
                right = self._eval_expr(expr.args[1], env, subqueries, path)
                return sql_or([left, right])
            right = self._eval_expr(expr.args[1], env, subqueries, path)
            if op == "like":
                if left is None or right is None:
                    return None
                return _sql_like(str(left), str(right))
            if op in ("+", "-", "*", "/", "%", "||"):
                if left is None or right is None:
                    return None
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
                        return str(left) + str(right)
                except (TypeError, ValueError):
                    return None
            return sql_compare(op, left, right)
        if kind == "func":
            args = [self._eval_expr(arg, env, subqueries, path) for arg in expr.args]
            return _eval_scalar_func(expr.value, args)
        if kind == "case":
            index = 0
            base = None
            if (expr.options or {}).get("has_base"):
                base = self._eval_expr(expr.args[index], env, subqueries, path)
                index += 1
            while index + 1 < len(expr.args):
                condition = self._eval_expr(expr.args[index], env, subqueries, path)
                if (expr.options or {}).get("has_base"):
                    match = sql_compare("=", base, condition)
                else:
                    match = condition
                if sql_truth(match) is True:
                    return self._eval_expr(expr.args[index + 1], env, subqueries, path)
                index += 2
            if index < len(expr.args):
                return self._eval_expr(expr.args[index], env, subqueries, path)
            return None
        if kind == "in_list":
            left = self._eval_expr(expr.args[0], env, subqueries, path)
            if left is None:
                return None
            saw_null = False
            found = False
            for arg in expr.args[1:]:
                value = self._eval_expr(arg, env, subqueries, path)
                if value is None:
                    saw_null = True
                elif value == left:
                    found = True
                    break
            result = True if found else (None if saw_null else False)
            return sql_not(result) if (expr.options or {}).get("negated") else result
        if kind == "in_subquery":
            left = self._eval_expr(expr.args[0], env, subqueries, path)
            subquery = subqueries.get((expr.options or {}).get("subquery_id"))
            if subquery is None:
                return None
            rows = self._eval(subquery, outer_env=env, path=path + ".subquery")
            columns = plan_columns(subquery)
            value_key = columns[0] if columns else None
            values = [item.get(value_key) for item in rows]
            if left is None:
                return None
            saw_null = False
            found = False
            for value in values:
                if value is None:
                    saw_null = True
                elif value == left:
                    found = True
                    break
            result = True if found else (None if saw_null else False)
            return sql_not(result) if (expr.options or {}).get("negated") else result
        if kind == "between":
            value = self._eval_expr(expr.args[0], env, subqueries, path)
            low = self._eval_expr(expr.args[1], env, subqueries, path)
            high = self._eval_expr(expr.args[2], env, subqueries, path)
            if value is None or low is None or high is None:
                result = None
            else:
                result = sql_compare(">=", value, low) and sql_compare("<=", value, high)
            return sql_not(result) if (expr.options or {}).get("negated") else result
        if kind == "isnull":
            value = self._eval_expr(expr.args[0], env, subqueries, path)
            result = value is None
            return (not result) if (expr.options or {}).get("negated") else result
        if kind == "exists":
            subquery = subqueries.get(expr.value)
            if subquery is None:
                return False
            rows = self._eval(subquery, outer_env=env, path=path + ".subquery")
            result = bool(rows)
            return (not result) if (expr.options or {}).get("negated") else result
        if kind == "cast":
            value = self._eval_expr(expr.args[0], env, subqueries, path)
            if value is None:
                return None
            target = str(expr.value).lower()
            try:
                if target in ("int", "integer"):
                    return int(value)
                if target in ("real", "float", "double", "numeric"):
                    return float(value)
                if target in ("text", "varchar", "char"):
                    return str(value)
            except (TypeError, ValueError):
                return None
            return value
        if kind == "subquery_ref":
            subquery = subqueries.get(expr.value)
            if subquery is None:
                return None
            rows = self._eval(subquery, outer_env=env, path=path + ".subquery")
            if not rows:
                return None
            columns = plan_columns(subquery)
            return rows[0].get(columns[0]) if columns else None
        return None


def _eval_scalar_func(name, args):
    name = str(name).lower()
    if name == "coalesce":
        for value in args:
            if value is not None:
                return value
        return None
    if name == "ifnull":
        return args[0] if args and args[0] is not None else (args[1] if len(args) > 1 else None)
    if name == "nullif":
        if len(args) < 2:
            return None
        return None if args[0] == args[1] else args[0]
    if name == "lower":
        return None if not args or args[0] is None else str(args[0]).lower()
    if name == "upper":
        return None if not args or args[0] is None else str(args[0]).upper()
    if name == "length":
        return None if not args or args[0] is None else len(str(args[0]))
    if name == "abs":
        return None if not args or args[0] is None else abs(args[0])
    if name == "round":
        if not args or args[0] is None:
            return None
        digits = int(args[1]) if len(args) > 1 and args[1] is not None else 0
        scale = 10 ** digits
        value = args[0]
        if value >= 0:
            return math.floor(value * scale + 0.5) / scale
        return math.ceil(value * scale - 0.5) / scale
    if name == "substr" or name == "substring":
        if not args or args[0] is None:
            return None
        text = str(args[0])
        start = int(args[1]) if len(args) > 1 and args[1] is not None else 1
        if start > 0:
            start -= 1
        elif start < 0:
            start = len(text) + start
        else:
            start = 0
        if len(args) > 2 and args[2] is not None:
            return text[start : start + int(args[2])]
        return text[start:]
    if name in ("min", "max"):
        values = [value for value in args if value is not None]
        if not values:
            return None
        chooser = min if name == "min" else max
        return chooser(values, key=stable_value_key)
    if name == "date":
        return None if not args or args[0] is None else str(args[0])[:10]
    if name == "datetime":
        return None if not args or args[0] is None else str(args[0])
    raise ValueError("unsupported scalar function: %s" % name)


def _sql_like(value, pattern):
    pieces = []
    for char in pattern:
        if char == "%":
            pieces.append(".*")
        elif char == "_":
            pieces.append(".")
        else:
            pieces.append(re.escape(char))
    return re.fullmatch("".join(pieces), value, flags=re.IGNORECASE | re.DOTALL) is not None


def _compare_order_entries(left, right, order_by):
    for left_value, right_value, item in zip(left, right, order_by):
        nulls_first = item.get("nulls") == "first"
        if left_value is None or right_value is None:
            if left_value is None and right_value is None:
                continue
            if left_value is None:
                return -1 if nulls_first else 1
            return 1 if nulls_first else -1
        left_key = stable_value_key(left_value)
        right_key = stable_value_key(right_value)
        if left_key < right_key:
            comparison = -1
        elif left_key > right_key:
            comparison = 1
        else:
            comparison = 0
        if comparison and item.get("direction") == "desc":
            comparison = -comparison
        if comparison:
            return comparison
    return 0


def _trace_sort_key(path):
    result = []
    for part in path.split("."):
        if part.isdigit():
            result.append((0, int(part), ""))
        else:
            result.append((1, 0, part))
    return tuple(result)


def rows_as_lists(result):
    columns = result["columns"]
    return [[row.get(column) for column in columns] for row in result["rows"]]


def compare_results(original, rewritten, display_limit=100):
    original_rows = rows_as_lists(original)
    rewritten_rows = rows_as_lists(rewritten)
    mismatch = None
    max_common = max(len(original_rows), len(rewritten_rows))
    for index in range(max_common):
        left = original_rows[index] if index < len(original_rows) else None
        right = rewritten_rows[index] if index < len(rewritten_rows) else None
        if left != right:
            mismatch = {
                "row_index": index + 1,
                "original": left,
                "rewritten": right,
            }
            break
    truncated = len(original_rows) > display_limit or len(rewritten_rows) > display_limit
    original_end = min(len(original_rows), display_limit)
    rewritten_end = min(len(rewritten_rows), display_limit)
    return {
        "match": mismatch is None,
        "columns": original["columns"],
        "original_row_count": len(original_rows),
        "rewritten_row_count": len(rewritten_rows),
        "first_difference": mismatch,
        "first_difference_operator": "root/project" if mismatch else None,
        "display_limit": display_limit,
        "truncated": truncated,
        "displayed_row_count": min(len(original_rows), display_limit),
        "display_range": {
            "original": [1 if original_end else 0, original_end],
            "rewritten": [1 if rewritten_end else 0, rewritten_end],
        },
        "original_rows": original_rows[:display_limit],
        "rewritten_rows": rewritten_rows[:display_limit],
    }

