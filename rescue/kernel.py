"""Main receiver-side recovery kernel.

The kernel consumes the arrival trace of a rescue terminal session in virtual
milliseconds and implements the required recovery behaviour:

* expected sequence initialised from the session's first send record;
* fixed-capacity reorder window ``[expected, expected + W - 1]``;
* in-window out-of-order datagrams cached and delivered contiguously when the
  expected sequence arrives, sliding the window;
* per-hole retransmit timers with a preset RTO; each firing increments the
  timeout count and refreshes the single latest retransmit request per seq;
* duplicate detection for already-delivered and already-buffered seqs;
* after ``max_timeouts`` firings a hole is declared unrecoverable, removed,
  skipped while advancing the expected sequence, and reported;
* every state change is mirrored to SQLite so a restart resumes exactly where
  the previous process stopped.

The clock is a deterministic virtual clock driven by event timestamps and
timer deadlines (no wall-clock dependence), which makes runs reproducible
and comparable with the independent reference reassembler.

Timer anchoring: the first timeout deadline of a hole is
``max(hole_created_at, send_ts_of_seq) + timeout_ms`` so an RTO is measured
from the datagram's transmission (or from gap detection when that is later);
after each firing the next deadline is ``fired_at + timeout_ms``.
"""
from __future__ import annotations

from typing import Any

from . import REPORT_VERSION
from .storage import StateStore


class ReassemblyKernel:
    """Event-driven reassembly kernel backed by :class:`StateStore`."""

    def __init__(self, store: StateStore, cfg: dict[str, Any], send_records: list[dict[str, Any]]):
        if not send_records:
            raise ValueError("cannot initialise kernel without send records")
        self.store = store
        self.cfg = cfg
        self.window_w = int(cfg["window_w"])
        self.timeout_ms = int(cfg["timeout_ms"])
        self.max_timeouts = int(cfg["max_timeouts"])
        if self.window_w <= 0:
            raise ValueError("window_w must be positive")
        if self.timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        if self.max_timeouts <= 0:
            raise ValueError("max_timeouts must be positive")

        self.session_id = str(cfg.get("session_id", "unknown-session"))
        self.start_seq = int(send_records[0]["seq"])
        self.end_seq = int(send_records[-1]["seq"])
        self.total_sent = len(send_records)
        self.payload_by_seq = {int(row["seq"]): row["payload_hex"] for row in send_records}
        self.send_ts_by_seq = {
            int(row["seq"]): int(row.get("send_ts_ms", 0)) for row in send_records
        }

        # In-memory state (mirrors the SQLite tables).
        self.expected_seq: int = self.start_seq
        self.clock_ms: int = 0
        self.delivered: list[int] = []
        self.delivered_set: set[int] = set()
        self.delivered_info: dict[int, dict[str, Any]] = {}
        self.buffer: dict[int, dict[str, Any]] = {}
        self.holes: dict[int, dict[str, Any]] = {}
        self.requests: dict[int, dict[str, Any]] = {}
        self.unrecoverable: dict[int, dict[str, Any]] = {}
        self.dup_records: list[dict[str, Any]] = []
        self.ooo_records: list[dict[str, Any]] = []
        self.timeout_events: list[dict[str, Any]] = []
        self.diag_records: list[dict[str, Any]] = []
        self.counters: dict[str, int] = {
            "dup_count": 0,
            "ooo_count": 0,
            "retrans_request_total": 0,
            "beyond_window": 0,
            "late_unrecoverable": 0,
            "out_of_range": 0,
        }
        self.trace_fingerprint: str | None = None

        persisted = store.load_state()
        if persisted["meta"].get("initialized") == "1":
            self._load_from_store(persisted)
        else:
            self._initialise_fresh()

    # ------------------------------------------------------------------
    # Persistence / lifecycle
    # ------------------------------------------------------------------
    def _initialise_fresh(self) -> None:
        self.store.set_meta("initialized", "1")
        self.store.set_meta("kernel", "main")
        self.store.set_meta("session_id", self.session_id)
        self.store.set_meta("start_seq", self.start_seq)
        self.store.set_meta("end_seq", self.end_seq)
        self.store.set_meta("total_sent", self.total_sent)
        self.store.set_meta("expected_seq", self.expected_seq)
        self.store.set_meta("clock_ms", 0)
        self.store.set_meta("event_cursor", 0)
        self.store.set_meta("finished", 0)
        self.store.seed_counters()
        self._reconcile_window(0)
        self.store.commit()

    def _load_from_store(self, state: dict[str, Any]) -> None:
        meta = state["meta"]
        self.session_id = meta.get("session_id", self.session_id)
        self.expected_seq = int(meta.get("expected_seq", self.start_seq))
        self.clock_ms = int(meta.get("clock_ms", 0))
        self.trace_fingerprint = meta.get("trace_fingerprint")
        self.counters.update(state["counters"])

        for row in state["delivered"]:
            seq = int(row["seq"])
            self.delivered.append(seq)
            self.delivered_set.add(seq)
            self.delivered_info[seq] = {
                "payload_hex": row["payload_hex"],
                "delivered_at_ms": int(row["delivered_at_ms"]),
                "ord": int(row["ord"]),
            }
        for row in state["buffered"]:
            self.buffer[int(row["seq"])] = {
                "seq": int(row["seq"]),
                "payload_hex": row["payload_hex"],
                "arrived_at_ms": int(row["arrived_at_ms"]),
                "event_id": row["event_id"],
            }
        for row in state["holes"]:
            self.holes[int(row["seq"])] = {
                "seq": int(row["seq"]),
                "created_at_ms": int(row["created_at_ms"]),
                "deadline_ms": int(row["deadline_ms"]),
                "timeout_count": int(row["timeout_count"]),
                "last_timeout_ms": row["last_timeout_ms"],
            }
        for row in state["requests"]:
            self.requests[int(row["seq"])] = {
                "seq": int(row["seq"]),
                "generated_at_ms": int(row["generated_at_ms"]),
                "timeout_count": int(row["timeout_count"]),
                "last_timeout_ms": int(row["last_timeout_ms"]),
            }
        for row in state["unrecoverable"]:
            self.unrecoverable[int(row["seq"])] = {
                "seq": int(row["seq"]),
                "last_timeout_ms": int(row["last_timeout_ms"]),
                "timeout_count": int(row["timeout_count"]),
                "reported_at_ms": int(row["reported_at_ms"]),
            }
        self.dup_records = [
            {"seq": int(row["seq"]), "arrived_at_ms": int(row["arrived_at_ms"]),
             "reason": row["reason"]}
            for row in state["dup_events"]
        ]
        self.ooo_records = [
            {"seq": int(row["seq"]), "arrived_at_ms": int(row["arrived_at_ms"]),
             "expected_seq": int(row["expected_seq"]), "gap": int(row["gap"])}
            for row in state["ooo_events"]
        ]
        self.timeout_events = [
            {"seq": int(row["seq"]), "fired_at_ms": int(row["fired_at_ms"]),
             "timeout_count": int(row["timeout_count"])}
            for row in state["timeout_log"]
        ]
        self.diag_records = [
            {"kind": row["kind"],
             "seq": None if row["seq"] is None else int(row["seq"]),
             "at_ms": None if row["at_ms"] is None else int(row["at_ms"]),
             "detail": row["detail"]}
            for row in state["diag_events"]
        ]

    def set_trace_fingerprint(self, fingerprint: str) -> None:
        self.trace_fingerprint = fingerprint
        self.store.set_meta("trace_fingerprint", fingerprint)

    def event_cursor(self) -> int:
        return int(self.store.get_meta("event_cursor", "0") or 0)

    # ------------------------------------------------------------------
    # Window / delivery mechanics
    # ------------------------------------------------------------------
    def _reconcile_window(self, at_ms: int) -> None:
        """Ensure every missing seq in the current window has a hole timer.

        Seqs entering the window at the top get a fresh per-datagram timer.
        Its first deadline is anchored to the later of hole creation and the
        seq's send timestamp, plus the configured ``timeout_ms`` (RTO).
        """
        if self.expected_seq > self.end_seq:
            return
        top = min(self.expected_seq + self.window_w - 1, self.end_seq)
        for seq in range(self.expected_seq, top + 1):
            if seq in self.delivered_set or seq in self.buffer or seq in self.unrecoverable:
                continue
            if seq not in self.holes:
                anchor = max(at_ms, self.send_ts_by_seq.get(seq, at_ms))
                hole = {
                    "seq": seq,
                    "created_at_ms": at_ms,
                    "deadline_ms": anchor + self.timeout_ms,
                    "timeout_count": 0,
                    "last_timeout_ms": None,
                }
                self.holes[seq] = hole
                self.store.upsert_hole(hole)

    def _append_delivered(self, seq: int, payload_hex: str, at_ms: int) -> None:
        ordinal = len(self.delivered)
        self.delivered.append(seq)
        self.delivered_set.add(seq)
        self.delivered_info[seq] = {
            "payload_hex": payload_hex,
            "delivered_at_ms": at_ms,
            "ord": ordinal,
        }
        self.store.insert_delivered(seq, ordinal, payload_hex, at_ms)

    def _pump(self, at_ms: int) -> None:
        """Deliver the contiguous prefix and skip unrecoverable seqs.

        Repeats until ``expected_seq`` points at an active hole or the whole
        session range is resolved; then reconciles the window holes.
        """
        while True:
            expected = self.expected_seq
            if expected > self.end_seq:
                break
            if expected in self.delivered_set:
                self.expected_seq = expected + 1
                self.store.set_meta("expected_seq", self.expected_seq)
                continue
            if expected in self.unrecoverable:
                self.expected_seq = expected + 1
                self.store.set_meta("expected_seq", self.expected_seq)
                continue
            if expected in self.buffer:
                buffered = self.buffer.pop(expected)
                self.store.delete_buffered(expected)
                self._append_delivered(expected, buffered["payload_hex"], at_ms)
                self.expected_seq = expected + 1
                self.store.set_meta("expected_seq", self.expected_seq)
                continue
            break
        self._reconcile_window(at_ms)
        self.store.set_meta("expected_seq", self.expected_seq)

    def _add_diag(self, kind: str, seq: int | None, at_ms: int | None, detail: str) -> None:
        record = {"kind": kind, "seq": seq, "at_ms": at_ms, "detail": detail}
        self.diag_records.append(record)
        self.store.insert_diag(kind, seq, at_ms, detail)

    def _record_duplicate(self, seq: int, at_ms: int, reason: str) -> None:
        record = {"seq": seq, "arrived_at_ms": at_ms, "reason": reason}
        self.dup_records.append(record)
        self.store.insert_dup(seq, at_ms, reason)
        self.counters["dup_count"] += 1
        self.store.set_counter("dup_count", self.counters["dup_count"])

    # ------------------------------------------------------------------
    # Timer processing
    # ------------------------------------------------------------------
    def advance_to(self, now_ms: int) -> None:
        """Advance the virtual clock, firing every due hole timer.

        Timer firings are processed in deterministic order: earliest deadline
        first, then smallest sequence number. A rescheduled timer whose new
        deadline is still due (e.g. a large clock jump) fires again in the
        same call.
        """
        while True:
            due_seq: int | None = None
            due_deadline: int | None = None
            for seq, hole in self.holes.items():
                deadline = int(hole["deadline_ms"])
                if deadline <= now_ms:
                    key = (deadline, seq)
                    if due_seq is None or key < (due_deadline, due_seq):
                        due_seq = seq
                        due_deadline = deadline
            if due_seq is None:
                break
            self._fire_timeout(due_seq)
        self.clock_ms = now_ms
        self.store.set_meta("clock_ms", str(now_ms))

    def _fire_timeout(self, seq: int) -> None:
        hole = self.holes[seq]
        fire_at = int(hole["deadline_ms"])
        hole["timeout_count"] = int(hole["timeout_count"]) + 1
        hole["last_timeout_ms"] = fire_at
        count = int(hole["timeout_count"])

        self.counters["retrans_request_total"] += 1
        self.store.set_counter(
            "retrans_request_total", self.counters["retrans_request_total"]
        )
        self.timeout_events.append(
            {"seq": seq, "fired_at_ms": fire_at, "timeout_count": count}
        )
        self.store.insert_timeout_log(seq, fire_at, count)

        if count >= self.max_timeouts:
            # Declare unrecoverable: leave the hole list and the pending
            # request list, emit the operator report, then skip/advance.
            del self.holes[seq]
            self.store.delete_hole(seq)
            if seq in self.requests:
                del self.requests[seq]
                self.store.delete_request(seq)
            report = {
                "seq": seq,
                "last_timeout_ms": fire_at,
                "timeout_count": count,
                "reported_at_ms": fire_at,
            }
            self.unrecoverable[seq] = report
            self.store.insert_unrecoverable(report)
            self._add_diag(
                "unrecoverable",
                seq,
                fire_at,
                f"seq {seq} reached max_timeouts={self.max_timeouts} "
                f"(count={count}); marked unrecoverable and skipped",
            )
            self._pump(fire_at)
            return

        # Still recoverable: reschedule the same per-datagram timer with the
        # preset RTO and keep only the latest retransmit request for this seq.
        hole["deadline_ms"] = fire_at + self.timeout_ms
        self.store.upsert_hole(hole)
        request = {
            "seq": seq,
            "generated_at_ms": fire_at,
            "timeout_count": count,
            "last_timeout_ms": fire_at,
        }
        self.requests[seq] = request
        self.store.upsert_request(request)

    def drain_timeouts(self) -> None:
        """Run the timer loop until every hole is resolved (delivered or
        declared unrecoverable). Used after the arrival trace is exhausted."""
        while self.holes:
            next_deadline = min(int(hole["deadline_ms"]) for hole in self.holes.values())
            self.advance_to(next_deadline)
        self.store.set_meta("finished", "1")
        self.store.set_meta("clock_ms", str(self.clock_ms))
        self.store.commit()

    # ------------------------------------------------------------------
    # Arrival processing
    # ------------------------------------------------------------------
    def handle_arrival(
        self,
        event: dict[str, Any],
        cursor_index: int | None = None,
    ) -> str:
        """Process one arriving UDP datagram event and commit state.

        Returns the classification result (used by the CLI / tests). All
        mutations are committed as one transaction at the end of the call.
        """
        seq = int(event["seq"])
        arrival_ms = int(event["arrival_ts_ms"])
        payload_hex = str(event["payload_hex"])
        event_id = event.get("event_id")

        # Timers due before this arrival fire first.
        self.advance_to(arrival_ms)
        self.clock_ms = arrival_ms

        result: str
        if seq < self.start_seq or seq > self.end_seq:
            self.counters["out_of_range"] += 1
            self.store.set_counter("out_of_range", self.counters["out_of_range"])
            self._add_diag(
                "seq_out_of_range",
                seq,
                arrival_ms,
                f"arrived seq {seq} outside session range "
                f"[{self.start_seq}, {self.end_seq}]; datagram rejected",
            )
            result = "out_of_range"
        elif seq in self.delivered_set:
            self._record_duplicate(seq, arrival_ms, "already_delivered")
            result = "duplicate_delivered"
        elif seq in self.unrecoverable:
            self.counters["late_unrecoverable"] += 1
            self.store.set_counter(
                "late_unrecoverable", self.counters["late_unrecoverable"]
            )
            self._add_diag(
                "late_after_unrecoverable",
                seq,
                arrival_ms,
                f"seq {seq} arrived at {arrival_ms}ms after being declared "
                f"unrecoverable; window is not rolled back",
            )
            result = "late_unrecoverable"
        elif seq in self.buffer:
            self._record_duplicate(seq, arrival_ms, "already_buffered")
            result = "duplicate_buffered"
        else:
            expected = self.expected_seq
            window_top = expected + self.window_w - 1
            if seq == expected:
                if seq in self.holes:
                    del self.holes[seq]
                    self.store.delete_hole(seq)
                if seq in self.requests:
                    del self.requests[seq]
                    self.store.delete_request(seq)
                self._append_delivered(seq, payload_hex, arrival_ms)
                self._pump(arrival_ms)
                result = "delivered"
            elif expected < seq <= window_top:
                buffered = {
                    "seq": seq,
                    "payload_hex": payload_hex,
                    "arrived_at_ms": arrival_ms,
                    "event_id": event_id,
                }
                self.buffer[seq] = buffered
                self.store.upsert_buffered(buffered)
                if seq in self.holes:
                    del self.holes[seq]
                    self.store.delete_hole(seq)
                if seq in self.requests:
                    del self.requests[seq]
                    self.store.delete_request(seq)
                self.counters["ooo_count"] += 1
                self.store.set_counter("ooo_count", self.counters["ooo_count"])
                ooo = {
                    "seq": seq,
                    "arrived_at_ms": arrival_ms,
                    "expected_seq": expected,
                    "gap": seq - expected,
                }
                self.ooo_records.append(ooo)
                self.store.insert_ooo(seq, arrival_ms, expected, seq - expected)
                result = "ooo_buffered"
            elif seq < expected:
                # Defensive branch: seq is before the window but is neither in
                # delivered nor unrecoverable state (cannot normally happen).
                self._record_duplicate(seq, arrival_ms, "past_window")
                result = "duplicate_past_window"
            else:
                self.counters["beyond_window"] += 1
                self.store.set_counter("beyond_window", self.counters["beyond_window"])
                self._add_diag(
                    "beyond_window",
                    seq,
                    arrival_ms,
                    f"seq {seq} is beyond window top {window_top} "
                    f"(expected={expected}, W={self.window_w}); datagram not cached",
                )
                result = "beyond_window"

        self.store.set_meta("clock_ms", str(arrival_ms))
        if cursor_index is not None:
            self.store.set_meta("event_cursor", str(cursor_index + 1))
        self.store.commit()
        return result

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def build_report(
        self,
        status: str = "complete",
        input_diagnostics: list[dict[str, Any]] | None = None,
        trace_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        delivered_sorted = sorted(self.delivered)
        unrecoverable_sorted = sorted(self.unrecoverable)
        fingerprint = trace_fingerprint or self.trace_fingerprint
        return {
            "report_version": REPORT_VERSION,
            "kernel": "main",
            "status": status,
            "session_id": self.session_id,
            "seed": self.cfg.get("seed"),
            "parameters": {
                "window_w": self.window_w,
                "timeout_ms": self.timeout_ms,
                "max_timeouts": self.max_timeouts,
                "loss_rate": self.cfg.get("loss_rate"),
                "reorder_depth": self.cfg.get("reorder_depth"),
                "dup_rate": self.cfg.get("dup_rate"),
            },
            "session_range": {
                "start_seq": self.start_seq,
                "end_seq": self.end_seq,
                "total_sent": self.total_sent,
            },
            "clock_ms": self.clock_ms,
            "final_expected_seq": self.expected_seq,
            "trace_fingerprint": fingerprint,
            "delivered_order": self.delivered,
            "delivered_sorted": delivered_sorted,
            "delivered_count": len(self.delivered),
            "completeness": round(len(self.delivered) / self.total_sent, 6) if self.total_sent else 0.0,
            "duplicate_count": self.counters["dup_count"],
            "duplicate_set": sorted({record["seq"] for record in self.dup_records}),
            "duplicate_arrivals": self.dup_records,
            "ooo_count": self.counters["ooo_count"],
            "ooo_events": self.ooo_records,
            "unrecoverable_count": len(self.unrecoverable),
            "unrecoverable_set": unrecoverable_sorted,
            "unrecoverable_records": [self.unrecoverable[seq] for seq in unrecoverable_sorted],
            "retrans_request_total": self.counters["retrans_request_total"],
            "pending_requests": sorted(self.requests.values(), key=lambda item: item["seq"]),
            "counters": dict(self.counters),
            "timeout_events": self.timeout_events,
            "diagnostics": self.diag_records,
            "input_diagnostics": input_diagnostics or [],
        }
