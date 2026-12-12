from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .utils import as_list, get_field, norm_key


TAINt_EFFECTS = {"noschedule", "noexecute", "prefernoschedule"}


def parse_taint(value: Any, *, default_effect: str = "NoSchedule") -> dict[str, str]:
    if isinstance(value, Mapping):
        key = str(get_field(value, "key", "name", default="") or "")
        taint_value = str(get_field(value, "value", "taint_value", default="") or "")
        effect = str(get_field(value, "effect", "taint_effect", default=default_effect) or default_effect)
        return {"key": key, "value": taint_value, "effect": effect}
    text = str(value or "").strip()
    if not text:
        return {"key": "", "value": "", "effect": default_effect}
    effect = default_effect
    if ":" in text:
        left, effect_text = text.rsplit(":", 1)
        if norm_key(effect_text) in TAINt_EFFECTS or effect_text in {"NoSchedule", "NoExecute", "PreferNoSchedule"}:
            effect = effect_text
            text = left
    if "=" in text:
        key, taint_value = text.split("=", 1)
    else:
        key, taint_value = text, ""
    return {"key": key.strip(), "value": taint_value.strip(), "effect": effect}


def parse_toleration(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {
            "key": str(get_field(value, "key", "name", default="") or ""),
            "value": str(get_field(value, "value", "toleration_value", default="") or ""),
            "operator": str(get_field(value, "operator", "op", default="Equal") or "Equal"),
            "effect": str(get_field(value, "effect", "taint_effect", default="") or ""),
        }
    text = str(value or "").strip()
    if not text:
        return {"key": "", "value": "", "operator": "Equal", "effect": ""}
    effect = ""
    if ":" in text:
        left, effect_text = text.rsplit(":", 1)
        if norm_key(effect_text) in TAINt_EFFECTS:
            effect = effect_text
            text = left
    if "=" in text:
        key, toleration_value = text.split("=", 1)
        operator = "Equal"
    else:
        key, toleration_value, operator = text, "", "Exists"
    return {"key": key.strip(), "value": toleration_value.strip(), "operator": operator, "effect": effect}


def taint_is_tolerated(taint: Mapping[str, str], tolerations: list[Mapping[str, Any]]) -> bool:
    taint_key = str(taint.get("key") or "")
    taint_effect = norm_key(taint.get("effect") or "NoSchedule")
    taint_value = str(taint.get("value") or "")
    for raw in tolerations:
        toleration = parse_toleration(raw)
        if toleration["key"] and toleration["key"] != "*" and toleration["key"] != taint_key:
            continue
        if toleration["effect"] and norm_key(toleration["effect"]) != taint_effect:
            continue
        operator = norm_key(toleration["operator"]) or "equal"
        if operator == "exists":
            return True
        if operator in {"equal", ""}:
            if not toleration["value"] or toleration["value"] == taint_value:
                return True
        if operator == "equals":
            return toleration["value"] == taint_value
    return False


def node_taint_failures(node: Mapping[str, Any], tolerations: list[Any]) -> list[dict[str, str]]:
    failures = []
    for raw_taint in as_list(node.get("taints")):
        taint = parse_taint(raw_taint)
        if taint["key"] and not taint_is_tolerated(taint, tolerations):
            failures.append(taint)
    return failures


def normalize_label_selector(value: Any) -> dict[str, Any]:
    if value is None:
        return {"match_labels": {}, "match_expressions": []}
    if isinstance(value, Mapping):
        match_labels = get_field(value, "matchLabels", "match_labels", "labels", default={}) or {}
        if not isinstance(match_labels, Mapping):
            match_labels = {}
        expressions = get_field(value, "matchExpressions", "match_expressions", "expressions", default=[]) or []
        terms = get_field(value, "nodeSelectorTerms", "node_selector_terms", "terms", default=[]) or []
        if terms and not expressions:
            expressions = []
            for term in as_list(terms):
                if isinstance(term, Mapping):
                    expressions.extend(as_list(get_field(term, "matchExpressions", "match_expressions", default=[])))
                    labels = get_field(term, "matchLabels", "match_labels", default={})
                    if isinstance(labels, Mapping):
                        match_labels.update(labels)
        return {
            "match_labels": {str(k): str(v) for k, v in match_labels.items()},
            "match_expressions": [dict(item) for item in as_list(expressions) if isinstance(item, Mapping)],
        }
    return {"match_labels": {}, "match_expressions": []}


def labels_match_selector(labels: Mapping[str, Any], selector: Any) -> bool:
    if isinstance(selector, Mapping) and "match_labels" in selector and "match_expressions" in selector:
        normalized_labels = {str(key): str(value) for key, value in (selector.get("match_labels") or {}).items()}
        expressions = selector.get("match_expressions") or []
        string_labels = {str(k): str(v) for k, v in labels.items()}
        for key, expected in normalized_labels.items():
            if string_labels.get(key) != expected:
                return False
        for expression in expressions:
            key = str(expression.get("key", ""))
            operator = str(expression.get("operator", "In") or "In")
            values = [str(item) for item in as_list(expression.get("values", expression.get("value", [])))]
            actual = string_labels.get(key)
            normalized_operator = norm_key(operator)
            if normalized_operator in {"in", "inlist"}:
                if actual not in values:
                    return False
            elif normalized_operator in {"notin", "not_in"}:
                if actual in values:
                    return False
            elif normalized_operator == "exists":
                if key not in string_labels:
                    return False
            elif normalized_operator in {"doesnotexist", "does_not_exist"}:
                if key in string_labels:
                    return False
            elif normalized_operator == "gt":
                try:
                    if float(actual or 0) <= float(values[0]):
                        return False
                except (ValueError, IndexError):
                    return False
            elif normalized_operator == "lt":
                try:
                    if float(actual or 0) >= float(values[0]):
                        return False
                except (ValueError, IndexError):
                    return False
        return True
    normalized = normalize_label_selector(selector)
    string_labels = {str(k): str(v) for k, v in labels.items()}
    for key, expected in normalized["match_labels"].items():
        if string_labels.get(key) != expected:
            return False
    for expression in normalized["match_expressions"]:
        key = str(get_field(expression, "key", default=""))
        operator = str(get_field(expression, "operator", "op", default="In") or "In")
        values = [str(item) for item in as_list(get_field(expression, "values", "value", default=[]))]
        actual = string_labels.get(key)
        normalized_operator = norm_key(operator)
        if normalized_operator in {"in", "inlist"}:
            if actual not in values:
                return False
        elif normalized_operator in {"notin", "not_in"}:
            if actual in values:
                return False
        elif normalized_operator == "exists":
            if key not in string_labels:
                return False
        elif normalized_operator in {"doesnotexist", "does_not_exist"}:
            if key in string_labels:
                return False
        elif normalized_operator == "gt":
            try:
                if float(actual or 0) <= float(values[0]):
                    return False
            except (ValueError, IndexError):
                return False
        elif normalized_operator == "lt":
            try:
                if float(actual or 0) >= float(values[0]):
                    return False
            except (ValueError, IndexError):
                return False
    return True


def normalize_node_scope(value: Any) -> dict[str, Any]:
    scope = {"pool_ids": [], "selector": {"match_labels": {}, "match_expressions": []}}
    if not value:
        return scope
    if isinstance(value, (list, tuple, set)):
        scope["pool_ids"] = [str(item) for item in value]
        return scope
    if isinstance(value, str):
        scope["pool_ids"] = [value]
        return scope
    if isinstance(value, Mapping):
        pool_ids = get_field(value, "pool_ids", "poolIds", "node_pool_ids", "nodePoolIds", "pools", "node_pools", default=[])
        scope["pool_ids"] = [str(item) for item in as_list(pool_ids)]
        selector = get_field(value, "selector", "node_selector", "nodeSelector", "labels", "label_selector", default=None)
        if selector is not None:
            scope["selector"] = normalize_label_selector(selector)
        for key in ("node_selector", "nodeSelector", "labels"):
            if key in value:
                scope["selector"] = normalize_label_selector(value[key])
    return scope


def node_matches_scope(node: Mapping[str, Any], scope: Mapping[str, Any] | None) -> bool:
    if not scope:
        return True
    if isinstance(scope, Mapping) and "pool_ids" in scope and "selector" in scope:
        pool_ids = list(scope.get("pool_ids") or [])
        if pool_ids and str(node.get("pool_id") or "") not in pool_ids:
            return False
        selector = scope.get("selector") or {"match_labels": {}, "match_expressions": []}
        labels = node.get("labels") if isinstance(node.get("labels"), Mapping) else {}
        return labels_match_selector(labels, selector)
    pool_ids = list(scope.get("pool_ids") or [])
    if pool_ids and str(node.get("pool_id") or "") not in pool_ids:
        return False
    selector = scope.get("selector") or {"match_labels": {}, "match_expressions": []}
    labels = node.get("labels") if isinstance(node.get("labels"), Mapping) else {}
    return labels_match_selector(labels, selector)


def pod_node_matches(pod: Mapping[str, Any], node: Mapping[str, Any], declaration: Mapping[str, Any] | None = None) -> tuple[bool, list[dict[str, str]], list[str]]:
    declaration = declaration or {}
    selector_sources = [
        pod.get("node_selector"),
        pod.get("nodeSelector"),
        pod.get("node_affinity"),
        pod.get("affinity"),
        declaration.get("node_selector"),
        declaration.get("nodeSelector"),
        declaration.get("node_affinity"),
        declaration.get("affinity"),
    ]
    labels = node.get("labels") if isinstance(node.get("labels"), Mapping) else {}
    for source in selector_sources:
        if source is None:
            continue
        if norm_key("nodeaffinity") in {norm_key(k) for k in source} if isinstance(source, Mapping) else False:
            affinity = get_field(source, "nodeAffinity", "node_affinity", default={})
            required = get_field(affinity, "requiredDuringSchedulingIgnoredDuringExecution", "required", default={})
            terms = get_field(required, "nodeSelectorTerms", "node_selector_terms", default=[])
            for term in as_list(terms):
                if not labels_match_selector(labels, term):
                    return False, [], ["node_affinity"]
        elif not labels_match_selector(labels, source):
            return False, [], ["node_selector"]

    scope = declaration.get("node_scope")
    if scope and not node_matches_scope(node, scope):
        return False, [], ["node_pool_scope"]

    tolerations = list(as_list(pod.get("tolerations"))) + list(as_list(declaration.get("tolerations")))
    taint_failures = node_taint_failures(node, tolerations)
    if taint_failures:
        return False, taint_failures, ["taint"]
    return True, [], []


def node_is_schedulable(node: Mapping[str, Any]) -> bool:
    if node.get("unschedulable") or node.get("cordoned"):
        return False
    status = str(node.get("status") or node.get("ready") or "Ready").lower()
    if isinstance(node.get("ready"), bool) and not node["ready"]:
        return False
    if status in {"notready", "unreachable", "disabled", "offline"}:
        return False
    return True
