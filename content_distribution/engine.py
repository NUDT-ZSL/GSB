from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import (
    STATE_LABELS,
    Chapter,
    Channel,
    Dataset,
    pair_key,
)
from .util import digest, stable_unique


@dataclass
class PairState:
    pair_key: str
    publication_id: str
    chapter_no: int
    channel_id: str
    initial_target: bool
    target: bool
    origin: str
    state: str = "pending"
    request_id: str | None = None
    base_request_id: str | None = None
    attempt_count: int = 0
    retry_count: int = 0
    accepted_receipt_ids: list[str] = field(default_factory=list)
    published_receipt_ids: list[str] = field(default_factory=list)
    last_event_id: str | None = None
    last_event_at: int | None = None
    reject_reason: str = ""
    timeout_reason: str = ""
    withdrawn_at: int | None = None
    withdrawn_reason: str = ""
    capability_allowed: bool = True
    blocked_reasons: list[str] = field(default_factory=list)
    ignored_events: list[dict[str, Any]] = field(default_factory=list)
    transition_count: int = 0

    def signature(self) -> dict[str, Any]:
        return {
            "pair_key": self.pair_key,
            "publication_id": self.publication_id,
            "chapter_no": self.chapter_no,
            "channel_id": self.channel_id,
            "state": self.state,
            "target": self.target,
            "origin": self.origin,
            "request_id": self.request_id,
            "base_request_id": self.base_request_id,
            "attempt_count": self.attempt_count,
            "retry_count": self.retry_count,
            "accepted_receipt_ids": list(self.accepted_receipt_ids),
            "published_receipt_ids": list(self.published_receipt_ids),
            "reject_reason": self.reject_reason,
            "timeout_reason": self.timeout_reason,
            "withdrawn_at": self.withdrawn_at,
            "withdrawn_reason": self.withdrawn_reason,
            "capability_allowed": self.capability_allowed,
            "blocked_reasons": list(self.blocked_reasons),
            "last_event_id": self.last_event_id,
            "last_event_at": self.last_event_at,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.signature(),
            "state_label": STATE_LABELS.get(self.state, self.state),
            "initial_target": self.initial_target,
            "ignored_event_count": len(self.ignored_events),
            "transition_count": self.transition_count,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "PairState":
        fields = {
            "pair_key",
            "publication_id",
            "chapter_no",
            "channel_id",
            "initial_target",
            "target",
            "origin",
            "state",
            "request_id",
            "base_request_id",
            "attempt_count",
            "retry_count",
            "accepted_receipt_ids",
            "published_receipt_ids",
            "last_event_id",
            "last_event_at",
            "reject_reason",
            "timeout_reason",
            "withdrawn_at",
            "withdrawn_reason",
            "capability_allowed",
            "blocked_reasons",
            "ignored_events",
            "transition_count",
        }
        return cls(**{key: value[key] for key in fields if key in value})


def capability_for(
    dataset: Dataset,
    chapter: Chapter,
    channel: Channel,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    blocked: list[str] = []

    format_ok = chapter.content_format in channel.formats
    checks.append(
        {
            "constraint": "format",
            "required": chapter.content_format,
            "capability": list(channel.formats),
            "passed": format_ok,
        }
    )
    if not format_ok:
        blocked.append("FORMAT_UNSUPPORTED")

    missing_regions = [region for region in chapter.regions if region not in channel.regions]
    region_ok = not missing_regions
    checks.append(
        {
            "constraint": "regions",
            "required": list(chapter.regions),
            "capability": list(channel.regions),
            "missing": missing_regions,
            "passed": region_ok,
        }
    )
    if not region_ok:
        blocked.append("REGION_UNSUPPORTED")

    currency_ok = chapter.currency in channel.currencies
    checks.append(
        {
            "constraint": "currency",
            "required": chapter.currency,
            "capability": list(channel.currencies),
            "passed": currency_ok,
        }
    )
    if not currency_ok:
        blocked.append("CURRENCY_UNSUPPORTED")

    price_ok = channel.min_price_minor <= chapter.price_minor <= channel.max_price_minor
    checks.append(
        {
            "constraint": "price_range_minor",
            "required": chapter.price_minor,
            "capability": [channel.min_price_minor, channel.max_price_minor],
            "passed": price_ok,
        }
    )
    if not price_ok:
        blocked.append("PRICE_OUT_OF_RANGE")

    publish_ok = channel.min_publish_at <= chapter.publish_at <= channel.max_publish_at
    checks.append(
        {
            "constraint": "publish_window",
            "required": chapter.publish_at,
            "capability": [channel.min_publish_at, channel.max_publish_at],
            "passed": publish_ok,
        }
    )
    if not publish_ok:
        blocked.append("PUBLISH_TIME_OUT_OF_WINDOW")

    return {
        "pair_key": pair_key(chapter.publication_id, chapter.chapter_no, channel.channel_id),
        "publication_id": chapter.publication_id,
        "chapter_no": chapter.chapter_no,
        "channel_id": channel.channel_id,
        "content_format": chapter.content_format,
        "currency": chapter.currency,
        "price_minor": chapter.price_minor,
        "regions": list(chapter.regions),
        "allowed": not blocked,
        "blocked_reasons": blocked,
        "checks": checks,
    }


def all_capabilities(dataset: Dataset) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for chapter in dataset.chapters():
        for channel_id in chapter.target_channels:
            channel = dataset.channels.get(channel_id)
            if channel is not None:
                rows.append(capability_for(dataset, chapter, channel))
    return sorted(
        rows,
        key=lambda row: (
            row["publication_id"],
            row["chapter_no"],
            row["channel_id"],
        ),
    )


class Coordinator:
    """Incremental coordination engine.

    Input events are processed in logical-time order.  Edit adjustments only
    recalculate the dependency closure named in the adjustment record; all
    other pairs are left untouched.
    """

    def __init__(self, dataset: Dataset, *, mode: str = "incremental") -> None:
        self.dataset = dataset
        self.mode = mode
        self.pairs: dict[str, PairState] = {}
        self.heap: list[tuple[int, int, int, str, dict[str, Any]]] = []
        self.next_order = 0
        self.processed_event_count = 0
        self.transition_sequence = 0
        self.action_sequence = 0
        self.adjustment_sequence = 0
        self.transitions: list[dict[str, Any]] = []
        self.compensation_actions: list[dict[str, Any]] = []
        self.adjustment_records: list[dict[str, Any]] = []
        self.orphan_responses: list[dict[str, Any]] = []
        self.non_target_events: list[dict[str, Any]] = []
        self.seen_receipts: dict[str, dict[str, Any]] = {}
        self.unique_receipts: list[dict[str, Any]] = []
        self.duplicate_receipts: list[dict[str, Any]] = []
        self._initialize()

    # ------------------------------------------------------------------
    # Initialisation and deterministic event queue
    # ------------------------------------------------------------------
    def _initialize(self) -> None:
        for chapter in self.dataset.chapters():
            for channel_id in chapter.target_channels:
                key = pair_key(chapter.publication_id, chapter.chapter_no, channel_id)
                if key in self.pairs:
                    continue
                channel = self.dataset.channels.get(channel_id)
                if channel is None:
                    continue
                capability = capability_for(self.dataset, chapter, channel)
                self.pairs[key] = PairState(
                    pair_key=key,
                    publication_id=chapter.publication_id,
                    chapter_no=chapter.chapter_no,
                    channel_id=channel_id,
                    initial_target=True,
                    target=True,
                    origin="initial",
                    capability_allowed=capability["allowed"],
                    blocked_reasons=list(capability["blocked_reasons"]),
                )

        self._deduplicate_responses()
        for receipt in self.unique_receipts:
            self._push_event(
                int(receipt["at"]),
                20,
                str(receipt["event_id"]),
                {"type": "response", "response": receipt},
            )
        for task in self.dataset.tasks:
            self._push_event(
                task.at,
                10,
                task.task_id,
                {"type": "task", "task": task.to_dict()},
            )
        for adjustment in self.dataset.adjustments:
            self._push_event(
                adjustment.at,
                30,
                adjustment.adjustment_id,
                {"type": "adjustment", "adjustment": adjustment.to_dict()},
            )

    def _push_event(
        self,
        at: int,
        priority: int,
        event_id: str,
        payload: dict[str, Any],
    ) -> None:
        heapq.heappush(
            self.heap,
            (int(at), int(priority), self.next_order, event_id, payload),
        )
        self.next_order += 1

    def _deduplicate_responses(self) -> None:
        ordered = sorted(
            self.dataset.responses,
            key=lambda item: (item.at, item.event_id, item.pair_key, item.kind),
        )
        for response in ordered:
            row = response.to_dict()
            key = response.idempotency_key
            if key in self.seen_receipts:
                self.duplicate_receipts.append(
                    {
                        **row,
                        "duplicate_of_event_id": self.seen_receipts[key]["event_id"],
                        "dedupe_key": key,
                        "disposition": "dropped",
                    }
                )
                continue
            self.seen_receipts[key] = row
            self.unique_receipts.append(row)

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def run(self) -> "Coordinator":
        while self.heap:
            self.step()
        return self

    def run_until_processed(self, count: int) -> "Coordinator":
        while self.heap and self.processed_event_count < count:
            self.step()
        return self

    def step(self) -> bool:
        if not self.heap:
            return False
        at, priority, order, event_id, payload = heapq.heappop(self.heap)
        event_type = payload["type"]
        if event_type == "task":
            self._handle_task(payload["task"])
        elif event_type == "response":
            self._handle_response(payload["response"])
        elif event_type == "adjustment":
            self._handle_adjustment(payload["adjustment"])
        elif event_type == "compensation":
            self._handle_compensation(payload)
        else:
            self.dataset.errors.append(
                {
                    "code": "UNKNOWN_EVENT_TYPE",
                    "message": f"unknown event type {event_type!r}",
                    "event_id": event_id,
                }
            )
        self.processed_event_count += 1
        return True

    # ------------------------------------------------------------------
    # Pair helpers
    # ------------------------------------------------------------------
    def _chapter(self, publication_id: str, chapter_no: int) -> Chapter | None:
        return self.dataset.chapter(publication_id, chapter_no)

    def _new_pair(
        self,
        chapter: Chapter,
        channel_id: str,
        *,
        origin: str,
        initial_target: bool = False,
    ) -> PairState:
        key = pair_key(chapter.publication_id, chapter.chapter_no, channel_id)
        channel = self.dataset.channels[channel_id]
        capability = capability_for(self.dataset, chapter, channel)
        pair = PairState(
            pair_key=key,
            publication_id=chapter.publication_id,
            chapter_no=chapter.chapter_no,
            channel_id=channel_id,
            initial_target=initial_target,
            target=True,
            origin=origin,
            capability_allowed=capability["allowed"],
            blocked_reasons=list(capability["blocked_reasons"]),
        )
        self.pairs[key] = pair
        return pair

    def _transition(
        self,
        pair: PairState,
        *,
        at: int,
        event_id: str,
        event_kind: str,
        to_state: str,
        reason: str,
        applied: bool = True,
        ignored_reason: str = "",
        request_id: str | None = None,
        receipt_id: str | None = None,
    ) -> None:
        from_state = pair.state
        self.transition_sequence += 1
        if applied and from_state != to_state:
            pair.state = to_state
        pair.transition_count += 1
        pair.last_event_id = event_id
        pair.last_event_at = at
        record = {
            "sequence": self.transition_sequence,
            "at": at,
            "pair_key": pair.pair_key,
            "publication_id": pair.publication_id,
            "chapter_no": pair.chapter_no,
            "channel_id": pair.channel_id,
            "event_id": event_id,
            "event_kind": event_kind,
            "request_id": request_id if request_id is not None else pair.request_id,
            "receipt_id": receipt_id,
            "from_state": from_state,
            "from_state_label": STATE_LABELS.get(from_state, from_state),
            "to_state": pair.state if applied else from_state,
            "to_state_label": STATE_LABELS.get(pair.state if applied else from_state, pair.state),
            "applied": applied,
            "reason": reason,
            "ignored_reason": ignored_reason,
        }
        self.transitions.append(record)
        if not applied:
            pair.ignored_events.append(
                {
                    "event_id": event_id,
                    "event_kind": event_kind,
                    "at": at,
                    "reason": ignored_reason,
                }
            )

    def _ignore(
        self,
        pair: PairState,
        *,
        at: int,
        event_id: str,
        event_kind: str,
        reason: str,
        request_id: str | None = None,
        receipt_id: str | None = None,
    ) -> None:
        self._transition(
            pair,
            at=at,
            event_id=event_id,
            event_kind=event_kind,
            to_state=pair.state,
            reason=reason,
            applied=False,
            ignored_reason=reason,
            request_id=request_id,
            receipt_id=receipt_id,
        )

    # ------------------------------------------------------------------
    # Task and channel receipt handlers
    # ------------------------------------------------------------------
    def _handle_task(self, task: dict[str, Any]) -> None:
        key = task["pair_key"]
        pair = self.pairs.get(key)
        if pair is None:
            chapter = self._chapter(task["publication_id"], task["chapter_no"])
            if chapter is None or task["channel_id"] not in self.dataset.channels:
                self.non_target_events.append(
                    {
                        "event_id": task["task_id"],
                        "event_type": "task",
                        "reason": "UNKNOWN_PAIR",
                        "task": task,
                    }
                )
                return
            pair = self._new_pair(chapter, task["channel_id"], origin="task")
        if not pair.target or pair.state == "withdrawn":
            self._ignore(
                pair,
                at=task["at"],
                event_id=task["task_id"],
                event_kind="task",
                reason="PAIR_NOT_TARGETED",
                request_id=task["request_id"],
            )
            return
        if not pair.capability_allowed:
            self._ignore(
                pair,
                at=task["at"],
                event_id=task["task_id"],
                event_kind="task",
                reason="CAPABILITY_BLOCKED",
                request_id=task["request_id"],
            )
            return
        if pair.state != "pending":
            self._ignore(
                pair,
                at=task["at"],
                event_id=task["task_id"],
                event_kind="task",
                reason=f"TASK_NOT_PENDING:{pair.state}",
                request_id=task["request_id"],
            )
            return
        pair.request_id = task["request_id"]
        if pair.base_request_id is None:
            pair.base_request_id = task["request_id"]
        pair.attempt_count += 1
        self._transition(
            pair,
            at=task["at"],
            event_id=task["task_id"],
            event_kind="task",
            to_state="requested",
            reason="DISPATCH_REQUESTED",
            request_id=task["request_id"],
        )

    def _handle_response(self, response: dict[str, Any]) -> None:
        key = response["pair_key"]
        pair = self.pairs.get(key)
        if pair is None:
            self.orphan_responses.append(
                {
                    **response,
                    "disposition": "orphan",
                    "reason": "NO_COORDINATION_PAIR",
                }
            )
            return
        if not pair.target or pair.state == "withdrawn":
            self._ignore(
                pair,
                at=response["at"],
                event_id=response["event_id"],
                event_kind=response["kind"],
                reason="PAIR_WITHDRAWN_OR_NOT_TARGETED",
                request_id=response["request_id"],
                receipt_id=response["receipt_id"],
            )
            return
        if pair.request_id != response["request_id"]:
            self._ignore(
                pair,
                at=response["at"],
                event_id=response["event_id"],
                event_kind=response["kind"],
                reason="REQUEST_ID_MISMATCH",
                request_id=response["request_id"],
                receipt_id=response["receipt_id"],
            )
            return

        kind = response["kind"]
        if kind == "accepted":
            if pair.state == "requested":
                pair.accepted_receipt_ids.append(response["receipt_id"])
                self._transition(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    to_state="accepted",
                    reason=response.get("reason") or "CHANNEL_ACCEPTED",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            elif pair.state == "accepted":
                pair.accepted_receipt_ids.append(response["receipt_id"])
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason="ALREADY_ACCEPTED",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            else:
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason=f"ACCEPT_NOT_ALLOWED_FROM_{pair.state.upper()}",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            return

        if kind == "published":
            if pair.state == "accepted":
                pair.published_receipt_ids.append(response["receipt_id"])
                self._transition(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    to_state="published",
                    reason=response.get("reason") or "CHANNEL_PUBLISHED",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            elif pair.state == "published":
                pair.published_receipt_ids.append(response["receipt_id"])
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason="ALREADY_PUBLISHED",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            else:
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason=f"PUBLISH_NOT_ALLOWED_FROM_{pair.state.upper()}",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            return

        if kind in {"rejected", "timed_out"}:
            if pair.state in {"requested", "accepted"}:
                if kind == "rejected":
                    pair.reject_reason = response.get("reason") or "UNSPECIFIED_REJECTION"
                else:
                    pair.timeout_reason = response.get("reason") or "RESPONSE_TIMEOUT"
                self._transition(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    to_state=kind,
                    reason=response.get("reason") or kind.upper(),
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
                channel = self.dataset.channels.get(pair.channel_id)
                delay = channel.retry_delay_ticks if channel else 1
                self._push_event(
                    int(response["at"]) + max(0, delay),
                    15,
                    f"COMP-SCHED-{response['event_id']}",
                    {
                        "type": "compensation",
                        "pair_key": pair.pair_key,
                        "trigger_event_id": response["event_id"],
                        "trigger_kind": kind,
                        "trigger_reason": response.get("reason", ""),
                        "trigger_at": response["at"],
                    },
                )
            elif pair.state == "published":
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason="PUBLISHED_STATE_IMMUTABLE",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )
            else:
                self._ignore(
                    pair,
                    at=response["at"],
                    event_id=response["event_id"],
                    event_kind=kind,
                    reason=f"{kind.upper()}_NOT_ALLOWED_FROM_{pair.state.upper()}",
                    request_id=response["request_id"],
                    receipt_id=response["receipt_id"],
                )

    # ------------------------------------------------------------------
    # Retry and alternate-channel compensation
    # ------------------------------------------------------------------
    def _handle_compensation(self, payload: dict[str, Any]) -> None:
        pair = self.pairs.get(payload["pair_key"])
        at = self._compensation_time(payload)
        if pair is None:
            return
        channel = self.dataset.channels.get(pair.channel_id)
        if channel is None:
            return
        if pair.state not in {"rejected", "timed_out"} or not pair.target:
            self._record_compensation_action(
                pair=pair,
                at=at,
                trigger=payload,
                strategy="skipped",
                allowed=False,
                reason=f"STATE_{pair.state.upper()}_NOT_COMPENSABLE",
            )
            return

        if pair.retry_count < channel.max_retries:
            pair.retry_count += 1
            retry_request_id = (
                f"{pair.base_request_id or pair.request_id}-R{pair.retry_count}"
            )
            pair.request_id = retry_request_id
            pair.attempt_count += 1
            self._transition(
                pair,
                at=at,
                event_id=f"COMP-{payload['trigger_event_id']}",
                event_kind="compensation_retry",
                to_state="requested",
                reason="RETRY_WITHIN_LIMIT",
                request_id=retry_request_id,
            )
            self._record_compensation_action(
                pair=pair,
                at=at,
                trigger=payload,
                strategy="retry",
                allowed=True,
                reason="RETRY_LIMIT_NOT_REACHED",
                target_channel=pair.channel_id,
                request_id=retry_request_id,
            )
            return

        alternate = self._select_alternate(pair, channel)
        if alternate is None:
            self._record_compensation_action(
                pair=pair,
                at=at,
                trigger=payload,
                strategy="exhausted",
                allowed=False,
                reason="RETRY_LIMIT_REACHED_AND_NO_ALTERNATE",
            )
            return

        chapter = self._chapter(pair.publication_id, pair.chapter_no)
        if chapter is None:
            self._record_compensation_action(
                pair=pair,
                at=at,
                trigger=payload,
                strategy="exhausted",
                allowed=False,
                reason="CHAPTER_NOT_FOUND",
            )
            return
        alt_pair = self.pairs.get(
            pair_key(pair.publication_id, pair.chapter_no, alternate.channel_id)
        )
        if alt_pair is None:
            alt_pair = self._new_pair(chapter, alternate.channel_id, origin="compensation")
            self._transition(
                alt_pair,
                at=at,
                event_id=f"COMP-ALT-TARGET-{payload['trigger_event_id']}",
                event_kind="compensation_target",
                to_state="pending",
                reason="ALTERNATE_CHANNEL_SELECTED",
            )
        alt_request_id = f"{pair.base_request_id or pair.request_id}-ALT-{alternate.channel_id}"
        alt_pair.request_id = alt_request_id
        alt_pair.base_request_id = alt_request_id
        alt_pair.attempt_count += 1
        self._transition(
            alt_pair,
            at=at,
            event_id=f"COMP-{payload['trigger_event_id']}",
            event_kind="compensation_alternate",
            to_state="requested",
            reason="RETRY_LIMIT_REACHED_SELECT_ALTERNATE",
            request_id=alt_request_id,
        )
        self._record_compensation_action(
            pair=pair,
            at=at,
            trigger=payload,
            strategy="alternate",
            allowed=True,
            reason="RETRY_LIMIT_REACHED_ALTERNATE_SELECTED",
            target_channel=alternate.channel_id,
            request_id=alt_request_id,
            alternate_pair_key=alt_pair.pair_key,
        )

    def _compensation_time(self, payload: dict[str, Any]) -> int:
        pair = self.pairs.get(payload["pair_key"])
        channel = self.dataset.channels.get(pair.channel_id) if pair else None
        delay = channel.retry_delay_ticks if channel else 1
        return int(payload["trigger_at"]) + max(0, delay)

    def _select_alternate(
        self,
        source_pair: PairState,
        source_channel: Channel,
    ) -> Channel | None:
        chapter = self._chapter(source_pair.publication_id, source_pair.chapter_no)
        if chapter is None:
            return None
        for channel_id in source_channel.alternate_channels:
            if channel_id == source_pair.channel_id:
                continue
            candidate = self.dataset.channels.get(channel_id)
            if candidate is None:
                continue
            if not capability_for(self.dataset, chapter, candidate)["allowed"]:
                continue
            candidate_key = pair_key(chapter.publication_id, chapter.chapter_no, channel_id)
            existing = self.pairs.get(candidate_key)
            if existing is not None and existing.target:
                continue
            return candidate
        return None

    def _record_compensation_action(
        self,
        *,
        pair: PairState,
        at: int,
        trigger: dict[str, Any],
        strategy: str,
        allowed: bool,
        reason: str,
        target_channel: str | None = None,
        request_id: str | None = None,
        alternate_pair_key: str | None = None,
    ) -> None:
        self.action_sequence += 1
        channel = self.dataset.channels.get(pair.channel_id)
        action = {
            "action_id": f"COMP-{self.action_sequence:05d}",
            "at": at,
            "source_pair_key": pair.pair_key,
            "source_channel_id": pair.channel_id,
            "trigger_event_id": trigger["trigger_event_id"],
            "trigger_kind": trigger["trigger_kind"],
            "trigger_reason": trigger.get("trigger_reason", ""),
            "strategy": strategy,
            "allowed": allowed,
            "reason": reason,
            "max_retries": channel.max_retries if channel else 0,
            "retry_count_after": pair.retry_count,
            "attempt_count_after": pair.attempt_count,
            "target_channel": target_channel or pair.channel_id,
            "request_id": request_id,
            "alternate_pair_key": alternate_pair_key,
            "state_after": pair.state,
        }
        self.compensation_actions.append(action)

    # ------------------------------------------------------------------
    # Editor adjustments and dependency-aware incremental recomputation
    # ------------------------------------------------------------------
    def _chapter_dependency_closure(
        self,
        publication_id: str,
        chapter_nos: Iterable[int],
    ) -> list[int]:
        publication = self.dataset.publications.get(publication_id)
        if publication is None:
            return []
        requested = list(chapter_nos)
        if not requested:
            requested = [chapter.chapter_no for chapter in publication.chapters]
        closure = set(requested)
        changed = True
        while changed:
            changed = False
            for chapter in publication.chapters:
                if chapter.chapter_no in closure:
                    continue
                if any(dep in closure for dep in chapter.depends_on_chapters):
                    closure.add(chapter.chapter_no)
                    changed = True
        return sorted(closure)

    def _channel_dependency_closure(self, channel_ids: Iterable[str]) -> list[str]:
        closure = set(channel_ids)
        changed = True
        while changed:
            changed = False
            for channel_id in list(closure):
                channel = self.dataset.channels.get(channel_id)
                if channel is None:
                    continue
                for alternate in channel.alternate_channels:
                    if alternate not in closure and alternate in self.dataset.channels:
                        closure.add(alternate)
                        changed = True
        return sorted(closure)

    def _handle_adjustment(self, adjustment: dict[str, Any]) -> None:
        publication_id = adjustment["publication_id"]
        publication = self.dataset.publications.get(publication_id)
        if publication is None:
            return
        chapter_nos = self._chapter_dependency_closure(
            publication_id, adjustment.get("chapter_nos", [])
        )
        if adjustment["kind"] == "set_targets":
            requested_channels = stable_unique(
                [
                    *adjustment.get("channels", []),
                    *adjustment.get("target_channels", []),
                ]
            )
        else:
            requested_channels = list(adjustment.get("channels", []))
        channel_closure = self._channel_dependency_closure(requested_channels)
        affected_keys: set[str] = set()
        for chapter_no in chapter_nos:
            for channel_id in channel_closure:
                affected_keys.add(pair_key(publication_id, chapter_no, channel_id))

        before = {
            key: self.pairs[key].signature() for key in sorted(affected_keys) if key in self.pairs
        }
        unaffected_before = digest(
            {
                key: pair.signature()
                for key, pair in sorted(self.pairs.items())
                if key not in affected_keys
            }
        )
        published_noops: list[dict[str, Any]] = []
        direct_changes: list[dict[str, Any]] = []

        for chapter_no in chapter_nos:
            chapter = self._chapter(publication_id, chapter_no)
            if chapter is None:
                continue
            kind = adjustment["kind"]
            if kind == "set_targets":
                desired = list(adjustment.get("target_channels", []))
                current = sorted(
                    pair.channel_id
                    for pair in self.pairs.values()
                    if pair.publication_id == publication_id
                    and pair.chapter_no == chapter_no
                    and pair.target
                )
                remove_channels = [item for item in current if item not in desired]
                add_channels = [item for item in desired if item not in current]
            elif kind == "add_channels":
                remove_channels = []
                add_channels = list(adjustment.get("channels", []))
            else:
                remove_channels = list(adjustment.get("channels", []))
                add_channels = []

            for channel_id in remove_channels:
                key = pair_key(publication_id, chapter_no, channel_id)
                pair = self.pairs.get(key)
                if pair is None:
                    continue
                if pair.state == "published":
                    published_noops.append(
                        {
                            "pair_key": key,
                            "reason": "PUBLISHED_CHANNEL_IS_IMMUTABLE",
                            "adjustment_id": adjustment["adjustment_id"],
                        }
                    )
                    continue
                if not pair.target:
                    continue
                pair.target = False
                pair.withdrawn_at = adjustment["at"]
                pair.withdrawn_reason = adjustment.get("reason") or kind.upper()
                self._transition(
                    pair,
                    at=adjustment["at"],
                    event_id=adjustment["adjustment_id"],
                    event_kind=kind,
                    to_state="withdrawn",
                    reason=pair.withdrawn_reason,
                )
                direct_changes.append(
                    {
                        "pair_key": key,
                        "action": "remove",
                        "channel_id": channel_id,
                    }
                )

            for channel_id in add_channels:
                if channel_id not in self.dataset.channels:
                    continue
                key = pair_key(publication_id, chapter_no, channel_id)
                pair = self.pairs.get(key)
                if pair is None:
                    pair = self._new_pair(chapter, channel_id, origin="adjustment")
                    self._transition(
                        pair,
                        at=adjustment["at"],
                        event_id=adjustment["adjustment_id"],
                        event_kind=kind,
                        to_state="pending",
                        reason="CHANNEL_SCOPE_ADDED",
                    )
                elif not pair.target and pair.state != "published":
                    pair.target = True
                    pair.origin = "adjustment"
                    self._transition(
                        pair,
                        at=adjustment["at"],
                        event_id=adjustment["adjustment_id"],
                        event_kind=kind,
                        to_state="pending",
                        reason="CHANNEL_SCOPE_REACTIVATED",
                    )
                else:
                    continue
                direct_changes.append(
                    {
                        "pair_key": key,
                        "action": "add",
                        "channel_id": channel_id,
                    }
                )

        after = {
            key: self.pairs[key].signature() for key in sorted(affected_keys) if key in self.pairs
        }
        unaffected_after = digest(
            {
                key: pair.signature()
                for key, pair in sorted(self.pairs.items())
                if key not in affected_keys
            }
        )
        differences = []
        for key in sorted(set(before) | set(after)):
            if before.get(key) != after.get(key):
                differences.append(
                    {
                        "pair_key": key,
                        "before": before.get(key),
                        "after": after.get(key),
                    }
                )
        self.adjustment_sequence += 1
        self.adjustment_records.append(
            {
                "sequence": self.adjustment_sequence,
                "adjustment_id": adjustment["adjustment_id"],
                "at": adjustment["at"],
                "kind": adjustment["kind"],
                "publication_id": publication_id,
                "requested_chapter_nos": adjustment.get("chapter_nos", []),
                "dependency_chapter_nos": chapter_nos,
                "requested_channels": requested_channels,
                "channel_dependency_closure": channel_closure,
                "affected_pairs": sorted(affected_keys),
                "affected_pair_count": len(affected_keys),
                "recomputed_pairs": sorted(after),
                "recomputed_pair_count": len(after),
                "direct_changes": direct_changes,
                "pair_differences": differences,
                "published_removal_noops": published_noops,
                "unaffected_before_digest": unaffected_before,
                "unaffected_after_digest": unaffected_after,
                "unaffected_unchanged": unaffected_before == unaffected_after,
                "incremental_only": self.mode == "incremental",
            }
        )

    # ------------------------------------------------------------------
    # Snapshot / reporting support
    # ------------------------------------------------------------------
    def state_map(self) -> dict[str, dict[str, Any]]:
        return {key: pair.signature() for key, pair in sorted(self.pairs.items())}

    def state_view(self) -> list[dict[str, Any]]:
        return [pair.to_dict() for _, pair in sorted(self.pairs.items())]

    def to_snapshot(self) -> dict[str, Any]:
        heap_rows = [
            {
                "at": at,
                "priority": priority,
                "order": order,
                "event_id": event_id,
                "payload": payload,
            }
            for at, priority, order, event_id, payload in self.heap
        ]
        heap_rows.sort(
            key=lambda row: (
                row["at"],
                row["priority"],
                row["order"],
                row["event_id"],
            )
        )
        body = {
            "snapshot_schema": "content-distribution-snapshot/v1",
            "dataset_digest": self.dataset.input_digest,
            "mode": self.mode,
            "logical_time": min((row["at"] for row in heap_rows), default=None),
            "processed_event_count": self.processed_event_count,
            "next_order": self.next_order,
            "transition_sequence": self.transition_sequence,
            "action_sequence": self.action_sequence,
            "adjustment_sequence": self.adjustment_sequence,
            "pairs": {key: pair.to_dict() for key, pair in sorted(self.pairs.items())},
            "transitions": self.transitions,
            "compensation_actions": self.compensation_actions,
            "adjustment_records": self.adjustment_records,
            "orphan_responses": self.orphan_responses,
            "non_target_events": self.non_target_events,
            "seen_receipts": self.seen_receipts,
            "unique_receipts": self.unique_receipts,
            "duplicate_receipts": self.duplicate_receipts,
            "heap": heap_rows,
        }
        return body

    @classmethod
    def from_snapshot(cls, dataset: Dataset, snapshot: dict[str, Any]) -> "Coordinator":
        obj = cls.__new__(cls)
        obj.dataset = dataset
        obj.mode = snapshot.get("mode", "incremental")
        obj.pairs = {
            key: PairState.from_dict(value)
            for key, value in snapshot.get("pairs", {}).items()
        }
        obj.heap = [
            (
                row["at"],
                row["priority"],
                row["order"],
                row["event_id"],
                row["payload"],
            )
            for row in snapshot.get("heap", [])
        ]
        heapq.heapify(obj.heap)
        obj.next_order = int(snapshot.get("next_order", 0))
        obj.processed_event_count = int(snapshot.get("processed_event_count", 0))
        obj.transition_sequence = int(snapshot.get("transition_sequence", 0))
        obj.action_sequence = int(snapshot.get("action_sequence", 0))
        obj.adjustment_sequence = int(snapshot.get("adjustment_sequence", 0))
        obj.transitions = list(snapshot.get("transitions", []))
        obj.compensation_actions = list(snapshot.get("compensation_actions", []))
        obj.adjustment_records = list(snapshot.get("adjustment_records", []))
        obj.orphan_responses = list(snapshot.get("orphan_responses", []))
        obj.non_target_events = list(snapshot.get("non_target_events", []))
        obj.seen_receipts = dict(snapshot.get("seen_receipts", {}))
        obj.unique_receipts = list(snapshot.get("unique_receipts", []))
        obj.duplicate_receipts = list(snapshot.get("duplicate_receipts", []))
        return obj


def compare_state_maps(
    left: dict[str, dict[str, Any]],
    right: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    differences: list[dict[str, Any]] = []
    fields = [
        "state",
        "target",
        "origin",
        "request_id",
        "base_request_id",
        "attempt_count",
        "retry_count",
        "accepted_receipt_ids",
        "published_receipt_ids",
        "reject_reason",
        "timeout_reason",
        "withdrawn_at",
        "withdrawn_reason",
        "capability_allowed",
        "blocked_reasons",
    ]
    for key in sorted(set(left) | set(right)):
        if key not in left:
            differences.append(
                {
                    "pair_key": key,
                    "difference_type": "MISSING_IN_LEFT",
                    "left": None,
                    "right": right[key],
                }
            )
            continue
        if key not in right:
            differences.append(
                {
                    "pair_key": key,
                    "difference_type": "MISSING_IN_RIGHT",
                    "left": left[key],
                    "right": None,
                }
            )
            continue
        mismatch_fields = [field for field in fields if left[key].get(field) != right[key].get(field)]
        if mismatch_fields:
            differences.append(
                {
                    "pair_key": key,
                    "difference_type": "FIELD_MISMATCH",
                    "fields": mismatch_fields,
                    "left": {field: left[key].get(field) for field in mismatch_fields},
                    "right": {field: right[key].get(field) for field in mismatch_fields},
                }
            )
    differences.sort(key=lambda row: row["pair_key"])
    return differences, differences[0] if differences else None
