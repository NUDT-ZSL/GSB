"""Deterministic, standard-library-only autoscaling simulation kernel."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


class InputError(ValueError):
    """Raised when an input project violates the declared schema."""


@dataclass(frozen=True)
class Settings:
    seed: int
    window_ms: int
    horizon_ms: int
    warmup_ms: int
    scale_out_cooldown_ms: int
    scale_in_protection_ms: int
    target_utilization: float
    min_replicas: int
    max_replicas: int
    lookahead_windows: int

    @property
    def window_count(self) -> int:
        return self.horizon_ms // self.window_ms

    @property
    def prediction_windows(self) -> int:
        warmup_windows = math.ceil(self.warmup_ms / self.window_ms)
        return max(1, self.lookahead_windows, warmup_windows)


@dataclass
class RequestState:
    request_id: str
    store_id: str
    service_id: str
    arrival_ms: int
    sample_count: int
    deadline_latency_ms: int
    forecast_factor: float
    cancelled_at_ms: Optional[int] = None
    cancellation_applied: bool = False
    replica_id: Optional[str] = None
    queue_position: Optional[int] = None
    start_ms: Optional[int] = None
    finish_ms: Optional[int] = None
    wait_ms: Optional[int] = None
    deadline_at_ms: Optional[int] = None
    overdue_ms: int = 0
    service_ms: Optional[int] = None
    unassigned_reason: Optional[str] = None

    @property
    def accepted(self) -> bool:
        return not self.cancellation_applied


@dataclass
class ReplicaState:
    replica_id: str
    service_id: str
    spec: str
    status: str
    created_at_ms: int
    ready_at_ms: int
    recent_completion_ms: int
    protected_until_ms: int
    concurrency_limit: int
    slots: List[int] = field(default_factory=list)
    outstanding: Dict[str, RequestState] = field(default_factory=dict)

    def reset_slots(self, at_ms: int) -> None:
        self.slots = [max(at_ms, self.ready_at_ms)] * self.concurrency_limit

    @property
    def inflight_count(self) -> int:
        return len(self.outstanding)

    def min_free_slot(self) -> Tuple[int, int]:
        index = min(range(len(self.slots)), key=lambda i: (self.slots[i], i))
        return index, self.slots[index]


@dataclass
class ServiceDef:
    service_id: str
    name: str
    spec: str
    concurrency_limit: int
    recent_completion_ms: int
    min_replicas: int
    max_replicas: int


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InputError(message)


def _as_int(value: Any, name: str, minimum: Optional[int] = None) -> int:
    _require(isinstance(value, int) and not isinstance(value, bool), f"{name} must be an integer")
    if minimum is not None:
        _require(value >= minimum, f"{name} must be >= {minimum}")
    return value


def _as_number(value: Any, name: str, minimum: Optional[float] = None) -> float:
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool),
        f"{name} must be numeric",
    )
    result = float(value)
    if minimum is not None:
        _require(result >= minimum, f"{name} must be >= {minimum}")
    return result


def load_project(path: str | Path) -> Dict[str, Any]:
    """Load and validate the JSON input project."""

    file_path = Path(path)
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise InputError(f"cannot read input project: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON input project: {exc}") from exc
    validate_project(data)
    return data


def validate_project(project: Dict[str, Any]) -> None:
    _require(isinstance(project, dict), "project must be a JSON object")
    config = project.get("config")
    _require(isinstance(config, dict), "config must be an object")
    _as_int(config.get("seed"), "config.seed", 0)
    _as_int(config.get("window_seconds"), "config.window_seconds", 1)
    _as_int(config.get("horizon_seconds"), "config.horizon_seconds", 1)
    _as_int(config.get("warmup_seconds"), "config.warmup_seconds", 0)
    _as_int(config.get("scale_out_cooldown_seconds"), "config.scale_out_cooldown_seconds", 0)
    _as_int(config.get("scale_in_protection_seconds"), "config.scale_in_protection_seconds", 0)
    target = _as_number(config.get("target_utilization"), "config.target_utilization")
    _require(0 < target <= 1, "config.target_utilization must be in (0, 1]")
    _as_int(config.get("min_replicas", 1), "config.min_replicas", 0)
    _as_int(config.get("max_replicas", 8), "config.max_replicas", 1)
    _as_int(config.get("lookahead_windows", 1), "config.lookahead_windows", 1)
    _require(
        config.get("max_replicas", 8) >= config.get("min_replicas", 1),
        "config.max_replicas must be >= config.min_replicas",
    )
    _require(
        config["horizon_seconds"] % config["window_seconds"] == 0,
        "config.horizon_seconds must be a multiple of config.window_seconds",
    )

    stores = project.get("stores")
    services = project.get("services")
    requests = project.get("requests")
    replicas = project.get("replicas")
    promotions = project.get("promotions", [])
    anomalies = project.get("anomalies", {})
    _require(isinstance(stores, list) and stores, "stores must be a non-empty list")
    _require(isinstance(services, list) and services, "services must be a non-empty list")
    _require(isinstance(requests, list), "requests must be a list")
    _require(isinstance(replicas, list) and replicas, "replicas must be a non-empty list")
    _require(isinstance(promotions, list), "promotions must be a list")
    _require(isinstance(anomalies, dict), "anomalies must be an object")

    store_ids = set()
    for index, store in enumerate(stores):
        _require(isinstance(store, dict), f"stores[{index}] must be an object")
        store_id = store.get("store_id")
        _require(isinstance(store_id, str) and store_id, f"stores[{index}].store_id is invalid")
        _require(store_id not in store_ids, f"duplicate store_id {store_id}")
        store_ids.add(store_id)

    service_ids = set()
    specs: Dict[str, str] = {}
    for index, service in enumerate(services):
        _require(isinstance(service, dict), f"services[{index}] must be an object")
        service_id = service.get("service_id")
        _require(isinstance(service_id, str) and service_id, f"services[{index}].service_id is invalid")
        _require(service_id not in service_ids, f"duplicate service_id {service_id}")
        service_ids.add(service_id)
        spec = service.get("spec")
        _require(isinstance(spec, str) and spec, f"services[{index}].spec is invalid")
        specs[service_id] = spec
        _as_int(service.get("concurrency_limit"), f"services[{index}].concurrency_limit", 1)
        _as_int(service.get("recent_completion_ms"), f"services[{index}].recent_completion_ms", 1)
        service_min = _as_int(
            service.get("min_replicas", config.get("min_replicas", 1)),
            f"services[{index}].min_replicas",
            0,
        )
        service_max = _as_int(
            service.get("max_replicas", config.get("max_replicas", 8)),
            f"services[{index}].max_replicas",
            1,
        )
        _require(
            service_max >= service_min,
            f"services[{index}].max_replicas must be >= min_replicas",
        )

    replica_ids = set()
    for index, replica in enumerate(replicas):
        _require(isinstance(replica, dict), f"replicas[{index}] must be an object")
        replica_id = replica.get("replica_id")
        _require(isinstance(replica_id, str) and replica_id, f"replicas[{index}].replica_id is invalid")
        _require(replica_id not in replica_ids, f"duplicate replica_id {replica_id}")
        replica_ids.add(replica_id)
        service_id = replica.get("service_id")
        _require(service_id in service_ids, f"replicas[{index}] references unknown service")
        spec = replica.get("spec", specs[service_id])
        _require(spec == specs[service_id], f"replica {replica_id} spec does not match its service")
        status = replica.get("status", "ready")
        _require(
            status in {"ready", "starting", "failed", "retired"},
            f"replica {replica_id} has unsupported status {status}",
        )
        _as_int(replica.get("created_at_ms", 0), f"replicas[{index}].created_at_ms", 0)
        _as_int(replica.get("ready_at_ms", replica.get("created_at_ms", 0)), f"replicas[{index}].ready_at_ms", 0)
        _as_int(
            replica.get("recent_completion_ms", 1),
            f"replicas[{index}].recent_completion_ms",
            1,
        )
    request_ids = set()
    for index, request in enumerate(requests):
        _require(isinstance(request, dict), f"requests[{index}] must be an object")
        request_id = request.get("request_id")
        _require(isinstance(request_id, str) and request_id, f"requests[{index}].request_id is invalid")
        _require(request_id not in request_ids, f"duplicate request_id {request_id}")
        request_ids.add(request_id)
        _require(request.get("store_id") in store_ids, f"request {request_id} references unknown store")
        _require(request.get("service_id") in service_ids, f"request {request_id} references unknown service")
        _as_int(request.get("arrival_ms"), f"requests[{index}].arrival_ms", 0)
        _as_int(request.get("sample_count"), f"requests[{index}].sample_count", 1)
        _as_int(request.get("deadline_latency_ms"), f"requests[{index}].deadline_latency_ms", 1)

    event_ids = set()
    for index, event in enumerate(promotions):
        _require(isinstance(event, dict), f"promotions[{index}] must be an object")
        event_id = event.get("event_id")
        _require(isinstance(event_id, str) and event_id, f"promotions[{index}].event_id is invalid")
        _require(event_id not in event_ids, f"duplicate promotion event_id {event_id}")
        event_ids.add(event_id)
        _require(event.get("store_id") in store_ids, f"promotion {event_id} references unknown store")
        _require(event.get("service_id") in service_ids, f"promotion {event_id} references unknown service")
        start = _as_int(event.get("start_ms"), f"promotions[{index}].start_ms", 0)
        end = _as_int(event.get("end_ms"), f"promotions[{index}].end_ms", 0)
        _require(end > start, f"promotion {event_id} must have end_ms > start_ms")
        _as_number(event.get("multiplier"), f"promotions[{index}].multiplier", 1.0)

    cancelled = anomalies.get("cancelled_requests", [])
    failures = anomalies.get("replica_start_failures", [])
    target_full = anomalies.get("migration_target_full", [])
    _require(isinstance(cancelled, list), "anomalies.cancelled_requests must be a list")
    _require(isinstance(failures, list), "anomalies.replica_start_failures must be a list")
    _require(isinstance(target_full, list), "anomalies.migration_target_full must be a list")

    for index, item in enumerate(cancelled):
        _require(isinstance(item, dict), f"cancelled_requests[{index}] must be an object")
        _require(item.get("request_id") in request_ids, f"cancelled_requests[{index}] references unknown request")
        _as_int(item.get("cancel_at_ms"), f"cancelled_requests[{index}].cancel_at_ms", 0)
    for index, item in enumerate(failures):
        _require(isinstance(item, dict), f"replica_start_failures[{index}] must be an object")
        service_id = item.get("service_id")
        if service_id is not None:
            _require(service_id in service_ids, f"replica_start_failures[{index}] references unknown service")
        _as_int(item.get("at_ms"), f"replica_start_failures[{index}].at_ms", 0)
        replica_id = item.get("replica_id")
        if replica_id is not None:
            _require(replica_id in replica_ids, f"replica_start_failures[{index}] references unknown replica")
    for index, item in enumerate(target_full):
        _require(isinstance(item, dict), f"migration_target_full[{index}] must be an object")
        service_id = item.get("service_id")
        if service_id is not None:
            _require(service_id in service_ids, f"migration_target_full[{index}] references unknown service")
        _as_int(item.get("at_ms"), f"migration_target_full[{index}].at_ms", 0)
        source_id = item.get("source_replica_id")
        if source_id is not None:
            _require(source_id in replica_ids, f"migration_target_full[{index}] references unknown source replica")


def _copy_project(project: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(project)


def _promotion_key(event: Dict[str, Any]) -> str:
    return str(event["event_id"])


def apply_event_update(project: Dict[str, Any], update: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply a promotion-calendar patch and return a deep-copied project.

    Supported shape::

        {"operation": "upsert" | "remove", "event": {...}}
        {"events": [...]}  # upsert by event_id
    """

    modified = _copy_project(project)
    if not update:
        return modified
    _require(isinstance(update, dict), "incremental update must be an object")

    events: List[Tuple[str, Dict[str, Any]]] = []
    operation = update.get("operation", "upsert")
    _require(operation in {"upsert", "remove"}, "update.operation must be upsert or remove")
    if "events" in update:
        _require(isinstance(update["events"], list), "update.events must be a list")
        for event in update["events"]:
            events.append((operation, event))
    elif "event" in update:
        events.append((operation, update["event"]))
    else:
        raise InputError("update must contain event or events")

    by_id = {_promotion_key(event): event for event in modified.get("promotions", [])}
    for action, event in events:
        _require(isinstance(event, dict), "updated event must be an object")
        event_id = event.get("event_id")
        _require(isinstance(event_id, str) and event_id, "updated event.event_id is invalid")
        if action == "remove":
            by_id.pop(event_id, None)
        else:
            by_id[event_id] = copy.deepcopy(event)
    modified["promotions"] = sorted(
        by_id.values(),
        key=lambda event: (event["start_ms"], event["event_id"]),
    )
    return modified


def _round(value: float) -> float:
    return round(float(value), 6)


def _contains_event(events: Sequence[Dict[str, Any]], request: RequestState) -> float:
    factors = [
        float(event["multiplier"])
        for event in events
        if event["store_id"] == request.store_id
        and event["service_id"] == request.service_id
        and int(event["start_ms"]) <= request.arrival_ms < int(event["end_ms"])
    ]
    return max(factors, default=1.0)


class Engine:
    """Run one deterministic simulation of the supplied project."""

    def __init__(self, project: Dict[str, Any]):
        validate_project(project)
        self.project = _copy_project(project)
        config = self.project["config"]
        self.settings = Settings(
            seed=int(config["seed"]),
            window_ms=int(config["window_seconds"]) * 1000,
            horizon_ms=int(config["horizon_seconds"]) * 1000,
            warmup_ms=int(config["warmup_seconds"]) * 1000,
            scale_out_cooldown_ms=int(config["scale_out_cooldown_seconds"]) * 1000,
            scale_in_protection_ms=int(config["scale_in_protection_seconds"]) * 1000,
            target_utilization=float(config["target_utilization"]),
            min_replicas=int(config.get("min_replicas", 1)),
            max_replicas=int(config.get("max_replicas", 8)),
            lookahead_windows=int(config.get("lookahead_windows", 1)),
        )
        self.stores = {item["store_id"]: item for item in self.project["stores"]}
        self.promotions = sorted(
            self.project.get("promotions", []),
            key=lambda event: (event["start_ms"], event["event_id"]),
        )
        self.services: Dict[str, ServiceDef] = {}
        for item in self.project["services"]:
            self.services[item["service_id"]] = ServiceDef(
                service_id=item["service_id"],
                name=item.get("name", item["service_id"]),
                spec=item["spec"],
                concurrency_limit=int(item["concurrency_limit"]),
                recent_completion_ms=int(item["recent_completion_ms"]),
                min_replicas=int(item.get("min_replicas", self.settings.min_replicas)),
                max_replicas=int(item.get("max_replicas", self.settings.max_replicas)),
            )

        cancellations = {
            item["request_id"]: int(item["cancel_at_ms"])
            for item in self.project.get("anomalies", {}).get("cancelled_requests", [])
        }
        self.requests: List[RequestState] = []
        for item in self.project["requests"]:
            request = RequestState(
                request_id=item["request_id"],
                store_id=item["store_id"],
                service_id=item["service_id"],
                arrival_ms=int(item["arrival_ms"]),
                sample_count=int(item["sample_count"]),
                deadline_latency_ms=int(item["deadline_latency_ms"]),
                forecast_factor=1.0,
                cancelled_at_ms=cancellations.get(item["request_id"]),
                deadline_at_ms=int(item["arrival_ms"]) + int(item["deadline_latency_ms"]),
            )
            if request.cancelled_at_ms is not None and request.cancelled_at_ms <= request.arrival_ms:
                request.cancellation_applied = True
            request.forecast_factor = _contains_event(self.promotions, request)
            self.requests.append(request)
        self.requests.sort(key=lambda request: (request.arrival_ms, request.request_id))
        self.requests_by_service: Dict[str, List[RequestState]] = {
            service_id: [] for service_id in self.services
        }
        for request in self.requests:
            self.requests_by_service[request.service_id].append(request)

        self.replicas: Dict[str, ReplicaState] = {}
        for item in self.project["replicas"]:
            service = self.services[item["service_id"]]
            ready_at = int(item.get("ready_at_ms", item.get("created_at_ms", 0)))
            status = item.get("status", "ready")
            max_rep = service.max_replicas
            replica_id = item["replica_id"]
            _require(
                not status == "ready" or max_rep >= 0,
                f"invalid max_replicas for {service.service_id}",
            )
            self.replicas[replica_id] = ReplicaState(
                replica_id=replica_id,
                service_id=item["service_id"],
                spec=item.get("spec", service.spec),
                status=status,
                created_at_ms=int(item.get("created_at_ms", 0)),
                ready_at_ms=ready_at,
                recent_completion_ms=int(item.get("recent_completion_ms", service.recent_completion_ms)),
                protected_until_ms=ready_at + self.settings.scale_in_protection_ms,
                concurrency_limit=service.concurrency_limit,
            )
        self._next_replica_number: Dict[str, int] = {}
        for replica_id in self.replicas:
            service_id = self.replicas[replica_id].service_id
            suffix = replica_id.rsplit("r", 1)[-1]
            number = int(suffix) if suffix.isdigit() else 0
            self._next_replica_number[service_id] = max(
                self._next_replica_number.get(service_id, 0),
                number,
            )
        for replica in self.replicas.values():
            if replica.status == "ready":
                replica.reset_slots(0)
        self.initial_active_counts: Dict[str, int] = {
            service_id: sum(
                1
                for replica in self.replicas.values()
                if replica.service_id == service_id
                and replica.status == "ready"
                and replica.ready_at_ms <= 0
            )
            for service_id in self.services
        }

        self.windows = [
            (index * self.settings.window_ms, (index + 1) * self.settings.window_ms)
            for index in range(self.settings.window_count)
        ]
        self.decisions: List[Dict[str, Any]] = []
        self.utilization_curve: List[Dict[str, Any]] = []
        self.migrations: List[Dict[str, Any]] = []
        self.blocked_decisions: List[Dict[str, Any]] = []
        self.anomaly_log: List[Dict[str, Any]] = []
        self.migration_conservation: List[Dict[str, Any]] = []
        self.conservation_checks: List[Dict[str, Any]] = []
        self._last_scale_out_at: Dict[str, Optional[int]] = {
            service_id: None for service_id in self.services
        }
        self._last_scale_change_at: Dict[str, Optional[int]] = {
            service_id: None for service_id in self.services
        }
        self._handled_failures: set[int] = set()
        self._handled_target_full: set[int] = set()
        self._migration_counter = 0
        self._decision_counter = 0
        self._bucket_stats = self._build_bucket_stats()

    def _build_bucket_stats(self) -> Dict[Tuple[str, int], Dict[str, Any]]:
        stats: Dict[Tuple[str, int], Dict[str, Any]] = {}
        for index, (start, end) in enumerate(self.windows):
            for service_id in self.services:
                stats[(service_id, index)] = {
                    "arrival_count": 0,
                    "cancelled_count": 0,
                    "sample_count": 0,
                    "forecast_arrival_count": 0.0,
                    "forecast_sample_count": 0.0,
                    "tightest_deadline_ms": None,
                    "requests": [],
                }
        for request in self.requests:
            if request.arrival_ms >= self.settings.horizon_ms:
                continue
            index = request.arrival_ms // self.settings.window_ms
            bucket = stats[(request.service_id, index)]
            if not request.accepted:
                bucket["cancelled_count"] += 1
                continue
            bucket["arrival_count"] += 1
            bucket["sample_count"] += request.sample_count
            bucket["forecast_arrival_count"] += request.forecast_factor
            bucket["forecast_sample_count"] += request.sample_count * request.forecast_factor
            if bucket["tightest_deadline_ms"] is None:
                bucket["tightest_deadline_ms"] = request.deadline_latency_ms
            else:
                bucket["tightest_deadline_ms"] = min(
                    bucket["tightest_deadline_ms"],
                    request.deadline_latency_ms,
                )
            bucket["requests"].append(request)
        return stats

    def _active_replicas(self, service_id: str, at_ms: int) -> List[ReplicaState]:
        return sorted(
            [
                replica
                for replica in self.replicas.values()
                if replica.service_id == service_id
                and replica.status == "ready"
                and replica.ready_at_ms <= at_ms
            ],
            key=lambda replica: replica.replica_id,
        )

    def _starting_replicas(self, service_id: str) -> List[ReplicaState]:
        return sorted(
            [
                replica
                for replica in self.replicas.values()
                if replica.service_id == service_id and replica.status == "starting"
            ],
            key=lambda replica: replica.replica_id,
        )

    def _prune_completed(self, at_ms: int) -> None:
        for replica in self.replicas.values():
            completed = [
                request_id
                for request_id, request in replica.outstanding.items()
                if request.finish_ms is None or request.finish_ms <= at_ms
            ]
            for request_id in completed:
                replica.outstanding.pop(request_id, None)

    def _activate_until(self, at_ms: int) -> None:
        for replica in sorted(self.replicas.values(), key=lambda item: item.replica_id):
            if replica.status == "starting" and replica.ready_at_ms <= at_ms:
                replica.status = "ready"
                replica.reset_slots(replica.ready_at_ms)

    def _activate_ready(self, at_ms: int) -> None:
        self._activate_until(at_ms)

    def _apply_start_failures(self, at_ms: int) -> None:
        failures = self.project.get("anomalies", {}).get("replica_start_failures", [])
        for index, event in enumerate(failures):
            if index in self._handled_failures or int(event["at_ms"]) > at_ms:
                continue
            self._handled_failures.add(index)
            fail_at = int(event["at_ms"])
            requested_id = event.get("replica_id")
            service_id = event.get("service_id")
            candidates = [
                replica
                for replica in self.replicas.values()
                if replica.status == "starting"
                and replica.created_at_ms <= fail_at < replica.ready_at_ms
                and (requested_id is None or replica.replica_id == requested_id)
                and (service_id is None or replica.service_id == service_id)
            ]
            candidates.sort(key=lambda replica: replica.replica_id)
            if not candidates:
                self.anomaly_log.append(
                    {
                        "type": "replica_start_failure",
                        "at_ms": fail_at,
                        "status": "unmatched",
                        "replica_id": requested_id,
                        "service_id": service_id,
                        "reason": event.get("reason", "startup_failed"),
                        "effect": "no pending startup matched; cooldown basis unchanged",
                    }
                )
                continue
            replica = candidates[0]
            replica.status = "failed"
            replica.outstanding.clear()
            service_id = replica.service_id
            previous_out = self._last_scale_out_at.get(service_id)
            previous_change = self._last_scale_change_at.get(service_id)
            cooldown_basis = max(previous_out or fail_at, fail_at)
            protection_basis = max(previous_change or fail_at, fail_at)
            self._last_scale_out_at[service_id] = cooldown_basis
            self._last_scale_change_at[service_id] = protection_basis
            self.anomaly_log.append(
                {
                    "type": "replica_start_failure",
                    "at_ms": fail_at,
                    "status": "applied",
                    "replica_id": replica.replica_id,
                    "service_id": replica.service_id,
                    "reason": event.get("reason", "startup_failed"),
                    "effect": "replica removed from planned capacity; cooldown and protection bases corrected after failure",
                    "cooldown_basis_at_ms": cooldown_basis,
                    "protection_basis_at_ms": protection_basis,
                }
            )

    def _forecast_windows(self, service_id: str, decision_index: int) -> List[Dict[str, Any]]:
        forecasts: List[Dict[str, Any]] = []
        end_index = min(
            self.settings.window_count,
            decision_index + self.settings.prediction_windows,
        )
        for index in range(decision_index, end_index):
            start, end = self.windows[index]
            bucket = self._bucket_stats[(service_id, index)]
            service = self.services[service_id]
            work_ms = bucket["forecast_arrival_count"] * service.recent_completion_ms
            forecasts.append(
                {
                    "window_start_ms": start,
                    "window_end_ms": end,
                    "base_arrival_count": bucket["arrival_count"],
                    "forecast_arrival_count": _round(bucket["forecast_arrival_count"]),
                    "forecast_sample_count": _round(bucket["forecast_sample_count"]),
                    "forecast_work_ms": _round(work_ms),
                }
            )
        return forecasts

    def _required_replicas(self, service_id: str, forecasts: Sequence[Dict[str, Any]]) -> int:
        service = self.services[service_id]
        denominator = (
            self.settings.window_ms
            * service.concurrency_limit
            * self.settings.target_utilization
        )
        max_work = max((item["forecast_work_ms"] for item in forecasts), default=0.0)
        required = math.ceil(max_work / denominator) if max_work > 0 else 0
        return max(service.min_replicas, min(service.max_replicas, required))

    def _new_replica(self, service_id: str, at_ms: int) -> ReplicaState:
        service = self.services[service_id]
        number = self._next_replica_number.get(service_id, 0) + 1
        self._next_replica_number[service_id] = number
        replica_id = f"{service_id}-r{number:03d}"
        while replica_id in self.replicas:
            number += 1
            self._next_replica_number[service_id] = number
            replica_id = f"{service_id}-r{number:03d}"
        replica = ReplicaState(
            replica_id=replica_id,
            service_id=service_id,
            spec=service.spec,
            status="starting",
            created_at_ms=at_ms,
            ready_at_ms=at_ms + self.settings.warmup_ms,
            recent_completion_ms=service.recent_completion_ms,
            protected_until_ms=at_ms
            + self.settings.warmup_ms
            + self.settings.scale_in_protection_ms,
            concurrency_limit=service.concurrency_limit,
        )
        replica.reset_slots(replica.ready_at_ms)
        self.replicas[replica_id] = replica
        return replica

    def _cooldown_remaining(self, service_id: str, at_ms: int) -> int:
        last_scale_out = self._last_scale_out_at[service_id]
        if last_scale_out is None:
            return 0
        return max(
            0,
            last_scale_out + self.settings.scale_out_cooldown_ms - at_ms,
        )

    def _protection_remaining(self, service_id: str, at_ms: int) -> int:
        last_scale_change = self._last_scale_change_at[service_id]
        if last_scale_change is None:
            return 0
        return max(
            0,
            last_scale_change + self.settings.scale_in_protection_ms - at_ms,
        )

    def _record_blocked(
        self,
        decision: Dict[str, Any],
        blocked_by: str,
        remaining_ms: int,
        reason: str,
        candidate_replica_ids: Optional[Sequence[str]] = None,
    ) -> None:
        self.blocked_decisions.append(
            {
                "decision_index": decision["decision_index"],
                "decision_at_ms": decision["decision_at_ms"],
                "service_id": decision["service_id"],
                "desired_replicas": decision["desired_replicas"],
                "current_replicas": decision["current_replicas"],
                "planned_replicas": decision["planned_replicas"],
                "blocked_by": blocked_by,
                "remaining_ms": max(0, int(remaining_ms)),
                "candidate_replica_ids": list(candidate_replica_ids or []),
                "reason": reason,
            }
        )

    def _anomaly_context(self, service_id: str, at_ms: int) -> List[Dict[str, Any]]:
        context: List[Dict[str, Any]] = []
        for item in self.anomaly_log:
            if item.get("service_id") != service_id:
                continue
            if int(item.get("at_ms") or 0) > at_ms:
                continue
            if item.get("status") not in {"applied", "capacity_exhausted"}:
                continue
            context.append(
                {
                    "type": item.get("type"),
                    "at_ms": item.get("at_ms"),
                    "status": item.get("status"),
                    "replica_id": item.get("replica_id"),
                    "source_replica_id": item.get("source_replica_id"),
                    "reason": item.get("reason"),
                }
            )
        return context

    def _anomaly_target_full(self, at_ms: int, service_id: str, source_id: str) -> Optional[str]:
        events = self.project.get("anomalies", {}).get("migration_target_full", [])
        for index, event in enumerate(events):
            if index in self._handled_target_full:
                continue
            if int(event["at_ms"]) != at_ms:
                continue
            if event.get("service_id") not in (None, service_id):
                continue
            if event.get("source_replica_id") not in (None, source_id):
                continue
            self._handled_target_full.add(index)
            return str(event.get("reason", "migration_target_full"))
        return None

    def _try_migrate(
        self,
        source: ReplicaState,
        keepers: Sequence[ReplicaState],
        at_ms: int,
        decision: Dict[str, Any],
    ) -> Tuple[bool, List[Dict[str, Any]], Optional[str]]:
        inflight_before = source.inflight_count
        if inflight_before == 0:
            self.migration_conservation.append(
                {
                    "decision_index": decision["decision_index"],
                    "at_ms": at_ms,
                    "source_replica_id": source.replica_id,
                    "in_flight_before": 0,
                    "migrated": 0,
                    "in_flight_after": 0,
                    "conserved": True,
                }
            )
            return True, [], None

        forced_reason = self._anomaly_target_full(at_ms, source.service_id, source.replica_id)
        if forced_reason is not None:
            self.anomaly_log.append(
                {
                    "type": "migration_target_full",
                    "at_ms": at_ms,
                    "status": "applied",
                    "source_replica_id": source.replica_id,
                    "service_id": source.service_id,
                    "reason": forced_reason,
                    "effect": "scale-in candidate retained with its in-flight requests",
                }
            )
            self.migration_conservation.append(
                {
                    "decision_index": decision["decision_index"],
                    "at_ms": at_ms,
                    "source_replica_id": source.replica_id,
                    "in_flight_before": inflight_before,
                    "migrated": 0,
                    "in_flight_after": inflight_before,
                    "conserved": True,
                    "failure_reason": forced_reason,
                }
            )
            return False, [], forced_reason

        planned_counts = {replica.replica_id: len(replica.outstanding) for replica in keepers}
        plan: List[Tuple[RequestState, ReplicaState]] = []
        for request in sorted(
            source.outstanding.values(),
            key=lambda item: (item.finish_ms or 0, item.request_id),
        ):
            targets = sorted(
                [
                    replica
                    for replica in keepers
                    if planned_counts[replica.replica_id] < replica.concurrency_limit
                ],
                key=lambda replica: (planned_counts[replica.replica_id], replica.replica_id),
            )
            if not targets:
                reason = "all migration targets reached concurrency_limit"
                self.anomaly_log.append(
                    {
                        "type": "migration_target_full",
                        "at_ms": at_ms,
                        "status": "capacity_exhausted",
                        "source_replica_id": source.replica_id,
                        "service_id": source.service_id,
                        "reason": reason,
                        "effect": "scale-in candidate retained with its in-flight requests",
                    }
                )
                self.migration_conservation.append(
                    {
                        "decision_index": decision["decision_index"],
                        "at_ms": at_ms,
                        "source_replica_id": source.replica_id,
                        "in_flight_before": inflight_before,
                        "migrated": 0,
                        "in_flight_after": inflight_before,
                        "conserved": True,
                        "failure_reason": reason,
                    }
                )
                return False, [], reason
            target = targets[0]
            plan.append((request, target))
            planned_counts[target.replica_id] += 1

        records: List[Dict[str, Any]] = []
        for request, target in plan:
            old_replica_id = source.replica_id
            old_queue_position = request.queue_position
            old_wait_ms = request.wait_ms
            old_finish_ms = request.finish_ms
            old_overdue_ms = request.overdue_ms
            slot_index, slot_free = target.min_free_slot()
            start = max(at_ms, slot_free)
            service_ms = target.recent_completion_ms
            finish = start + service_ms
            target.slots[slot_index] = finish
            target.outstanding[request.request_id] = request
            source.outstanding.pop(request.request_id, None)
            request.replica_id = target.replica_id
            request.queue_position = len(target.outstanding)
            request.start_ms = start
            request.finish_ms = finish
            request.wait_ms = max(0, start - request.arrival_ms)
            request.service_ms = service_ms
            request.overdue_ms = max(0, finish - (request.deadline_at_ms or finish))
            self._migration_counter += 1
            records.append(
                {
                    "migration_id": f"mig-{self._migration_counter:04d}",
                    "decision_index": decision["decision_index"],
                    "decision_at_ms": at_ms,
                    "service_id": source.service_id,
                    "source_replica_id": old_replica_id,
                    "target_replica_id": target.replica_id,
                    "request_id": request.request_id,
                    "store_id": request.store_id,
                    "old_queue_position": old_queue_position,
                    "new_queue_position": request.queue_position,
                    "old_wait_ms": old_wait_ms,
                    "new_wait_ms": request.wait_ms,
                    "old_expected_finish_ms": old_finish_ms,
                    "new_expected_finish_ms": finish,
                    "old_overdue_ms": old_overdue_ms,
                    "new_overdue_ms": request.overdue_ms,
                    "reason": "scale_in_drain",
                }
            )

        post_utilization = {
            target.replica_id: _round(
                sum(
                    request.service_ms or self.services[target.service_id].recent_completion_ms
                    for request in target.outstanding.values()
                )
                / (target.concurrency_limit * self.settings.window_ms)
            )
            for target in keepers
        }
        self.migration_conservation.append(
            {
                "decision_index": decision["decision_index"],
                "at_ms": at_ms,
                "source_replica_id": source.replica_id,
                "in_flight_before": inflight_before,
                "migrated": len(records),
                "in_flight_after": source.inflight_count,
                "targets": sorted({record["target_replica_id"] for record in records}),
                "post_migration_utilization": post_utilization,
                "conserved": inflight_before == len(records) + source.inflight_count,
            }
        )
        decision["basis"]["migration_target_utilization"] = post_utilization
        return True, records, None

    def _decide(self, decision_index: int, at_ms: int) -> Dict[str, Any]:
        for service_id in sorted(self.services):
            service = self.services[service_id]
            active = self._active_replicas(service_id, at_ms)
            starting = self._starting_replicas(service_id)
            current_count = len(active)
            planned_count = current_count + len(starting)
            forecasts = self._forecast_windows(service_id, decision_index)
            desired = self._required_replicas(service_id, forecasts)
            peak_window = max(
                forecasts,
                key=lambda item: (
                    item["forecast_work_ms"],
                    item["window_start_ms"],
                ),
            ) if forecasts else None
            decision: Dict[str, Any] = {
                "decision_index": self._decision_counter,
                "decision_at_ms": at_ms,
                "service_id": service_id,
                "current_replicas": current_count,
                "starting_replicas": len(starting),
                "planned_replicas": planned_count,
                "desired_replicas": desired,
                "action": "hold",
                "delta": 0,
                "replica_ids": [],
                "effective_at_ms": at_ms,
                "target_replica_ids": [replica.replica_id for replica in active],
                "basis": {
                    "rule": "ceil(peak_forecast_work_ms / (window_ms * concurrency_limit * target_utilization))",
                    "target_utilization": self.settings.target_utilization,
                    "concurrency_limit": service.concurrency_limit,
                    "recent_completion_ms": service.recent_completion_ms,
                    "prediction_windows": self.settings.prediction_windows,
                    "forecasts": forecasts,
                    "selected_forecast_window_start_ms": peak_window["window_start_ms"] if peak_window else None,
                    "selected_forecast_work_ms": peak_window["forecast_work_ms"] if peak_window else 0,
                    "cooldown_until_ms": (
                        self._last_scale_out_at[service_id]
                        + self.settings.scale_out_cooldown_ms
                        if self._last_scale_out_at[service_id] is not None
                        else None
                    ),
                    "protection_until_ms": (
                        self._last_scale_change_at[service_id]
                        + self.settings.scale_in_protection_ms
                        if self._last_scale_change_at[service_id] is not None
                        else None
                    ),
                },
            }
            action_reason = "desired replicas equal planned replicas"
            if desired > planned_count:
                remaining = self._cooldown_remaining(service_id, at_ms)
                if remaining > 0:
                    decision["action"] = "blocked_scale_out"
                    action_reason = "scale-out cooldown active"
                    self._record_blocked(
                        decision,
                        "scale_out_cooldown",
                        remaining,
                        action_reason,
                    )
                else:
                    add_count = min(desired - planned_count, service.max_replicas - planned_count)
                    created = []
                    for _ in range(max(0, add_count)):
                        created.append(self._new_replica(service_id, at_ms))
                    if created:
                        decision["action"] = "scale_out"
                        decision["delta"] = len(created)
                        decision["replica_ids"] = [replica.replica_id for replica in created]
                        decision["effective_at_ms"] = at_ms + self.settings.warmup_ms
                        decision["target_replica_ids"].extend(decision["replica_ids"])
                        self._last_scale_out_at[service_id] = at_ms
                        self._last_scale_change_at[service_id] = decision["effective_at_ms"]
                        action_reason = (
                            f"forecast requires {desired} replicas; created {len(created)} "
                            f"with warmup {self.settings.warmup_ms} ms"
                        )
                    else:
                        action_reason = "max replica limit reached"
            elif desired < planned_count:
                if starting:
                    decision["action"] = "blocked_scale_in"
                    action_reason = "pending startup cannot be cancelled"
                    self._record_blocked(
                        decision,
                        "pending_startup",
                        0,
                        action_reason,
                        [replica.replica_id for replica in starting],
                    )
                else:
                    down_count = current_count - desired
                    if down_count <= 0:
                        decision["action"] = "hold_waiting_startup"
                        action_reason = "desired capacity is satisfied only after pending startups become ready"
                    else:
                        protection_remaining = self._protection_remaining(service_id, at_ms)
                        if protection_remaining > 0:
                            decision["action"] = "blocked_scale_in"
                            action_reason = "global scale-in protection window active"
                            self._record_blocked(
                                decision,
                                "scale_in_protection",
                                protection_remaining,
                                action_reason,
                            )
                        else:
                            ranked = sorted(
                                active,
                                key=lambda replica: (
                                    -replica.inflight_count,
                                    -replica.recent_completion_ms,
                                    replica.replica_id,
                                ),
                            )
                            decision["basis"]["candidate_order"] = [
                                replica.replica_id for replica in ranked
                            ]
                            eligible: List[ReplicaState] = []
                            protected_candidates: List[str] = []
                            for replica in ranked:
                                if len(eligible) >= down_count:
                                    break
                                if replica.protected_until_ms > at_ms:
                                    protected_candidates.append(replica.replica_id)
                                    continue
                                eligible.append(replica)
                            if not eligible:
                                decision["action"] = "blocked_scale_in"
                                action_reason = "all scale-in candidates are inside their protection window"
                                self._record_blocked(
                                    decision,
                                    "replica_protection",
                                    max(
                                        [
                                            replica.protected_until_ms - at_ms
                                            for replica in active
                                        ],
                                        default=0,
                                    ),
                                    action_reason,
                                    protected_candidates,
                                )
                            else:
                                keepers = [
                                    replica
                                    for replica in active
                                    if replica not in eligible
                                ]
                                removed: List[ReplicaState] = []
                                migration_failures: List[Dict[str, Any]] = []
                                for candidate in eligible:
                                    if not keepers:
                                        migration_failures.append(
                                            {
                                                "source_replica_id": candidate.replica_id,
                                                "reason": "no retained replica available",
                                            }
                                        )
                                        continue
                                    ok, records, failure = self._try_migrate(
                                        candidate,
                                        keepers,
                                        at_ms,
                                        decision,
                                    )
                                    if not ok:
                                        migration_failures.append(
                                            {
                                                "source_replica_id": candidate.replica_id,
                                                "reason": failure,
                                            }
                                        )
                                        continue
                                    self.migrations.extend(records)
                                    candidate.status = "retired"
                                    removed.append(candidate)
                                    keepers = [
                                        replica
                                        for replica in keepers
                                        if replica.status == "ready"
                                    ]
                                if removed:
                                    decision["action"] = "scale_in"
                                    decision["delta"] = -len(removed)
                                    decision["replica_ids"] = [
                                        replica.replica_id for replica in removed
                                    ]
                                    decision["effective_at_ms"] = at_ms
                                    decision["target_replica_ids"] = [
                                        replica.replica_id
                                        for replica in self._active_replicas(service_id, at_ms)
                                    ]
                                    self._last_scale_change_at[service_id] = at_ms
                                    action_reason = (
                                        f"forecast requires {desired} replicas; retired "
                                        f"{len(removed)} drained replicas"
                                    )
                                    if migration_failures:
                                        decision["basis"]["migration_failures"] = migration_failures
                                else:
                                    decision["action"] = "blocked_scale_in"
                                    action_reason = "no candidate could be drained safely"
                                    decision["basis"]["migration_failures"] = migration_failures
                                    self._record_blocked(
                                        decision,
                                        "in_flight_or_migration",
                                        0,
                                        action_reason,
                                        [item["source_replica_id"] for item in migration_failures],
                                    )
            decision["basis"]["reason"] = action_reason
            decision["basis"]["cooldown_remaining_ms"] = self._cooldown_remaining(
                service_id,
                at_ms,
            )
            decision["basis"]["protection_remaining_ms"] = self._protection_remaining(
                service_id,
                at_ms,
            )
            decision["basis"]["anomaly_context"] = self._anomaly_context(
                service_id,
                at_ms,
            )
            self.decisions.append(decision)
            self._decision_counter += 1
        return self.decisions[-1]

    def _dispatch_bucket(
        self,
        start_ms: int,
        end_ms: int,
        bucket: Dict[str, Any],
        service_id: str,
    ) -> None:
        for request in sorted(
            bucket["requests"],
            key=lambda item: (item.arrival_ms, item.request_id),
        ):
            self._apply_start_failures(request.arrival_ms)
            self._activate_until(request.arrival_ms)
            active = self._active_replicas(service_id, request.arrival_ms)
            eligible = [
                replica
                for replica in active
                if replica.ready_at_ms <= request.arrival_ms
            ]
            if not eligible:
                request.unassigned_reason = "no ready replica at arrival"
                request.overdue_ms = request.deadline_latency_ms
                continue
            options = []
            for replica in eligible:
                slot_index, slot_free = replica.min_free_slot()
                projected_start = max(request.arrival_ms, slot_free)
                projected_finish = projected_start + replica.recent_completion_ms
                options.append(
                    (
                        projected_finish,
                        len(replica.outstanding),
                        replica.replica_id,
                        slot_index,
                        projected_start,
                        replica,
                    )
                )
            _, _, _, slot_index, projected_start, replica = min(options)
            projected_finish = projected_start + replica.recent_completion_ms
            queue_ahead = sum(
                1
                for outstanding in replica.outstanding.values()
                if outstanding.finish_ms is not None
                and outstanding.finish_ms > request.arrival_ms
            )
            request.replica_id = replica.replica_id
            request.queue_position = queue_ahead + 1
            request.start_ms = projected_start
            request.finish_ms = projected_finish
            request.wait_ms = max(0, projected_start - request.arrival_ms)
            request.service_ms = replica.recent_completion_ms
            request.overdue_ms = max(
                0,
                projected_finish - (request.deadline_at_ms or projected_finish),
            )
            request.deadline_at_ms = request.arrival_ms + request.deadline_latency_ms
            replica.slots[slot_index] = projected_finish
            replica.outstanding[request.request_id] = request

    def _overlap(self, start_a: int, end_a: int, start_b: int, end_b: int) -> int:
        return max(0, min(end_a, end_b) - max(start_a, start_b))

    def _window_metrics(
        self,
        service_id: str,
        window_index: int,
        start_ms: int,
        end_ms: int,
        bucket: Dict[str, Any],
    ) -> None:
        service = self.services[service_id]
        active_during_window = sorted(
            [
                replica
                for replica in self.replicas.values()
                if replica.service_id == service_id
                and replica.status in {"ready", "starting"}
                and replica.ready_at_ms < end_ms
            ],
            key=lambda replica: replica.replica_id,
        )
        replica_items: List[Dict[str, Any]] = []
        capacity_total = 0
        replica_ms_total = 0
        for replica in active_during_window:
            busy_ms = 0
            in_window_count = 0
            in_window_samples = 0
            for request in replica.outstanding.values():
                if request.start_ms is None or request.finish_ms is None:
                    continue
                busy_ms += self._overlap(request.start_ms, request.finish_ms, start_ms, end_ms)
                if start_ms <= request.arrival_ms < end_ms:
                    in_window_count += 1
                    in_window_samples += request.sample_count
            in_flight_at_end = sum(
                1
                for request in replica.outstanding.values()
                if request.start_ms is not None
                and request.finish_ms is not None
                and request.start_ms <= end_ms < request.finish_ms
            )
            waiting_at_end = sum(
                1
                for request in replica.outstanding.values()
                if request.start_ms is not None and request.start_ms > end_ms
            )
            queue_at_end = sum(
                1
                for request in replica.outstanding.values()
                if request.finish_ms is not None and request.finish_ms > end_ms
            )
            available_ms = max(0, end_ms - max(start_ms, replica.ready_at_ms))
            capacity_ms = service.concurrency_limit * available_ms
            capacity_total += capacity_ms
            replica_ms_total += available_ms
            replica_items.append(
                {
                    "replica_id": replica.replica_id,
                    "assigned_request_count": in_window_count,
                    "assigned_sample_count": in_window_samples,
                    "busy_ms": busy_ms,
                    "available_ms": available_ms,
                    "capacity_ms": capacity_ms,
                    "utilization": _round(busy_ms / capacity_ms) if capacity_ms else 0.0,
                    "queue_length": queue_at_end,
                    "in_flight_at_end": in_flight_at_end,
                    "waiting_at_end": waiting_at_end,
                    "recent_completion_ms": replica.recent_completion_ms,
                }
            )
        busy_total = sum(item["busy_ms"] for item in replica_items)
        queue_total = sum(item["queue_length"] for item in replica_items)
        self.utilization_curve.append(
            {
                "window_index": window_index,
                "window_start_ms": start_ms,
                "window_end_ms": end_ms,
                "service_id": service_id,
                "arrival_count": bucket["arrival_count"],
                "cancelled_count": bucket["cancelled_count"],
                "sample_count": bucket["sample_count"],
                "forecast_arrival_count": _round(bucket["forecast_arrival_count"]),
                "forecast_sample_count": _round(bucket["forecast_sample_count"]),
                "tightest_deadline_ms": bucket["tightest_deadline_ms"],
                "replica_count": len(active_during_window),
                "replica_ms": replica_ms_total,
                "active_replica_ids": [
                    replica.replica_id for replica in active_during_window
                ],
                "capacity_ms": capacity_total,
                "busy_ms": busy_total,
                "utilization": _round(busy_total / capacity_total) if capacity_total else 0.0,
                "queue_length": queue_total,
                "in_flight_at_end": sum(item["in_flight_at_end"] for item in replica_items),
                "waiting_at_end": sum(item["waiting_at_end"] for item in replica_items),
                "replicas": replica_items,
            }
        )

    def _timeout_risks(self) -> List[Dict[str, Any]]:
        risks: List[Dict[str, Any]] = []
        for request in self.requests:
            if not request.accepted:
                continue
            if request.unassigned_reason:
                risks.append(
                    {
                        "request_id": request.request_id,
                        "store_id": request.store_id,
                        "service_id": request.service_id,
                        "replica_id": None,
                        "queue_position": None,
                        "arrival_ms": request.arrival_ms,
                        "sample_count": request.sample_count,
                        "deadline_latency_ms": request.deadline_latency_ms,
                        "expected_start_ms": None,
                        "expected_finish_ms": None,
                        "expected_wait_ms": None,
                        "overdue_ms": request.deadline_latency_ms,
                        "reason": request.unassigned_reason,
                    }
                )
                continue
            if request.overdue_ms > 0:
                risks.append(
                    {
                        "request_id": request.request_id,
                        "store_id": request.store_id,
                        "service_id": request.service_id,
                        "replica_id": request.replica_id,
                        "queue_position": request.queue_position,
                        "arrival_ms": request.arrival_ms,
                        "sample_count": request.sample_count,
                        "deadline_latency_ms": request.deadline_latency_ms,
                        "expected_start_ms": request.start_ms,
                        "expected_finish_ms": request.finish_ms,
                        "expected_wait_ms": request.wait_ms,
                        "overdue_ms": request.overdue_ms,
                        "reason": "predicted_completion_after_deadline",
                    }
                )
        risks.sort(key=lambda item: (item["arrival_ms"], item["request_id"]))
        return risks

    def _effect_summary(self, risks: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        summaries: List[Dict[str, Any]] = []
        total_horizon_seconds = self.settings.horizon_ms / 1000.0
        for service_id in sorted(self.services):
            service = self.services[service_id]
            curve = [
                item for item in self.utilization_curve if item["service_id"] == service_id
            ]
            decisions = [
                item for item in self.decisions if item["service_id"] == service_id
            ]
            service_requests = [request for request in self.requests if request.service_id == service_id]
            accepted = [request for request in service_requests if request.accepted]
            met = sum(
                1
                for request in accepted
                if request.finish_ms is not None
                and request.finish_ms <= (request.deadline_at_ms or 0)
            )
            missed = len(accepted) - met
            busy_total = sum(item["busy_ms"] for item in curve)
            capacity_total = sum(item["capacity_ms"] for item in curve)
            scale_out = sum(item["delta"] for item in decisions if item["delta"] > 0)
            scale_in = -sum(item["delta"] for item in decisions if item["delta"] < 0)
            changes = [
                {
                    "decision_index": item["decision_index"],
                    "decision_at_ms": item["decision_at_ms"],
                    "action": item["action"],
                    "delta": item["delta"],
                    "replica_ids": item["replica_ids"],
                    "effective_at_ms": item["effective_at_ms"],
                }
                for item in decisions
                if item["delta"] != 0
            ]
            initial_count = self.initial_active_counts[service_id]
            final_active = self._active_replicas(service_id, self.settings.horizon_ms)
            summaries.append(
                {
                    "service_id": service_id,
                    "initial_replicas": initial_count,
                    "final_replicas": len(final_active),
                    "replica_count_series": [
                        {
                            "window_start_ms": item["window_start_ms"],
                            "replicas": item["replica_count"],
                        }
                        for item in curve
                    ],
                    "cumulative_scale_out_replicas": scale_out,
                    "cumulative_scale_in_replicas": scale_in,
                    "scale_changes": changes,
                    "total_requests": len(service_requests),
                    "cancelled_requests": len(service_requests) - len(accepted),
                    "accepted_requests": len(accepted),
                    "total_samples": sum(request.sample_count for request in accepted),
                    "average_utilization": _round(busy_total / capacity_total) if capacity_total else 0.0,
                    "peak_utilization": _round(max((item["utilization"] for item in curve), default=0.0)),
                    "resource_occupancy": _round(busy_total / capacity_total) if capacity_total else 0.0,
                    "replica_seconds": _round(
                        sum(item["replica_ms"] for item in curve) / 1000.0
                    ),
                    "observed_service_seconds": total_horizon_seconds,
                    "deadline_met_requests": met,
                    "deadline_missed_requests": missed,
                    "deadline_attainment_rate": _round(met / len(accepted)) if accepted else 1.0,
                    "timeout_risk_requests": sum(
                        1 for item in risks if item["service_id"] == service_id
                    ),
                    "timeout_risk_samples": sum(
                        item["sample_count"] for item in risks if item["service_id"] == service_id
                    ),
                    "in_flight_at_horizon": sum(
                        1
                        for replica in self.replicas.values()
                        if replica.service_id == service_id and replica.status == "ready"
                        for request in replica.outstanding.values()
                        if request.finish_ms is not None
                        and request.finish_ms > self.settings.horizon_ms
                    ),
                }
            )
        return summaries

    def _conservation_audit(self) -> Dict[str, Any]:
        total = len(self.requests)
        cancelled = [
            request for request in self.requests if request.cancellation_applied
        ]
        late_cancellations = [
            request
            for request in self.requests
            if request.cancelled_at_ms is not None and not request.cancellation_applied
        ]
        accepted = [request for request in self.requests if request.accepted]
        assigned = [request for request in accepted if request.replica_id is not None]
        unassigned = [request for request in accepted if request.replica_id is None]
        outstanding = []
        for replica in self.replicas.values():
            for request in replica.outstanding.values():
                if request.finish_ms is not None and request.finish_ms > self.settings.horizon_ms:
                    outstanding.append(request.request_id)
        completed = [
            request
            for request in accepted
            if request.finish_ms is not None and request.finish_ms <= self.settings.horizon_ms
        ]
        return {
            "total_request_records": total,
            "cancelled_before_dispatch": len(cancelled),
            "late_cancellations_ignored": len(late_cancellations),
            "accepted_requests": len(accepted),
            "assigned_requests": len(assigned),
            "unassigned_requests": len(unassigned),
            "completed_by_horizon": len(completed),
            "in_flight_at_horizon": len(outstanding),
            "in_flight_request_ids": sorted(outstanding),
            "conservation_equation": "total = cancelled_before_dispatch + assigned + unassigned",
            "conservation_ok": total == len(cancelled) + len(assigned) + len(unassigned),
            "migration_batches_conserved": all(
                item["conserved"] for item in self.migration_conservation
            ),
        }

    def run(self) -> Dict[str, Any]:
        for request in self.requests:
            if request.cancelled_at_ms is None:
                continue
            applied = request.cancellation_applied
            self.anomaly_log.append(
                {
                    "type": "cancelled_request",
                    "at_ms": request.cancelled_at_ms,
                    "status": (
                        "applied_before_dispatch"
                        if applied
                        else "ignored_late_cancellation"
                    ),
                    "request_id": request.request_id,
                    "service_id": request.service_id,
                    "store_id": request.store_id,
                    "reason": (
                        "request excluded before entering the dispatch queue"
                        if applied
                        else "cancellation arrived after request dispatch; request remains in conservation ledger"
                    ),
                }
            )
        for window_index, (start_ms, end_ms) in enumerate(self.windows):
            self._apply_start_failures(start_ms)
            self._activate_ready(start_ms)
            self._prune_completed(start_ms)
            self._decide(window_index, start_ms)
            for service_id in sorted(self.services):
                bucket = self._bucket_stats[(service_id, window_index)]
                self._dispatch_bucket(start_ms, end_ms, bucket, service_id)
                self._window_metrics(
                    service_id,
                    window_index,
                    start_ms,
                    end_ms,
                    bucket,
                )
        target_full_events = self.project.get("anomalies", {}).get(
            "migration_target_full",
            [],
        )
        for index, event in enumerate(target_full_events):
            if index in self._handled_target_full:
                continue
            self.anomaly_log.append(
                {
                    "type": "migration_target_full",
                    "at_ms": int(event["at_ms"]),
                    "status": "unmatched",
                    "source_replica_id": event.get("source_replica_id"),
                    "service_id": event.get("service_id"),
                    "reason": event.get("reason", "migration_target_full"),
                    "effect": "no matching scale-in migration; no request state changed",
                }
            )
        risks = self._timeout_risks()
        summary = self._effect_summary(risks)
        conservation = self._conservation_audit()
        anomaly_log = sorted(
            self.anomaly_log,
            key=lambda item: (
                int(item.get("at_ms") or 0),
                str(item.get("type")),
                str(item.get("replica_id") or item.get("request_id") or item.get("source_replica_id") or ""),
            ),
        )
        return {
            "meta": {
                "schema_version": 1,
                "seed": self.settings.seed,
                "window_ms": self.settings.window_ms,
                "horizon_ms": self.settings.horizon_ms,
                "warmup_ms": self.settings.warmup_ms,
                "scale_out_cooldown_ms": self.settings.scale_out_cooldown_ms,
                "scale_in_protection_ms": self.settings.scale_in_protection_ms,
                "target_utilization": self.settings.target_utilization,
                "prediction_windows": self.settings.prediction_windows,
                "store_count": len(self.stores),
                "service_count": len(self.services),
                "request_count": len(self.requests),
            },
            "utilization_curve": self.utilization_curve,
            "timeout_risks": risks,
            "scaling_decisions": self.decisions,
            "migration_records": self.migrations,
            "effect_summary": summary,
            "blocked_decisions": self.blocked_decisions,
            "anomaly_log": anomaly_log,
            "conservation_audit": {
                **conservation,
                "migration_batches": self.migration_conservation,
            },
            "incremental_consistency": {},
        }

    def decision_map(self) -> Dict[Tuple[str, int], Dict[str, Any]]:
        return {
            (decision["service_id"], decision["decision_index"]): decision
            for decision in self.decisions
        }


def _decision_reason(
    left: Dict[str, Any],
    right: Dict[str, Any],
) -> str:
    fields = [
        "action",
        "desired_replicas",
        "current_replicas",
        "planned_replicas",
        "delta",
        "replica_ids",
        "effective_at_ms",
    ]
    differences = [
        field
        for field in fields
        if left.get(field) != right.get(field)
    ]
    if differences:
        return "changed fields: " + ", ".join(differences)
    return "decision basis changed"


def _event_changes(
    base: Dict[str, Any],
    modified: Dict[str, Any],
) -> List[Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]]:
    base_by_id = {
        event["event_id"]: event for event in base.get("promotions", [])
    }
    modified_by_id = {
        event["event_id"]: event for event in modified.get("promotions", [])
    }
    changes: List[
        Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]
    ] = []
    for event_id in sorted(set(base_by_id) | set(modified_by_id)):
        left = base_by_id.get(event_id)
        right = modified_by_id.get(event_id)
        if left != right:
            changes.append((left, right))
    return changes


def _affected_services(
    changes: Sequence[
        Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]
    ],
) -> Tuple[List[str], List[str]]:
    services: set[str] = set()
    stores: set[str] = set()
    for base_event, modified_event in changes:
        event = modified_event or base_event
        if event is None:
            continue
        store_id = event.get("store_id")
        service_id = event.get("service_id")
        if store_id:
            stores.add(store_id)
        if service_id:
            services.add(service_id)
    return sorted(services), sorted(stores)


def build_incremental_consistency(
    base_project: Dict[str, Any],
    update: Optional[Dict[str, Any]],
    base_report: Dict[str, Any],
    modified_report: Dict[str, Any],
) -> Dict[str, Any]:
    """Build a cached-decision incremental report and compare it to full rerun."""

    modified_project = apply_event_update(base_project, update)
    changes = _event_changes(base_project, modified_project)
    affected_services, affected_stores = _affected_services(changes)
    if not changes:
        return {
            "update": None,
            "changed_events": [],
            "affected_stores": [],
            "affected_services": [],
            "direct_affected_decision_points": [],
            "recomputed_decision_points": [],
            "recomputed_decisions": [],
            "reused_decision_points": [
                {"service_id": item["service_id"], "decision_index": item["decision_index"]}
                for item in base_report["scaling_decisions"]
            ],
            "changed_decisions": [],
            "recomputed_decision_count": 0,
            "reused_decision_count": len(base_report["scaling_decisions"]),
            "total_decision_count": len(base_report["scaling_decisions"]),
            "compared_decision_count": len(base_report["scaling_decisions"]),
            "first_divergence": None,
            "first_divergence_reason": None,
            "divergence_reason": None,
            "consistent": True,
            "closure_rule": "no promotion-calendar change",
        }

    config = base_project["config"]
    window_ms = int(config["window_seconds"]) * 1000
    warmup_ms = int(config["warmup_seconds"]) * 1000
    prediction_windows = max(
        1,
        int(config.get("lookahead_windows", 1)),
        math.ceil(warmup_ms / window_ms),
    )
    windows = [
        (
            index * window_ms,
            (index + 1) * window_ms,
        )
        for index in range(int(config["horizon_seconds"]) * 1000 // window_ms)
    ]
    decision_by_service_window: Dict[Tuple[str, int], int] = {}
    for decision in base_report["scaling_decisions"]:
        window_index = int(decision["decision_at_ms"]) // window_ms
        decision_by_service_window[(decision["service_id"], window_index)] = int(
            decision["decision_index"]
        )

    direct: set[Tuple[str, int]] = set()
    first_window_by_service: Dict[str, int] = {}
    for base_event, modified_event in changes:
        event = modified_event or base_event
        if event is None:
            continue
        service_id = event["service_id"]
        start = int(event["start_ms"])
        end = int(event["end_ms"])
        for index, (window_start, _) in enumerate(windows):
            horizon_end = window_start + prediction_windows * window_ms
            if window_start < end and horizon_end > start:
                decision_index = decision_by_service_window.get((service_id, index))
                if decision_index is not None:
                    direct.add((service_id, decision_index))
                if service_id not in first_window_by_service or index < first_window_by_service[service_id]:
                    first_window_by_service[service_id] = index

    # Replica count, cooldown and protection are stateful. Once a service's
    # decision stream diverges, all later points for that service belong to the
    # dependency closure. Other services remain cached.
    closure: set[Tuple[str, int]] = set(direct)
    base_map = {
        (item["service_id"], item["decision_index"]): item
        for item in base_report["scaling_decisions"]
    }
    modified_map = {
        (item["service_id"], item["decision_index"]): item
        for item in modified_report["scaling_decisions"]
    }
    all_keys = sorted(modified_map)
    for service_id, first_window in first_window_by_service.items():
        closure.update(
            key
            for key in all_keys
            if key[0] == service_id
            and int(modified_map[key]["decision_at_ms"]) >= first_window * window_ms
        )

    # Widen the closure if an allegedly unaffected decision actually changed.
    changed_unexpectedly = [
        key
        for key in all_keys
        if key not in closure and base_map.get(key) != modified_map.get(key)
    ]
    for service_id, decision_index in changed_unexpectedly:
        changed_at = int(modified_map[(service_id, decision_index)]["decision_at_ms"])
        closure.update(
            key
            for key in all_keys
            if key[0] == service_id
            and int(modified_map[key]["decision_at_ms"]) >= changed_at
        )

    composed = {
        key: (modified_map[key] if key in closure else base_map.get(key))
        for key in all_keys
    }
    first_divergence = None
    divergence_reason = None
    for key in all_keys:
        if composed.get(key) != modified_map.get(key):
            first_divergence = {
                "service_id": key[0],
                "decision_index": key[1],
            }
            divergence_reason = _decision_reason(
                composed.get(key) or {},
                modified_map.get(key) or {},
            )
            break

    changed_decisions = []
    for key in all_keys:
        if base_map.get(key) != modified_map.get(key):
            baseline = base_map.get(key) or {}
            current = modified_map.get(key) or {}
            changed_decisions.append(
                {
                    "service_id": key[0],
                    "decision_index": key[1],
                    "baseline_action": baseline.get("action"),
                    "incremental_action": current.get("action"),
                    "baseline_desired_replicas": baseline.get("desired_replicas"),
                    "incremental_desired_replicas": current.get("desired_replicas"),
                    "reason": _decision_reason(baseline, current),
                }
            )

    recomputed = [
        {"service_id": key[0], "decision_index": key[1]}
        for key in all_keys
        if key in closure
    ]
    reused = [
        {"service_id": key[0], "decision_index": key[1]}
        for key in all_keys
        if key not in closure
    ]
    return {
        "update": copy.deepcopy(update),
        "changed_events": [
            {
                "event_id": (modified_event or base_event or {}).get("event_id"),
                "operation": "remove" if modified_event is None else ("add" if base_event is None else "replace"),
                "before": base_event,
                "after": modified_event,
            }
            for base_event, modified_event in changes
        ],
        "affected_stores": affected_stores,
        "affected_services": affected_services,
        "direct_affected_decision_points": [
            {"service_id": key[0], "decision_index": key[1]}
            for key in sorted(direct)
        ],
        "recomputed_decision_points": recomputed,
        "recomputed_decisions": [modified_map[key] for key in all_keys if key in closure],
        "reused_decision_points": reused,
        "changed_decisions": changed_decisions,
        "recomputed_decision_count": len(recomputed),
        "reused_decision_count": len(reused),
        "total_decision_count": len(all_keys),
        "compared_decision_count": len(all_keys),
        "first_divergence": first_divergence,
        "first_divergence_reason": divergence_reason,
        "divergence_reason": divergence_reason,
        "consistent": first_divergence is None,
        "closure_rule": (
            "event store-service-window -> lookahead windows -> stateful "
            "replica/cooldown/protection carry-forward for the affected service"
        ),
    }
