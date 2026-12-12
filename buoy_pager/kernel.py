from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .accounting import RetentionAccountant
from .contract import QueryRequest, format_timestamp
from .ledger import LedgerWriter, RunPaths, ShardArtifactStore
from .request_index import RequestSequenceIndex
from .snapshot import ShardPlan, SnapshotStore
from .util import now_iso, read_jsonl, shard_payload, sha256_bytes


TERMINAL_STATUSES = {"completed", "abandoned", "rejected"}


@dataclass
class Session:
    request: QueryRequest
    plan: ShardPlan
    status: str = "registered"
    logical_start: int = 0
    confirmed_through: int = -1
    sent_through: int = -1
    next_new_index: int = 0
    acked: set[int] = field(default_factory=set)
    delivered: dict[int, dict[str, Any]] = field(default_factory=dict)
    delivery_attempts: dict[int, int] = field(default_factory=dict)
    cache: dict[int, bytes] = field(default_factory=dict)
    materialized: set[int] = field(default_factory=set)
    dropped: dict[int, dict[str, Any]] = field(default_factory=dict)
    recovery_queue: deque[int] = field(default_factory=deque)
    keyset_cursor: tuple[Any, ...] | None = None
    connection_epoch: int = 0
    pre_disconnect_unconfirmed: list[int] = field(default_factory=list)
    resume_count: int = 0
    drop_count: int = 0
    pause_count: int = 0
    start_wall: str = field(default_factory=now_iso)
    finish_wall: str | None = None
    produced_record_count: int = 0


@dataclass
class KernelConfig:
    cache_unacked_payloads: bool = True
    profile: str = "standard"
    strict_drop_basis: bool = True


class PaginationKernel:
    def __init__(
        self,
        paths: RunPaths,
        store: SnapshotStore,
        requests: list[QueryRequest],
        config: KernelConfig | None = None,
        ledger: LedgerWriter | None = None,
        request_index: RequestSequenceIndex | None = None,
    ):
        self.paths = paths
        self.store = store
        self.requests = {request.request_id: request for request in requests}
        self.config = config or KernelConfig()
        self.ledger = ledger or LedgerWriter(paths)
        self.owns_ledger = ledger is None
        self.request_index = request_index
        self.artifacts = ShardArtifactStore(paths)
        self.accountant = RetentionAccountant(
            self.requests,
            compact_target_factor=0.75 if self.config.profile == "compact" else None,
        )
        self.sessions: dict[str, Session] = {}
        self.lock = threading.RLock()
        self.processed_events = 0

    def close(self) -> None:
        if self.owns_ledger:
            self.ledger.close()

    def __enter__(self) -> "PaginationKernel":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def register_requests(self) -> None:
        for request in self.requests.values():
            plan = self.store.plan(request)
            session = Session(request=request, plan=plan)
            self.sessions[request.request_id] = session
            if self.request_index is not None:
                indexed_count = self.request_index.ensure_request(request, self.store)
                if indexed_count != plan.hit_count:
                    raise RuntimeError(
                        f"request index count mismatch for {request.request_id}: "
                        f"index={indexed_count} plan={plan.hit_count}"
                    )
            self.ledger.append("request_plans", {
                "request_id": request.request_id,
                "query": self._public_query(request),
                "hit_record_count": plan.hit_count,
                "page_size": plan.page_size,
                "total_shards": plan.total_shards,
                "memory_limit_bytes": request.memory_limit_bytes,
                "max_inflight_shards": request.max_inflight_shards,
                "retained_shard_limit": request.retained_shard_limit,
                "registered_at": now_iso(),
            })

    @staticmethod
    def _public_query(request: QueryRequest) -> dict[str, Any]:
        return {
            "station_ids": request.station_ids,
            "channels": request.channels,
            "start_ts": request.start_ts,
            "end_ts": request.end_ts,
            "start_at": format_timestamp(request.start_ts),
            "end_at": format_timestamp(request.end_ts),
            "kinds": request.kinds,
            "page_size": request.page_size,
        }

    def run_events(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for event in events:
            results.append(self.handle_event(event))
            self.processed_events += 1
        self.finalize_accounts()
        self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(events[-1]["logical_time"] if events else 0, "FINAL"))
        return results

    def handle_event(self, event: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            event_type = event.get("type", "UNKNOWN")
            if event_type == "START":
                return self._handle_start(event)
            if event_type == "PULL":
                return self._handle_pull(event)
            if event_type == "ACK":
                return self._handle_ack(event)
            if event_type == "PAUSE":
                return self._handle_pause(event)
            if event_type == "RESUME":
                return self._handle_resume(event)
            if event_type == "DISCONNECT":
                return self._handle_disconnect(event)
            if event_type == "RECONNECT":
                return self._handle_reconnect(event)
            if event_type == "QUOTA":
                return self._handle_quota(event)
            if event_type == "DROP":
                return self._handle_drop(event)
            if event_type == "ABANDON":
                return self._handle_abandon(event)
            return {"event_id": event.get("event_id"), "type": event_type, "action": "ignored_unknown"}

    def _session(self, event: dict[str, Any], *, allow_global: bool = False) -> Session | None:
        request_id = str(event.get("request_id") or "")
        if allow_global and request_id in {"", "*", "GLOBAL", "ALL"}:
            return None
        if request_id not in self.sessions:
            raise KeyError(f"event {event.get('event_id')} references unknown request {request_id!r}")
        return self.sessions[request_id]

    def _timeline(self, session: Session, event: dict[str, Any], reason: str) -> None:
        rid = session.request.request_id
        self.ledger.append("retention_timeline", {
            "request_id": rid,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "event_type": event.get("type"),
            "reason": reason,
            "status": session.status,
            "confirmed_through": session.confirmed_through,
            "sent_through": session.sent_through,
            "retained_shards": self.accountant.request_shard_count(rid),
            "retained_bytes": self.accountant.request_bytes(rid),
            "declared_memory_limit_bytes": session.request.memory_limit_bytes,
            "cache_unacked_payloads": self.config.cache_unacked_payloads,
            "peak_retained_bytes": self.accountant.peak_by_request.get(rid, 0),
        })

    def _lifecycle(self, session: Session, event: dict[str, Any], action: str, extra: dict[str, Any] | None = None) -> None:
        row: dict[str, Any] = {
            "request_id": session.request.request_id,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "event_type": event.get("type"),
            "action": action,
            "status": session.status,
            "confirmed_through": session.confirmed_through,
            "total_shards": session.plan.total_shards,
        }
        if extra:
            row.update(extra)
        self.ledger.append("lifecycle", row)

    def _cursor(self, session: Session, event: dict[str, Any]) -> None:
        self.ledger.append("cursor_updates", {
            "request_id": session.request.request_id,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "watermark_shard_index": session.confirmed_through,
            "delivery_through_shard_index": session.sent_through,
            "acked_shard_count": len(session.acked),
        })

    def _handle_start(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        rid = session.request.request_id
        if session.status == "registered":
            session.status = "running"
            session.logical_start = int(event.get("logical_time") or 0)
            self.accountant.register(session.request.request_id)
        if session.plan.total_shards == 0 and session.status == "running":
            session.status = "completed"
            session.finish_wall = now_iso()
            self.accountant.release_request(session.request.request_id)
            self._lifecycle(session, event, "request_completed", {
                "confirmed_shards": 0,
                "produced_record_count": 0,
                "released_memory_bytes": 0,
                "released_memory_shards": 0,
            })
            self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(int(event.get("logical_time") or 0), event.get("event_id", "EMPTY_COMPLETE")))
            return {"request_id": rid, "action": "completed_empty", "total_shards": 0}
        self._lifecycle(session, event, "request_started", {
            "hit_record_count": session.plan.hit_count,
            "total_shards": session.plan.total_shards,
        })
        self._timeline(session, event, "start")
        return {"request_id": session.request.request_id, "action": "started", "total_shards": session.plan.total_shards}

    def _send_shard(
        self,
        session: Session,
        shard_index: int,
        event: dict[str, Any],
        kind: str,
        records_override: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        request = session.request
        rid = request.request_id
        if not (0 <= shard_index < session.plan.total_shards):
            raise IndexError(f"{rid} shard {shard_index} outside total {session.plan.total_shards}")
        if records_override is not None:
            records = records_override
        elif session.delivery_attempts.get(shard_index, 0) > 0 and self.artifacts.exists(rid, shard_index):
            records = read_jsonl(self.paths.shard_path(rid, shard_index))
        else:
            records = self.store.fetch_shard(request, shard_index, session.plan)
        payload = shard_payload(records)
        digest = sha256_bytes(payload)
        path = self.artifacts.write_shard(rid, shard_index, payload)
        previous_attempt = session.delivery_attempts.get(shard_index, 0)
        attempt = previous_attempt + 1
        session.delivery_attempts[shard_index] = attempt
        record_ids = [str(item.get("record_id")) for item in records]
        delivery = {
            "delivery_id": f"D-{rid}-{shard_index:05d}-A{attempt:02d}",
            "request_id": rid,
            "shard_index": shard_index,
            "attempt": attempt,
            "kind": kind,
            "connection_epoch": session.connection_epoch,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "record_count": len(records),
            "payload_bytes": len(payload),
            "sha256": digest,
            "artifact_path": str(path.relative_to(self.paths.root)),
            "first_record_id": record_ids[0] if record_ids else None,
            "last_record_id": record_ids[-1] if record_ids else None,
            "sent_at": now_iso(),
        }
        self.ledger.append("delivery_attempts", delivery)
        if previous_attempt == 0:
            self.ledger.append("shard_summaries", {
                "request_id": rid,
                "shard_index": shard_index,
                "total_shards": session.plan.total_shards,
                "record_count": len(records),
                "payload_bytes": len(payload),
                "sha256": digest,
                "artifact_path": delivery["artifact_path"],
                "first_record_id": delivery["first_record_id"],
                "last_record_id": delivery["last_record_id"],
                "created_event_id": event.get("event_id"),
            })
        session.delivered[shard_index] = delivery
        session.materialized.add(shard_index)
        session.produced_record_count += len(records) if previous_attempt == 0 else 0
        session.sent_through = max(session.sent_through, shard_index)

        cached = False
        if self.config.cache_unacked_payloads and shard_index not in session.acked:
            already_cached = shard_index in session.cache
            current_shards = self.accountant.request_shard_count(rid)
            current_bytes = self.accountant.request_bytes(rid)
            fits_count = already_cached or current_shards < request.retained_shard_limit
            fits_bytes = already_cached or current_bytes + len(payload) <= request.memory_limit_bytes
            if fits_count and fits_bytes:
                session.cache[shard_index] = payload
                self.accountant.retain(rid, shard_index, len(payload))
                cached = True
        delivery["memory_cached"] = cached
        self._timeline(session, event, f"send_{kind}")
        return delivery

    def _handle_pull(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        rid = session.request.request_id
        if session.status in TERMINAL_STATUSES:
            return {"request_id": rid, "action": "blocked_terminal", "status": session.status}
        if session.status in {"paused", "disconnected"}:
            return {"request_id": rid, "action": "blocked_" + session.status, "status": session.status}
        if session.status == "registered":
            session.status = "running"
            self.accountant.register(rid)

        requested = int(event.get("max_shards") or session.request.max_inflight_shards)
        budget = max(1, min(requested, session.request.max_inflight_shards))
        deliveries: list[dict[str, Any]] = []

        while budget > 0 and session.recovery_queue:
            shard_index = session.recovery_queue.popleft()
            if shard_index in session.acked or not (0 <= shard_index < session.plan.total_shards):
                continue
            kind = "resend" if session.delivery_attempts.get(shard_index, 0) > 0 else "recovery"
            deliveries.append(self._send_shard(session, shard_index, event, kind))
            budget -= 1

        while budget > 0:
            unacked_sent = sum(1 for index in session.delivered if index not in session.acked)
            if unacked_sent >= session.request.max_inflight_shards:
                break
            shard_index = session.next_new_index
            if shard_index >= session.plan.total_shards:
                break
            if self.request_index is not None:
                records = self.request_index.fetch_shard_records(session.request, shard_index, self.store)
                if not records:
                    break
                deliveries.append(self._send_shard(
                    session, shard_index, event, "initial", records_override=records,
                ))
            else:
                records, next_cursor = self.store.fetch_keyset_page(session.request, session.keyset_cursor)
                if not records:
                    break
                deliveries.append(self._send_shard(
                    session, shard_index, event, "initial", records_override=records,
                ))
                session.keyset_cursor = next_cursor
            session.next_new_index += 1
            budget -= 1

        self._lifecycle(session, event, "pull", {"sent_shards": len(deliveries)})
        return {
            "request_id": rid,
            "action": "pull",
            "sent": len(deliveries),
            "shard_indices": [item["shard_index"] for item in deliveries],
            "status": session.status,
            "confirmed_through": session.confirmed_through,
        }

    def _confirm_shard(self, session: Session, shard_index: int, event: dict[str, Any]) -> None:
        rid = session.request.request_id
        session.acked.add(shard_index)
        self.ledger.append("acknowledgements", {
            "request_id": rid,
            "shard_index": shard_index,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "confirmed_through": session.confirmed_through,
            "delivery_attempt": session.delivery_attempts.get(shard_index),
        })
        self.accountant.release_shard(rid, shard_index)
        session.cache.pop(shard_index, None)
        self._cursor(session, event)
        self._timeline(session, event, "ack")

    def _handle_ack(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        acknowledged: set[int] = set(session.acked)
        if event.get("ack_indices"):
            acknowledged.update(int(index) for index in event["ack_indices"])
        else:
            through = event.get("ack_through")
            if through is None and bool(event.get("cumulative", True)) and event.get("shard_index") is not None:
                through = event.get("shard_index")
            if through is not None:
                through = int(through)
                if bool(event.get("cumulative", True)):
                    acknowledged.update(range(0, min(through, session.plan.total_shards - 1) + 1))
                else:
                    acknowledged.add(through)
            elif event.get("shard_index") is not None:
                acknowledged.add(int(event["shard_index"]))
        acknowledged = {index for index in acknowledged if 0 <= index < session.plan.total_shards}

        confirmed_now: list[int] = []
        while session.confirmed_through + 1 in acknowledged:
            session.confirmed_through += 1
            shard_index = session.confirmed_through
            self._confirm_shard(session, shard_index, event)
            confirmed_now.append(shard_index)

        if session.confirmed_through >= session.plan.total_shards - 1 and session.plan.total_shards > 0:
            session.status = "completed"
            session.finish_wall = now_iso()
            released_bytes, released_shards = self.accountant.release_request(session.request.request_id)
            session.cache.clear()
            session.recovery_queue.clear()
            self._lifecycle(session, event, "request_completed", {
                "confirmed_shards": session.plan.total_shards,
                "produced_record_count": session.plan.hit_count,
                "released_memory_bytes": released_bytes,
                "released_memory_shards": released_shards,
            })
            self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(int(event.get("logical_time") or 0), event.get("event_id", "COMPLETE")))
        return {
            "request_id": session.request.request_id,
            "action": "ack",
            "confirmed_now": confirmed_now,
            "watermark": session.confirmed_through,
            "status": session.status,
        }

    def _pending_unconfirmed(self, session: Session) -> list[int]:
        return sorted(index for index in session.delivered if index not in session.acked)

    def _handle_pause(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        if session.status == "running":
            session.status = "paused"
            session.pause_count += 1
        pending = self._pending_unconfirmed(session)
        self.ledger.append("resume_points", {
            "request_id": session.request.request_id,
            "kind": "pause",
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "watermark_shard_index": session.confirmed_through,
            "next_shard_index": session.confirmed_through + 1,
            "pending_indices": pending,
        })
        self._lifecycle(session, event, "paused", {"pending_indices": pending})
        self._timeline(session, event, "pause")
        return {"request_id": session.request.request_id, "action": "paused", "pending": pending}

    def _handle_resume(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        if session.status == "paused":
            session.status = "running"
        pending = self._pending_unconfirmed(session)
        session.resume_count += 1
        self.ledger.append("resume_points", {
            "request_id": session.request.request_id,
            "kind": "pause_resume",
            "resume_seq": session.resume_count,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "watermark_shard_index": session.confirmed_through,
            "start_shard_index": session.confirmed_through + 1,
            "pending_indices": pending,
        })
        self._lifecycle(session, event, "resumed", {"start_shard": session.confirmed_through + 1})
        self._timeline(session, event, "resume")
        return {"request_id": session.request.request_id, "action": "resumed", "start_shard": session.confirmed_through + 1}

    def _handle_disconnect(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        session.status = "disconnected"
        session.connection_epoch += 1
        unconfirmed = self._pending_unconfirmed(session)
        session.pre_disconnect_unconfirmed = list(unconfirmed)
        basis = event.get("basis") or event.get("reason") or event.get("reason_code") or "link_reset_unconfirmed"
        row = {
            "request_id": session.request.request_id,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "connection_epoch": session.connection_epoch,
            "reason_code": event.get("reason_code") or "LINK_DISCONNECT",
            "reason": event.get("reason"),
            "basis": basis,
            "confirmed_through": session.confirmed_through,
            "sent_through": session.sent_through,
            "unconfirmed_indices": unconfirmed,
            "unconfirmed_count": len(unconfirmed),
            "cursor_advanced": False,
        }
        self.ledger.append("connection_ledger", row)
        self.ledger.append("resume_points", {
            "request_id": session.request.request_id,
            "kind": "connection_disconnect",
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "connection_epoch": session.connection_epoch,
            "watermark_shard_index": session.confirmed_through,
            "resume_from_shard_index": session.confirmed_through + 1,
            "unconfirmed_indices": unconfirmed,
        })
        self._lifecycle(session, event, "disconnected", {"unconfirmed_count": len(unconfirmed)})
        self._timeline(session, event, "disconnect")
        return {"request_id": session.request.request_id, "action": "disconnected", "unconfirmed": unconfirmed}

    def _handle_reconnect(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        session.status = "running"
        session.resume_count += 1
        frozen = list(session.pre_disconnect_unconfirmed or self._pending_unconfirmed(session))
        resend = [index for index in frozen if index > session.confirmed_through and index not in session.acked]
        session.recovery_queue = deque(resend)
        row = {
            "request_id": session.request.request_id,
            "kind": "connection_resume",
            "resume_seq": session.resume_count,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "connection_epoch": session.connection_epoch,
            "watermark_shard_index": session.confirmed_through,
            "start_shard_index": session.confirmed_through + 1,
            "resume_from_shard_index": session.confirmed_through + 1,
            "resend_indices": resend,
            "resend_count": len(resend),
            "pre_disconnect_unconfirmed_indices": frozen,
            "basis": event.get("basis") or event.get("reason") or "connection_reestablished",
        }
        self.ledger.append("resume_points", row)
        self._lifecycle(session, event, "reconnected", {"resend_indices": resend})
        self._timeline(session, event, "reconnect")
        self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(int(event.get("logical_time") or 0), event.get("event_id", "RECONNECT")))
        return {"request_id": session.request.request_id, "action": "reconnected", "resend": resend}

    def _record_drop(
        self,
        session: Session,
        shard_index: int,
        event: dict[str, Any],
        *,
        drop_kind: str,
        reason_code: str,
        rule_id: str,
        basis: str,
        decision_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rid = session.request.request_id
        if self.config.strict_drop_basis and not str(basis or "").strip():
            raise ValueError(f"drop without adjudication basis: request={rid} shard={shard_index} event={event.get('event_id')}")
        decision = decision_id or f"DEC-{event.get('event_id') or 'AUTO'}-{rid}-{shard_index:05d}"
        latest_delivery = session.delivered.get(shard_index, {})
        payload_bytes = len(session.cache.get(shard_index, b"")) or int(latest_delivery.get("payload_bytes") or 0)
        digest = latest_delivery.get("sha256")
        if digest is None and self.artifacts.exists(rid, shard_index):
            digest = sha256_bytes(self.artifacts.read_shard(rid, shard_index))
        row = {
            "decision_id": decision,
            "request_id": rid,
            "shard_index": shard_index,
            "logical_time": int(event.get("logical_time") or 0),
            "event_id": event.get("event_id"),
            "drop_kind": drop_kind,
            "reason_code": reason_code,
            "rule_id": rule_id,
            "basis": basis,
            "authorized_by": event.get("raw", {}).get("authorized_by") if isinstance(event.get("raw"), dict) else None,
            "payload_bytes": payload_bytes,
            "content_sha256": digest,
            "record_count": latest_delivery.get("record_count"),
            "artifact_path": latest_delivery.get("artifact_path") or (str(self.paths.shard_path(rid, shard_index).relative_to(self.paths.root)) if self.artifacts.exists(rid, shard_index) else None),
            "equivalent_recovery": "re-render immutable SQLite snapshot or read canonical shard artifact",
            "reissued_after_resume": False,
            "detail": detail or {},
        }
        self.ledger.append("drop_decisions", row)
        session.dropped[shard_index] = row
        session.drop_count += 1
        session.cache.pop(shard_index, None)
        self.accountant.release_shard(rid, shard_index)
        if shard_index not in session.acked and shard_index not in session.recovery_queue:
            session.recovery_queue.append(shard_index)
        self._timeline(session, event, f"drop_{reason_code}")
        return row

    def _evict_request_to_cap(self, session: Session, event: dict[str, Any], cap_bytes: int, reason_code: str, rule_id: str) -> list[dict[str, Any]]:
        drops: list[dict[str, Any]] = []
        while self.accountant.request_bytes(session.request.request_id) > cap_bytes:
            candidates = self.accountant.eviction_order(session.request.request_id)
            if not candidates:
                break
            shard_index = candidates[0]
            drops.append(self._record_drop(
                session, shard_index, event,
                drop_kind="memory_quota_eviction",
                reason_code=reason_code,
                rule_id=rule_id,
                basis=event.get("basis") or event.get("reason") or f"{rule_id}: retained bytes exceed declared cap {cap_bytes}",
                detail={"cap_bytes": cap_bytes, "before_request_bytes": self.accountant.request_bytes(session.request.request_id)},
            ))
        return drops

    def _handle_quota(self, event: dict[str, Any]) -> dict[str, Any]:
        request_id = str(event.get("request_id") or "")
        global_limit = event.get("global_memory_limit_bytes")
        targets: list[Session]
        if global_limit is not None or request_id in {"", "*", "GLOBAL", "ALL"}:
            targets = list(self.sessions.values())
        else:
            session = self._session(event)
            assert session is not None
            targets = [session]

        all_drops: list[dict[str, Any]] = []
        before_global = self.accountant.global_bytes()
        for session in targets:
            new_cap = event.get("memory_limit_bytes")
            if new_cap is not None and request_id == session.request.request_id:
                session.request.memory_limit_bytes = int(new_cap)
                self.accountant.update_cap(session.request.request_id, int(new_cap))
            cap = session.request.memory_limit_bytes
            all_drops.extend(self._evict_request_to_cap(
                session, event, cap,
                reason_code=str(event.get("reason_code") or "QUOTA_TIGHTEN"),
                rule_id="R-RETENTION-CAP-01",
            ))
        if global_limit is not None:
            self.accountant.global_limit = int(global_limit)
            while self.accountant.global_bytes() > int(global_limit):
                candidates = [(rid, idx, size) for (rid, idx), size in self.accountant._shard_bytes.items()]
                if not candidates:
                    break
                rid, idx, _ = max(candidates, key=lambda item: item[2])
                all_drops.append(self._record_drop(
                    self.sessions[rid], idx, event,
                    drop_kind="global_quota_eviction",
                    reason_code="GLOBAL_QUOTA_TIGHTEN",
                    rule_id="R-GLOBAL-RETENTION-01",
                    basis=event.get("basis") or event.get("reason") or f"global retained bytes exceed {global_limit}",
                    detail={"global_limit_bytes": int(global_limit)},
                ))
        quota_row = {
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "scope": event.get("scope") or ("global" if global_limit is not None or request_id in {"", "*", "GLOBAL", "ALL"} else "request"),
            "request_id": request_id or None,
            "new_request_memory_limit_bytes": event.get("memory_limit_bytes"),
            "new_global_memory_limit_bytes": global_limit,
            "before_global_retained_bytes": before_global,
            "after_global_retained_bytes": self.accountant.global_bytes(),
            "drop_count": len(all_drops),
            "decision_ids": [row["decision_id"] for row in all_drops],
            "basis": event.get("basis") or event.get("reason") or event.get("reason_code") or "quota change event",
        }
        self.ledger.append("quota_events", quota_row)
        self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(int(event.get("logical_time") or 0), event.get("event_id", "QUOTA")))
        for session in targets:
            self._timeline(session, event, "quota_tighten")
        return {"action": "quota", "drops": len(all_drops), "decision_ids": quota_row["decision_ids"], "global_bytes": self.accountant.global_bytes()}

    def _handle_drop(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        shard_index = event.get("shard_index")
        if shard_index is None:
            raw_indices = event.get("raw", {}).get("shard_indices") if isinstance(event.get("raw"), dict) else None
            if isinstance(raw_indices, list) and raw_indices:
                shard_index = int(raw_indices[0])
        if shard_index is None:
            raise ValueError(f"DROP event {event.get('event_id')} missing shard_index")
        basis = str(event.get("basis") or event.get("reason") or "").strip()
        if self.config.strict_drop_basis and not basis and not event.get("decision_id"):
            raise ValueError(f"DROP event {event.get('event_id')} lacks basis/decision_id")
        row = self._record_drop(
            session, int(shard_index), event,
            drop_kind=str(event.get("raw", {}).get("drop_kind") if isinstance(event.get("raw"), dict) else None) or "explicit_drop",
            reason_code=str(event.get("reason_code") or "EXPLICIT_DROP"),
            rule_id=str(event.get("rule_id") or "R-ADJUDICATED-DROP-01"),
            basis=basis or f"decision {event.get('decision_id')}",
            decision_id=event.get("decision_id"),
        )
        return {"request_id": session.request.request_id, "action": "drop", "drop": row}

    def _handle_abandon(self, event: dict[str, Any]) -> dict[str, Any]:
        session = self._session(event)
        assert session is not None
        rid = session.request.request_id
        session.status = "abandoned"
        session.finish_wall = now_iso()
        produced_record_count = session.produced_record_count
        bytes_released, shards_released = self.accountant.release_request(rid)
        session.cache.clear()
        session.recovery_queue.clear()
        row = {
            "request_id": rid,
            "event_id": event.get("event_id"),
            "logical_time": int(event.get("logical_time") or 0),
            "status": "abandoned",
            "reason_code": event.get("reason_code") or "ANALYST_ABANDON",
            "reason": event.get("reason"),
            "planned_shard_count": session.plan.total_shards,
            "produced_shard_count": len(session.materialized),
            "delivered_attempt_shard_count": len(session.delivered),
            "acked_shard_count": len(session.acked),
            "produced_record_count": produced_record_count,
            "consumed_record_count": session.plan.hit_count,
            "hit_record_count_from_snapshot": session.plan.hit_count,
            "cursor_watermark_shard_index": session.confirmed_through,
            "released_memory_bytes": bytes_released,
            "released_memory_shards": shards_released,
            "active_account_released": True,
            "drop_count": session.drop_count,
            "resume_count": session.resume_count,
            "finished_at": session.finish_wall,
        }
        self.ledger.append("abandonments", row)
        self._lifecycle(session, event, "abandoned", {
            "produced_shard_count": row["produced_shard_count"],
            "produced_record_count": produced_record_count,
            "consumed_record_count": session.plan.hit_count,
            "released_memory_bytes": bytes_released,
        })
        self._timeline(session, event, "abandon_release")
        self.ledger.append("occupancy_snapshots", self.accountant.occupancy_row(int(event.get("logical_time") or 0), event.get("event_id", "ABANDON")))
        return row

    def finalize_accounts(self) -> None:
        for session in self.sessions.values():
            rid = session.request.request_id
            unique_delivered = len(session.delivered)
            self.ledger.append("request_accounts", {
                "request_id": rid,
                "status": session.status,
                "station_ids": session.request.station_ids,
                "channels": session.request.channels,
                "start_ts": session.request.start_ts,
                "end_ts": session.request.end_ts,
                "kinds": session.request.kinds,
                "page_size": session.request.page_size,
                "memory_limit_bytes": session.request.memory_limit_bytes,
                "max_inflight_shards": session.request.max_inflight_shards,
                "retained_shard_limit": session.request.retained_shard_limit,
                "hit_record_count": session.plan.hit_count,
                "total_shards": session.plan.total_shards,
                "produced_shard_count": len(session.materialized),
                "produced_record_count": session.produced_record_count,
                "unique_delivered_shard_count": unique_delivered,
                "acknowledged_shard_count": len(session.acked),
                "final_watermark_shard_index": session.confirmed_through,
                "highest_sent_shard_index": session.sent_through,
                "drop_count": session.drop_count,
                "resume_count": session.resume_count,
                "connection_epoch": session.connection_epoch,
                "peak_retained_bytes": self.accountant.peak_by_request.get(rid, 0),
                "final_retained_bytes": self.accountant.request_bytes(rid),
                "final_retained_shards": self.accountant.request_shard_count(rid),
                "started_at": session.start_wall,
                "finished_at": session.finish_wall,
            })
