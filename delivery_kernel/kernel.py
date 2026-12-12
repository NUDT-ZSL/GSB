from __future__ import annotations

import gzip
import json
import resource
import sqlite3
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Iterator

from .io_utils import (
    ensure_dir,
    get_field,
    iter_json_rows,
    parse_bool,
    parse_int,
    parse_float,
    sha256_file,
    time_to_ms,
    write_json,
)
from .model import (
    DeliveryConfig,
    GroupConfig,
    InputPaths,
    LatencyHistogram,
    bounded_weighted_allocation,
    discover_inputs,
    load_config,
    load_groups,
)

HEARTBEAT_TYPES = {"heartbeat", "hb", "ping", "心跳", "心跳消息", "心跳类消息"}
FRAME_TYPES = {"frame_event", "frame", "camera_frame", "帧事件", "帧事件"}
ACK_KINDS = {"ack", "confirm", "confirmed", "success", "succeeded", "commit", "committed", "确认", "成功", "已确认"}
FAILURE_KINDS = {"failure", "fail", "failed", "error", "nack", "reject", "rejected", "失败", "消费失败"}
ROLLBACK_KINDS = {"rollback", "rewind", "seek", "reset", "offset_reset", "position_reset", "回退", "位点回退", "重置位点"}

ROUND_FIELDS = [
    "round", "time_ms", "group_id", "weight", "total_slots", "backlog", "threshold",
    "arrival_rate_per_s", "fair_quota_candidate", "drain_quota_candidate", "selected_policy",
    "granted_quota", "quota_min", "quota_max", "delivered", "heartbeat_delivered",
    "planned_delivered",
    "entitled_quota", "debt_numerator", "debt_denominator", "fair_debt", "starvation_guard",
    "reason_codes", "basis",
]
CURVE_FIELDS = [
    "time_ms", "group_id", "partition", "arrived_total", "confirmed_total", "backlog",
    "rollback_reopened_total", "event_seq",
]
GROUP_CURVE_FIELDS = [
    "time_ms", "group_id", "arrived_total", "confirmed_total", "backlog",
    "arrival_rate_per_s", "delivered_last_round", "granted_quota",
]


class PeekStream:
    def __init__(self, path: Path | None, unit: str) -> None:
        self.path = path
        self.unit = unit
        self._iterator: Iterator[dict[str, Any]] | None = None
        self._next: dict[str, Any] | None = None
        if path is not None:
            self._iterator = iter_json_rows(path)
            self._next = next(self._iterator, None)

    def peek(self) -> dict[str, Any] | None:
        return self._next

    def advance(self) -> None:
        if self._iterator is None:
            self._next = None
            return
        self._next = next(self._iterator, None)

    def time_ms(self, row: dict[str, Any]) -> int:
        return time_to_ms(get_field(row, "timestamp", 0), self.unit)


class KernelRun:
    def __init__(
        self,
        input_path: str | Path,
        output_dir: str | Path,
        *,
        memory_profile: str | None = None,
        timeline_interval_ms: int | None = None,
        round_interval_ms: int | None = None,
        keep_state_db: bool = True,
    ) -> None:
        self.input_path = Path(input_path)
        self.output_dir = ensure_dir(output_dir)
        self.paths: InputPaths = discover_inputs(self.input_path)
        self.config = load_config(self.paths.config)
        if memory_profile:
            object.__setattr__(self.config, "memory_profile", memory_profile)
        if round_interval_ms:
            object.__setattr__(self.config, "round_interval_ms", max(1, int(round_interval_ms)))
        if timeline_interval_ms:
            object.__setattr__(self.config, "timeline_interval_ms", max(1, int(timeline_interval_ms)))
        if self.config.timeline_interval_ms % self.config.round_interval_ms:
            self.config = DeliveryConfig(
                **{**self.config.__dict__, "timeline_interval_ms": (
                    (self.config.timeline_interval_ms // self.config.round_interval_ms + 1)
                    * self.config.round_interval_ms
                )}
            )
        self.groups = load_groups(self.paths.groups, self.config)
        self.group_by_id = {group.group_id: group for group in self.groups}
        self.partitions: set[str] = set(self.config.raw.get("partitions", ()) or ())
        for group in self.groups:
            self.partitions.update(group.partitions)
        self.weight_scale = 1_000_000
        self.weight_scaled = {
            group.group_id: max(1, int(round(max(0.0, group.weight) * self.weight_scale)))
            for group in self.groups
        }
        self.W_int = sum(self.weight_scaled.values())
        self.W = sum(max(0.000001, group.weight) for group in self.groups)
        self.last_granted: dict[str, int] = {}
        self.keep_state_db = keep_state_db
        self.db_path = self.output_dir / "kernel_state.sqlite3"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute("PRAGMA synchronous=OFF")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.execute("PRAGMA cache_size=-24576")
        self._init_db()
        self.round_handle = (self.output_dir / "round_decisions.csv").open("w", encoding="utf-8", newline="")
        self.round_writer = csv_writer(self.round_handle, ROUND_FIELDS)
        self.curve_handle = (self.output_dir / "backlog_curve.csv").open("w", encoding="utf-8", newline="")
        self.curve_writer = csv_writer(self.curve_handle, CURVE_FIELDS)
        self.group_curve_handle = (self.output_dir / "group_backlog_curve.csv").open("w", encoding="utf-8", newline="")
        self.group_curve_writer = csv_writer(self.group_curve_handle, GROUP_CURVE_FIELDS)
        delivery_path = self.output_dir / "delivery_records.jsonl"
        self.delivery_handle = delivery_path.open("w", encoding="utf-8")
        observed_path = self.output_dir / "observed_deliveries.jsonl"
        self.observed_handle = observed_path.open("w", encoding="utf-8")
        self.episode_handle = (self.output_dir / "threshold_episodes.jsonl").open("w", encoding="utf-8")
        self.rollback_handle = (self.output_dir / "rollback_reconciliation.jsonl").open("w", encoding="utf-8")
        self.arrivals = PeekStream(self.paths.arrivals, self.config.time_unit)
        self.events = PeekStream(self.paths.events, self.config.time_unit)
        self.arrived: dict[tuple[str, str], int] = defaultdict(int)
        self.confirmed: dict[tuple[str, str], int] = defaultdict(int)
        self.confirmed_sets: dict[tuple[str, str], set[int]] = defaultdict(set)
        self.rollback_reopened: dict[tuple[str, str], int] = defaultdict(int)
        self.rate_counts: dict[str, int] = defaultdict(int)
        self.arrival_rate_ema: dict[str, float] = {group.group_id: 0.0 for group in self.groups}
        self.window: dict[str, deque[tuple[int, int, int]]] = {
            group.group_id: deque() for group in self.groups
        }
        self.debt_delivered: dict[str, int] = defaultdict(int)
        self.total_dispatched = 0
        self.delivery_seq = 0
        self.event_seq = 0
        self.duplicate_ack_events = 0
        self.duplicate_ack_keys: set[tuple[str, str, int]] = set()
        self.observed_seq = 0
        self.observed_total = 0
        self.observed_debt_delivered: dict[str, int] = defaultdict(int)
        self.round_observed: dict[str, int] = defaultdict(int)
        self.round_observed_heartbeat: dict[str, int] = defaultdict(int)
        self.current_round = 0
        self.failure_count = 0
        self.rollback_count = 0
        self.prewindow_arrivals = 0
        self.orphan_acks = 0
        self.unknown_events = 0
        self.episodes: dict[str, dict[str, Any]] = {}
        self.episode_count = 0
        self.rollback_rows: list[dict[str, Any]] = []
        self.frame_hist = LatencyHistogram(60_000)
        self.heartbeat_hist = LatencyHistogram(15_000)
        self.heartbeat_delivered = 0
        self.started_wall = time.perf_counter()
        self.input_hashes: dict[str, str] = {}
        for path in (self.paths.arrivals, self.paths.groups, self.paths.config, self.paths.events, self.paths.scenario):
            if path is not None and path.is_file():
                self.input_hashes[path.name] = sha256_file(path)

    def _init_db(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages (
                group_id TEXT NOT NULL,
                partition TEXT NOT NULL,
                offset INTEGER NOT NULL,
                message_id TEXT,
                ts INTEGER NOT NULL,
                msg_type TEXT,
                priority INTEGER NOT NULL DEFAULT 0,
                payload_bytes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                retry_ready_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (group_id, partition, offset)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS msg_select_idx
                ON messages(group_id, status, retry_ready_at, priority DESC, ts, partition, offset);
            CREATE INDEX IF NOT EXISTS msg_message_idx ON messages(group_id, message_id);
            """
        )
        self.conn.commit()

    def run(self) -> dict[str, Any]:
        try:
            first_times = [stream.time_ms(stream.peek()) for stream in (self.arrivals, self.events) if stream.peek() is not None]
            start_time = min(first_times) if first_times else 0
            round_ms = self.config.round_interval_ms
            timeline_ms = self.config.timeline_interval_ms
            current_time = start_time
            round_index = 0
            max_event_time = start_time
            while True:
                round_end = current_time + round_ms
                self.current_round = round_index
                self.round_observed.clear()
                self.round_observed_heartbeat.clear()
                self.rate_counts.clear()
                self._drain_streams_until(round_end)
                max_event_time = max(max_event_time, round_end)
                self._run_round(round_index, round_end)
                if (round_end - start_time) % timeline_ms == 0:
                    self._write_snapshot(round_end)
                current_time = round_end
                round_index += 1
                if self.arrivals.peek() is None and self.events.peek() is None and current_time >= max_event_time:
                    break
                if round_index > 2_000_000:
                    raise RuntimeError("round loop exceeded safety bound")
            if (current_time - start_time) % timeline_ms != 0:
                self._write_snapshot(current_time)
            self.conn.commit()
            summary = self._build_summary(start_time, round_index)
            write_json(self.output_dir / "run_summary.json", summary)
            return summary
        finally:
            self._close()

    def _drain_streams_until(self, boundary: int) -> None:
        while True:
            arrival = self.arrivals.peek()
            event = self.events.peek()
            arrival_time = self.arrivals.time_ms(arrival) if arrival is not None else None
            event_time = self.events.time_ms(event) if event is not None else None
            next_time = min((value for value in (arrival_time, event_time) if value is not None), default=None)
            if next_time is None or next_time > boundary:
                return
            if arrival_time is not None and (event_time is None or arrival_time <= event_time):
                self._process_arrival(arrival, arrival_time)
                self.arrivals.advance()
            else:
                self._process_event(event, event_time)
                self.events.advance()

    def _register_group(self, group_id: str) -> GroupConfig:
        if group_id in self.group_by_id:
            return self.group_by_id[group_id]
        group = GroupConfig(group_id=group_id, weight=1.0, quota_min=0, quota_max=10_000, threshold=self.config.default_threshold)
        self.groups.append(group)
        self.group_by_id[group_id] = group
        self.weight_scaled[group_id] = self.weight_scale
        self.W_int = sum(self.weight_scaled.values())
        self.W = sum(max(0.000001, item.weight) for item in self.groups)
        self.window[group_id] = deque()
        return group

    @staticmethod
    def _key(group_id: str, partition: str) -> tuple[str, str]:
        return (group_id, partition)

    def _process_arrival(self, row: dict[str, Any], timestamp: int) -> None:
        group_id = str(get_field(row, "group_id", "unknown")).strip() or "unknown"
        group = self._register_group(group_id)
        partition = str(get_field(row, "partition", "default") or "default").strip()
        self.partitions.add(partition)
        offset = get_field(row, "offset")
        if offset is None:
            offset = self.arrived[self._key(group_id, partition)] + group.initial_offsets.get(partition, 0) + 1
        offset = parse_int(offset)
        initial = group.initial_offsets.get(partition, 0)
        if offset <= initial:
            self.prewindow_arrivals += 1
            return
        message_id = str(get_field(row, "message_id", f"{group_id}:{partition}:{offset}"))
        message_type = str(get_field(row, "message_type", "message") or "message").strip().lower()
        is_heartbeat = parse_bool(get_field(row, "is_heartbeat"), message_type in HEARTBEAT_TYPES)
        if is_heartbeat:
            message_type = "heartbeat"
        priority = parse_int(get_field(row, "priority"), self._default_priority(message_type))
        payload_bytes = parse_int(get_field(row, "payload_bytes"), 0)
        try:
            self.conn.execute(
                """
                INSERT INTO messages(group_id, partition, offset, message_id, ts, msg_type, priority, payload_bytes, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (group_id, partition, offset, message_id, timestamp, message_type, priority, payload_bytes),
            )
        except sqlite3.IntegrityError:
            return
        key = self._key(group_id, partition)
        self.arrived[key] += 1
        self.rate_counts[group_id] += 1

    @staticmethod
    def _default_priority(message_type: str) -> int:
        if message_type in HEARTBEAT_TYPES:
            return 100
        if message_type in FRAME_TYPES:
            return 90
        if "summary" in message_type or "摘要" in message_type:
            return 50
        return 30

    def _process_event(self, row: dict[str, Any], timestamp: int) -> None:
        self.event_seq += 1
        kind = str(get_field(row, "result", get_field(row, "message_type", get_field(row, "event_type", "event"))) or "event").strip().lower()
        if kind in ACK_KINDS:
            self._apply_ack(row, timestamp)
        elif kind in FAILURE_KINDS:
            self._apply_failure(row, timestamp)
        elif kind in ROLLBACK_KINDS:
            self._apply_rollback(row, timestamp)
        else:
            self.unknown_events += 1

    def _resolve_site(self, row: dict[str, Any]) -> tuple[str, str, int | None, str | None]:
        group_id = str(get_field(row, "group_id", "unknown")).strip() or "unknown"
        partition_value = get_field(row, "partition")
        offset_value = get_field(row, "offset")
        message_id = get_field(row, "message_id")
        partition = str(partition_value).strip() if partition_value is not None else None
        offset = parse_int(offset_value) if offset_value is not None else None
        if (partition is None or offset is None) and message_id is not None:
            cursor = self.conn.execute(
                "SELECT partition, offset FROM messages WHERE group_id=? AND message_id=? LIMIT 1",
                (group_id, str(message_id)),
            )
            found = cursor.fetchone()
            if found:
                partition = partition or str(found[0])
                offset = offset if offset is not None else int(found[1])
        return group_id, partition or "default", offset, (str(message_id) if message_id is not None else None)

    def _apply_ack(self, row: dict[str, Any], timestamp: int) -> None:
        group_id, partition, offset, message_id = self._resolve_site(row)
        if offset is None:
            self.orphan_acks += 1
            return
        group = self._register_group(group_id)
        if offset <= group.initial_offsets.get(partition, 0):
            return
        key = self._key(group_id, partition)
        site_key = (group_id, partition, offset)
        if offset in self.confirmed_sets[key]:
            self.duplicate_ack_events += 1
            self.duplicate_ack_keys.add(site_key)
            return
        self.confirmed_sets[key].add(offset)
        self.confirmed[key] += 1
        self.conn.execute(
            "UPDATE messages SET status='confirmed' WHERE group_id=? AND partition=? AND offset=?",
            (group_id, partition, offset),
        )
        cursor = self.conn.execute(
            "SELECT ts, msg_type, attempts, message_id FROM messages WHERE group_id=? AND partition=? AND offset=?",
            (group_id, partition, offset),
        )
        message_row = cursor.fetchone()
        arrival_ts = int(message_row[0]) if message_row else timestamp
        message_type = str(message_row[1] or "message") if message_row else "message"
        message_id = str(message_row[3]) if message_row and message_row[3] else str(row.get("message_id", f"{group_id}:{partition}:{offset}"))
        self.observed_seq += 1
        observed = {
            "delivery_id": f"O{self.observed_seq:09d}",
            "round": self.current_round,
            "ack_time_ms": timestamp,
            "time_ms": timestamp,
            "group_id": group_id,
            "partition": partition,
            "offset": offset,
            "message_id": message_id,
            "message_type": message_type,
            "latency_ms": max(0, timestamp - arrival_ts),
            "attempt": parse_int(row.get("attempt"), int(message_row[2]) + 1 if message_row else 1),
            "source": "confirmation_event",
        }
        self.observed_handle.write(json.dumps(observed, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.observed_total += 1
        self.observed_debt_delivered[group_id] += 1
        self.round_observed[group_id] += 1
        if message_type == "heartbeat":
            self.round_observed_heartbeat[group_id] += 1

    def _apply_failure(self, row: dict[str, Any], timestamp: int) -> None:
        group_id, partition, offset, _ = self._resolve_site(row)
        self.failure_count += 1
        delay = parse_int(get_field(row, "retry_after_ms"), self.config.retry_delay_ms)
        if offset is not None:
            self.conn.execute(
                """
                UPDATE messages SET status='retryable', attempts=attempts+1, retry_ready_at=?
                WHERE group_id=? AND partition=? AND offset=?
                """,
                (timestamp + max(0, delay), group_id, partition, offset),
            )

    def _apply_rollback(self, row: dict[str, Any], timestamp: int) -> None:
        group_id, partition, _, _ = self._resolve_site(row)
        self._register_group(group_id)
        to_offset = get_field(row, "to_offset", get_field(row, "offset"))
        if to_offset is None:
            return
        target = parse_int(to_offset)
        from_offset = parse_int(get_field(row, "from_offset"), target)
        key = self._key(group_id, partition)
        cursor = self.conn.execute(
            "SELECT offset FROM messages WHERE group_id=? AND partition=? AND offset>?",
            (group_id, partition, target),
        )
        offsets = [int(item[0]) for item in cursor.fetchall()]
        reopened = 0
        for offset in offsets:
            if offset in self.confirmed_sets[key]:
                self.confirmed_sets[key].remove(offset)
                self.confirmed[key] = max(0, self.confirmed[key] - 1)
                self.rollback_reopened[key] += 1
                reopened += 1
            self.conn.execute(
                "UPDATE messages SET status='retryable', retry_ready_at=? WHERE group_id=? AND partition=? AND offset=?",
                (timestamp + self.config.retry_delay_ms, group_id, partition, offset),
            )
        self.rollback_count += 1
        record = {
            "event_seq": self.event_seq,
            "time_ms": timestamp,
            "group_id": group_id,
            "partition": partition,
            "from_offset": from_offset,
            "to_offset": target,
            "affected_sites": len(offsets),
            "reopened_sites": reopened,
            "dedup_backlog_adjustments": reopened,
            "cross_partition_redeliveries": 0,
            "basis": "rollback_target_partition_only; offset>to_offset reopened once",
        }
        self.rollback_rows.append(record)
        self.rollback_handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def _group_backlog(self, group: GroupConfig) -> int:
        partitions = group.partitions or tuple(sorted(self.partitions))
        return sum(max(0, self.arrived[(group.group_id, p)] - self.confirmed[(group.group_id, p)]) for p in partitions)

    def _update_episodes(self, timestamp: int, backlogs: dict[str, int], thresholds: dict[str, int]) -> None:
        for group in self.groups:
            group_id = group.group_id
            backlog = backlogs[group_id]
            threshold = thresholds[group_id]
            episode = self.episodes.get(group_id)
            if episode is None and backlog > threshold:
                self.episode_count += 1
                episode_id = f"EP{self.episode_count:04d}-{group_id}"
                episode = {
                    "episode_id": episode_id,
                    "group_id": group_id,
                    "trigger_round": None,
                    "trigger_time_ms": timestamp,
                    "trigger_backlog": backlog,
                    "threshold": threshold,
                    "drain_until_ms": timestamp + self.config.drain_window_ms,
                    "closed": False,
                }
                self.episodes[group_id] = episode
                self.episode_handle.write(json.dumps(episode, ensure_ascii=False, separators=(",", ":")) + "\n")
            elif episode is not None and not episode["closed"] and backlog <= max(1, int(threshold * 0.75)):
                episode["closed"] = True
                episode["closed_time_ms"] = timestamp
                self.episode_handle.write(json.dumps(episode, ensure_ascii=False, separators=(",", ":")) + "\n")

    def _vectors(self, timestamp: int, backlogs: dict[str, int]) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
        fair = bounded_weighted_allocation(self.config.total_slots, self.groups)
        drain_weights: dict[str, float] = {}
        drain_targets: dict[str, int] = {}
        for group in self.groups:
            episode = self.episodes.get(group.group_id)
            active = episode is not None and timestamp <= int(episode["drain_until_ms"])
            urgency = 0.0
            if active:
                trigger_backlog = int(episode["trigger_backlog"])
                arrival_rate = max(self.arrival_rate_ema[group.group_id], self._recent_arrival_rate(group.group_id))
                required_rate = arrival_rate + trigger_backlog / (2.0 * 60_000.0)
                drain_targets[group.group_id] = min(
                    group.quota_max,
                    max(group.quota_min, int(-(-required_rate * self.config.round_interval_ms / 1000.0 // 1))),
                )
                urgency = min(8.0, max(0.0, backlogs[group.group_id] / max(1, group.threshold)))
            else:
                drain_targets[group.group_id] = fair[group.group_id]
            drain_weights[group.group_id] = group.weight * (1.0 + 5.0 * urgency if active else 1.0)
        drain = bounded_weighted_allocation(
            self.config.total_slots, self.groups, weights=drain_weights
        )
        return fair, drain, drain_targets

    def _recent_arrival_rate(self, group_id: str) -> float:
        counts = self.rate_counts.get(group_id, 0)
        return counts / max(0.001, self.config.round_interval_ms / 1000.0)

    def _heartbeat_need(self, group_id: str, timestamp: int) -> int:
        cursor = self.conn.execute(
            """
            SELECT COUNT(*) FROM messages
            WHERE group_id=? AND msg_type='heartbeat' AND status IN ('pending','retryable')
              AND retry_ready_at<=?
            """,
            (group_id, timestamp),
        )
        return int(cursor.fetchone()[0])

    def _apply_rolling_guard(self, alloc: dict[str, int], timestamp: int) -> list[str]:
        adjustments: list[str] = []
        for group in self.groups:
            group_id = group.group_id
            window = self.window[group_id]
            cutoff = timestamp - 60_000
            while window and window[0][0] < cutoff:
                window.popleft()
            delivered_window = sum(item[1] for item in window)
            entitled_num_window = sum(item[2] for item in window)
            condition = (
                entitled_num_window > 0
                and 2 * delivered_window * self.W_int < entitled_num_window
            )
            if condition and alloc[group_id] < group.quota_max:
                required_real = entitled_num_window / max(1, self.W_int) / 2.0
                need = max(1, int(__import__("math").ceil(required_real - delivered_window)))
                room = self.config.total_slots - sum(alloc.values())
                add = min(need, group.quota_max - alloc[group_id], max(0, room))
                if add > 0:
                    alloc[group_id] += add
                    adjustments.append(f"{group_id}:+{add}")
        return adjustments

    def _run_round(self, round_index: int, timestamp: int) -> None:
        for group in self.groups:
            count = self.rate_counts.get(group.group_id, 0)
            instant_rate = count / max(0.001, self.config.round_interval_ms / 1000.0)
            old = self.arrival_rate_ema[group.group_id]
            self.arrival_rate_ema[group.group_id] = old * 0.7 + instant_rate * 0.3
        backlogs = {group.group_id: self._group_backlog(group) for group in self.groups}
        thresholds = {group.group_id: group.threshold for group in self.groups}
        self._update_episodes(timestamp, backlogs, thresholds)
        fair_vec, drain_vec, drain_targets = self._vectors(timestamp, backlogs)
        mode = self.config.policy_mode
        active_drain = False
        for group in self.groups:
            episode = self.episodes.get(group.group_id)
            if episode is not None and timestamp <= int(episode["drain_until_ms"]):
                active_drain = True
                break
        if mode == "fair":
            selected = dict(fair_vec)
            policy = "fair_priority_configured"
        elif mode == "drain":
            selected = dict(drain_vec)
            policy = "drain_priority_configured"
        elif active_drain and any(fair_vec[g.group_id] != drain_vec[g.group_id] for g in self.groups):
            selected = dict(drain_vec)
            policy = "drain_priority_adaptive"
        else:
            selected = dict(fair_vec)
            policy = "fair_priority_adaptive"
        for group in self.groups:
            hb_need = self._heartbeat_need(group.group_id, timestamp)
            if hb_need:
                selected[group.group_id] = max(selected[group.group_id], min(group.quota_max, hb_need))
        guard_adjustments = self._apply_rolling_guard(selected, timestamp)
        if sum(selected.values()) > self.config.total_slots:
            excess = sum(selected.values()) - self.config.total_slots
            for group in sorted(self.groups, key=lambda item: (selected[item.group_id] <= item.quota_min, -self.debt_delivered[item.group_id])):
                reducible = max(0, selected[group.group_id] - group.quota_min)
                cut = min(excess, reducible)
                selected[group.group_id] -= cut
                excess -= cut
                if excess == 0:
                    break
        for group in self.groups:
            group_id = group.group_id
            quota = selected[group_id]
            self.last_granted[group_id] = quota
            rows: list[dict[str, Any]] = []
            if quota > 0:
                cursor = self.conn.execute(
                    """
                    SELECT group_id, partition, offset, message_id, ts, msg_type, priority, payload_bytes, attempts
                    FROM messages
                    WHERE group_id=? AND status IN ('pending','retryable') AND retry_ready_at<=?
                    ORDER BY CASE msg_type WHEN 'heartbeat' THEN 0 ELSE 1 END,
                             priority DESC, ts ASC, partition ASC, offset ASC
                    LIMIT ?
                    """,
                    (group_id, timestamp, quota),
                )
                rows = [dict(zip([column[0] for column in cursor.description], item)) for item in cursor.fetchall()]
            planned_delivered = 0
            planned_heartbeats = 0
            for row in rows:
                delivery = self._dispatch(row, round_index, timestamp, policy)
                planned_delivered += 1
                if delivery["message_type"] == "heartbeat":
                    planned_heartbeats += 1
            self.debt_delivered[group_id] += planned_delivered
            self.total_dispatched += planned_delivered
            entitled_num_round = self.config.total_slots * self.weight_scaled[group_id]
            self.window[group_id].append((timestamp, planned_delivered, entitled_num_round))
            observed_delivered = int(self.round_observed.get(group_id, 0))
            observed_heartbeats = int(self.round_observed_heartbeat.get(group_id, 0))
            debt_num = (
                self.observed_total * self.weight_scaled[group_id]
                - self.observed_debt_delivered[group_id] * self.W_int
            )
            debt_den = self.W_int
            fair_debt = debt_num / debt_den if debt_den else 0.0
            episode = self.episodes.get(group_id)
            reason_codes = ["weighted_largest_remainder"]
            if policy.startswith("drain"):
                reason_codes.append("backlog_threshold_drain")
            if observed_heartbeats or planned_heartbeats:
                reason_codes.append("heartbeat_floor")
            if guard_adjustments:
                reason_codes.append("rolling_starvation_guard")
            basis = json.dumps(
                {
                    "rule": "one_official_quota_per_round_group",
                    "policy": policy,
                    "fair_vector": fair_vec,
                    "drain_vector": drain_vec,
                    "drain_target": drain_targets,
                    "selected_vector": selected,
                    "episode_id": episode["episode_id"] if episode else None,
                    "trigger_time_ms": episode["trigger_time_ms"] if episode else None,
                    "trigger_backlog": episode["trigger_backlog"] if episode else None,
                    "weights": {item.group_id: item.weight for item in self.groups},
                    "total_slots": self.config.total_slots,
                    "guard_adjustments": guard_adjustments,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            entitled = self.config.total_slots * self.weight_scaled[group_id] / self.W_int if self.W_int else 0.0
            self.round_writer.writerow(
                {
                    "round": round_index,
                    "time_ms": timestamp,
                    "group_id": group_id,
                    "weight": group.weight,
                    "total_slots": self.config.total_slots,
                    "backlog": backlogs[group_id],
                    "threshold": thresholds[group_id],
                    "arrival_rate_per_s": round(self.arrival_rate_ema[group_id], 3),
                    "fair_quota_candidate": fair_vec[group_id],
                    "drain_quota_candidate": drain_vec[group_id],
                    "selected_policy": policy,
                    "granted_quota": quota,
                    "quota_min": group.quota_min,
                    "quota_max": group.quota_max,
                    "delivered": observed_delivered,
                    "heartbeat_delivered": observed_heartbeats,
                    "planned_delivered": planned_delivered,
                    "entitled_quota": round(entitled, 6),
                    "debt_numerator": debt_num,
                    "debt_denominator": debt_den,
                    "fair_debt": round(fair_debt, 6),
                    "starvation_guard": ";".join(guard_adjustments),
                    "reason_codes": ";".join(reason_codes),
                    "basis": basis,
                }
            )
        self.round_handle.flush()

    def _dispatch(self, row: dict[str, Any], round_index: int, timestamp: int, policy: str) -> dict[str, Any]:
        self.delivery_seq += 1
        group_id = str(row["group_id"])
        message_type = str(row["msg_type"] or "message")
        latency = max(0, timestamp - int(row["ts"]))
        delivery = {
            "delivery_id": f"D{self.delivery_seq:09d}",
            "round": round_index,
            "time_ms": timestamp,
            "group_id": group_id,
            "partition": str(row["partition"]),
            "offset": int(row["offset"]),
            "message_id": str(row["message_id"]),
            "message_type": message_type,
            "priority": int(row["priority"]),
            "attempt": int(row["attempts"]) + 1,
            "latency_ms": latency,
            "policy": policy,
        }
        self.delivery_handle.write(json.dumps(delivery, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.conn.execute(
            """
            UPDATE messages SET status='dispatched', attempts=attempts+1
            WHERE group_id=? AND partition=? AND offset=?
            """,
            (group_id, str(row["partition"]), int(row["offset"])),
        )
        group = self.group_by_id.get(group_id)
        if message_type == "heartbeat":
            self.heartbeat_hist.add(min(latency, 15_000))
            self.heartbeat_delivered += 1
        elif group is not None and group.sla_latency and message_type in FRAME_TYPES:
            self.frame_hist.add(latency)
        return delivery

    def _write_snapshot(self, timestamp: int) -> None:
        for group in self.groups:
            group_id = group.group_id
            partitions = group.partitions or tuple(sorted(self.partitions))
            group_arrived = 0
            group_confirmed = 0
            group_backlog = 0
            for partition in partitions:
                key = self._key(group_id, partition)
                arrived = self.arrived[key]
                confirmed = self.confirmed[key]
                backlog = max(0, arrived - confirmed)
                group_arrived += arrived
                group_confirmed += confirmed
                group_backlog += backlog
                self.curve_writer.writerow(
                    {
                        "time_ms": timestamp,
                        "group_id": group_id,
                        "partition": partition,
                        "arrived_total": arrived,
                        "confirmed_total": confirmed,
                        "backlog": backlog,
                        "rollback_reopened_total": self.rollback_reopened[key],
                        "event_seq": self.event_seq,
                    }
                )
            self.group_curve_writer.writerow(
                {
                    "time_ms": timestamp,
                    "group_id": group_id,
                    "arrived_total": group_arrived,
                    "confirmed_total": group_confirmed,
                    "backlog": group_backlog,
                    "arrival_rate_per_s": round(self.arrival_rate_ema[group_id], 3),
                    "delivered_last_round": self.window[group_id][-1][1] if self.window[group_id] else 0,
                    "granted_quota": self.last_granted.get(group_id, 0),
                }
            )
        self.curve_handle.flush()
        self.group_curve_handle.flush()

    def _build_summary(self, start_time: int, rounds: int) -> dict[str, Any]:
        peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "schema_version": "delivery-kernel-1.0",
            "status": "ok",
            "input_root": str(self.paths.root),
            "output_dir": str(self.output_dir),
            "start_time_ms": start_time,
            "round_interval_ms": self.config.round_interval_ms,
            "timeline_interval_ms": self.config.timeline_interval_ms,
            "rounds": rounds,
            "groups": [group.group_id for group in self.groups],
            "partitions": sorted(self.partitions),
            "input_files": {name: str(path) for name, path in (
                ("arrivals", self.paths.arrivals), ("groups", self.paths.groups),
                ("config", self.paths.config), ("events", self.paths.events),
                ("scenario", self.paths.scenario),
            ) if path is not None},
            "input_sha256": self.input_hashes,
            "counts": {
                "arrival_records_counted": sum(self.arrived.values()),
                "prewindow_arrivals": self.prewindow_arrivals,
                "valid_ack_sites": sum(self.confirmed.values()),
                "duplicate_ack_events_ignored": self.duplicate_ack_events,
                "duplicate_ack_keys": len(self.duplicate_ack_keys),
                "failure_events": self.failure_count,
                "rollback_events": self.rollback_count,
                "rollback_reopened_sites": sum(self.rollback_reopened.values()),
                "delivery_attempts": self.total_dispatched,
                "observed_confirmations": self.observed_total,
                "heartbeat_delivered": self.heartbeat_delivered,
                "unknown_events": self.unknown_events,
                "orphan_acks": self.orphan_acks,
                "threshold_episodes": self.episode_count,
            },
            "latency": {
                "sla_frame": self.frame_hist.as_dict(),
                "heartbeat": self.heartbeat_hist.as_dict(),
            },
            "resource": {
                "peak_rss_kib": peak_rss_kib,
                "peak_rss_mib": round(peak_rss_kib / 1024, 2),
                "elapsed_wall_s": round(time.perf_counter() - self.started_wall, 3),
                "memory_profile": self.config.memory_profile,
            },
            "outputs": {
                "round_decisions_csv": "round_decisions.csv",
                "backlog_curve_csv": "backlog_curve.csv",
                "group_backlog_curve_csv": "group_backlog_curve.csv",
                "delivery_records_jsonl": "delivery_records.jsonl",
                "observed_deliveries_jsonl": "observed_deliveries.jsonl",
                "threshold_episodes_jsonl": "threshold_episodes.jsonl",
                "rollback_reconciliation_jsonl": "rollback_reconciliation.jsonl",
                "state_sqlite": self.db_path.name if self.keep_state_db else None,
            },
        }

    def _close(self) -> None:
        for handle in (
            self.round_handle, self.curve_handle, self.group_curve_handle,
            self.delivery_handle, self.observed_handle, self.episode_handle, self.rollback_handle,
        ):
            try:
                handle.close()
            except Exception:
                pass
        try:
            self.conn.close()
        except Exception:
            pass
        if not self.keep_state_db:
            try:
                self.db_path.unlink(missing_ok=True)
            except OSError:
                pass


def csv_writer(handle: Any, fieldnames: list[str]) -> Any:
    import csv

    writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    return writer


def run_kernel(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    memory_profile: str | None = None,
    timeline_interval_ms: int | None = None,
    round_interval_ms: int | None = None,
    keep_state_db: bool = True,
) -> dict[str, Any]:
    return KernelRun(
        input_path,
        output_dir,
        memory_profile=memory_profile,
        timeline_interval_ms=timeline_interval_ms,
        round_interval_ms=round_interval_ms,
        keep_state_db=keep_state_db,
    ).run()
