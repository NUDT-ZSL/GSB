"""Deterministic staging, promotion, eviction and policy-switch engine."""

from __future__ import annotations

from typing import Any, Callable

from . import __version__


class EngineError(RuntimeError):
    """Raised when an internal or persisted state invariant is violated."""


def build_steps(
    policy_model: dict[str, Any], message_model: dict[str, Any]
) -> list[dict[str, Any]]:
    """Build the replay plan.

    At one logical instant the phase order is: policy switches, one expiration
    scan, then application/completion messages ordered by sequence and event id.
    """

    switches_by_time: dict[int, list[dict[str, Any]]] = {}
    messages_by_time: dict[int, list[dict[str, Any]]] = {}
    for switch in policy_model["switches"]:
        switches_by_time.setdefault(switch["logical_time"], []).append(switch)
    for event in message_model["events"]:
        messages_by_time.setdefault(event["logical_time"], []).append(event)

    steps: list[dict[str, Any]] = []
    for logical_time in sorted(set(switches_by_time) | set(messages_by_time)):
        switches = sorted(
            switches_by_time.get(logical_time, []),
            key=lambda item: (item["sequence"], item["switch_id"]),
        )
        for switch in switches:
            steps.append(
                {
                    "kind": "switch",
                    "logical_time": logical_time,
                    "switch": switch,
                }
            )
        steps.append({"kind": "expire", "logical_time": logical_time})
        messages = sorted(
            messages_by_time.get(logical_time, []),
            key=lambda item: (item["sequence"], item["event_id"]),
        )
        for event in messages:
            steps.append(
                {
                    "kind": (
                        "application"
                        if event["type"] == "APPLICATION"
                        else "completion"
                    ),
                    "logical_time": logical_time,
                    "event": event,
                }
            )
    return steps


def _new_batch(
    state: dict[str, Any],
    policy: dict[str, Any],
    activated_at: int,
) -> dict[str, Any]:
    state["batch_seq"] += 1
    batch_id = f"PB-{state['batch_seq']:06d}"
    batch = {
        "batch_id": batch_id,
        "policy_id": policy["policy_id"],
        "department": policy["department"],
        "activated_at": activated_at,
        "closed_at": None,
        "carried_in_count": 0,
        "assigned_count": 0,
        "active_count": 0,
        "active_at_close": None,
        "watermark": 0,
        "max_bucket_occupancy": 0,
        "promoted_count": 0,
        "timeout_evicted_count": 0,
        "capacity_evicted_count": 0,
        "promotion_decision_ids": [],
        "timeout_decision_ids": [],
        "capacity_decision_ids": [],
        "switch_in_diff_ids": [],
        "switch_out_diff_ids": [],
    }
    state["batches"][batch_id] = batch
    return batch


def new_state(
    policy_model: dict[str, Any],
    message_model: dict[str, Any],
    run_signature: str,
) -> dict[str, Any]:
    policies = policy_model["policies_by_id"]
    steps = build_steps(policy_model, message_model)
    state: dict[str, Any] = {
        "schema_version": 1,
        "engine_version": __version__,
        "run_signature": run_signature,
        "status": "RUNNING",
        "step_count": len(steps),
        "next_step": 0,
        "clock": None,
        "policy_model": policy_model,
        "message_model": message_model,
        "decision_seq": 0,
        "ready_seq": 0,
        "batch_seq": 0,
        "batch_by_department": {},
        "batches": {},
        "buckets": {},
        "items": {},
        "ready": [],
        "fills": [],
        "switch_diffs": [],
        "decisions": [],
        "boundary_checks": [],
        "counters": {
            "applications_total": message_model["application_count"],
            "completion_events": message_model["completion_count"],
            "immediate_published": 0,
            "staged_admitted": 0,
            "promoted": 0,
            "timeout_evicted": 0,
            "capacity_evicted": 0,
            "matched_fills": 0,
            "unmatched_fills": 0,
        },
    }

    for department in sorted(policy_model["initial_policies"]):
        policy_id = policy_model["initial_policies"][department]
        policy = policies[policy_id]
        batch = _new_batch(state, policy, 0)
        state["batch_by_department"][department] = batch["batch_id"]
        state["buckets"][department] = {
            "department": department,
            "policy_id": policy_id,
            "batch_id": batch["batch_id"],
            "capacity_limit": policy["capacity_limit"],
            "capacity_count_mode": policy["capacity_count_mode"],
            "eviction_priority": policy["eviction_priority"],
            "active": {},
            "evicted": [],
            "watermark": 0,
            "capacity_overcommitted": False,
        }
    return state


class Engine:
    """Mutable deterministic simulator over a persisted plain-dict state."""

    def __init__(self, state: dict[str, Any]):
        self.state = state
        # JSON necessarily duplicates objects that were shared in memory while
        # the checkpoint was written.  Rebind every active bucket entry to the
        # single authoritative item record before resuming.
        for department, bucket in state["buckets"].items():
            rebound: dict[str, dict[str, Any]] = {}
            for key in bucket["active"]:
                try:
                    rebound[key] = state["items"][key]
                except KeyError as exc:
                    raise EngineError(
                        f"active item {key!r} in {department} has no item record"
                    ) from exc
            bucket["active"] = rebound
        self.steps = build_steps(
            state["policy_model"], state["message_model"]
        )
        if state["step_count"] != len(self.steps):
            raise EngineError("persisted step count does not match input models")
        if not 0 <= state["next_step"] <= len(self.steps):
            raise EngineError("persisted next_step is out of range")

    @classmethod
    def start(
        cls,
        policy_model: dict[str, Any],
        message_model: dict[str, Any],
        run_signature: str,
    ) -> "Engine":
        return cls(new_state(policy_model, message_model, run_signature))

    @property
    def completed(self) -> bool:
        return self.state["status"] == "COMPLETED"

    def run(
        self,
        *,
        max_steps: int | None = None,
        checkpoint: Callable[[dict[str, Any]], None] | None = None,
    ) -> bool:
        """Run up to ``max_steps`` plan steps.

        Returns True when the plan is complete.  A checkpoint callback is called
        after every applied step, so a hard process interruption can only lose
        work that has not been committed since the last completed step.
        """

        if max_steps is not None and max_steps < 0:
            raise EngineError("max_steps must be >= 0")
        self.state["status"] = "RUNNING"
        processed = 0
        while self.state["next_step"] < len(self.steps):
            if max_steps is not None and processed >= max_steps:
                self.state["status"] = "INTERRUPTED"
                if checkpoint is not None:
                    checkpoint(self.state)
                return False
            self._apply(self.steps[self.state["next_step"]])
            self.state["next_step"] += 1
            processed += 1
            if checkpoint is not None:
                checkpoint(self.state)
        self.state["status"] = "COMPLETED"
        if checkpoint is not None:
            checkpoint(self.state)
        return True

    def _apply(self, step: dict[str, Any]) -> None:
        self.state["clock"] = step["logical_time"]
        if step["kind"] == "switch":
            self._apply_switch(step["switch"])
        elif step["kind"] == "expire":
            self._apply_expiration_scan(step["logical_time"])
        elif step["kind"] == "application":
            self._apply_application(step["event"])
        elif step["kind"] == "completion":
            self._apply_completion(step["event"])
        else:
            raise EngineError(f"unknown step kind {step['kind']!r}")

    # ------------------------------------------------------------------
    # Decisions and batch bookkeeping
    # ------------------------------------------------------------------
    def _decision(self, kind: str, **fields: Any) -> dict[str, Any]:
        self.state["decision_seq"] += 1
        decision = {
            "decision_id": f"D{self.state['decision_seq']:06d}",
            "step_index": self.state["next_step"],
            "at": self.state["clock"],
            "kind": kind,
        }
        decision.update(fields)
        self.state["decisions"].append(decision)
        return decision

    def _batch(self, batch_id: str) -> dict[str, Any]:
        try:
            return self.state["batches"][batch_id]
        except KeyError as exc:
            raise EngineError(f"unknown policy batch {batch_id!r}") from exc

    def _increase_batch_active(self, batch_id: str, amount: int = 1) -> None:
        batch = self._batch(batch_id)
        batch["active_count"] += amount
        if batch["active_count"] < 0:
            raise EngineError(f"negative active_count in {batch_id}")
        batch["watermark"] = max(batch["watermark"], batch["active_count"])

    def _note_bucket_occupancy(self, department: str) -> None:
        bucket = self.state["buckets"][department]
        batch = self._batch(bucket["batch_id"])
        active_count = len(bucket["active"])
        batch["max_bucket_occupancy"] = max(
            batch["max_bucket_occupancy"], active_count
        )

    def _capacity_occupancy(self, bucket: dict[str, Any]) -> int:
        active_count = len(bucket["active"])
        if bucket["capacity_count_mode"] == "INCLUDE_EVICTED":
            return active_count + len(bucket["evicted"])
        return active_count

    def _allocate_slot(self, bucket: dict[str, Any]) -> int | None:
        used: set[int] = {
            item["bucket_slot"]
            for item in bucket["active"].values()
            if item.get("bucket_slot") is not None
        }
        for key in bucket["evicted"]:
            item = self.state["items"][key]
            if item.get("slot_retained") and item.get("bucket_slot") is not None:
                used.add(item["bucket_slot"])
        for slot in range(1, bucket["capacity_limit"] + 1):
            if slot not in used:
                return slot
        return None

    def _priority_key(
        self, item: dict[str, Any], priority: str
    ) -> tuple[Any, ...]:
        if priority == "LATEST_FIRST":
            return (
                -item["staged_time"],
                -item["original_sequence"],
                item["message_key"],
            )
        if priority == "EXPIRING_FIRST":
            return (
                item["deadline"],
                item["staged_time"],
                item["original_sequence"],
                item["message_key"],
            )
        return (
            item["staged_time"],
            item["original_sequence"],
            item["message_key"],
        )

    def _pick_victim(
        self, candidates: list[dict[str, Any]], priority: str
    ) -> dict[str, Any]:
        if not candidates:
            raise EngineError("cannot pick a victim from an empty list")
        return min(candidates, key=lambda item: self._priority_key(item, priority))

    # ------------------------------------------------------------------
    # Policy switches
    # ------------------------------------------------------------------
    def _apply_switch(self, switch: dict[str, Any]) -> None:
        department = switch["department"]
        bucket = self.state["buckets"][department]
        policy_model = self.state["policy_model"]
        old_batch = self._batch(bucket["batch_id"])
        old_policy = policy_model["policies_by_id"][bucket["policy_id"]]
        new_policy = policy_model["policies_by_id"][switch["policy_id"]]
        new_batch = _new_batch(
            self.state, new_policy, switch["logical_time"]
        )
        new_batch["carried_in_count"] = len(bucket["active"])

        at = switch["logical_time"]
        items: list[dict[str, Any]] = []
        summary = {
            "evaluated": 0,
            "changed": 0,
            "kept_to_expired": 0,
            "expired_to_kept": 0,
            "kept_to_kept": 0,
            "expired_to_expired": 0,
        }
        active_items = sorted(
            bucket["active"].values(),
            key=lambda item: (
                item["original_time"],
                item["original_sequence"],
                item["message_key"],
            ),
        )
        for item in active_items:
            elapsed = at - item["staged_time"]
            old_timeout = old_policy["timeout_seconds"]
            new_timeout = new_policy["timeout_seconds"]
            old_deadline = item["staged_time"] + old_timeout
            new_deadline = item["staged_time"] + new_timeout
            old_expired = elapsed > old_timeout
            new_expired = elapsed > new_timeout
            if old_expired and new_expired:
                change = "EXPIRED_TO_EXPIRED"
            elif old_expired:
                change = "EXPIRED_TO_KEPT"
            elif new_expired:
                change = "KEPT_TO_EXPIRED"
            else:
                change = "KEPT_TO_KEPT"
            summary["evaluated"] += 1
            summary[change.lower()] += 1
            if change == "KEPT_TO_EXPIRED" or change == "EXPIRED_TO_KEPT":
                summary["changed"] += 1
            items.append(
                {
                    "message_key": item["message_key"],
                    "application_no": item["application_no"],
                    "staged_at": item["staged_time"],
                    "elapsed_seconds": elapsed,
                    "before": {
                        "policy_id": old_policy["policy_id"],
                        "batch_id": old_batch["batch_id"],
                        "timeout_seconds": old_timeout,
                        "deadline": old_deadline,
                        "verdict": "EXPIRED" if old_expired else "KEPT",
                        "overdue_seconds": max(0, elapsed - old_timeout),
                        "comparison": (
                            f"{elapsed} > {old_timeout}"
                            if old_expired
                            else f"{elapsed} <= {old_timeout}"
                        ),
                    },
                    "after": {
                        "policy_id": new_policy["policy_id"],
                        "batch_id": new_batch["batch_id"],
                        "timeout_seconds": new_timeout,
                        "deadline": new_deadline,
                        "verdict": "EXPIRED" if new_expired else "KEPT",
                        "overdue_seconds": max(0, elapsed - new_timeout),
                        "comparison": (
                            f"{elapsed} > {new_timeout}"
                            if new_expired
                            else f"{elapsed} <= {new_timeout}"
                        ),
                    },
                    "change": change,
                }
            )

        old_batch["closed_at"] = at
        old_batch["active_at_close"] = 0
        old_batch["switch_out_diff_ids"].append(
            f"SD{len(self.state['switch_diffs']) + 1:04d}"
        )
        new_batch["switch_in_diff_ids"].append(
            f"SD{len(self.state['switch_diffs']) + 1:04d}"
        )

        for item in active_items:
            self._increase_batch_active(old_batch["batch_id"], -1)
            item["policy_id"] = new_policy["policy_id"]
            item["batch_id"] = new_batch["batch_id"]
            item["timeout_seconds"] = new_policy["timeout_seconds"]
            item["deadline"] = item["staged_time"] + new_policy["timeout_seconds"]
            self._increase_batch_active(new_batch["batch_id"], 1)

        bucket["policy_id"] = new_policy["policy_id"]
        bucket["batch_id"] = new_batch["batch_id"]
        bucket["capacity_limit"] = new_policy["capacity_limit"]
        bucket["capacity_count_mode"] = new_policy["capacity_count_mode"]
        bucket["eviction_priority"] = new_policy["eviction_priority"]
        if new_policy["capacity_count_mode"] == "ACTIVE_ONLY":
            for key in bucket["evicted"]:
                self.state["items"][key]["slot_retained"] = False

        reconciliation_ids: list[str] = []
        while len(bucket["active"]) > bucket["capacity_limit"]:
            victim = self._pick_victim(
                list(bucket["active"].values()),
                bucket["eviction_priority"],
            )
            reconciliation_ids.append(
                self._capacity_evict_existing(
                    bucket,
                    victim,
                    trigger={
                        "reason": "POLICY_SWITCH_CAPACITY_RECONCILIATION",
                        "occupancy_before": len(bucket["active"]),
                        "projected_occupancy": len(bucket["active"]),
                        "capacity_limit": bucket["capacity_limit"],
                    },
                )
            )
        if new_policy["capacity_count_mode"] == "INCLUDE_EVICTED":
            bucket["capacity_overcommitted"] = (
                self._capacity_occupancy(bucket) > bucket["capacity_limit"]
            )
        else:
            bucket["capacity_overcommitted"] = False

        diff = {
            "diff_id": f"SD{len(self.state['switch_diffs']) + 1:04d}",
            "switch_id": switch["switch_id"],
            "at": at,
            "department": department,
            "reason": switch.get("reason", ""),
            "from_policy_id": old_policy["policy_id"],
            "to_policy_id": new_policy["policy_id"],
            "from_batch_id": old_batch["batch_id"],
            "to_batch_id": new_batch["batch_id"],
            "published_records_excluded": sum(
                1
                for entry in self.state["ready"]
                if entry["department"] == department
            ),
            "evaluation_basis": (
                "Switch phase precedes the expiration scan at the same "
                "logical instant. before/after verdicts are deadline "
                "re-evaluations of active, unpublished records."
            ),
            "items": items,
            "summary": summary,
            "capacity_reconciliation_decision_ids": reconciliation_ids,
            "capacity_overcommitted_after_switch": bucket[
                "capacity_overcommitted"
            ],
        }
        self.state["switch_diffs"].append(diff)
        self._note_bucket_occupancy(department)

    # ------------------------------------------------------------------
    # Expiration scans
    # ------------------------------------------------------------------
    def _apply_expiration_scan(self, logical_time: int) -> None:
        for department in sorted(self.state["buckets"]):
            bucket = self.state["buckets"][department]
            active_items = sorted(
                list(bucket["active"].values()),
                key=lambda item: (
                    item["deadline"],
                    item["staged_time"],
                    item["message_key"],
                ),
            )
            for item in active_items:
                elapsed = logical_time - item["staged_time"]
                timeout = item["timeout_seconds"]
                if elapsed > timeout:
                    self._timeout_evict(bucket, item, elapsed)
                elif elapsed == timeout:
                    self.state["boundary_checks"].append(
                        {
                            "at": logical_time,
                            "message_key": item["message_key"],
                            "application_no": item["application_no"],
                            "batch_id": item["batch_id"],
                            "staged_at": item["staged_time"],
                            "timeout_seconds": timeout,
                            "deadline": item["deadline"],
                            "elapsed_seconds": elapsed,
                            "verdict": "KEPT_AT_EXACT_BOUNDARY",
                            "comparison": (
                                f"elapsed_seconds == timeout_seconds "
                                f"({elapsed} == {timeout})"
                            ),
                        }
                    )

    def _timeout_evict(
        self, bucket: dict[str, Any], item: dict[str, Any], elapsed: int
    ) -> None:
        key = item["message_key"]
        if key not in bucket["active"]:
            raise EngineError(f"cannot expire inactive item {key!r}")
        del bucket["active"][key]
        item["status"] = "TIMEOUT_EVICTED"
        item["evicted_at"] = self.state["clock"]
        item["slot_retained"] = (
            bucket["capacity_count_mode"] == "INCLUDE_EVICTED"
        )
        bucket["evicted"].append(key)
        batch = self._batch(item["batch_id"])
        self._increase_batch_active(item["batch_id"], -1)
        batch["timeout_evicted_count"] += 1
        self.state["counters"]["timeout_evicted"] += 1
        overdue = elapsed - item["timeout_seconds"]
        decision = self._decision(
            "TIMEOUT_EVICTED",
            application_no=item["application_no"],
            message_key=key,
            department=item["department"],
            batch_id=item["batch_id"],
            bucket_slot=item["bucket_slot"],
            basis={
                "reason": "STAGING_LIMIT_EXCEEDED",
                "staged_at": item["staged_time"],
                "timeout_seconds": item["timeout_seconds"],
                "deadline": item["deadline"],
                "elapsed_seconds": elapsed,
                "overdue_seconds": overdue,
                "comparison": (
                    f"elapsed_seconds {elapsed} > "
                    f"timeout_seconds {item['timeout_seconds']}"
                ),
            },
        )
        item["decision_ids"].append(decision["decision_id"])
        batch["timeout_decision_ids"].append(decision["decision_id"])

    # ------------------------------------------------------------------
    # Applications
    # ------------------------------------------------------------------
    def _apply_application(self, event: dict[str, Any]) -> None:
        if event["reservation_present"]:
            entry = self._add_ready(
                event,
                published_reason="RESERVATION_PRESENT_AT_ARRIVAL",
            )
            self.state["counters"]["immediate_published"] += 1
            self._decision(
                "PUBLISHED_IMMEDIATE",
                application_no=event["application_no"],
                message_key=event["message_key"],
                department=event["department"],
                batch_id=None,
                bucket_slot=None,
                basis={
                    "reason": "RESERVATION_PRESENT_AT_ARRIVAL",
                    "ready_order": entry["ready_order"],
                    "publish_position_at_ready": entry["publish_position"],
                },
            )
            return

        department = event["department"]
        if department not in self.state["buckets"]:
            raise EngineError(
                f"application {event['event_id']} has no policy for "
                f"department {department!r}"
            )
        bucket = self.state["buckets"][department]
        batch = self._batch(bucket["batch_id"])
        item = {
            "message_key": event["message_key"],
            "event_id": event["event_id"],
            "application_no": event["application_no"],
            "patient_card": event["patient_card"],
            "test_item": event["test_item"],
            "department": department,
            "original_time": event["logical_time"],
            "original_sequence": event["sequence"],
            "staged_time": event["logical_time"],
            "bucket_slot": None,
            "policy_id": bucket["policy_id"],
            "batch_id": bucket["batch_id"],
            "timeout_seconds": self.state["policy_model"]["policies_by_id"][
                bucket["policy_id"]
            ]["timeout_seconds"],
            "deadline": event["logical_time"]
            + self.state["policy_model"]["policies_by_id"][bucket["policy_id"]][
                "timeout_seconds"
            ],
            "status": "PENDING_CAPACITY",
            "slot_retained": False,
            "decision_ids": [],
            "promotion_event_id": None,
            "promoted_at": None,
            "evicted_at": None,
        }
        self.state["items"][event["message_key"]] = item
        batch["assigned_count"] += 1

        occupancy_before = self._capacity_occupancy(bucket)
        projected_occupancy = occupancy_before + 1
        if projected_occupancy > bucket["capacity_limit"]:
            if bucket["capacity_count_mode"] == "INCLUDE_EVICTED":
                self._capacity_evict_candidate(
                    bucket,
                    item,
                    trigger={
                        "reason": "TOMBSTONES_COUNT_TOWARD_LIMIT",
                        "occupancy_before": occupancy_before,
                        "projected_occupancy": projected_occupancy,
                        "capacity_limit": bucket["capacity_limit"],
                        "count_mode": bucket["capacity_count_mode"],
                    },
                )
                return
            candidates = list(bucket["active"].values()) + [item]
            victim = self._pick_victim(
                candidates, bucket["eviction_priority"]
            )
            if victim is item:
                self._capacity_evict_candidate(
                    bucket,
                    item,
                    trigger={
                        "reason": "NEWEST_ITEM_SELECTED_BY_PRIORITY",
                        "occupancy_before": occupancy_before,
                        "projected_occupancy": projected_occupancy,
                        "capacity_limit": bucket["capacity_limit"],
                        "eviction_priority": bucket["eviction_priority"],
                    },
                )
                return
            self._capacity_evict_existing(
                bucket,
                victim,
                trigger={
                    "reason": "ACTIVE_CAPACITY_FULL",
                    "occupancy_before": occupancy_before,
                    "projected_occupancy": projected_occupancy,
                    "capacity_limit": bucket["capacity_limit"],
                    "eviction_priority": bucket["eviction_priority"],
                    "replacement_application_no": item["application_no"],
                },
            )

        slot = self._allocate_slot(bucket)
        if slot is None:
            self._capacity_evict_candidate(
                bucket,
                item,
                trigger={
                    "reason": "NO_FREE_BUCKET_SLOT",
                    "occupancy_before": occupancy_before,
                    "projected_occupancy": projected_occupancy,
                    "capacity_limit": bucket["capacity_limit"],
                },
            )
            return

        item["bucket_slot"] = slot
        item["status"] = "STAGED"
        bucket["active"][item["message_key"]] = item
        bucket["watermark"] = max(bucket["watermark"], len(bucket["active"]))
        self._increase_batch_active(item["batch_id"], 1)
        self.state["counters"]["staged_admitted"] += 1
        decision = self._decision(
            "STAGED",
            application_no=item["application_no"],
            message_key=item["message_key"],
            department=department,
            batch_id=item["batch_id"],
            bucket_slot=slot,
            basis={
                "reason": "RESERVATION_MISSING",
                "staged_at": item["staged_time"],
                "timeout_seconds": item["timeout_seconds"],
                "deadline": item["deadline"],
                "capacity_limit": bucket["capacity_limit"],
                "capacity_count_mode": bucket["capacity_count_mode"],
            },
        )
        item["decision_ids"].append(decision["decision_id"])
        self._note_bucket_occupancy(department)

    def _capacity_evict_candidate(
        self,
        bucket: dict[str, Any],
        item: dict[str, Any],
        *,
        trigger: dict[str, Any],
    ) -> None:
        item["status"] = "CAPACITY_EVICTED"
        item["evicted_at"] = self.state["clock"]
        item["slot_retained"] = False
        bucket["evicted"].append(item["message_key"])
        batch = self._batch(item["batch_id"])
        batch["capacity_evicted_count"] += 1
        self.state["counters"]["capacity_evicted"] += 1
        decision = self._decision(
            "CAPACITY_EVICTED",
            application_no=item["application_no"],
            message_key=item["message_key"],
            department=item["department"],
            batch_id=item["batch_id"],
            bucket_slot=None,
            basis={
                "reason": "CAPACITY_LIMIT",
                "trigger": trigger,
                "occupancy_before": trigger["occupancy_before"],
                "projected_occupancy": trigger["projected_occupancy"],
                "capacity_limit": trigger["capacity_limit"],
                "victim": "INCOMING_APPLICATION",
                "overdue_seconds": None,
            },
        )
        item["decision_ids"].append(decision["decision_id"])
        batch["capacity_decision_ids"].append(decision["decision_id"])
        bucket["capacity_overcommitted"] = (
            self._capacity_occupancy(bucket) > bucket["capacity_limit"]
        )

    def _capacity_evict_existing(
        self,
        bucket: dict[str, Any],
        victim: dict[str, Any],
        *,
        trigger: dict[str, Any],
    ) -> str:
        key = victim["message_key"]
        if key not in bucket["active"]:
            raise EngineError(f"capacity victim {key!r} is not active")
        del bucket["active"][key]
        victim["status"] = "CAPACITY_EVICTED"
        victim["evicted_at"] = self.state["clock"]
        victim["slot_retained"] = (
            bucket["capacity_count_mode"] == "INCLUDE_EVICTED"
        )
        bucket["evicted"].append(key)
        batch = self._batch(victim["batch_id"])
        self._increase_batch_active(victim["batch_id"], -1)
        batch["capacity_evicted_count"] += 1
        self.state["counters"]["capacity_evicted"] += 1
        decision = self._decision(
            "CAPACITY_EVICTED",
            application_no=victim["application_no"],
            message_key=key,
            department=victim["department"],
            batch_id=victim["batch_id"],
            bucket_slot=victim["bucket_slot"],
            basis={
                "reason": "CAPACITY_LIMIT",
                "trigger": trigger,
                "occupancy_before": trigger["occupancy_before"],
                "projected_occupancy": trigger["projected_occupancy"],
                "capacity_limit": trigger["capacity_limit"],
                "victim": "EXISTING_STAGED_APPLICATION",
                "overdue_seconds": None,
            },
        )
        victim["decision_ids"].append(decision["decision_id"])
        batch["capacity_decision_ids"].append(decision["decision_id"])
        bucket["capacity_overcommitted"] = (
            self._capacity_occupancy(bucket) > bucket["capacity_limit"]
        )
        return decision["decision_id"]

    # ------------------------------------------------------------------
    # Completions and publications
    # ------------------------------------------------------------------
    def _find_active_item(self, message_key: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        for department in sorted(self.state["buckets"]):
            bucket = self.state["buckets"][department]
            item = bucket["active"].get(message_key)
            if item is not None:
                return bucket, item
        return None

    def _positions_snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "message_key": entry["message_key"],
                "publish_position": entry["publish_position"],
            }
            for entry in self.state["ready"]
        ]

    def _apply_completion(self, event: dict[str, Any]) -> None:
        key = event["message_key"]
        before = self._positions_snapshot()
        found = self._find_active_item(key)
        if found is None:
            if any(entry["message_key"] == key for entry in self.state["ready"]):
                reason = "ALREADY_PUBLISHED"
            elif key in self.state["items"]:
                reason = "STAGED_RECORD_NOT_ACTIVE"
            else:
                reason = "UNKNOWN_MESSAGE_KEY"
            after = self._positions_snapshot()
            self.state["counters"]["unmatched_fills"] += 1
            self.state["fills"].append(
                {
                    "event_id": event["event_id"],
                    "message_key": key,
                    "at": event["logical_time"],
                    "matched": False,
                    "reason": reason,
                    "previous_status": (
                        self.state["items"][key]["status"]
                        if key in self.state["items"]
                        else None
                    ),
                    "publication_count_before": len(before),
                    "publication_count_after": len(after),
                    "publications_unchanged": before == after,
                }
            )
            self._decision(
                "COMPLETION_UNMATCHED",
                application_no=(
                    self.state["items"][key]["application_no"]
                    if key in self.state["items"]
                    else None
                ),
                message_key=key,
                department=(
                    self.state["items"][key]["department"]
                    if key in self.state["items"]
                    else None
                ),
                batch_id=(
                    self.state["items"][key]["batch_id"]
                    if key in self.state["items"]
                    else None
                ),
                bucket_slot=None,
                basis={
                    "reason": reason,
                    "publication_count_before": len(before),
                    "publication_count_after": len(after),
                    "positions_unchanged": before == after,
                },
            )
            return

        bucket, item = found
        del bucket["active"][key]
        item["status"] = "PROMOTED"
        item["promotion_event_id"] = event["event_id"]
        item["promoted_at"] = event["logical_time"]
        item["reservation_no"] = event["reservation_no"]
        item["slot_retained"] = False
        batch = self._batch(item["batch_id"])
        self._increase_batch_active(item["batch_id"], -1)
        batch["promoted_count"] += 1
        self.state["counters"]["promoted"] += 1
        self.state["counters"]["matched_fills"] += 1

        entry = self._add_ready(
            {
                "event_id": item["event_id"],
                "message_key": item["message_key"],
                "application_no": item["application_no"],
                "department": item["department"],
                "logical_time": item["original_time"],
                "sequence": item["original_sequence"],
                "reservation_no": event["reservation_no"],
            },
            published_reason="RESERVATION_COMPLETED",
            ready_at=event["logical_time"],
            source_event_id=event["event_id"],
            batch_id=item["batch_id"],
            bucket_slot=item["bucket_slot"],
        )
        decision = self._decision(
            "PROMOTED",
            application_no=item["application_no"],
            message_key=key,
            department=item["department"],
            batch_id=item["batch_id"],
            bucket_slot=item["bucket_slot"],
            basis={
                "reason": "RESERVATION_COMPLETED",
                "completion_event_id": event["event_id"],
                "staged_at": item["staged_time"],
                "promoted_at": event["logical_time"],
                "reservation_no": event["reservation_no"],
                "ready_order": entry["ready_order"],
                "publish_position_at_ready": entry["publish_position"],
            },
        )
        item["decision_ids"].append(decision["decision_id"])
        batch["promotion_decision_ids"].append(decision["decision_id"])
        after = self._positions_snapshot()
        self.state["fills"].append(
            {
                "event_id": event["event_id"],
                "message_key": key,
                "at": event["logical_time"],
                "matched": True,
                "reason": "MATCHED_ACTIVE_STAGED_RECORD",
                "previous_status": "STAGED",
                "publication_count_before": len(before),
                "publication_count_after": len(after),
                "publications_unchanged": False,
                "ready_order": entry["ready_order"],
                "publish_position_at_ready": entry["publish_position"],
            }
        )
        self._note_bucket_occupancy(item["department"])

    def _add_ready(
        self,
        event: dict[str, Any],
        *,
        published_reason: str,
        ready_at: int | None = None,
        source_event_id: str | None = None,
        batch_id: str | None = None,
        bucket_slot: int | None = None,
    ) -> dict[str, Any]:
        self.state["ready_seq"] += 1
        entry = {
            "message_key": event["message_key"],
            "application_no": event["application_no"],
            "department": event["department"],
            "original_time": event["logical_time"],
            "original_sequence": event["sequence"],
            "published_reason": published_reason,
            "ready_at": event["logical_time"] if ready_at is None else ready_at,
            "ready_order": self.state["ready_seq"],
            "source_event_id": event["event_id"]
            if source_event_id is None
            else source_event_id,
            "batch_id": batch_id,
            "bucket_slot": bucket_slot,
            "publish_position": None,
        }
        self.state["ready"].append(entry)
        self._recompute_positions()
        return entry

    def _recompute_positions(self) -> None:
        keys = [entry["message_key"] for entry in self.state["ready"]]
        if len(keys) != len(set(keys)):
            raise EngineError("a message key was published more than once")
        ordered = sorted(
            self.state["ready"],
            key=lambda entry: (
                entry["original_time"],
                entry["original_sequence"],
                entry["message_key"],
            ),
        )
        for position, entry in enumerate(ordered, start=1):
            entry["publish_position"] = position
        self.state["ready"] = ordered

    # ------------------------------------------------------------------
    # Final validation
    # ------------------------------------------------------------------
    def validate(self) -> dict[str, Any]:
        state = self.state
        published = [entry["publish_position"] for entry in state["ready"]]
        expected = list(range(1, len(published) + 1))
        if published != expected:
            raise EngineError(
                f"publication positions are not contiguous: {published}"
            )
        ordered = sorted(
            state["ready"],
            key=lambda entry: (
                entry["original_time"],
                entry["original_sequence"],
                entry["message_key"],
            ),
        )
        if ordered != state["ready"]:
            raise EngineError(
                "publication sequence is not ordered by original arrival"
            )
        keys = [entry["message_key"] for entry in state["ready"]]
        if len(keys) != len(set(keys)):
            raise EngineError("duplicate publication message key")

        for department, bucket in state["buckets"].items():
            if bucket["department"] != department:
                raise EngineError(f"bucket department mismatch for {department}")
            for key, item in bucket["active"].items():
                if key != item["message_key"] or item["status"] != "STAGED":
                    raise EngineError(f"invalid active item {key!r}")
                if item["bucket_slot"] is None:
                    raise EngineError(f"active item {key!r} has no bucket slot")
            if (
                bucket["capacity_count_mode"] == "ACTIVE_ONLY"
                and len(bucket["active"]) > bucket["capacity_limit"]
            ):
                raise EngineError(
                    f"bucket {department} exceeds active-only capacity"
                )

        batch_totals = {
            "promoted": 0,
            "timeout_evicted": 0,
            "capacity_evicted": 0,
        }
        for batch in state["batches"].values():
            if len(batch["promotion_decision_ids"]) != batch["promoted_count"]:
                raise EngineError(
                    f"promotion decision count mismatch in {batch['batch_id']}"
                )
            if (
                len(batch["timeout_decision_ids"])
                != batch["timeout_evicted_count"]
            ):
                raise EngineError(
                    f"timeout decision count mismatch in {batch['batch_id']}"
                )
            if (
                len(batch["capacity_decision_ids"])
                != batch["capacity_evicted_count"]
            ):
                raise EngineError(
                    f"capacity decision count mismatch in {batch['batch_id']}"
                )
            batch_totals["promoted"] += batch["promoted_count"]
            batch_totals["timeout_evicted"] += batch["timeout_evicted_count"]
            batch_totals["capacity_evicted"] += batch[
                "capacity_evicted_count"
            ]
        if batch_totals["promoted"] != state["counters"]["promoted"]:
            raise EngineError("promoted total does not match batch ledgers")
        if (
            batch_totals["timeout_evicted"]
            != state["counters"]["timeout_evicted"]
        ):
            raise EngineError("timeout total does not match batch ledgers")
        if (
            batch_totals["capacity_evicted"]
            != state["counters"]["capacity_evicted"]
        ):
            raise EngineError("capacity total does not match batch ledgers")

        application_outcomes = {
            event["message_key"]: None
            for event in state["message_model"]["events"]
            if event["type"] == "APPLICATION"
        }
        for entry in state["ready"]:
            application_outcomes[entry["message_key"]] = "PUBLISHED"
        for key, item in state["items"].items():
            if item["status"] == "STAGED":
                application_outcomes[key] = "STAGED"
            elif item["status"] == "PROMOTED":
                application_outcomes[key] = "PUBLISHED"
            elif item["status"] == "TIMEOUT_EVICTED":
                application_outcomes[key] = "TIMEOUT_EVICTED"
            elif item["status"] == "CAPACITY_EVICTED":
                application_outcomes[key] = "CAPACITY_EVICTED"
        unresolved = [
            key for key, outcome in application_outcomes.items() if outcome is None
        ]
        if unresolved:
            raise EngineError(
                f"applications without a final disposition: {unresolved}"
            )
        direct = (
            len(state["ready"])
            - sum(1 for item in state["items"].values() if item["status"] == "PROMOTED")
        )
        if direct != state["counters"]["immediate_published"]:
            raise EngineError("immediate publication counter mismatch")

        return {
            "ok": True,
            "publication_count": len(state["ready"]),
            "publication_positions_contiguous": True,
            "publication_ordered_by_original_arrival": True,
            "application_count": len(application_outcomes),
            "batch_count": len(state["batches"]),
            "immediate": direct,
            "promoted": sum(
                1 for item in state["items"].values() if item["status"] == "PROMOTED"
            ),
            "timeout_evicted": sum(
                1
                for item in state["items"].values()
                if item["status"] == "TIMEOUT_EVICTED"
            ),
            "capacity_evicted": sum(
                1
                for item in state["items"].values()
                if item["status"] == "CAPACITY_EVICTED"
            ),
            "still_staged": sum(
                1 for item in state["items"].values() if item["status"] == "STAGED"
            ),
        }
