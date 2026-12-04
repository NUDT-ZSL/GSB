"""Deterministic in-memory gate resource lock manager.

Every lock acquired by the dispatcher transaction records the savepoint that
was active at acquisition (``owner_sp``). A savepoint rollback releases only
locks owned by that savepoint and its descendants in the savepoint tree;
locks owned by ancestor/outer savepoints or already-completed sibling
savepoints are retained.

Other sessions (concurrent lock requests from ``concurrent_locks.json``) are
simulated as external holders/waiters. Incompatible requests on a resource
queue FIFO and are granted when the conflicting transaction lock is released.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .canonical import canonical_json


def resource_key(step: dict[str, Any]) -> str:
    explicit = step.get("resource")
    if explicit:
        return str(explicit)
    scope = str(step.get("scope", "resource"))
    table = str(step.get("table", ""))
    key = step.get("key")
    if key is None:
        return f"{scope}:{table}"
    if isinstance(key, (list, tuple)):
        key_repr = ",".join(str(item) for item in key)
    else:
        key_repr = str(key)
    return f"{scope}:{table}:{key_repr}"


def modes_compatible(mode_left: str, mode_right: str) -> bool:
    return mode_left == "S" and mode_right == "S"


@dataclass
class OurLock:
    lock_id: str
    resource: str
    mode: str
    acquired_offset: int
    acquired_step_id: str
    owner_sp: str | None
    owner_instance: str | None
    owner_team: str | None
    sequence: int
    disposition: str = "HELD"  # HELD / RELEASED_BY_ROLLBACK / RELEASED_AT_COMMIT / RELEASED_FULL_ROLLBACK / RELEASED_EXPLICIT
    released_at: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lock_id": self.lock_id,
            "resource_key": self.resource,
            "mode": self.mode,
            "acquired_offset": self.acquired_offset,
            "acquired_step_id": self.acquired_step_id,
            "owner_savepoint": self.owner_sp,
            "owner_instance": self.owner_instance,
            "owner_team": self.owner_team,
            "sequence": self.sequence,
            "disposition": self.disposition,
        }


@dataclass
class ExternalRequest:
    request_id: str
    session: str
    resource: str
    mode: str
    after_step: str
    status: str = "WAITING"  # WAITING / GRANTED / RELEASED
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    granted_event: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "session": self.session,
            "resource_key": self.resource,
            "mode": self.mode,
            "after_step": self.after_step,
            "status": self.status,
            "conflicts": self.conflicts,
            "granted_event": self.granted_event,
        }


class LockManager:
    def __init__(self, transaction_owner: str) -> None:
        self.tx_owner = transaction_owner
        self.our_locks: dict[str, OurLock] = {}
        self._resource_to_lock: dict[str, str] = {}
        self.external_held: dict[tuple[str, str], dict[str, Any]] = {}
        self.waiting: list[ExternalRequest] = []
        self.events: list[dict[str, Any]] = []
        self._sequence = 0
        self._external_sequence = 0

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    # ------------------------------------------------------------------
    # Transaction-side locks
    # ------------------------------------------------------------------

    def acquire_our_lock(self, step: dict[str, Any], offset: int, frame: dict[str, Any] | None) -> OurLock:
        lock_id = str(step.get("lock_id") or f"LK-AUTO-{offset:03d}")
        resource = resource_key(step)
        mode = str(step.get("mode", "X")).upper()
        if mode not in ("S", "X"):
            raise ValueError(f"unsupported lock mode {mode!r}")

        existing_id = self._resource_to_lock.get(resource)
        if existing_id and existing_id in self.our_locks:
            existing = self.our_locks[existing_id]
            if existing.disposition == "HELD":
                self.events.append(
                    {
                        "event": "ACQUIRE_REENTRANT",
                        "lock_id": lock_id,
                        "resource_key": resource,
                        "mode": mode,
                        "step_id": step.get("id"),
                        "offset": offset,
                        "owner_savepoint": existing.owner_sp,
                        "note": "same transaction already holds this resource lock",
                    }
                )
                return existing

        lock = OurLock(
            lock_id=lock_id,
            resource=resource,
            mode=mode,
            acquired_offset=offset,
            acquired_step_id=str(step.get("id")),
            owner_sp=frame["name"] if frame else None,
            owner_instance=frame["instance"] if frame else None,
            owner_team=frame.get("team") if frame else None,
            sequence=self._next_sequence(),
        )
        self.our_locks[lock_id] = lock
        self._resource_to_lock[resource] = lock_id
        self.events.append(
            {
                "event": "ACQUIRE",
                "owner": self.tx_owner,
                **lock.to_dict(),
            }
        )
        return lock

    def held_our_locks(self) -> list[OurLock]:
        return [lock for lock in self.our_locks.values() if lock.disposition == "HELD"]

    def held_our_records(self) -> list[dict[str, Any]]:
        return [lock.to_dict() for lock in sorted(
            self.held_our_locks(), key=lambda item: (item.acquired_offset, item.lock_id)
        )]

    def all_lock_records(self) -> list[dict[str, Any]]:
        return [
            lock.to_dict()
            for lock in sorted(self.our_locks.values(), key=lambda item: item.sequence)
        ]

    def conflicts_for(self, resource: str, mode: str, *, ignore_owner: str | None = None) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        for lock in self.held_our_locks():
            if lock.resource != resource:
                continue
            if not modes_compatible(mode, lock.mode):
                conflicts.append(
                    {
                        "holder": self.tx_owner,
                        "lock_id": lock.lock_id,
                        "resource_key": lock.resource,
                        "held_mode": lock.mode,
                        "requested_mode": mode,
                        "owner_savepoint": lock.owner_sp,
                        "owner_team": lock.owner_team,
                    }
                )
        for (session, res), ext in self.external_held.items():
            if res != resource or session == ignore_owner:
                continue
            if not modes_compatible(mode, str(ext["mode"])):
                conflicts.append(
                    {
                        "holder": session,
                        "lock_id": ext.get("lock_id"),
                        "resource_key": resource,
                        "held_mode": ext["mode"],
                        "requested_mode": mode,
                        "owner_savepoint": None,
                        "owner_team": None,
                    }
                )
        return sorted(conflicts, key=lambda item: (str(item["holder"]), str(item["lock_id"])))

    def release_for_savepoint(
        self,
        owner_names: set[str],
        *,
        rollback_seq: int,
        target_savepoint: str,
        step_id: str,
        offset: int,
    ) -> dict[str, Any]:
        """Release held locks owned by ``owner_names`` (target + descendants)."""
        released: list[dict[str, Any]] = []
        for lock in self.held_our_locks():
            if lock.owner_sp is not None and lock.owner_sp in owner_names:
                lock.disposition = "RELEASED_BY_ROLLBACK"
                lock.released_at = {
                    "rollback_seq": rollback_seq,
                    "target_savepoint": target_savepoint,
                    "step_id": step_id,
                    "offset": offset,
                }
                record = lock.to_dict()
                released.append(record)
                self.events.append(
                    {
                        "event": "RELEASE_BY_ROLLBACK",
                        "owner": self.tx_owner,
                        "rollback_seq": rollback_seq,
                        "target_savepoint": target_savepoint,
                        "step_id": step_id,
                        "offset": offset,
                        **record,
                    }
                )
        granted = self._pump_waiting(
            reason=f"rollback_{rollback_seq}_release",
            released_lock_ids=[item["lock_id"] for item in released],
        )
        retained = self.held_our_records()
        return {
            "released": sorted(released, key=lambda item: item["acquired_offset"]),
            "retained": retained,
            "queue_granted": granted,
            "still_waiting": [item.to_dict() for item in self.waiting if item.status == "WAITING"],
        }

    def release_all(self, *, reason: str, step_id: str | None = None, offset: int | None = None) -> list[dict[str, Any]]:
        released = []
        disposition = (
            "RELEASED_AT_COMMIT"
            if reason == "COMMIT"
            else "RELEASED_FULL_ROLLBACK"
        )
        for lock in self.held_our_locks():
            lock.disposition = disposition
            lock.released_at = {"reason": reason, "step_id": step_id, "offset": offset}
            released.append(lock.to_dict())
            self.events.append(
                {
                    "event": "RELEASE_ALL",
                    "owner": self.tx_owner,
                    "reason": reason,
                    "step_id": step_id,
                    "offset": offset,
                    **lock.to_dict(),
                }
            )
        return sorted(released, key=lambda item: item["acquired_offset"])

    def release_explicit(self, lock_id: str, *, step_id: str) -> dict[str, Any] | None:
        lock = self.our_locks.get(lock_id)
        if lock is None or lock.disposition != "HELD":
            return None
        lock.disposition = "RELEASED_EXPLICIT"
        lock.released_at = {"reason": "EXPLICIT_RELEASE_LOCK", "step_id": step_id}
        record = lock.to_dict()
        self.events.append({"event": "RELEASE_EXPLICIT", "owner": self.tx_owner, "step_id": step_id, **record})
        self._pump_waiting(reason=f"explicit_{step_id}", released_lock_ids=[lock_id])
        return record

    # ------------------------------------------------------------------
    # External sessions
    # ------------------------------------------------------------------

    def external_request(self, action: dict[str, Any]) -> dict[str, Any]:
        self._external_sequence += 1
        request_id = str(action.get("id") or f"EXT-REQ-{self._external_sequence:03d}")
        session = str(action["session"])
        resource = str(action["resource"])
        mode = str(action.get("mode", "X")).upper()
        after_step = str(action.get("after_step", ""))
        lock_id = str(action.get("lock_id") or f"EXT-LK-{self._external_sequence:03d}")
        conflicts = self.conflicts_for(resource, mode)
        request = ExternalRequest(
            request_id=request_id,
            session=session,
            resource=resource,
            mode=mode,
            after_step=after_step,
            conflicts=conflicts,
        )
        if conflicts:
            self.waiting.append(request)
            self.events.append(
                {
                    "event": "EXTERNAL_REQUEST_WAITING",
                    "request_id": request_id,
                    "session": session,
                    "lock_id": lock_id,
                    "resource_key": resource,
                    "mode": mode,
                    "after_step": after_step,
                    "conflicts": conflicts,
                }
            )
            return request.to_dict()
        self._grant_external(request, lock_id, granted_after=None)
        return request.to_dict()

    def external_release(self, action: dict[str, Any]) -> dict[str, Any]:
        session = str(action["session"])
        resource = str(action["resource"])
        key = (session, resource)
        removed = self.external_held.pop(key, None)
        event = {
            "event": "EXTERNAL_RELEASE",
            "session": session,
            "resource_key": resource,
            "after_step": action.get("after_step"),
            "removed": removed,
        }
        self.events.append(event)
        granted = self._pump_waiting(
            reason=f"external_release_{action.get('after_step')}",
            released_lock_ids=[removed.get("lock_id") if removed else None],
        )
        event["queue_granted"] = granted
        return event

    def _grant_external(
        self, request: ExternalRequest, lock_id: str, *, granted_after: list[str] | None
    ) -> None:
        self.external_held[(request.session, request.resource)] = {
            "lock_id": lock_id,
            "session": request.session,
            "resource_key": request.resource,
            "mode": request.mode,
        }
        request.status = "GRANTED"
        request.conflicts = []
        grant_event = {
            "event": "EXTERNAL_REQUEST_GRANTED",
            "request_id": request.request_id,
            "session": request.session,
            "lock_id": lock_id,
            "resource_key": request.resource,
            "mode": request.mode,
            "after_step": request.after_step,
            "granted_after_released_locks": granted_after or [],
        }
        request.granted_event = grant_event
        self.events.append(grant_event)

    def _pump_waiting(self, *, reason: str, released_lock_ids: list[Any]) -> list[dict[str, Any]]:
        granted: list[dict[str, Any]] = []
        still_waiting: list[ExternalRequest] = []
        for request in self.waiting:
            if request.status != "WAITING":
                continue
            conflicts = self.conflicts_for(request.resource, request.mode)
            if conflicts:
                request.conflicts = conflicts
                still_waiting.append(request)
                continue
            lock_id = f"{request.request_id}-LK"
            self._grant_external(
                request, lock_id, granted_after=[str(item) for item in released_lock_ids if item]
            )
            granted.append(request.granted_event or {})
        self.waiting = still_waiting
        if granted:
            self.events.append(
                {
                    "event": "QUEUE_PUMP",
                    "reason": reason,
                    "released_lock_ids": [str(item) for item in released_lock_ids if item],
                    "granted_requests": [item["request_id"] for item in granted],
                }
            )
        return granted

    def unresolved_conflicts(self) -> list[dict[str, Any]]:
        """Waiting requests that still conflict with currently held locks."""
        result: list[dict[str, Any]] = []
        for request in self.waiting:
            if request.status != "WAITING":
                continue
            conflicts = self.conflicts_for(request.resource, request.mode)
            if conflicts:
                result.append(
                    {
                        "request_id": request.request_id,
                        "session": request.session,
                        "resource_key": request.resource,
                        "requested_mode": request.mode,
                        "after_step": request.after_step,
                        "conflicts": conflicts,
                    }
                )
        return result

    def snapshot(self) -> dict[str, Any]:
        return {
            "transaction_owner": self.tx_owner,
            "our_locks": self.all_lock_records(),
            "held_our_locks": self.held_our_records(),
            "external_holders": [
                {"session": session, **record}
                for (session, _resource), record in sorted(self.external_held.items())
            ],
            "waiting": [item.to_dict() for item in self.waiting],
            "events": list(self.events),
        }


def canonical_lock_list(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (canonical_json(item) for item in records),
        key=lambda text: text,
    )
