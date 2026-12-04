"""Integer-slot scheduling kernel with preemption and checkpointable state."""

from __future__ import annotations

from typing import Any

import numpy as np

from . import COMPUTE_UNITS_PER_SLOT


class SchedulerEngine:
    """Deterministic round-based GPU scheduling engine.

    Timing convention
    -----------------
    Logical time is an integer slot boundary.  Slot ``t`` executes interval
    ``[t, t+1)``.  A request's ``compute`` value is its normalized integer
    workload: one active request consumes one compute unit per slot and needs
    exactly ``compute`` executed slots unless preempted.  Therefore its
    unconstrained completion from arrival ``a`` is ``a + compute`` and its
    initial slack is ``deadline - a - compute``.
    """

    def __init__(self, bundle: dict[str, Any], state: dict[str, Any] | None = None):
        self.bundle = bundle
        self.requests_by_id: dict[str, dict[str, Any]] = {
            request["request_id"]: request for request in bundle["requests"]
        }
        self.instances_by_id: dict[str, dict[str, Any]] = {
            instance["instance_id"]: instance for instance in bundle["instances"]
        }
        self.instance_order = [instance["instance_id"] for instance in bundle["instances"]]
        self.instance_index = {
            instance_id: index for index, instance_id in enumerate(self.instance_order)
        }
        self.feasible_map: dict[str, list[str]] = {
            request["request_id"]: list(request.get("feasible_instance_ids", []))
            for request in bundle["requests"]
        }
        self.no_fit_ids = {item["request_id"] for item in bundle.get("no_fit", [])}

        if state is None:
            self.horizon = self._default_horizon()
            self.memory_curve = np.zeros(
                (len(self.instance_order), self.horizon), dtype=np.int64
            )
            self.compute_curve = np.zeros(
                (len(self.instance_order), self.horizon), dtype=np.int64
            )
            self.state = self._initial_state()
        else:
            self.state = state
            self.horizon = int(state["horizon"])
            self.memory_curve = np.zeros(
                (len(self.instance_order), self.horizon), dtype=np.int64
            )
            self.compute_curve = np.zeros(
                (len(self.instance_order), self.horizon), dtype=np.int64
            )
            assignment_by_id = {
                segment["assignment_id"]: segment for segment in self.state["assignments"]
            }
            self.state["active"] = {
                assignment_id: assignment_by_id[assignment_id]
                for assignment_id in self.state.get("active", {})
                if assignment_id in assignment_by_id
            }
            self._rebuild_matrices_from_curves()

    def _default_horizon(self) -> int:
        if not self.requests_by_id:
            return 64
        max_deadline = max(int(request["deadline"]) for request in self.requests_by_id.values())
        total_compute = sum(int(request["compute"]) for request in self.requests_by_id.values())
        return max_deadline + total_compute + len(self.requests_by_id) * 2 + 64

    def _initial_state(self) -> dict[str, Any]:
        runtime: dict[str, dict[str, Any]] = {}
        for request_id, request in self.requests_by_id.items():
            if request_id in self.no_fit_ids:
                runtime[request_id] = {
                    "status": "NOFIT",
                    "remaining": int(request["compute"]),
                    "executed_units": 0,
                    "attempt_count": 0,
                    "preemption_count": 0,
                    "recovery_count": 0,
                    "first_start_round": None,
                    "last_start_round": None,
                    "completion_time": None,
                    "delay_candidate": False,
                    "open_preemption_id": None,
                    "current_assignment_id": None,
                }
            else:
                runtime[request_id] = {
                    "status": "FUTURE",
                    "remaining": int(request["compute"]),
                    "executed_units": 0,
                    "attempt_count": 0,
                    "preemption_count": 0,
                    "recovery_count": 0,
                    "first_start_round": None,
                    "last_start_round": None,
                    "completion_time": None,
                    "delay_candidate": False,
                    "open_preemption_id": None,
                    "current_assignment_id": None,
                }
        return {
            "schema_version": 1,
            "current_round": 0,
            "horizon": self.horizon,
            "pending_ids": [],
            "active": {},
            "runtime": runtime,
            "assignments": [],
            "curves": [],
            "preemptions": [],
            "recoveries": [],
            "completions": {},
            "sequence": {"assignment": 0, "preemption": 0, "recovery": 0},
            "finished": False,
            "stop_reason": None,
        }

    def _rebuild_matrices_from_curves(self) -> None:
        for row in self.state.get("curves", []):
            round_index = int(row["round"])
            for instance_row in row["instances"]:
                instance_id = instance_row["instance_id"]
                if instance_id not in self.instance_index:
                    continue
                index = self.instance_index[instance_id]
                self.memory_curve[index, round_index] = int(instance_row["memory_used"])
                self.compute_curve[index, round_index] = int(instance_row["compute_used"])

    @staticmethod
    def sort_key(request: dict[str, Any]) -> tuple[int, int, str]:
        return (int(request["slack"]), int(request["deadline"]), request["request_id"])

    def _request_key(self, request_id: str) -> tuple[int, int, str]:
        return self.sort_key(self.requests_by_id[request_id])

    def _add_reservation(
        self,
        round_index: int,
        segment: dict[str, Any],
        used_memory: list[int],
        used_compute: list[int],
        delta: int = 1,
    ) -> None:
        index = self.instance_index[segment["instance_id"]]
        memory_amount = int(segment["memory_required"]) * delta
        compute_amount = COMPUTE_UNITS_PER_SLOT * delta
        self.memory_curve[index, round_index] += memory_amount
        self.compute_curve[index, round_index] += compute_amount
        used_memory[index] += int(segment["memory_required"]) * delta
        used_compute[index] += COMPUTE_UNITS_PER_SLOT * delta

    def _remove_reservation(
        self,
        round_index: int,
        segment: dict[str, Any],
        used_memory: list[int],
        used_compute: list[int],
    ) -> None:
        self._add_reservation(
            round_index, segment, used_memory, used_compute, delta=-1
        )

    def _find_placement(
        self,
        request_id: str,
        round_index: int,
        used_memory: list[int],
        used_compute: list[int],
    ) -> str | None:
        request = self.requests_by_id[request_id]
        best_score: tuple[int, int, str] | None = None
        best_instance: str | None = None
        for instance_id in self.feasible_map.get(request_id, []):
            index = self.instance_index[instance_id]
            instance = self.instances_by_id[instance_id]
            memory_fits = (
                used_memory[index] + int(request["memory_required"])
                <= int(instance["memory_capacity"])
            )
            compute_fits = (
                used_compute[index] + COMPUTE_UNITS_PER_SLOT
                <= int(instance["compute_capacity"])
            )
            if not (memory_fits and compute_fits):
                continue
            score = (used_compute[index], used_memory[index], instance_id)
            if best_score is None or score < best_score:
                best_score = score
                best_instance = instance_id
        return best_instance

    def _select_victim(
        self,
        requester_id: str,
        round_index: int,
    ) -> dict[str, Any] | None:
        requester_key = self._request_key(requester_id)
        candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        feasible_instances = set(self.feasible_map.get(requester_id, []))
        for segment in self.state["active"].values():
            victim_id = segment["request_id"]
            victim_request = self.requests_by_id[victim_id]
            if not bool(victim_request.get("preemptible", True)):
                continue
            if segment["instance_id"] not in feasible_instances:
                continue
            victim_key = self._request_key(victim_id)
            # Smaller (slack, deadline, id) means higher priority.  Only a
            # strictly lower-priority active job may be evicted.
            if victim_key <= requester_key:
                continue
            candidates.append((victim_key, segment))
        if not candidates:
            return None
        # Evict the lowest-priority eligible job.  The tuple already applies
        # the required deadline/request-id tie ruling.
        _, victim_segment = max(candidates, key=lambda item: item[0])
        return victim_segment

    def _preempt(
        self,
        victim_segment: dict[str, Any],
        preemptor_id: str,
        round_index: int,
        used_memory: list[int],
        used_compute: list[int],
    ) -> dict[str, Any]:
        state = self.state
        victim_id = victim_segment["request_id"]
        runtime = state["runtime"][victim_id]
        state["sequence"]["preemption"] += 1
        preemption_id = f"P-{state['sequence']['preemption']:05d}"

        preemption = {
            "preemption_id": preemption_id,
            "request_id": victim_id,
            "preemptor_id": preemptor_id,
            "instance_id": victim_segment["instance_id"],
            "at_round": round_index,
            "slot": round_index,
            "remaining_amount": int(runtime["remaining"]),
            "executed_slots_before_preemption": int(victim_segment["executed_slots"]),
            "victim_priority_key": list(self._request_key(victim_id)),
            "preemptor_priority_key": list(self._request_key(preemptor_id)),
            "arbitration_rule": "higher priority = smaller (slack, deadline, request_id)",
            "recovery_id": None,
        }
        state["preemptions"].append(preemption)

        victim_segment["state"] = "PREEMPTED"
        victim_segment["end_round"] = round_index
        victim_segment["preemption_id"] = preemption_id
        victim_segment["remaining_at_preemption"] = int(runtime["remaining"])
        del state["active"][victim_segment["assignment_id"]]
        self._remove_reservation(
            round_index, victim_segment, used_memory, used_compute
        )

        runtime["status"] = "REQUEUED"
        runtime["preemption_count"] += 1
        runtime["open_preemption_id"] = preemption_id
        runtime["current_assignment_id"] = None
        state["pending_ids"].append(victim_id)
        return preemption

    def _preempt_until_placement(
        self,
        request_id: str,
        round_index: int,
        used_memory: list[int],
        used_compute: list[int],
    ) -> None:
        max_preemptions = max(1, len(self.state["active"]) + 1)
        for _ in range(max_preemptions):
            if self._find_placement(request_id, round_index, used_memory, used_compute) is not None:
                return
            victim = self._select_victim(request_id, round_index)
            if victim is None:
                return
            self._preempt(victim, request_id, round_index, used_memory, used_compute)

    def _allocate(
        self,
        request_id: str,
        instance_id: str,
        round_index: int,
        used_memory: list[int],
        used_compute: list[int],
    ) -> dict[str, Any]:
        state = self.state
        request = self.requests_by_id[request_id]
        runtime = state["runtime"][request_id]
        state["sequence"]["assignment"] += 1
        assignment_id = f"A-{state['sequence']['assignment']:05d}"
        runtime["attempt_count"] += 1

        segment: dict[str, Any] = {
            "assignment_id": assignment_id,
            "request_id": request_id,
            "attempt_no": int(runtime["attempt_count"]),
            "instance_id": instance_id,
            "model_version": request["model_version"],
            "start_round": round_index,
            "end_round": None,
            "remaining_before": int(runtime["remaining"]),
            "executed_slots": 0,
            "memory_required": int(request["memory_required"]),
            "compute_occupancy": COMPUTE_UNITS_PER_SLOT,
            "state": "ACTIVE",
            "preemption_id": runtime.get("open_preemption_id"),
            "recovery_id": None,
        }
        state["assignments"].append(segment)
        state["active"][assignment_id] = segment
        self._add_reservation(round_index, segment, used_memory, used_compute)

        runtime["status"] = "RUNNING"
        runtime["current_assignment_id"] = assignment_id
        runtime["last_start_round"] = round_index
        if runtime["first_start_round"] is None:
            runtime["first_start_round"] = round_index

        open_preemption_id = runtime.get("open_preemption_id")
        if open_preemption_id:
            preemption = next(
                item
                for item in state["preemptions"]
                if item["preemption_id"] == open_preemption_id
            )
            state["sequence"]["recovery"] += 1
            recovery_id = f"R-{state['sequence']['recovery']:05d}"
            slack_at_recovery = (
                int(request["deadline"]) - round_index - int(runtime["remaining"])
            )
            recovery = {
                "recovery_id": recovery_id,
                "request_id": request_id,
                "preemption_id": open_preemption_id,
                "recovery_round": round_index,
                "instance_id": instance_id,
                "wait_before_recovery": int(round_index - preemption["at_round"]),
                "remaining_at_recovery": int(runtime["remaining"]),
                "slack_at_recovery": int(slack_at_recovery),
                "delay_candidate": bool(slack_at_recovery < 0),
            }
            state["recoveries"].append(recovery)
            preemption["recovery_id"] = recovery_id
            segment["recovery_id"] = recovery_id
            runtime["recovery_count"] += 1
            if slack_at_recovery < 0:
                runtime["delay_candidate"] = True
            runtime["open_preemption_id"] = None

        return segment

    def _queueable(self, request_id: str) -> bool:
        if request_id in self.no_fit_ids:
            return False
        status = self.state["runtime"][request_id]["status"]
        return status in {"QUEUED", "REQUEUED"}

    def _build_curve_row(
        self,
        round_index: int,
        used_memory: list[int],
        used_compute: list[int],
    ) -> dict[str, Any]:
        instance_rows: list[dict[str, Any]] = []
        for index, instance in enumerate(self.bundle["instances"]):
            instance_id = instance["instance_id"]
            version_groups: dict[str, dict[str, Any]] = {}
            active_requests: list[dict[str, Any]] = []
            for segment in self.state["active"].values():
                if segment["instance_id"] != instance_id:
                    continue
                version = segment["model_version"]
                group = version_groups.setdefault(
                    version,
                    {
                        "model_version": version,
                        "memory_used": 0,
                        "compute_used": 0,
                        "request_ids": [],
                    },
                )
                group["memory_used"] += int(segment["memory_required"])
                group["compute_used"] += COMPUTE_UNITS_PER_SLOT
                group["request_ids"].append(segment["request_id"])
                active_requests.append(
                    {
                        "assignment_id": segment["assignment_id"],
                        "request_id": segment["request_id"],
                        "model_version": version,
                        "memory_occupancy": int(segment["memory_required"]),
                        "compute_occupancy": COMPUTE_UNITS_PER_SLOT,
                        "remaining_before_slot": int(segment["remaining_before"]),
                        "executed_slots": int(segment["executed_slots"]),
                    }
                )
            instance_rows.append(
                {
                    "instance_id": instance_id,
                    "memory_capacity": int(instance["memory_capacity"]),
                    "compute_capacity": int(instance["compute_capacity"]),
                    "memory_used": int(used_memory[index]),
                    "compute_used": int(used_compute[index]),
                    "version_groups": list(version_groups.values()),
                    "active_requests": active_requests,
                }
            )
        return {"round": round_index, "instances": instance_rows}

    def step(self) -> dict[str, Any]:
        state = self.state
        if state.get("finished"):
            return state["curves"][-1] if state["curves"] else {"round": 0}

        round_index = int(state["current_round"])
        if round_index >= int(state["horizon"]):
            state["finished"] = True
            state["stop_reason"] = "HORIZON_REACHED"
            return {"round": round_index, "stopped": True}

        used_memory = [0] * len(self.instance_order)
        used_compute = [0] * len(self.instance_order)

        # Continuing jobs from the previous slot reserve the current slot.
        for segment in list(state["active"].values()):
            self._add_reservation(round_index, segment, used_memory, used_compute)

        # Introduce arrivals at this logical boundary.
        for request_id, request in self.requests_by_id.items():
            runtime = state["runtime"][request_id]
            if runtime["status"] == "FUTURE" and int(request["arrival"]) == round_index:
                runtime["status"] = "QUEUED"
                state["pending_ids"].append(request_id)

        # Dynamic priority queue.  A request is attempted once per round; a
        # victim displaced during this round is appended and can be considered
        # immediately if another feasible slot exists.
        attempted: set[str] = set()
        while True:
            pending = [
                request_id
                for request_id in state["pending_ids"]
                if request_id not in attempted and self._queueable(request_id)
            ]
            if not pending:
                break
            pending.sort(key=self._request_key)
            request_id = pending[0]
            attempted.add(request_id)

            placement = self._find_placement(
                request_id, round_index, used_memory, used_compute
            )
            if placement is None:
                self._preempt_until_placement(
                    request_id, round_index, used_memory, used_compute
                )
                placement = self._find_placement(
                    request_id, round_index, used_memory, used_compute
                )
            if placement is not None:
                self._allocate(
                    request_id, placement, round_index, used_memory, used_compute
                )
                if request_id in state["pending_ids"]:
                    state["pending_ids"].remove(request_id)

        curve_row = self._build_curve_row(
            round_index, used_memory, used_compute
        )
        state["curves"].append(curve_row)

        # Execute the reserved integer slot and update remaining work.
        completed_now: list[dict[str, Any]] = []
        for assignment_id, segment in list(state["active"].items()):
            request_id = segment["request_id"]
            runtime = state["runtime"][request_id]
            segment["executed_slots"] += 1
            runtime["executed_units"] += COMPUTE_UNITS_PER_SLOT
            runtime["remaining"] -= COMPUTE_UNITS_PER_SLOT
            segment["remaining_after_slot"] = int(runtime["remaining"])

            if runtime["remaining"] == 0:
                completion_time = round_index + 1
                segment["state"] = "COMPLETED"
                segment["end_round"] = completion_time
                runtime["status"] = "COMPLETED"
                runtime["completion_time"] = completion_time
                completion = {
                    "request_id": request_id,
                    "completion_time": completion_time,
                    "first_start_round": runtime["first_start_round"],
                    "last_start_round": runtime["last_start_round"],
                    "final_instance_id": segment["instance_id"],
                    "final_assignment_id": assignment_id,
                    "executed_units": int(runtime["executed_units"]),
                    "attempt_count": int(runtime["attempt_count"]),
                }
                state["completions"][request_id] = completion
                completed_now.append(completion)
                del state["active"][assignment_id]

        state["current_round"] = round_index + 1
        all_arrived = all(
            runtime["status"] != "FUTURE" for runtime in state["runtime"].values()
        )
        if all_arrived and not state["pending_ids"] and not state["active"]:
            state["finished"] = True
            state["stop_reason"] = "ALL_COMPLETED"

        curve_row["completed_now"] = completed_now
        return curve_row

    def run_to_completion(self, max_rounds: int | None = None) -> None:
        processed = 0
        while not self.state["finished"]:
            self.step()
            processed += 1
            if max_rounds is not None and processed >= max_rounds:
                break
