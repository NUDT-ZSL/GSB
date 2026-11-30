"""Deterministic batch delivery state machine and audit report builder."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .inputs import Dataset, Event, Message, canonical_events
from .timeutil import json_time


LABELS = {
    "ack_lost": "确认丢失",
    "rebalance": "重平衡",
    "manual_review": "待人工核查",
    "same_offset_redelivery": "同一位点重投",
    "same_id_different_offset": "不同位点的同ID消息",
}


@dataclass
class Window:
    start: int
    end: int
    consumer_id: str
    group_id: str
    partition: str
    logical_time: Any
    batch_id: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "consumer_id": self.consumer_id,
            "group_id": self.group_id,
            "partition": self.partition,
            "logical_time": json_time(self.logical_time),
            "batch_id": self.batch_id,
        }


@dataclass
class ConsumerState:
    group_id: str
    consumer_id: str
    partition: str
    confirmed_offset: int = -1
    active_window: Optional[Window] = None
    delivered_offsets: Set[int] = field(default_factory=set)

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.group_id, self.consumer_id, self.partition)


@dataclass
class Arrival:
    sequence: int
    logical_time: Any
    logical_time_key: Tuple[int, Any]
    partition: str
    offset: int
    message_id: str
    monitor_type: str
    batch_id: str
    batch_order: int
    consumer_id: str
    group_id: str
    accepted: bool
    duplicate_kind: Optional[str] = None
    attribution: Optional[Dict[str, Any]] = None

    def detail(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "sequence": self.sequence,
            "logical_time": json_time(self.logical_time),
            "partition": self.partition,
            "offset": self.offset,
            "batch_id": self.batch_id,
            "consumer_id": self.consumer_id,
            "group_id": self.group_id,
            "delivery_type": "effective" if self.accepted else "duplicate",
            "accepted": self.accepted,
        }
        if not self.accepted:
            result["duplicate_kind"] = self.duplicate_kind
            result["duplicate_kind_label"] = LABELS.get(self.duplicate_kind or "", "")
            result["attribution"] = self.attribution
        return result


@dataclass
class Batch:
    order: int
    batch_id: str
    logical_time: Any
    logical_time_key: Tuple[int, Any]
    consumer_id: str
    group_id: str
    partition: str
    start: int
    end: int
    result: str
    message_offsets: List[int] = field(default_factory=list)
    message_ids: List[str] = field(default_factory=list)
    accepted_ids: List[str] = field(default_factory=list)
    duplicate_ids: List[str] = field(default_factory=list)
    before_confirmed_offset: int = -1
    advanced_to: int = -1
    ack_honored: bool = False
    blocked_reason: Optional[str] = None
    missing_offsets: List[int] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        return {
            "order": self.order,
            "batch_id": self.batch_id,
            "logical_time": json_time(self.logical_time),
            "consumer_id": self.consumer_id,
            "group_id": self.group_id,
            "partition": self.partition,
            "fetch_window": {"start": self.start, "end": self.end},
            "result": self.result,
            "message_offsets": list(self.message_offsets),
            "message_ids": list(self.message_ids),
            "accepted_ids": list(self.accepted_ids),
            "duplicate_ids": list(self.duplicate_ids),
            "before_confirmed_offset": self.before_confirmed_offset,
            "advanced_to": self.advanced_to,
            "acknowledged": self.ack_honored,
            "blocked_reason": self.blocked_reason,
            "missing_offsets": list(self.missing_offsets),
        }


@dataclass
class Rebalance:
    order: int
    logical_time: Any
    logical_time_key: Tuple[int, Any]
    consumer_id: str
    group_id: str
    partition: str
    before_confirmed_offset: int
    after_confirmed_offset: int
    minimum_confirmed_offset: int
    member_offsets: Dict[str, int]
    invalidated_window: Optional[Dict[str, Any]]
    discarded_delivery_coverage: List[int] = field(default_factory=list)
    unconfirmed_message_ids: Set[str] = field(default_factory=set)
    fetch_window: Optional[Dict[str, int]] = None

    def summary(self) -> Dict[str, Any]:
        return {
            "order": self.order,
            "logical_time": json_time(self.logical_time),
            "consumer_id": self.consumer_id,
            "group_id": self.group_id,
            "partition": self.partition,
            "before_confirmed_offset": self.before_confirmed_offset,
            "after_confirmed_offset": self.after_confirmed_offset,
            "minimum_confirmed_offset": self.minimum_confirmed_offset,
            "member_offsets": dict(sorted(self.member_offsets.items())),
            "invalidated_window": self.invalidated_window,
            "discarded_delivery_coverage": list(self.discarded_delivery_coverage),
            "unconfirmed_message_ids": sorted(self.unconfirmed_message_ids),
            "fetch_window": self.fetch_window,
        }


class DeliveryKernel:
    """Run batches, deduplicate business IDs, and audit at-least-once delivery."""

    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset
        self.states: Dict[Tuple[str, str, str], ConsumerState] = {}
        self.group_members: Dict[str, Set[str]] = {}
        self.accepted_counts: Dict[str, int] = {}
        self.accepted_offsets: Dict[str, List[Tuple[str, int]]] = {}
        self.arrivals_by_id: Dict[str, List[Arrival]] = {}
        self.arrival_sequence: Dict[str, int] = {}
        self.batches: List[Batch] = []
        self.batches_by_id: Dict[str, Batch] = {}
        self.rebalances: List[Rebalance] = []
        self.progress: List[Dict[str, Any]] = []
        self.runtime_errors: List[Dict[str, Any]] = []
        self.blocked_ack_attempts: List[Dict[str, Any]] = []
        self._batch_sequence: Dict[str, int] = {}
        self._event_order = 0
        self._result: Optional[Dict[str, Any]] = None

    def run(self) -> Dict[str, Any]:
        if self._result is not None:
            return self._result

        for order, event in enumerate(canonical_events(self.dataset.events), start=1):
            self._event_order = order
            if event.result == "rebalance":
                self._process_rebalance(order, event)
            else:
                self._process_batch(order, event)

        self._finalize_attributions()
        self._result = self._build_result()
        return self._result

    def _state(self, event: Event) -> ConsumerState:
        key = (event.group_id, event.consumer_id, event.partition)
        state = self.states.get(key)
        if state is None:
            state = ConsumerState(
                group_id=event.group_id,
                consumer_id=event.consumer_id,
                partition=event.partition,
            )
            self.states[key] = state
            self.group_members.setdefault(event.group_id, set()).add(event.consumer_id)
        return state

    def _next_batch_id(self, partition: str) -> str:
        number = self._batch_sequence.get(partition, 0) + 1
        self._batch_sequence[partition] = number
        return f"{partition}-B{number:04d}"

    def _partition_messages(self, partition: str, start: int, end: int) -> List[Message]:
        records = self.dataset.messages_by_offset.get(partition, {})
        return [records[offset] for offset in sorted(records) if start <= offset <= end]

    def _runtime_error(self, event: Event, order: int, code: str, message: str) -> None:
        self.runtime_errors.append(
            {
                "code": code,
                "message": message,
                "source_index": event.source_index,
                "event_order": order,
                "logical_time": json_time(event.logical_time),
                "consumer_id": event.consumer_id,
                "group_id": event.group_id,
                "partition": event.partition,
                "result": event.result,
                "input": dict(event.raw),
            }
        )

    def _process_batch(self, order: int, event: Event) -> None:
        state = self._state(event)
        assert event.fetch_start is not None and event.fetch_end is not None
        start = event.fetch_start
        end = event.fetch_end

        if start <= state.confirmed_offset:
            self._runtime_error(
                event,
                order,
                "E_FETCH_BEHIND_COMMITTED",
                "fetch_start must be after the consumer's confirmed offset",
            )
            return

        batch_id = self._next_batch_id(event.partition)
        window = Window(
            start=start,
            end=end,
            consumer_id=event.consumer_id,
            group_id=event.group_id,
            partition=event.partition,
            logical_time=event.logical_time,
            batch_id=batch_id,
        )
        state.active_window = window

        messages = self._partition_messages(event.partition, start, end)
        batch = Batch(
            order=order,
            batch_id=batch_id,
            logical_time=event.logical_time,
            logical_time_key=event.logical_time_key,
            consumer_id=event.consumer_id,
            group_id=event.group_id,
            partition=event.partition,
            start=start,
            end=end,
            result=event.result,
            before_confirmed_offset=state.confirmed_offset,
            advanced_to=state.confirmed_offset,
        )
        self.batches.append(batch)
        self.batches_by_id[batch_id] = batch

        for message in messages:
            state.delivered_offsets.add(message.offset)
            batch.message_offsets.append(message.offset)
            batch.message_ids.append(message.message_id)
            self._record_arrival(order, batch_id, event, message)

        if event.result == "ack_success":
            self._ack_success(batch, state)
        else:
            self._ack_lost(batch, state, messages)

    def _record_arrival(
        self, order: int, batch_id: str, event: Event, message: Message
    ) -> Arrival:
        prior = self.arrivals_by_id.get(message.message_id, [])
        same_offset = any(
            arrival.partition == message.partition and arrival.offset == message.offset
            for arrival in prior
        )
        accepted = self.accepted_counts.get(message.message_id, 0) == 0
        duplicate_kind = None
        if accepted:
            self.accepted_counts[message.message_id] = 1
            self.accepted_offsets[message.message_id] = [(message.partition, message.offset)]
        else:
            duplicate_kind = (
                "same_offset_redelivery" if same_offset else "same_id_different_offset"
            )

        sequence = self.arrival_sequence.get(message.message_id, 0) + 1
        self.arrival_sequence[message.message_id] = sequence
        arrival = Arrival(
            sequence=sequence,
            logical_time=event.logical_time,
            logical_time_key=event.logical_time_key,
            partition=message.partition,
            offset=message.offset,
            message_id=message.message_id,
            monitor_type=message.monitor_type,
            batch_id=batch_id,
            batch_order=order,
            consumer_id=event.consumer_id,
            group_id=event.group_id,
            accepted=accepted,
            duplicate_kind=duplicate_kind,
        )
        self.arrivals_by_id.setdefault(message.message_id, []).append(arrival)

        batch = self.batches_by_id[batch_id]
        if accepted:
            batch.accepted_ids.append(message.message_id)
        else:
            batch.duplicate_ids.append(message.message_id)
        return arrival

    def _ack_success(self, batch: Batch, state: ConsumerState) -> None:
        before = state.confirmed_offset
        records = self.dataset.messages_by_offset.get(batch.partition, {})
        prefix_offsets = [offset for offset in sorted(records) if before < offset <= batch.end]
        missing_offsets = [
            offset for offset in prefix_offsets if offset not in state.delivered_offsets
        ]
        missing_ids = [
            records[offset].message_id
            for offset in prefix_offsets
            if self.accepted_counts.get(records[offset].message_id, 0) == 0
        ]

        if missing_offsets or missing_ids:
            batch.blocked_reason = "unconfirmed_prefix"
            batch.missing_offsets = missing_offsets
            batch.advanced_to = before
            attempt = {
                "batch_id": batch.batch_id,
                "logical_time": json_time(batch.logical_time),
                "consumer_id": batch.consumer_id,
                "group_id": batch.group_id,
                "partition": batch.partition,
                "requested_end": batch.end,
                "before_confirmed_offset": before,
                "missing_offsets": missing_offsets,
                "missing_message_ids": missing_ids,
                "reason": "ack_success would cross an unconfirmed prefix",
            }
            self.blocked_ack_attempts.append(attempt)
            self.progress.append(
                {
                    "sequence": len(self.progress) + 1,
                    "event_order": batch.order,
                    "logical_time": json_time(batch.logical_time),
                    "action": "ack_success_blocked",
                    "partition": batch.partition,
                    "consumer_id": batch.consumer_id,
                    "group_id": batch.group_id,
                    "batch_id": batch.batch_id,
                    "fetch_window": {"start": batch.start, "end": batch.end},
                    "before_confirmed_offset": before,
                    "after_confirmed_offset": before,
                    "position_changed": False,
                    "evidence": attempt,
                }
            )
            return

        state.confirmed_offset = batch.end
        batch.advanced_to = batch.end
        batch.ack_honored = True
        state.active_window = None
        self.progress.append(
            {
                "sequence": len(self.progress) + 1,
                "event_order": batch.order,
                "logical_time": json_time(batch.logical_time),
                "action": "ack_success",
                "partition": batch.partition,
                "consumer_id": batch.consumer_id,
                "group_id": batch.group_id,
                "batch_id": batch.batch_id,
                "fetch_window": {"start": batch.start, "end": batch.end},
                "before_confirmed_offset": before,
                "after_confirmed_offset": batch.end,
                "position_changed": batch.end != before,
                "evidence": {
                    "confirmed_offsets": prefix_offsets,
                    "delivered_offsets": [
                        offset for offset in prefix_offsets if offset in state.delivered_offsets
                    ],
                    "safety_guard": "no message offset was confirmed before delivery",
                },
            }
        )

    def _ack_lost(
        self, batch: Batch, state: ConsumerState, messages: Sequence[Message]
    ) -> None:
        batch.ack_honored = False
        batch.advanced_to = state.confirmed_offset
        state.active_window = Window(
            start=batch.start,
            end=batch.end,
            consumer_id=batch.consumer_id,
            group_id=batch.group_id,
            partition=batch.partition,
            logical_time=batch.logical_time,
            batch_id=batch.batch_id,
        )
        self.progress.append(
            {
                "sequence": len(self.progress) + 1,
                "event_order": batch.order,
                "logical_time": json_time(batch.logical_time),
                "action": "ack_lost",
                "partition": batch.partition,
                "consumer_id": batch.consumer_id,
                "group_id": batch.group_id,
                "batch_id": batch.batch_id,
                "fetch_window": {"start": batch.start, "end": batch.end},
                "before_confirmed_offset": state.confirmed_offset,
                "after_confirmed_offset": state.confirmed_offset,
                "position_changed": False,
                "evidence": {
                    "unconfirmed_offsets": [message.offset for message in messages],
                    "unconfirmed_message_ids": [message.message_id for message in messages],
                    "window_retained_for_retry": True,
                },
            }
        )

    def _process_rebalance(self, order: int, event: Event) -> None:
        state = self._state(event)
        before = state.confirmed_offset
        window_before = state.active_window.as_dict() if state.active_window else None

        member_offsets: Dict[str, int] = {}
        for member in sorted(self.group_members.get(event.group_id, set())):
            member_state = self.states.get((event.group_id, member, event.partition))
            if member_state is not None:
                member_offsets[member] = member_state.confirmed_offset
        member_offsets[event.consumer_id] = before
        minimum = min(member_offsets.values()) if member_offsets else before

        state.confirmed_offset = minimum
        state.active_window = None
        discarded_delivery_coverage = sorted(
            offset for offset in state.delivered_offsets if offset > minimum
        )
        state.delivered_offsets = {
            offset for offset in state.delivered_offsets if offset <= minimum
        }
        rebalance = Rebalance(
            order=order,
            logical_time=event.logical_time,
            logical_time_key=event.logical_time_key,
            consumer_id=event.consumer_id,
            group_id=event.group_id,
            partition=event.partition,
            before_confirmed_offset=before,
            after_confirmed_offset=minimum,
            minimum_confirmed_offset=minimum,
            member_offsets=member_offsets,
            invalidated_window=window_before,
            discarded_delivery_coverage=discarded_delivery_coverage,
            fetch_window=(
                {"start": event.fetch_start, "end": event.fetch_end}
                if event.fetch_start is not None and event.fetch_end is not None
                else None
            ),
        )
        for message_id, arrivals in self.arrivals_by_id.items():
            if any(
                arrival.group_id == event.group_id
                and arrival.consumer_id == event.consumer_id
                and arrival.partition == event.partition
                and arrival.offset > minimum
                and arrival.batch_order < order
                for arrival in arrivals
            ):
                rebalance.unconfirmed_message_ids.add(message_id)
        self.rebalances.append(rebalance)

        self.progress.append(
            {
                "sequence": len(self.progress) + 1,
                "event_order": order,
                "logical_time": json_time(event.logical_time),
                "action": "rebalance_rollback",
                "partition": event.partition,
                "consumer_id": event.consumer_id,
                "group_id": event.group_id,
                "batch_id": None,
                "fetch_window": rebalance.fetch_window,
                "before_confirmed_offset": before,
                "after_confirmed_offset": minimum,
                "position_changed": minimum != before,
                "evidence": {
                    "minimum_member_confirmed_offset": minimum,
                    "member_offsets": dict(sorted(member_offsets.items())),
                    "invalidated_window": window_before,
                    "discarded_delivery_coverage": discarded_delivery_coverage,
                    "rollback_distance": max(0, before - minimum),
                    "unconfirmed_message_ids": sorted(rebalance.unconfirmed_message_ids),
                },
            }
        )

    def _confirmed_between(
        self,
        consumer_id: str,
        partition: str,
        offset: int,
        after_order: int,
        before_order: int,
    ) -> bool:
        for batch in self.batches:
            if not batch.ack_honored or batch.result != "ack_success":
                continue
            if batch.consumer_id != consumer_id or batch.partition != partition:
                continue
            if not (after_order < batch.order < before_order):
                continue
            if batch.before_confirmed_offset < offset <= batch.advanced_to:
                return True
        return False

    def _finalize_attributions(self) -> None:
        for message_id, arrivals in self.arrivals_by_id.items():
            for arrival in arrivals:
                if arrival.accepted:
                    continue
                prior_arrivals = [
                    prior
                    for prior in arrivals
                    if prior.batch_order < arrival.batch_order
                ]
                candidates: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
                seen_lost_batches: Set[str] = set()
                seen_rebalances: Set[int] = set()

                for prior in prior_arrivals:
                    batch = self.batches_by_id[prior.batch_id]
                    if (
                        batch.result == "ack_lost"
                        and batch.batch_id not in seen_lost_batches
                        and not self._confirmed_between(
                            prior.consumer_id,
                            prior.partition,
                            prior.offset,
                            batch.order,
                            arrival.batch_order,
                        )
                    ):
                        seen_lost_batches.add(batch.batch_id)
                        details = {
                            "type": "ack_lost",
                            "label": LABELS["ack_lost"],
                            "trigger_order": batch.order,
                            "trigger_logical_time": json_time(batch.logical_time),
                            "batch_id": batch.batch_id,
                            "batch_offsets": list(batch.message_offsets),
                            "consumer_id": batch.consumer_id,
                            "group_id": batch.group_id,
                            "partition": batch.partition,
                        }
                        candidates.append(
                            ((batch.logical_time_key, batch.order), details)
                        )

                    for rebalance in self.rebalances:
                        if rebalance.order in seen_rebalances:
                            continue
                        if not (
                            prior.batch_order < rebalance.order < arrival.batch_order
                        ):
                            continue
                        if (
                            rebalance.group_id != prior.group_id
                            or rebalance.consumer_id != prior.consumer_id
                            or rebalance.partition != prior.partition
                        ):
                            continue
                        if message_id not in rebalance.unconfirmed_message_ids:
                            continue
                        if self._confirmed_between(
                            prior.consumer_id,
                            prior.partition,
                            prior.offset,
                            rebalance.order,
                            arrival.batch_order,
                        ):
                            continue
                        seen_rebalances.add(rebalance.order)
                        details = {
                            "type": "rebalance",
                            "label": LABELS["rebalance"],
                            "trigger_order": rebalance.order,
                            "trigger_logical_time": json_time(rebalance.logical_time),
                            "consumer_id": rebalance.consumer_id,
                            "group_id": rebalance.group_id,
                            "partition": rebalance.partition,
                            "before_confirmed_offset": rebalance.before_confirmed_offset,
                            "after_confirmed_offset": rebalance.after_confirmed_offset,
                            "minimum_member_confirmed_offset": rebalance.minimum_confirmed_offset,
                            "invalidated_window": rebalance.invalidated_window,
                        }
                        candidates.append(
                            (
                                (rebalance.logical_time_key, rebalance.order),
                                details,
                            )
                        )

                if candidates:
                    candidates.sort(key=lambda item: item[0])
                    chosen = candidates[-1][1]
                    chosen["considered_candidates"] = [
                        details for _, details in candidates if details is not chosen
                    ]
                    arrival.attribution = chosen
                else:
                    arrival.attribution = {
                        "type": "manual_review",
                        "label": LABELS["manual_review"],
                        "reason": "no_prior_ack_lost_or_rebalance_cause",
                        "trajectory": self._trajectory(message_id, arrival.batch_order),
                    }

    def _trajectory(self, message_id: str, cutoff_order: int) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        seen_batches: Set[str] = set()
        for arrival in self.arrivals_by_id.get(message_id, []):
            if arrival.batch_order > cutoff_order:
                continue
            entries.append(
                {
                    "order": arrival.batch_order,
                    "kind": "effective_delivery" if arrival.accepted else "duplicate_delivery",
                    "logical_time": json_time(arrival.logical_time),
                    "partition": arrival.partition,
                    "offset": arrival.offset,
                    "batch_id": arrival.batch_id,
                    "consumer_id": arrival.consumer_id,
                    "group_id": arrival.group_id,
                }
            )
            batch = self.batches_by_id[arrival.batch_id]
            if batch.batch_id not in seen_batches:
                seen_batches.add(batch.batch_id)
                entries.append(
                    {
                        "order": batch.order,
                        "kind": batch.result,
                        "logical_time": json_time(batch.logical_time),
                        "batch_id": batch.batch_id,
                        "consumer_id": batch.consumer_id,
                        "group_id": batch.group_id,
                        "partition": batch.partition,
                        "offsets": list(batch.message_offsets),
                        "acknowledged": batch.ack_honored,
                        "blocked_reason": batch.blocked_reason,
                    }
                )

        for rebalance in self.rebalances:
            if rebalance.order > cutoff_order:
                continue
            if not any(
                arrival.group_id == rebalance.group_id
                and arrival.consumer_id == rebalance.consumer_id
                and arrival.partition == rebalance.partition
                and arrival.batch_order < rebalance.order
                for arrival in self.arrivals_by_id.get(message_id, [])
            ):
                continue
            entries.append(
                {
                    "order": rebalance.order,
                    "kind": "rebalance",
                    "logical_time": json_time(rebalance.logical_time),
                    "consumer_id": rebalance.consumer_id,
                    "group_id": rebalance.group_id,
                    "partition": rebalance.partition,
                    "before_confirmed_offset": rebalance.before_confirmed_offset,
                    "after_confirmed_offset": rebalance.after_confirmed_offset,
                    "minimum_member_confirmed_offset": rebalance.minimum_confirmed_offset,
                }
            )
        entries.sort(
            key=lambda entry: (
                entry["order"],
                entry["kind"],
            )
        )
        return entries

    def _message_last_locations(self) -> Dict[str, List[Message]]:
        locations: Dict[str, List[Message]] = {}
        for message in self.dataset.messages:
            locations.setdefault(message.message_id, []).append(message)
        for records in locations.values():
            records.sort(key=lambda item: (item.partition, item.offset))
        return locations

    def _attribution_counts(self) -> Dict[str, int]:
        counts = {"ack_lost": 0, "rebalance": 0, "manual_review": 0}
        for arrivals in self.arrivals_by_id.values():
            for arrival in arrivals:
                if arrival.accepted or not arrival.attribution:
                    continue
                counts[arrival.attribution["type"]] += 1
        return counts

    def _partition_for_id(self, message_id: str, locations: Dict[str, List[Message]]) -> str:
        accepted = [
            arrival.partition
            for arrival in self.arrivals_by_id.get(message_id, [])
            if arrival.accepted
        ]
        if accepted:
            return sorted(accepted)[0]
        records = locations.get(message_id, [])
        if records:
            return records[0].partition
        return ""

    def _duplicate_items(self, locations: Dict[str, List[Message]]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for message_id, arrivals in self.arrivals_by_id.items():
            duplicates = [arrival for arrival in arrivals if not arrival.accepted]
            if not duplicates:
                continue
            partition = self._partition_for_id(message_id, locations)
            records = locations.get(message_id, [])
            kinds = {"same_offset_redelivery": 0, "same_id_different_offset": 0}
            for arrival in duplicates:
                kinds[arrival.duplicate_kind or "same_offset_redelivery"] += 1
            first = arrivals[0]
            items.append(
                {
                    "partition": partition,
                    "message_id": message_id,
                    "monitor_type": records[0].monitor_type if records else first.monitor_type,
                    "arrival_count": len(arrivals),
                    "duplicate_count": len(duplicates),
                    "duplicate_kinds": kinds,
                    "first_accepted": {
                        "logical_time": json_time(first.logical_time),
                        "partition": first.partition,
                        "offset": first.offset,
                        "batch_id": first.batch_id,
                        "consumer_id": first.consumer_id,
                        "group_id": first.group_id,
                    },
                    "arrivals": [arrival.detail() for arrival in arrivals],
                    "duplicates": [arrival.detail() for arrival in duplicates],
                }
            )
        items.sort(key=lambda item: (item["partition"], item["message_id"]))
        return items

    def _at_least_once_report(
        self, locations: Dict[str, List[Message]], duplicate_count: int
    ) -> Dict[str, Any]:
        message_acceptance: List[Dict[str, Any]] = []
        lost_messages: List[Dict[str, Any]] = []
        for message_id in sorted(locations):
            records = locations[message_id]
            last = max(records, key=lambda item: item.offset)
            accepted = self.accepted_counts.get(message_id, 0)
            arrivals = self.arrivals_by_id.get(message_id, [])
            entry = {
                "message_id": message_id,
                "partition": last.partition,
                "monitor_type": last.monitor_type,
                "accepted_count": accepted,
                "arrival_count": len(arrivals),
                "accepted_locations": [
                    {"partition": partition, "offset": offset}
                    for partition, offset in self.accepted_offsets.get(message_id, [])
                ],
            }
            message_acceptance.append(entry)
            if accepted == 0:
                lost_messages.append(
                    {
                        "message_id": message_id,
                        "partition": last.partition,
                        "last_offset": last.offset,
                        "business_time": json_time(last.business_time),
                        "monitor_type": last.monitor_type,
                        "accepted_count": 0,
                    }
                )

        final_violations: List[Dict[str, Any]] = []
        for state in sorted(
            self.states.values(),
            key=lambda item: (item.partition, item.group_id, item.consumer_id),
        ):
            records = self.dataset.messages_by_offset.get(state.partition, {})
            for offset in sorted(records):
                if offset > state.confirmed_offset:
                    continue
                message = records[offset]
                if (
                    offset not in state.delivered_offsets
                    or self.accepted_counts.get(message.message_id, 0) == 0
                ):
                    final_violations.append(
                        {
                            "partition": state.partition,
                            "group_id": state.group_id,
                            "consumer_id": state.consumer_id,
                            "offset": offset,
                            "message_id": message.message_id,
                            "reason": "confirmed_without_successful_delivery",
                        }
                    )

        passed = not final_violations
        status = "pass" if passed and not lost_messages else "fail"
        return {
            "semantics": "at_least_once",
            "status": status,
            "expected_message_id_count": len(locations),
            "accepted_message_id_count": sum(
                1 for count in self.accepted_counts.values() if count > 0
            ),
            "duplicate_arrival_count": duplicate_count,
            "lost_message_count": len(lost_messages),
            "lost_messages": lost_messages,
            "assertion": {
                "name": "no_message_confirmed_without_at_least_one_successful_delivery",
                "passed": passed,
                "checked_confirmed_offsets": sum(
                    sum(
                        1
                        for offset in self.dataset.messages_by_offset.get(
                            state.partition, {}
                        )
                        if offset <= state.confirmed_offset
                    )
                    for state in self.states.values()
                ),
                "violations": final_violations,
                "blocked_ack_attempts": self.blocked_ack_attempts,
            },
            "message_acceptance": message_acceptance,
        }

    def _build_result(self) -> Dict[str, Any]:
        locations = self._message_last_locations()
        duplicate_items = self._duplicate_items(locations)
        duplicate_count = sum(item["duplicate_count"] for item in duplicate_items)
        attribution_counts = self._attribution_counts()
        at_least_once = self._at_least_once_report(locations, duplicate_count)

        final_offsets: Dict[str, Any] = {}
        for partition in sorted(self.dataset.partitions):
            states = sorted(
                [
                    state
                    for state in self.states.values()
                    if state.partition == partition
                ],
                key=lambda item: (item.group_id, item.consumer_id),
            )
            final_offsets[partition] = {
                "final_confirmed_offset": (
                    max(state.confirmed_offset for state in states) if states else None
                ),
                "by_consumer": [
                    {
                        "group_id": state.group_id,
                        "consumer_id": state.consumer_id,
                        "confirmed_offset": state.confirmed_offset,
                        "active_window": (
                            state.active_window.as_dict()
                            if state.active_window is not None
                            else None
                        ),
                        "delivered_offsets": sorted(state.delivered_offsets),
                    }
                    for state in states
                ],
            }

        progress_sequence = [
            {
                "sequence": entry["sequence"],
                "logical_time": entry["logical_time"],
                "action": entry["action"],
                "partition": entry["partition"],
                "consumer_id": entry["consumer_id"],
                "group_id": entry["group_id"],
                "batch_id": entry["batch_id"],
                "before_confirmed_offset": entry["before_confirmed_offset"],
                "after_confirmed_offset": entry["after_confirmed_offset"],
                "position_changed": entry["position_changed"],
            }
            for entry in self.progress
        ]

        all_errors = list(self.dataset.errors) + list(self.runtime_errors)
        skipped_events = [
            error
            for error in all_errors
            if error.get("code", "").startswith("E_EVENT")
            or error.get("code") in {"E_OFFSET_RANGE", "E_PARTITION_MISMATCH", "E_FETCH_BEHIND_COMMITTED"}
        ]
        summary = {
            "partition_count": len(self.dataset.partitions),
            "stream_message_record_count": len(self.dataset.messages),
            "effective_message_id_count": sum(
                1 for count in self.accepted_counts.values() if count > 0
            ),
            "duplicate_arrival_count": duplicate_count,
            "lost_message_id_count": at_least_once["lost_message_count"],
            "attribution_counts": attribution_counts,
            "input_error_count": len(all_errors),
            "skipped_event_count": len(skipped_events),
            "blocked_ack_count": len(self.blocked_ack_attempts),
            "at_least_once_status": at_least_once["status"],
        }

        return {
            "schema_version": 1,
            "semantics": "at_least_once",
            "summary": summary,
            "partition_final_offsets": final_offsets,
            "offset_progress_sequence": progress_sequence,
            "offset_progress_details": self.progress,
            "rebalances": [rebalance.summary() for rebalance in self.rebalances],
            "batches": [batch.summary() for batch in self.batches],
            "duplicate_messages": duplicate_items,
            "at_least_once": at_least_once,
            "input_errors": all_errors,
        }


def run_kernel(dataset: Dataset) -> Dict[str, Any]:
    return DeliveryKernel(dataset).run()
