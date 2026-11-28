from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .rules import (
    FIELD_ALIASES,
    Between,
    BoolExpr,
    Compare,
    Evaluation,
    Expr,
    InSet,
    NotExpr,
    RuleSet,
    RoutingRule,
    evaluate_expression,
    validate_iso_time,
)


AMOUNT_BUCKETS = (
    {
        "bucket_id": "amount_00000000_00099999",
        "lower_cents": 0,
        "upper_cents": 99_999,
    },
    {
        "bucket_id": "amount_00100000_00499999",
        "lower_cents": 100_000,
        "upper_cents": 499_999,
    },
    {
        "bucket_id": "amount_00500000_00999999",
        "lower_cents": 500_000,
        "upper_cents": 999_999,
    },
    {
        "bucket_id": "amount_01000000_04999999",
        "lower_cents": 1_000_000,
        "upper_cents": 4_999_999,
    },
    {
        "bucket_id": "amount_05000000_09999999",
        "lower_cents": 5_000_000,
        "upper_cents": 9_999_999,
    },
    {
        "bucket_id": "amount_10000000_plus",
        "lower_cents": 10_000_000,
        "upper_cents": None,
    },
)

MESSAGE_FIELDS = (
    "document_id",
    "insurance_type",
    "claim_amount",
    "accident_type",
    "channel",
    "report_time",
)


@dataclass
class RawMessage:
    index: int
    value: Any
    parse_error: str | None = None


@dataclass
class MessageRecord:
    index: int
    message_id: str
    errors: list[dict[str, Any]]
    message: dict[str, Any] | None

    @property
    def valid(self) -> bool:
        return not self.errors


def _message_error(
    code: str, message: str, field: str | None = None
) -> dict[str, Any]:
    result = {"code": code, "message": message}
    if field is not None:
        result["field"] = field
    return result


def _fetch_field(raw: dict[str, Any], field: str) -> tuple[Any, bool]:
    if field in raw:
        return raw[field], True
    for alias, canonical in FIELD_ALIASES.items():
        if canonical == field and alias != field and alias in raw:
            return raw[alias], True
    return None, False


def validate_messages(entries: Iterable[RawMessage | Any]) -> list[MessageRecord]:
    records: list[MessageRecord] = []
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, RawMessage):
            entry = RawMessage(position, entry)
        fallback_id = f"__row_{entry.index:06d}"
        if entry.parse_error:
            records.append(
                MessageRecord(
                    entry.index,
                    fallback_id,
                    [
                        _message_error(
                            "MESSAGE_JSON_ERROR", entry.parse_error
                        )
                    ],
                    None,
                )
            )
            continue
        raw = entry.value
        if not isinstance(raw, dict):
            records.append(
                MessageRecord(
                    entry.index,
                    fallback_id,
                    [
                        _message_error(
                            "MESSAGE_NOT_OBJECT",
                            "消息条目必须是 JSON 对象",
                        )
                    ],
                    None,
                )
            )
            continue

        errors: list[dict[str, Any]] = []
        values: dict[str, Any] = {}
        for field in MESSAGE_FIELDS:
            value, present = _fetch_field(raw, field)
            if not present:
                errors.append(
                    _message_error(
                        "MISSING_FIELD", f"缺少字段 {field}", field
                    )
                )
                continue
            values[field] = value

        document_id = values.get("document_id")
        message_id = (
            document_id
            if isinstance(document_id, str) and document_id
            else fallback_id
        )

        for field in ("document_id", "insurance_type", "accident_type", "channel"):
            if field not in values:
                continue
            value = values[field]
            if not isinstance(value, str):
                errors.append(
                    _message_error(
                        "INVALID_FIELD_TYPE",
                        f"字段 {field} 必须是字符串",
                        field,
                    )
                )
            elif not value:
                errors.append(
                    _message_error(
                        "EMPTY_FIELD", f"字段 {field} 不能为空", field
                    )
                )

        if "claim_amount" in values:
            amount = values["claim_amount"]
            if type(amount) is not int:
                errors.append(
                    _message_error(
                        "INVALID_FIELD_TYPE",
                        "字段 claim_amount 必须是整数分值",
                        "claim_amount",
                    )
                )
            elif amount < 0:
                errors.append(
                    _message_error(
                        "NEGATIVE_AMOUNT",
                        "claim_amount 不能为负数",
                        "claim_amount",
                    )
                )

        if "report_time" in values:
            report_time = values["report_time"]
            if not isinstance(report_time, str):
                errors.append(
                    _message_error(
                        "INVALID_FIELD_TYPE",
                        "字段 report_time 必须是字符串",
                        "report_time",
                    )
                )
            elif not validate_iso_time(report_time):
                errors.append(
                    _message_error(
                        "INVALID_REPORT_TIME",
                        "report_time 必须是合法 ISO-8601 日期时间",
                        "report_time",
                    )
                )

        if errors:
            records.append(
                MessageRecord(entry.index, message_id, errors, None)
            )
            continue
        message = {field: values[field] for field in MESSAGE_FIELDS}
        records.append(
            MessageRecord(entry.index, message_id, [], message)
        )
    return records


@dataclass(frozen=True)
class RuleDomain:
    insurance: frozenset[str] | None = None
    channel: frozenset[str] | None = None
    amount_lower: int | None = None
    amount_upper: int | None = None
    possible: bool = True


ALL_DOMAIN = RuleDomain()
IMPOSSIBLE_DOMAIN = RuleDomain(
    insurance=frozenset(),
    channel=frozenset(),
    possible=False,
)


def _intersect_enum(
    left: frozenset[str] | None, right: frozenset[str] | None
) -> frozenset[str] | None:
    if left is None:
        return right
    if right is None:
        return left
    return left & right


def _union_enum(
    left: frozenset[str] | None, right: frozenset[str] | None
) -> frozenset[str] | None:
    if left is None or right is None:
        return None
    return left | right


def _and_domain(left: RuleDomain, right: RuleDomain) -> RuleDomain:
    if not left.possible or not right.possible:
        return IMPOSSIBLE_DOMAIN
    lower_values = [
        value
        for value in (left.amount_lower, right.amount_lower)
        if value is not None
    ]
    upper_values = [
        value
        for value in (left.amount_upper, right.amount_upper)
        if value is not None
    ]
    lower = max(lower_values) if lower_values else None
    upper = min(upper_values) if upper_values else None
    insurance = _intersect_enum(left.insurance, right.insurance)
    channel = _intersect_enum(left.channel, right.channel)
    possible = True
    if lower is not None and upper is not None and lower > upper:
        possible = False
    if insurance == frozenset():
        possible = False
    if channel == frozenset():
        possible = False
    return RuleDomain(
        insurance=insurance,
        channel=channel,
        amount_lower=lower,
        amount_upper=upper,
        possible=possible,
    )


def _or_domain(left: RuleDomain, right: RuleDomain) -> RuleDomain:
    if not left.possible:
        return right
    if not right.possible:
        return left
    if left.amount_lower is None or right.amount_lower is None:
        lower = None
    else:
        lower = min(left.amount_lower, right.amount_lower)
    if left.amount_upper is None or right.amount_upper is None:
        upper = None
    else:
        upper = max(left.amount_upper, right.amount_upper)
    return RuleDomain(
        insurance=_union_enum(left.insurance, right.insurance),
        channel=_union_enum(left.channel, right.channel),
        amount_lower=lower,
        amount_upper=upper,
        possible=True,
    )


def _amount_domain_for_compare(
    operator: str, value: Any
) -> RuleDomain:
    if type(value) is not int:
        return ALL_DOMAIN
    if operator == "==":
        return RuleDomain(amount_lower=value, amount_upper=value)
    if operator == ">":
        return RuleDomain(amount_lower=value + 1)
    if operator == ">=":
        return RuleDomain(amount_lower=value)
    if operator == "<":
        return RuleDomain(amount_upper=value - 1)
    if operator == "<=":
        return RuleDomain(amount_upper=value)
    return ALL_DOMAIN


def analyse_expression(expression: Expr) -> RuleDomain:
    if isinstance(expression, Compare):
        if expression.field == "insurance_type":
            if expression.operator == "==" and isinstance(expression.value, str):
                return RuleDomain(insurance=frozenset({expression.value}))
            return ALL_DOMAIN
        if expression.field == "channel":
            if expression.operator == "==" and isinstance(expression.value, str):
                return RuleDomain(channel=frozenset({expression.value}))
            return ALL_DOMAIN
        if expression.field == "claim_amount":
            return _amount_domain_for_compare(
                expression.operator, expression.value
            )
        return ALL_DOMAIN
    if isinstance(expression, Between):
        if expression.field == "claim_amount":
            if (
                type(expression.lower) is int
                and type(expression.upper) is int
            ):
                return RuleDomain(
                    amount_lower=expression.lower,
                    amount_upper=expression.upper,
                    possible=expression.lower <= expression.upper,
                )
            return ALL_DOMAIN
        return ALL_DOMAIN
    if isinstance(expression, InSet):
        if expression.negated:
            return ALL_DOMAIN
        values = list(expression.values)
        if expression.field in {"insurance_type", "channel"}:
            strings = {
                value for value in values if isinstance(value, str)
            }
            if len(strings) != len(values):
                return ALL_DOMAIN
            enum = frozenset(strings)
            result = (
                RuleDomain(insurance=enum)
                if expression.field == "insurance_type"
                else RuleDomain(channel=enum)
            )
            if not enum:
                return IMPOSSIBLE_DOMAIN
            return result
        if expression.field == "claim_amount":
            if not values:
                return IMPOSSIBLE_DOMAIN
            if any(type(value) is not int for value in values):
                return ALL_DOMAIN
            return RuleDomain(
                amount_lower=min(values),
                amount_upper=max(values),
            )
        return ALL_DOMAIN
    if isinstance(expression, BoolExpr):
        domains = [analyse_expression(item) for item in expression.operands]
        if expression.operator == "and":
            result = ALL_DOMAIN
            for domain in domains:
                result = _and_domain(result, domain)
            return result
        result = IMPOSSIBLE_DOMAIN
        for domain in domains:
            result = _or_domain(result, domain)
        return result
    if isinstance(expression, NotExpr):
        return ALL_DOMAIN
    return ALL_DOMAIN


def amount_bucket_for(amount: int) -> dict[str, Any]:
    for bucket in AMOUNT_BUCKETS:
        upper = bucket["upper_cents"]
        if upper is None or amount <= upper:
            if amount >= bucket["lower_cents"]:
                return bucket
    return AMOUNT_BUCKETS[-1]


def _bucket_ids_for_domain(domain: RuleDomain) -> list[str]:
    result: list[str] = []
    for bucket in AMOUNT_BUCKETS:
        lower = bucket["lower_cents"]
        upper = bucket["upper_cents"]
        if domain.amount_upper is not None and domain.amount_upper < lower:
            continue
        if upper is not None and domain.amount_lower is not None:
            if domain.amount_lower > upper:
                continue
        result.append(bucket["bucket_id"])
    return result


class ContentIndex:
    def __init__(self, ruleset: RuleSet):
        self.ruleset = ruleset
        self.lookup: dict[tuple[str, str, str], list[str]] = {}
        self.rule_assignments = 0
        self.rule_domains: dict[str, RuleDomain] = {}
        for rule in ruleset.active_rules:
            domain = analyse_expression(rule.expression)
            self.rule_domains[rule.rule_id] = domain
            if not domain.possible:
                continue
            insurance_keys = (
                sorted(domain.insurance)
                if domain.insurance is not None
                else ["*"]
            )
            channel_keys = (
                sorted(domain.channel)
                if domain.channel is not None
                else ["*"]
            )
            bucket_ids = _bucket_ids_for_domain(domain)
            for insurance in insurance_keys:
                for bucket_id in bucket_ids:
                    for channel in channel_keys:
                        key = (insurance, bucket_id, channel)
                        self.lookup.setdefault(key, []).append(rule.rule_id)
                        self.rule_assignments += 1
        for rule_ids in self.lookup.values():
            rule_ids.sort()

    def candidates(self, message: dict[str, Any]) -> list[RoutingRule]:
        bucket = amount_bucket_for(message["claim_amount"])
        bucket_id = bucket["bucket_id"]
        insurance = message["insurance_type"]
        channel = message["channel"]
        rule_ids: set[str] = set()
        for insurance_key in (insurance, "*"):
            for channel_key in (channel, "*"):
                rule_ids.update(
                    self.lookup.get(
                        (insurance_key, bucket_id, channel_key), []
                    )
                )
        rules = [
            self.ruleset.by_id[rule_id]
            for rule_id in rule_ids
            if rule_id in self.ruleset.by_id
            and self.ruleset.by_id[rule_id].enabled
        ]
        return sorted(rules, key=lambda rule: (-rule.priority, rule.rule_id))

    def to_dict(self) -> dict[str, Any]:
        entries = []
        for (insurance, bucket_id, channel), rule_ids in sorted(
            self.lookup.items()
        ):
            entries.append(
                {
                    "insurance_type": insurance,
                    "amount_bucket": bucket_id,
                    "channel": channel,
                    "rule_ids": list(rule_ids),
                }
            )
        return {
            "version": self.ruleset.version,
            "dimensions": {
                "insurance_type": "exact or * wildcard",
                "amount": list(AMOUNT_BUCKETS),
                "channel": "exact or * wildcard",
            },
            "lookup": entries,
            "stats": {
                "bucket_entries": len(entries),
                "rule_bucket_assignments": self.rule_assignments,
                "indexed_rules": len(self.rule_domains),
            },
        }


@dataclass(frozen=True)
class DecisionStep:
    position: int
    rule: RoutingRule
    evaluation: Evaluation
    adjudication: str
    rejection_reason: str | None


@dataclass(frozen=True)
class Decision:
    winner: RoutingRule | None
    winner_position: int | None
    steps: tuple[DecisionStep, ...]
    true_rule_ids: tuple[str, ...]


def decide(rules: Iterable[RoutingRule], message: dict[str, Any]) -> Decision:
    ordered = sorted(
        rules, key=lambda rule: (-rule.priority, rule.rule_id)
    )
    evaluations: list[tuple[RoutingRule, Evaluation]] = []
    winner: RoutingRule | None = None
    winner_position: int | None = None
    true_rule_ids: list[str] = []
    for position, rule in enumerate(ordered, start=1):
        evaluation = evaluate_expression(rule.expression, message)
        evaluations.append((rule, evaluation))
        if evaluation.value:
            true_rule_ids.append(rule.rule_id)
            if winner is None:
                winner = rule
                winner_position = position
    steps: list[DecisionStep] = []
    for position, (rule, evaluation) in enumerate(evaluations, start=1):
        if winner_position == position:
            adjudication = "selected"
            rejection_reason = None
        elif winner_position is not None and position < winner_position:
            adjudication = "rejected_before_winner"
            rejection_reason = "CONDITION_FALSE"
        else:
            adjudication = "skipped_after_winner"
            rejection_reason = "UNIQUE_WINNER_ALREADY_SELECTED"
        steps.append(
            DecisionStep(
                position=position,
                rule=rule,
                evaluation=evaluation,
                adjudication=adjudication,
                rejection_reason=rejection_reason,
            )
        )
    return Decision(
        winner=winner,
        winner_position=winner_position,
        steps=tuple(steps),
        true_rule_ids=tuple(true_rule_ids),
    )


def decision_outcome(
    decision: Decision, fallback_queue: str
) -> dict[str, Any]:
    if decision.winner is None:
        return {
            "rule_id": None,
            "target_queue": fallback_queue,
            "priority": None,
            "unmatched": True,
        }
    return {
        "rule_id": decision.winner.rule_id,
        "target_queue": decision.winner.target_queue,
        "priority": decision.winner.priority,
        "unmatched": False,
    }


def _trace_step(step: DecisionStep, winner: RoutingRule | None) -> dict[str, Any]:
    return {
        "position": step.position,
        "rule_id": step.rule.rule_id,
        "priority": step.rule.priority,
        "target_queue": step.rule.target_queue,
        "condition": step.rule.condition,
        "condition_result": step.evaluation.value,
        "adjudication": step.adjudication,
        "rejection_reason": step.rejection_reason,
        "condition_detail": step.evaluation.failure_detail,
        "leaf_checks": list(step.evaluation.checks),
    }


def build_trace(
    record: MessageRecord,
    ruleset: RuleSet,
    decision: Decision | None,
    fallback_queue: str,
) -> dict[str, Any]:
    if decision is None:
        return {
            "message_index": record.index,
            "message_id": record.message_id,
            "document_id": record.message_id,
            "rule_version": ruleset.version,
            "outcome": "error",
            "winner": None,
            "steps": [],
            "basis_chain": {
                "winner_rule_id": None,
                "conclusion": "MESSAGE_VALIDATION_FAILED",
                "comparisons": [],
            },
            "error_codes": sorted({item["code"] for item in record.errors}),
        }
    winner = decision.winner
    outcome = decision_outcome(decision, fallback_queue)
    steps = [_trace_step(step, winner) for step in decision.steps]
    comparisons: list[dict[str, Any]] = []
    for step in decision.steps:
        if winner is not None and step.rule.rule_id == winner.rule_id:
            continue
        if winner is None:
            relation = "evaluated_and_rejected"
            reason = "CONDITION_FALSE"
        elif step.position < (decision.winner_position or 0):
            relation = "higher_priority_rule_rejected_before_winner"
            reason = "CONDITION_FALSE"
        elif step.rule.priority == winner.priority:
            relation = "skipped_after_winner_same_priority"
            reason = "TIE_BROKEN_BY_RULE_ID"
        else:
            relation = "lower_priority_skipped_after_winner"
            reason = "LOWER_PRIORITY"
        comparisons.append(
            {
                "rule_id": step.rule.rule_id,
                "priority": step.rule.priority,
                "relation": relation,
                "condition_result": step.evaluation.value,
                "reason": reason,
            }
        )
    return {
        "message_index": record.index,
        "message_id": record.message_id,
        "document_id": record.message_id,
        "rule_version": ruleset.version,
        "outcome": "unmatched" if winner is None else "matched",
        "winner": outcome,
        "steps": steps,
        "basis_chain": {
            "winner_rule_id": winner.rule_id if winner else None,
            "winner_priority": winner.priority if winner else None,
            "winner_target_queue": winner.target_queue if winner else None,
            "conclusion": (
                "NO_RULE_MATCHED_FALLBACK_USED"
                if winner is None
                else "FIRST_TRUE_RULE_IN_ADJUDICATION_ORDER"
            ),
            "true_rule_ids": list(decision.true_rule_ids),
            "comparisons": comparisons,
        },
        "error_codes": [],
    }


def _error_result(record: MessageRecord, version: str) -> dict[str, Any]:
    return {
        "message_index": record.index,
        "message_id": record.message_id,
        "document_id": record.message_id,
        "rule_version": version,
        "status": "error",
        "rule_id": None,
        "target_queue": None,
        "priority": None,
        "unmatched": None,
        "index_consistent": None,
        "errors": record.errors,
    }


def route_messages(
    entries: Iterable[RawMessage | Any],
    ruleset: RuleSet,
    fallback_queue: str,
    index: ContentIndex | None = None,
    message_records: list[MessageRecord] | None = None,
) -> dict[str, Any]:
    content_index = index or ContentIndex(ruleset)
    records = (
        message_records
        if message_records is not None
        else validate_messages(entries)
    )
    results: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    for record in records:
        if not record.valid:
            results.append(_error_result(record, ruleset.version))
            traces.append(build_trace(record, ruleset, None, fallback_queue))
            continue
        assert record.message is not None
        full_decision = decide(ruleset.active_rules, record.message)
        indexed_decision = decide(
            content_index.candidates(record.message), record.message
        )
        full_outcome = decision_outcome(full_decision, fallback_queue)
        indexed_outcome = decision_outcome(indexed_decision, fallback_queue)
        consistent = full_outcome == indexed_outcome
        if not consistent:
            mismatches.append(
                {
                    "message_index": record.index,
                    "message_id": record.message_id,
                    "full_scan": full_outcome,
                    "content_index": indexed_outcome,
                }
            )
        result = {
            "message_index": record.index,
            "message_id": record.message_id,
            "document_id": record.message_id,
            "rule_version": ruleset.version,
            "status": "unmatched" if full_outcome["unmatched"] else "matched",
            "rule_id": full_outcome["rule_id"],
            "target_queue": full_outcome["target_queue"],
            "priority": full_outcome["priority"],
            "unmatched": full_outcome["unmatched"],
            "index_consistent": consistent,
            "insurance_type": record.message["insurance_type"],
            "claim_amount": record.message["claim_amount"],
            "errors": [],
        }
        results.append(result)
        traces.append(
            build_trace(record, ruleset, full_decision, fallback_queue)
        )

    traces_by_index = {trace["message_index"]: trace for trace in traces}
    for result in results:
        trace = traces_by_index.get(result["message_index"])
        if trace is None:
            raise RuntimeError("trace missing for routed message")
        if result["status"] == "error":
            continue
        winner = trace["winner"]
        if (
            winner["rule_id"] != result["rule_id"]
            or winner["target_queue"] != result["target_queue"]
        ):
            raise RuntimeError("trace and route result disagree")
        selected = [
            step
            for step in trace["steps"]
            if step["adjudication"] == "selected"
        ]
        expected_winners = 0 if result["status"] == "unmatched" else 1
        if len(selected) != expected_winners:
            raise RuntimeError("message did not produce exactly one winner")

    error_records = [result for result in results if result["status"] == "error"]
    return {
        "records": results,
        "traces": traces,
        "message_records": records,
        "errors": error_records,
        "index_consistency": {
            "rule_version": ruleset.version,
            "checked_messages": len(records) - len(error_records),
            "error_messages_skipped": len(error_records),
            "consistent": not mismatches,
            "mismatches": mismatches,
        },
        "content_index": content_index,
    }


def build_route_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    aggregates: dict[tuple[str, str], dict[str, Any]] = {}
    matched_count = 0
    unmatched_count = 0
    error_count = 0
    routed_amount = 0
    for record in records:
        status = record["status"]
        if status == "error":
            error_count += 1
            continue
        if status == "matched":
            matched_count += 1
        elif status == "unmatched":
            unmatched_count += 1
        else:
            raise ValueError(f"unknown route status: {status}")
        amount = record["claim_amount"]
        if type(amount) is not int or amount < 0:
            raise ValueError("invalid routed amount")
        routed_amount += amount
        key = (record["target_queue"], record["insurance_type"])
        group = aggregates.setdefault(
            key,
            {"message_count": 0, "amount": 0, "unmatched_count": 0},
        )
        group["message_count"] += 1
        group["amount"] += amount
        if record["unmatched"]:
            group["unmatched_count"] += 1

    groups = [
        {
            "target_queue": target_queue,
            "insurance_type": insurance_type,
            "message_count": aggregates[(target_queue, insurance_type)][
                "message_count"
            ],
            "claim_amount_sum_cents": aggregates[
                (target_queue, insurance_type)
            ]["amount"],
            "unmatched_count": aggregates[(target_queue, insurance_type)][
                "unmatched_count"
            ],
        }
        for target_queue, insurance_type in sorted(aggregates)
    ]

    mismatches: list[dict[str, Any]] = []
    recomputed: dict[tuple[str, str], dict[str, int]] = {}
    for record in records:
        if record["status"] == "error":
            continue
        key = (record["target_queue"], record["insurance_type"])
        group = recomputed.setdefault(
            key,
            {"message_count": 0, "amount": 0, "unmatched_count": 0},
        )
        group["message_count"] += 1
        group["amount"] += record["claim_amount"]
        group["unmatched_count"] += 1 if record["unmatched"] else 0
    if recomputed != aggregates:
        mismatches.append(
            {
                "check": "per_group_reconciliation",
                "reported": {
                    f"{queue}|{insurance}": values
                    for (queue, insurance), values in sorted(
                        aggregates.items()
                    )
                },
                "recomputed": {
                    f"{queue}|{insurance}": values
                    for (queue, insurance), values in sorted(
                        recomputed.items()
                    )
                },
            }
        )
    if sum(group["message_count"] for group in groups) != (
        matched_count + unmatched_count
    ):
        mismatches.append(
            {
                "check": "group_message_count",
                "groups": sum(group["message_count"] for group in groups),
                "records": matched_count + unmatched_count,
            }
        )
    if sum(group["claim_amount_sum_cents"] for group in groups) != (
        routed_amount
    ):
        mismatches.append(
            {
                "check": "group_amount_sum",
                "groups": sum(
                    group["claim_amount_sum_cents"] for group in groups
                ),
                "records": routed_amount,
            }
        )
    if sum(group["unmatched_count"] for group in groups) != unmatched_count:
        mismatches.append(
            {
                "check": "group_unmatched_count",
                "groups": sum(
                    group["unmatched_count"] for group in groups
                ),
                "records": unmatched_count,
            }
        )
    input_count = len(records)
    if input_count != matched_count + unmatched_count + error_count:
        mismatches.append(
            {
                "check": "input_partition",
                "input": input_count,
                "partition": matched_count + unmatched_count + error_count,
            }
        )

    return {
        "groups": groups,
        "totals": {
            "input_message_count": input_count,
            "routed_message_count": matched_count + unmatched_count,
            "matched_message_count": matched_count,
            "unmatched_message_count": unmatched_count,
            "error_message_count": error_count,
            "claim_amount_sum_cents": routed_amount,
        },
        "reconciliation": {
            "valid": not mismatches,
            "checks": [
                "every group exactly matches a second record-by-record aggregation",
                "group message_count equals routed records",
                "group claim_amount_sum_cents equals routed record amount sum",
                "group unmatched_count equals unmatched records",
                "input message_count equals routed plus errors",
            ],
            "mismatches": mismatches,
        },
    }


def build_error_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_code: dict[str, dict[str, int]] = {}
    error_messages = 0
    occurrences = 0
    for record in records:
        if record["status"] != "error":
            continue
        error_messages += 1
        codes = {error["code"] for error in record["errors"]}
        occurrences += len(record["errors"])
        for code in codes:
            item = by_code.setdefault(
                code, {"affected_messages": 0, "occurrences": 0}
            )
            item["affected_messages"] += 1
        for error in record["errors"]:
            by_code[error["code"]]["occurrences"] += 1
    return {
        "total_error_messages": error_messages,
        "total_error_occurrences": occurrences,
        "by_code": [
            {
                "code": code,
                "affected_messages": by_code[code]["affected_messages"],
                "occurrences": by_code[code]["occurrences"],
            }
            for code in sorted(by_code)
        ],
    }


def _change_reason(
    message: dict[str, Any],
    old_rule: RoutingRule | None,
    new_rule: RoutingRule | None,
    old_ruleset: RuleSet,
    new_ruleset: RuleSet,
) -> tuple[str, str]:
    if old_rule is None and new_rule is not None:
        return (
            "NEW_RULE_MATCHED",
            "旧版本未命中任何规则，新版本有规则命中",
        )
    if old_rule is not None and new_rule is None:
        new_copy = new_ruleset.by_id.get(old_rule.rule_id)
        if new_copy is None or not new_copy.enabled:
            return (
                "RULE_INVALIDATED",
                f"旧胜出规则 {old_rule.rule_id} 已删除或停用",
            )
        evaluation = evaluate_expression(new_copy.expression, message)
        if not evaluation.value:
            return (
                "CONDITION_NOT_MET",
                f"旧胜出规则 {old_rule.rule_id} 的当前条件不再满足",
            )
        return (
            "RULE_CONDITION_CHANGED",
            "旧胜出规则仍满足，但新版本路由结论发生变化",
        )
    if old_rule is None or new_rule is None:
        return ("UNKNOWN", "无法判定变化原因")

    old_copy = new_ruleset.by_id.get(old_rule.rule_id)
    if old_copy is None or not old_copy.enabled:
        return (
            "RULE_INVALIDATED",
            f"旧胜出规则 {old_rule.rule_id} 已删除或停用",
        )
    old_copy_evaluation = evaluate_expression(old_copy.expression, message)
    if not old_copy_evaluation.value:
        return (
            "CONDITION_NOT_MET",
            f"旧胜出规则 {old_rule.rule_id} 的当前条件不再满足",
        )
    if old_rule.rule_id == new_rule.rule_id:
        return (
            "TARGET_QUEUE_CHANGED",
            f"胜出规则 {new_rule.rule_id} 的目标队列已变更",
        )

    old_rule_in_old = old_ruleset.by_id.get(old_rule.rule_id)
    new_rule_in_old = old_ruleset.by_id.get(new_rule.rule_id)
    new_rule_in_new = new_ruleset.by_id.get(new_rule.rule_id)
    if new_rule_in_old is None or not new_rule_in_old.enabled:
        return (
            "NEW_RULE_MATCHED",
            f"新版本规则 {new_rule.rule_id} 首次成为胜出规则",
        )
    assert old_rule_in_old is not None and new_rule_in_new is not None
    if old_rule_in_old.target_queue != old_copy.target_queue:
        return (
            "TARGET_QUEUE_CHANGED",
            f"旧胜出规则 {old_rule.rule_id} 的目标队列已变更",
        )
    if (
        old_rule_in_old.priority != old_copy.priority
        or new_rule_in_old.priority != new_rule_in_new.priority
    ):
        return (
            "PRIORITY_CHANGED",
            "相关规则优先级发生变动，裁决顺序改变",
        )
    if new_rule_in_old.condition != new_rule_in_new.condition:
        return (
            "RULE_CONDITION_CHANGED",
            f"规则 {new_rule.rule_id} 的条件变更后成为胜出规则",
        )
    if new_rule_in_old.target_queue != new_rule_in_new.target_queue:
        return (
            "TARGET_QUEUE_CHANGED",
            f"规则 {new_rule.rule_id} 的目标队列已变更",
        )
    return (
        "PRIORITY_CHANGED",
        "裁决顺序发生变化",
    )


def build_version_diff(
    old_ruleset: RuleSet | None,
    new_ruleset: RuleSet,
    message_records: list[MessageRecord],
    fallback_queue: str,
) -> dict[str, Any]:
    if old_ruleset is None:
        return {
            "status": "initialized",
            "switched": False,
            "old_version": None,
            "new_version": new_ruleset.version,
            "changes": [],
            "summary": {"changed_messages": 0, "by_reason": []},
        }
    changes: list[dict[str, Any]] = []
    for record in message_records:
        if not record.valid:
            continue
        assert record.message is not None
        old_decision = decide(old_ruleset.active_rules, record.message)
        new_decision = decide(new_ruleset.active_rules, record.message)
        old_outcome = decision_outcome(old_decision, fallback_queue)
        new_outcome = decision_outcome(new_decision, fallback_queue)
        if old_outcome["target_queue"] == new_outcome["target_queue"]:
            continue
        reason, detail = _change_reason(
            record.message,
            old_decision.winner,
            new_decision.winner,
            old_ruleset,
            new_ruleset,
        )
        changes.append(
            {
                "message_index": record.index,
                "message_id": record.message_id,
                "document_id": record.message_id,
                "insurance_type": record.message["insurance_type"],
                "old_queue": old_outcome["target_queue"],
                "new_queue": new_outcome["target_queue"],
                "change_reason": reason,
                "reason_detail": detail,
                "old": old_outcome,
                "new": new_outcome,
            }
        )
    reason_counts: dict[str, int] = {}
    for change in changes:
        reason = change["change_reason"]
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    return {
        "status": "switched",
        "switched": True,
        "old_version": old_ruleset.version,
        "new_version": new_ruleset.version,
        "changes": changes,
        "summary": {
            "changed_messages": len(changes),
            "by_reason": [
                {"reason": reason, "message_count": reason_counts[reason]}
                for reason in sorted(reason_counts)
            ],
        },
    }
