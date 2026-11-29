"""Rule trigger evaluation and priority/conflict adjudication."""

from __future__ import annotations

from typing import Any, Iterable


CONTEXT_FIELDS = {
    "turn",
    "move_index",
    "piece",
    "piece_id",
    "from_cell",
    "to_cell",
    "landing",
    "kind",
    "rule",
    "rule_ref",
    "state",
}


def _resolve_field(context: dict, field: str) -> Any:
    current: Any = context
    for token in field.split("."):
        if isinstance(current, dict):
            current = current.get(token)
        else:
            return None
    return current


def _compare(actual: Any, op: str, expected: Any) -> bool:
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return isinstance(expected, (list, tuple, set, str)) and actual in expected
    if op == "not_in":
        return not (isinstance(expected, (list, tuple, set, str)) and actual in expected)
    if op == "truthy":
        return bool(actual) == bool(expected)
    if actual is None:
        return False
    try:
        if op == "gt":
            return actual > expected
        if op == "gte":
            return actual >= expected
        if op == "lt":
            return actual < expected
        if op == "lte":
            return actual <= expected
        if op == "mod_eq":
            return actual % expected == 0
        if op == "between":
            return expected[0] <= actual <= expected[1]
        if op == "contains":
            return expected in actual
    except (TypeError, ZeroDivisionError, IndexError):
        return False
    raise ValueError(f"unsupported trigger operator {op!r}")


def _matches_condition(condition: Any, context: dict) -> bool:
    if isinstance(condition, bool):
        return condition
    if condition is None:
        return True
    if isinstance(condition, list):
        return all(_matches_condition(item, context) for item in condition)
    if not isinstance(condition, dict):
        raise ValueError("trigger condition must be an object, array or boolean")
    if "all" in condition:
        return all(_matches_condition(item, context) for item in condition["all"])
    if "any" in condition:
        return any(_matches_condition(item, context) for item in condition["any"])
    if "not" in condition:
        return not _matches_condition(condition["not"], context)

    if "field" in condition:
        field = condition["field"]
        op = condition.get("op", "eq")
        expected = condition.get("value")
        return _compare(_resolve_field(context, str(field)), str(op), expected)

    shortcuts = [key for key in condition if key in CONTEXT_FIELDS]
    if shortcuts:
        return all(_compare(_resolve_field(context, key), "eq", condition[key]) for key in shortcuts)

    # Empty object is a catch-all trigger, matching the generator's R_BASE card.
    if not condition:
        return True
    raise ValueError(f"unsupported trigger condition keys: {sorted(condition)}")


def matches_trigger(trigger: Any, context: dict) -> bool:
    return _matches_condition(trigger, context)


def _find_cycle_nodes(nodes: Iterable[str], edges: dict[str, set[str]]) -> list[str]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycle_nodes: set[str] = set()

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for target in sorted(edges.get(node, set())):
            if target not in indices:
                strongconnect(target)
                lowlink[node] = min(lowlink[node], lowlink[target])
            elif target in on_stack:
                lowlink[node] = min(lowlink[node], indices[target])
        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                cycle_nodes.update(component)
            elif node in edges.get(node, set()):
                cycle_nodes.add(node)

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)
    return sorted(cycle_nodes)


def adjudicate(triggered_cards: list[dict]) -> dict:
    """Resolve simultaneous rule cards.

    Explicit pairwise conflicts are resolved by higher priority; equal-priority
    conflicts are unresolved.  A card may also declare directional
    ``suppresses`` edges.  Any directed cycle is reported as unresolved.
    """
    triggered = sorted(triggered_cards, key=lambda card: str(card.get("id")))
    by_id = {str(card["id"]): card for card in triggered}
    ids = list(by_id)
    edges: dict[str, set[str]] = {card_id: set() for card_id in ids}
    reasons: dict[tuple[str, str], str] = {}
    equal_priority_conflicts: list[list[str]] = []

    for i, left_id in enumerate(ids):
        left = by_id[left_id]
        left_conflicts = set(str(x) for x in left.get("conflicts", []))
        for right_id in ids[i + 1 :]:
            right = by_id[right_id]
            right_conflicts = set(str(x) for x in right.get("conflicts", []))
            if right_id not in left_conflicts and left_id not in right_conflicts:
                continue
            lp = float(left.get("priority", 0))
            rp = float(right.get("priority", 0))
            if lp > rp:
                edges[left_id].add(right_id)
                reasons[(left_id, right_id)] = "priority_conflict"
            elif rp > lp:
                edges[right_id].add(left_id)
                reasons[(right_id, left_id)] = "priority_conflict"
            else:
                equal_priority_conflicts.append([left_id, right_id])
                edges[left_id].add(right_id)
                edges[right_id].add(left_id)
                reasons[(left_id, right_id)] = "equal_priority_conflict"
                reasons[(right_id, left_id)] = "equal_priority_conflict"

    for card_id, card in by_id.items():
        for target in card.get("suppresses", []):
            target_id = str(target)
            if target_id in by_id:
                edges[card_id].add(target_id)
                reasons[(card_id, target_id)] = "explicit_suppression"

    cycle_nodes = _find_cycle_nodes(ids, edges)
    if cycle_nodes or equal_priority_conflicts:
        return {
            "resolved": False,
            "reason": "equal_priority" if equal_priority_conflicts else "cycle",
            "cycle": cycle_nodes,
            "equal_priority_conflicts": sorted(equal_priority_conflicts),
            "triggered_order": sorted(
                ({"card_id": cid, "priority": by_id[cid].get("priority", 0)} for cid in ids),
                key=lambda item: (-float(item["priority"]), item["card_id"]),
            ),
            "active": [],
            "suppressed": [],
        }

    incoming = {card_id: 0 for card_id in ids}
    for source in ids:
        for target in edges[source]:
            incoming[target] += 1
    active_ids = [card_id for card_id in ids if incoming[card_id] == 0]
    active_ids.sort(key=lambda cid: (-float(by_id[cid].get("priority", 0)), cid))

    reachable: dict[str, set[str]] = {}
    for active_id in active_ids:
        seen: set[str] = set()
        frontier = list(edges[active_id])
        while frontier:
            node = frontier.pop()
            if node in seen:
                continue
            seen.add(node)
            frontier.extend(edges[node] - seen)
        reachable[active_id] = seen

    suppressed: list[dict] = []
    attributed: set[str] = set()
    for active_id in active_ids:
        for target in sorted(reachable[active_id]):
            direct = target in edges.get(active_id, set())
            suppressed.append(
                {
                    "card_id": target,
                    "by": active_id,
                    "reason": reasons.get((active_id, target), "transitive_suppression")
                    if direct
                    else "transitive_suppression",
                }
            )
            attributed.add(target)

    active_output = []
    for active_id in active_ids:
        card = by_id[active_id]
        active_output.append(
            {
                "card_id": active_id,
                "priority": card.get("priority", 0),
                "suppressed": sorted(
                    reachable[active_id],
                    key=lambda cid: (-float(by_id[cid].get("priority", 0)), cid),
                ),
            }
        )
    return {
        "resolved": True,
        "reason": None,
        "cycle": [],
        "equal_priority_conflicts": [],
        "triggered_order": active_output,
        "active": active_output,
        "suppressed": suppressed,
    }
