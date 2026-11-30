"""Deterministic in-memory row/table lock arbitrator."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import LOCK_CONFLICT, LOCK_NOT_HELD, LockError
from .snapshots import canonical_json, json_safe

VALID_MODES = {"S", "X"}


def normalize_key(key: Any) -> str | None:
    if key is None:
        return None
    if isinstance(key, (list, tuple)):
        values = list(key)
    else:
        values = [key]
    if not values:
        return None
    return canonical_json([json_safe(value) for value in values])


def unlock_key(key: str | None) -> list[Any]:
    if key is None:
        return []
    return list(__import__("json").loads(key))


@dataclass
class Lock:
    owner: str
    table: str
    key: str | None
    mode: str
    sequence: int
    acquired_step: str | None
    request_id: str | None = None

    @property
    def resource(self) -> str:
        if self.key is None:
            return f"table:{self.table}"
        return f"row:{self.table}:{self.key}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "resource": self.resource,
            "scope": "table" if self.key is None else "row",
            "table": self.table,
            "key": unlock_key(self.key),
            "mode": self.mode,
            "sequence": self.sequence,
            "acquired_step": self.acquired_step,
            "request_id": self.request_id,
        }


def _modes_compatible(left: str, right: str) -> bool:
    return left == "S" and right == "S"


def locks_compatible(left: Lock, right: Lock) -> bool:
    """Fixed compatibility rule.

    * S/S are compatible at the same scope.
    * X conflicts with every lock on the same row or table.
    * A table S lock is compatible with row S locks on that table only.
    * Row locks on different rows are independent.
    """

    if left.table != right.table:
        return True
    if left.key is not None and right.key is not None:
        if left.key != right.key:
            return True
        return _modes_compatible(left.mode, right.mode)
    if left.key is None and right.key is None:
        return _modes_compatible(left.mode, right.mode)
    table_lock = left if left.key is None else right
    row_lock = right if left.key is None else left
    if table_lock.mode == "X":
        return False
    return row_lock.mode == "S"


class LockManager:
    """Tracks holders, denied requests and savepoint lock snapshots."""

    def __init__(self, transaction_owner: str, *, retry_denied_on_release: bool = True):
        self.transaction_owner = transaction_owner
        self.retry_denied_on_release = retry_denied_on_release
        self._held: dict[str, dict[str, Lock]] = {}
        self._pending: list[dict[str, Any]] = []
        self._sequence = 0
        self.events: list[dict[str, Any]] = []

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def _held_for(self, owner: str) -> dict[str, Lock]:
        return self._held.setdefault(owner, {})

    def _record_owner_state(self, event: str, owner: str, **extra: Any) -> None:
        self.events.append(
            {
                "event": event,
                "owner": owner,
                "held": self.owner_state(owner),
                "all_holders": self.all_holders(),
                **extra,
            }
        )

    def owner_state(self, owner: str) -> list[dict[str, Any]]:
        return [
            lock.to_dict()
            for lock in sorted(
                self._held_for(owner).values(),
                key=lambda item: (item.table, item.key or "", item.mode),
            )
        ]

    def all_holders(self) -> dict[str, list[dict[str, Any]]]:
        return {
            owner: self.owner_state(owner)
            for owner in sorted(self._held)
            if self._held[owner]
        }

    def snapshot_owner(self, owner: str) -> dict[str, dict[str, Any]]:
        return {
            resource: lock.to_dict()
            for resource, lock in self._held_for(owner).items()
        }

    @staticmethod
    def _from_snapshot(owner: str, payload: dict[str, Any]) -> Lock:
        return Lock(
            owner=owner,
            table=payload["table"],
            key=normalize_key(payload.get("key")),
            mode=payload["mode"],
            sequence=int(payload.get("sequence", 0)),
            acquired_step=payload.get("acquired_step"),
            request_id=payload.get("request_id"),
        )

    def conflicts(
        self,
        *,
        owner: str,
        table: str,
        key: str | None,
        mode: str,
    ) -> list[dict[str, Any]]:
        candidate = Lock(owner, table, key, mode, 0, None)
        conflicts: list[dict[str, Any]] = []
        for other_owner, locks in self._held.items():
            if other_owner == owner:
                continue
            for lock in locks.values():
                if not locks_compatible(candidate, lock):
                    conflicts.append(lock.to_dict())
        return sorted(conflicts, key=lambda item: (item["owner"], item["resource"]))

    def try_acquire(
        self,
        owner: str,
        table: str,
        key: Any,
        mode: str,
        *,
        step_id: str | None,
        request_id: str | None = None,
        enforce: bool = True,
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise LockError(
                LOCK_CONFLICT,
                f"unsupported lock mode: {mode}",
                step_id=step_id,
                recoverable=True,
            )
        normalized_key = normalize_key(key)
        resource = (
            f"table:{table}"
            if normalized_key is None
            else f"row:{table}:{normalized_key}"
        )
        held = self._held_for(owner)
        previous = held.get(resource)
        if previous is not None and previous.mode == "X":
            return {
                "granted": True,
                "resource": resource,
                "mode": "X",
                "previous_mode": "X",
                "conflicts": [],
                "changed": False,
            }
        if previous is not None and previous.mode == "S" and mode == "S":
            return {
                "granted": True,
                "resource": resource,
                "mode": "S",
                "previous_mode": "S",
                "conflicts": [],
                "changed": False,
            }

        conflicts = self.conflicts(
            owner=owner, table=table, key=normalized_key, mode=mode
        )
        if conflicts:
            result = {
                "granted": False,
                "resource": resource,
                "mode": mode,
                "previous_mode": previous.mode if previous else None,
                "conflicts": conflicts,
                "changed": False,
            }
            if enforce:
                raise LockError(
                    LOCK_CONFLICT,
                    f"{owner} cannot acquire {mode} lock on {resource}",
                    step_id=step_id,
                    details={"lock": result},
                    recoverable=True,
                )
            return result

        lock = Lock(
            owner=owner,
            table=table,
            key=normalized_key,
            mode=mode,
            sequence=self._next_sequence(),
            acquired_step=step_id,
            request_id=request_id,
        )
        held[resource] = lock
        self._record_owner_state(
            "ACQUIRE" if previous is None else "UPGRADE",
            owner,
            lock=lock.to_dict(),
            previous_mode=previous.mode if previous else None,
        )
        return {
            "granted": True,
            "resource": resource,
            "mode": mode,
            "previous_mode": previous.mode if previous else None,
            "conflicts": [],
            "changed": True,
        }

    def request_external(
        self,
        *,
        owner: str,
        table: str,
        key: Any,
        mode: str,
        step_id: str | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        result = self.try_acquire(
            owner,
            table,
            key,
            mode,
            step_id=step_id,
            request_id=request_id,
            enforce=False,
        )
        if not result["granted"]:
            self._pending.append(
                {
                    "owner": owner,
                    "table": table,
                    "key": normalize_key(key),
                    "mode": mode,
                    "step_id": step_id,
                    "request_id": request_id,
                }
            )
            self.events.append(
                {
                    "event": "DENY",
                    "owner": owner,
                    "request_id": request_id,
                    "requested": result,
                    "pending_count": len(self._pending),
                    "all_holders": self.all_holders(),
                }
            )
        else:
            self.events.append(
                {
                    "event": "EXTERNAL_GRANT",
                    "owner": owner,
                    "request_id": request_id,
                    "lock": result,
                    "all_holders": self.all_holders(),
                }
            )
        return result

    def release(
        self,
        owner: str,
        *,
        table: str | None = None,
        key: Any = None,
        resource: str | None = None,
        step_id: str | None = None,
        reason: str = "EXPLICIT",
    ) -> list[dict[str, Any]]:
        held = self._held_for(owner)
        if resource is not None:
            resources = [resource]
        elif table is not None:
            normalized_key = normalize_key(key)
            if normalized_key is None and key is not None:
                resources = []
            else:
                resources = [
                    f"table:{table}" if normalized_key is None else f"row:{table}:{normalized_key}"
                ]
        else:
            resources = list(held)
        released = []
        for item in resources:
            lock = held.pop(item, None)
            if lock is not None:
                released.append(lock.to_dict())
        if not released and resource is not None:
            raise LockError(
                LOCK_NOT_HELD,
                f"{owner} does not hold {resource}",
                step_id=step_id,
            )
        if released:
            self._record_owner_state(
                "RELEASE",
                owner,
                released=released,
                reason=reason,
                step_id=step_id,
            )
        self.retry_pending(step_id=step_id, reason=reason)
        return released

    def release_owner(
        self,
        owner: str,
        *,
        step_id: str | None,
        reason: str,
    ) -> list[dict[str, Any]]:
        return self.release(owner, step_id=step_id, reason=reason)

    def restore_owner(
        self,
        owner: str,
        snapshot: dict[str, dict[str, Any]],
        *,
        step_id: str | None,
    ) -> dict[str, Any]:
        """Restore the transaction lock set captured by a savepoint.

        External grants that conflict with the restored savepoint locks are
        revoked so the recorded savepoint lock set remains an invariant.
        """

        before = self.snapshot_owner(owner)
        before_keys = set(before)
        target_keys = set(snapshot)

        released = []
        held = self._held_for(owner)
        for resource in sorted(before_keys - target_keys):
            released.append(held.pop(resource).to_dict())

        downgraded = []
        for resource in sorted(before_keys & target_keys):
            old_lock = held[resource]
            wanted = self._from_snapshot(owner, snapshot[resource])
            if old_lock.mode != wanted.mode:
                held[resource] = wanted
                downgraded.append(
                    {"resource": resource, "before": old_lock.mode, "after": wanted.mode}
                )

        revoked_external: list[dict[str, Any]] = []
        restored = []
        for resource in sorted(target_keys):
            wanted = self._from_snapshot(owner, snapshot[resource])
            conflicts = self.conflicts(
                owner=owner,
                table=wanted.table,
                key=wanted.key,
                mode=wanted.mode,
            )
            for conflict in conflicts:
                conflict_owner = conflict["owner"]
                other_held = self._held_for(conflict_owner)
                removed = other_held.pop(conflict["resource"], None)
                if removed is not None:
                    revoked_external.append(
                        {"owner": conflict_owner, "lock": removed.to_dict()}
                    )
            if resource not in held:
                held[resource] = wanted
                restored.append(wanted.to_dict())

        if released or downgraded or restored or revoked_external:
            self._record_owner_state(
                "RESTORE",
                owner,
                released=released,
                downgraded=downgraded,
                restored=restored,
                revoked_external=revoked_external,
                step_id=step_id,
            )
        self.retry_pending(step_id=step_id, reason="SAVEPOINT_RESTORE")
        return {
            "released": released,
            "downgraded": downgraded,
            "restored": restored,
            "revoked_external": revoked_external,
            "before": before,
            "after": self.snapshot_owner(owner),
        }

    def retry_pending(self, *, step_id: str | None, reason: str) -> list[dict[str, Any]]:
        if not self.retry_denied_on_release or not self._pending:
            return []
        granted: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for request in self._pending:
            result = self.try_acquire(
                request["owner"],
                request["table"],
                unlock_key(request["key"]),
                request["mode"],
                step_id=request["step_id"],
                request_id=request["request_id"],
                enforce=False,
            )
            if result["granted"]:
                granted.append(
                    {
                        **request,
                        "key": unlock_key(request["key"]),
                        "lock": result,
                    }
                )
                self.events.append(
                    {
                        "event": "RETRY_GRANT",
                        "owner": request["owner"],
                        "request_id": request["request_id"],
                        "reason": reason,
                        "step_id": step_id,
                        "lock": result,
                        "all_holders": self.all_holders(),
                    }
                )
            else:
                remaining.append(request)
        self._pending = remaining
        return granted

    def pending_requests(self) -> list[dict[str, Any]]:
        return deepcopy(self._pending)

    def final_state(self) -> dict[str, Any]:
        return {
            "transaction_owner": self.transaction_owner,
            "transaction_locks": self.owner_state(self.transaction_owner),
            "holders": self.all_holders(),
            "pending": deepcopy(self._pending),
            "events": deepcopy(self.events),
        }
