#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


TOKEN_RE = re.compile(
    r"""
    \s*
    (?:
        (?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
      | (?P<number>-?\d+)
      | (?P<operator>==|!=|>=|<=|&&|\|\||[()\[\],<>!=])
      | (?P<identifier>[A-Za-z_][A-Za-z0-9_.]*)
    )
    """,
    re.VERBOSE,
)

FIELDS = {
    "document_id",
    "insurance_type",
    "claim_amount",
    "accident_type",
    "channel",
    "report_time",
}

TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?$"
)


class VerificationError(RuntimeError):
    pass


def tokenize(text: str) -> list[tuple[str, Any]]:
    tokens: list[tuple[str, Any]] = []
    position = 0
    while position < len(text):
        match = TOKEN_RE.match(text, position)
        if match is None:
            raise VerificationError(
                f"condition token error at {position}: {text[position:]}"
            )
        position = match.end()
        if match.group("string") is not None:
            tokens.append(("STRING", json.loads(match.group("string"))))
        elif match.group("number") is not None:
            tokens.append(("NUMBER", int(match.group("number"))))
        elif match.group("operator") is not None:
            tokens.append(("OP", match.group("operator")))
        else:
            word = match.group("identifier")
            upper = word.upper()
            if upper in {"AND", "OR", "NOT", "IN", "BETWEEN", "TRUE", "FALSE", "NULL"}:
                tokens.append((upper, word))
            else:
                tokens.append(("IDENTIFIER", word))
    tokens.append(("EOF", None))
    return tokens


class NaiveParser:
    def __init__(self, text: str):
        self.tokens = tokenize(text)
        self.index = 0

    @property
    def current(self) -> tuple[str, Any]:
        return self.tokens[self.index]

    def accept(self, kind: str, value: Any = None) -> bool:
        token = self.current
        if token[0] == kind and (value is None or token[1] == value):
            self.index += 1
            return True
        return False

    def expect(self, kind: str, value: Any = None) -> tuple[str, Any]:
        if not self.accept(kind, value):
            raise VerificationError(
                f"expected {kind} {value!r}, got {self.current!r}"
            )
        return self.tokens[self.index - 1]

    def parse(self) -> Any:
        expression = self.parse_or()
        if self.current[0] != "EOF":
            raise VerificationError(f"trailing token {self.current!r}")
        return expression

    def parse_or(self) -> Any:
        items = [self.parse_and()]
        while self.accept("OR") or self.accept("OP", "||"):
            items.append(self.parse_and())
        return items[0] if len(items) == 1 else ("or", items)

    def parse_and(self) -> Any:
        items = [self.parse_not()]
        while self.accept("AND") or self.accept("OP", "&&"):
            items.append(self.parse_not())
        return items[0] if len(items) == 1 else ("and", items)

    def parse_not(self) -> Any:
        if self.accept("NOT") or self.accept("OP", "!"):
            return ("not", self.parse_not())
        return self.parse_primary()

    def parse_primary(self) -> Any:
        if self.accept("OP", "("):
            expression = self.parse_or()
            self.expect("OP", ")")
            return expression
        token = self.expect("IDENTIFIER")
        field = token[1]
        if field not in FIELDS:
            raise VerificationError(f"unknown field {field}")
        if self.accept("BETWEEN"):
            lower = self.parse_value()
            self.expect("AND")
            upper = self.parse_value()
            return ("between", field, lower, upper)
        if self.accept("IN"):
            return ("in", field, self.parse_set(), False)
        if self.accept("NOT"):
            self.expect("IN")
            return ("in", field, self.parse_set(), True)
        operator = self.current
        if operator[0] != "OP" or operator[1] not in {
            "==",
            "!=",
            ">",
            ">=",
            "<",
            "<=",
            "=",
        }:
            raise VerificationError(f"expected operator, got {operator!r}")
        self.index += 1
        value = self.parse_value()
        return ("compare", field, "==" if operator[1] == "=" else operator[1], value)

    def parse_set(self) -> list[Any]:
        if self.accept("OP", "["):
            closing = "]"
        elif self.accept("OP", "("):
            closing = ")"
        else:
            raise VerificationError("expected set")
        values: list[Any] = []
        if self.accept("OP", closing):
            return values
        while True:
            values.append(self.parse_value())
            if self.accept("OP", closing):
                return values
            self.expect("OP", ",")

    def parse_value(self) -> Any:
        token = self.current
        if token[0] == "STRING" or token[0] == "NUMBER":
            self.index += 1
            return token[1]
        if token[0] == "TRUE":
            self.index += 1
            return True
        if token[0] == "FALSE":
            self.index += 1
            return False
        if token[0] == "NULL":
            self.index += 1
            return None
        raise VerificationError(f"expected literal, got {token!r}")


def parse_condition(text: str) -> Any:
    return NaiveParser(text).parse()


def evaluate(expression: Any, message: dict[str, Any]) -> bool:
    kind = expression[0]
    if kind == "compare":
        _, field, operator, expected = expression
        actual = message[field]
        return {
            "==": lambda: actual == expected,
            "!=": lambda: actual != expected,
            ">": lambda: actual > expected,
            ">=": lambda: actual >= expected,
            "<": lambda: actual < expected,
            "<=": lambda: actual <= expected,
        }[operator]()
    if kind == "between":
        _, field, lower, upper = expression
        return lower <= message[field] <= upper
    if kind == "in":
        _, field, values, negated = expression
        result = message[field] in values
        return not result if negated else result
    if kind == "and":
        return all(evaluate(item, message) for item in expression[1])
    if kind == "or":
        return any(evaluate(item, message) for item in expression[1])
    if kind == "not":
        return not evaluate(expression[1], message)
    raise VerificationError(f"unknown expression kind {kind}")


def load_messages(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        return [
            json.loads(line)
            for line in text.splitlines()
            if line.strip()
        ]
    if isinstance(document, list):
        return document
    if isinstance(document, dict) and isinstance(document.get("messages"), list):
        return document["messages"]
    raise VerificationError("unsupported message stream")


def valid_report_time(value: Any) -> bool:
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def message_is_valid(message: Any) -> bool:
    if not isinstance(message, dict):
        return False
    if set(message) != FIELDS:
        return False
    if not all(
        isinstance(message[field], str) and message[field]
        for field in (
            "document_id",
            "insurance_type",
            "accident_type",
            "channel",
        )
    ):
        return False
    if type(message["claim_amount"]) is not int or message["claim_amount"] < 0:
        return False
    return valid_report_time(message["report_time"])


def load_rules(path: Path, queue_names: set[str]) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    rules = []
    priorities: set[int] = set()
    identifiers: set[str] = set()
    for raw in document["rules"]:
        if raw["rule_id"] in identifiers:
            raise VerificationError(f"duplicate rule id {raw['rule_id']}")
        identifiers.add(raw["rule_id"])
        if type(raw["priority"]) is not int or raw["priority"] <= 0:
            raise VerificationError("priority is not a positive integer")
        if raw["priority"] in priorities:
            raise VerificationError("duplicate priority")
        priorities.add(raw["priority"])
        if raw["target_queue"] not in queue_names:
            raise VerificationError(f"unknown queue {raw['target_queue']}")
        rules.append(
            {
                "rule_id": raw["rule_id"],
                "priority": raw["priority"],
                "target_queue": raw["target_queue"],
                "enabled": raw.get("enabled", True),
                "condition": raw["condition"],
                "expression": parse_condition(raw["condition"]),
            }
        )
    return {
        "version": document["version"],
        "effective_order": document["effective_order"],
        "rules": sorted(
            (rule for rule in rules if rule["enabled"]),
            key=lambda rule: (-rule["priority"], rule["rule_id"]),
        ),
        "by_id": {rule["rule_id"]: rule for rule in rules},
    }


def decide(
    rules: list[dict[str, Any]], message: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[tuple[str, bool]]]:
    evaluations: list[tuple[str, bool]] = []
    winner = None
    for rule in rules:
        result = evaluate(rule["expression"], message)
        evaluations.append((rule["rule_id"], result))
        if result and winner is None:
            winner = rule
    return winner, evaluations


def route(
    ruleset: dict[str, Any],
    messages: list[Any],
    fallback_queue: str,
) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for index, message in enumerate(messages, start=1):
        if not message_is_valid(message):
            result[index] = {
                "status": "error",
                "rule_id": None,
                "target_queue": None,
            }
            continue
        winner, evaluations = decide(ruleset["rules"], message)
        if winner is None:
            result[index] = {
                "status": "unmatched",
                "rule_id": None,
                "target_queue": fallback_queue,
            }
        else:
            result[index] = {
                "status": "matched",
                "rule_id": winner["rule_id"],
                "target_queue": winner["target_queue"],
            }
        result[index]["evaluations"] = evaluations
    return result


def verify_route_results(
    output_dir: Path,
    ruleset: dict[str, Any],
    messages: list[Any],
    fallback_queue: str,
) -> None:
    expected = route(ruleset, messages, fallback_queue)
    results_document = json.loads(
        (output_dir / "route_results.json").read_text(encoding="utf-8")
    )
    results = {
        item["message_index"]: item
        for item in results_document["records"]
    }
    if set(results) != set(expected):
        raise VerificationError("route result message set mismatch")
    for index, expected_result in expected.items():
        actual = results[index]
        for key in ("status", "rule_id", "target_queue"):
            if actual[key] != expected_result[key]:
                raise VerificationError(
                    f"message {index} {key}: "
                    f"{actual[key]!r} != {expected_result[key]!r}"
                )
        if actual["status"] == "error":
            if actual["target_queue"] is not None:
                raise VerificationError(
                    f"message {index} error entered a queue"
                )
            continue
        if actual["index_consistent"] is not True:
            raise VerificationError(
                f"message {index} index path inconsistent"
            )

    traces_document = json.loads(
        (output_dir / "match_traces.json").read_text(encoding="utf-8")
    )
    traces = {
        item["message_index"]: item
        for item in traces_document["records"]
    }
    if set(traces) != set(expected):
        raise VerificationError("trace message set mismatch")
    for index, expected_result in expected.items():
        trace = traces[index]
        if expected_result["status"] == "error":
            if trace["outcome"] != "error" or trace["steps"]:
                raise VerificationError(
                    f"message {index} error trace is not empty"
                )
            continue
        actual_steps = [
            (step["rule_id"], step["condition_result"])
            for step in trace["steps"]
        ]
        if actual_steps != expected_result["evaluations"]:
            raise VerificationError(
                f"message {index} trace evaluation order mismatch"
            )
        selected = [
            step
            for step in trace["steps"]
            if step["adjudication"] == "selected"
        ]
        expected_selected = 0 if expected_result["status"] == "unmatched" else 1
        if len(selected) != expected_selected:
            raise VerificationError(
                f"message {index} selected winner count mismatch"
            )
        if selected:
            if selected[0]["rule_id"] != expected_result["rule_id"]:
                raise VerificationError(
                    f"message {index} trace winner mismatch"
                )
        for step in trace["steps"]:
            if (
                step["adjudication"] != "selected"
                and not step["rejection_reason"]
            ):
                raise VerificationError(
                    f"message {index} rejected rule lacks reason"
                )

    consistency = json.loads(
        (output_dir / "index_consistency.json").read_text(encoding="utf-8")
    )
    if not consistency["consistent"] or consistency["mismatches"]:
        raise VerificationError("index consistency report is not clean")
    if consistency["checked_messages"] != sum(
        1 for item in expected.values() if item["status"] != "error"
    ):
        raise VerificationError("index consistency checked count mismatch")


def verify_summary(
    output_dir: Path,
    messages: list[Any],
    ruleset: dict[str, Any],
    fallback_queue: str,
) -> None:
    expected = route(ruleset, messages, fallback_queue)
    groups: dict[tuple[str, str], dict[str, int]] = {}
    matched = 0
    unmatched = 0
    errors = 0
    amount_sum = 0
    for index, item in enumerate(messages, start=1):
        result = expected[index]
        if result["status"] == "error":
            errors += 1
            continue
        if result["status"] == "matched":
            matched += 1
        else:
            unmatched += 1
        amount = item["claim_amount"]
        amount_sum += amount
        key = (result["target_queue"], item["insurance_type"])
        group = groups.setdefault(
            key, {"count": 0, "amount": 0, "unmatched": 0}
        )
        group["count"] += 1
        group["amount"] += amount
        group["unmatched"] += 1 if result["status"] == "unmatched" else 0

    summary = json.loads(
        (output_dir / "route_summary.json").read_text(encoding="utf-8")
    )
    actual_groups = {
        (group["target_queue"], group["insurance_type"]): {
            "count": group["message_count"],
            "amount": group["claim_amount_sum_cents"],
            "unmatched": group["unmatched_count"],
        }
        for group in summary["groups"]
    }
    if actual_groups != groups:
        raise VerificationError("summary groups do not reconcile")
    expected_totals = {
        "input_message_count": len(messages),
        "routed_message_count": matched + unmatched,
        "matched_message_count": matched,
        "unmatched_message_count": unmatched,
        "error_message_count": errors,
        "claim_amount_sum_cents": amount_sum,
    }
    if summary["totals"] != expected_totals:
        raise VerificationError("summary totals do not reconcile")
    if not summary["reconciliation"]["valid"]:
        raise VerificationError("summary marks itself invalid")


def verify_version_diff(
    output_dir: Path,
    old_ruleset: dict[str, Any],
    new_ruleset: dict[str, Any],
    messages: list[Any],
    fallback_queue: str,
) -> None:
    old_routes = route(old_ruleset, messages, fallback_queue)
    new_routes = route(new_ruleset, messages, fallback_queue)
    expected: list[tuple[int, str, str]] = []
    for index in range(1, len(messages) + 1):
        old = old_routes[index]
        new = new_routes[index]
        if old["status"] == "error" or new["status"] == "error":
            continue
        if old["target_queue"] != new["target_queue"]:
            expected.append(
                (index, old["target_queue"], new["target_queue"])
            )
    diff = json.loads(
        (output_dir / "version_diff.json").read_text(encoding="utf-8")
    )
    actual = [
        (item["message_index"], item["old_queue"], item["new_queue"])
        for item in diff["changes"]
    ]
    if actual != expected:
        raise VerificationError(
            "version diff changes do not match independent replay"
        )
    allowed_reasons = {
        "RULE_INVALIDATED",
        "CONDITION_NOT_MET",
        "PRIORITY_CHANGED",
        "NEW_RULE_MATCHED",
        "TARGET_QUEUE_CHANGED",
        "RULE_CONDITION_CHANGED",
    }
    if any(
        item["change_reason"] not in allowed_reasons
        for item in diff["changes"]
    ):
        raise VerificationError("unknown version diff reason")
    if diff["old_version"] != old_ruleset["version"]:
        raise VerificationError("old version mismatch")
    if diff["new_version"] != new_ruleset["version"]:
        raise VerificationError("new version mismatch")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--messages", required=True, type=Path)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--queues", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--old-rules", type=Path)
    args = parser.parse_args()

    queue_document = json.loads(args.queues.read_text(encoding="utf-8"))
    queue_names = {
        entry if isinstance(entry, str) else entry["name"]
        for entry in queue_document["queues"]
    }
    fallback_queue = queue_document["fallback_queue"]
    if fallback_queue not in queue_names:
        raise VerificationError("fallback queue is not declared")
    messages = load_messages(args.messages)
    ruleset = load_rules(args.rules, queue_names)
    verify_route_results(
        args.output_dir, ruleset, messages, fallback_queue
    )
    verify_summary(
        args.output_dir, messages, ruleset, fallback_queue
    )
    if args.old_rules is not None:
        old_ruleset = load_rules(args.old_rules, queue_names)
        verify_version_diff(
            args.output_dir,
            old_ruleset,
            ruleset,
            messages,
            fallback_queue,
        )
    print(
        f"ACCEPTANCE OK messages={len(messages)} version={ruleset['version']}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerificationError as error:
        print(f"ACCEPTANCE FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)
