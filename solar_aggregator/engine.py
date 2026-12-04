"""Main logical-time simulation kernel."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ScenarioConfig, TopicConfig, load_scenario
from .model import Event
from .validation import group_events_by_topic, load_events


class SimulationError(RuntimeError):
    """Raised when a simulation invariant cannot be preserved."""


HISTORY_KEYS = ("adjustments", "drops", "recoveries", "tick_ledger")


@dataclass
class TopicRuntime:
    config: TopicConfig
    stream: list[Event]
    highest_level: str = ""
    pending: list[Event] = field(default_factory=list)
    arrival_cursor: int = 0
    consumed_total: int = 0
    dropped_total: int = 0
    highest_injected: int = 0
    highest_consumed: int = 0
    highest_dropped: int = 0
    dropped_by_level: dict[str, int] = field(default_factory=dict)
    concurrency: int = 0
    batch: int = 0
    last_adjustment_tick: int = 0
    last_drop_tick: int = -1
    was_elevated: bool = False
    was_degraded: bool = False

    def __post_init__(self) -> None:
        consumer = self.config.consumer
        if self.concurrency == 0:
            self.concurrency = consumer.initial_concurrency
        if self.batch == 0:
            self.batch = consumer.initial_batch
        if self.last_adjustment_tick == 0:
            self.last_adjustment_tick = -self.config.control.hysteresis_ticks
        for level in self.config.level_weights:
            self.dropped_by_level.setdefault(level, 0)

    @property
    def pending_count(self) -> int:
        return len(self.pending)

    def inject_tick(self, tick: int) -> int:
        injected = 0
        while (
            self.arrival_cursor < len(self.stream)
            and self.stream[self.arrival_cursor].arrival_tick == tick
        ):
            event = self.stream[self.arrival_cursor]
            self.pending.append(event)
            self.arrival_cursor += 1
            injected += 1
            if event.level == self.highest_level:
                self.highest_injected += 1
        if self.arrival_cursor < len(self.stream):
            next_tick = self.stream[self.arrival_cursor].arrival_tick
            if next_tick < tick:
                raise SimulationError(
                    f"{self.config.topic}: event stream is behind logical tick {tick} "
                    f"(next arrival {next_tick})"
                )
        return injected

    def snapshot(self) -> dict[str, Any]:
        return {
            "arrival_cursor": self.arrival_cursor,
            "pending": [event.to_dict() for event in self.pending],
            "consumed_total": self.consumed_total,
            "dropped_total": self.dropped_total,
            "highest_injected": self.highest_injected,
            "highest_consumed": self.highest_consumed,
            "highest_dropped": self.highest_dropped,
            "dropped_by_level": dict(self.dropped_by_level),
            "concurrency": self.concurrency,
            "batch": self.batch,
            "last_adjustment_tick": self.last_adjustment_tick,
            "last_drop_tick": self.last_drop_tick,
            "was_elevated": self.was_elevated,
            "was_degraded": self.was_degraded,
        }


@dataclass
class SimulationResult:
    scenario: str
    horizon_ticks: int
    topic_summary: dict[str, Any]
    curves: dict[str, Any]
    ledger: dict[str, Any]
    rejected: list[dict[str, Any]]
    history: dict[str, list[dict[str, Any]]]
    next_tick: int
    snapshot: dict[str, Any]


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


def _target_control(
    backlog: int,
    concurrency: int,
    batch: int,
    limit: int,
    topic_config: TopicConfig,
) -> dict[str, Any]:
    """Integer-only backlog/rate pressure calculation.

    The ratio is backlog divided by the processing rate available *before* this
    adjustment.  The requested scale is ceil(ceil(ratio)/drain_target_ticks),
    so no floating point rounding leaks into control decisions.
    """

    consumer = topic_config.consumer
    processing_rate = min(concurrency * batch, limit)
    denominator = max(1, processing_rate)
    integer_ratio = backlog // denominator
    ceil_ratio = (backlog + denominator - 1) // denominator
    requested_scale = max(
        1, (ceil_ratio + consumer.drain_target_ticks - 1) // consumer.drain_target_ticks
    )
    target_concurrency = _clamp(
        consumer.initial_concurrency * requested_scale,
        consumer.min_concurrency,
        consumer.max_concurrency,
    )
    target_batch = _clamp(
        consumer.initial_batch * requested_scale,
        consumer.min_batch,
        consumer.max_batch,
    )
    return {
        "ratio_numerator": backlog,
        "ratio_denominator": denominator,
        "integer_ratio": integer_ratio,
        "ceil_ratio": ceil_ratio,
        "requested_scale": requested_scale,
        "processing_rate_before": processing_rate,
        "target_concurrency": target_concurrency,
        "target_batch": target_batch,
    }


def _drop_candidates(pending: list[Event], highest_level: str) -> list[Event]:
    return sorted(
        (event for event in pending if event.level != highest_level),
        key=lambda event: (event.severity, event.arrival_tick, event.event_id, event.source_line),
    )


class SimulationEngine:
    def __init__(
        self,
        config: ScenarioConfig,
        events: list[Event],
        rejected: list[dict[str, Any]] | None = None,
        *,
        checkpoint_state: dict[str, Any] | None = None,
    ) -> None:
        self.config = config
        self.events = events
        self.rejected = rejected or []
        self._streams = group_events_by_topic(events)
        self.history: dict[str, list[dict[str, Any]]] = {
            key: [] for key in HISTORY_KEYS
        }
        self.next_tick = 0
        self.topics: dict[str, TopicRuntime] = {}

        for topic in config.topics:
            self.topics[topic.topic] = TopicRuntime(
                config=topic,
                stream=self._streams.get(topic.topic, []),
                highest_level=config.highest_level,
            )

        if checkpoint_state is not None:
            self._restore(checkpoint_state)

    def _restore(self, state: dict[str, Any]) -> None:
        if int(state.get("horizon_ticks", -1)) != self.config.horizon_ticks:
            raise SimulationError("checkpoint horizon does not match scenario")
        self.next_tick = int(state["next_tick"])
        if self.next_tick < 1 or self.next_tick > self.config.horizon_ticks:
            raise SimulationError(f"checkpoint next_tick out of range: {self.next_tick}")

        restored_history = state.get("history", {})
        for key in HISTORY_KEYS:
            value = restored_history.get(key, [])
            if not isinstance(value, list):
                raise SimulationError(f"checkpoint history.{key} is not a list")
            self.history[key] = copy.deepcopy(value)

        topic_states = state.get("topics", {})
        if not isinstance(topic_states, dict):
            raise SimulationError("checkpoint topics must be an object")
        for topic_name, runtime in self.topics.items():
            raw = topic_states.get(topic_name)
            if not isinstance(raw, dict):
                raise SimulationError(f"checkpoint missing topic state for {topic_name}")
            cursor = int(raw["arrival_cursor"])
            if not 0 <= cursor <= len(runtime.stream):
                raise SimulationError(f"{topic_name}: invalid arrival cursor")
            if cursor:
                last_arrival_tick = runtime.stream[cursor - 1].arrival_tick
                if last_arrival_tick >= self.next_tick:
                    raise SimulationError(
                        f"{topic_name}: checkpoint injected a future arrival"
                    )
            pending = [Event.from_dict(item) for item in raw.get("pending", [])]
            pending.sort(key=lambda event: event.ordering_key)
            if len({event.event_id for event in pending}) != len(pending):
                raise SimulationError(f"{topic_name}: duplicate pending event ids")
            source_by_id = {
                event.event_id: event for event in runtime.stream[:cursor]
            }
            for event in pending:
                source = source_by_id.get(event.event_id)
                if source is None:
                    raise SimulationError(
                        f"{topic_name}: pending event not present in source stream"
                    )
                if source.arrival_tick >= self.next_tick:
                    raise SimulationError(
                        f"{topic_name}: pending event arrived after checkpoint"
                    )
            runtime.pending = pending
            runtime.arrival_cursor = cursor
            runtime.consumed_total = int(raw["consumed_total"])
            runtime.dropped_total = int(raw["dropped_total"])
            runtime.highest_injected = int(raw["highest_injected"])
            runtime.highest_consumed = int(raw["highest_consumed"])
            runtime.highest_dropped = int(raw["highest_dropped"])
            runtime.dropped_by_level = {
                str(level): int(count)
                for level, count in raw.get("dropped_by_level", {}).items()
            }
            runtime.concurrency = int(raw["concurrency"])
            runtime.batch = int(raw["batch"])
            runtime.last_adjustment_tick = int(raw["last_adjustment_tick"])
            runtime.last_drop_tick = int(raw["last_drop_tick"])
            runtime.was_elevated = bool(raw["was_elevated"])
            runtime.was_degraded = bool(raw["was_degraded"])

    def advance_to(self, tick_exclusive: int) -> None:
        """Advance logical time but do not cross this exclusive tick."""

        bounded = min(max(tick_exclusive, self.next_tick), self.config.horizon_ticks)
        for tick in range(self.next_tick, bounded):
            for topic in self.config.topics:
                self._advance_topic(tick, self.topics[topic.topic])
            self.next_tick = tick + 1

    def run(self, *, stop_at_tick: int | None = None) -> SimulationResult:
        if stop_at_tick is None:
            tick_exclusive = self.config.horizon_ticks
        else:
            if stop_at_tick < self.next_tick:
                raise SimulationError(
                    f"stop_at_tick {stop_at_tick} is before next tick {self.next_tick}"
                )
            tick_exclusive = min(stop_at_tick + 1, self.config.horizon_ticks)
        self.advance_to(tick_exclusive)
        return self.result()

    def result(self) -> SimulationResult:
        curves = self._build_curves()
        ledger = self._build_ledger()
        summary = self._build_topic_summary(curves)
        snapshot = self.snapshot()
        return SimulationResult(
            scenario=self.config.scenario,
            horizon_ticks=self.config.horizon_ticks,
            topic_summary=summary,
            curves=curves,
            ledger=ledger,
            rejected=self.rejected,
            history=copy.deepcopy(self.history),
            next_tick=self.next_tick,
            snapshot=snapshot,
        )

    def _advance_topic(self, tick: int, runtime: TopicRuntime) -> None:
        topic_config = runtime.config
        consumer = topic_config.consumer
        control = topic_config.control
        previous_waterline = len(runtime.pending)
        arrivals = runtime.inject_tick(tick)
        decision_waterline = len(runtime.pending)
        limit = consumer.limit_at(tick)

        adjustment: dict[str, Any] | None = None
        if (
            tick - runtime.last_adjustment_tick >= control.hysteresis_ticks
        ):
            target = _target_control(
                decision_waterline, runtime.concurrency, runtime.batch, limit, topic_config
            )
            target_concurrency = target["target_concurrency"]
            target_batch = target["target_batch"]
            # Do not contract the consumer while a backlog would still need
            # more than the configured drain window at baseline capacity.  The
            # cooldown window alone can otherwise restore too eagerly and
            # cause an expansion/contraction oscillation around a large queue.
            baseline_rate_at_tick = min(
                consumer.initial_concurrency * consumer.initial_batch, limit
            )
            safe_to_contract = (
                decision_waterline
                <= baseline_rate_at_tick * consumer.drain_target_ticks
            )
            contracting = (
                target_concurrency < runtime.concurrency
                or target_batch < runtime.batch
            )
            if contracting and not safe_to_contract:
                target_concurrency = runtime.concurrency
                target_batch = runtime.batch
            if (
                target_concurrency != runtime.concurrency
                or target_batch != runtime.batch
            ):
                baseline = (
                    target_concurrency == consumer.initial_concurrency
                    and target_batch == consumer.initial_batch
                )
                if baseline:
                    action = "restore"
                elif (
                    target_concurrency > runtime.concurrency
                    or target_batch > runtime.batch
                ):
                    action = "adjust_up"
                else:
                    action = "adjust_down"
                adjustment = {
                    "event": "adjustment",
                    "kind": "consumer_control",
                    "action": action,
                    "tick": tick,
                    "topic": topic_config.topic,
                    "trigger_rule": "backlog_rate_integer_ratio_with_hysteresis",
                    "hysteresis_ticks": control.hysteresis_ticks,
                    "drain_target_ticks": consumer.drain_target_ticks,
                    "ratio_numerator": target["ratio_numerator"],
                    "ratio_denominator": target["ratio_denominator"],
                    "integer_ratio": target["integer_ratio"],
                    "ceil_ratio": target["ceil_ratio"],
                    "requested_scale": target["requested_scale"],
                    "old_concurrency": runtime.concurrency,
                    "new_concurrency": target_concurrency,
                    "old_batch": runtime.batch,
                    "new_batch": target_batch,
                    "old_processing_rate": target["processing_rate_before"],
                    "new_processing_rate": min(
                        target_concurrency * target_batch, limit
                    ),
                    "previous_tick_waterline": previous_waterline,
                    "waterline_before": decision_waterline,
                    "waterline_after": 0,
                }
                runtime.concurrency = target_concurrency
                runtime.batch = target_batch
                runtime.last_adjustment_tick = tick
                runtime.was_elevated = not baseline

        processing_rate = min(runtime.concurrency * runtime.batch, limit)
        consumed = min(len(runtime.pending), processing_rate)
        if consumed:
            consumed_events = runtime.pending[:consumed]
            if any(event.level == runtime.highest_level for event in consumed_events):
                runtime.highest_consumed += sum(
                    1
                    for event in consumed_events
                    if event.level == runtime.highest_level
                )
            runtime.pending = runtime.pending[consumed:]
            runtime.consumed_total += consumed

        waterline_before_drop = len(runtime.pending)
        drop_reason: str | None = None
        drop_need = 0
        if waterline_before_drop > topic_config.capacity:
            drop_reason = "capacity_overflow_guard"
            drop_need = waterline_before_drop - topic_config.capacity
        if waterline_before_drop >= control.drop_watermark:
            if drop_reason is None:
                drop_reason = "watermark_exceeded"
            drop_need = max(drop_need, waterline_before_drop - control.drop_target)

        dropped = 0
        dropped_this_tick: dict[str, int] = {}
        pre_drop_events = copy.copy(runtime.pending)
        if drop_need > 0:
            candidates = _drop_candidates(
                pre_drop_events, runtime.highest_level
            )
            to_drop = candidates[:drop_need]
            if to_drop:
                drop_ids = {event.event_id for event in to_drop}
                for event in to_drop:
                    if event.level == runtime.highest_level:
                        raise SimulationError(
                            f"{topic_config.topic}: highest-level event entered drop list"
                        )
                    runtime.dropped_by_level[event.level] = (
                        runtime.dropped_by_level.get(event.level, 0) + 1
                    )
                    dropped_this_tick[event.level] = (
                        dropped_this_tick.get(event.level, 0) + 1
                    )
                runtime.pending = [
                    event for event in runtime.pending if event.event_id not in drop_ids
                ]
                dropped = len(to_drop)
                runtime.dropped_total += dropped
                runtime.was_degraded = True
                runtime.last_drop_tick = tick

        final_waterline = len(runtime.pending)
        if final_waterline > topic_config.capacity:
            raise SimulationError(
                f"{topic_config.topic}: capacity {topic_config.capacity} cannot be "
                f"preserved (waterline {final_waterline}); highest-level events are "
                "protected and cannot be dropped"
            )

        lag_ticks = 0
        oldest_pending_tick: int | None = None
        if runtime.pending:
            oldest_pending_tick = min(event.arrival_tick for event in runtime.pending)
            lag_ticks = max(0, tick - oldest_pending_tick)

        net_change = final_waterline - previous_waterline
        net_decrease = max(0, previous_waterline - final_waterline)
        net_decrease_from_drop = min(net_decrease, dropped)
        net_decrease_from_consumption = min(
            net_decrease - net_decrease_from_drop, consumed
        )
        decrease_sources: list[str] = []
        if net_decrease_from_consumption:
            decrease_sources.append("consumption")
        if net_decrease_from_drop:
            decrease_sources.append("drop")

        tick_entry = {
            "tick": tick,
            "topic": topic_config.topic,
            "waterline_before": previous_waterline,
            "arrivals": arrivals,
            "waterline_after_arrivals": decision_waterline,
            "concurrency": runtime.concurrency,
            "batch": runtime.batch,
            "processing_limit": limit,
            "processing_rate": processing_rate,
            "control_adjustment": adjustment["action"] if adjustment else None,
            "consumed": consumed,
            "waterline_before_drop": waterline_before_drop,
            "dropped": dropped,
            "dropped_by_level": dict(sorted(dropped_this_tick.items())),
            "waterline_after": final_waterline,
            "lag_ticks": lag_ticks,
            "oldest_pending_tick": oldest_pending_tick,
            "net_change": net_change,
            "reduction_attribution": {
                "arrival_effect": arrivals,
                "consumption_effect": -consumed,
                "drop_effect": -dropped,
                "gross_removal_events": consumed + dropped,
                "net_decrease_events": net_decrease,
                "net_decrease_from_consumption": net_decrease_from_consumption,
                "net_decrease_from_drop": net_decrease_from_drop,
                "decrease_sources": decrease_sources,
            },
            "degraded": runtime.was_degraded,
        }
        self.history["tick_ledger"].append(tick_entry)

        if adjustment is not None:
            adjustment["waterline_after"] = final_waterline
            self.history["adjustments"].append(adjustment)
            if adjustment["action"] == "restore":
                self.history["recoveries"].append(
                    {
                        "event": "recovery",
                        "kind": "consumer_control",
                        "tick": tick,
                        "topic": topic_config.topic,
                        "waterline": final_waterline,
                        "concurrency": runtime.concurrency,
                        "batch": runtime.batch,
                    }
                )

        for level, count in sorted(
            dropped_this_tick.items(),
            key=lambda item: self.config.event_levels[item[0]],
        ):
            self.history["drops"].append(
                {
                    "event": "drop",
                    "kind": "degradation",
                    "tick": tick,
                    "topic": topic_config.topic,
                    "level": level,
                    "severity": self.config.event_levels[level],
                    "count": count,
                    "trigger_waterline": waterline_before_drop,
                    "waterline_after": final_waterline,
                    "trigger_rule": drop_reason,
                    "drop_watermark": control.drop_watermark,
                    "drop_target": control.drop_target,
                    "highest_level_protected": True,
                }
            )

        if (
            runtime.was_degraded
            and dropped == 0
            and final_waterline <= control.recovery_watermark
            and tick - runtime.last_drop_tick >= control.hysteresis_ticks
        ):
            self.history["recoveries"].append(
                {
                    "event": "recovery",
                    "kind": "degradation",
                    "tick": tick,
                    "topic": topic_config.topic,
                    "waterline": final_waterline,
                    "recovery_watermark": control.recovery_watermark,
                    "last_drop_tick": runtime.last_drop_tick,
                }
            )
            runtime.was_degraded = False

    def _build_curves(self) -> dict[str, Any]:
        ticks: list[dict[str, Any]] = []
        grouped: dict[int, dict[str, dict[str, Any]]] = {}
        for entry in self.history["tick_ledger"]:
            grouped.setdefault(entry["tick"], {})[entry["topic"]] = {
                "backlog": entry["waterline_after"],
                "lag_ticks": entry["lag_ticks"],
                "oldest_pending_tick": entry["oldest_pending_tick"],
                "concurrency": entry["concurrency"],
                "batch": entry["batch"],
            }
        for tick in range(self.next_tick):
            ticks.append({"tick": tick, "topics": grouped.get(tick, {})})
        return {
            "schema_version": "1.0",
            "scenario": self.config.scenario,
            "horizon_ticks": self.config.horizon_ticks,
            "ticks": ticks,
        }

    def _build_ledger(self) -> dict[str, Any]:
        reconciliation: dict[str, Any] = {}
        topic_totals: dict[str, Any] = {}
        for topic in self.config.topics:
            runtime = self.topics[topic.topic]
            topic_totals[topic.topic] = {
                "injected": runtime.arrival_cursor,
                "consumed": runtime.consumed_total,
                "dropped": runtime.dropped_total,
                "pending": len(runtime.pending),
                "dropped_by_level": dict(
                    sorted(runtime.dropped_by_level.items())
                ),
                "accounted_events": (
                    runtime.consumed_total + runtime.dropped_total + len(runtime.pending)
                ),
                "accounting_equal": (
                    runtime.consumed_total + runtime.dropped_total + len(runtime.pending)
                    == runtime.arrival_cursor
                ),
            }
            reconciliation[topic.topic] = {
                "highest_level": runtime.highest_level,
                "original_injected": runtime.highest_injected,
                "dropped": runtime.highest_dropped,
                "not_dropped": runtime.highest_injected - runtime.highest_dropped,
                "consumed": runtime.highest_consumed,
                "pending": sum(
                    1
                    for event in runtime.pending
                    if event.level == runtime.highest_level
                ),
                "all_original_injected_not_dropped": (
                    runtime.highest_injected - runtime.highest_dropped
                    == runtime.highest_injected
                ),
            }
        return {
            "schema_version": "1.0",
            "scenario": self.config.scenario,
            "horizon_ticks": self.config.horizon_ticks,
            "level_severity": self.config.event_levels,
            "highest_level": self.config.highest_level,
            "adjustments": copy.deepcopy(self.history["adjustments"]),
            "drops": copy.deepcopy(self.history["drops"]),
            "recoveries": copy.deepcopy(self.history["recoveries"]),
            "tick_ledger": copy.deepcopy(self.history["tick_ledger"]),
            "topic_totals": topic_totals,
            "highest_level_reconciliation": reconciliation,
        }

    def _build_topic_summary(self, curves: dict[str, Any]) -> dict[str, Any]:
        counts_by_topic: dict[str, int] = {topic.topic: 0 for topic in self.config.topics}
        payload_by_topic: dict[str, int] = {topic.topic: 0 for topic in self.config.topics}
        arrivals_by_topic_tick: dict[str, dict[int, int]] = {
            topic.topic: {} for topic in self.config.topics
        }
        for event in self.events:
            counts_by_topic[event.topic] = counts_by_topic.get(event.topic, 0) + 1
            payload_by_topic[event.topic] = (
                payload_by_topic.get(event.topic, 0) + event.payload_bytes
            )
            arrivals_by_topic_tick.setdefault(event.topic, {}).setdefault(
                event.arrival_tick, 0
            )
            arrivals_by_topic_tick[event.topic][event.arrival_tick] += 1

        rejected_by_topic: dict[str, int] = {}
        for reject in self.rejected:
            topic = reject.get("topic")
            if isinstance(topic, str):
                rejected_by_topic[topic] = rejected_by_topic.get(topic, 0) + 1

        topics: list[dict[str, Any]] = []
        for topic in self.config.topics:
            count = counts_by_topic.get(topic.topic, 0)
            payload_total = payload_by_topic.get(topic.topic, 0)
            ticks = arrivals_by_topic_tick.get(topic.topic, {})
            peak = max(ticks.values()) if ticks else 0
            measured_rate = (
                count / self.config.horizon_ticks if self.config.horizon_ticks else 0.0
            )
            declared_rate = topic.arrival_model.get("baseline_rate_per_tick")
            consumer = topic.consumer
            topics.append(
                {
                    "topic": topic.topic,
                    "kind": topic.kind,
                    "event_count": count,
                    "payload_bytes_total": payload_total,
                    "arrival_rate_baseline": {
                        "declared_events_per_tick": declared_rate,
                        "measured_events_per_tick": round(measured_rate, 6),
                        "peak_arrivals_per_tick": peak,
                        "active_ticks": len(ticks),
                        "model": topic.arrival_model,
                    },
                    "consumer_parameters": {
                        **consumer.to_dict(),
                        "baseline_processing_events_per_tick": min(
                            consumer.initial_concurrency * consumer.initial_batch,
                            consumer.processing_limit,
                        ),
                        "maximum_processing_events_per_tick": min(
                            consumer.max_concurrency * consumer.max_batch,
                            consumer.processing_limit,
                        ),
                    },
                    "capacity": topic.capacity,
                    "control": topic.control.to_dict(),
                    "highest_level": max(
                        self.config.event_levels,
                        key=self.config.event_levels.get,
                    ),
                    "final_backlog": curves["ticks"][-1]["topics"][topic.topic][
                        "backlog"
                    ],
                }
            )
        return {
            "schema_version": "1.0",
            "scenario": self.config.scenario,
            "horizon_ticks": self.config.horizon_ticks,
            "seed": self.config.seed,
            "event_levels": self.config.event_levels,
            "highest_level": self.config.highest_level,
            "accepted_event_count": len(self.events),
            "accepted_payload_bytes_total": sum(
                event.payload_bytes for event in self.events
            ),
            "rejected_event_count": len(self.rejected),
            "rejected_by_topic": dict(sorted(rejected_by_topic.items())),
            "topics": topics,
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "scenario": self.config.scenario,
            "horizon_ticks": self.config.horizon_ticks,
            "next_tick": self.next_tick,
            "last_completed_tick": self.next_tick - 1,
            "topics": {
                name: runtime.snapshot() for name, runtime in self.topics.items()
            },
            "history": copy.deepcopy(self.history),
        }


def load_and_run(
    scenario_dir: str | Path,
    *,
    checkpoint_state: dict[str, Any] | None = None,
) -> SimulationResult:
    config, events_path = load_scenario(scenario_dir)
    events, rejected = load_events(events_path, config)
    engine = SimulationEngine(
        config, events, rejected, checkpoint_state=checkpoint_state
    )
    return engine.run()

