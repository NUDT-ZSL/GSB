"""Streaming tool-call incremental rendering kernel.

The kernel is intentionally framework-agnostic.  Feed :class:`FragmentEvent`
and :class:`CancelEvent` objects in arrival order and read the deterministic
lifecycle ledger.

Accounting invariant
--------------------
Every admitted fragment creates one render step whose byte count is the number
of UTF-8 wire bytes in that fragment.  A slot release removes exactly the
sum of those steps for the call.  Therefore release bytes/blocks can be
recomputed from per-call accounts and the capacity curve can be rebuilt from
admission, render and release transitions.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .events import CancelCategory, CancelEvent, FragmentEvent, Stage
from .json_scan import JsonDepthScanner, IncrementalUtf8


class CallState:
    QUEUED = "queued"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    CANCEL_AFTER_COMPLETION = "cancel_after_completion"
    QUEUED_CANCELLED = "queued_cancelled"


TERMINAL_STATES = frozenset(
    {
        CallState.CANCELLED,
        CallState.CANCEL_AFTER_COMPLETION,
        CallState.QUEUED_CANCELLED,
    }
)


@dataclass(slots=True)
class RenderStep:
    fragment_seq: int
    call_fragment_index: int
    stage: str
    bytes: int
    processed_event_seq: int


@dataclass(slots=True)
class AdmissionRecord:
    admission_seq: int
    call_id: str
    slot: int
    arrival_event_seq: int
    arrival_fragment_seq: int
    allocated_event_seq: int
    allocated_fragment_seq: int
    queue_position: int | None
    was_queued: bool
    trigger_release_seq: int | None
    trigger_call_id: str | None


@dataclass(slots=True)
class ReleaseRecord:
    release_seq: int
    call_id: str
    slot: int
    reason: str
    event_seq: int
    fragment_seq: int
    blocks: int
    bytes: int
    rendered_fragment_count: int
    cancel_seq: int | None
    category: str | None


@dataclass(slots=True)
class CancelRecord:
    cancel_seq: int
    event_seq: int
    call_id: str
    category: str
    state_before: str
    after_event_seq: int
    after_fragment_seq: int
    after_call_fragment_index: int | None
    stage: str | None
    depth: int
    path: list[str]
    release_seq: int | None
    released_bytes: int
    released_blocks: int
    rendered_bytes_at_cancel: int
    rendered_blocks_at_cancel: int
    reason: str


@dataclass(slots=True)
class CapacityPoint:
    event_seq: int
    event_type: str
    fragment_seq: int
    used_slots: int
    slot_numbers: list[int]
    queued_calls: int
    buffer_bytes: int


@dataclass(slots=True)
class CallAccount:
    call_id: str
    arrival_event_seq: int
    arrival_fragment_seq: int
    state: str = CallState.QUEUED
    slot: int | None = None
    queue_position: int | None = None
    was_queued: bool = False
    admitted_event_seq: int | None = None
    admitted_fragment_seq: int | None = None
    admission_seq: int | None = None
    rendered_fragment_count: int = 0
    rendered_bytes: int = 0
    render_steps: list[RenderStep] = field(default_factory=list)
    pending_fragments: list[FragmentEvent] = field(default_factory=list)
    decoder: IncrementalUtf8 = field(default_factory=IncrementalUtf8)
    scanner: JsonDepthScanner = field(default_factory=JsonDepthScanner)
    last_stage: str | None = None
    last_fragment_seq: int | None = None
    last_event_seq: int | None = None
    last_call_fragment_index: int | None = None
    depth: int = 0
    depth_path: list[str] = field(default_factory=list)
    finish_event_seq: int | None = None
    completed_event_seq: int | None = None
    cancel_event_seq: int | None = None
    cancel_seq: int | None = None
    release_seq: int | None = None
    suppressed_fragments: int = 0


class RenderSink(Protocol):
    def on_render(self, call_id: str, text: str, event: FragmentEvent) -> None: ...


class CollectingSink:
    """In-memory sink used by examples, tests and independent comparison."""

    def __init__(self) -> None:
        self.chunks: dict[str, list[str]] = {}

    def on_render(self, call_id: str, text: str, event: FragmentEvent) -> None:
        self.chunks.setdefault(call_id, []).append(text)

    def rendered_text(self, call_id: str) -> str:
        return "".join(self.chunks.get(call_id, ()))


SinkCallback = Callable[[str, str, FragmentEvent], None]


class StreamingRenderKernel:
    """Deterministic slot-limited streaming render kernel."""

    def __init__(
        self,
        max_slots: int = 8,
        sink: RenderSink | SinkCallback | None = None,
        record_curve: bool = True,
    ) -> None:
        if max_slots <= 0:
            raise ValueError("max_slots must be positive")
        self.max_slots = max_slots
        self.record_curve = record_curve
        self.sink = sink

        self.free_slot_indices: set[int] = set(range(max_slots))
        self.accounts: dict[str, CallAccount] = {}
        self.wait_queue: deque[str] = deque()
        self.admissions: list[AdmissionRecord] = []
        self.releases: list[ReleaseRecord] = []
        self.cancellations: list[CancelRecord] = []
        self.curve: list[CapacityPoint] = []

        self.live_buffer_bytes = 0
        self.latest_event_seq = -1
        self.latest_fragment_seq = -1
        self.admission_counter = 0
        self.release_counter = 0
        self.suppressed_total = 0
        self.closed = False

    def feed_events(self, events: list[Event] | tuple[Event, ...]) -> None:
        for event in events:
            self.process_event(event)
        self.close()

    def process_event(self, event: Event) -> None:
        if isinstance(event, FragmentEvent):
            self._process_fragment(event)
        elif isinstance(event, CancelEvent):
            self._process_cancel(event)
        else:  # pragma: no cover - defensive union boundary
            raise TypeError(f"unsupported event: {type(event)!r}")

    def _process_fragment(self, event: FragmentEvent) -> None:
        self.latest_event_seq = event.event_seq
        self.latest_fragment_seq = event.fragment_seq

        # A new fragment cycle first reaps finishes from the previous cycle.
        # This gives a cancel immediately after a finish one exact release
        # opportunity while normal completed calls still reuse slots promptly.
        self._reap_completed(event.event_seq, event.fragment_seq)
        self._pump_admissions(event.event_seq, event.fragment_seq)

        account = self.accounts.get(event.call_id)
        if account is None:
            account = CallAccount(
                call_id=event.call_id,
                arrival_event_seq=event.event_seq,
                arrival_fragment_seq=event.fragment_seq,
                state=CallState.QUEUED,
            )
            self.accounts[event.call_id] = account
            if self.free_slot_indices:
                self._admit(account, event.event_seq, event.fragment_seq)
                self._render_fragment(account, event, event.event_seq)
            else:
                account.queue_position = len(self.wait_queue) + 1
                self.wait_queue.append(event.call_id)
                account.pending_fragments.append(event)
        elif account.state == CallState.QUEUED:
            account.pending_fragments.append(event)
        elif account.state == CallState.ACTIVE:
            self._render_fragment(account, event, event.event_seq)
        else:
            # Completed-but-not-reaped or any terminal call: never echo late
            # parameter residue after cancellation/completion.
            account.suppressed_fragments += 1
            self.suppressed_total += 1

        self._snapshot(event.event_seq, "fragment", event.fragment_seq)

    def _process_cancel(self, event: CancelEvent) -> None:
        self.latest_event_seq = event.event_seq
        if any(
            record.cancel_seq == event.cancel_seq and record.call_id == event.call_id
            for record in self.cancellations
        ):
            return
        account = self.accounts.get(event.call_id)

        if account is None:
            record = CancelRecord(
                cancel_seq=event.cancel_seq,
                event_seq=event.event_seq,
                call_id=event.call_id,
                category=CancelCategory.UNKNOWN.value,
                state_before="missing",
                after_event_seq=self.latest_event_seq,
                after_fragment_seq=self.latest_fragment_seq,
                after_call_fragment_index=None,
                stage=None,
                depth=0,
                path=[],
                release_seq=None,
                released_bytes=0,
                released_blocks=0,
                rendered_bytes_at_cancel=0,
                rendered_blocks_at_cancel=0,
                reason=event.reason,
            )
            self.cancellations.append(record)
            self._snapshot(event.event_seq, "cancel", self.latest_fragment_seq)
            return

        if account.state == CallState.QUEUED:
            state_before = account.state
            try:
                self.wait_queue.remove(event.call_id)
            except ValueError:
                pass
            account.state = CallState.QUEUED_CANCELLED
            account.cancel_event_seq = event.event_seq
            account.cancel_seq = event.cancel_seq
            record = self._make_cancel_record(
                event,
                account,
                CancelCategory.QUEUED_CANCELLED.value,
                None,
                state_before,
            )
            self.cancellations.append(record)
            self._snapshot(event.event_seq, "cancel", self.latest_fragment_seq)
            return

        category = self._classify(account)
        state_before = account.state
        release = None
        if account.slot is not None:
            reason = (
                "cancel_after_finish"
                if category == CancelCategory.AFTER_FINISH.value
                else "cancel_midstream"
            )
            release = self._release_account(
                account,
                reason=reason,
                event_seq=event.event_seq,
                fragment_seq=self.latest_fragment_seq,
                cancel_seq=event.cancel_seq,
                category=category,
            )

        account.cancel_event_seq = event.event_seq
        account.cancel_seq = event.cancel_seq
        account.state = (
            CallState.CANCEL_AFTER_COMPLETION
            if category == CancelCategory.AFTER_FINISH.value
            else CallState.CANCELLED
        )
        record = self._make_cancel_record(event, account, category, release, state_before)
        self.cancellations.append(record)

        if release is not None:
            self._pump_admissions(
                event.event_seq,
                self.latest_fragment_seq,
                trigger_release_seq=release.release_seq,
                trigger_call_id=account.call_id,
            )

        self._snapshot(event.event_seq, "cancel", self.latest_fragment_seq)

    def _classify(self, account: CallAccount) -> str:
        if account.state == CallState.COMPLETED or account.last_stage == Stage.FINISH.value:
            return CancelCategory.AFTER_FINISH.value
        if account.last_stage == Stage.TOOL_NAME.value:
            return CancelCategory.TOOL_NAME_MIDDLE.value
        if account.depth >= 2:
            return CancelCategory.NESTED_ARGUMENTS_MIDDLE.value
        if account.last_stage == Stage.ARGUMENTS.value:
            return CancelCategory.ARGUMENTS_MIDDLE.value
        return CancelCategory.UNKNOWN.value

    def _make_cancel_record(
        self,
        event: CancelEvent,
        account: CallAccount,
        category: str,
        release: ReleaseRecord | None,
        state_before: str,
    ) -> CancelRecord:
        return CancelRecord(
            cancel_seq=event.cancel_seq,
            event_seq=event.event_seq,
            call_id=event.call_id,
            category=category,
            state_before=state_before,
            after_event_seq=(
                account.last_event_seq if account.last_event_seq is not None else event.event_seq
            ),
            after_fragment_seq=(
                account.last_fragment_seq
                if account.last_fragment_seq is not None
                else self.latest_fragment_seq
            ),
            after_call_fragment_index=account.last_call_fragment_index,
            stage=account.last_stage,
            depth=account.depth,
            path=list(account.depth_path),
            release_seq=release.release_seq if release is not None else account.release_seq,
            released_bytes=release.bytes if release is not None else 0,
            released_blocks=release.blocks if release is not None else 0,
            rendered_bytes_at_cancel=account.rendered_bytes,
            rendered_blocks_at_cancel=account.rendered_fragment_count,
            reason=event.reason,
        )

    def _admit(
        self,
        account: CallAccount,
        event_seq: int,
        fragment_seq: int,
        trigger_release_seq: int | None = None,
        trigger_call_id: str | None = None,
    ) -> AdmissionRecord:
        if account.slot is not None:
            raise RuntimeError(f"call {account.call_id} already holds a slot")
        if not self.free_slot_indices:
            raise RuntimeError("no free render slot")
        slot_index = min(self.free_slot_indices)
        self.free_slot_indices.remove(slot_index)
        slot = slot_index + 1
        queue_position = account.queue_position

        account.slot = slot
        account.state = CallState.ACTIVE
        account.admitted_event_seq = event_seq
        account.admitted_fragment_seq = fragment_seq
        account.admission_seq = self.admission_counter
        account.queue_position = None
        self.admission_counter += 1

        record = AdmissionRecord(
            admission_seq=account.admission_seq,
            call_id=account.call_id,
            slot=slot,
            arrival_event_seq=account.arrival_event_seq,
            arrival_fragment_seq=account.arrival_fragment_seq,
            allocated_event_seq=event_seq,
            allocated_fragment_seq=fragment_seq,
            queue_position=queue_position,
            was_queued=account.was_queued,
            trigger_release_seq=trigger_release_seq,
            trigger_call_id=trigger_call_id,
        )
        self.admissions.append(record)
        return record

    def _pump_admissions(
        self,
        event_seq: int,
        fragment_seq: int,
        trigger_release_seq: int | None = None,
        trigger_call_id: str | None = None,
    ) -> None:
        while self.wait_queue and self.free_slot_indices:
            call_id = self.wait_queue[0]
            account = self.accounts.get(call_id)
            if account is None or account.state != CallState.QUEUED:
                self.wait_queue.popleft()
                continue

            self.wait_queue.popleft()
            account.was_queued = True
            self._admit(
                account,
                event_seq,
                fragment_seq,
                trigger_release_seq=trigger_release_seq,
                trigger_call_id=trigger_call_id,
            )

            pending = account.pending_fragments
            account.pending_fragments = []
            for fragment in pending:
                self._render_fragment(account, fragment, event_seq)
                if account.state == CallState.COMPLETED and account.slot is not None:
                    self._release_account(
                        account,
                        reason="completed",
                        event_seq=event_seq,
                        fragment_seq=fragment_seq,
                    )
                    break

    def _render_fragment(
        self,
        account: CallAccount,
        event: FragmentEvent,
        processed_event_seq: int,
    ) -> str:
        text = account.decoder.feed(event.payload)
        account.scanner.feed(text)
        account.depth = account.scanner.depth
        account.depth_path = account.scanner.path

        byte_count = len(event.payload)
        account.rendered_fragment_count += 1
        account.rendered_bytes += byte_count
        self.live_buffer_bytes += byte_count
        account.render_steps.append(
            RenderStep(
                fragment_seq=event.fragment_seq,
                call_fragment_index=event.call_fragment_index,
                stage=event.stage,
                bytes=byte_count,
                processed_event_seq=processed_event_seq,
            )
        )
        account.last_stage = event.stage
        account.last_fragment_seq = event.fragment_seq
        account.last_event_seq = event.event_seq
        account.last_call_fragment_index = event.call_fragment_index

        if self.sink is not None:
            if hasattr(self.sink, "on_render"):
                self.sink.on_render(account.call_id, text, event)  # type: ignore[attr-defined]
            else:
                self.sink(account.call_id, text, event)  # type: ignore[operator]

        if event.is_finish:
            account.state = CallState.COMPLETED
            account.finish_event_seq = event.event_seq
            account.completed_event_seq = event.event_seq
        return text

    def _reap_completed(self, event_seq: int, fragment_seq: int) -> None:
        for account in list(self.accounts.values()):
            if account.state == CallState.COMPLETED and account.slot is not None:
                self._release_account(
                    account,
                    reason="completed",
                    event_seq=event_seq,
                    fragment_seq=fragment_seq,
                )

    def _release_account(
        self,
        account: CallAccount,
        reason: str,
        event_seq: int,
        fragment_seq: int,
        cancel_seq: int | None = None,
        category: str | None = None,
    ) -> ReleaseRecord | None:
        if account.slot is None:
            return None

        slot = account.slot
        released_blocks = account.rendered_fragment_count
        released_bytes = account.rendered_bytes
        if released_bytes > self.live_buffer_bytes:
            raise AssertionError(
                f"release bytes {released_bytes} exceed live buffer {self.live_buffer_bytes}"
            )

        self.live_buffer_bytes -= released_bytes
        self.free_slot_indices.add(slot - 1)
        account.slot = None
        self.release_counter += 1
        account.release_seq = self.release_counter

        record = ReleaseRecord(
            release_seq=self.release_counter,
            call_id=account.call_id,
            slot=slot,
            reason=reason,
            event_seq=event_seq,
            fragment_seq=fragment_seq,
            blocks=released_blocks,
            bytes=released_bytes,
            rendered_fragment_count=account.rendered_fragment_count,
            cancel_seq=cancel_seq,
            category=category,
        )
        self.releases.append(record)
        return record

    def _snapshot(self, event_seq: int, event_type: str, fragment_seq: int) -> None:
        if not self.record_curve:
            return
        slot_numbers = sorted(
            account.slot for account in self.accounts.values() if account.slot is not None
        )
        point = CapacityPoint(
            event_seq=event_seq,
            event_type=event_type,
            fragment_seq=fragment_seq,
            used_slots=len(slot_numbers),
            slot_numbers=slot_numbers,
            queued_calls=len(self.wait_queue),
            buffer_bytes=self.live_buffer_bytes,
        )
        self.curve.append(point)

    def close(self) -> None:
        if self.closed:
            return
        close_event_seq = self.latest_event_seq + 1
        close_fragment_seq = self.latest_fragment_seq

        for account in list(self.accounts.values()):
            if account.slot is not None:
                reason = "completed" if account.state == CallState.COMPLETED else "closed"
                self._release_account(
                    account,
                    reason=reason,
                    event_seq=close_event_seq,
                    fragment_seq=close_fragment_seq,
                )

        self._snapshot(close_event_seq, "close", close_fragment_seq)
        self.closed = True

    def used_slots(self) -> int:
        return sum(1 for account in self.accounts.values() if account.slot is not None)

    def account(self, call_id: str) -> CallAccount:
        return self.accounts[call_id]

    def export_bundle(self) -> dict[str, Any]:
        return {
            "max_slots": self.max_slots,
            "live_buffer_bytes": self.live_buffer_bytes,
            "used_slots": self.used_slots(),
            "suppressed_total": self.suppressed_total,
            "admissions": list(self.admissions),
            "releases": list(self.releases),
            "cancellations": list(self.cancellations),
            "curve": list(self.curve),
            "accounts": list(self.accounts.values()),
        }


# Re-exported for convenient integrations.
__all__ = [
    "CallState",
    "CapacityPoint",
    "CallAccount",
    "AdmissionRecord",
    "ReleaseRecord",
    "CancelRecord",
    "RenderStep",
    "CollectingSink",
    "StreamingRenderKernel",
]
