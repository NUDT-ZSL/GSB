"""Business-cascade declarations and deterministic plan construction."""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Any

from .schema import Schema, SchemaError, canonical_json


class CascadeError(ValueError):
    """Raised for an invalid cascade declaration or unresolved template."""


@dataclass(frozen=True)
class CascadeStep:
    id: str
    target_table: str
    operation: str
    match: dict[str, Any]
    set_values: dict[str, Any]
    via: dict[str, Any] | None
    depends_on: tuple[str, ...]
    declaration_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target_table": self.target_table,
            "operation": self.operation,
            "match": dict(self.match),
            "set": dict(self.set_values),
            "via": self.via,
            "depends_on": list(self.depends_on),
        }


@dataclass(frozen=True)
class CascadeRule:
    id: str
    event: str
    root_table: str
    description: str
    steps: tuple[CascadeStep, ...]
    declaration_index: int

    def ordered_steps(self) -> tuple[list[CascadeStep], list[str]]:
        by_id = {step.id: step for step in self.steps}
        indegree = {step.id: 0 for step in self.steps}
        outgoing: dict[str, list[str]] = {step.id: [] for step in self.steps}
        for step in self.steps:
            for dependency in step.depends_on:
                if dependency not in by_id:
                    raise CascadeError(
                        f"{self.id}.{step.id}: depends_on unknown step {dependency!r}"
                    )
                outgoing[dependency].append(step.id)
                indegree[step.id] += 1
        priority = {step.id: step.declaration_index for step in self.steps}
        ready = [
            step_id for step_id, degree in indegree.items() if degree == 0
        ]
        heapq.heapify(ready)
        ordered_ids: list[str] = []
        while ready:
            step_id = heapq.heappop(ready)
            ordered_ids.append(step_id)
            for successor in outgoing[step_id]:
                indegree[successor] -= 1
                if indegree[successor] == 0:
                    heapq.heappush(ready, successor)
        notes: list[str] = []
        if len(ordered_ids) != len(self.steps):
            notes.append(
                f"{self.id}: dependency cycle among cascade steps; "
                "declaration order is used and the transaction guard prevents repeats."
            )
            ordered_ids = [step.id for step in self.steps]
        return [by_id[step_id] for step_id in ordered_ids], notes

    def to_plan_dict(self, schema: Schema) -> dict[str, Any]:
        ordered, notes = self.ordered_steps()
        step_payloads: list[dict[str, Any]] = []
        topology_ranks: list[int] = []
        for step in ordered:
            via_table = step.via.get("table") if step.via else None
            reachable = via_table in (step.target_table, None)
            if via_table:
                reachable = via_table in schema.tables and step.target_table in schema.tables
            topology_ranks.append(schema.graph.table_rank.get(step.target_table, -1))
            step_payloads.append(
                {
                    **step.to_dict(),
                    "graph_reachable": reachable,
                    "topological_rank": schema.graph.table_rank.get(step.target_table),
                    "source_operation": {
                        "event": self.event,
                        "root_table": self.root_table,
                        "step": step.id,
                    },
                }
            )
        explanation = (
            f"Trigger {self.event}: the root row is mutated first, then steps run in "
            f"the order {[step.id for step in ordered]}. Each (rule, step, table, pk) "
            "is written at most once in a transaction."
        )
        return {
            "id": self.id,
            "event": self.event,
            "root_table": self.root_table,
            "description": self.description,
            "ordered_steps": step_payloads,
            "order_explanation": explanation,
            "topology_ranks": topology_ranks,
            "topology_respected": topology_ranks == sorted(topology_ranks),
            "plan_notes": notes,
        }


@dataclass
class CascadeCatalog:
    rules: tuple[CascadeRule, ...]

    def for_event(self, event_type: str) -> list[CascadeRule]:
        return [rule for rule in self.rules if rule.event == event_type]

    def to_dict(self, schema: Schema) -> dict[str, Any]:
        return {
            "rules": [rule.to_plan_dict(schema) for rule in self.rules],
            "guard": {
                "key": "(rule_id, step_id, table, primary_key)",
                "scope": "transaction",
                "behavior": "first write wins; later cascade touches are recorded as deduplicated",
            },
        }


def _parse_step(raw: Any, *, rule_id: str, index: int, schema: Schema) -> CascadeStep:
    if not isinstance(raw, dict):
        raise CascadeError(f"{rule_id}: cascade step #{index + 1} must be an object")
    step_id = str(raw.get("id", f"step-{index + 1}")).strip()
    if not step_id:
        raise CascadeError(f"{rule_id}: cascade step #{index + 1} has no id")
    target = str(raw.get("target", raw.get("target_table", ""))).strip()
    if target not in schema.tables:
        raise CascadeError(f"{rule_id}.{step_id}: unknown target table {target!r}")
    operation = str(raw.get("operation", "update")).strip().lower()
    if operation not in {"update", "delete"}:
        raise CascadeError(f"{rule_id}.{step_id}: unsupported operation {operation!r}")
    match = raw.get("match", {})
    if not isinstance(match, dict):
        raise CascadeError(f"{rule_id}.{step_id}: match must be an object")
    set_values = raw.get("set", {})
    if not isinstance(set_values, dict):
        raise CascadeError(f"{rule_id}.{step_id}: set must be an object")
    unknown_columns = (set(match) | set(set_values)) - set(schema.table(target).column_names)
    if operation == "update" and unknown_columns:
        raise CascadeError(
            f"{rule_id}.{step_id}: unknown target columns {sorted(unknown_columns)}"
        )
    via = raw.get("via")
    if via is not None:
        if not isinstance(via, dict):
            raise CascadeError(f"{rule_id}.{step_id}: via must be an object")
        via_table = str(via.get("table", "")).strip()
        if via_table not in schema.tables:
            raise CascadeError(f"{rule_id}.{step_id}: unknown via table {via_table!r}")
        if not isinstance(via.get("match", {}), dict):
            raise CascadeError(f"{rule_id}.{step_id}: via.match must be an object")
        if not isinstance(via.get("target_match", {}), dict):
            raise CascadeError(f"{rule_id}.{step_id}: via.target_match must be an object")
        via = {
            "table": via_table,
            "match": dict(via.get("match", {})),
            "target_match": dict(via.get("target_match", {})),
        }
    dependencies = raw.get("depends_on", [])
    if isinstance(dependencies, str):
        dependencies = [dependencies]
    if not isinstance(dependencies, list):
        raise CascadeError(f"{rule_id}.{step_id}: depends_on must be an array")
    return CascadeStep(
        id=step_id,
        target_table=target,
        operation=operation,
        match=dict(match),
        set_values=dict(set_values),
        via=via,
        depends_on=tuple(map(str, dependencies)),
        declaration_index=index,
    )


def load_cascades(document: dict[str, Any], schema: Schema) -> CascadeCatalog:
    if not isinstance(document, dict):
        raise CascadeError("cascade document must be a JSON object")
    raw_rules = document.get("rules", document.get("business_cascades", []))
    if isinstance(raw_rules, dict):
        raw_rules = [
            {"id": rule_id, **rule}
            for rule_id, rule in raw_rules.items()
        ]
    if not isinstance(raw_rules, list):
        raise CascadeError("cascade rules must be an array or object")
    rules: list[CascadeRule] = []
    seen_ids: set[str] = set()
    for index, raw_rule in enumerate(raw_rules):
        if not isinstance(raw_rule, dict):
            raise CascadeError(f"cascade rule #{index + 1} must be an object")
        rule_id = str(raw_rule.get("id", f"rule-{index + 1}")).strip()
        if not rule_id or rule_id in seen_ids:
            raise CascadeError(f"duplicate or empty cascade rule id {rule_id!r}")
        seen_ids.add(rule_id)
        event = str(raw_rule.get("event", "")).strip()
        if not event:
            raise CascadeError(f"{rule_id}: event is required")
        root_table = str(raw_rule.get("root_table", "")).strip()
        if root_table not in schema.tables:
            raise CascadeError(f"{rule_id}: unknown root_table {root_table!r}")
        raw_steps = raw_rule.get("steps", [])
        if not isinstance(raw_steps, list) or not raw_steps:
            raise CascadeError(f"{rule_id}: steps must be a non-empty array")
        steps = [
            _parse_step(raw_step, rule_id=rule_id, index=step_index, schema=schema)
            for step_index, raw_step in enumerate(raw_steps)
        ]
        if len({step.id for step in steps}) != len(steps):
            raise CascadeError(f"{rule_id}: duplicate step ids")
        rules.append(
            CascadeRule(
                id=rule_id,
                event=event,
                root_table=root_table,
                description=str(raw_rule.get("description", "")),
                steps=tuple(steps),
                declaration_index=index,
            )
        )
    return CascadeCatalog(rules=tuple(rules))


def _lookup(path: str, context: dict[str, Any]) -> Any:
    if not path.startswith("$"):
        return path
    cursor: Any = context
    body = path[1:]
    if body.startswith("."):
        body = body[1:]
    for part in body.split("."):
        if not part:
            continue
        if isinstance(cursor, dict) and part in cursor:
            cursor = cursor[part]
        else:
            raise CascadeError(
                f"cannot resolve template {path!r} in context {canonical_json(context)}"
            )
    return cursor


def resolve_value(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        return _lookup(value, context)
    if isinstance(value, list):
        return [resolve_value(item, context) for item in value]
    if isinstance(value, dict):
        return {key: resolve_value(item, context) for key, item in value.items()}
    return value


def resolve_mapping(mapping: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    return {key: resolve_value(value, context) for key, value in mapping.items()}
