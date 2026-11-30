"""Deterministic discrete-event scheduling engine."""

from __future__ import annotations

import copy
import math
from collections import OrderedDict, defaultdict
from dataclasses import replace

from .errors import ValidationError
from .models import (
    ConfigChange,
    Request,
    ScenarioConfig,
    TenantState,
    WorkItem,
)


EPSILON = 1e-9


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile with deterministic behavior for small samples."""

    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def _round(value: float | None, digits: int = 6):
    if value is None:
        return None
    return round(float(value), digits)


class Scheduler:
    """Runs a single device with tenant quota queues and weighted fair queueing."""

    def __init__(
        self,
        config: ScenarioConfig,
        requests: list[Request],
        changes: list[ConfigChange] | None = None,
        snapshot_at_ms: int | None = None,
    ):
        self.config = config
        self.requests: list[Request] = []
        self.changes: list[ConfigChange] = []
        self.arrivals_by_time: dict[int, list[Request]] = defaultdict(list)
        self.changes_by_time: dict[int, list[ConfigChange]] = defaultdict(list)
        self.records: dict[str, WorkItem] = {}
        self.requests_by_id: dict[str, Request] = {}

        self.tenant_states: OrderedDict[str, TenantState] = OrderedDict()
        for order, tenant in enumerate(config.tenants):
            state = TenantState(
                cfg=tenant,
                order=order,
                iops_tokens=tenant.iops_limit
                * tenant.burst_window_ms
                / 1000.0,
                bandwidth_tokens=(
                    tenant.bandwidth_limit_mbps
                    * 1_000_000.0
                    / 8.0
                    * tenant.burst_window_ms
                    / 1000.0
                ),
            )
            self.tenant_states[tenant.tenant_id] = state

        self.now = 0.0
        self.device_free_ms = 0.0
        self.next_window_index = 0
        self.dispatch_sequence = 0
        self.window_usage: dict[tuple[int, str], dict[str, float]] = {}
        self.window_records: list[dict] = []
        self.suppression_ledger: list[dict] = []
        self.blocking_events: list[dict] = []
        self.starvation_alerts: list[dict] = []
        self.config_change_ledger: list[dict] = []
        self.finished = False
        self.snapshot_at_ms = snapshot_at_ms
        self.captured_snapshot: Scheduler | None = None
        self.resumed_from_ms: int | None = None

        self._add_requests(requests)
        self._add_changes(changes or [])

    @property
    def block_size_bytes(self) -> float:
        return self.config.device.block_size_kb * 1024.0

    def _add_requests(self, requests: list[Request]) -> None:
        errors: list[str] = []
        for item in requests:
            if item.request_id in self.requests_by_id:
                errors.append(f"duplicate request_id: {item.request_id}")
            if item.tenant_id not in self.tenant_states:
                errors.append(
                    f"request {item.request_id} references unknown tenant "
                    f"{item.tenant_id}"
                )
        if errors:
            raise ValidationError(errors)
        for item in requests:
            self.requests.append(item)
            self.requests_by_id[item.request_id] = item
            self.arrivals_by_time[item.arrival_ms].append(item)
        for batch in self.arrivals_by_time.values():
            batch.sort(key=lambda item: item.input_order)

    def _add_changes(self, changes: list[ConfigChange]) -> None:
        for change in changes:
            if change.tenant_id not in self.tenant_states:
                raise ValidationError(
                    [f"change references unknown tenant {change.tenant_id}"]
                )
            self.changes.append(change)
            self.changes_by_time[change.at_ms].append(change)
        for batch in self.changes_by_time.values():
            batch.sort(key=lambda item: item.change_order)
        self.changes.sort(key=lambda item: (item.at_ms, item.change_order))

    def _refill(self, state: TenantState, at_ms: float) -> None:
        elapsed = max(0.0, at_ms - state.last_refill_ms)
        if elapsed:
            state.iops_tokens = min(
                state.iops_capacity,
                state.iops_tokens
                + state.cfg.iops_limit * elapsed / 1000.0,
            )
            state.bandwidth_tokens = min(
                state.bandwidth_capacity_bytes,
                state.bandwidth_tokens
                + state.cfg.bandwidth_limit_mbps
                * 1_000_000.0
                / 8.0
                * elapsed
                / 1000.0,
            )
            state.last_refill_ms = at_ms
        state.iops_tokens = max(0.0, state.iops_tokens)
        state.bandwidth_tokens = max(0.0, state.bandwidth_tokens)

    def _refill_all(self, at_ms: float) -> None:
        for state in self.tenant_states.values():
            self._refill(state, at_ms)

    def _request_bandwidth_bytes(self, item: WorkItem) -> float:
        return item.request.blocks * self.block_size_bytes

    def _shortfall(self, state: TenantState, item: WorkItem) -> str | None:
        need_bw = self._request_bandwidth_bytes(item)
        iops_missing = state.iops_tokens + EPSILON < 1.0
        bandwidth_missing = state.bandwidth_tokens + EPSILON < need_bw
        if iops_missing and bandwidth_missing:
            return "both"
        if iops_missing:
            return "iops"
        if bandwidth_missing:
            return "bandwidth"
        return None

    def _record_shortfall(self, item: WorkItem, reason: str) -> None:
        item.token_reason = reason
        item.last_shortfall = reason
        item.token_wait_attempts += 1
        if not item.shortfall_history or item.shortfall_history[-1] != reason:
            item.shortfall_history.append(reason)

    def _consume_tokens(self, state: TenantState, item: WorkItem) -> None:
        state.iops_tokens -= 1.0
        state.bandwidth_tokens -= self._request_bandwidth_bytes(item)
        state.iops_tokens = max(0.0, state.iops_tokens)
        state.bandwidth_tokens = max(0.0, state.bandwidth_tokens)
        state.tokens_consumed_iops += 1.0
        state.tokens_consumed_bandwidth_bytes += self._request_bandwidth_bytes(
            item
        )

    def _reject(
        self,
        state: TenantState,
        item: WorkItem,
        reason: str,
        detail: str,
        at_ms: float,
    ) -> None:
        item.stage = "rejected"
        item.decision = "rejected"
        item.final_disposition = "rejected"
        item.reject_reason = reason
        item.reject_detail = detail
        item.rejected_ms = at_ms
        item.token_wait_ms = max(0.0, at_ms - item.request.arrival_ms)
        item.quota_entered_ms = item.request.arrival_ms
        state.rejected += 1

    def _token_ready_time(self, state: TenantState, item: WorkItem) -> float | None:
        need_bw = self._request_bandwidth_bytes(item)
        if need_bw > state.bandwidth_capacity_bytes + EPSILON:
            return None
        if need_bw > 0 and state.cfg.bandwidth_limit_mbps <= 0:
            return None
        iops_delay = 0.0
        if state.iops_tokens + EPSILON < 1.0:
            iops_delay = (1.0 - state.iops_tokens) / (
                state.cfg.iops_limit / 1000.0
            )
        bandwidth_delay = 0.0
        if state.bandwidth_tokens + EPSILON < need_bw:
            bandwidth_delay = (need_bw - state.bandwidth_tokens) / (
                state.cfg.bandwidth_limit_mbps
                * 1_000_000.0
                / 8.0
                / 1000.0
            )
        delay = max(iops_delay, bandwidth_delay)
        if delay <= EPSILON:
            return self.now
        return state.last_refill_ms + delay

    def _admit_to_device(
        self, state: TenantState, item: WorkItem, at_ms: float
    ) -> None:
        item.admitted_ms = at_ms
        item.token_wait_ms = max(0.0, at_ms - item.request.arrival_ms)
        if self._ready_count() < self.config.device.queue_depth:
            item.stage = "ready"
            item.ready_entered_ms = at_ms
            state.ready_queue.append(item)
        else:
            item.stage = "blocked"
            item.blocked_entered_ms = at_ms
            state.blocked_queue.append(item)
            state.device_blocked_count += 1
            priorities = [
                {
                    "tenant_id": item2.request.tenant_id,
                    "priority": self.tenant_states[
                        item2.request.tenant_id
                    ].cfg.priority,
                    "wait_ms": _round(at_ms - item2.admitted_ms)
                    if item2.admitted_ms is not None
                    else 0.0,
                }
                for item2 in self._all_ready_items()
            ]
            oldest_ready_wait = max(
                (entry["wait_ms"] for entry in priorities), default=0.0
            )
            reason = (
                f"device queue depth {self.config.device.queue_depth} reached; "
                f"request priority {state.cfg.priority}; "
                f"oldest ready wait {oldest_ready_wait} ms; "
                "held in priority/age ordering overflow queue, not dropped"
            )
            item.blocking_reason = reason
            item.blocking_evidence = {
                "queue_depth": self.config.device.queue_depth,
                "request_priority": state.cfg.priority,
                "ready_priorities": priorities,
                "oldest_ready_wait_ms": oldest_ready_wait,
                "overflow_order": "priority ascending, then arrival_ms ascending",
            }
            event = {
                "at_ms": _round(at_ms),
                "tenant_id": state.cfg.tenant_id,
                "request_id": item.request.request_id,
                "reason": reason,
                "evidence": item.blocking_evidence,
            }
            self.blocking_events.append(event)

    def _all_ready_items(self) -> list[WorkItem]:
        return [
            item
            for state in self.tenant_states.values()
            for item in state.ready_queue
        ]

    def _ready_count(self) -> int:
        return sum(
            len(state.ready_queue) for state in self.tenant_states.values()
        )

    def _promote_blocked(self, at_ms: float) -> None:
        while self._ready_count() < self.config.device.queue_depth:
            candidates: list[tuple[tuple, TenantState, WorkItem]] = []
            for state in self.tenant_states.values():
                if state.blocked_queue:
                    item = state.blocked_queue[0]
                    key = (
                        state.cfg.priority,
                        item.request.arrival_ms,
                        state.order,
                        item.request.input_order,
                    )
                    candidates.append((key, state, item))
            if not candidates:
                return
            _, state, item = min(candidates, key=lambda entry: entry[0])
            state.blocked_queue.popleft()
            item.stage = "ready"
            item.ready_entered_ms = at_ms
            item.device_blocked_ms = max(
                0.0,
                at_ms
                - (
                    item.blocked_entered_ms
                    if item.blocked_entered_ms is not None
                    else at_ms
                ),
            )
            state.ready_queue.append(item)

    def _process_quota_queues(self, at_ms: float) -> None:
        for state in self.tenant_states.values():
            while state.quota_queue:
                item = state.quota_queue[0]
                reason = self._shortfall(state, item)
                if reason is None:
                    state.quota_queue.popleft()
                    got_tokens_at = at_ms
                    waited = got_tokens_at - item.request.arrival_ms
                    if waited <= EPSILON:
                        item.decision = "immediate"
                        state.immediate += 1
                    else:
                        item.decision = "quota_wait"
                        state.granted_after_wait += 1
                    item.token_reason = "sufficient"
                    self._consume_tokens(state, item)
                    self._admit_to_device(state, item, at_ms)
                    continue

                self._record_shortfall(item, reason)
                item.token_wait_ms = max(
                    0.0, at_ms - item.request.arrival_ms
                )
                if item.decision == "pending":
                    item.decision = "quota_wait"
                    state.quota_queued += 1

                need_bw = self._request_bandwidth_bytes(item)
                impossible = (
                    need_bw > state.bandwidth_capacity_bytes + EPSILON
                )
                if impossible:
                    state.quota_queue.popleft()
                    item.reject_reason = "bandwidth_exceeds_bucket_capacity"
                    self._reject(
                        state,
                        item,
                        "bandwidth_exceeds_bucket_capacity",
                        (
                            f"request needs {need_bw:.0f} bytes but bucket "
                            f"capacity is {state.bandwidth_capacity_bytes:.0f}"
                        ),
                        at_ms,
                    )
                    continue

                if state.suppressed and item.arrived_during_suppression:
                    state.quota_queue.popleft()
                    self._reject(
                        state,
                        item,
                        "suppressed_over_quota",
                        (
                            f"tenant suppressed; token shortfall={reason}; "
                            "new request may only enter the in-quota queue"
                        ),
                        at_ms,
                    )
                    continue

                if at_ms - item.request.arrival_ms >= (
                    self.config.simulation.max_queue_wait_ms
                ):
                    state.quota_queue.popleft()
                    self._reject(
                        state,
                        item,
                        "queue_wait_limit",
                        (
                            f"waited {at_ms - item.request.arrival_ms:.3f} ms "
                            f"with token shortfall={reason}"
                        ),
                        at_ms,
                    )
                    continue
                break

            while (
                len(state.quota_queue)
                > self.config.simulation.max_pending_requests
            ):
                item = state.quota_queue.pop()
                self._reject(
                    state,
                    item,
                    "tenant_pending_limit",
                    (
                        f"tenant pending quota request limit "
                        f"{self.config.simulation.max_pending_requests} exceeded"
                    ),
                    at_ms,
                )

    def _window_index(self, at_ms: float) -> int:
        return max(
            0,
            int(
                math.floor(
                    (at_ms + EPSILON)
                    / self.config.simulation.stats_window_ms
                )
            ),
        )

    def _add_dispatch_usage(self, item: WorkItem, at_ms: float) -> None:
        window = self._window_index(at_ms)
        key = (window, item.request.tenant_id)
        usage = self.window_usage.setdefault(
            key, {"ops": 0.0, "bytes": 0.0}
        )
        usage["ops"] += 1.0
        usage["bytes"] += self._request_bandwidth_bytes(item)

    def _service_duration_ms(self, item: WorkItem) -> float:
        iops_duration = 1000.0 / self.config.device.service_iops
        bytes_per_second = (
            self.config.device.service_bandwidth_mbps * 1_000_000.0 / 8.0
        )
        bandwidth_duration = (
            self._request_bandwidth_bytes(item) / bytes_per_second * 1000.0
        )
        return max(iops_duration, bandwidth_duration)

    def _build_starvation_alert(
        self,
        state: TenantState,
        item: WorkItem,
        started_at: float,
        queue_delay_ms: float,
    ) -> dict:
        token_wait = item.token_wait_ms
        admitted_at = (
            item.admitted_ms
            if item.admitted_ms is not None
            else started_at
        )
        device_wait = max(0.0, started_at - admitted_at)
        blocked_wait = item.device_blocked_ms
        if token_wait >= device_wait and token_wait > EPSILON:
            reason = f"quota_wait:{item.last_shortfall}"
            detail = (
                f"tokens were insufficient ({item.last_shortfall}) for "
                f"{token_wait:.3f} ms"
            )
        elif blocked_wait > EPSILON:
            reason = "device_queue_depth_full"
            detail = (
                f"device queue depth blocked the request for "
                f"{blocked_wait:.3f} ms"
            )
        else:
            reason = "wfq_weighted_deferral"
            detail = (
                "higher-weight or earlier virtual-finish tenants consumed "
                "device service opportunities"
            )
        return {
            "tenant_id": state.cfg.tenant_id,
            "request_id": item.request.request_id,
            "detected_at_ms": _round(started_at),
            "queue_delay_ms": _round(queue_delay_ms),
            "threshold_ms": self.config.simulation.starvation_threshold_ms,
            "reason": reason,
            "detail": detail,
            "trace": {
                "token_wait_ms": _round(token_wait),
                "device_wait_ms": _round(device_wait),
                "device_blocked_ms": _round(blocked_wait),
                "token_shortfall_history": list(item.shortfall_history),
                "wfq_evidence": item.wfq_evidence,
                "blocking_evidence": item.blocking_evidence,
            },
        }

    def _select_wfq(
        self, at_ms: float
    ) -> tuple[TenantState, WorkItem, float] | None:
        candidates: list[tuple[tuple, TenantState, WorkItem]] = []
        for state in self.tenant_states.values():
            if state.ready_queue:
                item = state.ready_queue[0]
                key = (
                    state.vfinish,
                    -state.cfg.priority,
                    state.order,
                    item.request.input_order,
                )
                candidates.append((key, state, item))
        if not candidates:
            return None

        competitors = []
        for _, state, item in candidates:
            competitors.append(
                {
                    "tenant_id": state.cfg.tenant_id,
                    "vfinish": _round(state.vfinish),
                    "weight": state.cfg.weight,
                    "priority": state.cfg.priority,
                    "head_request_id": item.request.request_id,
                    "ready_wait_ms": _round(
                        at_ms
                        - (
                            item.ready_entered_ms
                            if item.ready_entered_ms is not None
                            else at_ms
                        )
                    ),
                }
            )

        _, winner_state, winner = min(candidates, key=lambda entry: entry[0])
        for _, state, item in candidates:
            if state is winner_state:
                continue
            item.wfq_evidence = {
                "at_ms": _round(at_ms),
                "blocked_by_tenant": winner_state.cfg.tenant_id,
                "blocked_by_vfinish": _round(winner_state.vfinish),
                "tenant_vfinish": _round(state.vfinish),
                "winner_weight": winner_state.cfg.weight,
                "winner_priority": winner_state.cfg.priority,
                "competing_heads": competitors,
            }
        return winner_state, winner, winner_state.vfinish

    def _dispatch_one(self, at_ms: float) -> None:
        if at_ms + EPSILON < self.device_free_ms:
            return
        selected = self._select_wfq(at_ms)
        if selected is None:
            return
        state, item, vfinish_before = selected
        state.ready_queue.popleft()

        started_at = max(at_ms, self.device_free_ms)
        service_ms = self._service_duration_ms(item)
        ended_at = started_at + service_ms
        self.device_free_ms = ended_at
        self.dispatch_sequence += 1

        item.stage = "dispatched"
        item.final_disposition = "dispatched"
        item.dispatch_ms = started_at
        item.service_end_ms = ended_at
        item.dispatch_sequence = self.dispatch_sequence
        item.vfinish_before = vfinish_before
        item.vfinish_after = (
            vfinish_before + item.request.blocks / state.cfg.weight
        )
        state.vfinish = item.vfinish_after
        state.dispatched += 1
        state.blocks_dispatched += item.request.blocks
        state.bytes_dispatched += self._request_bandwidth_bytes(item)
        state.last_dispatch_ms = started_at
        admitted_at = (
            item.admitted_ms
            if item.admitted_ms is not None
            else started_at
        )
        item.device_wait_ms = max(0.0, started_at - admitted_at)
        self._add_dispatch_usage(item, started_at)

        queue_delay = started_at - item.request.arrival_ms
        if queue_delay + EPSILON >= (
            self.config.simulation.starvation_threshold_ms
        ):
            self.starvation_alerts.append(
                self._build_starvation_alert(
                    state, item, started_at, queue_delay
                )
            )
        self._promote_blocked(at_ms)

    def _tenant_usage_for_window(
        self, window_index: int, state: TenantState
    ) -> dict:
        usage = self.window_usage.pop(
            (window_index, state.cfg.tenant_id), {"ops": 0.0, "bytes": 0.0}
        )
        seconds = self.config.simulation.stats_window_ms / 1000.0
        actual_iops = usage["ops"] / seconds
        actual_mbps = usage["bytes"] * 8.0 / 1_000_000.0 / seconds
        iops_limit_usage = actual_iops / state.cfg.iops_limit
        bandwidth_limit_usage = (
            actual_mbps / state.cfg.bandwidth_limit_mbps
        )
        return {
            "ops": int(usage["ops"]),
            "bytes": _round(usage["bytes"], 3),
            "actual_iops": _round(actual_iops),
            "actual_bandwidth_mbps": _round(actual_mbps),
            "iops_limit_usage_ratio": _round(iops_limit_usage),
            "bandwidth_limit_usage_ratio": _round(bandwidth_limit_usage),
            "over_iops": usage["ops"]
            > state.cfg.iops_limit * seconds + EPSILON,
            "over_bandwidth": usage["bytes"] * 8.0 / 1_000_000.0
            > state.cfg.bandwidth_limit_mbps * seconds + EPSILON,
        }

    def _bucket_snapshot(self, state: TenantState) -> dict:
        return {
            "iops_tokens": _round(state.iops_tokens),
            "iops_capacity": _round(state.iops_capacity),
            "bandwidth_tokens_bytes": _round(state.bandwidth_tokens, 3),
            "bandwidth_capacity_bytes": _round(
                state.bandwidth_capacity_bytes, 3
            ),
        }

    def _close_window(self, window_index: int) -> None:
        window_ms = self.config.simulation.stats_window_ms
        start_ms = window_index * window_ms
        end_ms = start_ms + window_ms
        usage_by_tenant = {
            tenant_id: self._tenant_usage_for_window(
                window_index, state
            )
            for tenant_id, state in self.tenant_states.items()
        }

        suppress_candidates: list[TenantState] = []
        recover_candidates: list[TenantState] = []
        for tenant_id, state in self.tenant_states.items():
            usage = usage_by_tenant[tenant_id]
            over = usage["over_iops"] or usage["over_bandwidth"]
            if over:
                state.overlimit_streak += 1
                state.low_usage_streak = 0
                state.overlimit_windows += 1
            else:
                state.overlimit_streak = 0

            ratio = self.config.simulation.recovery_usage_ratio
            low = (
                usage["iops_limit_usage_ratio"] <= ratio + EPSILON
                and usage["bandwidth_limit_usage_ratio"] <= ratio + EPSILON
            )
            if state.suppressed:
                if low:
                    state.low_usage_streak += 1
                else:
                    state.low_usage_streak = 0
                if (
                    state.low_usage_streak
                    >= self.config.simulation.recovery_windows
                ):
                    recover_candidates.append(state)
            else:
                state.low_usage_streak = 0
                if (
                    state.overlimit_streak
                    >= self.config.simulation.overlimit_windows
                ):
                    suppress_candidates.append(state)

        actions: list[dict] = []
        suppress_candidates.sort(key=lambda item: (item.cfg.priority, item.order))
        for action_order, state in enumerate(suppress_candidates):
            before = self._bucket_snapshot(state)
            state.suppressed = True
            state.suppression_count += 1
            state.iops_tokens = min(
                state.iops_capacity, max(0.0, state.iops_tokens)
            )
            state.bandwidth_tokens = min(
                state.bandwidth_capacity_bytes,
                max(0.0, state.bandwidth_tokens),
            )
            action = {
                "action": "suppress",
                "action_order": action_order + 1,
                "at_ms": end_ms,
                "window_index": window_index,
                "tenant_id": state.cfg.tenant_id,
                "priority": state.cfg.priority,
                "overlimit_streak": state.overlimit_streak,
                "window_usage": usage_by_tenant[state.cfg.tenant_id],
                "bucket_before": before,
                "bucket_after": self._bucket_snapshot(state),
                "note": "new over-quota requests are suppressed; buckets are not reset",
            }
            self.suppression_ledger.append(action)
            actions.append(action)

        recover_candidates.sort(key=lambda item: (item.cfg.priority, item.order))
        for action_order, state in enumerate(recover_candidates):
            before = self._bucket_snapshot(state)
            state.suppressed = False
            state.recovery_count += 1
            state.low_usage_streak = 0
            state.iops_tokens = min(
                state.iops_capacity, max(0.0, state.iops_tokens)
            )
            state.bandwidth_tokens = min(
                state.bandwidth_capacity_bytes,
                max(0.0, state.bandwidth_tokens),
            )
            action = {
                "action": "recover",
                "action_order": action_order + 1,
                "at_ms": end_ms,
                "window_index": window_index,
                "tenant_id": state.cfg.tenant_id,
                "priority": state.cfg.priority,
                "low_usage_streak": self.config.simulation.recovery_windows,
                "window_usage": usage_by_tenant[state.cfg.tenant_id],
                "bucket_before": before,
                "bucket_after": self._bucket_snapshot(state),
                "note": "bucket preserved and clamped; no synthetic refill",
            }
            self.suppression_ledger.append(action)
            actions.append(action)

        self.window_records.append(
            {
                "window_index": window_index,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "tenants": usage_by_tenant,
                "actions": actions,
            }
        )
        self.next_window_index = window_index + 1

    def _apply_config_changes(self, at_ms: float) -> None:
        changes = self.changes_by_time.pop(int(at_ms), [])
        for change in changes:
            state = self.tenant_states[change.tenant_id]
            before = self._bucket_snapshot(state)
            changes_map = {
                "iops_limit": state.cfg.iops_limit,
                "bandwidth_limit_mbps": state.cfg.bandwidth_limit_mbps,
                "weight": state.cfg.weight,
                "priority": state.cfg.priority,
            }
            changes_map[change.field] = change.value
            state.cfg = replace(
                state.cfg,
                iops_limit=float(changes_map["iops_limit"]),
                bandwidth_limit_mbps=float(
                    changes_map["bandwidth_limit_mbps"]
                ),
                weight=float(changes_map["weight"]),
                priority=int(changes_map["priority"]),
            )
            state.iops_tokens = min(
                state.iops_capacity, max(0.0, state.iops_tokens)
            )
            state.bandwidth_tokens = min(
                state.bandwidth_capacity_bytes,
                max(0.0, state.bandwidth_tokens),
            )
            self.config_change_ledger.append(
                {
                    "at_ms": int(at_ms),
                    "tenant_id": change.tenant_id,
                    "field": change.field,
                    "value": change.value,
                    "bucket_before": before,
                    "bucket_after": self._bucket_snapshot(state),
                }
            )

    def _next_candidates(self) -> list[float]:
        candidates: list[float] = []
        if self.arrivals_by_time:
            candidates.append(float(min(self.arrivals_by_time)))
        if self.changes_by_time:
            candidates.append(float(min(self.changes_by_time)))

        has_pending = any(
            state.quota_queue or state.ready_queue or state.blocked_queue
            for state in self.tenant_states.values()
        )
        any_suppressed = any(
            state.suppressed for state in self.tenant_states.values()
        )
        snapshot_pending = bool(
            self.snapshot_at_ms is not None and self.captured_snapshot is None
        )
        if (
            self.arrivals_by_time
            or self.changes_by_time
            or has_pending
            or any_suppressed
            or snapshot_pending
        ):
            boundary = (
                (self.next_window_index + 1)
                * self.config.simulation.stats_window_ms
            )
            if (
                not snapshot_pending
                or self.snapshot_at_ms is None
                or boundary <= self.snapshot_at_ms
                or boundary <= self.now
            ):
                candidates.append(float(boundary))

        if snapshot_pending:
            target = float(self.snapshot_at_ms)
            if target >= self.now - EPSILON:
                candidates.append(target)

        if self._ready_count() and self.device_free_ms > self.now + EPSILON:
            candidates.append(self.device_free_ms)

        for state in self.tenant_states.values():
            if not state.quota_queue:
                continue
            item = state.quota_queue[0]
            ready_at = self._token_ready_time(state, item)
            if ready_at is not None:
                candidates.append(
                    max(self.now + 1e-6, ready_at)
                    if ready_at <= self.now + EPSILON
                    else ready_at
                )
            deadline = (
                item.request.arrival_ms
                + self.config.simulation.max_queue_wait_ms
            )
            candidates.append(max(self.now, float(deadline)))
        return candidates

    def _capture_snapshot(self) -> None:
        snapshot = copy.deepcopy(self)
        snapshot.captured_snapshot = None
        snapshot.snapshot_at_ms = None
        snapshot.finished = False
        snapshot.resumed_from_ms = (
            self.snapshot_at_ms if self.snapshot_at_ms is not None else None
        )
        self.captured_snapshot = snapshot

    def _has_future_work(self) -> bool:
        if self.arrivals_by_time or self.changes_by_time:
            return True
        if self.snapshot_at_ms is not None and self.captured_snapshot is None:
            return True
        for state in self.tenant_states.values():
            if state.suppressed:
                return True
            if state.quota_queue or state.ready_queue or state.blocked_queue:
                return True
        return False

    def run(self, stop_after_snapshot: bool = False) -> "Scheduler":
        if self.finished:
            return self
        while self._has_future_work():
            candidates = self._next_candidates()
            if not candidates:
                raise RuntimeError(
                    "scheduler has pending work but no advanceable event"
                )
            at_ms = min(candidates)
            if (
                self.snapshot_at_ms is not None
                and self.captured_snapshot is None
                and at_ms >= self.snapshot_at_ms - EPSILON
            ):
                self._capture_snapshot()
                if stop_after_snapshot:
                    self.finished = True
                    return self

            self.now = at_ms
            self._refill_all(at_ms)

            while (
                (self.next_window_index + 1)
                * self.config.simulation.stats_window_ms
                <= at_ms + EPSILON
            ):
                self._close_window(self.next_window_index)

            self._apply_config_changes(at_ms)

            arrival_batch = self.arrivals_by_time.pop(int(at_ms), [])
            if arrival_batch:
                for request in arrival_batch:
                    state = self.tenant_states[request.tenant_id]
                    item = WorkItem(
                        request=request,
                        arrived_during_suppression=state.suppressed,
                        quota_entered_ms=float(request.arrival_ms),
                    )
                    self.records[request.request_id] = item
                    state.received += 1
                    state.quota_queue.append(item)

            self._process_quota_queues(at_ms)
            self._promote_blocked(at_ms)
            self._dispatch_one(at_ms)
            self._promote_blocked(at_ms)

        self.finished = True
        self.starvation_alerts.sort(
            key=lambda item: (
                item["detected_at_ms"],
                item["tenant_id"],
                item["request_id"],
            )
        )
        return self

    def clone_for_incremental(
        self,
        appended_requests: list[Request],
        new_changes: list[ConfigChange] | None,
        affected_ms: int,
    ) -> "Scheduler":
        if self.captured_snapshot is None:
            raise RuntimeError("baseline run did not capture a snapshot")
        clone = copy.deepcopy(self.captured_snapshot)
        clone.captured_snapshot = None
        clone.snapshot_at_ms = None
        clone.finished = False
        clone.resumed_from_ms = affected_ms
        clone._add_requests(appended_requests)
        offset = (
            max((change.change_order for change in clone.changes), default=-1)
            + 1
        )
        reordered = [
            replace(change, change_order=offset + index)
            for index, change in enumerate(new_changes or [])
        ]
        clone._add_changes(reordered)
        return clone

    def _record_row(self, item: WorkItem) -> dict:
        request = item.request
        if item.final_disposition == "dispatched":
            queue_delay = item.dispatch_ms - request.arrival_ms
            end_to_end = item.service_end_ms - request.arrival_ms
            return {
                "record_type": "dispatched",
                "request_id": request.request_id,
                "tenant_id": request.tenant_id,
                "input_order": request.input_order,
                "arrival_ms": request.arrival_ms,
                "blocks": request.blocks,
                "op": request.op,
                "decision": item.decision,
                "token_decision_reason": item.token_reason,
                "token_wait_cause": (
                    item.last_shortfall
                    if item.token_wait_ms > EPSILON
                    else "none"
                ),
                "suppressed_at_arrival": item.arrived_during_suppression,
                "queue_delay_ms": _round(queue_delay),
                "token_wait_ms": _round(item.token_wait_ms),
                "device_wait_ms": _round(item.device_wait_ms),
                "device_blocked_ms": _round(item.device_blocked_ms),
                "service_ms": _round(
                    item.service_end_ms - item.dispatch_ms
                ),
                "end_to_end_ms": _round(end_to_end),
                "dispatch_sequence": item.dispatch_sequence,
                "service_start_ms": _round(item.dispatch_ms),
                "service_end_ms": _round(item.service_end_ms),
                "vfinish_before": _round(item.vfinish_before),
                "vfinish_after": _round(item.vfinish_after),
                "blocking_reason": item.blocking_reason,
                "reject_reason": None,
                "reject_detail": None,
                "trace": {
                    "token_shortfall_history": list(item.shortfall_history),
                    "token_wait_attempts": item.token_wait_attempts,
                    "wfq_evidence": item.wfq_evidence,
                    "blocking_evidence": item.blocking_evidence,
                },
            }

        return {
            "record_type": "rejected",
            "request_id": request.request_id,
            "tenant_id": request.tenant_id,
            "input_order": request.input_order,
            "arrival_ms": request.arrival_ms,
            "blocks": request.blocks,
            "op": request.op,
            "decision": "rejected",
            "token_decision_reason": item.token_reason,
            "token_wait_cause": item.last_shortfall,
            "suppressed_at_arrival": item.arrived_during_suppression,
            "queue_delay_ms": None,
            "token_wait_ms": _round(item.token_wait_ms),
            "device_wait_ms": 0.0,
            "device_blocked_ms": 0.0,
            "service_ms": None,
            "end_to_end_ms": None,
            "dispatch_sequence": None,
            "service_start_ms": None,
            "service_end_ms": None,
            "vfinish_before": None,
            "vfinish_after": None,
            "blocking_reason": None,
            "reject_reason": item.reject_reason,
            "reject_detail": item.reject_detail,
            "rejected_at_ms": _round(item.rejected_ms),
            "trace": {
                "token_shortfall_history": list(item.shortfall_history),
                "token_wait_attempts": item.token_wait_attempts,
            },
        }

    def request_rows(self) -> list[dict]:
        rows = [self._record_row(item) for item in self.records.values()]
        return sorted(rows, key=lambda row: row["input_order"])

    def schedule_rows(self) -> list[dict]:
        rows = [self._record_row(item) for item in self.records.values()]
        dispatched = sorted(
            (row for row in rows if row["record_type"] == "dispatched"),
            key=lambda row: row["dispatch_sequence"],
        )
        rejected = sorted(
            (row for row in rows if row["record_type"] == "rejected"),
            key=lambda row: (row["arrival_ms"], row["input_order"]),
        )
        return dispatched + rejected

    def _ledger_entry(self, state: TenantState) -> dict:
        return {
            "tenant_id": state.cfg.tenant_id,
            "priority": state.cfg.priority,
            "weight": state.cfg.weight,
            "declared_iops_limit": state.cfg.iops_limit,
            "declared_bandwidth_limit_mbps": state.cfg.bandwidth_limit_mbps,
            "burst_window_ms": state.cfg.burst_window_ms,
            "requests_received": state.received,
            "granted": state.immediate + state.granted_after_wait,
            "granted_immediate": state.immediate,
            "queued_for_quota": state.quota_queued,
            "granted_after_quota_wait": state.granted_after_wait,
            "rejected": state.rejected,
            "suppressed_count": state.suppression_count,
            "recovered_count": state.recovery_count,
            "suppressed_at_end": state.suppressed,
            "overlimit_windows": state.overlimit_windows,
            "dispatched": state.dispatched,
            "device_queue_blocked_count": state.device_blocked_count,
            "quota_consumed": {
                "iops_tokens": _round(state.tokens_consumed_iops),
                "bandwidth_bytes": _round(
                    state.tokens_consumed_bandwidth_bytes, 3
                ),
            },
            "delivered": {
                "blocks": state.blocks_dispatched,
                "bandwidth_bytes": _round(state.bytes_dispatched, 3),
            },
            "final_token_balance": self._bucket_snapshot(state),
            "last_dispatch_ms": _round(state.last_dispatch_ms),
        }

    def quota_ledger(self) -> dict:
        tenants = [
            self._ledger_entry(state)
            for state in self.tenant_states.values()
        ]
        return {
            "device": self.config.device.name,
            "totals": {
                "requests": len(self.requests),
                "granted": sum(row["granted"] for row in tenants),
                "dispatched": sum(row["dispatched"] for row in tenants),
                "rejected": sum(row["rejected"] for row in tenants),
                "immediate": sum(row["granted_immediate"] for row in tenants),
                "quota_wait": sum(
                    row["granted_after_quota_wait"] for row in tenants
                ),
                "suppressions": sum(
                    row["suppressed_count"] for row in tenants
                ),
                "recoveries": sum(row["recovered_count"] for row in tenants),
            },
            "tenants": tenants,
        }

    def _latency_fields(self, rows: list[dict]) -> dict:
        if not rows:
            return {
                "queue_delay_p50_ms": None,
                "queue_delay_p90_ms": None,
                "queue_delay_p95_ms": None,
                "queue_delay_p99_ms": None,
                "end_to_end_p50_ms": None,
                "end_to_end_p90_ms": None,
                "end_to_end_p95_ms": None,
                "end_to_end_p99_ms": None,
            }
        queue_values = [float(row["queue_delay_ms"]) for row in rows]
        e2e_values = [float(row["end_to_end_ms"]) for row in rows]
        return {
            "queue_delay_p50_ms": _round(percentile(queue_values, 0.50)),
            "queue_delay_p90_ms": _round(percentile(queue_values, 0.90)),
            "queue_delay_p95_ms": _round(percentile(queue_values, 0.95)),
            "queue_delay_p99_ms": _round(percentile(queue_values, 0.99)),
            "end_to_end_p50_ms": _round(percentile(e2e_values, 0.50)),
            "end_to_end_p90_ms": _round(percentile(e2e_values, 0.90)),
            "end_to_end_p95_ms": _round(percentile(e2e_values, 0.95)),
            "end_to_end_p99_ms": _round(percentile(e2e_values, 0.99)),
        }

    def fairness_report(self) -> dict:
        rows = self.request_rows()
        delivered = [row for row in rows if row["record_type"] == "dispatched"]
        tenant_reports: list[dict] = []
        total_blocks = sum(
            row["blocks"] for row in delivered
        )
        total_weight = sum(
            state.cfg.weight for state in self.tenant_states.values()
        )
        for state in self.tenant_states.values():
            tenant_rows = [
                row
                for row in delivered
                if row["tenant_id"] == state.cfg.tenant_id
            ]
            latency = self._latency_fields(tenant_rows)
            blocks = sum(row["blocks"] for row in tenant_rows)
            weighted_e2e = (
                latency["end_to_end_p50_ms"] / state.cfg.weight
                if latency["end_to_end_p50_ms"] is not None
                else None
            )
            tenant_reports.append(
                {
                    "tenant_id": state.cfg.tenant_id,
                    "priority": state.cfg.priority,
                    "weight": state.cfg.weight,
                    "dispatched": len(tenant_rows),
                    "blocks": blocks,
                    "configured_weight_share": _round(
                        state.cfg.weight / total_weight
                    ),
                    "delivered_block_share": _round(
                        blocks / total_blocks if total_blocks else 0.0
                    ),
                    **latency,
                    "weighted_end_to_end_p50_ms": _round(weighted_e2e),
                }
            )

        weighted_values = [
            row["weighted_end_to_end_p50_ms"]
            for row in tenant_reports
            if row["weighted_end_to_end_p50_ms"] is not None
        ]
        weighted_mean = (
            sum(weighted_values) / len(weighted_values)
            if weighted_values
            else None
        )
        for row in tenant_reports:
            value = row["weighted_end_to_end_p50_ms"]
            row["weighted_delay_deviation_ms"] = _round(
                value - weighted_mean
                if value is not None and weighted_mean is not None
                else None
            )
        deviations = [
            abs(row["weighted_delay_deviation_ms"])
            for row in tenant_reports
            if row["weighted_delay_deviation_ms"] is not None
        ]
        return {
            "percentile_method": "nearest-rank",
            "weighted_latency_definition": (
                "tenant end_to_end_p50_ms divided by tenant weight"
            ),
            "weighted_delay_mean_ms": _round(weighted_mean),
            "weighted_delay_max_abs_deviation_ms": _round(
                max(deviations) if deviations else None
            ),
            "tenants": tenant_reports,
            "starvation_alerts": self.starvation_alerts,
        }

    def run_summary(self) -> dict:
        service_ends = [
            item.service_end_ms
            for item in self.records.values()
            if item.service_end_ms is not None
        ]
        simulation_end = max([self.now, *service_ends])
        return {
            "device": self.config.device.name,
            "schema_version": self.config.schema_version,
            "tenant_order": [
                tenant.tenant_id for tenant in self.config.tenants
            ],
            "request_count": len(self.requests),
            "unique_arrival_batches": len(
                {request.arrival_ms for request in self.requests}
            ),
            "simulation_end_ms": _round(simulation_end),
            "dispatched": sum(
                state.dispatched for state in self.tenant_states.values()
            ),
            "rejected": sum(
                state.rejected for state in self.tenant_states.values()
            ),
            "suppression_events": sum(
                1
                for event in self.suppression_ledger
                if event["action"] == "suppress"
            ),
            "recovery_events": sum(
                1
                for event in self.suppression_ledger
                if event["action"] == "recover"
            ),
            "device_queue_blocking_events": len(self.blocking_events),
            "starvation_alerts": len(self.starvation_alerts),
            "resumed_from_ms": self.resumed_from_ms,
            "completed_stats_windows": len(self.window_records),
        }

    def result(self) -> dict:
        return {
            "summary": self.run_summary(),
            "schedule": self.schedule_rows(),
            "request_outcomes": self.request_rows(),
            "quota_ledger": self.quota_ledger(),
            "fairness": self.fairness_report(),
            "suppression_ledger": self.suppression_ledger,
            "device_queue_blocking": self.blocking_events,
            "statistics_windows": self.window_records,
            "config_changes": self.config_change_ledger,
        }
