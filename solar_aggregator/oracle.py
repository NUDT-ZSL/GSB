"""Independent demand pusher used as the replay truth baseline.

The oracle intentionally uses separate state objects and deque/list based queue
management.  It recomputes consumer targets and degradation decisions from the
event stream rather than trusting the main tick ledger.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import ScenarioConfig, TopicConfig, load_scenario
from .engine import SimulationResult
from .model import Event
from .validation import group_events_by_topic, load_events


class OracleError(RuntimeError):
    """Raised when the oracle cannot preserve a policy invariant."""


@dataclass
class OracleTopic:
    config: TopicConfig
    stream: list[Event]
    pending: list[Event] = field(default_factory=list)
    arrival_cursor: int = 0
    concurrency: int = 0
    batch: int = 0
    last_adjustment_tick: int = 0
    last_drop_tick: int = -1
    highest_injected: int = 0
    highest_dropped: int = 0

    def __post_init__(self) -> None:
        if self.concurrency == 0:
            self.concurrency = self.config.consumer.initial_concurrency
        if self.batch == 0:
            self.batch = self.config.consumer.initial_batch
        if self.last_adjustment_tick == 0:
            self.last_adjustment_tick = -self.config.control.hysteresis_ticks


def _oracle_target(
    backlog: int, concurrency: int, batch: int, limit: int, topic: TopicConfig
) -> dict[str, int]:
    consumer = topic.consumer
    current_rate = concurrency * batch
    if current_rate > limit:
        current_rate = limit
    divisor = current_rate if current_rate > 0 else 1
    ratio_floor = backlog // divisor
    ratio_ceiling = (backlog + divisor - 1) // divisor
    scale = (
        ratio_ceiling + consumer.drain_target_ticks - 1
    ) // consumer.drain_target_ticks
    if scale < 1:
        scale = 1
    desired_concurrency = consumer.initial_concurrency * scale
    if desired_concurrency < consumer.min_concurrency:
        desired_concurrency = consumer.min_concurrency
    elif desired_concurrency > consumer.max_concurrency:
        desired_concurrency = consumer.max_concurrency
    desired_batch = consumer.initial_batch * scale
    if desired_batch < consumer.min_batch:
        desired_batch = consumer.min_batch
    elif desired_batch > consumer.max_batch:
        desired_batch = consumer.max_batch
    return {
        "ratio_numerator": backlog,
        "ratio_denominator": divisor,
        "integer_ratio": ratio_floor,
        "ceil_ratio": ratio_ceiling,
        "requested_scale": scale,
        "processing_rate_before": current_rate,
        "target_concurrency": desired_concurrency,
        "target_batch": desired_batch,
    }


def _select_drops(
    pending: list[Event],
    need: int,
    highest_level: str,
    severities: dict[str, int],
) -> list[Event]:
    if need <= 0:
        return []
    eligible = [event for event in pending if event.level != highest_level]
    eligible.sort(
        key=lambda event: (
            severities[event.level],
            event.arrival_tick,
            event.event_id,
            event.source_line,
        )
    )
    return eligible[:need]


def _record_drops(
    dropped_events: list[Event],
    *,
    tick: int,
    runtime: OracleTopic,
    severities: dict[str, int],
    trigger_waterline: int,
    final_waterline: int,
    drop_reason: str | None,
) -> list[dict[str, Any]]:
    counts: dict[str, int] = defaultdict(int)
    for event in dropped_events:
        counts[event.level] += 1
    control = runtime.config.control
    records: list[dict[str, Any]] = []
    for level, count in sorted(
        counts.items(), key=lambda item: severities[item[0]]
    ):
        records.append(
            {
                "event": "drop",
                "kind": "degradation",
                "tick": tick,
                "topic": runtime.config.topic,
                "level": level,
                "severity": int(severities[level]),
                "count": count,
                "trigger_waterline": trigger_waterline,
                "waterline_after": final_waterline,
                "trigger_rule": drop_reason,
                "drop_watermark": control.drop_watermark,
                "drop_target": control.drop_target,
                "highest_level_protected": True,
            }
        )
    return records


def _main_adjustment_maps(
    result: SimulationResult,
) -> tuple[dict[tuple[int, str], dict[str, Any]], dict[tuple[int, str, str], dict[str, Any]]]:
    adjustments = {
        (entry["tick"], entry["topic"]): entry
        for entry in result.ledger["adjustments"]
    }
    drops = {
        (entry["tick"], entry["topic"], entry["level"]): entry
        for entry in result.ledger["drops"]
    }
    return adjustments, drops


def _compare_dict(
    actual: dict[str, Any] | None,
    expected: dict[str, Any] | None,
    keys: tuple[str, ...],
) -> tuple[bool, dict[str, Any] | None]:
    if actual is None and expected is None:
        return True, None
    if actual is None or expected is None:
        return False, {
            "actual": actual,
            "expected": expected,
            "missing": "actual" if actual is None else "expected",
        }
    for key in keys:
        if actual.get(key) != expected.get(key):
            return False, {
                "field": key,
                "actual": actual.get(key),
                "expected": expected.get(key),
            }
    return True, None


def verify_result(
    config: ScenarioConfig,
    events: list[Event],
    result: SimulationResult,
) -> dict[str, Any]:
    streams = group_events_by_topic(events)
    oracle_topics = {
        topic.topic: OracleTopic(
            config=topic,
            stream=streams.get(topic.topic, []),
        )
        for topic in config.topics
    }
    topic_names = [topic.topic for topic in config.topics]
    tick_count = config.horizon_ticks
    main_backlog = np.full((tick_count, len(topic_names)), -1, dtype=np.int64)
    main_lag = np.full((tick_count, len(topic_names)), -1, dtype=np.int64)
    oracle_backlog = np.full((tick_count, len(topic_names)), -1, dtype=np.int64)
    oracle_lag = np.full((tick_count, len(topic_names)), -1, dtype=np.int64)
    topic_index = {name: index for index, name in enumerate(topic_names)}

    for tick_entry in result.curves["ticks"]:
        tick = int(tick_entry["tick"])
        for topic_name, values in tick_entry["topics"].items():
            column = topic_index[topic_name]
            main_backlog[tick, column] = int(values["backlog"])
            main_lag[tick, column] = int(values["lag_ticks"])

    main_adjustments, main_drops = _main_adjustment_maps(result)
    oracle_adjustments: dict[tuple[int, str], dict[str, Any]] = {}
    oracle_drops: dict[tuple[int, str, str], dict[str, Any]] = {}
    first_mismatch: dict[str, Any] | None = None
    curve_mismatches: list[dict[str, Any]] = []
    adjustment_mismatches: list[dict[str, Any]] = []
    drop_mismatches: list[dict[str, Any]] = []

    def remember_mismatch(candidate: dict[str, Any]) -> None:
        nonlocal first_mismatch
        if first_mismatch is None:
            first_mismatch = candidate
            return
        if candidate["tick"] < first_mismatch["tick"]:
            first_mismatch = candidate

    for tick in range(tick_count):
        for topic_name in topic_names:
            runtime = oracle_topics[topic_name]
            topic_config = runtime.config
            consumer = topic_config.consumer
            control = topic_config.control

            previous_waterline = len(runtime.pending)
            while (
                runtime.arrival_cursor < len(runtime.stream)
                and runtime.stream[runtime.arrival_cursor].arrival_tick == tick
            ):
                event = runtime.stream[runtime.arrival_cursor]
                runtime.pending.append(event)
                runtime.arrival_cursor += 1
                if event.level == config.highest_level:
                    runtime.highest_injected += 1
            decision_waterline = len(runtime.pending)
            limit = consumer.limit_at(tick)

            adjustment_record: dict[str, Any] | None = None
            if tick - runtime.last_adjustment_tick >= control.hysteresis_ticks:
                target = _oracle_target(
                    decision_waterline,
                    runtime.concurrency,
                    runtime.batch,
                    limit,
                    topic_config,
                )
                target_concurrency = target["target_concurrency"]
                target_batch = target["target_batch"]
                baseline_rate_at_tick = min(
                    consumer.initial_concurrency * consumer.initial_batch, limit
                )
                contracting = (
                    target_concurrency < runtime.concurrency
                    or target_batch < runtime.batch
                )
                if (
                    contracting
                    and decision_waterline
                    > baseline_rate_at_tick * consumer.drain_target_ticks
                ):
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
                    adjustment_record = {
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
                        "new_processing_rate": min(target_concurrency * target_batch, limit),
                        "previous_tick_waterline": previous_waterline,
                        "waterline_before": decision_waterline,
                        "waterline_after": 0,
                    }
                    runtime.concurrency = target_concurrency
                    runtime.batch = target_batch
                    runtime.last_adjustment_tick = tick

            processing_rate = min(runtime.concurrency * runtime.batch, limit)
            consumed = min(len(runtime.pending), processing_rate)
            if consumed:
                runtime.pending = runtime.pending[consumed:]

            before_drop = len(runtime.pending)
            reason: str | None = None
            need = 0
            if before_drop > topic_config.capacity:
                reason = "capacity_overflow_guard"
                need = before_drop - topic_config.capacity
            if before_drop >= control.drop_watermark:
                if reason is None:
                    reason = "watermark_exceeded"
                candidate_need = before_drop - control.drop_target
                need = max(need, candidate_need)

            selected = _select_drops(
                runtime.pending, need, config.highest_level, config.event_levels
            )
            if selected:
                drop_ids = {event.event_id for event in selected}
                runtime.pending = [
                    event for event in runtime.pending if event.event_id not in drop_ids
                ]
                for event in selected:
                    if event.level == config.highest_level:
                        raise OracleError("highest-level event selected for drop")

            final_waterline = len(runtime.pending)
            if final_waterline > topic_config.capacity:
                raise OracleError(
                    f"{topic_name}: oracle cannot keep waterline within capacity"
                )
            oldest = min(
                (event.arrival_tick for event in runtime.pending), default=None
            )
            lag = 0 if oldest is None else tick - oldest

            if adjustment_record is not None:
                adjustment_record["waterline_after"] = final_waterline
                oracle_adjustments[(tick, topic_name)] = adjustment_record
            drop_records = _record_drops(
                selected,
                tick=tick,
                runtime=runtime,
                severities=config.event_levels,
                trigger_waterline=before_drop,
                final_waterline=final_waterline,
                drop_reason=reason,
            )
            for record in drop_records:
                oracle_drops[(tick, topic_name, record["level"])] = record

            column = topic_index[topic_name]
            oracle_backlog[tick, column] = final_waterline
            oracle_lag[tick, column] = lag
            main_row = main_backlog[tick, column]
            main_lag_value = main_lag[tick, column]
            if main_row != final_waterline or main_lag_value != lag:
                mismatch = {
                    "tick": tick,
                    "topic": topic_name,
                    "field": (
                        "backlog"
                        if main_row != final_waterline
                        else "lag_ticks"
                    ),
                    "main": int(main_row if main_row != final_waterline else main_lag_value),
                    "oracle": int(final_waterline if main_row != final_waterline else lag),
                }
                curve_mismatches.append(mismatch)
                remember_mismatch(mismatch)

    adjustment_keys = (
        "event",
        "kind",
        "action",
        "hysteresis_ticks",
        "drain_target_ticks",
        "old_concurrency",
        "new_concurrency",
        "old_batch",
        "new_batch",
        "ratio_numerator",
        "ratio_denominator",
        "integer_ratio",
        "ceil_ratio",
        "requested_scale",
        "old_processing_rate",
        "new_processing_rate",
        "previous_tick_waterline",
        "waterline_before",
        "waterline_after",
        "trigger_rule",
    )
    all_adjustment_keys = sorted(
        set(main_adjustments) | set(oracle_adjustments), key=lambda key: key
    )
    for key in all_adjustment_keys:
        actual = main_adjustments.get(key)
        expected = oracle_adjustments.get(key)
        equal, detail = _compare_dict(actual, expected, adjustment_keys)
        if not equal:
            mismatch = {
                "tick": key[0],
                "topic": key[1],
                "field": "adjustment",
                "detail": detail,
            }
            adjustment_mismatches.append(mismatch)
            remember_mismatch(mismatch)

    drop_keys = (
        "event",
        "kind",
        "severity",
        "count",
        "trigger_waterline",
        "waterline_after",
        "trigger_rule",
        "drop_watermark",
        "drop_target",
        "highest_level_protected",
    )
    all_drop_keys = sorted(set(main_drops) | set(oracle_drops), key=lambda key: key)
    for key in all_drop_keys:
        actual = main_drops.get(key)
        expected = oracle_drops.get(key)
        equal, detail = _compare_dict(actual, expected, drop_keys)
        if not equal:
            mismatch = {
                "tick": key[0],
                "topic": key[1],
                "level": key[2],
                "field": "drop",
                "detail": detail,
            }
            drop_mismatches.append(mismatch)
            remember_mismatch(mismatch)

    backlog_diff = np.abs(main_backlog - oracle_backlog)
    lag_diff = np.abs(main_lag - oracle_lag)
    max_backlog_diff = int(backlog_diff.max()) if backlog_diff.size else 0
    max_lag_diff = int(lag_diff.max()) if lag_diff.size else 0
    mean_backlog_diff = float(backlog_diff.mean()) if backlog_diff.size else 0.0
    mean_lag_diff = float(lag_diff.mean()) if lag_diff.size else 0.0
    max_main_backlog = int(main_backlog.max()) if main_backlog.size else 0
    capacity_by_topic = {topic.topic: topic.capacity for topic in config.topics}
    capacity_violations: list[dict[str, Any]] = []
    for tick in range(tick_count):
        for topic_name in topic_names:
            backlog = int(main_backlog[tick, topic_index[topic_name]])
            capacity = capacity_by_topic[topic_name]
            if backlog > capacity:
                capacity_violations.append(
                    {
                        "tick": tick,
                        "topic": topic_name,
                        "waterline": backlog,
                        "capacity": capacity,
                    }
                )

    highest_drops = [
        record
        for record in result.ledger["drops"]
        if record.get("level") == config.highest_level
    ]
    highest_reconciliation = result.ledger["highest_level_reconciliation"]
    highest_reconciled = all(
        entry["not_dropped"] == entry["original_injected"]
        and entry["all_original_injected_not_dropped"]
        for entry in highest_reconciliation.values()
    )
    accounting_ok = all(
        entry["accounting_equal"]
        and entry["accounted_events"] == entry["injected"]
        for entry in result.ledger.get("topic_totals", {}).values()
    )
    ok = (
        not curve_mismatches
        and not adjustment_mismatches
        and not drop_mismatches
        and not capacity_violations
        and not highest_drops
        and highest_reconciled
        and accounting_ok
    )
    return {
        "schema_version": "1.0",
        "scenario": config.scenario,
        "ok": ok,
        "numpy_version": np.__version__,
        "comparison_shape": {
            "ticks": tick_count,
            "topics": len(topic_names),
            "topic_order": topic_names,
        },
        "first_mismatch": first_mismatch,
        "curve_comparison": {
            "mismatch_count": len(curve_mismatches),
            "first_mismatch": curve_mismatches[0] if curve_mismatches else None,
            "max_abs_backlog_difference": max_backlog_diff,
            "mean_abs_backlog_difference": mean_backlog_diff,
            "max_abs_lag_difference": max_lag_diff,
            "mean_abs_lag_difference": mean_lag_diff,
        },
        "adjustment_comparison": {
            "main_count": len(main_adjustments),
            "oracle_count": len(oracle_adjustments),
            "mismatch_count": len(adjustment_mismatches),
            "first_mismatch": adjustment_mismatches[0] if adjustment_mismatches else None,
        },
        "drop_comparison": {
            "main_count": len(main_drops),
            "oracle_count": len(oracle_drops),
            "mismatch_count": len(drop_mismatches),
            "first_mismatch": drop_mismatches[0] if drop_mismatches else None,
        },
        "capacity_guard": {
            "max_main_waterline": max_main_backlog,
            "violation_count": len(capacity_violations),
            "violations": capacity_violations,
        },
        "highest_level_guard": {
            "highest_level": config.highest_level,
            "drop_records": len(highest_drops),
            "all_original_injected_not_dropped": highest_reconciled,
            "reconciliation": highest_reconciliation,
        },
        "event_accounting_guard": {
            "ok": accounting_ok,
            "topic_totals": result.ledger.get("topic_totals", {}),
        },
    }


def verify_run(scenario_dir: str | Path, result: SimulationResult) -> dict[str, Any]:
    config, events_path = load_scenario(scenario_dir)
    events, _ = load_events(events_path, config)
    return verify_result(config, events, result)

