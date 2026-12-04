from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .estimator import estimate_job
from .scoring import score_candidate, score_sort_key
from .util import read_json, stable_hash, write_json


class Kernel:
    """Incremental event-driven scheduler with deterministic replay audit."""

    def __init__(
        self,
        dataset: dict[str, Any],
        *,
        replay_mode: bool = False,
        snapshot_dir: str | Path | None = None,
        persist: bool = True,
    ) -> None:
        self.dataset = dataset
        self.seed = int(dataset["seed"])
        self.dataset_hash = dataset["dataset_hash"]
        self.events = dataset["events"]
        self.guarantees = dataset["group_guarantees"]
        self.replay_mode = replay_mode
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir is not None else None
        self.persist = persist
        self.event_index = -1
        self.logical_time = 0
        self.current_event: dict[str, Any] | None = None
        self.jobs: dict[str, dict[str, Any]] = {}
        self.nodes: dict[str, dict[str, Any]] = {}
        self.diagnostic_history: list[dict[str, Any]] = []
        self.preemption_history: list[dict[str, Any]] = []
        self.requeue_history: list[dict[str, Any]] = []
        self.verification_history: list[dict[str, Any]] = []
        self.current_diagnostics: list[dict[str, Any]] = []
        self.current_preemptions: list[dict[str, Any]] = []
        self.current_requeues: list[dict[str, Any]] = []
        self.current_placement_history: list[dict[str, Any]] = []
        self.placement_history: list[dict[str, Any]] = []
        self.last_incremental_scope: dict[str, Any] = {}
        self.counters = {
            "events_processed": 0,
            "jobs_placed": 0,
            "preemptions": 0,
            "diagnostics": 0,
            "migrations": 0,
            "requeues": 0,
        }
        self._initialize_from_dataset()

    def _initialize_from_dataset(self) -> None:
        for node in self.dataset["nodes"]:
            node_state = copy.deepcopy(node)
            node_state["current_sample"] = copy.deepcopy(node["initial_sample"])
            node_state["load_samples"] = [copy.deepcopy(node["initial_sample"])]
            node_state["assigned_cpu"] = 0
            node_state["assigned_mem_mb"] = 0
            node_state["assigned_jobs"] = []
            self.nodes[node_state["node_id"]] = node_state

        for job in self.dataset["jobs"]:
            job_state = copy.deepcopy(job)
            job_state["status"] = "not_submitted"
            job_state["placement"] = None
            job_state["placement_started_at"] = None
            job_state["completed_at"] = None
            job_state["submitted_at"] = None
            job_state["estimate"] = estimate_job(job_state)
            job_state["scheduled_demand"] = copy.deepcopy(
                job_state["estimate"]["scheduled_demand"]
            )
            self.jobs[job_state["job_id"]] = job_state

    @classmethod
    def from_snapshot(
        cls,
        dataset: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        snapshot_dir: str | Path | None = None,
    ) -> "Kernel":
        if snapshot.get("seed") != dataset.get("seed"):
            raise ValueError("snapshot seed does not match dataset seed")
        if snapshot.get("dataset_hash") != dataset.get("dataset_hash"):
            raise ValueError("snapshot dataset hash does not match rebuilt dataset")
        kernel = cls(dataset, snapshot_dir=snapshot_dir, persist=True)
        dataset_jobs = {
            job["job_id"]: copy.deepcopy(job) for job in dataset["jobs"]
        }
        hydrated_jobs: dict[str, dict[str, Any]] = {}
        for snapshot_job in snapshot["jobs"]:
            job_id = snapshot_job["job_id"]
            merged_job = dataset_jobs[job_id]
            merged_job.update(copy.deepcopy(snapshot_job))
            merged_job["history"] = copy.deepcopy(dataset_jobs[job_id].get("history", []))
            merged_job.setdefault("placement", None)
            merged_job.setdefault("placement_started_at", None)
            merged_job.setdefault("completed_at", None)
            merged_job.setdefault("submitted_at", None)
            merged_job["estimate"] = estimate_job(merged_job)
            merged_job["scheduled_demand"] = copy.deepcopy(
                merged_job["estimate"]["scheduled_demand"]
            )
            hydrated_jobs[job_id] = merged_job
        kernel.jobs = hydrated_jobs
        for placement in snapshot.get("placements", []):
            job = kernel.jobs[placement["job_id"]]
            job["placement"] = copy.deepcopy(placement)
            job["placement_started_at"] = int(placement["placed_at"])
        kernel.nodes = {node["node_id"]: copy.deepcopy(node) for node in snapshot["nodes"]}
        kernel.event_index = int(snapshot["event_index"])
        kernel.logical_time = int(snapshot["logical_time"])
        kernel.current_event = copy.deepcopy(snapshot.get("current_event"))
        kernel.diagnostic_history = copy.deepcopy(snapshot.get("diagnostic_history", []))
        kernel.preemption_history = copy.deepcopy(snapshot.get("preemption_history", []))
        kernel.requeue_history = copy.deepcopy(snapshot.get("requeue_history", []))
        kernel.placement_history = copy.deepcopy(snapshot.get("placement_history", []))
        kernel.verification_history = copy.deepcopy(snapshot.get("verification_history", []))
        kernel.last_incremental_scope = copy.deepcopy(
            snapshot.get("last_incremental_scope", {})
        )
        kernel.counters = copy.deepcopy(snapshot.get("counters", kernel.counters))
        kernel.current_diagnostics = []
        kernel.current_preemptions = []
        kernel.current_requeues = []
        kernel.current_placement_history = []
        return kernel

    def _initialize_snapshot(self) -> dict[str, Any]:
        snapshot = self.to_snapshot(snapshot_kind="initial")
        if self.persist and self.snapshot_dir is not None:
            self._write_state_snapshot(0, snapshot)
            write_json(Path(self.snapshot_dir).parent / "latest_snapshot.json", snapshot)
        return snapshot

    @staticmethod
    def _compact_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
        compact = copy.deepcopy(snapshot)
        compact["snapshot_layout"] = "compact_event"
        compact["diagnostic_history"] = []
        compact["preemption_history"] = []
        compact["requeue_history"] = []
        compact["placement_history"] = copy.deepcopy(
            snapshot.get("current_placement_history", [])
        )
        compact["verification_history"] = []
        scope = set(
            (snapshot.get("last_incremental_scope") or {}).get("affected_jobs", [])
        )
        event = snapshot.get("current_event") or {}
        if event.get("job_id"):
            scope.add(event["job_id"])
        if scope:
            compact["evaluations"] = {
                job_id: scores
                for job_id, scores in snapshot.get("evaluations", {}).items()
                if job_id in scope
            }
        compact_job_fields = (
            "job_id",
            "status",
            "declared_cpu",
            "declared_mem_mb",
            "submitted_at",
            "completed_at",
            "placement_started_at",
            "last_node_id",
            "last_declaration_change",
        )
        compact["jobs"] = [
            {
                field: copy.deepcopy(job[field])
                for field in compact_job_fields
                if field in job
            }
            for job in compact.get("jobs", [])
        ]
        compact.pop("snapshot_checksum", None)
        compact["snapshot_checksum"] = stable_hash(compact)
        return compact

    def _write_state_snapshot(self, sequence: int, snapshot: dict[str, Any]) -> None:
        if self.snapshot_dir is None:
            return
        path = self.snapshot_dir / f"state_{sequence:06d}.json"
        write_json(path, self._compact_snapshot(snapshot))
        write_json(Path(self.snapshot_dir).parent / "latest_snapshot.json", snapshot)

    def _write_pre_event_snapshot(
        self, event: dict[str, Any], snapshot: dict[str, Any], reason: str
    ) -> None:
        if not self.persist or self.snapshot_dir is None:
            return
        name = (
            f"pre_{self.event_index + 1:06d}_"
            f"{event['event_id']}_{event['type']}_{reason}.json"
        )
        write_json(self.snapshot_dir / name, self._compact_snapshot(snapshot))

    def process_next_event(self, *, capture: bool = True) -> dict[str, Any] | None:
        next_index = self.event_index + 1
        if next_index >= len(self.events):
            return None
        event = self.events[next_index]
        pre_snapshot: dict[str, Any] | None = None
        should_capture_pre = capture and (
            event["type"] == "declaration"
            or (
                event["type"] == "submit"
                and int(self.jobs[event["job_id"]]["priority"]) >= 4
            )
        )
        if should_capture_pre and not self.replay_mode:
            pre_snapshot = self.to_snapshot(
                snapshot_kind="pre_event",
                next_event=event,
            )

        self.current_event = event
        self.logical_time = int(event["time"])
        self.current_diagnostics = []
        self.current_preemptions = []
        self.current_requeues = []
        self.current_placement_history = []
        preemption_count_before = len(self.preemption_history)
        self._apply_event(event)
        self._schedule_pending(event)

        new_preemptions = len(self.preemption_history) > preemption_count_before
        if capture and pre_snapshot is not None and not self.replay_mode:
            if event["type"] == "declaration":
                self._write_pre_event_snapshot(
                    event, pre_snapshot, "declaration"
                )
            if new_preemptions:
                self._write_pre_event_snapshot(event, pre_snapshot, "preemption")

        self.event_index = next_index
        self.counters["events_processed"] += 1
        self.last_incremental_scope = self._incremental_scope(event)

        if capture and not self.replay_mode:
            verification = self._verify_against_full_replay()
            self.verification_history.append(verification)
            if self.persist and self.snapshot_dir is not None:
                snapshot = self.to_snapshot(
                    snapshot_kind="state",
                    last_verification=verification,
                )
                self._write_state_snapshot(self.event_index + 1, snapshot)
        elif not self.replay_mode:
            self.last_incremental_scope = self._incremental_scope(event)

        return event

    def _apply_event(self, event: dict[str, Any]) -> None:
        event_type = event["type"]
        if event_type == "submit":
            job = self.jobs[event["job_id"]]
            if job["status"] == "not_submitted":
                job["status"] = "pending"
                job["submitted_at"] = int(event["time"])
        elif event_type == "completion":
            job = self.jobs[event["job_id"]]
            if job["status"] == "running":
                self._release_job(job)
                job["status"] = "completed"
                job["completed_at"] = int(event["time"])
            elif job["status"] == "pending":
                job["status"] = "completed"
                job["completed_at"] = int(event["time"])
        elif event_type == "load":
            node = self.nodes[event["node_id"]]
            sample = copy.deepcopy(event["sample"])
            node["current_sample"] = sample
            node["load_samples"].append(copy.deepcopy(sample))
        elif event_type == "declaration":
            job = self.jobs[event["job_id"]]
            old_cpu = int(job["declared_cpu"])
            old_mem = int(job["declared_mem_mb"])
            job["declared_cpu"] = int(event["declared_cpu"])
            job["declared_mem_mb"] = int(event["declared_mem_mb"])
            job["estimate"] = estimate_job(job)
            job["scheduled_demand"] = copy.deepcopy(
                job["estimate"]["scheduled_demand"]
            )
            job["last_declaration_change"] = {
                "event_id": event["event_id"],
                "time": event["time"],
                "old_declared_cpu": old_cpu,
                "old_declared_mem_mb": old_mem,
                "new_declared_cpu": int(event["declared_cpu"]),
                "new_declared_mem_mb": int(event["declared_mem_mb"]),
                "reason": event.get("reason"),
            }
            if job["status"] == "running":
                node = self.nodes[job["placement"]["node_id"]]
                old_cpu_demand = int(job["placement"]["scheduled_cpu"])
                old_mem_demand = int(job["placement"]["scheduled_mem_mb"])
                new_cpu_demand = int(job["scheduled_demand"]["cpu"])
                new_mem_demand = int(job["scheduled_demand"]["mem_mb"])
                node["assigned_cpu"] += new_cpu_demand - old_cpu_demand
                node["assigned_mem_mb"] += new_mem_demand - old_mem_demand
                job["placement"]["scheduled_cpu"] = new_cpu_demand
                job["placement"]["scheduled_mem_mb"] = new_mem_demand
                job["placement"]["declaration_updated_by_event"] = event["event_id"]
        else:
            raise ValueError(f"unknown event type: {event_type}")

    def _incremental_scope(self, event: dict[str, Any]) -> dict[str, Any]:
        dirty_nodes: list[str] = []
        affected_jobs: list[str] = []
        if event["type"] == "load":
            dirty_nodes.append(event["node_id"])
            affected_jobs.extend(
                self.nodes[event["node_id"]].get("assigned_jobs", [])
            )
        elif event["type"] == "declaration":
            affected_jobs.append(event["job_id"])
            placement = self.jobs[event["job_id"]].get("placement")
            if placement:
                dirty_nodes.append(placement["node_id"])
            else:
                dirty_nodes.extend(self.nodes.keys())
        elif event["type"] == "completion":
            dirty_nodes.append(self.jobs[event["job_id"]].get("last_node_id") or "")
            dirty_nodes = [node_id for node_id in dirty_nodes if node_id]
        elif event["type"] == "submit":
            affected_jobs.append(event["job_id"])

        pending_jobs = [
            job["job_id"]
            for job in self._pending_jobs()
            if job["status"] == "pending"
        ]
        affected_jobs = sorted(set(affected_jobs) | set(pending_jobs))
        return {
            "trigger_event_id": event["event_id"],
            "trigger_event_type": event["type"],
            "dirty_nodes": sorted(set(dirty_nodes)),
            "affected_jobs": affected_jobs,
            "scope_rule": (
                "node score cache invalidated for dirty nodes; pending jobs are "
                "re-evaluated because their capacity inputs can change"
            ),
        }

    def _pending_jobs(self) -> list[dict[str, Any]]:
        pending = [
            job
            for job in self.jobs.values()
            if job["status"] == "pending"
        ]
        return sorted(
            pending,
            key=lambda job: (
                -int(job["priority"]),
                int(job["submit_time"]),
                job["job_id"],
            ),
        )

    def _candidate_scores(
        self, job: dict[str, Any], logical_time: int | None = None
    ) -> list[dict[str, Any]]:
        time = self.logical_time if logical_time is None else logical_time
        scores = []
        for node in self.nodes.values():
            scores.append(
                score_candidate(
                    job,
                    node,
                    time,
                    int(node["assigned_cpu"]),
                    int(node["assigned_mem_mb"]),
                )
            )
        return scores

    def _assign_job(
        self,
        job: dict[str, Any],
        node: dict[str, Any],
        score: dict[str, Any],
        event: dict[str, Any],
        placement_kind: str,
        previous_node_id: str | None = None,
    ) -> None:
        demand_cpu = int(job["scheduled_demand"]["cpu"])
        demand_mem = int(job["scheduled_demand"]["mem_mb"])
        node["assigned_cpu"] += demand_cpu
        node["assigned_mem_mb"] += demand_mem
        if job["job_id"] not in node["assigned_jobs"]:
            node["assigned_jobs"].append(job["job_id"])
        placement = {
            "job_id": job["job_id"],
            "node_id": node["node_id"],
            "placed_at": int(event["time"]),
            "placement_decision_event": event["event_id"],
            "placement_kind": placement_kind,
            "previous_node_id": previous_node_id,
            "scheduled_cpu": demand_cpu,
            "scheduled_mem_mb": demand_mem,
            "declared_cpu_at_placement": int(job["declared_cpu"]),
            "declared_mem_mb_at_placement": int(job["declared_mem_mb"]),
            "priority": int(job["priority"]),
            "preemptible": bool(job["preemptible"]),
            "group": job["group"],
            "placement_score": score,
        }
        job["status"] = "running"
        job["placement"] = placement
        job["placement_started_at"] = int(event["time"])
        self.placement_history.append(copy.deepcopy(placement))
        self.current_placement_history.append(copy.deepcopy(placement))
        self.counters["jobs_placed"] += 1

    def _release_job(self, job: dict[str, Any]) -> dict[str, Any] | None:
        placement = job.get("placement")
        if not placement:
            return None
        node = self.nodes[placement["node_id"]]
        node["assigned_cpu"] -= int(placement["scheduled_cpu"])
        node["assigned_mem_mb"] -= int(placement["scheduled_mem_mb"])
        if node["assigned_cpu"] < 0:
            node["assigned_cpu"] = 0
        if node["assigned_mem_mb"] < 0:
            node["assigned_mem_mb"] = 0
        if job["job_id"] in node["assigned_jobs"]:
            node["assigned_jobs"].remove(job["job_id"])
        job["last_node_id"] = placement["node_id"]
        job["placement"] = None
        job["placement_started_at"] = None
        return placement

    def _schedule_pending(self, event: dict[str, Any]) -> None:
        for job in self._pending_jobs():
            if job["status"] != "pending":
                continue
            scores = self._candidate_scores(job)
            eligible = [score for score in scores if score["eligible"]]
            if eligible:
                best_score = sorted(eligible, key=score_sort_key)[0]
                self._assign_job(
                    job,
                    self.nodes[best_score["node_id"]],
                    best_score,
                    event,
                    "direct_placement",
                )
                continue

            preemption_attempt = None
            if int(job["priority"]) >= 4:
                placed, preemption_attempt = self._try_preempt(job, event)
                if placed:
                    continue
            diagnostic = self._build_diagnostic(
                job, event, scores, preemption_attempt
            )
            self.current_diagnostics.append(diagnostic)
            self.diagnostic_history.append(diagnostic)
            self.counters["diagnostics"] += 1

    def _preemption_candidate(
        self,
        incoming: dict[str, Any],
        node: dict[str, Any],
        event: dict[str, Any],
    ) -> dict[str, Any] | None:
        logical_time = int(event["time"])
        base_score = score_candidate(
            incoming,
            node,
            logical_time,
            int(node["assigned_cpu"]),
            int(node["assigned_mem_mb"]),
        )
        if any(
            violation["constraint"] == "affinity_tags"
            for violation in base_score["violations"]
        ):
            return None

        quota_evidence = next(
            factor["evidence"]
            for factor in base_score["factors"]
            if factor["name"] == "quota"
        )
        demand_cpu = int(incoming["scheduled_demand"]["cpu"])
        demand_mem = int(incoming["scheduled_demand"]["mem_mb"])
        shortfall_cpu = max(0.0, demand_cpu - float(quota_evidence["available_cpu_before_job"]))
        shortfall_mem = max(
            0.0, demand_mem - float(quota_evidence["available_mem_before_job_mb"])
        )
        if shortfall_cpu <= 0 and shortfall_mem <= 0:
            return {
                "node_id": node["node_id"],
                "feasible": False,
                "reason": "direct_capacity_fit_already_available",
                "victims": [],
                "protected_candidates": [],
            }

        even_empty_cpu = (
            float(quota_evidence["cpu_capacity"])
            - float(quota_evidence["external_cpu_used"])
        )
        even_empty_mem = (
            float(quota_evidence["memory_capacity_mb"])
            - float(quota_evidence["external_mem_used_mb"])
        )
        if demand_cpu > even_empty_cpu or demand_mem > even_empty_mem:
            return {
                "node_id": node["node_id"],
                "feasible": False,
                "reason": "request_exceeds_node_capacity_even_when_empty",
                "victims": [],
                "protected_candidates": [],
            }

        group_usage = self._group_running_usage()
        assigned_jobs = [
            self.jobs[job_id]
            for job_id in node.get("assigned_jobs", [])
            if self.jobs[job_id]["status"] == "running"
        ]
        ordered = sorted(
            assigned_jobs,
            key=lambda victim: (
                int(victim["priority"]),
                -(logical_time - int(victim["placement_started_at"])),
                victim["job_id"],
            ),
        )
        selected: list[dict[str, Any]] = []
        protected: list[dict[str, Any]] = []
        freed_cpu = 0
        freed_mem = 0
        for victim in ordered:
            if not bool(victim["preemptible"]):
                protected.append(
                    {
                        "job_id": victim["job_id"],
                        "reason": "non_preemptible",
                        "priority": int(victim["priority"]),
                    }
                )
                continue
            if int(victim["priority"]) >= int(incoming["priority"]):
                protected.append(
                    {
                        "job_id": victim["job_id"],
                        "reason": "priority_not_lower_than_incoming",
                        "priority": int(victim["priority"]),
                    }
                )
                continue
            group = victim["group"]
            guarantee = self.guarantees.get(group, {"cpu": 0, "mem_mb": 0})
            usage = group_usage[group]
            usage_after_cpu = usage["cpu"] - int(victim["scheduled_demand"]["cpu"])
            usage_after_mem = usage["mem_mb"] - int(victim["scheduled_demand"]["mem_mb"])
            if (
                usage_after_cpu < int(guarantee["cpu"])
                or usage_after_mem < int(guarantee["mem_mb"])
            ):
                protected.append(
                    {
                        "job_id": victim["job_id"],
                        "reason": "group_guarantee_protected",
                        "priority": int(victim["priority"]),
                        "group": group,
                        "guaranteed_cpu": int(guarantee["cpu"]),
                        "guaranteed_mem_mb": int(guarantee["mem_mb"]),
                        "group_usage_cpu": int(usage["cpu"]),
                        "group_usage_mem_mb": int(usage["mem_mb"]),
                        "usage_after_removal_cpu": usage_after_cpu,
                        "usage_after_removal_mem_mb": usage_after_mem,
                    }
                )
                continue
            selected.append(victim)
            group_usage[group]["cpu"] = usage_after_cpu
            group_usage[group]["mem_mb"] = usage_after_mem
            freed_cpu += int(victim["scheduled_demand"]["cpu"])
            freed_mem += int(victim["scheduled_demand"]["mem_mb"])
            if freed_cpu >= shortfall_cpu and freed_mem >= shortfall_mem:
                break

        if freed_cpu < shortfall_cpu or freed_mem < shortfall_mem:
            return {
                "node_id": node["node_id"],
                "feasible": False,
                "reason": "insufficient_preemptible_lower_priority_capacity",
                "shortfall_cpu": round(shortfall_cpu, 2),
                "shortfall_mem_mb": round(shortfall_mem, 2),
                "freed_cpu": freed_cpu,
                "freed_mem_mb": freed_mem,
                "victims": [victim["job_id"] for victim in selected],
                "protected_candidates": protected,
            }

        post_cpu = int(node["assigned_cpu"]) - sum(
            int(victim["scheduled_demand"]["cpu"]) for victim in selected
        )
        post_mem = int(node["assigned_mem_mb"]) - sum(
            int(victim["scheduled_demand"]["mem_mb"]) for victim in selected
        )
        post_score = score_candidate(
            incoming,
            node,
            logical_time,
            post_cpu,
            post_mem,
        )
        return {
            "node_id": node["node_id"],
            "feasible": True,
            "reason": "sufficient_victims_found",
            "shortfall_cpu": round(shortfall_cpu, 2),
            "shortfall_mem_mb": round(shortfall_mem, 2),
            "freed_cpu": freed_cpu,
            "freed_mem_mb": freed_mem,
            "overshoot_cpu": max(0, freed_cpu - int(shortfall_cpu)),
            "overshoot_mem_mb": max(0, freed_mem - int(shortfall_mem)),
            "victims": [victim["job_id"] for victim in selected],
            "protected_candidates": protected,
            "post_score": post_score,
        }

    def _try_preempt(
        self, incoming: dict[str, Any], event: dict[str, Any]
    ) -> tuple[bool, dict[str, Any]]:
        candidates = [
            candidate
            for node in self.nodes.values()
            if (candidate := self._preemption_candidate(incoming, node, event)) is not None
        ]
        feasible = [candidate for candidate in candidates if candidate["feasible"]]
        attempt_report = {
            "attempted": True,
            "incoming_priority": int(incoming["priority"]),
            "candidate_nodes": candidates,
        }
        if not feasible:
            attempt_report["result"] = "no_feasible_preemption_target"
            return False, attempt_report

        chosen = sorted(
            feasible,
            key=lambda candidate: score_sort_key(candidate["post_score"]),
        )[0]
        target_node = self.nodes[chosen["node_id"]]
        victim_ids = list(chosen["victims"])
        victim_states = [self.jobs[victim_id] for victim_id in victim_ids]
        group_usage = self._group_running_usage()
        victim_basis: dict[str, dict[str, Any]] = {}
        for victim in victim_states:
            group = victim["group"]
            guarantee = self.guarantees.get(group, {"cpu": 0, "mem_mb": 0})
            usage = group_usage[group]
            victim_basis[victim["job_id"]] = {
                "priority": int(victim["priority"]),
                "incoming_priority": int(incoming["priority"]),
                "preemptible": bool(victim["preemptible"]),
                "elapsed_ticks": int(event["time"]) - int(victim["placement_started_at"]),
                "group": group,
                "group_guarantee": {
                    "guaranteed_cpu": int(guarantee["cpu"]),
                    "guaranteed_mem_mb": int(guarantee["mem_mb"]),
                    "group_usage_cpu": int(usage["cpu"]),
                    "group_usage_mem_mb": int(usage["mem_mb"]),
                    "usage_after_removal_cpu": int(usage["cpu"])
                    - int(victim["scheduled_demand"]["cpu"]),
                    "usage_after_removal_mem_mb": int(usage["mem_mb"])
                    - int(victim["scheduled_demand"]["mem_mb"]),
                    "satisfied_after_removal": True,
                },
                "freed_demand": {
                    "cpu": int(victim["scheduled_demand"]["cpu"]),
                    "mem_mb": int(victim["scheduled_demand"]["mem_mb"]),
                },
            }
            group_usage[group]["cpu"] -= int(victim["scheduled_demand"]["cpu"])
            group_usage[group]["mem_mb"] -= int(victim["scheduled_demand"]["mem_mb"])

        released: dict[str, dict[str, Any]] = {}
        for victim in victim_states:
            released[victim["job_id"]] = self._release_job(victim) or {}
            victim["status"] = "pending"

        self._assign_job(
            incoming,
            target_node,
            chosen["post_score"],
            event,
            "preemption_incoming",
        )

        migration_entries = []
        for victim in victim_states:
            candidates_for_victim = self._candidate_scores(victim)
            eligible = [score for score in candidates_for_victim if score["eligible"]]
            candidate_summary = [
                {
                    "node_id": score["node_id"],
                    "total_score": score["total_score"],
                    "eligible": score["eligible"],
                    "violations": score["violations"],
                }
                for score in sorted(candidates_for_victim, key=score_sort_key)
            ]
            if eligible:
                migration_score = sorted(eligible, key=score_sort_key)[0]
                migration_node = self.nodes[migration_score["node_id"]]
                self._assign_job(
                    victim,
                    migration_node,
                    migration_score,
                    event,
                    "preemption_migration",
                    previous_node_id=released[victim["job_id"]].get("node_id"),
                )
                target = migration_node["node_id"]
                migration_status = "migrated"
                reason = "best_eligible_alternative_node"
                self.counters["migrations"] += 1
            else:
                target = None
                migration_status = "requeued"
                reason = "no_alternative_affinity_and_quota_match"
                requeue = {
                    "event_id": event["event_id"],
                    "time": int(event["time"]),
                    "job_id": victim["job_id"],
                    "original_node_id": released[victim["job_id"]].get("node_id"),
                    "reason": reason,
                    "candidate_nodes": candidate_summary,
                }
                self.current_requeues.append(requeue)
                self.requeue_history.append(requeue)
                self.counters["requeues"] += 1
            entry = {
                "job_id": victim["job_id"],
                "original_node_id": released[victim["job_id"]].get("node_id"),
                "target_node_id": target,
                "target_candidate_nodes": candidate_summary,
                "elapsed_ticks": victim_basis[victim["job_id"]]["elapsed_ticks"],
                "migration_status": migration_status,
                "recovery_reason": reason,
                "recovery_basis": victim_basis[victim["job_id"]],
            }
            migration_entries.append(entry)

        record = {
            "preemption_id": f"preempt-{len(self.preemption_history) + 1:06d}",
            "event_id": event["event_id"],
            "time": int(event["time"]),
            "incoming_job_id": incoming["job_id"],
            "target_node_id": target_node["node_id"],
            "required_cpu": int(incoming["scheduled_demand"]["cpu"]),
            "required_mem_mb": int(incoming["scheduled_demand"]["mem_mb"]),
            "shortfall_before_cpu": chosen["shortfall_cpu"],
            "shortfall_before_mem_mb": chosen["shortfall_mem_mb"],
            "freed_cpu": chosen["freed_cpu"],
            "freed_mem_mb": chosen["freed_mem_mb"],
            "overshoot_cpu": chosen["overshoot_cpu"],
            "overshoot_mem_mb": chosen["overshoot_mem_mb"],
            "victim_jobs": victim_ids,
            "victim_migrations": migration_entries,
            "protected_candidates": chosen["protected_candidates"],
            "selection_rule": (
                "lowest priority first, preemptible only, group guarantee protected, "
                "stop as soon as CPU and memory shortfalls are covered"
            ),
        }
        self.current_preemptions.append(record)
        self.preemption_history.append(record)
        self.counters["preemptions"] += 1
        return True, attempt_report

    def _group_running_usage(self) -> dict[str, dict[str, int]]:
        usage = {
            group: {"cpu": 0, "mem_mb": 0}
            for group in self.guarantees
        }
        for job in self.jobs.values():
            if job["status"] != "running":
                continue
            usage.setdefault(job["group"], {"cpu": 0, "mem_mb": 0})
            usage[job["group"]]["cpu"] += int(job["scheduled_demand"]["cpu"])
            usage[job["group"]]["mem_mb"] += int(job["scheduled_demand"]["mem_mb"])
        return usage

    def _build_diagnostic(
        self,
        job: dict[str, Any],
        event: dict[str, Any],
        scores: list[dict[str, Any]],
        preemption_attempt: dict[str, Any] | None,
    ) -> dict[str, Any]:
        affinity_failed = [
            score
            for score in scores
            if any(
                violation["constraint"] == "affinity_tags"
                for violation in score["violations"]
            )
        ]
        affinity_matched = [
            score
            for score in scores
            if not any(
                violation["constraint"] == "affinity_tags"
                for violation in score["violations"]
            )
        ]
        base = {
            "diagnostic_id": f"diag-{self.counters['diagnostics'] + 1:06d}",
            "event_id": event["event_id"],
            "time": int(event["time"]),
            "job_id": job["job_id"],
            "priority": int(job["priority"]),
            "preemptible": bool(job["preemptible"]),
            "group": job["group"],
            "scheduled_demand": copy.deepcopy(job["scheduled_demand"]),
            "affinity_tags": list(job.get("affinity_tags") or []),
        }
        if not affinity_matched:
            base["category"] = "AFFINITY_NO_MATCH"
            base["triggered_constraints"] = ["affinity_tags"]
            base["message"] = "no node carries all required affinity tags"
            base["candidate_evidence"] = [
                {
                    "node_id": score["node_id"],
                    "node_labels": next(
                        factor["evidence"]["node_labels"]
                        for factor in score["factors"]
                        if factor["name"] == "affinity"
                    ),
                    "missing_tags": next(
                        factor["evidence"]["missing_tags"]
                        for factor in score["factors"]
                        if factor["name"] == "affinity"
                    ),
                    "node_affinity_labels_missing": next(
                        factor["evidence"]["node_affinity_labels_missing"]
                        for factor in score["factors"]
                        if factor["name"] == "affinity"
                    ),
                    "downweight_reason": next(
                        factor["reason"]
                        for factor in score["factors"]
                        if factor["name"] == "affinity"
                    ),
                }
                for score in affinity_failed
            ]
        else:
            violations = [
                violation
                for score in affinity_matched
                for violation in score["violations"]
            ]
            triggered = sorted({violation["constraint"] for violation in violations})
            base["category"] = "QUOTA_INSUFFICIENT"
            base["triggered_constraints"] = triggered
            base["message"] = "affinity matches exist but no node has enough free quota"
            base["candidate_evidence"] = []
            for score in affinity_matched:
                quota_factor = next(
                    factor for factor in score["factors"] if factor["name"] == "quota"
                )
                base["candidate_evidence"].append(
                    {
                        "node_id": score["node_id"],
                        "total_score": score["total_score"],
                        "eligible": score["eligible"],
                        "constraints": score["violations"],
                        "quota_evidence": quota_factor["evidence"],
                    }
                )
        if preemption_attempt is not None:
            base["preemption_attempt"] = preemption_attempt
        else:
            base["preemption_attempt"] = {
                "attempted": False,
                "reason": "priority_below_preemption_threshold",
            }
        return base

    def _current_evaluations(self) -> dict[str, list[dict[str, Any]]]:
        evaluations: dict[str, list[dict[str, Any]]] = {}
        for job in sorted(self.jobs.values(), key=lambda item: item["job_id"]):
            if job["status"] not in ("pending", "running"):
                continue
            scores = self._candidate_scores(job)
            evaluations[job["job_id"]] = sorted(scores, key=score_sort_key)
        return evaluations

    def _open_diagnostics(self) -> dict[str, dict[str, Any]]:
        latest_by_job: dict[str, dict[str, Any]] = {}
        for diagnostic in self.diagnostic_history:
            job = self.jobs.get(diagnostic["job_id"])
            if job and job["status"] == "pending":
                latest_by_job[diagnostic["job_id"]] = diagnostic
        return latest_by_job

    def to_snapshot(
        self,
        *,
        snapshot_kind: str = "state",
        next_event: dict[str, Any] | None = None,
        last_verification: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        snapshot = {
            "format_version": 1,
            "snapshot_kind": snapshot_kind,
            "seed": self.seed,
            "dataset_hash": self.dataset_hash,
            "event_index": self.event_index,
            "logical_time": self.logical_time,
            "current_event": copy.deepcopy(self.current_event),
            "next_event": copy.deepcopy(next_event),
            "jobs": [copy.deepcopy(self.jobs[job_id]) for job_id in sorted(self.jobs)],
            "nodes": [copy.deepcopy(self.nodes[node_id]) for node_id in sorted(self.nodes)],
            "placements": [
                copy.deepcopy(job["placement"])
                for job in sorted(self.jobs.values(), key=lambda item: item["job_id"])
                if job.get("placement")
            ],
            "evaluations": self._current_evaluations(),
            "current_diagnostics": copy.deepcopy(self.current_diagnostics),
            "open_diagnostics": copy.deepcopy(self._open_diagnostics()),
            "diagnostic_history": copy.deepcopy(self.diagnostic_history),
            "current_preemptions": copy.deepcopy(self.current_preemptions),
            "preemption_history": copy.deepcopy(self.preemption_history),
            "current_requeues": copy.deepcopy(self.current_requeues),
            "requeue_history": copy.deepcopy(self.requeue_history),
            "current_placement_history": copy.deepcopy(self.current_placement_history),
            "placement_history": copy.deepcopy(self.placement_history),
            "last_incremental_scope": copy.deepcopy(self.last_incremental_scope),
            "last_full_recompute_check": copy.deepcopy(last_verification),
            "verification_history": copy.deepcopy(self.verification_history),
            "counters": copy.deepcopy(self.counters),
        }
        snapshot["snapshot_checksum"] = stable_hash(snapshot)
        return snapshot

    def _verify_against_full_replay(self) -> dict[str, Any]:
        full = Kernel(
            self.dataset,
            replay_mode=True,
            persist=False,
        )
        for _ in range(self.event_index + 1):
            full.process_next_event(capture=False)
        comparison = self._compare_with(full)
        comparison["event_id"] = self.current_event["event_id"] if self.current_event else None
        comparison["event_index"] = self.event_index
        comparison["logical_time"] = self.logical_time
        comparison["local_incremental_scope"] = copy.deepcopy(
            self.last_incremental_scope
        )
        return comparison

    def _compare_with(self, other: "Kernel") -> dict[str, Any]:
        first_divergence = None
        jobs_compared = 0
        for job_id in sorted(self.jobs):
            jobs_compared += 1
            local_job = self.jobs[job_id]
            full_job = other.jobs[job_id]
            local_placement = local_job.get("placement") or {}
            full_placement = full_job.get("placement") or {}
            field_pairs = (
                ("status", local_job["status"], full_job["status"]),
                ("declared_cpu", local_job["declared_cpu"], full_job["declared_cpu"]),
                (
                    "declared_mem_mb",
                    local_job["declared_mem_mb"],
                    full_job["declared_mem_mb"],
                ),
                (
                    "scheduled_demand.cpu",
                    local_job["scheduled_demand"]["cpu"],
                    full_job["scheduled_demand"]["cpu"],
                ),
                (
                    "scheduled_demand.mem_mb",
                    local_job["scheduled_demand"]["mem_mb"],
                    full_job["scheduled_demand"]["mem_mb"],
                ),
                (
                    "estimate.cpu.estimate",
                    local_job["estimate"]["cpu"]["estimate"],
                    full_job["estimate"]["cpu"]["estimate"],
                ),
                (
                    "estimate.memory_mb.estimate",
                    local_job["estimate"]["memory_mb"]["estimate"],
                    full_job["estimate"]["memory_mb"]["estimate"],
                ),
                ("node_id", local_placement.get("node_id"), full_placement.get("node_id")),
                (
                    "placement_decision_event",
                    local_placement.get("placement_decision_event"),
                    full_placement.get("placement_decision_event"),
                ),
                (
                    "scheduled_cpu",
                    local_placement.get("scheduled_cpu"),
                    full_placement.get("scheduled_cpu"),
                ),
                (
                    "scheduled_mem_mb",
                    local_placement.get("scheduled_mem_mb"),
                    full_placement.get("scheduled_mem_mb"),
                ),
                (
                    "placement_score.total_score",
                    (local_placement.get("placement_score") or {}).get("total_score"),
                    (full_placement.get("placement_score") or {}).get("total_score"),
                ),
            )
            for field, local_value, full_value in field_pairs:
                if local_value != full_value:
                    first_divergence = {
                        "job_id": job_id,
                        "field": field,
                        "local_value": local_value,
                        "full_recompute_value": full_value,
                    }
                    break
            if first_divergence is not None:
                break
        return {
            "identical": first_divergence is None,
            "jobs_compared": jobs_compared,
            "first_divergence": first_divergence,
            "message": (
                "no_divergence"
                if first_divergence is None
                else "first_divergence_located"
            ),
        }

    def run(self, max_events: int | None = None) -> dict[str, Any]:
        if self.persist and self.event_index < 0 and self.snapshot_dir is not None:
            self._initialize_snapshot()
        processed = 0
        while max_events is None or processed < max_events:
            event = self.process_next_event(capture=True)
            if event is None:
                break
            processed += 1
        return self.to_snapshot(
            snapshot_kind="final",
            last_verification=(
                self.verification_history[-1]
                if self.verification_history
                else None
            ),
        )


def load_latest_snapshot(snapshot_dir: str | Path) -> dict[str, Any] | None:
    directory = Path(snapshot_dir)
    if not directory.exists():
        return None
    candidates = sorted(
        path
        for path in directory.glob("state_*.json")
        if path.is_file()
    )
    if not candidates:
        full_path = directory.parent / "latest_snapshot.json"
        return read_json(full_path) if full_path.exists() else None
    full_path = directory.parent / "latest_snapshot.json"
    if full_path.exists():
        try:
            latest_full = read_json(full_path)
            newest_state = read_json(candidates[-1])
            if int(latest_full.get("event_index", -1)) >= int(
                newest_state.get("event_index", -1)
            ):
                return latest_full
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    latest = read_json(candidates[-1])
    if latest.get("snapshot_layout") != "compact_event":
        return latest

    merged = copy.deepcopy(latest)
    diagnostic_history: list[dict[str, Any]] = []
    preemption_history: list[dict[str, Any]] = []
    requeue_history: list[dict[str, Any]] = []
    placement_history: list[dict[str, Any]] = []
    verification_history: list[dict[str, Any]] = []
    for path in candidates:
        snapshot = read_json(path)
        diagnostic_history.extend(snapshot.get("current_diagnostics", []))
        preemption_history.extend(snapshot.get("current_preemptions", []))
        requeue_history.extend(snapshot.get("current_requeues", []))
        placement_history.extend(snapshot.get("current_placement_history", []))
        verification = snapshot.get("last_full_recompute_check")
        if verification:
            verification_history.append(verification)
    merged["snapshot_layout"] = "full"
    merged["diagnostic_history"] = diagnostic_history
    merged["preemption_history"] = preemption_history
    merged["requeue_history"] = requeue_history
    merged["placement_history"] = placement_history
    merged["verification_history"] = verification_history
    merged.pop("snapshot_checksum", None)
    merged["snapshot_checksum"] = stable_hash(merged)
    return merged


def snapshot_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    jobs = {job["job_id"]: job for job in snapshot["jobs"]}
    return {
        "event_index": snapshot["event_index"],
        "logical_time": snapshot["logical_time"],
        "status_counts": {
            status: sum(1 for job in jobs.values() if job["status"] == status)
            for status in ("not_submitted", "pending", "running", "completed")
        },
        "placement_count": len(snapshot["placements"]),
        "open_diagnostics": len(snapshot["open_diagnostics"]),
        "preemption_count": len(snapshot["preemption_history"]),
    }
