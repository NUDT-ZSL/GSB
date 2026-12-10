#!/usr/bin/env python3
"""Independent whole-batch reference evaluator for NightPatrol."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

FIELD_ALIASES = {
    "brightness": ("brightness", "brightness_value", "brightness_mag", "luminance", "magnitude", "亮度"),
    "azimuth": ("azimuth", "az", "azimuth_deg", "bearing", "direction", "方位", "方位角"),
    "altitude": ("altitude", "alt", "elevation", "height", "altitude_m", "高度", "海拔", "仰角"),
    "time": ("time_minute", "timeMinutes", "time_value", "time", "time_of_day", "timeOfDay",
             "period", "slot", "hour", "时段", "时间"),
    "marker": ("marker", "marker_bits", "mark_bits", "mark_bit", "markers", "flags", "flag",
               "markerMask", "marker_mask", "标记位", "标记"),
}


class ExpressionError(ValueError):
    pass


def parse_clock_minutes(value: str) -> float:
    text = value.strip()
    if ":" not in text:
        return float(text) * 60.0
    parts = text.split(":")
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 and parts[1] else 0
    second = int(parts[2]) if len(parts) > 2 and parts[2] else 0
    return hour * 60.0 + minute + second / 60.0


def tokenize(source: str) -> list[tuple[str, str, int]]:
    tokens: list[tuple[str, str, int]] = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch.isspace() or ch == "\u3000":
            i += 1
            continue
        start = i
        if ch in "\"'":
            quote, i, value = ch, i + 1, []
            while i < n and source[i] != quote:
                if source[i] == "\\" and i + 1 < n:
                    escaped = source[i + 1]
                    value.append({"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'",
                                  "\\": "\\"}.get(escaped, escaped))
                    i += 2
                else:
                    value.append(source[i])
                    i += 1
            if i >= n:
                raise ExpressionError("unterminated string")
            tokens.append(("S", "".join(value), start))
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            while i < n and (source[i].isdigit() or source[i] == "."):
                i += 1
            if i < n and source[i] in "eE":
                i += 1
                if i < n and source[i] in "+-":
                    i += 1
                while i < n and source[i].isdigit():
                    i += 1
            tokens.append(("N", source[start:i], start))
            continue
        if ch.isalpha() or ch == "_" or ord(ch) >= 128:
            while i < n:
                current = source[i]
                if current.isalnum() or current == "_":
                    i += 1
                elif ord(current) >= 128:
                    if current in "与且或非" and i > start:
                        break
                    i += 1
                else:
                    break
            tokens.append(("W", source[start:i], start))
            continue
        two = source[i:i + 2]
        if two in ("&&", "||", ">=", "<=", "==", "!="):
            tokens.append(("O", two, start))
            i += 2
            continue
        three = source[i:i + 3]
        unicode_map = {"\u2208": ("O", "IN"), "\u2265": ("O", ">="), "\u2264": ("O", "<="),
                       "\u2260": ("O", "!="), "\u2227": ("W", "AND"), "\u2228": ("W", "OR")}
        if three in unicode_map:
            kind, text = unicode_map[three]
            tokens.append((kind, text, start))
            i += 3
            continue
        if source[i:i + 2] == "\u00ac":
            tokens.append(("W", "NOT", start))
            i += 2
            continue
        tokens.append(("O", ch, start))
        i += 1
    tokens.append(("E", "", n))
    return tokens


def _is_and(token: tuple[str, str, int]) -> bool:
    kind, text, _ = token
    return (kind == "W" and text.upper() == "AND") or text in ("与", "且") or (kind == "O" and text == "&&")


def _is_or(token: tuple[str, str, int]) -> bool:
    kind, text, _ = token
    return (kind == "W" and text.upper() == "OR") or text == "或" or (kind == "O" and text == "||")


def _is_not(token: tuple[str, str, int]) -> bool:
    kind, text, _ = token
    return (kind == "W" and text.upper() == "NOT") or text == "非" or (kind == "O" and text == "!")


def _is_comparator(token: tuple[str, str, int]) -> bool:
    kind, text, _ = token
    return (kind == "O" and text in (">=", ">", "<=", "<", "==", "=", "!=")) or (
        kind == "W" and text.upper() in ("GE", "GT", "LE", "LT", "EQ", "NE"))


def _map_field(word: str) -> str:
    for field, aliases in FIELD_ALIASES.items():
        if word in aliases or word.upper() in {a.upper() for a in aliases if a.isascii()}:
            return field
    raise ExpressionError(f"unknown target field: {word}")


def _map_comparator(token: tuple[str, str, int]) -> str:
    text = token[1]
    mapping = {">=": "ge", ">": "gt", "<=": "le", "<": "lt", "==": "eq", "=": "eq",
               "!=": "ne", "GE": "ge", "GT": "gt", "LE": "le", "LT": "lt", "EQ": "eq", "NE": "ne"}
    op = mapping.get(text) or mapping.get(text.upper())
    if not op:
        raise ExpressionError(f"unsupported comparator: {text}")
    return op


class Parser:
    def __init__(self, source: str):
        self.source = source
        self.tokens = tokenize(source)
        self.pos = 0

    def current(self) -> tuple[str, str, int]:
        return self.tokens[min(self.pos, len(self.tokens) - 1)]

    def advance(self) -> tuple[str, str, int]:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def accept(self, kind: str, text: str | None = None) -> bool:
        token = self.current()
        if token[0] == kind and (text is None or token[1] == text):
            self.pos += 1
            return True
        return False

    def parse(self) -> Any:
        root = self.parse_or()
        if self.current()[0] != "E":
            raise ExpressionError(f"unexpected trailing token: {self.current()[1]}")
        return root

    def parse_or(self) -> Any:
        left = self.parse_and()
        while _is_or(self.current()):
            self.advance()
            left = ("or", left, self.parse_and())
        return left

    def parse_and(self) -> Any:
        left = self.parse_not()
        while _is_and(self.current()):
            self.advance()
            left = ("and", left, self.parse_not())
        return left

    def parse_not(self) -> Any:
        if _is_not(self.current()):
            self.advance()
            return ("not", self.parse_not())
        return self.parse_primary()

    def parse_primary(self) -> Any:
        token = self.current()
        if token[0] == "O" and token[1] == "(":
            self.advance()
            value = self.parse_or()
            if not (self.current()[0] == "O" and self.current()[1] == ")"):
                raise ExpressionError("missing closing parenthesis")
            self.advance()
            if _is_comparator(self.current()):
                op = _map_comparator(self.advance())
                expected = self.parse_constant("marker")
                if value[0] != "atom" or value[1].get("kind") != "bit":
                    raise ExpressionError("comparison after parenthesized expression unsupported")
                atom = value[1]
                atom["kind"] = "comparison"
                atom["op"] = op
                atom["value"] = expected
            return value
        kind, text, _ = token
        if (kind == "W" and text.upper() == "TRUE") or text == "真":
            self.advance()
            return ("const", True)
        if (kind == "W" and text.upper() == "FALSE") or text == "假":
            self.advance()
            return ("const", False)
        if kind == "N" and text in ("0", "1"):
            self.advance()
            return ("const", text == "1")
        if kind == "W" or (kind == "O" and text == "IN"):
            return self.parse_atom()
        raise ExpressionError(f"unexpected token: {text}")

    def parse_constant(self, field: str) -> float:
        if self.current()[0] == "O" and self.current()[1] in "+-":
            negative = self.current()[1] == "-"
            self.advance()
            value = self.parse_constant(field)
            return -value if negative else value
        token = self.current()
        if token[0] == "N":
            self.advance()
            return float(token[1])
        if token[0] == "S":
            self.advance()
            return parse_clock_minutes(token[1]) if field == "time" else float(token[1])
        if token[0] == "W" and token[1].upper() == "TRUE":
            self.advance()
            return 1.0
        if token[0] == "W" and token[1].upper() == "FALSE":
            self.advance()
            return 0.0
        raise ExpressionError("expected constant")

    def parse_atom(self) -> Any:
        field_token = self.advance()
        field = _map_field(field_token[1])
        if self.current()[0] == "W" and self.current()[1].upper() == "BETWEEN":
            self.advance()
            low = self.parse_constant(field)
            if not _is_and(self.current()):
                raise ExpressionError("BETWEEN requires AND")
            self.advance()
            high = self.parse_constant(field)
            return ("atom", {"kind": "interval", "field": field, "low": low, "high": high,
                             "circular": field in ("azimuth", "time") and low > high})
        if (self.current()[0] == "W" and self.current()[1].upper() == "IN") or (
                self.current()[0] == "O" and self.current()[1] == "IN"):
            self.advance()
            if not (self.current()[0] == "O" and self.current()[1] in "[("):
                raise ExpressionError("IN requires interval")
            self.advance()
            low = self.parse_constant(field)
            if not self.accept("O", ","):
                raise ExpressionError("IN requires comma")
            high = self.parse_constant(field)
            if not (self.accept("O", "]") or self.accept("O", ")")):
                raise ExpressionError("IN interval not closed")
            return ("atom", {"kind": "interval", "field": field, "low": low, "high": high,
                             "circular": field in ("azimuth", "time") and low > high})
        if self.current()[0] == "W" and self.current()[1].upper() in ("HAS", "CONTAINS"):
            self.advance()
            mask = int(self.parse_constant("marker"))
            return ("atom", {"kind": "bit", "field": "marker", "mask": mask})
        if self.current()[0] == "O" and self.current()[1] == "&":
            self.advance()
            mask = int(self.parse_constant("marker"))
            if _is_comparator(self.current()):
                op = _map_comparator(self.advance())
                expected = self.parse_constant("marker")
                return ("atom", {"kind": "comparison", "field": "marker", "op": op,
                                 "value": expected, "mask": mask})
            return ("atom", {"kind": "bit", "field": "marker", "mask": mask})
        if _is_comparator(self.current()):
            op = _map_comparator(self.advance())
            value = self.parse_constant(field)
            return ("atom", {"kind": "comparison", "field": field, "op": op, "value": value})
        return ("atom", {"kind": "truth", "field": field})


def compile_expression(source: str) -> Any:
    return Parser(source).parse()


def _first(target: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for key in aliases:
        if key in target and target[key] is not None:
            return target[key]
    return 0


def target_marker(target: dict[str, Any]) -> int:
    value = _first(target, FIELD_ALIASES["marker"])
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value) & 0xFFFFFFFF
    if isinstance(value, str):
        try:
            return int(value, 0) & 0xFFFFFFFF
        except ValueError:
            return 0
    if isinstance(value, list):
        mask = 0
        for item in value:
            if isinstance(item, bool) and item:
                mask |= 1
            elif isinstance(item, (int, float)):
                mask |= 1 << (int(item) & 31)
            elif isinstance(item, str):
                try:
                    mask |= 1 << (int(item) & 31)
                except ValueError:
                    pass
        return mask
    return 0


def target_field_value(target: dict[str, Any], field: str) -> float:
    if field == "marker":
        return float(target_marker(target))
    if field == "time":
        for key in FIELD_ALIASES["time"]:
            if key in target and target[key] is not None:
                value = target[key]
                return parse_clock_minutes(value) if isinstance(value, str) else float(value)
        return 0.0
    result = float(_first(target, FIELD_ALIASES[field]))
    return result % 360.0 if field == "azimuth" and (result < 0 or result >= 360) else result


def compare_values(actual: float, op: str, expected: float) -> bool:
    return {"ge": actual >= expected, "gt": actual > expected, "le": actual <= expected,
            "lt": actual < expected, "eq": actual == expected, "ne": actual != expected}[op]


def evaluate_atom(atom: dict[str, Any], target: dict[str, Any]) -> bool:
    kind, field = atom["kind"], atom["field"]
    if kind == "comparison":
        if field == "marker" and atom.get("mask"):
            actual = float(target_marker(target) & int(atom["mask"]))
        else:
            actual = target_field_value(target, field)
        return compare_values(actual, atom["op"], float(atom["value"]))
    if kind == "interval":
        actual = target_field_value(target, field)
        return (actual >= atom["low"] or actual <= atom["high"]) if atom.get("circular") else (
            atom["low"] <= actual <= atom["high"])
    if kind == "bit":
        return (target_marker(target) & int(atom["mask"])) != 0
    if kind == "truth":
        return target_field_value(target, field) != 0.0
    raise ExpressionError(f"unknown atom kind: {kind}")


def evaluate_ast(node: Any, target: dict[str, Any]) -> bool:
    kind = node[0]
    if kind == "const":
        return bool(node[1])
    if kind == "atom":
        return evaluate_atom(node[1], target)
    if kind == "not":
        return not evaluate_ast(node[1], target)
    if kind == "and":
        return evaluate_ast(node[1], target) and evaluate_ast(node[2], target)
    if kind == "or":
        return evaluate_ast(node[1], target) or evaluate_ast(node[2], target)
    raise ExpressionError(f"unknown AST node: {kind}")


def target_id(target: dict[str, Any], index: int) -> str:
    value = _first(target, ("id", "target_id", "targetId", "object_id", "name", "target", "目标标识"))
    return str(value if target.get("id") is not None or not isinstance(value, int) or value != 0
               else f"T-{index}")


def view_id(view: dict[str, Any], index: int) -> str:
    value = _first(view, ("id", "view_id", "viewId", "field_id", "fieldId", "name", "视场标识"))
    return str(value if view.get("id") is not None or not isinstance(value, int) or value != 0
               else f"V-{index}")


def evaluate_batch(batch: dict[str, Any]) -> dict[str, Any]:
    targets = batch.get("targets") or batch.get("records") or batch.get("observations") or []
    views = batch.get("views") or batch.get("view_fields") or batch.get("fields") or []
    compiled = [compile_expression(view.get("expression") or view.get("expr") or
                                    view.get("formula") or view.get("predicate")) for view in views]
    matrix = [[evaluate_ast(program, target) for program in compiled] for target in targets]
    target_outputs = [{"target_index": i, "target_id": target_id(target, i), "results": row}
                      for i, (target, row) in enumerate(zip(targets, matrix))]
    view_outputs = []
    for v, view in enumerate(views):
        hits = [i for i in range(len(targets)) if matrix[i][v]]
        view_outputs.append({"view_index": v, "view_id": view_id(view, v), "hit_count": len(hits),
                            "hit_target_indices": hits,
                            "hit_target_ids": [target_id(targets[i], i) for i in hits]})
    return {"schema": "nightpatrol-oracle-result/v1", "batch_id": batch.get("batch_id", "BATCH"),
            "target_count": len(targets), "view_count": len(views),
            "targets": target_outputs, "views": view_outputs}


def reference_document(batch: dict[str, Any]) -> dict[str, Any]:
    result = evaluate_batch(batch)
    return {"schema": "nightpatrol-reference/v1",
            "reference_kind": "independent-whole-batch-python-oracle",
            "batch_id": result["batch_id"], "semantic_batch": batch,
            "judgments": {"target_results": [target["results"] for target in result["targets"]],
                          "views": result["views"]}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent NightPatrol reference evaluator")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("evaluate", "reference"):
        command = sub.add_parser(name)
        command.add_argument("--input", required=True)
        command.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    batch = json.loads(Path(args.input).read_text(encoding="utf-8"))
    document = evaluate_batch(batch) if args.command == "evaluate" else reference_document(batch)
    Path(args.output).write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    print(f"oracle {args.command}: targets={document['target_count']} views={document['view_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
