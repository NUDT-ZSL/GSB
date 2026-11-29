from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .scheduler import (
    SchedulingError,
    build_full_replan,
    build_plan,
    diff_plans,
    order_sort_key,
    plan_batches,
    public_batch,
    public_plan,
    reconcile_plans,
    rollback_verification,
    schedule_order_batches,
    station_capacity_assessment,
)
from .storage import Storage
from .validation import ValidationFailure, validate_dataset, validate_event


class EngineConflictError(RuntimeError):
    pass


class EngineRequestError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400, details: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.details = details


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty_state() -> dict[str, Any]:
    return {
        "loaded": False,
        "dataset": None,
        "load_summary": None,
        "source": None,
        "station_status": {},
        "plan": None,
        "version": 0,
        "event_seq": 0,
        "compensation_seq": 0,
        "current_time": 0,
        "events": [],
        "compensations": [],
        "reconciliations": [],
        "last_reconciliation": None,
        "loaded_at": None,
        "updated_at": None,
    }


class KitchenEngine:
    """Deterministic scheduling simulation with durable event versions."""

    def __init__(self, storage: Storage, sample_dir: str | Path = "samples"):
        self.storage = storage
        self.sample_dir = Path(sample_dir)
        self._lock = threading.RLock()
        restored = storage.load_state()
        self.state = restored if restored else _empty_state()

    # ------------------------------------------------------------------
    # Dataset loading and read APIs
    # ------------------------------------------------------------------
    def load_dataset(
        self,
        *,
        dishes_payload: Any,
        stations_payload: Any,
        orders_payload: Any,
        force: bool = False,
        source: str = "inline",
    ) -> dict[str, Any]:
        with self._lock:
            if self.state.get("loaded") and not force:
                raise EngineConflictError(
                    "a dataset is already loaded; pass force=true to replace it"
                )

            dataset, summary = validate_dataset(dishes_payload, stations_payload, orders_payload)
            if dataset is None:
                raise ValidationFailure(summary)

            station_status = {
                station["station_id"]: station["status"] for station in dataset["stations"]
            }
            dispatch_seq = 1
            new_batches, _ = schedule_order_batches(
                dataset=dataset,
                station_status=station_status,
                preserved_batches=[],
                orders_to_schedule=list(dataset["orders"]),
                dispatch_seq_start=dispatch_seq,
            )
            plan = build_plan(
                dataset=dataset,
                station_status=station_status,
                batches=new_batches,
                version=1,
                event_time=0,
            )
            self.state = {
                **_empty_state(),
                "loaded": True,
                "dataset": dataset,
                "load_summary": summary,
                "source": source,
                "station_status": station_status,
                "plan": plan,
                "version": 1,
                "event_seq": 0,
                "compensation_seq": 0,
                "current_time": 0,
                "loaded_at": _now(),
                "updated_at": _now(),
            }
            self.storage.reset()
            self.storage.save_initial(self.state)
            return {
                "loaded": True,
                "source": source,
                "validation": summary,
                "version": 1,
                "plan": public_plan(plan),
            }

    def load_sample_files(
        self,
        *,
        force: bool = False,
        replay_events: bool = False,
    ) -> dict[str, Any]:
        files = {
            "dishes": self.sample_dir / "dishes.json",
            "stations": self.sample_dir / "stations.json",
            "orders": self.sample_dir / "orders.json",
        }
        missing = [str(path) for path in files.values() if not path.exists()]
        combined_path = self.sample_dir / "sample.json"
        if missing and combined_path.exists():
            combined = json.loads(combined_path.read_text(encoding="utf-8"))
            payloads = {
                "dishes": {"dishes": combined["dishes"]},
                "stations": {"stations": combined["stations"]},
                "orders": {"orders": combined["orders"]},
            }
            result = self.load_dataset(
                dishes_payload=payloads["dishes"],
                stations_payload=payloads["stations"],
                orders_payload=payloads["orders"],
                force=force,
                source=str(combined_path),
            )
            sample_events = combined.get("events", [])
            result["sample_events"] = sample_events
            if replay_events:
                result["event_results"] = [
                    self.submit_event(event) for event in sample_events
                ]
            return result
        if missing:
            raise EngineRequestError(
                "sample files are missing",
                status_code=404,
                details={"missing": missing, "sample_dir": str(self.sample_dir)},
            )
        payloads = {}
        for key, path in files.items():
            payloads[key] = json.loads(path.read_text(encoding="utf-8"))
        result = self.load_dataset(
            dishes_payload=payloads["dishes"],
            stations_payload=payloads["stations"],
            orders_payload=payloads["orders"],
            force=force,
            source=str(self.sample_dir),
        )
        sample_events = self.get_sample_events()
        result["sample_events"] = sample_events
        if replay_events:
            result["event_results"] = [
                self.submit_event(event) for event in sample_events
            ]
        return result

    def get_sample_events(self) -> list[dict[str, Any]]:
        path = self.sample_dir / "events.json"
        if not path.exists():
            combined_path = self.sample_dir / "sample.json"
            if not combined_path.exists():
                return []
            combined = json.loads(combined_path.read_text(encoding="utf-8"))
            events = combined.get("events", [])
            return events if isinstance(events, list) else []
        payload = json.loads(path.read_text(encoding="utf-8"))
        events = payload.get("events", []) if isinstance(payload, dict) else payload
        return events if isinstance(events, list) else []

    def generate_and_load_sample(
        self,
        *,
        seed: int = 20260501,
        force: bool = True,
        replay_events: bool = False,
    ) -> dict[str, Any]:
        from .generator import write_sample

        write_sample(self.sample_dir, seed=seed)
        result = self.load_sample_files(force=force, replay_events=replay_events)
        result["seed"] = seed
        return result

    def get_plan(self) -> dict[str, Any]:
        with self._lock:
            if not self.state.get("loaded"):
                raise EngineConflictError("no dataset is loaded")
            return public_plan(self.state["plan"])

    def get_full_plan(self) -> dict[str, Any]:
        with self._lock:
            if not self.state.get("loaded"):
                raise EngineConflictError("no dataset is loaded")
            plan = build_full_replan(
                dataset=self.state["dataset"],
                station_status=self.state["station_status"],
                completed_batches=self._completed_batches(),
                version=int(self.state.get("version", 0)),
                event_time=int(self.state.get("current_time", 0)),
            )
            return public_plan(plan)

    def recompute_reconciliation(self) -> dict[str, Any]:
        with self._lock:
            if not self.state.get("loaded"):
                raise EngineConflictError("no dataset is loaded")
            full_plan = self.get_full_plan()
            return reconcile_plans(
                public_plan(self.state["plan"]),
                full_plan,
                event_id="recompute",
            )

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self.state = _empty_state()
            self.storage.reset()
            return {"reset": True, "loaded": False}

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            loaded = bool(self.state.get("loaded"))
            plan = self.state.get("plan")
            return {
                "loaded": loaded,
                "version": self.state.get("version", 0),
                "event_seq": self.state.get("event_seq", 0),
                "current_time": self.state.get("current_time", 0),
                "source": self.state.get("source"),
                "dataset_counts": (self.state.get("load_summary") or {}).get("counts"),
                "plan_summary": plan.get("summary") if plan else None,
                "compensation_count": len(self.state.get("compensations", [])),
                "last_reconciliation": self.state.get("last_reconciliation"),
            }

    def get_validation_summary(self) -> dict[str, Any]:
        with self._lock:
            if not self.state.get("loaded"):
                raise EngineConflictError("no dataset is loaded")
            return copy.deepcopy(self.state.get("load_summary") or {})

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.storage.list_events(limit=limit)

    def list_compensations(self, event_id: str | None = None) -> list[dict[str, Any]]:
        return self.storage.list_compensations(event_id=event_id)

    def latest_reconciliation(self) -> dict[str, Any]:
        report = self.storage.latest_reconciliation()
        if report is None:
            raise EngineRequestError("no reconciliation report is available", status_code=404)
        return report

    def list_reconciliations(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.storage.list_reconciliations(limit=limit)

    def list_plan_versions(self) -> list[dict[str, Any]]:
        return self.storage.list_plan_versions()

    def get_plan_version(self, version: int) -> dict[str, Any]:
        plan = self.storage.get_plan_version(version)
        if plan is None:
            raise EngineRequestError(f"plan version {version} does not exist", status_code=404)
        return public_plan(plan)

    def get_event(self, event_id: str) -> dict[str, Any]:
        event = self.storage.get_event(event_id)
        if event is None:
            raise EngineRequestError(f"event {event_id} does not exist", status_code=404)
        return event

    # ------------------------------------------------------------------
    # Event processing
    # ------------------------------------------------------------------
    def submit_event(self, payload: Any) -> dict[str, Any]:
        with self._lock:
            if not self.state.get("loaded"):
                raise EngineConflictError("no dataset is loaded")

            if isinstance(payload, dict):
                requested_id = payload.get("event_id")
                if isinstance(requested_id, str):
                    existing = self.storage.get_event(requested_id)
                    if existing is not None:
                        return {**existing["result"], "duplicate": True}

            normalized, errors = validate_event(
                payload,
                self.state["dataset"],
                self.state.get("current_time", 0),
            )
            if errors or normalized is None:
                raise EngineRequestError(
                    "event validation failed",
                    status_code=422,
                    details={"valid": False, "errors": errors},
                )

            snapshot = copy.deepcopy(self.state)
            event_seq = int(self.state.get("event_seq", 0)) + 1
            event_id = normalized.get("event_id") or self._next_event_id(event_seq)
            if self.storage.get_event(event_id) is not None:
                existing = self.storage.get_event(event_id)
                return {**existing["result"], "duplicate": True}

            try:
                new_version = int(self.state.get("version", 0)) + 1
                at = int(normalized["at"])
                self.state["event_seq"] = event_seq
                self.state["version"] = new_version
                self.state["current_time"] = max(int(self.state.get("current_time", 0)), at)
                self._mark_completed(at)

                if normalized["type"] == "station_failure":
                    outcome = self._process_failure(
                        normalized,
                        event_seq=event_seq,
                        event_id=event_id,
                        version=new_version,
                        at=at,
                    )
                else:
                    outcome = self._process_insertion(
                        normalized,
                        event_seq=event_seq,
                        event_id=event_id,
                        version=new_version,
                        at=at,
                    )

                event_record = {
                    "event_seq": event_seq,
                    "event_id": event_id,
                    "type": normalized["type"],
                    "at": at,
                    "request": payload,
                    "status": outcome["status"],
                    "version": new_version,
                    "result": outcome["result"],
                }
                self.state["events"].append(event_record)
                self.state["compensations"].extend(outcome["compensations"])
                if outcome["reconciliation"] is not None:
                    self.state["reconciliations"].append(outcome["reconciliation"])
                    self.state["last_reconciliation"] = outcome["reconciliation"]
                self.state["updated_at"] = _now()
                self.storage.save_event(
                    state=self.state,
                    event_record=event_record,
                    compensations=outcome["compensations"],
                    reconciliation=outcome["reconciliation"],
                )
                return {**outcome["result"], "duplicate": False}
            except Exception:
                self.state = snapshot
                raise

    def _next_event_id(self, event_seq: int) -> str:
        candidate = f"EV-{event_seq:06d}"
        suffix = 0
        existing = {event["event_id"] for event in self.state.get("events", [])}
        while candidate in existing:
            suffix += 1
            candidate = f"EV-{event_seq:06d}-{suffix}"
        return candidate

    def _mark_completed(self, at: int) -> None:
        plan = self.state["plan"]
        for order in plan["orders"]:
            for batch in order["batches"]:
                if batch.get("status") == "dispatched" and int(batch["end"]) <= at:
                    batch["status"] = "completed"

    def _process_failure(
        self,
        event: dict[str, Any],
        *,
        event_seq: int,
        event_id: str,
        version: int,
        at: int,
    ) -> dict[str, Any]:
        station_id = event["station_id"]
        current_status = self.state["station_status"].get(station_id)
        already_failed = current_status == "failed"

        old_plan = copy.deepcopy(self.state["plan"])
        current_batches = plan_batches(self.state["plan"])
        failed_station_batches = [
            public_batch(batch)
            for batch in sorted(current_batches, key=lambda item: item["dispatch_seq"])
            if batch["station_id"] == station_id and batch.get("status") != "completed"
        ]
        direct_order_ids = sorted(
            {batch["order_id"] for batch in failed_station_batches},
            key=lambda order_id: self._order_rank(order_id),
        )
        seed_order_ids = set(direct_order_ids) | self._partial_order_ids()
        affected_order_ids = self._suffix_orders(seed_order_ids)
        indirect = [
            order_id for order_id in affected_order_ids if order_id not in set(direct_order_ids)
        ]

        self.state["station_status"][station_id] = "failed"

        removed_batches: list[dict[str, Any]] = []
        compensations: list[dict[str, Any]] = []
        verification: list[dict[str, Any]] = []
        if affected_order_ids:
            removed_batches, compensations, verification = self._rollback_orders(
                affected_order_ids,
                reason=f"station_failure:{station_id}",
                event_id=event_id,
                version=version,
            )
            new_plan = self._localschedule(
                affected_order_ids,
                version=version,
                at=at,
            )
        else:
            new_plan = build_plan(
                dataset=self.state["dataset"],
                station_status=self.state["station_status"],
                batches=current_batches,
                version=version,
                event_time=at,
            )
        self.state["plan"] = new_plan

        diff = diff_plans(old_plan, new_plan)
        completed_batches = self._completed_batches()
        full_plan = build_full_replan(
            dataset=self.state["dataset"],
            station_status=self.state["station_status"],
            completed_batches=completed_batches,
            version=version,
            event_time=at,
        )
        reconciliation = self._make_reconciliation(
            event_id,
            new_plan,
            full_plan,
            event_seq=event_seq,
            version=version,
        )

        summary = new_plan["summary"]
        result = {
            "event_id": event_id,
            "event_seq": event_seq,
            "type": "station_failure",
            "at": at,
            "status": "applied",
            "version": version,
            "station_id": station_id,
            "direct_affected_orders": direct_order_ids,
            "affected_orders": affected_order_ids,
            "station_failure": {
                "station_id": station_id,
                "station_status": "failed",
                "previous_status": current_status,
                "already_failed": already_failed,
                "failed_station_batch_count": len(failed_station_batches),
                "failed_station_batches": failed_station_batches,
                "direct_affected_orders": direct_order_ids,
                "affected_orders": affected_order_ids,
                "indirect_affected_orders": indirect,
                "affected_batch_count": len(removed_batches),
                "affected_batches": [
                    {
                        "batch_id": batch["batch_id"],
                        "order_id": batch["order_id"],
                        "dish_id": batch["dish_id"],
                        "station_id": batch["station_id"],
                        "start": batch["start"],
                        "end": batch["end"],
                        "dispatch_seq": batch["dispatch_seq"],
                    }
                    for batch in removed_batches
                ],
            },
            "rollback": {
                "compensation_count": len(compensations),
                "compensations": compensations,
                "reverse_dispatch_order": [batch["batch_id"] for batch in removed_batches],
                "all_station_timelines_match": all(check["match"] for check in verification),
                "verification": verification,
            },
            "diff": diff,
            "reconciliation": self._reconciliation_summary(reconciliation),
            "plan_summary": summary,
        }
        return {
            "status": "applied",
            "result": result,
            "compensations": compensations,
            "reconciliation": reconciliation,
        }

    def _process_insertion(
        self,
        event: dict[str, Any],
        *,
        event_seq: int,
        event_id: str,
        version: int,
        at: int,
    ) -> dict[str, Any]:
        order = copy.deepcopy(event["order"])
        old_plan = copy.deepcopy(self.state["plan"])
        old_batches = plan_batches(old_plan)
        old_on_time = {row["order_id"]: bool(row["on_time"]) for row in old_plan["orders"]}
        completed_before = self._completed_batches()
        assessment = station_capacity_assessment(
            dataset=self.state["dataset"],
            station_status=self.state["station_status"],
            plan=old_plan,
            order=order,
            from_time=at,
        )
        compatible = [row for row in assessment if row["required_work"] > 0]
        tightest_station = compatible[0]["station_id"] if compatible else None

        tentative_dataset = copy.deepcopy(self.state["dataset"])
        tentative_dataset["orders"].append(copy.deepcopy(order))
        tentative_error: dict[str, Any] | None = None
        tentative_plan: dict[str, Any] | None = None
        try:
            tentative_plan = build_full_replan(
                dataset=tentative_dataset,
                station_status=self.state["station_status"],
                completed_batches=completed_before,
                version=version,
                event_time=at,
            )
        except SchedulingError as exc:
            tentative_error = {"reason": "no_available_station", "details": exc.details}

        rejection_reason: str | None = None
        constraint: dict[str, Any] = {}
        inserted_row: dict[str, Any] | None = None
        if tentative_error is not None:
            rejection_reason = "no_available_station"
            constraint = tentative_error
        else:
            assert tentative_plan is not None
            inserted_row = next(
                row for row in tentative_plan["orders"] if row["order_id"] == order["order_id"]
            )
            completion = inserted_row["predicted_completion"]
            if completion is None:
                rejection_reason = "no_available_station"
            elif completion > order["promised_at"]:
                rejection_reason = "inserted_order_deadline_missed"
                constraint = {
                    "predicted_completion": completion,
                    "promised_at": order["promised_at"],
                    "delay": completion - order["promised_at"],
                }
            else:
                newly_late = []
                tentative_rows = {row["order_id"]: row for row in tentative_plan["orders"]}
                for order_id, was_on_time in old_on_time.items():
                    row = tentative_rows.get(order_id)
                    if row is not None and was_on_time and not row["on_time"]:
                        newly_late.append(
                            {
                                "order_id": order_id,
                                "promised_at": row["promised_at"],
                                "predicted_completion": row["predicted_completion"],
                                "delay": row["delay"],
                            }
                        )
                if newly_late:
                    rejection_reason = "would_make_existing_orders_late"
                    constraint = {"newly_late_orders": newly_late}

        if rejection_reason is not None:
            new_plan = build_plan(
                dataset=self.state["dataset"],
                station_status=self.state["station_status"],
                batches=old_batches,
                version=version,
                event_time=at,
            )
            self.state["plan"] = new_plan
            diff = diff_plans(old_plan, new_plan)
            full_plan = build_full_replan(
                dataset=self.state["dataset"],
                station_status=self.state["station_status"],
                completed_batches=self._completed_batches(),
                version=version,
                event_time=at,
            )
            reconciliation = self._make_reconciliation(
                event_id,
                new_plan,
                full_plan,
                event_seq=event_seq,
                version=version,
            )
            result = {
                "event_id": event_id,
                "event_seq": event_seq,
                "type": "order_insert",
                "at": at,
                "status": "rejected",
                "version": version,
                "accepted": False,
                "reason": rejection_reason,
                "tightest_station": tightest_station,
                "insertion": {
                    "accepted": False,
                    "order_id": order["order_id"],
                    "reason": rejection_reason,
                    "constraint": constraint,
                    "tightest_station": tightest_station,
                    "capacity_assessment": assessment,
                },
                "rollback": {
                    "compensation_count": 0,
                    "compensations": [],
                    "reverse_dispatch_order": [],
                    "all_station_timelines_match": True,
                    "verification": [],
                },
                "diff": diff,
                "reconciliation": self._reconciliation_summary(reconciliation),
                "plan_summary": new_plan["summary"],
            }
            return {
                "status": "rejected",
                "result": result,
                "compensations": [],
                "reconciliation": reconciliation,
            }

        # Accepted insertion: add the order and locally replay the affected suffix.
        self.state["dataset"]["orders"].append(order)
        inserted_ids = {order["order_id"]} | self._partial_order_ids()
        affected_order_ids = self._suffix_orders(
            inserted_ids,
            orders=self.state["dataset"]["orders"],
        )
        removed_batches, compensations, verification = self._rollback_orders(
            affected_order_ids,
            reason=f"insertion_replan:{order['order_id']}",
            event_id=event_id,
            version=version,
        )
        new_plan = self._localschedule(
            affected_order_ids,
            version=version,
            at=at,
        )
        self.state["plan"] = new_plan
        diff = diff_plans(old_plan, new_plan)
        inserted_row = next(
            row for row in new_plan["orders"] if row["order_id"] == order["order_id"]
        )
        full_plan = build_full_replan(
            dataset=self.state["dataset"],
            station_status=self.state["station_status"],
            completed_batches=self._completed_batches(),
            version=version,
            event_time=at,
        )
        reconciliation = self._make_reconciliation(
            event_id,
            new_plan,
            full_plan,
            event_seq=event_seq,
            version=version,
        )
        result = {
            "event_id": event_id,
            "event_seq": event_seq,
            "type": "order_insert",
            "at": at,
            "status": "applied",
            "version": version,
            "accepted": True,
            "reason": None,
            "tightest_station": tightest_station,
            "affected_orders": affected_order_ids,
            "insertion": {
                "accepted": True,
                "order_id": order["order_id"],
                "reason": None,
                "tightest_station": tightest_station,
                "capacity_assessment": assessment,
                "affected_orders": affected_order_ids,
                "predicted_completion": inserted_row["predicted_completion"],
                "promised_at": order["promised_at"],
                "on_time": inserted_row["on_time"],
                "rollback_batch_count": len(removed_batches),
            },
            "rollback": {
                "compensation_count": len(compensations),
                "compensations": compensations,
                "reverse_dispatch_order": [batch["batch_id"] for batch in removed_batches],
                "all_station_timelines_match": all(check["match"] for check in verification),
                "verification": verification,
            },
            "diff": diff,
            "reconciliation": self._reconciliation_summary(reconciliation),
            "plan_summary": new_plan["summary"],
        }
        return {
            "status": "applied",
            "result": result,
            "compensations": compensations,
            "reconciliation": reconciliation,
        }

    # ------------------------------------------------------------------
    # Scheduling / rollback helpers
    # ------------------------------------------------------------------
    def _order_rank(self, order_id: str) -> int:
        orders = sorted(self.state["dataset"]["orders"], key=order_sort_key)
        for index, order in enumerate(orders):
            if order["order_id"] == order_id:
                return index
        return len(orders)

    def _partial_order_ids(self) -> set[str]:
        partial: set[str] = set()
        for order in self.state["plan"]["orders"]:
            statuses = {batch.get("status") for batch in order["batches"]}
            if "completed" in statuses and "dispatched" in statuses:
                partial.add(order["order_id"])
        return partial

    def _suffix_orders(
        self,
        seed_order_ids: set[str] | list[str],
        *,
        orders: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        seeds = set(seed_order_ids)
        if not seeds:
            return []
        source_orders = orders if orders is not None else self.state["dataset"]["orders"]
        ordered = sorted(source_orders, key=order_sort_key)
        seed_indices = [
            index for index, order in enumerate(ordered) if order["order_id"] in seeds
        ]
        if not seed_indices:
            return []
        return [order["order_id"] for order in ordered[min(seed_indices) :]]

    def _rollback_orders(
        self,
        order_ids: list[str],
        *,
        reason: str,
        event_id: str,
        version: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        order_id_set = set(order_ids)
        batches_before = plan_batches(self.state["plan"])
        to_remove = [
            copy.deepcopy(batch)
            for batch in batches_before
            if batch["order_id"] in order_id_set and batch.get("status") != "completed"
        ]
        to_remove.sort(key=lambda batch: (batch["dispatch_seq"], batch["batch_id"]), reverse=True)
        if not to_remove:
            return [], [], []

        removed_ids = {batch["batch_id"] for batch in to_remove}
        compensations: list[dict[str, Any]] = []
        for rollback_index, batch in enumerate(to_remove, start=1):
            self.state["compensation_seq"] = int(self.state.get("compensation_seq", 0)) + 1
            compensation_id = f"CMP-{self.state['compensation_seq']:06d}"
            batch_snapshot = {
                key: copy.deepcopy(value)
                for key, value in batch.items()
                if key != "timeline_before"
            }
            compensations.append(
                {
                    "compensation_id": compensation_id,
                    "event_id": event_id,
                    "version": version,
                    "rollback_index": rollback_index,
                    "batch_id": batch["batch_id"],
                    "order_id": batch["order_id"],
                    "dish_id": batch["dish_id"],
                    "station_id": batch["station_id"],
                    "released_interval": {"start": batch["start"], "end": batch["end"]},
                    "released_start": batch["start"],
                    "released_end": batch["end"],
                    "reason": reason,
                    "batch_snapshot": batch_snapshot,
                }
            )

        verification = rollback_verification(
            batches_before=batches_before,
            removed_batches=to_remove,
            station_ids=self.state["station_status"],
        )
        for order in self.state["plan"]["orders"]:
            order["batches"] = [
                batch for batch in order["batches"] if batch["batch_id"] not in removed_ids
            ]
        return to_remove, compensations, verification

    def _localschedule(
        self,
        affected_order_ids: list[str],
        *,
        version: int,
        at: int,
    ) -> dict[str, Any]:
        affected = set(affected_order_ids)
        preserved = plan_batches(self.state["plan"])
        next_seq = max((batch.get("dispatch_seq", 0) for batch in preserved), default=0) + 1
        orders_to_schedule = [
            order
            for order in self.state["dataset"]["orders"]
            if order["order_id"] in affected
        ]
        blocked_orders: list[dict[str, Any]] = []
        try:
            new_batches, _ = schedule_order_batches(
                dataset=self.state["dataset"],
                station_status=self.state["station_status"],
                preserved_batches=preserved,
                orders_to_schedule=orders_to_schedule,
                dispatch_seq_start=next_seq,
                allow_blocked=True,
                blocked_orders=blocked_orders,
            )
        except SchedulingError as exc:
            raise EngineRequestError(
                str(exc), status_code=409, details=exc.details
            ) from exc
        return build_plan(
            dataset=self.state["dataset"],
            station_status=self.state["station_status"],
            batches=preserved + new_batches,
            version=version,
            event_time=at,
            blocked_orders=blocked_orders,
        )

    def _completed_batches(self) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(batch)
            for batch in plan_batches(self.state["plan"])
            if batch.get("status") == "completed"
        ]

    def _make_reconciliation(
        self,
        event_id: str,
        local_plan: dict[str, Any],
        full_plan: dict[str, Any],
        *,
        event_seq: int,
        version: int,
    ) -> dict[str, Any]:
        report = reconcile_plans(local_plan, full_plan, event_id=event_id)
        report["event_seq"] = event_seq
        report["version"] = version
        return report

    @staticmethod
    def _reconciliation_summary(report: dict[str, Any]) -> dict[str, Any]:
        return {
            "consistent": report["consistent"],
            "orders_checked": report["orders_checked"],
            "divergent_order_count": report["divergent_order_count"],
            "first_divergence": report["first_divergence"],
        }
