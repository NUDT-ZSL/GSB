from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .labels import (
    LabelSelectorError,
    selector_matches,
    validate_label_selector,
)
from .util import as_int


VALID_WHEN_UNSATISFIABLE = {"DoNotSchedule", "ScheduleAnyway"}


@dataclass(frozen=True)
class Constraint:
    index: int
    max_skew: int
    when_unsatisfiable: str
    topology_key: str
    selector: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "maxSkew": self.max_skew,
            "whenUnsatisfiable": self.when_unsatisfiable,
            "topologyKey": self.topology_key,
            "labelSelector": self.selector,
        }


@dataclass
class PodSpec:
    name: str
    labels: dict[str, str]
    topology_labels: dict[str, str] | None = None
    source: str = "declared"
    group_id: str | None = None
    node_name: str | None = None


@dataclass
class NodeSpec:
    name: str
    labels: dict[str, str]
    topology_labels: dict[str, str] | None
    capacity: int
    online: bool


@dataclass
class EventSpec:
    t: int
    seq: int
    kind: str
    raw: dict[str, Any]
    group_id: str | None = None
    node: str | None = None
    pods: list[PodSpec] = field(default_factory=list)
    pod_names: list[str] = field(default_factory=list)
    count: int | None = None


@dataclass
class GroupSpec:
    index: int
    id: str
    constraints: list[Constraint]
    declared_pods: list[PodSpec]
    pending_pods: list[PodSpec]
    template_labels: dict[str, str]
    valid: bool
    issues: list[dict[str, Any]]
    members_by_constraint: dict[int, list[PodSpec]] = field(default_factory=dict)
    members: list[PodSpec] = field(default_factory=list)

    def constraint_for_index(self, index: int) -> Constraint:
        for constraint in self.constraints:
            if constraint.index == index:
                return constraint
        raise KeyError(index)


@dataclass
class ScenarioSpec:
    raw: dict[str, Any]
    seed: Any
    profile: str | None
    groups: list[GroupSpec]
    nodes: list[NodeSpec]
    existing_pods: list[PodSpec]
    events: list[EventSpec]
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]

    @property
    def valid(self) -> bool:
        return not self.errors


def _issue(
    issues: list[dict[str, Any]],
    path: str,
    message: str,
    code: str,
    **extra: Any,
) -> None:
    issue = {"path": path, "code": code, "message": message}
    issue.update(extra)
    issues.append(issue)


def _normalize_string_map(
    value: Any,
    path: str,
    issues: list[dict[str, Any]],
    *,
    required: bool = False,
) -> dict[str, str]:
    if value is None:
        if required:
            _issue(issues, path, "must be an object of string labels", "required")
        return {}
    if not isinstance(value, dict):
        _issue(issues, path, "must be an object of string labels", "invalid_type")
        return {}
    clean: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            _issue(issues, path, "label keys must be non-empty strings", "invalid_key")
            continue
        if not isinstance(item, str):
            _issue(
                issues,
                f"{path}.{key}",
                "label values must be strings",
                "invalid_type",
            )
            continue
        clean[key] = item
    return clean


def _normalize_pod(
    raw: Any,
    path: str,
    issues: list[dict[str, Any]],
    *,
    source: str,
    group_id: str | None = None,
    default_labels: dict[str, str] | None = None,
    require_labels: bool = True,
) -> PodSpec | None:
    if not isinstance(raw, dict):
        _issue(issues, path, "pod declaration must be an object", "invalid_type")
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        _issue(issues, f"{path}.name", "pod name must be a non-empty string", "invalid_name")
        return None
    labels_raw = raw.get("labels", default_labels if default_labels is not None else {})
    labels = _normalize_string_map(
        labels_raw, f"{path}.labels", issues, required=require_labels
    )
    topology_labels = None
    if "topologyLabels" in raw:
        topology_labels = _normalize_string_map(
            raw.get("topologyLabels"), f"{path}.topologyLabels", issues
        )
    node_name = raw.get("nodeName", raw.get("node"))
    if node_name is not None and (not isinstance(node_name, str) or not node_name):
        _issue(issues, f"{path}.nodeName", "nodeName must be a non-empty string", "invalid_name")
        node_name = None
    return PodSpec(
        name=name,
        labels=labels,
        topology_labels=topology_labels,
        source=source,
        group_id=group_id,
        node_name=node_name,
    )


def _normalize_events(
    raw_events: Any,
    groups: list[GroupSpec],
    issues: list[dict[str, Any]],
) -> list[EventSpec]:
    if raw_events is None:
        return []
    if not isinstance(raw_events, list):
        _issue(issues, "events", "events must be an array", "invalid_type")
        return []

    group_by_id = {group.id: group for group in groups}
    events: list[EventSpec] = []
    for index, raw in enumerate(raw_events):
        path = f"events[{index}]"
        if not isinstance(raw, dict):
            _issue(issues, path, "event must be an object", "invalid_type")
            continue
        logical_time = raw.get(
            "t", raw.get("at", raw.get("logicalTime", raw.get("time")))
        )
        if isinstance(logical_time, str) and logical_time.isdigit():
            logical_time = int(logical_time)
        if not as_int(logical_time) or logical_time < 0:
            _issue(
                issues,
                f"{path}.t",
                "logical time t must be a non-negative integer",
                "invalid_time",
            )
            continue
        kind = raw.get("type")
        kind_aliases = {
            "rolling_upgrade": "rollout",
            "node_down": "node_offline",
        }
        kind = kind_aliases.get(kind, kind)
        if kind not in {"rollout", "node_offline", "scale_down", "schedule_pending"}:
            _issue(
                issues,
                f"{path}.type",
                "type must be rollout, node_offline, scale_down, or schedule_pending",
                "invalid_enum",
            )
            continue

        group_id = raw.get("group", raw.get("groupId"))
        if group_id is not None and not isinstance(group_id, str):
            _issue(issues, f"{path}.group", "group must be a string", "invalid_type")
            group_id = None
        if group_id is not None and group_id not in group_by_id:
            _issue(
                issues,
                f"{path}.group",
                f"unknown group {group_id!r}",
                "unknown_group",
            )
            group_id = None

        event = EventSpec(
            t=logical_time,
            seq=index,
            kind=kind,
            raw=raw,
            group_id=group_id,
        )

        if kind == "node_offline":
            node = raw.get("node", raw.get("nodeName"))
            if not isinstance(node, str) or not node:
                _issue(
                    issues,
                    f"{path}.node",
                    "node must be a non-empty string",
                    "invalid_name",
                )
                continue
            event.node = node
        elif kind == "rollout":
            pods_raw = raw.get("pods", raw.get("pod"))
            if isinstance(pods_raw, dict):
                pods_raw = [pods_raw]
            if pods_raw is None:
                count = raw.get("count")
                if not as_int(count) or count <= 0:
                    _issue(
                        issues,
                        f"{path}.pods",
                        "rollout requires a non-empty pods array or a positive count",
                        "required",
                    )
                    continue
                if group_id is None:
                    _issue(
                        issues,
                        f"{path}.group",
                        "rollout count form requires group",
                        "required",
                    )
                    continue
                default_labels = group_by_id[group_id].template_labels
                pods_raw = [
                    {
                        "name": f"{group_id}-upgrade-{index}-{offset}",
                        "labels": default_labels,
                    }
                    for offset in range(count)
                ]
                event.count = count
            if not isinstance(pods_raw, list) or not pods_raw:
                _issue(
                    issues,
                    f"{path}.pods",
                    "rollout pods must be a non-empty array",
                    "invalid_type",
                )
                continue
            default_labels = (
                group_by_id[group_id].template_labels if group_id is not None else {}
            )
            for pod_index, pod_raw in enumerate(pods_raw):
                pod = _normalize_pod(
                    pod_raw,
                    f"{path}.pods[{pod_index}]",
                    issues,
                    source="rollout",
                    group_id=group_id,
                    default_labels=default_labels,
                    require_labels=True,
                )
                if pod is not None:
                    event.pods.append(pod)
            if not event.pods:
                continue
            if group_id is None:
                matching = [
                    group
                    for group in sorted(groups, key=lambda item: item.id)
                    if group.valid
                    and all(
                        selector_matches(constraint.selector, pod.labels)
                        for pod in event.pods
                        for constraint in group.constraints
                    )
                ]
                if not matching:
                    _issue(
                        issues,
                        f"{path}.pods",
                        "no group labelSelector matches the rollout pods; pass group explicitly",
                        "no_matching_group",
                    )
                    continue
                if len(matching) > 1:
                    _issue(
                        issues,
                        f"{path}.group",
                        "rollout pods match multiple groups; pass group explicitly",
                        "ambiguous_group",
                        candidates=[group.id for group in matching],
                    )
                    continue
                group_id = matching[0].id
                event.group_id = group_id
                for pod in event.pods:
                    pod.group_id = group_id
            group = group_by_id[group_id]
            if group.valid and group.constraints:
                for pod in event.pods:
                    if any(
                        not selector_matches(constraint.selector, pod.labels)
                        for constraint in group.constraints
                    ):
                        _issue(
                            issues,
                            f"{path}.pods",
                            f"rollout pod {pod.name!r} is not selected by group {group_id!r}",
                            "selector_mismatch",
                        )
        elif kind == "scale_down":
            names: list[str] = []
            single = raw.get("pod", raw.get("podName"))
            if single is not None:
                if not isinstance(single, str) or not single:
                    _issue(
                        issues,
                        f"{path}.pod",
                        "pod must be a non-empty string",
                        "invalid_name",
                    )
                else:
                    names.append(single)
            many = raw.get("pods")
            if many is not None:
                if not isinstance(many, list) or any(
                    not isinstance(item, str) or not item for item in many
                ):
                    _issue(
                        issues,
                        f"{path}.pods",
                        "pods must be an array of non-empty pod names",
                        "invalid_type",
                    )
                else:
                    names.extend(many)
            count = raw.get("count")
            if count is not None and (not as_int(count) or count <= 0):
                _issue(
                    issues,
                    f"{path}.count",
                    "count must be a positive integer",
                    "invalid_value",
                )
                count = None
            if count is not None and group_id is None:
                _issue(
                    issues,
                    f"{path}.group",
                    "count-based scale_down requires group",
                    "required",
                )
            if not names and count is None:
                _issue(
                    issues,
                    f"{path}.pod",
                    "scale_down requires pod, pods, or count",
                    "required",
                )
                continue
            event.pod_names = sorted(set(names))
            event.count = count
        events.append(event)

    return events


def normalize_scenario(raw: Any) -> ScenarioSpec:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        _issue(errors, "$", "scenario must be a JSON object", "invalid_type")
        return ScenarioSpec(
            raw={},
            seed=None,
            profile=None,
            groups=[],
            nodes=[],
            existing_pods=[],
            events=[],
            errors=errors,
            warnings=warnings,
        )

    seed = raw.get("seed")
    profile = raw.get("profile")
    if profile is not None and not isinstance(profile, str):
        _issue(errors, "profile", "profile must be a string", "invalid_type")
        profile = None

    nodes_raw = raw.get("nodes", [])
    if not isinstance(nodes_raw, list) or not nodes_raw:
        _issue(errors, "nodes", "nodes must be a non-empty array", "required")
        nodes_raw = []
    nodes: list[NodeSpec] = []
    seen_nodes: set[str] = set()
    for index, node_raw in enumerate(nodes_raw):
        path = f"nodes[{index}]"
        if not isinstance(node_raw, dict):
            _issue(errors, path, "node must be an object", "invalid_type")
            continue
        name = node_raw.get("name")
        if not isinstance(name, str) or not name:
            _issue(errors, f"{path}.name", "node name must be a non-empty string", "invalid_name")
            continue
        if name in seen_nodes:
            _issue(errors, f"{path}.name", f"duplicate node name {name!r}", "duplicate")
            continue
        labels = _normalize_string_map(
            node_raw.get("labels", {}), f"{path}.labels", errors
        )
        topology_labels = None
        if "topologyLabels" in node_raw:
            topology_labels = _normalize_string_map(
                node_raw.get("topologyLabels"), f"{path}.topologyLabels", errors
            )
        capacity = node_raw.get("allocatablePods", node_raw.get("capacity"))
        if not as_int(capacity) or capacity < 0:
            _issue(
                errors,
                f"{path}.allocatablePods",
                "allocatablePods must be a non-negative integer",
                "invalid_value",
            )
            capacity = 0
        online = node_raw.get("online", node_raw.get("ready", True))
        if not isinstance(online, bool):
            _issue(
                errors,
                f"{path}.online",
                "online/ready must be a boolean",
                "invalid_type",
            )
            online = True
        seen_nodes.add(name)
        nodes.append(
            NodeSpec(
                name=name,
                labels=labels,
                topology_labels=topology_labels,
                capacity=capacity,
                online=online,
            )
        )

    existing_raw = raw.get("existingPods", [])
    if not isinstance(existing_raw, list):
        _issue(errors, "existingPods", "existingPods must be an array", "invalid_type")
        existing_raw = []
    existing_pods: list[PodSpec] = []
    seen_existing: set[str] = set()
    for index, pod_raw in enumerate(existing_raw):
        path = f"existingPods[{index}]"
        pod = _normalize_pod(
            pod_raw,
            path,
            errors,
            source="existing",
            require_labels=True,
        )
        if pod is None:
            continue
        if pod.name in seen_existing:
            _issue(errors, f"{path}.name", f"duplicate existing pod {pod.name!r}", "duplicate")
            continue
        if pod.node_name is None:
            _issue(
                errors,
                f"{path}.nodeName",
                "existing pod requires nodeName",
                "required",
            )
            continue
        seen_existing.add(pod.name)
        existing_pods.append(pod)

    groups_raw = raw.get("groups", [])
    if not isinstance(groups_raw, list) or not groups_raw:
        _issue(errors, "groups", "groups must be a non-empty array", "required")
        groups_raw = []
    groups: list[GroupSpec] = []
    seen_groups: set[str] = set()
    for index, group_raw in enumerate(groups_raw):
        path = f"groups[{index}]"
        group_issues: list[dict[str, Any]] = []
        if not isinstance(group_raw, dict):
            _issue(errors, path, "group must be an object", "invalid_type")
            _issue(group_issues, path, "group must be an object", "invalid_type")
            continue
        group_id = group_raw.get("name", group_raw.get("id"))
        if not isinstance(group_id, str) or not group_id:
            _issue(
                errors,
                f"{path}.name",
                "group name must be a non-empty string",
                "invalid_name",
            )
            group_id = f"group-{index}"
        if group_id in seen_groups:
            _issue(errors, f"{path}.name", f"duplicate group name {group_id!r}", "duplicate")
            _issue(
                group_issues,
                f"{path}.name",
                f"duplicate group name {group_id!r}",
                "duplicate",
            )
        seen_groups.add(group_id)

        template_labels = _normalize_string_map(
            group_raw.get("templateLabels", {}),
            f"{path}.templateLabels",
            group_issues,
        )
        declared_pods: list[PodSpec] = []
        pods_raw = group_raw.get("pods", [])
        if not isinstance(pods_raw, list):
            _issue(
                group_issues,
                f"{path}.pods",
                "pods must be an array",
                "invalid_type",
            )
            pods_raw = []
        for pod_index, pod_raw in enumerate(pods_raw):
            pod = _normalize_pod(
                pod_raw,
                f"{path}.pods[{pod_index}]",
                group_issues,
                source="declared",
                group_id=group_id,
                default_labels=template_labels,
                require_labels=True,
            )
            if pod is not None:
                declared_pods.append(pod)
        pending_pods: list[PodSpec] = []
        pending_raw = group_raw.get("pendingPods", [])
        if not isinstance(pending_raw, list):
            _issue(
                group_issues,
                f"{path}.pendingPods",
                "pendingPods must be an array",
                "invalid_type",
            )
            pending_raw = []
        for pod_index, pod_raw in enumerate(pending_raw):
            pod = _normalize_pod(
                pod_raw,
                f"{path}.pendingPods[{pod_index}]",
                group_issues,
                source="pending",
                group_id=group_id,
                default_labels=template_labels,
                require_labels=True,
            )
            if pod is not None:
                pending_pods.append(pod)

        constraints_raw = group_raw.get("topologySpreadConstraints", [])
        constraints: list[Constraint] = []
        if not isinstance(constraints_raw, list):
            _issue(
                group_issues,
                f"{path}.topologySpreadConstraints",
                "topologySpreadConstraints must be an array",
                "invalid_type",
            )
            constraints_raw = []
        for constraint_index, constraint_raw in enumerate(constraints_raw):
            constraint_path = (
                f"{path}.topologySpreadConstraints[{constraint_index}]"
            )
            if not isinstance(constraint_raw, dict):
                _issue(
                    group_issues,
                    constraint_path,
                    "constraint must be an object",
                    "invalid_type",
                )
                continue
            constraint_ok = True
            max_skew = constraint_raw.get("maxSkew")
            if not as_int(max_skew) or max_skew < 0:
                _issue(
                    group_issues,
                    f"{constraint_path}.maxSkew",
                    "maxSkew must be a non-negative integer",
                    "invalid_value",
                )
                constraint_ok = False
            when = constraint_raw.get("whenUnsatisfiable")
            if when not in VALID_WHEN_UNSATISFIABLE:
                _issue(
                    group_issues,
                    f"{constraint_path}.whenUnsatisfiable",
                    "whenUnsatisfiable must be DoNotSchedule or ScheduleAnyway",
                    "invalid_enum",
                )
                constraint_ok = False
            topology_key = constraint_raw.get("topologyKey")
            if not isinstance(topology_key, str) or not topology_key:
                _issue(
                    group_issues,
                    f"{constraint_path}.topologyKey",
                    "topologyKey must be a non-empty string",
                    "invalid_key",
                )
                constraint_ok = False
            selector = None
            try:
                selector = validate_label_selector(
                    constraint_raw.get("labelSelector"),
                    f"{constraint_path}.labelSelector",
                )
            except LabelSelectorError as exc:
                _issue(group_issues, exc.path, str(exc), exc.code)
                constraint_ok = False
            if not constraint_ok:
                continue
            constraints.append(
                Constraint(
                    index=constraint_index,
                    max_skew=max_skew,
                    when_unsatisfiable=when,
                    topology_key=topology_key,
                    selector=selector,
                )
            )

        valid = not group_issues
        groups.append(
            GroupSpec(
                index=index,
                id=group_id,
                constraints=constraints,
                declared_pods=declared_pods,
                pending_pods=pending_pods,
                template_labels=template_labels,
                valid=valid,
                issues=group_issues,
            )
        )
        errors.extend(group_issues)

    events = _normalize_events(raw.get("events", []), groups, errors)

    all_pods: dict[str, PodSpec] = {}
    for pod in existing_pods:
        all_pods.setdefault(pod.name, pod)
    for group in groups:
        for pod in [*group.declared_pods, *group.pending_pods]:
            all_pods.setdefault(pod.name, pod)
    for event in events:
        for pod in event.pods:
            all_pods.setdefault(pod.name, pod)

    for group in groups:
        if group.constraints:
            for constraint in group.constraints:
                members = [
                    pod
                    for pod in sorted(all_pods.values(), key=lambda item: item.name)
                    if selector_matches(constraint.selector, pod.labels)
                ]
                group.members_by_constraint[constraint.index] = members
            member_names = {
                pod.name
                for members in group.members_by_constraint.values()
                for pod in members
            }
            group.members = [
                pod for pod in sorted(all_pods.values(), key=lambda item: item.name)
                if pod.name in member_names
            ]
        else:
            group.members_by_constraint = {}
            group.members = sorted(group.declared_pods, key=lambda item: item.name)

    return ScenarioSpec(
        raw=raw,
        seed=seed,
        profile=profile,
        groups=groups,
        nodes=nodes,
        existing_pods=existing_pods,
        events=events,
        errors=errors,
        warnings=warnings,
    )
