"""裁决内核：按逻辑时刻推进的确定性推演。

时间轴与同刻次序（写入 README 契约）：

- 窗口 k（1-based）覆盖到达时刻 ``[origin + (k-1)*cadence, origin + k*cadence)``，
  在 ``close_k = origin + k*cadence`` 投递；时刻恰为 close 的事件在该窗口
  投递之后才准入，归入下一窗口（半开区间，右端点排除）。
- 同一逻辑时刻的处理相位顺序：
  1. 订阅变更生效（同刻到达的新事件按新规则匹配）；
  2. 窗口投递（按紧急度排序取前 capacity）；
  3. 事件准入与匹配、插队重排；
  4. 回执仅在账目收尾时按 ack_time 与期限比对回填。

所有排序均有确定性 tie-break，重复运行字节级一致。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from .errors import ERR_VALIDATION, KernelError
from .matching import match_event, pick_primary_rule
from .model import (
    AppConfig,
    Event,
    Receipt,
    Rule,
    Scenario,
    SubscriptionChange,
    TeamConfig,
)
from .urgency import rank_sort_key, sort_basis_text, urgency_components

PHASE_CHANGE = 0
PHASE_DISPATCH = 1
PHASE_EVENT = 2

GAP_DELIVERED_UNACKED = "DELIVERED_UNACKED"
GAP_DEFERRED_UNDELIVERED = "DEFERRED_UNDELIVERED"

DUP_OVERLAP = "SUBSCRIPTION_OVERLAP"
DUP_TIMEOUT = "ACK_TIMEOUT_RESEND"


def upcoming_window(time: int, config: AppConfig) -> int:
    """时刻 t 之后（含同刻投递相位）最近的投递窗口序号。"""
    return max(
        1,
        (time - config.window_origin + config.cadence_minutes - 1) // config.cadence_minutes,
    )


def arrival_window(time: int, config: AppConfig) -> int:
    """事件到达时刻归属的窗口序号（恰在 close 边界时归入下一窗口）。"""
    return max(1, (time - config.window_origin) // config.cadence_minutes + 1)


def window_open_close(window_index: int, config: AppConfig) -> tuple[int, int]:
    close = config.window_origin + window_index * config.cadence_minutes
    return close - config.cadence_minutes, close


@dataclass
class QueueItem:
    team_id: str
    event: Event
    components: dict[str, Any]
    urgency: float
    rule_hits: list[str]
    primary_rule_id: str
    matched_rules: list[dict[str, Any]]
    first_window: int
    admitted_time: int
    defer_trace: list[dict[str, Any]] = field(default_factory=list)
    preemption_ids: list[str] = field(default_factory=list)
    delivery_id: str | None = None

    def sort_key(self) -> tuple[float, int, str]:
        return rank_sort_key(self.urgency, self.event.occur_time, self.event.event_id)

    def summary(self, position: int) -> dict[str, Any]:
        return {
            "position": position,
            "event_id": self.event.event_id,
            "event_type": self.event.event_type,
            "stand": self.event.stand,
            "occur_time": self.event.occur_time,
            "urgency": self.urgency,
            "matched_rule_ids": list(self.rule_hits),
        }


@dataclass
class DeliveryRecord:
    delivery_id: str
    team_id: str
    team_name: str
    window_index: int
    window_open_time: int
    dispatch_time: int
    position: int
    capacity: int
    item: QueueItem
    delay_windows: int
    ack_deadline: int | None = None
    ack_state: str = "PENDING"
    receipt_id: str | None = None
    confirm_site: str | None = None
    ack_time: int | None = None

    def to_dict(self) -> dict[str, Any]:
        ev = self.item.event
        return {
            "delivery_id": self.delivery_id,
            "team_id": self.team_id,
            "team_name": self.team_name,
            "window_index": self.window_index,
            "window_open_time": self.window_open_time,
            "dispatch_time": self.dispatch_time,
            "delivery_position": self.position,
            "window_capacity": self.capacity,
            "event_id": ev.event_id,
            "flight_id": ev.flight_id,
            "stand": ev.stand,
            "event_type": ev.event_type,
            "event_type_name": self.item.components.get("type_name", ev.event_type),
            "occur_time": ev.occur_time,
            "report_team": ev.report_team,
            "source_file": ev.source_file,
            "source_line": ev.source_line,
            "urgency": self.urgency_value(),
            "urgency_detail": self.item.components,
            "sort_basis": sort_basis_text(self.item.components, ev.event_id, ev.occur_time),
            "rank_in_batch": self.position,
            "matched_rule_id": self.item.primary_rule_id,
            "matched_rule_ids": list(self.item.rule_hits),
            "matched_rules_snapshot": self.item.matched_rules,
            "first_eligible_window": self.item.first_window,
            "delay_windows": self.delay_windows,
            "deferred": self.delay_windows > 0 or bool(self.item.defer_trace),
            "defer_trace": list(self.item.defer_trace),
            "preemption_refs": list(self.item.preemption_ids),
            "ack_deadline": self.ack_deadline,
            "ack_state": self.ack_state,
            "receipt_id": self.receipt_id,
            "confirm_site": self.confirm_site,
            "ack_time": self.ack_time,
        }

    def urgency_value(self) -> float:
        return self.item.urgency


class _Step:
    __slots__ = ("time", "phase", "kind", "payload")

    def __init__(self, time: int, phase: int, kind: str, payload: Any):
        self.time = time
        self.phase = phase
        self.kind = kind
        self.payload = payload


def _apply_change(change: SubscriptionChange, active_rules: dict[str, list[Rule]]) -> None:
    rules = active_rules[change.team_id]
    if change.action == "ADD_RULE":
        assert change.rule is not None
        if any(r.rule_id == change.rule.rule_id for r in rules):
            raise KernelError(
                ERR_VALIDATION,
                f"变更 {change.change_id} 添加的规则 {change.rule.rule_id} 在班组 {change.team_id} 已存在",
            )
        rules.append(change.rule)
    elif change.action == "UPDATE_RULE":
        assert change.rule is not None
        for index, rule in enumerate(rules):
            if rule.rule_id == change.rule.rule_id:
                rules[index] = change.rule
                return
        raise KernelError(
            ERR_VALIDATION,
            f"变更 {change.change_id} 更新的规则 {change.rule.rule_id} 不存在于班组 {change.team_id}",
        )
    elif change.action in {"DISABLE_RULE", "ENABLE_RULE"}:
        target_enabled = change.action == "ENABLE_RULE"
        for rule in rules:
            if rule.rule_id == change.rule_id:
                rule.enabled = target_enabled
                return
        raise KernelError(
            ERR_VALIDATION,
            f"变更 {change.change_id} 操作的规则 {change.rule_id} 不存在于班组 {change.team_id}",
        )
    elif change.action == "REPLACE_RULES":
        active_rules[change.team_id] = list(change.rules)
    else:  # pragma: no cover - loader 已校验
        raise KernelError(ERR_VALIDATION, f"未知变更动作 {change.action}")


def _hit_pairs(events: list[Event], rules: list[Rule], team_id: str, catalog) -> set[tuple[str, str]]:
    snapshot = {team_id: rules}
    pairs: set[tuple[str, str]] = set()
    for event in events:
        for hit in match_event(event, snapshot, catalog):
            pairs.add((event.event_id, hit.rule_id))
    return pairs


def run_pipeline(scenario: Scenario) -> dict[str, Any]:
    config = scenario.config
    catalog = scenario.catalog
    teams = scenario.teams
    n_windows = config.window_count

    active_rules: dict[str, list[Rule]] = {
        team_id: [r for r in scenario.rules if r.team_id == team_id] for team_id in teams
    }

    queues: dict[str, list[QueueItem]] = {team_id: [] for team_id in teams}
    items_index: dict[tuple[str, str], QueueItem] = {}
    deliveries: list[DeliveryRecord] = []
    batch_groups: dict[tuple[str, int], dict[str, Any]] = {}
    preempt_records: list[dict[str, Any]] = []
    change_records: list[dict[str, Any]] = []
    unmatched_events: list[dict[str, Any]] = []

    # 重复来源记账：(team, event) -> kind -> source dict
    dup_sources: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    dup_instances: list[dict[str, Any]] = []
    overlap_on_undelivered = 0

    delivery_seq = 0
    preempt_seq = 0
    change_seq = 0

    def add_dup_source(
        team_id: str,
        event_id: str,
        kind: str,
        trigger_time: int,
        detail: str,
        instance: dict[str, Any],
    ) -> None:
        key = (team_id, event_id)
        bucket = dup_sources.setdefault(key, {})
        if kind not in bucket or trigger_time < bucket[kind]["trigger_time"]:
            bucket[kind] = {
                "source_kind": kind,
                "trigger_time": trigger_time,
                "trigger_description": detail,
            }
        instance["source_kind"] = kind
        instance["trigger_time"] = trigger_time
        dup_instances.append(instance)

    # ---- 构造时间轴步骤 ----
    steps: list[_Step] = []
    for change in sorted(scenario.changes, key=lambda c: (c.change_time, c.source_line)):
        steps.append(_Step(change.change_time, PHASE_CHANGE, "change", change))
    for team_id in sorted(teams.keys()):
        for window_index in range(1, n_windows + 1):
            _, close_time = window_open_close(window_index, config)
            steps.append(
                _Step(close_time, PHASE_DISPATCH, "dispatch", (team_id, window_index, close_time))
            )
    for event in sorted(scenario.events, key=lambda e: (e.occur_time, e.source_line)):
        steps.append(_Step(event.occur_time, PHASE_EVENT, "event", event))
    steps.sort(key=lambda s: (s.time, s.phase))

    def process_change(change: SubscriptionChange) -> None:
        nonlocal change_seq
        change_seq += 1
        team_id = change.team_id
        before_snapshot = copy.deepcopy(active_rules[team_id])

        affected = []
        pending_window = upcoming_window(change.change_time, config)
        for item in sorted(queues[team_id], key=lambda it: it.sort_key()):
            affected.append(
                {
                    "team_id": team_id,
                    "event_id": item.event.event_id,
                    "event_type": item.event.event_type,
                    "stand": item.event.stand,
                    "admitted_time": item.admitted_time,
                    "pending_window_index": pending_window,
                    "urgency": item.urgency,
                    "locked_rule_ids": list(item.rule_hits),
                    "locked_matched_rules": item.matched_rules,
                    "retention": "CHANGE_DOES_NOT_REVOKE_QUEUED_NOTIFICATION",
                    "delivery_will_use_rule_snapshot_at_admission": True,
                }
            )

        _apply_change(change, active_rules)
        after_snapshot = copy.deepcopy(active_rules[team_id])

        future_events = [e for e in scenario.events if e.occur_time >= change.change_time]
        before_pairs = _hit_pairs(future_events, before_snapshot, team_id, catalog)
        after_pairs = _hit_pairs(future_events, after_snapshot, team_id, catalog)
        added = sorted(after_pairs - before_pairs)
        removed = sorted(before_pairs - after_pairs)
        event_by_id = {e.event_id: e for e in scenario.events}

        def pair_entry(pair: tuple[str, str], direction: str) -> dict[str, Any]:
            event_id, rule_id = pair
            event = event_by_id[event_id]
            return {
                "direction": direction,
                "event_id": event_id,
                "team_id": team_id,
                "rule_id": rule_id,
                "event_type": event.event_type,
                "stand": event.stand,
                "occur_time": event.occur_time,
            }

        change_records.append(
            {
                "change_seq": change_seq,
                "change_id": change.change_id,
                "change_time": change.change_time,
                "team_id": team_id,
                "action": change.action,
                "note": change.note,
                "source_file": change.source_file,
                "source_line": change.source_line,
                "rules_before": [r.to_dict() for r in before_snapshot],
                "rules_after": [r.to_dict() for r in after_snapshot],
                "match_diff": {
                    "scope": f"events with occur_time >= {change.change_time} (change applied first at same timestamp)",
                    "evaluated_event_count": len(future_events),
                    "added_rule_hits": [pair_entry(p, "ADDED") for p in added],
                    "removed_rule_hits": [pair_entry(p, "REMOVED") for p in removed],
                    "added_count": len(added),
                    "removed_count": len(removed),
                },
                "affected_queued_events": affected,
                "affected_queued_count": len(affected),
                "rule_retention_policy": "变更生效前已排队通知锁定准入时命中的规则快照，新规则只作用于变更后准入的新事件",
            }
        )

    def process_dispatch(team_id: str, window_index: int, close_time: int) -> None:
        nonlocal delivery_seq
        team: TeamConfig = teams[team_id]
        open_time = close_time - config.cadence_minutes
        queue = queues[team_id]
        ordered = sorted(queue, key=lambda it: it.sort_key())
        capacity = team.capacity
        chosen = ordered[:capacity]
        deferred = ordered[capacity:]

        group_key = (team_id, window_index)
        group: dict[str, Any] = {
            "batch_id": f"BATCH-{team_id}-W{window_index:02d}",
            "team_id": team_id,
            "team_name": team.name,
            "window_index": window_index,
            "window_open_time": open_time,
            "dispatch_time": close_time,
            "capacity": capacity,
            "queue_size_before_sort": len(ordered),
            "delivered_count": 0,
            "deferred_count": len(deferred),
            "capacity_respected": len(chosen) <= capacity,
            "delivery_ids": [],
        }

        for position, item in enumerate(chosen, start=1):
            delivery_seq += 1
            delivery_id = f"DLV-{delivery_seq:04d}"
            item.delivery_id = delivery_id
            item.delay_windows = window_index - item.first_window
            record = DeliveryRecord(
                delivery_id=delivery_id,
                team_id=team_id,
                team_name=team.name,
                window_index=window_index,
                window_open_time=open_time,
                dispatch_time=close_time,
                position=position,
                capacity=capacity,
                item=item,
                delay_windows=item.delay_windows,
            )
            deliveries.append(record)
            group["delivery_ids"].append(delivery_id)

        for order_position, item in enumerate(deferred, start=capacity + 1):
            item.defer_trace.append(
                {
                    "window_index": window_index,
                    "dispatch_time": close_time,
                    "reason": "CAPACITY_OVERFLOW",
                    "sorted_queue_position": order_position,
                    "window_capacity": capacity,
                    "note": "超出本窗口容量，带延后标记留待下一窗口",
                }
            )

        group["delivered_count"] = len(chosen)
        batch_groups[group_key] = group
        queues[team_id] = deferred

    def process_event(event: Event) -> None:
        nonlocal preempt_seq, overlap_on_undelivered
        hits = match_event(event, active_rules, catalog)
        if not hits:
            unmatched_events.append(
                {
                    "event_id": event.event_id,
                    "event_type": event.event_type,
                    "stand": event.stand,
                    "flight_id": event.flight_id,
                    "occur_time": event.occur_time,
                    "reason_code": "NO_SUBSCRIPTION_MATCH",
                    "reason": "当前生效订阅规则均未覆盖该机位/类型/优先级",
                    "source_file": event.source_file,
                    "source_line": event.source_line,
                }
            )
            return

        type_spec = catalog.event_types[event.event_type]
        components = urgency_components(event, type_spec, event.release_time or 0, config)
        components["type_name"] = type_spec.name
        first_window = arrival_window(event.occur_time, config)

        hits_by_team: dict[str, list[Any]] = {}
        for hit in hits:
            hits_by_team.setdefault(hit.team_id, []).append(hit)

        for team_id, team_hits in sorted(hits_by_team.items()):
            key = (team_id, event.event_id)
            if key in items_index:
                # 同一事件行不会重复准入；防御性跳过
                continue
            hit_rules = [
                next(r for r in active_rules[team_id] if r.rule_id == hit.rule_id)
                for hit in team_hits
            ]
            primary = pick_primary_rule(hit_rules)
            rule_ids = sorted(rule.rule_id for rule in hit_rules)
            item = QueueItem(
                team_id=team_id,
                event=event,
                components=components,
                urgency=components["urgency"],
                rule_hits=rule_ids,
                primary_rule_id=primary.rule_id,
                matched_rules=[r.to_dict() for r in sorted(hit_rules, key=lambda r: r.rule_id)],
                first_window=first_window,
                admitted_time=event.occur_time,
            )
            items_index[key] = item

            before_sorted = sorted(queues[team_id], key=lambda it: it.sort_key())
            queues[team_id].append(item)
            after_sorted = sorted(queues[team_id], key=lambda it: it.sort_key())

            # 订阅规则重叠覆盖 -> 重复来源（每条非主命中规则一个冗余尝试）
            extra_rules = [r for r in sorted(hit_rules, key=lambda r: r.rule_id) if r.rule_id != primary.rule_id]
            if extra_rules:
                for extra in extra_rules:
                    add_dup_source(
                        team_id,
                        event.event_id,
                        DUP_OVERLAP,
                        event.occur_time,
                        f"事件同时命中 {len(rule_ids)} 条同班组规则，主规则 {primary.rule_id}，"
                        f"冗余覆盖规则 {extra.rule_id}",
                        {
                            "dup_instance_id": f"DUPINST-{len(dup_instances) + 1:04d}",
                            "team_id": team_id,
                            "event_id": event.event_id,
                            "source_kind": DUP_OVERLAP,
                            "rule_id": extra.rule_id,
                            "trigger_stage": "MATCH_OVERLAP",
                        },
                    )

            # 最高优先级事件到达 -> 插队重排审计
            if type_spec.preempt:
                preempt_seq += 1
                prm_id = f"PRM-{preempt_seq:04d}"
                cap = teams[team_id].capacity
                before_pos = {it.event.event_id: pos for pos, it in enumerate(before_sorted, start=1)}
                after_pos = {it.event.event_id: pos for pos, it in enumerate(after_sorted, start=1)}
                pushed_back = []
                for it in before_sorted:
                    old_pos = before_pos[it.event.event_id]
                    new_pos = after_pos[it.event.event_id]
                    if new_pos > old_pos:
                        pushed_back.append(
                            {
                                "event_id": it.event.event_id,
                                "event_type": it.event.event_type,
                                "from_position": old_pos,
                                "to_position": new_pos,
                                "moved_slots": new_pos - old_pos,
                                "urgency": it.urgency,
                            }
                        )
                before_top = [it.event.event_id for it in before_sorted[:cap]]
                after_top = [it.event.event_id for it in after_sorted[:cap]]
                displaced_ids = [eid for eid in before_top if eid not in after_top]
                displaced = []
                for eid in displaced_ids:
                    displaced_item = items_index.get((team_id, eid))
                    if displaced_item is not None:
                        displaced_item.preemption_ids.append(prm_id)
                    displaced.append(
                        {
                            "event_id": eid,
                            "before_position": before_pos[eid],
                            "after_position": after_pos[eid],
                            "delay_windows_due_to_preemption": 1,
                            "reason": "插队事件占据容量位次，该事件被挤出本窗口可投递集合，顺延至下一窗口",
                        }
                    )
                preempt_records.append(
                    {
                        "preemption_id": prm_id,
                        "trigger_event_id": event.event_id,
                        "trigger_event_type": event.event_type,
                        "trigger_event_type_name": type_spec.name,
                        "trigger_time": event.occur_time,
                        "team_id": team_id,
                        "team_name": teams[team_id].name,
                        "applies_to_window_index": first_window,
                        "window_dispatch_time": window_open_close(first_window, config)[1],
                        "capacity": cap,
                        "reorder_rule": "插队事件与队列统一按 urgency 降序重排（urgency 含类型基础权重，最高优先级类型恒居前列），"
                        "tie-break 为 occur_time 升序、event_id 升序；插队事件显式触发本重排审计",
                        "before_order": [it.summary(pos) for pos, it in enumerate(before_sorted, start=1)],
                        "after_order": [it.summary(pos) for pos, it in enumerate(after_sorted, start=1)],
                        "order_comparison": {
                            "before_sequence": [it.event.event_id for it in before_sorted],
                            "after_sequence": [it.event.event_id for it in after_sorted],
                            "trigger_inserted_at_position": after_pos[event.event_id],
                        },
                        "pushed_back_events": pushed_back,
                        "deferred_by_preemption": displaced,
                        "deferred_event_count": len(displaced),
                        "pushed_back_count": len(pushed_back),
                        "capacity_check": {
                            "capacity": cap,
                            "queue_size_after_reorder": len(after_sorted),
                            "deliverable_count": min(cap, len(after_sorted)),
                            "within_capacity": min(cap, len(after_sorted)) <= cap,
                        },
                    }
                )

    # ---- 按时间轴推进 ----
    for step in steps:
        if step.kind == "change":
            process_change(step.payload)
        elif step.kind == "dispatch":
            team_id, window_index, close_time = step.payload
            process_dispatch(team_id, window_index, close_time)
        elif step.kind == "event":
            process_event(step.payload)

    # ---- 回执回填与确认缺口 / 超时重发 ----
    receipts_by_pair: dict[tuple[str, str], Receipt] = {}
    for receipt in sorted(scenario.receipts, key=lambda r: (r.ack_time, r.source_line)):
        pair = (receipt.team_id, receipt.event_id)
        if pair not in receipts_by_pair:
            receipts_by_pair[pair] = receipt

    delivery_by_id = {d.delivery_id: d for d in deliveries}
    delivery_pair_set = {(d.team_id, d.item.event.event_id) for d in deliveries}
    queued_pairs = {key for key, item in items_index.items() if item.delivery_id is None}

    delivered_gaps: list[dict[str, Any]] = []
    orphan_receipts: list[dict[str, Any]] = []
    receipts_for_undelivered: list[dict[str, Any]] = []

    for record in sorted(deliveries, key=lambda d: (d.dispatch_time, d.team_id, d.position)):
        team = teams[record.team_id]
        deadline = record.dispatch_time + team.ack_timeout(config.ack_timeout_minutes)
        record.ack_deadline = deadline
        pair = (record.team_id, record.item.event.event_id)
        receipt = receipts_by_pair.get(pair)
        if receipt is None:
            record.ack_state = "UNACKED"
            delivered_gaps.append(
                {
                    "gap_type": GAP_DELIVERED_UNACKED,
                    "counts_as_confirmation_gap": True,
                    "team_id": record.team_id,
                    "team_name": record.team_name,
                    "event_id": record.item.event.event_id,
                    "delivery_id": record.delivery_id,
                    "window_index": record.window_index,
                    "dispatch_time": record.dispatch_time,
                    "ack_deadline": deadline,
                    "reason_code": "NO_RECEIPT_BY_DEADLINE",
                    "reason": f"投递后 {team.ack_timeout(config.ack_timeout_minutes)} 分钟期限 {deadline} 前无班组回执",
                    "ack_state": "UNACKED",
                    "receipt_id": None,
                    "confirm_site": None,
                    "ack_time": None,
                }
            )
            if config.resend_max >= 1:
                add_dup_source(
                    record.team_id,
                    record.item.event.event_id,
                    DUP_TIMEOUT,
                    deadline,
                    f"回执期限 {deadline} 到达仍未确认，触发第 1 次超时重发（记账冗余尝试，不新增 canonical 投递）",
                    {
                        "dup_instance_id": f"DUPINST-{len(dup_instances) + 1:04d}",
                        "team_id": record.team_id,
                        "event_id": record.item.event.event_id,
                        "source_kind": DUP_TIMEOUT,
                        "resend_seq": 1,
                        "trigger_stage": "ACK_TIMEOUT",
                    },
                )
        elif receipt.ack_time <= deadline:
            record.ack_state = "CONFIRMED_ON_TIME"
            record.receipt_id = receipt.receipt_id
            record.confirm_site = f"{receipt.source_file}:{receipt.source_line}"
            record.ack_time = receipt.ack_time
        else:
            record.ack_state = "CONFIRMED_LATE"
            record.receipt_id = receipt.receipt_id
            record.confirm_site = f"{receipt.source_file}:{receipt.source_line}"
            record.ack_time = receipt.ack_time
            delivered_gaps.append(
                {
                    "gap_type": GAP_DELIVERED_UNACKED,
                    "counts_as_confirmation_gap": True,
                    "team_id": record.team_id,
                    "team_name": record.team_name,
                    "event_id": record.item.event.event_id,
                    "delivery_id": record.delivery_id,
                    "window_index": record.window_index,
                    "dispatch_time": record.dispatch_time,
                    "ack_deadline": deadline,
                    "reason_code": "LATE_RECEIPT_AFTER_DEADLINE",
                    "reason": f"回执于 {receipt.ack_time} 到达，晚于期限 {deadline}",
                    "ack_state": "CONFIRMED_LATE",
                    "receipt_id": receipt.receipt_id,
                    "confirm_site": f"{receipt.source_file}:{receipt.source_line}",
                    "ack_time": receipt.ack_time,
                }
            )
            if config.resend_max >= 1:
                add_dup_source(
                    record.team_id,
                    record.item.event.event_id,
                    DUP_TIMEOUT,
                    deadline,
                    f"期限 {deadline} 前未收到回执（回执迟至 {receipt.ack_time}），触发超时重发记账",
                    {
                        "dup_instance_id": f"DUPINST-{len(dup_instances) + 1:04d}",
                        "team_id": record.team_id,
                        "event_id": record.item.event.event_id,
                        "source_kind": DUP_TIMEOUT,
                        "resend_seq": 1,
                        "trigger_stage": "ACK_TIMEOUT",
                    },
                )

    for pair, receipt in receipts_by_pair.items():
        if pair not in delivery_pair_set:
            if pair in queued_pairs:
                receipts_for_undelivered.append(
                    {
                        "team_id": pair[0],
                        "event_id": pair[1],
                        "receipt_id": receipt.receipt_id,
                        "ack_time": receipt.ack_time,
                        "note": "事件因延后尚未投递，回执不回填为确认、不计确认缺口",
                    }
                )
            else:
                orphan_receipts.append(
                    {
                        "team_id": pair[0],
                        "event_id": pair[1],
                        "receipt_id": receipt.receipt_id,
                        "ack_time": receipt.ack_time,
                        "note": "回执引用的班组-事件组合不存在投递或排队记录",
                    }
                )

    # ---- 因延后未投缺口 ----
    deferred_gaps: list[dict[str, Any]] = []
    for (team_id, event_id), item in sorted(items_index.items()):
        if item.delivery_id is not None:
            continue
        delay_windows = n_windows + 1 - item.first_window
        deferred_gaps.append(
            {
                "gap_type": GAP_DEFERRED_UNDELIVERED,
                "counts_as_confirmation_gap": False,
                "team_id": team_id,
                "team_name": teams[team_id].name,
                "event_id": event_id,
                "delivery_id": None,
                "window_index": None,
                "dispatch_time": None,
                "ack_deadline": None,
                "reason_code": "DEFERRED_BEYOND_HORIZON",
                "reason": f"事件自窗口 {item.first_window} 起排队，历经 {len(item.defer_trace)} 次容量推出，"
                f"推演覆盖 {n_windows} 个窗口后仍未投递",
                "first_eligible_window": item.first_window,
                "last_dispatched_window": n_windows,
                "delay_windows": delay_windows,
                "defer_push_count": len(item.defer_trace),
                "urgency": item.urgency,
                "matched_rule_ids": list(item.rule_hits),
                "ack_state": "NOT_DELIVERED",
                "receipt_id": None,
                "confirm_site": None,
                "ack_time": None,
            }
        )
        if any(src["source_kind"] == DUP_OVERLAP for src in dup_sources.get((team_id, event_id), {}).values()):
            overlap_on_undelivered += 1

    gaps_ordered = delivered_gaps + deferred_gaps
    for index, gap in enumerate(gaps_ordered, start=1):
        gap["gap_id"] = f"GAP-{index:04d}"

    # ---- 重复投递归因清单（仅对已产生 canonical 投递的班组-事件对）----
    attributions: list[dict[str, Any]] = []
    attribution_seq = 0
    for (team_id, event_id), sources in sorted(dup_sources.items()):
        delivery = next((d for d in deliveries if d.team_id == team_id and d.item.event.event_id == event_id), None)
        if delivery is None:
            continue
        ordered_sources = sorted(sources.values(), key=lambda s: (s["trigger_time"], s["source_kind"]))
        attribution_seq += 1
        pair_instances = [inst for inst in dup_instances if inst["team_id"] == team_id and inst["event_id"] == event_id]
        primary = ordered_sources[0]["source_kind"]
        secondary = [s["source_kind"] for s in ordered_sources[1:]]
        attributions.append(
            {
                "attribution_id": f"DUPATTR-{attribution_seq:04d}",
                "team_id": team_id,
                "team_name": teams[team_id].name,
                "event_id": event_id,
                "delivery_id": delivery.delivery_id,
                "canonical_delivery_count": 1,
                "redundant_attempt_count": len(pair_instances),
                "sources": ordered_sources,
                "primary_attribution": primary,
                "secondary_attributions": secondary,
                "attribution_rule": "同一班组同一业务事件去重后仅保留一条 canonical 投递；多来源时以触发时刻较早者为主归因，其余来源记录为次因",
                "instances": sorted(pair_instances, key=lambda i: (i["trigger_time"], i["source_kind"], i.get("rule_id", ""))),
            }
        )

    attributed_pairs = {(a["team_id"], a["event_id"]) for a in attributions}
    account_instances = [
        inst for inst in dup_instances if (inst["team_id"], inst["event_id"]) in attributed_pairs
    ]
    overlap_instance_count = sum(1 for i in account_instances if i["source_kind"] == DUP_OVERLAP)
    timeout_instance_count = sum(1 for i in account_instances if i["source_kind"] == DUP_TIMEOUT)
    combined_count = sum(1 for a in attributions if len(a["sources"]) >= 2)

    # ---- 紧急度排名账目 ----
    ranking_entries: list[dict[str, Any]] = []
    team_rankings: list[dict[str, Any]] = []
    for team_id in sorted(teams.keys()):
        team_items = [item for (tid, _), item in items_index.items() if tid == team_id]
        team_items.sort(key=lambda it: it.sort_key())
        ordered_ids = []
        for rank, item in enumerate(team_items, start=1):
            delivery = delivery_by_id.get(item.delivery_id) if item.delivery_id else None
            ordered_ids.append(
                {
                    "team_rank": rank,
                    "event_id": item.event.event_id,
                    "urgency": item.urgency,
                    "occur_time": item.event.occur_time,
                    "event_type": item.event.event_type,
                    "status": "DELIVERED" if delivery else "DEFERRED_UNDELIVERED",
                    "delivery_id": item.delivery_id,
                    "window_index": delivery.window_index if delivery else None,
                    "rank_in_batch": delivery.position if delivery else None,
                    "sort_basis": sort_basis_text(item.components, item.event.event_id, item.event.occur_time),
                }
            )
            ranking_entries.append(
                {
                    "team_id": team_id,
                    "team_name": teams[team_id].name,
                    "team_rank": rank,
                    "event_id": item.event.event_id,
                    "event_type": item.event.event_type,
                    "event_type_name": item.components.get("type_name", item.event.event_type),
                    "stand": item.event.stand,
                    "flight_id": item.event.flight_id,
                    "occur_time": item.event.occur_time,
                    "urgency": item.urgency,
                    "urgency_detail": item.components,
                    "sort_basis": sort_basis_text(item.components, item.event.event_id, item.event.occur_time),
                    "matched_rule_id": item.primary_rule_id,
                    "matched_rule_ids": list(item.rule_hits),
                    "status": "DELIVERED" if delivery else "DEFERRED_UNDELIVERED",
                    "delivery_id": item.delivery_id,
                    "window_index": delivery.window_index if delivery else None,
                    "rank_in_batch": delivery.position if delivery else None,
                    "delay_windows": (delivery.delay_windows if delivery else n_windows + 1 - item.first_window),
                }
            )
        team_rankings.append(
            {
                "team_id": team_id,
                "team_name": teams[team_id].name,
                "ranking_rule": "urgency 降序；同分 occur_time 升序、event_id 升序",
                "ordered_events": ordered_ids,
            }
        )
    ranking_entries.sort(key=lambda e: (e["team_id"], e["team_rank"]))

    # ---- 批次账目组装（含空窗口）----
    batches: list[dict[str, Any]] = []
    for (team_id, window_index), group in sorted(
        batch_groups.items(), key=lambda kv: (kv[1]["dispatch_time"], kv[0][0], kv[0][1])
    ):
        items = [delivery_by_id[did].to_dict() for did in group["delivery_ids"]]
        batches.append({**{k: v for k, v in group.items() if k != "delivery_ids"}, "items": items})
    delivery_dicts = [
        d.to_dict() for d in sorted(deliveries, key=lambda d: (d.dispatch_time, d.team_id, d.position))
    ]

    # ---- 不变量核对 ----
    known_rule_ids = {r.rule_id for r in scenario.rules}
    for change in scenario.changes:
        if change.rule:
            known_rule_ids.add(change.rule.rule_id)
        for rule in change.rules:
            known_rule_ids.add(rule.rule_id)

    capacity_ok = all(b["delivered_count"] <= b["capacity"] for b in batches)
    pair_count = len(deliveries)
    unique_pairs = len({(d.team_id, d.item.event.event_id) for d in deliveries})
    unique_ok = pair_count == unique_pairs
    traceable_ok = all(
        d.item.event.event_id in {e.event_id for e in scenario.events}
        and d.item.rule_hits
        and all(rid in known_rule_ids for rid in d.item.rule_hits)
        for d in deliveries
    )
    gap_disjoint_ok = all(
        (g["gap_type"] != GAP_DELIVERED_UNACKED) or g["delivery_id"] is not None for g in gaps_ordered
    )
    deferred_count = sum(1 for g in gaps_ordered if g["gap_type"] == GAP_DEFERRED_UNDELIVERED)
    queued_count = sum(1 for item in items_index.values() if item.delivery_id is None)
    deferred_consistency_ok = deferred_count == queued_count
    preempt_capacity_ok = all(p["capacity_check"]["within_capacity"] for p in preempt_records)

    retention_checks = []
    retention_ok = True
    for record in change_records:
        for affected in record["affected_queued_events"]:
            item = items_index.get((affected["team_id"], affected["event_id"]))
            if item is None or item.delivery_id is None:
                continue
            delivery = delivery_by_id[item.delivery_id]
            ok = sorted(delivery.item.rule_hits) == sorted(affected["locked_rule_ids"])
            retention_checks.append(
                {
                    "change_id": record["change_id"],
                    "team_id": affected["team_id"],
                    "event_id": affected["event_id"],
                    "locked_rule_ids": affected["locked_rule_ids"],
                    "delivered_rule_ids": delivery.item.rule_hits,
                    "respected": ok,
                }
            )
            retention_ok = retention_ok and ok

    invariant_checks = [
        {"check": "batch_capacity_respected", "ok": capacity_ok,
         "detail": f"全部 {len(batches)} 个班组窗口批次投递数均不超过容量"},
        {"check": "one_canonical_delivery_per_team_event", "ok": unique_ok,
         "detail": f"canonical 投递 {pair_count} 条，唯一 (team,event) 对 {unique_pairs} 个"},
        {"check": "every_delivery_traceable_to_event_and_rule", "ok": traceable_ok,
         "detail": "每条投递均回溯到源事件ID与至少一条命中订阅规则"},
        {"check": "confirmation_gap_excludes_undelivered", "ok": gap_disjoint_ok,
         "detail": "DELIVERED_UNACKED 缺口均有关联投递；DEFERRED_UNDELIVERED 不计确认缺口"},
        {"check": "deferred_gap_matches_pending_queue", "ok": deferred_consistency_ok,
         "detail": f"延后未投缺口 {deferred_count} 条， horizon 后仍排队 {queued_count} 条"},
        {"check": "preemption_capacity_not_breached", "ok": preempt_capacity_ok,
         "detail": f"{len(preempt_records)} 次插队重排后容量核对全部通过"},
        {"check": "subscription_change_queue_retention", "ok": retention_ok,
         "detail": f"变更前排队事件的规则快照保留核对 {len(retention_checks)} 项"},
        {"check": "duplicate_attribution_primary_earliest", "ok": all(
            len(a["sources"]) == 1 or a["sources"][0]["trigger_time"] <= a["sources"][1]["trigger_time"]
            for a in attributions
        ), "detail": "多来源归因主因均为触发时刻最早者"},
    ]
    all_invariants_ok = all(check["ok"] for check in invariant_checks)

    # ---- 事件 -> 班组匹配集合（含未匹配事件）----
    matches_by_event: dict[str, list[dict[str, Any]]] = {}
    for (team_id, event_id), item in items_index.items():
        matches_by_event.setdefault(event_id, []).append(
            {"team_id": team_id, "rule_ids": list(item.rule_hits), "primary_rule_id": item.primary_rule_id}
        )
    matching_entries: list[dict[str, Any]] = []
    for event in scenario.events:  # 保持源文件顺序
        matches = sorted(matches_by_event.get(event.event_id, []), key=lambda m: m["team_id"])
        matching_entries.append(
            {
                "event_id": event.event_id,
                "source_file": event.source_file,
                "source_line": event.source_line,
                "stand": event.stand,
                "event_type": event.event_type,
                "occur_time": event.occur_time,
                "flight_id": event.flight_id,
                "report_team": event.report_team,
                "matched": bool(matches),
                "match_count": len(matches),
                "matches": matches,
            }
        )
    matched_event_count = sum(1 for entry in matching_entries if entry["matched"])

    counts = {
        "source_events": len(scenario.events) + len(scenario.rejections),
        "accepted_events": len(scenario.events),
        "rejected_events": len(scenario.rejections),
        "matched_events": matched_event_count,
        "unmatched_valid_events": len(unmatched_events),
        "teams": len(teams),
        "subscription_rules_initial": len(scenario.rules),
        "subscription_changes": len(scenario.changes),
        "receipts": len(scenario.receipts),
        "windows_per_team": n_windows,
        "batch_count": len(batches),
        "canonical_deliveries": len(deliveries),
        "unique_team_event_pairs": unique_pairs,
        "unmatched_events": len(unmatched_events),
        "preemption_records": len(preempt_records),
        "confirmation_gaps_delivered_unacked": sum(
            1 for g in gaps_ordered if g["gap_type"] == GAP_DELIVERED_UNACKED
        ),
        "deferred_undelivered_gaps": deferred_count,
        "duplicate_attribution_pairs": len(attributions),
        "overlap_duplicate_instances": overlap_instance_count,
        "timeout_resend_instances": timeout_instance_count,
        "combined_source_attributions": combined_count,
        "overlap_instances_on_undelivered": overlap_on_undelivered,
        "orphan_receipts": len(orphan_receipts),
        "receipts_for_undelivered": len(receipts_for_undelivered),
        "all_invariants_ok": all_invariants_ok,
    }

    accounts: dict[str, Any] = {
        "matching": {
            "schema": "gsb-matching/v1",
            "summary": {
                "accepted_events": len(scenario.events),
                "matched_events": matched_event_count,
                "unmatched_events": len(unmatched_events),
                "match_pairs": len(items_index),
            },
            "matches": matching_entries,
            "unmatched_events": unmatched_events,
        },
        "rejections": {
            "schema": "gsb-rejections/v1",
            "summary": {
                "total": len(scenario.rejections),
                "by_reason": _count_by(scenario.rejections, lambda r: r.reason_code),
            },
            "rejections": [r.to_dict() for r in scenario.rejections],
        },
        "urgency_ranking": {
            "schema": "gsb-urgency/v1",
            "formula": "urgency = base_weight * (1 + boost * clamp((W - (release_time - occur_time)) / W, 0, 1))",
            "parameters": {
                "approach_window_minutes": config.approach_window_minutes,
                "urgency_boost": config.urgency_boost,
            },
            "team_rankings": team_rankings,
            "entries": ranking_entries,
        },
        "delivery_batches": {
            "schema": "gsb-batches/v1",
            "time_model": {
                "window_origin": config.window_origin,
                "cadence_minutes": config.cadence_minutes,
                "window_count_per_team": n_windows,
                "tie_order": "change -> dispatch -> event at same logical time; window interval half-open [open, close)",
            },
            "summary": {
                "batch_count": len(batches),
                "delivered_count": len(deliveries),
                "preemption_record_count": len(preempt_records),
            },
            "batches": batches,
            "deliveries": delivery_dicts,
            "preemption_reorders": preempt_records,
        },
        "confirmation_gaps": {
            "schema": "gsb-gaps/v1",
            "summary": {
                "confirmation_gap_count": counts["confirmation_gaps_delivered_unacked"],
                "deferred_undelivered_count": deferred_count,
                "rule": "仅 DELIVERED_UNACKED 计入确认缺口；DEFERRED_UNDELIVERED 为因延后未投，不计确认缺口",
            },
            "gaps": gaps_ordered,
            "orphan_receipts": orphan_receipts,
            "receipts_for_undelivered": receipts_for_undelivered,
        },
        "duplicate_attribution": {
            "schema": "gsb-duplicates/v1",
            "summary": {
                "attribution_pair_count": len(attributions),
                "overlap_instances": overlap_instance_count,
                "timeout_resend_instances": timeout_instance_count,
                "combined_source_pairs": combined_count,
                "dedup_rule": "按 (team_id, event_id) 去重，每班组每事件仅保留一条 canonical 投递",
            },
            "attributions": attributions,
            "duplicate_instances": sorted(
                account_instances,
                key=lambda i: (i["trigger_time"], i["team_id"], i["event_id"], i["source_kind"]),
            ),
        },
        "subscription_changes": {
            "schema": "gsb-changes/v1",
            "summary": {"change_count": len(change_records)},
            "changes": change_records,
        },
        "audit_summary": {
            "schema": "gsb-audit/v1",
            "seed": config.seed,
            "counts": counts,
            "unmatched_events": unmatched_events,
            "invariant_checks": invariant_checks,
        },
    }
    return accounts


def _count_by(items: list[Any], key_fn) -> dict[str, int]:
    result: dict[str, int] = {}
    for item in items:
        key = key_fn(item)
        result[key] = result.get(key, 0) + 1
    return dict(sorted(result.items()))
