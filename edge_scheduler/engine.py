"""Discrete logical-time execution engine for adaptive and round-robin runs."""

from __future__ import annotations

import copy
import math
from typing import Any

from .scoring import (
    execution_rate_rows_per_tick,
    node_is_available,
    projected_shard_finish,
    remaining_memory,
    remaining_slots,
    score_ranking,
)
from .validation import validate_jobs

MAX_SHARDS_PER_JOB = 8
MIN_SHARD_MEMORY_MB = 16.0
RESCHEDULE_COOLDOWN_TICKS = 4


def _ceil_div(numerator: int, denominator: int) -> int:
    return (int(numerator) + int(denominator) - 1) // int(denominator)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


class Engine:
    """Simulate one scheduling policy over a generated scenario."""

    STATE_VERSION = 1

    def __init__(
        self,
        scenario: dict[str, Any],
        policy: str = "adaptive",
        validation: dict[str, Any] | None = None,
    ) -> None:
        if policy not in {"adaptive", "round_robin"}:
            raise ValueError("policy must be adaptive or round_robin")
        self.scenario = copy.deepcopy(scenario)
        self.policy = policy
        self.horizon = int(self.scenario["meta"]["horizon_ticks"])
        self.reference_rows = int(self.scenario["meta"].get("reference_rows", 10_000))
        self.window_ticks = int(self.scenario["meta"].get("window_ticks", 5))
        self.validation = copy.deepcopy(
            validation
            if validation is not None
            else validate_jobs(self.scenario["jobs"], self.scenario["nodes"])
        )
        self.time = 0.0
        self.nodes: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.diagnostics: list[dict[str, Any]] = []
        self._diagnostic_keys: set[str] = set()
        self.reschedule_events: list[dict[str, Any]] = []
        self.allocation_trace: list[dict[str, Any]] = []
        self.round_robin_cursor: dict[str, int] = {}
        self.finalized = False

        for spec in self.scenario["nodes"]:
            joined = int(spec.get("joined_at", 0)) <= 0
            online = joined and bool(spec.get("online_initial", True))
            load_sequence = spec.get("load_sequence", [])
            initial_load = (
                float(load_sequence[0])
                if load_sequence and not spec.get("sensor_missing")
                else None
            )
            self.nodes[spec["id"]] = {
                "spec": spec,
                "joined": joined,
                "online": online,
                "failed": not bool(spec.get("online_initial", True)) and joined,
                "current_load": initial_load,
                "load_window": [initial_load] if initial_load is not None else [],
                "current_latency_ms": float(spec["center_latency_ms"]),
                "reserved_slots": 0,
                "reserved_memory_mb": 0.0,
                "completed_shards": 0,
            }

        for job in self.validation["valid_jobs"]:
            self.jobs[job["id"]] = {
                "spec": copy.deepcopy(job),
                "status": "pending",
                "shards": [],
                "initial_plan": None,
                "latest_eta": None,
                "final_finish": None,
                "last_reschedule_tick": -10_000.0,
                "reschedule_count": 0,
                "waiting_reason": None,
            }

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    def to_state(self) -> dict[str, Any]:
        return {
            "state_version": self.STATE_VERSION,
            "policy": self.policy,
            "time": self.time,
            "horizon": self.horizon,
            "scenario": copy.deepcopy(self.scenario),
            "validation": copy.deepcopy(self.validation),
            "nodes": copy.deepcopy(self.nodes),
            "jobs": copy.deepcopy(self.jobs),
            "diagnostics": copy.deepcopy(self.diagnostics),
            "diagnostic_keys": sorted(self._diagnostic_keys),
            "reschedule_events": copy.deepcopy(self.reschedule_events),
            "allocation_trace": copy.deepcopy(self.allocation_trace),
            "round_robin_cursor": copy.deepcopy(self.round_robin_cursor),
            "finalized": self.finalized,
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> Engine:
        if state.get("state_version") != cls.STATE_VERSION:
            raise ValueError("unsupported engine state version")
        engine = cls.__new__(cls)
        engine.scenario = copy.deepcopy(state["scenario"])
        engine.policy = state["policy"]
        engine.horizon = int(state["horizon"])
        engine.reference_rows = int(
            engine.scenario["meta"].get("reference_rows", 10_000)
        )
        engine.window_ticks = int(engine.scenario["meta"].get("window_ticks", 5))
        engine.validation = copy.deepcopy(state["validation"])
        engine.time = float(state["time"])
        engine.nodes = copy.deepcopy(state["nodes"])
        engine.jobs = copy.deepcopy(state["jobs"])
        engine.diagnostics = copy.deepcopy(state["diagnostics"])
        engine._diagnostic_keys = set(state.get("diagnostic_keys", []))
        engine.reschedule_events = copy.deepcopy(state["reschedule_events"])
        engine.allocation_trace = copy.deepcopy(state["allocation_trace"])
        engine.round_robin_cursor = copy.deepcopy(state.get("round_robin_cursor", {}))
        engine.finalized = bool(state.get("finalized", False))
        return engine

    # ------------------------------------------------------------------
    # Diagnostics and event handling
    # ------------------------------------------------------------------

    def _add_diagnostic(
        self,
        job: dict[str, Any] | None,
        code: str,
        reason: str,
        *,
        details: dict[str, Any] | None = None,
        actions: list[str] | None = None,
        tick: float | None = None,
        dedupe_key: str | None = None,
    ) -> None:
        when = float(self.time if tick is None else tick)
        job_id = job["spec"]["id"] if job is not None else None
        key = dedupe_key or f"{job_id}:{code}"
        if key in self._diagnostic_keys:
            return
        self._diagnostic_keys.add(key)
        self.diagnostics.append(
            {
                "job_id": job_id,
                "code": code,
                "severity": "error"
                if code
                in {
                    "NO_AVAILABLE_NODE",
                    "MEMORY_LIMIT_EXCEEDED",
                    "CPU_SLOTS_EXHAUSTED",
                    "DEADLINE_TOO_TIGHT",
                    "DEADLINE_MISSED",
                    "HORIZON_REACHED",
                }
                else "warning",
                "tick": round(when, 6),
                "reason": reason,
                "details": details or {},
                "suggested_actions": actions
                or ["Inspect the job constraints and retry after capacity changes."],
            }
        )

    def _active_events(self, tick: float, event_type: str) -> list[dict[str, Any]]:
        active: list[dict[str, Any]] = []
        for event in self.scenario.get("events", []):
            if event.get("type") != event_type:
                continue
            start = float(event.get("at", 0))
            duration = max(0.0, _safe_float(event.get("duration", 1), 1.0))
            end = start + duration
            if start <= tick < end:
                active.append(event)
        return active

    def _apply_events(self, tick: float) -> list[dict[str, Any]]:
        applied: list[dict[str, Any]] = []
        for event in self.scenario.get("events", []):
            if abs(float(event.get("at", -1)) - tick) > 1e-9:
                continue
            node = self.nodes.get(event.get("node_id"))
            if event["type"] == "node_join" and node is not None:
                node["joined"] = True
                node["online"] = True
                node["failed"] = False
            elif event["type"] == "node_failure" and node is not None:
                node["failed"] = True
                node["online"] = False
            elif event["type"] == "node_recover" and node is not None:
                node["failed"] = False
                node["online"] = node["joined"]
            applied.append(event)

        for node in self.nodes.values():
            spec = node["spec"]
            if not node["joined"] and tick >= float(spec.get("joined_at", 0)):
                node["joined"] = True
                node["online"] = bool(spec.get("online_initial", True))
        return applied

    def _refresh_node_telemetry(self, tick: float) -> None:
        for node in self.nodes.values():
            spec = node["spec"]
            latency = float(spec["center_latency_ms"])
            for event in self._active_events(tick, "network_jitter"):
                if event.get("node_id") == spec["id"]:
                    latency += _safe_float(event.get("latency_delta_ms", 0.0))
            node["current_latency_ms"] = max(0.0, latency)

            if spec.get("sensor_missing"):
                node["current_load"] = None
                node["load_window"] = []
                continue

            sequence = spec.get("load_sequence", [])
            if sequence:
                index = min(int(tick), len(sequence) - 1)
                load = float(sequence[index])
            else:
                load = 0.0
            for event in self._active_events(tick, "load_spike"):
                if event.get("node_id") == spec["id"]:
                    load += _safe_float(event.get("load_delta", 0.0))
            load = min(1.0, max(0.0, load))
            node["current_load"] = load
            window = list(node.get("load_window", []))
            window.append(round(load, 6))
            node["load_window"] = window[-self.window_ticks :]

    # ------------------------------------------------------------------
    # Planning and allocation
    # ------------------------------------------------------------------

    def _region_candidates(
        self,
        job: dict[str, Any],
        node_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        allowed = node_ids
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            if allowed is not None and node_id not in allowed:
                continue
            if node["spec"].get("region") != job["region"]:
                continue
            if node_is_available(node, self.time):
                candidates.append(node)
        return candidates

    def _recommend_shard_count(
        self,
        job: dict[str, Any],
        candidates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        spec = job["spec"]
        rows = int(spec["scan_rows"])
        target_rows = int(self.scenario["meta"].get("target_rows_per_shard", 6_000))
        by_rows = _ceil_div(rows, target_rows)
        rates = [
            execution_rate_rows_per_tick(node, spec["kind"], self.reference_rows)
            for node in candidates
        ]
        fastest_rate = max(rates, default=0.0)
        deadline_budget = max(1.0, float(spec["deadline"]) - self.time)
        useful_rate = max(1.0, fastest_rate * 0.78)
        by_deadline = max(
            1, _ceil_div(rows, max(1, int(useful_rate * deadline_budget)))
        )
        available_slots = sum(remaining_slots(node) for node in candidates)
        max_shards = min(MAX_SHARDS_PER_JOB, available_slots)
        if max_shards <= 0:
            return {
                "by_rows": by_rows,
                "by_deadline": by_deadline,
                "available_cpu_slots": available_slots,
                "capacity_cap": 0,
                "recommended": 0,
                "reason": "no free CPU slot in the target region",
                "fastest_rate_rows_per_tick": round(fastest_rate, 6),
            }

        recommended = max(1, min(MAX_SHARDS_PER_JOB, max(by_rows, by_deadline)))
        recommended = min(recommended, max_shards)

        job_memory = float(spec.get("memory_mb", 0.0))
        max_region_free_memory = max(
            (remaining_memory(node) for node in candidates), default=0.0
        )
        expanded_for_memory = False
        while (
            recommended < max_shards
            and max(MIN_SHARD_MEMORY_MB, math.ceil(job_memory / recommended))
            > max_region_free_memory
        ):
            recommended += 1
            expanded_for_memory = True

        return {
            "by_rows": by_rows,
            "by_deadline": by_deadline,
            "available_cpu_slots": available_slots,
            "capacity_cap": max_shards,
            "recommended": recommended,
            "row_target_per_shard": target_rows,
            "fastest_rate_rows_per_tick": round(fastest_rate, 6),
            "deadline_budget_ticks": round(deadline_budget, 6),
            "expanded_for_memory": expanded_for_memory,
            "reason": (
                "deadline pressure dominates"
                if by_deadline > by_rows
                else "row volume dominates"
            ),
        }

    @staticmethod
    def _partition_rows(total_rows: int, shard_count: int) -> list[int]:
        base, extra = divmod(int(total_rows), int(shard_count))
        return [base + (1 if index < extra else 0) for index in range(shard_count)]

    @staticmethod
    def _shard_memory(job_memory: float, shard_count: int) -> float:
        return float(max(MIN_SHARD_MEMORY_MB, math.ceil(job_memory / shard_count)))

    def _reserve(self, node: dict[str, Any], memory_mb: float) -> None:
        node["reserved_slots"] = int(node.get("reserved_slots", 0)) + 1
        node["reserved_memory_mb"] = float(node.get("reserved_memory_mb", 0.0)) + float(
            memory_mb
        )

    def _release(self, shard: dict[str, Any]) -> None:
        if not shard.get("resource_reserved"):
            return
        node = self.nodes.get(shard.get("node_id"))
        if node is not None:
            node["reserved_slots"] = max(0, int(node.get("reserved_slots", 0)) - 1)
            node["reserved_memory_mb"] = max(
                0.0,
                float(node.get("reserved_memory_mb", 0.0))
                - float(shard.get("memory_mb", 0.0)),
            )
        shard["resource_reserved"] = False

    def _rollback_assignments(self, shards: list[dict[str, Any]]) -> None:
        for shard in shards:
            self._release(shard)
            shard["resource_reserved"] = False

    def _available_capacity_reason(
        self,
        job: dict[str, Any],
        candidates: list[dict[str, Any]],
        shard_memory: float,
    ) -> tuple[str, str]:
        if not candidates:
            return (
                "NO_AVAILABLE_NODE",
                f"all nodes in region {job['region']} are offline, unjoined, or absent",
            )
        if not any(remaining_slots(node) > 0 for node in candidates):
            return (
                "CPU_SLOTS_EXHAUSTED",
                f"all CPU slots in region {job['region']} are reserved",
            )
        if not any(
            remaining_memory(node) + 1e-9 >= shard_memory for node in candidates
        ):
            return (
                "MEMORY_LIMIT_EXCEEDED",
                (
                    f"no node in region {job['region']} can hold a "
                    f"{shard_memory:.1f} MB shard"
                ),
            )
        return (
            "CPU_SLOTS_EXHAUSTED",
            f"no node in region {job['region']} has both a slot and enough memory",
        )

    def _schedule_adaptive_job(self, job: dict[str, Any]) -> bool:
        spec = job["spec"]
        if self.time >= float(spec["deadline"]):
            job["status"] = "failed"
            self._add_diagnostic(
                job,
                "DEADLINE_MISSED",
                "deadline elapsed before the job could be assigned",
                details={"deadline": spec["deadline"], "tick": self.time},
                actions=[
                    "Relax the deadline or add capacity in the target region.",
                    "Split the query into smaller row ranges.",
                ],
            )
            return False

        candidates = self._region_candidates(spec)
        recommendation = self._recommend_shard_count(job, candidates)
        shard_count = int(recommendation["recommended"])
        if shard_count <= 0:
            shard_memory = self._shard_memory(float(spec.get("memory_mb", 0.0)), 1)
            code, reason = self._available_capacity_reason(
                spec, candidates, shard_memory
            )
            job["status"] = "waiting"
            job["waiting_reason"] = code
            self._add_diagnostic(
                job,
                code,
                reason,
                details={
                    "tick": self.time,
                    "region": spec["region"],
                    "recommendation": recommendation,
                },
                actions=[
                    "Wait for running shards to release resources.",
                    "Add a node in the target region or increase CPU slots.",
                ],
            )
            return False

        row_parts = self._partition_rows(int(spec["scan_rows"]), shard_count)
        shard_memory = self._shard_memory(
            float(spec.get("memory_mb", 0.0)), shard_count
        )
        if not any(
            remaining_memory(node) + 1e-9 >= shard_memory for node in candidates
        ):
            code, reason = self._available_capacity_reason(
                spec, candidates, shard_memory
            )
            job["status"] = "waiting"
            job["waiting_reason"] = code
            self._add_diagnostic(
                job,
                code,
                reason,
                details={
                    "tick": self.time,
                    "required_shard_memory_mb": shard_memory,
                },
                actions=[
                    "Increase node memory limits.",
                    "Reduce the query scan range or working set.",
                ],
            )
            return False

        planned: list[dict[str, Any]] = []
        for index, rows in enumerate(row_parts):
            ranking = score_ranking(
                self.nodes,
                spec,
                self.time,
                require_slot=True,
                require_memory_mb=shard_memory,
            )
            if not ranking:
                self._rollback_assignments(planned)
                code, reason = self._available_capacity_reason(
                    spec, candidates, shard_memory
                )
                job["status"] = "waiting"
                job["waiting_reason"] = code
                self._add_diagnostic(
                    job,
                    code,
                    reason,
                    details={
                        "tick": self.time,
                        "unallocated_shard_index": index,
                        "required_shard_memory_mb": shard_memory,
                    },
                    actions=[
                        "Wait for capacity to become free.",
                        "Add CPU slots or memory to the target region.",
                    ],
                )
                return False
            chosen = ranking[0]
            node = self.nodes[chosen["node_id"]]
            shard_id = f"{spec['id']}:s{index + 1:02d}"
            shard = {
                "id": shard_id,
                "index": index + 1,
                "rows_total": int(rows),
                "rows_done": 0.0,
                "node_id": chosen["node_id"],
                "memory_mb": shard_memory,
                "created_at": self.time,
                "start_tick": self.time,
                "done_tick": None,
                "progress_window": [],
                "resource_reserved": True,
                "migrations": [],
                "selected_score": chosen["score"],
                "selected_breakdown": chosen["breakdown"],
                "candidate_ranking": [
                    {
                        "rank": candidate["rank"],
                        "node_id": candidate["node_id"],
                        "score": candidate["score"],
                        "degraded": candidate["breakdown"]["degraded"],
                    }
                    for candidate in ranking
                ],
                "projected_finish": self.time
                + rows
                / execution_rate_rows_per_tick(node, spec["kind"], self.reference_rows),
            }
            self._reserve(node, shard_memory)
            planned.append(shard)

        estimated_finish = max(float(shard["projected_finish"]) for shard in planned)
        job["shards"] = planned
        job["status"] = "running"
        job["waiting_reason"] = None
        job["latest_eta"] = estimated_finish
        job["initial_plan"] = {
            "strategy": "adaptive_greedy_score",
            "tick": self.time,
            "region": spec["region"],
            "shard_recommendation": recommendation,
            "shard_memory_mb": shard_memory,
            "shards": [
                {
                    "shard_id": shard["id"],
                    "node_id": shard["node_id"],
                    "rows_total": shard["rows_total"],
                    "memory_mb": shard["memory_mb"],
                    "projected_finish": round(float(shard["projected_finish"]), 6),
                    "score": shard["selected_score"],
                    "score_breakdown": shard["selected_breakdown"],
                    "candidate_ranking": shard["candidate_ranking"],
                }
                for shard in planned
            ],
            "estimated_finish": round(estimated_finish, 6),
        }
        if estimated_finish > float(spec["deadline"]) + 1e-9:
            self._add_diagnostic(
                job,
                "DEADLINE_TOO_TIGHT",
                "the best initial assignment is projected to miss the deadline",
                details={
                    "estimated_finish": round(estimated_finish, 6),
                    "deadline": spec["deadline"],
                    "overrun_ticks": round(
                        estimated_finish - float(spec["deadline"]), 6
                    ),
                    "recommended_shards": shard_count,
                },
                actions=[
                    "Add CPU slots or a faster node in the target region.",
                    "Relax the deadline or reduce scan_rows.",
                ],
            )
        return True

    def _schedule_round_robin_job(self, job: dict[str, Any]) -> bool:
        spec = job["spec"]
        if self.time >= float(spec["deadline"]):
            job["status"] = "failed"
            self._add_diagnostic(
                job,
                "DEADLINE_MISSED",
                "deadline elapsed before static round-robin assignment",
                details={"deadline": spec["deadline"], "tick": self.time},
                actions=["Relax the deadline or add capacity in the region."],
            )
            return False

        candidates = self._region_candidates(spec)
        recommendation = self._recommend_shard_count(job, candidates)
        requested_shards = int(recommendation["recommended"])
        if requested_shards <= 0:
            shard_memory = self._shard_memory(float(spec.get("memory_mb", 0.0)), 1)
            code, reason = self._available_capacity_reason(
                spec, candidates, shard_memory
            )
            job["status"] = "waiting"
            job["waiting_reason"] = code
            self._add_diagnostic(
                job,
                code,
                reason,
                details={"tick": self.time, "region": spec["region"]},
                actions=["Wait for capacity or add a node in the region."],
            )
            return False

        region = spec["region"]
        ordered_ids = [node["spec"]["id"] for node in candidates]
        if not ordered_ids:
            code, reason = self._available_capacity_reason(
                spec, candidates, shard_memory
            )
            job["status"] = "waiting"
            job["waiting_reason"] = code
            self._add_diagnostic(
                job,
                code,
                reason,
                details={"tick": self.time, "region": region},
                actions=["Bring at least one node in the region online."],
            )
            return False

        cursor = int(self.round_robin_cursor.get(region, 0))
        chosen: dict[str, Any] | None = None
        chosen_offset = 0
        shard_count = 0
        shard_memory = 0.0
        for offset in range(len(ordered_ids)):
            node_id = ordered_ids[(cursor + offset) % len(ordered_ids)]
            node = self.nodes[node_id]
            if not node_is_available(node, self.time):
                continue
            slots = remaining_slots(node)
            if slots <= 0:
                continue
            candidate_shards = min(requested_shards, slots)
            candidate_memory = self._shard_memory(
                float(spec.get("memory_mb", 0.0)), candidate_shards
            )
            if remaining_memory(node) + 1e-9 < candidate_memory:
                continue
            chosen = node
            chosen_offset = offset
            shard_count = candidate_shards
            shard_memory = candidate_memory
            break
        if chosen is None:
            code, reason = self._available_capacity_reason(
                spec,
                candidates,
                self._shard_memory(float(spec.get("memory_mb", 0.0)), 1),
            )
            job["status"] = "waiting"
            job["waiting_reason"] = code
            self._add_diagnostic(
                job,
                code,
                reason,
                details={"tick": self.time, "region": region},
                actions=["Wait for a node with enough slots and memory."],
            )
            return False

        row_parts = self._partition_rows(int(spec["scan_rows"]), shard_count)
        planned: list[dict[str, Any]] = []
        for index, rows in enumerate(row_parts):
            if remaining_slots(chosen) <= 0 or (
                remaining_memory(chosen) + 1e-9 < shard_memory
            ):
                self._rollback_assignments(planned)
                code, reason = self._available_capacity_reason(
                    spec, candidates, shard_memory
                )
                job["status"] = "waiting"
                job["waiting_reason"] = code
                self._add_diagnostic(
                    job,
                    code,
                    reason,
                    details={
                        "tick": self.time,
                        "unallocated_shard_index": index,
                    },
                    actions=["Wait for capacity or add node resources."],
                )
                return False
            shard_id = f"{spec['id']}:s{index + 1:02d}"
            shard = {
                "id": shard_id,
                "index": index + 1,
                "rows_total": int(rows),
                "rows_done": 0.0,
                "node_id": chosen["spec"]["id"],
                "memory_mb": shard_memory,
                "created_at": self.time,
                "start_tick": self.time,
                "done_tick": None,
                "progress_window": [],
                "resource_reserved": True,
                "migrations": [],
                "selected_score": None,
                "selected_breakdown": None,
                "candidate_ranking": None,
                "projected_finish": self.time
                + rows
                / execution_rate_rows_per_tick(
                    chosen, spec["kind"], self.reference_rows
                ),
            }
            self._reserve(chosen, shard_memory)
            planned.append(shard)
        cursor = (cursor + chosen_offset + 1) % len(ordered_ids)
        self.round_robin_cursor[region] = cursor

        estimated_finish = max(float(shard["projected_finish"]) for shard in planned)
        job["shards"] = planned
        job["status"] = "running"
        job["waiting_reason"] = None
        job["latest_eta"] = estimated_finish
        job["initial_plan"] = {
            "strategy": "static_round_robin",
            "tick": self.time,
            "region": region,
            "shard_recommendation": recommendation,
            "static_selected_node": chosen["spec"]["id"],
            "static_shard_count_cap": shard_count,
            "shard_memory_mb": shard_memory,
            "round_robin_cursor_after": cursor,
            "shards": [
                {
                    "shard_id": shard["id"],
                    "node_id": shard["node_id"],
                    "rows_total": shard["rows_total"],
                    "memory_mb": shard["memory_mb"],
                    "projected_finish": round(float(shard["projected_finish"]), 6),
                }
                for shard in planned
            ],
            "estimated_finish": round(estimated_finish, 6),
        }
        if estimated_finish > float(spec["deadline"]) + 1e-9:
            self._add_diagnostic(
                job,
                "DEADLINE_TOO_TIGHT",
                "the static round-robin assignment is projected to miss the deadline",
                details={
                    "estimated_finish": round(estimated_finish, 6),
                    "deadline": spec["deadline"],
                },
                actions=["Relax the deadline or add capacity."],
            )
        return True

    def _schedule_ready_jobs(self) -> None:
        job_ids = sorted(self.jobs)
        if self.policy == "adaptive":
            job_ids.sort(
                key=lambda job_id: (
                    float(self.jobs[job_id]["spec"].get("deadline", 0)),
                    float(self.jobs[job_id]["spec"].get("arrival", 0)),
                    -int(self.jobs[job_id]["spec"].get("priority", 0)),
                    job_id,
                )
            )
        for job_id in job_ids:
            job = self.jobs[job_id]
            if job["status"] not in {"pending", "waiting"}:
                continue
            spec = job["spec"]
            if float(spec.get("arrival", 0)) > self.time + 1e-9:
                continue
            if self.policy == "adaptive":
                self._schedule_adaptive_job(job)
            else:
                self._schedule_round_robin_job(job)

    # ------------------------------------------------------------------
    # Rescheduling
    # ------------------------------------------------------------------

    def _project_job(
        self, job: dict[str, Any]
    ) -> tuple[float | None, list[dict[str, Any]]]:
        projections: list[dict[str, Any]] = []
        for shard in job["shards"]:
            if shard.get("done_tick") is not None:
                continue
            node = self.nodes.get(shard["node_id"])
            if node is None:
                eta = None
            else:
                eta = projected_shard_finish(
                    shard,
                    node,
                    job["spec"]["kind"],
                    self.time,
                    self.reference_rows,
                )
            projections.append(
                {
                    "shard_id": shard["id"],
                    "node_id": shard["node_id"],
                    "eta": eta,
                    "rows_done": round(float(shard["rows_done"]), 6),
                    "rows_remaining": round(
                        max(
                            0.0, float(shard["rows_total"]) - float(shard["rows_done"])
                        ),
                        6,
                    ),
                }
            )
        if not projections:
            return None, projections
        finite = [item["eta"] for item in projections if item["eta"] is not None]
        if len(finite) != len(projections):
            return None, projections
        return max(float(value) for value in finite), projections

    def _maybe_reschedule(self) -> None:
        if self.policy != "adaptive":
            return
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            if job["status"] != "running":
                continue
            projected_finish, projections = self._project_job(job)
            deadline = float(job["spec"]["deadline"])
            unavailable = [item for item in projections if item["eta"] is None]
            if (
                not unavailable
                and self.time - float(job["last_reschedule_tick"])
                < RESCHEDULE_COOLDOWN_TICKS
            ):
                continue
            late = [
                item
                for item in projections
                if item["eta"] is None or float(item["eta"]) > deadline + 1e-9
            ]
            if not late and (
                projected_finish is None or projected_finish <= deadline + 1e-9
            ):
                continue
            if not late:
                slowest = max(
                    projections,
                    key=lambda item: (
                        float(item["eta"]) if item["eta"] is not None else 1e308
                    ),
                )
                late = [slowest]

            before_eta = projected_finish
            migrations: list[dict[str, Any]] = []
            unmigrated: list[dict[str, Any]] = []
            ordered_late = sorted(
                late,
                key=lambda item: (
                    item["eta"] is not None,
                    -(float(item["eta"]) if item["eta"] is not None else 1e308),
                    item["shard_id"],
                ),
            )
            shard_by_id = {shard["id"]: shard for shard in job["shards"]}
            for item in ordered_late:
                shard = shard_by_id[item["shard_id"]]
                old_node_id = shard["node_id"]
                ranking = score_ranking(
                    self.nodes,
                    job["spec"],
                    self.time,
                    require_slot=True,
                    require_memory_mb=float(shard["memory_mb"]),
                    exclude_node_ids={old_node_id},
                )
                if not ranking:
                    unmigrated.append(
                        {
                            "shard_id": shard["id"],
                            "from_node": old_node_id,
                            "reason": "NO_ALTERNATIVE_NODE_WITH_SLOT_AND_MEMORY",
                        }
                    )
                    continue
                target = ranking[0]
                target_node = self.nodes[target["node_id"]]
                old_node = self.nodes.get(old_node_id)
                self._release(shard)
                old_done = float(shard["rows_done"])
                shard["node_id"] = target["node_id"]
                shard["progress_window"] = []
                shard["resource_reserved"] = True
                self._reserve(target_node, float(shard["memory_mb"]))
                migration = {
                    "shard_id": shard["id"],
                    "from_node": old_node_id,
                    "to_node": target["node_id"],
                    "rows_done_preserved": round(old_done, 6),
                    "rows_processed_reset": 0.0,
                    "target_score": target["score"],
                    "target_rank": target["rank"],
                    "target_score_breakdown": target["breakdown"],
                    "old_node_online": (
                        bool(old_node.get("online", False))
                        if old_node is not None
                        else False
                    ),
                    "projected_finish_before": item["eta"],
                }
                shard["migrations"].append(
                    {
                        "tick": self.time,
                        "from_node": old_node_id,
                        "to_node": target["node_id"],
                        "rows_done_preserved": round(old_done, 6),
                    }
                )
                migrations.append(migration)

            after_eta, _ = self._project_job(job)
            job["last_reschedule_tick"] = self.time
            if migrations:
                job["reschedule_count"] = int(job["reschedule_count"]) + 1
            trigger_condition = (
                "node_unavailable"
                if unavailable
                else "projected_finish_exceeds_deadline"
            )
            event = {
                "tick": self.time,
                "job_id": job["spec"]["id"],
                "trigger": {
                    "condition": trigger_condition,
                    "window_ticks": self.window_ticks,
                    "projected_finish_before": before_eta,
                    "deadline": deadline,
                    "overrun_ticks": (
                        None if before_eta is None else round(before_eta - deadline, 6)
                    ),
                    "shard_projections": [
                        {
                            **projection,
                            "eta": (
                                None
                                if projection["eta"] is None
                                else round(float(projection["eta"]), 6)
                            ),
                        }
                        for projection in projections
                    ],
                },
                "late_shards": [item["shard_id"] for item in late],
                "migrations": migrations,
                "unmigrated": unmigrated,
                "projected_finish_after": after_eta,
                "untouched_shards": [
                    shard["id"]
                    for shard in job["shards"]
                    if shard["id"] not in {item["shard_id"] for item in late}
                ],
            }
            self.reschedule_events.append(event)
            job["latest_eta"] = after_eta

            if not migrations:
                self._add_diagnostic(
                    job,
                    "RESCHEDULE_NO_TARGET",
                    "deadline pressure was detected but no safe migration target existed",
                    details={
                        "tick": self.time,
                        "late_shards": [item["shard_id"] for item in late],
                        "unmigrated": unmigrated,
                        "region": job["spec"]["region"],
                    },
                    actions=[
                        "Check whether all nodes in the region are failed or full.",
                        "Add capacity or relax the deadline before retrying.",
                    ],
                    dedupe_key=f"{job['spec']['id']}:RESCHEDULE_NO_TARGET:{self.time}",
                )
            elif after_eta is not None and after_eta > deadline + 1e-9:
                self._add_diagnostic(
                    job,
                    "RESCHEDULE_STILL_LATE",
                    "rescheduling improved the ETA but still exceeds the deadline",
                    details={
                        "tick": self.time,
                        "projected_finish_after": after_eta,
                        "deadline": deadline,
                    },
                    actions=[
                        "Increase parallel slots or reduce the scan range.",
                        "Relax the deadline for this job.",
                    ],
                    dedupe_key=(
                        f"{job['spec']['id']}:RESCHEDULE_STILL_LATE:{self.time}"
                    ),
                )

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _advance_progress(self) -> tuple[list[str], list[str]]:
        completed_shards: list[str] = []
        job_completions: list[str] = []
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            if job["status"] != "running":
                continue
            for shard in job["shards"]:
                if shard.get("done_tick") is not None:
                    continue
                node = self.nodes.get(shard["node_id"])
                if node is None or not node.get("online", False):
                    shard["progress_window"] = (
                        list(shard.get("progress_window", [])) + [0.0]
                    )[-self.window_ticks :]
                    continue
                remaining = max(
                    0.0, float(shard["rows_total"]) - float(shard["rows_done"])
                )
                if remaining <= 0.0:
                    shard["done_tick"] = self.time
                    completed_shards.append(shard["id"])
                    self._release(shard)
                    continue
                rate = execution_rate_rows_per_tick(
                    node, job["spec"]["kind"], self.reference_rows
                )
                progressed = min(remaining, rate)
                shard["rows_done"] = float(shard["rows_done"]) + progressed
                window = list(shard.get("progress_window", []))
                window.append(round(progressed, 6))
                shard["progress_window"] = window[-self.window_ticks :]
                if float(shard["rows_done"]) + 1e-9 >= float(shard["rows_total"]):
                    fraction = 0.0 if rate <= 0 else max(0.0, 1.0 - remaining / rate)
                    shard["rows_done"] = float(shard["rows_total"])
                    shard["done_tick"] = self.time + fraction
                    node["completed_shards"] = int(node.get("completed_shards", 0)) + 1
                    completed_shards.append(shard["id"])
                    self._release(shard)
            if all(shard.get("done_tick") is not None for shard in job["shards"]):
                finish = max(float(shard["done_tick"]) for shard in job["shards"])
                job["status"] = "completed"
                job["final_finish"] = finish
                job["latest_eta"] = finish
                job_completions.append(job_id)
        return completed_shards, job_completions

    def _record_trace(
        self,
        applied_events: list[dict[str, Any]],
        completed_shards: list[str],
        completed_jobs: list[str],
    ) -> None:
        allocation = {}
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            if job["status"] != "running":
                continue
            for shard in job["shards"]:
                if shard.get("done_tick") is None:
                    allocation[shard["id"]] = shard["node_id"]
        self.allocation_trace.append(
            {
                "tick": self.time,
                "events": [event["id"] for event in applied_events if event.get("id")],
                "active_allocation": allocation,
                "completed_shards": sorted(completed_shards),
                "completed_jobs": sorted(completed_jobs),
                "node_loads": {
                    node_id: (
                        None
                        if self.nodes[node_id].get("current_load") is None
                        else round(float(self.nodes[node_id]["current_load"]), 6)
                    )
                    for node_id in sorted(self.nodes)
                },
            }
        )

    def step(self, delta: float = 1.0) -> None:
        if self.finalized:
            return
        if self.time >= self.horizon - 1e-9:
            return
        if delta <= 0:
            raise ValueError("delta must be positive")
        applied_events = self._apply_events(self.time)
        self._refresh_node_telemetry(self.time)
        self._maybe_reschedule()
        self._schedule_ready_jobs()
        completed_shards, completed_jobs = self._advance_progress()
        self._record_trace(applied_events, completed_shards, completed_jobs)
        self.time = round(self.time + delta, 9)
        if self.time >= self.horizon - 1e-9:
            self.finalize()

    def run_until(self, target_time: float) -> None:
        target = min(float(target_time), float(self.horizon))
        while self.time < target - 1e-9:
            self.step(min(1.0, target - self.time))

    def finalize(self) -> None:
        if self.finalized:
            return
        self.finalized = True
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            if job["status"] == "completed":
                if float(job["final_finish"]) > float(job["spec"]["deadline"]) + 1e-9:
                    self._add_diagnostic(
                        job,
                        "DEADLINE_MISSED",
                        "the job completed after its deadline",
                        details={
                            "finish": job["final_finish"],
                            "deadline": job["spec"]["deadline"],
                        },
                        actions=[
                            "Review node load events and shard count.",
                            "Relax the deadline or add capacity.",
                        ],
                        dedupe_key=f"{job_id}:DEADLINE_MISSED:completed",
                    )
                continue
            if job["status"] in {"running", "waiting", "pending", "failed"}:
                self._add_diagnostic(
                    job,
                    "HORIZON_REACHED",
                    "job did not complete before the simulation horizon",
                    details={
                        "status": job["status"],
                        "time": self.time,
                        "rows_done": round(
                            sum(float(shard["rows_done"]) for shard in job["shards"]),
                            6,
                        ),
                        "rows_total": job["spec"].get("scan_rows"),
                    },
                    actions=[
                        "Extend the horizon if the job is still making progress.",
                        "Inspect failed nodes and unavailable target regions.",
                    ],
                    dedupe_key=f"{job_id}:HORIZON_REACHED",
                )

    # ------------------------------------------------------------------
    # Reporting helpers
    # ------------------------------------------------------------------

    def job_finishes(self) -> dict[str, float | None]:
        return {
            job_id: (
                float(job["final_finish"]) if job["final_finish"] is not None else None
            )
            for job_id, job in sorted(self.jobs.items())
        }

    def initial_projection_finishes(self) -> dict[str, float | None]:
        result: dict[str, float | None] = {}
        for job_id, job in sorted(self.jobs.items()):
            plan = job.get("initial_plan")
            result[job_id] = (
                float(plan["estimated_finish"]) if plan is not None else None
            )
        return result

    def shard_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            for shard in job["shards"]:
                records.append(
                    {
                        "job_id": job_id,
                        "shard_id": shard["id"],
                        "node_id": shard["node_id"],
                        "rows_total": shard["rows_total"],
                        "rows_done": round(float(shard["rows_done"]), 6),
                        "progress_preserved": round(float(shard["rows_done"]), 6),
                        "done_tick": shard["done_tick"],
                        "memory_mb": shard["memory_mb"],
                        "start_tick": shard["start_tick"],
                        "migrations": shard["migrations"],
                    }
                )
        return records
