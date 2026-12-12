from __future__ import annotations

import bisect
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .io_utils import iter_json_rows, read_json
from .model import LatencyHistogram, discover_inputs, load_config, load_groups

HEARTBEAT_TYPES = {"heartbeat", "hb", "ping", "心跳", "心跳消息", "心跳类消息"}
FRAME_TYPES = {"frame_event", "frame", "camera_frame", "帧事件", "帧事件"}
ACK_KINDS = {"ack", "confirm", "confirmed", "success", "succeeded", "commit", "committed", "确认", "成功", "已确认"}
FAILURE_KINDS = {"failure", "fail", "failed", "error", "nack", "reject", "rejected", "失败", "消费失败"}
ROLLBACK_KINDS = {"rollback", "rewind", "seek", "reset", "offset_reset", "position_reset", "回退", "位点回退", "重置位点"}


class IndependentLedger:
    def __init__(self, input_dir: Path, config: Any, groups: list[Any]) -> None:
        self.paths = discover_inputs(input_dir)
        self.config = config
        self.groups = {group.group_id: group for group in groups}
        self.unit = config.time_unit
        self.arrival_stream = RowStream(self.paths.arrivals, self.unit)
        self.event_stream = RowStream(self.paths.events, self.unit)
        self.arrived: dict[tuple[str, str], int] = defaultdict(int)
        self.confirmed: dict[tuple[str, str], int] = defaultdict(int)
        self.confirmed_sets: dict[tuple[str, str], set[int]] = defaultdict(set)
        self.all_offsets: dict[tuple[str, str], set[int]] = defaultdict(set)
        self.message_lookup: dict[tuple[str, str], tuple[str, int]] = {}
        self.heartbeat_arrivals: dict[tuple[str, str, int], int] = {}
        self.duplicate_ack_events = 0
        self.rollback_events = 0
        self.rollback_reopened = 0
        self.rollback_rows: list[dict[str, Any]] = []

    def time_ms(self, row: dict[str, Any] | None) -> int | None:
        return self.arrival_stream.time_ms(row) if row is not None else None

    def advance(self, boundary: int) -> None:
        while True:
            arrival = self.arrival_stream.row
            event = self.event_stream.row
            arrival_time = self.arrival_stream.time_ms(arrival) if arrival else None
            event_time = self.event_stream.time_ms(event) if event else None
            next_time = min((value for value in (arrival_time, event_time) if value is not None), default=None)
            if next_time is None or next_time > boundary:
                return
            if arrival_time is not None and (event_time is None or arrival_time <= event_time):
                self._apply_arrival(arrival, arrival_time)
                self.arrival_stream.advance()
            else:
                self._apply_event(event, event_time)
                self.event_stream.advance()

    def _initial_offset(self, group_id: str, partition: str) -> int:
        group = self.groups.get(group_id)
        return group.initial_offsets.get(partition, 0) if group else 0

    def _apply_arrival(self, row: dict[str, Any], timestamp: int) -> None:
        group_id = str(_field(row, "group_id", "unknown"))
        partition = str(_field(row, "partition", "default"))
        offset_value = _field(row, "offset")
        if offset_value is None:
            offset = self.arrived[(group_id, partition)] + self._initial_offset(group_id, partition) + 1
        else:
            offset = int(offset_value)
        if offset <= self._initial_offset(group_id, partition):
            return
        message_id = str(_field(row, "message_id", f"{group_id}:{partition}:{offset}"))
        message_type = str(_field(row, "message_type", "message")).lower()
        is_heartbeat = _bool(_field(row, "is_heartbeat"), message_type in HEARTBEAT_TYPES)
        if is_heartbeat:
            message_type = "heartbeat"
        key = (group_id, partition)
        self.arrived[key] += 1
        self.all_offsets[key].add(offset)
        self.message_lookup[(group_id, message_id)] = (partition, offset)
        if message_type == "heartbeat":
            self.heartbeat_arrivals[(group_id, partition, offset)] = timestamp

    def _resolve(self, row: dict[str, Any]) -> tuple[str, str, int | None]:
        group_id = str(_field(row, "group_id", "unknown"))
        partition_value = _field(row, "partition")
        offset_value = _field(row, "offset")
        message_id = _field(row, "message_id")
        partition = str(partition_value) if partition_value is not None else "default"
        offset = int(offset_value) if offset_value is not None else None
        if (partition is None or offset is None) and message_id is not None:
            found = self.message_lookup.get((group_id, str(message_id)))
            if found:
                partition, offset = found
        return group_id, partition, offset

    def _apply_event(self, row: dict[str, Any], timestamp: int) -> None:
        kind = str(_field(row, "result", _field(row, "message_type", _field(row, "event_type", "event")))).lower()
        if kind in ACK_KINDS:
            group_id, partition, offset = self._resolve(row)
            if offset is None or offset <= self._initial_offset(group_id, partition):
                return
            key = (group_id, partition)
            if offset in self.confirmed_sets[key]:
                self.duplicate_ack_events += 1
                return
            self.confirmed_sets[key].add(offset)
            self.confirmed[key] += 1
        elif kind in ROLLBACK_KINDS:
            group_id, partition, _ = self._resolve(row)
            to_value = _field(row, "to_offset", _field(row, "offset"))
            if to_value is None:
                return
            target = int(to_value)
            key = (group_id, partition)
            reopened = 0
            for offset in sorted(self.all_offsets[key]):
                if offset > target and offset in self.confirmed_sets[key]:
                    self.confirmed_sets[key].remove(offset)
                    self.confirmed[key] -= 1
                    reopened += 1
            self.rollback_events += 1
            self.rollback_reopened += reopened
            self.rollback_rows.append({
                "time_ms": timestamp, "group_id": group_id, "partition": partition,
                "to_offset": target, "reopened_sites": reopened,
            })


class RowStream:
    def __init__(self, path: Path | None, unit: str) -> None:
        self.path = path
        self.unit = unit
        self.iterator = iter_json_rows(path) if path is not None else None
        self.row: dict[str, Any] | None = next(self.iterator, None) if self.iterator is not None else None

    def advance(self) -> None:
        self.row = next(self.iterator, None) if self.iterator is not None else None

    def time_ms(self, row: dict[str, Any]) -> int:
        from .io_utils import time_to_ms

        return time_to_ms(_field(row, "timestamp", 0), self.unit)


def _field(row: dict[str, Any], canonical: str, default: Any = None) -> Any:
    from .io_utils import get_field

    return get_field(row, canonical, default)


def _bool(value: Any, default: bool = False) -> bool:
    from .io_utils import parse_bool

    return parse_bool(value, default)


def audit_run(output_dir: str | Path, input_dir: str | Path | None = None, *, stress: bool = False) -> dict[str, Any]:
    output = Path(output_dir)
    summary_path = output / "run_summary.json"
    summary = read_json(summary_path) if summary_path.is_file() else {}
    source_dir = Path(input_dir) if input_dir else Path(summary.get("input_root", "."))
    paths = discover_inputs(source_dir)
    config = load_config(paths.config)
    groups = load_groups(paths.groups, config)
    group_ids = [group.group_id for group in groups]
    weight_scale = 1_000_000
    weight_scaled = {group.group_id: max(1, int(round(max(0.0, group.weight) * weight_scale))) for group in groups}
    weight_total = sum(weight_scaled.values())

    ledger = IndependentLedger(source_dir, config, groups)
    curve_mismatches = 0
    first_curve_mismatches: list[dict[str, Any]] = []
    curve_rows = 0
    curve_path = output / "backlog_curve.csv"
    with curve_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            curve_rows += 1
            timestamp = int(row["time_ms"])
            ledger.advance(timestamp)
            key = (row["group_id"], row["partition"])
            expected_arrived = ledger.arrived[key]
            expected_confirmed = ledger.confirmed[key]
            expected_backlog = max(0, expected_arrived - expected_confirmed)
            actual = {
                "arrived_total": int(row["arrived_total"]),
                "confirmed_total": int(row["confirmed_total"]),
                "backlog": int(row["backlog"]),
            }
            expected = {
                "arrived_total": expected_arrived,
                "confirmed_total": expected_confirmed,
                "backlog": expected_backlog,
            }
            if actual != expected:
                curve_mismatches += 1
                if len(first_curve_mismatches) < 20:
                    first_curve_mismatches.append({"time_ms": timestamp, "group_id": row["group_id"], "partition": row["partition"], "actual": actual, "expected": expected})

    debt_mismatch_round_groups = 0
    duplicate_quota_records = 0
    quota_cap_violations = 0
    unique_round_group: set[tuple[int, str]] = set()
    round_times: dict[str, list[int]] = defaultdict(list)
    round_delivered: dict[str, list[int]] = defaultdict(list)
    round_fair_quota: dict[str, list[int]] = defaultdict(list)
    round_totals: dict[int, int] = defaultdict(int)
    round_path = output / "round_decisions.csv"
    with round_path.open("r", encoding="utf-8", newline="") as handle:
        decision_rows = list(csv.DictReader(handle))
    rows_by_round: dict[int, list[dict[str, str]]] = defaultdict(list)
    for row in decision_rows:
        rows_by_round[int(row["round"])].append(row)
    delivered_totals = defaultdict(int)
    total_delivered = 0
    for round_index in sorted(rows_by_round):
        round_rows = rows_by_round[round_index]
        for row in round_rows:
            round_index = int(row["round"])
            timestamp = int(row["time_ms"])
            group_id = row["group_id"]
            delivered = int(row["delivered"])
            granted = int(row["granted_quota"])
            quota_min = int(row["quota_min"])
            quota_max = int(row["quota_max"])
            planned_delivered = int(row.get("planned_delivered", delivered) or delivered)
            key = (round_index, group_id)
            if key in unique_round_group:
                duplicate_quota_records += 1
            unique_round_group.add(key)
            if planned_delivered > granted or granted > quota_max or granted < quota_min:
                quota_cap_violations += 1
            if delivered > quota_max:
                quota_cap_violations += 1
            round_totals[round_index] += delivered
            round_times[group_id].append(timestamp)
            round_delivered[group_id].append(delivered)
            round_fair_quota[group_id].append(int(row["fair_quota_candidate"]))
        for row in round_rows:
            group_id = row["group_id"]
            delivered_totals[group_id] += int(row["delivered"])
            total_delivered += int(row["delivered"])
        for row in round_rows:
            group_id = row["group_id"]
            expected_debt = total_delivered * weight_scaled.get(group_id, weight_scale) - delivered_totals[group_id] * weight_total
            if int(row["debt_numerator"]) != expected_debt or int(row["debt_denominator"]) != weight_total:
                debt_mismatch_round_groups += 1
    total_slot_violations = sum(1 for total in round_totals.values() if total > config.total_slots)

    starvation_violations = 0
    starvation_examples: list[dict[str, Any]] = []
    window_round_count = max(1, int(round(60_000 / max(1, config.round_interval_ms))))
    group_curve_series = _read_group_curve(output)
    group_arrival_series = _read_group_arrivals(output)
    observed_times: dict[str, list[int]] = defaultdict(list)
    observed_path_for_windows = output / "observed_deliveries.jsonl"
    if observed_path_for_windows.is_file():
        for record in iter_json_rows(observed_path_for_windows):
            observed_times[str(record["group_id"])].append(
                int(record.get("ack_time_ms", record.get("time_ms", 0)))
            )
    for timestamps in observed_times.values():
        timestamps.sort()
    for group_id in group_ids:
        times = round_times.get(group_id, [])
        delivered_values = round_delivered.get(group_id, [])
        fair_values = round_fair_quota.get(group_id, [])
        prefix_delivered = [0]
        prefix_fair = [0]
        for delivered, fair in zip(delivered_values, fair_values):
            prefix_delivered.append(prefix_delivered[-1] + delivered)
            prefix_fair.append(prefix_fair[-1] + fair)
        snapshot_step = max(1, config.timeline_interval_ms)
        for index, timestamp in enumerate(times):
            if index + 1 < window_round_count:
                continue
            if timestamp % snapshot_step != 0:
                continue
            start = index + 1 - window_round_count
            if group_id in observed_times:
                timestamps = observed_times[group_id]
                delivered_window = (
                    bisect.bisect_right(timestamps, timestamp)
                    - bisect.bisect_right(timestamps, timestamp - 60_000)
                )
            else:
                delivered_window = prefix_delivered[index + 1] - prefix_delivered[start]
            fair_window = prefix_fair[index + 1] - prefix_fair[start]
            required_quota = (fair_window + 1) // 2
            demand_window = _arrivals_in_window(group_arrival_series, group_id, timestamp)
            if demand_window >= required_quota:
                violated = delivered_window < required_quota
                rule = "quota_floor_under_demand"
            else:
                violated = 2 * delivered_window < demand_window if demand_window else delivered_window > 0
                rule = "actual_demand_floor"
            if violated:
                starvation_violations += 1
                if len(starvation_examples) < 20:
                    starvation_examples.append({
                        "group_id": group_id, "time_ms": timestamp,
                        "delivered_60s": delivered_window,
                        "fair_quota_60s": fair_window,
                        "required_0_5": (fair_window + 1) // 2,
                        "arrivals_60s": demand_window,
                        "rule": rule,
                    })

    heartbeat_matched: dict[tuple[str, str, int], int] = {}
    frame_hist = LatencyHistogram(60_000)
    heartbeat_hist = LatencyHistogram(15_000)
    cross_partition: dict[str, set[str]] = defaultdict(set)
    delivery_count = 0
    observed_delivery_count = 0
    observed_audit_path = output / "observed_deliveries.jsonl"
    if observed_audit_path.is_file():
        observed_delivery_count = sum(1 for _ in iter_json_rows(observed_audit_path))
    delivery_path = output / "delivery_records.jsonl"
    if delivery_path.is_file():
        for delivery in iter_json_rows(delivery_path):
            delivery_count += 1
            group_id = str(delivery["group_id"])
            partition = str(delivery["partition"])
            offset = int(delivery["offset"])
            latency = int(delivery.get("latency_ms", 0))
            message_type = str(delivery.get("message_type", "")).lower()
            site = (group_id, partition, offset)
            if message_type == "heartbeat":
                heartbeat_hist.add(min(latency, 15_000))
                heartbeat_matched.setdefault(site, latency)
            if message_type in FRAME_TYPES and next((g for g in groups if g.group_id == group_id and g.sla_latency), None):
                frame_hist.add(latency)
            message_id = str(delivery.get("message_id", ""))
            if message_id:
                cross_partition[(group_id, message_id)].add(partition)
    missing_heartbeats = [key for key in ledger.heartbeat_arrivals if key not in heartbeat_matched]
    stale_heartbeats = [
        {"site": list(key), "latency_ms": latency}
        for key, latency in heartbeat_matched.items()
        if latency > 15_000
    ]
    cross_partition_duplicates = sum(1 for partitions in cross_partition.values() if len(partitions) > 1)

    episodes = _audit_episodes(output, groups, stress=stress)
    stress_metrics = _audit_stress_windows(source_dir, output, groups)
    rollback_audit = _audit_rollbacks(output, ledger)

    summary = read_json(summary_path) if summary_path.is_file() else {}
    resource = summary.get("resource", {})
    frame_p95 = frame_hist.percentile(95)
    rss_mib = float(resource.get("peak_rss_mib", 0.0))
    fast_combo = frame_p95 <= 800 and starvation_violations == 0 and rss_mib <= 512
    compact_combo = rss_mib <= 384 and frame_p95 <= 1500 and starvation_violations == 0
    stress_pass = (
        stress
        and frame_p95 <= 2000
        and starvation_violations == 0
        and episodes["sustained_rise_group_episodes"] == 0
        and stress_metrics["sustained_rise_groups"] == 0
    )
    core_passed = (
        curve_mismatches == 0
        and debt_mismatch_round_groups == 0
        and duplicate_quota_records == 0
        and quota_cap_violations == 0
        and total_slot_violations == 0
        and starvation_violations == 0
        and len(missing_heartbeats) == 0
        and len(stale_heartbeats) == 0
        and cross_partition_duplicates == 0
        and rollback_audit["inconsistent_groups"] == 0
        and episodes["decay_failures"] == 0
        and episodes["half_life_failures"] == 0
        and episodes["sustained_rise_group_episodes"] == 0
    )
    acceptance_passed = core_passed and (stress_pass if stress else (fast_combo or compact_combo or rss_mib == 0))
    report = {
        "schema_version": "delivery-kernel-audit-1.0",
        "passed": acceptance_passed,
        "core_passed": core_passed,
        "mode": "stress" if stress else "normal",
        "counts": {
            "curve_rows": curve_rows,
            "curve_mismatch_moments": curve_mismatches,
            "debt_mismatch_group_rounds": debt_mismatch_round_groups,
            "duplicate_quota_records_rounds": duplicate_quota_records,
            "quota_cap_violations": quota_cap_violations,
            "total_slot_violations_rounds": total_slot_violations,
            "starvation_windows": starvation_violations,
            "delivery_records": delivery_count,
            "heartbeat_arrivals": len(ledger.heartbeat_arrivals),
            "missing_heartbeats": len(missing_heartbeats),
            "stale_heartbeats_over_15s": len(stale_heartbeats),
            "cross_partition_duplicate_messages": cross_partition_duplicates,
            "observed_delivery_records": observed_delivery_count,
            "duplicate_ack_events_ignored": ledger.duplicate_ack_events,
            "rollback_events": ledger.rollback_events,
            "rollback_reopened_sites": ledger.rollback_reopened,
        },
        "latency": {
            "sla_frame_p95_ms": frame_p95,
            "sla_frame": frame_hist.as_dict(),
            "heartbeat_p95_ms": heartbeat_hist.percentile(95),
            "heartbeat": heartbeat_hist.as_dict(),
        },
        "resource": resource,
        "combinations": {
            "fast_512m_p95_800": {"pass": fast_combo, "rss_mib": rss_mib, "frame_p95_ms": frame_p95},
            "compact_384m_p95_1500": {"pass": compact_combo, "rss_mib": rss_mib, "frame_p95_ms": frame_p95},
            "stress_p95_2000": {"pass": stress_pass, "frame_p95_ms": frame_p95},
        },
        "episodes": episodes,
        "stress": stress_metrics,
        "rollback": rollback_audit,
        "examples": {
            "curve_mismatches": first_curve_mismatches,
            "starvation": starvation_examples,
            "missing_heartbeats": [list(key) for key in missing_heartbeats[:20]],
            "stale_heartbeats": stale_heartbeats[:20],
        },
    }
    write_audit_json(output / "validation.json", report)
    return report


def write_audit_json(path: Path, payload: dict[str, Any]) -> None:
    from .io_utils import write_json

    write_json(path, payload)


def _read_group_curve(output: Path) -> dict[str, tuple[list[int], list[int]]]:
    series: dict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    path = output / "group_backlog_curve.csv"
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            times, values = series[row["group_id"]]
            times.append(int(row["time_ms"]))
            values.append(int(row["backlog"]))
    return dict(series)


def _read_group_arrivals(output: Path) -> dict[str, tuple[list[int], list[int]]]:
    series: dict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    path = output / "group_backlog_curve.csv"
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            times, arrivals = series[row["group_id"]]
            times.append(int(row["time_ms"]))
            arrivals.append(int(row["arrived_total"]))
    return dict(series)


def _arrivals_in_window(
    series: dict[str, tuple[list[int], list[int]]], group_id: str, end_time: int
) -> int:
    if group_id not in series:
        return 0
    times, arrivals = series[group_id]
    end_index = bisect.bisect_right(times, end_time) - 1
    start_index = bisect.bisect_right(times, end_time - 60_000) - 1
    if end_index < 0:
        return 0
    end_arrival = arrivals[end_index]
    start_arrival = arrivals[start_index] if start_index >= 0 else 0
    return max(0, end_arrival - start_arrival)


def _audit_episodes(output: Path, groups: list[Any], *, stress: bool) -> dict[str, Any]:
    series = _read_group_curve(output)
    threshold_map = {group.group_id: group.threshold for group in groups}
    episodes_found = 0
    decay_failures = 0
    half_life_failures = 0
    sustained_rise_group_episodes = 0
    details: list[dict[str, Any]] = []
    for group_id, (times, values) in series.items():
        threshold = threshold_map.get(group_id, 5000)
        active = False
        trigger_index = -1
        trigger_time = 0
        trigger_backlog = 0
        for index, value in enumerate(values):
            if not active and value > threshold:
                active = True
                trigger_index = index
                trigger_time = times[index]
                trigger_backlog = value
                episodes_found += 1
            elif active and value <= max(1, int(threshold * 0.75)):
                active = False
                trigger_index = -1
        if trigger_index < 0 and not active:
            continue
        if trigger_index < 0:
            trigger_index = next(i for i, value in enumerate(values) if value > threshold)
            trigger_time = times[trigger_index]
            trigger_backlog = values[trigger_index]
        decay_ok = _recovery_slope_ok(times, values, trigger_time)
        target_time = trigger_time + 600_000
        end_index = bisect.bisect_left(times, target_time)
        half_ok = end_index < len(values) and values[end_index] < 0.5 * trigger_backlog
        rising_span = _longest_minute_rise_span(times, values, trigger_time)
        sustained_bad = rising_span > 180_000
        decay_failures += 0 if decay_ok else 1
        half_life_failures += 0 if half_ok else 1
        sustained_rise_group_episodes += 1 if sustained_bad else 0
        details.append({
            "group_id": group_id, "trigger_time_ms": trigger_time,
            "trigger_backlog": trigger_backlog, "threshold": threshold,
            "recovery_slope_ok_3min": decay_ok,
            "below_half_at_10min": half_ok,
            "longest_minute_rise_span_ms": rising_span,
            "sustained_rise_over_3min": sustained_bad,
        })
    return {
        "trigger_group_episodes": episodes_found,
        "decay_failures": decay_failures,
        "half_life_failures": half_life_failures,
        "sustained_rise_group_episodes": sustained_rise_group_episodes,
        "details": details,
    }


def _recovery_slope_ok(times: list[int], values: list[int], trigger_time: int) -> bool:
    candidate_ends = [trigger_time + offset for offset in range(60_000, 180_001, 10_000)]
    for end_time in candidate_ends:
        start_time = end_time - 60_000
        indices = [index for index, time in enumerate(times) if start_time <= time <= end_time]
        if len(indices) < 5:
            continue
        xs = [times[index] for index in indices]
        ys = [values[index] for index in indices]
        slope = _linear_slope(xs, ys)
        if slope <= -1e-7:
            return True
    return False


def _linear_slope(xs: list[int], ys: list[int]) -> float:
    count = len(xs)
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return 0.0
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator


def _longest_minute_rise_span(times: list[int], values: list[int], after_time: int) -> int:
    buckets: dict[int, list[int]] = defaultdict(list)
    for time, value in zip(times, values):
        if time >= after_time - 60_000:
            buckets[time // 60_000].append(value)
    minute_series = [(minute, sum(bucket) / len(bucket)) for minute, bucket in sorted(buckets.items())]
    best_run = 1
    current_run = 1
    for index in range(1, len(minute_series)):
        if minute_series[index][1] >= minute_series[index - 1][1]:
            current_run += 1
            best_run = max(best_run, current_run)
        else:
            current_run = 1
    return max(0, (best_run - 1) * 60_000)


def _audit_stress_windows(source_dir: Path, output: Path, groups: list[Any]) -> dict[str, Any]:
    scenario_path = source_dir / "scenario.json"
    windows: list[dict[str, Any]] = []
    if scenario_path.is_file():
        scenario = read_json(scenario_path)
        windows = scenario.get("arrival_windows", []) or scenario.get("stress_windows", []) or []
    series = _read_group_curve(output)
    violations = 0
    details: list[dict[str, Any]] = []
    for window in windows:
        start = int(window.get("start_ms", window.get("start", 0)))
        end = int(window.get("end_ms", window.get("end", 0)))
        target = str(window.get("group_id", "")).strip()
        for group_id, (times, values) in series.items():
            if target and target not in {group_id, next((g.role for g in groups if g.group_id == group_id), "")}:
                continue
            window_pairs = [(time, value) for time, value in zip(times, values) if start <= time <= end]
            if len(window_pairs) < 4:
                continue
            buckets: dict[int, list[int]] = defaultdict(list)
            for time, value in window_pairs:
                buckets[time // 60_000].append(value)
            minute_values = [sum(bucket) / len(bucket) for _, bucket in sorted(buckets.items())]
            longest = 1
            run = 1
            for index in range(1, len(minute_values)):
                increase = minute_values[index] - minute_values[index - 1]
                meaningful = max(1.0, 0.02 * minute_values[index - 1])
                if increase > meaningful:
                    run += 1
                    longest = max(longest, run)
                else:
                    run = 1
            span = max(0, (longest - 1) * 60_000)
            bad = span > 180_000
            violations += int(bad)
            details.append({"window": [start, end], "group_id": group_id, "longest_rise_span_ms": span, "violation": bad})
    return {"sustained_rise_groups": violations, "details": details}


def _audit_rollbacks(output: Path, ledger: IndependentLedger) -> dict[str, Any]:
    path = output / "rollback_reconciliation.jsonl"
    rows: list[dict[str, Any]] = []
    inconsistent_groups = 0
    if path.is_file():
        for row in iter_json_rows(path):
            rows.append(row)
            if int(row.get("reopened_sites", -1)) != int(row.get("dedup_backlog_adjustments", -2)):
                inconsistent_groups += 1
    ledger_groups = {(row["group_id"], row["partition"]) for row in ledger.rollback_rows}
    output_groups = {(row["group_id"], row["partition"]) for row in rows}
    if ledger_groups != output_groups and rows:
        inconsistent_groups += 1
    return {
        "rollback_records": len(rows),
        "inconsistent_groups": inconsistent_groups,
        "rows": rows[:50],
    }
