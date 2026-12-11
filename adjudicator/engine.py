from __future__ import annotations

import hashlib
import math
import re
import resource
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from .model import Config, LoadedInputs, Phase, Request, RollbackSpec, Version


EPSILON = 1e-9


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _stable_score(request: Request, version_id: str) -> float:
    digest = hashlib.blake2s(
        f"{request.request_id}|{version_id}|{request.duration:.6f}".encode("utf-8"),
        digest_size=4,
    ).digest()
    return round(60.0 + int.from_bytes(digest, "big") / 2**32 * 41.0, 2)


def _peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB, macOS reports bytes. This project targets WSL/Linux.
    return usage / 1024.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _case_key(value: str) -> str:
    return value.strip().casefold()


def _stable_weighted_pick(items: list[tuple[str, float]], salt: str) -> str:
    if len(items) == 1:
        return items[0][0]
    total = sum(max(0.0, weight) for _, weight in items)
    if total <= 0:
        return min(items, key=lambda item: _case_key(item[0]))[0]
    digest = hashlib.blake2s(f"{salt}|{total:.12f}".encode("utf-8"), digest_size=8).digest()
    point = int.from_bytes(digest, "big") / 2**64 * total
    running = 0.0
    for version, weight in sorted(items, key=lambda item: _case_key(item[0])):
        running += max(0.0, weight)
        if point <= running + EPSILON:
            return version
    return sorted(items, key=lambda item: _case_key(item[0]))[-1][0]


class QuotaAllocator:
    """Largest-deficit allocator with exact long-run proportions."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)

    def choose(
        self,
        key: tuple[str, str],
        target: dict[str, float],
        available: Iterable[str],
    ) -> str:
        available_list = sorted(set(available), key=_case_key)
        if not available_list:
            raise ValueError("quota allocator needs at least one available version")
        if len(available_list) == 1:
            return available_list[0]
        weights = {version: max(0.0, target.get(version, 0.0)) for version in available_list}
        weight_sum = sum(weights.values())
        if weight_sum <= EPSILON:
            weights = {version: 1.0 for version in available_list}
            weight_sum = float(len(available_list))
        counts = self._counts[key]
        total = sum(counts.values())
        next_total = total + 1
        best_version = available_list[0]
        best_score = -float("inf")
        for version in available_list:
            expected = weights[version] / weight_sum * next_total
            score = expected - counts[version]
            if score > best_score + EPSILON:
                best_score = score
                best_version = version
            elif abs(score - best_score) <= EPSILON and _case_key(version) < _case_key(best_version):
                best_version = version
        counts[best_version] += 1
        return best_version


def _target_weights(phase: Phase) -> dict[str, float]:
    weights: Counter[str] = Counter(phase.targets)
    for class_target in phase.class_targets.values():
        for version, weight in class_target.items():
            weights[version] += weight
    return {version: weight for version, weight in weights.items() if weight > 0}


class ResidencyManager:
    """Deterministic memory-cap planner.

    A version only occupies its declared scoring peak after initialization has
    completed. The planner therefore keeps loading metadata separately and only
    accounts memory for the ready resident subset.
    """

    def __init__(self, versions: list[Version], memory_limit_mib: float):
        self.version_map = {version.version_id: version for version in versions}
        self.memory_limit_mib = memory_limit_mib
        self.resident: set[str] = set()
        self.ready: set[str] = set()
        self.loading: dict[str, float] = {}
        self.pin_versions: set[str] = set()
        self.chosen_targets: set[str] = set()
        self.phase: Phase | None = None
        self.first_phase = True
        self.rollback_target: str | None = None
        self.rollback_ready_tick: float | None = None
        self.target_weights: dict[str, float] = {}
        self.last_decision_reason = "all_required_versions_fit"
        self.last_decision_basis = "memory_limit_satisfied"

    def memory(self, versions: Iterable[str]) -> float:
        return sum(self.version_map[version].memory_mib for version in versions)

    def _subset_key(self, subset: set[str]) -> tuple[Any, ...]:
        weight = sum(self.target_weights.get(version, 0.0) for version in subset)
        overlap = len(subset & self.resident)
        return (
            weight,
            overlap,
            -len(subset),
            tuple(sorted((_case_key(version) for version in subset))),
        )

    def select_target_subset(self, required: set[str]) -> set[str]:
        candidates = [version for version in required if version in self.version_map]
        fitting: list[set[str]] = []
        for mask in range(1 << len(candidates)):
            subset = {
                candidates[index]
                for index in range(len(candidates))
                if mask & (1 << index)
            }
            if self.memory(subset) <= self.memory_limit_mib + EPSILON:
                fitting.append(subset)
        if not fitting:
            self.last_decision_reason = "no_required_version_fits_memory_cap"
            self.last_decision_basis = (
                "exclude_each_version_whose_declared_peak_exceeds_cap; deterministic subset is empty"
            )
            return set()
        selected = max(fitting, key=self._subset_key)
        if len(selected) == len(required):
            self.last_decision_reason = "all_required_versions_fit"
            self.last_decision_basis = "required_target_set_resident_within_cap"
        else:
            self.last_decision_reason = "target_subset_selected_under_memory_cap"
            self.last_decision_basis = (
                "maximize_required_target_weight; then_preserve_already_resident_versions; "
                "then_minimize_resident_count; then_version_id"
            )
        return selected

    def begin_initial_phase(self, phase: Phase, tick: float, initial_version: str | None) -> None:
        self.phase = phase
        self.first_phase = False
        required = set(phase.required_versions())
        self.target_weights = _target_weights(phase)
        self.chosen_targets = self.select_target_subset(required)
        # The baseline phase is already initialized before the lesson begins.
        self.ready.update(required)
        self.resident = set(self.chosen_targets)
        if initial_version and initial_version in self.version_map:
            if self.version_map[initial_version].memory_mib <= self.memory_limit_mib + EPSILON:
                self.resident = {initial_version}
                self.ready.add(initial_version)
        self.pin_versions = set(self.resident)

    def begin_phase(self, phase: Phase, tick: float) -> None:
        if self.phase is None:
            self.begin_initial_phase(phase, tick, None)
            return
        self.phase = phase
        required = set(phase.required_versions())
        self.target_weights = _target_weights(phase)
        self.pin_versions = set(self.resident)
        self.chosen_targets = self.select_target_subset(required)
        for version in sorted(self.chosen_targets - self.ready - set(self.loading), key=_case_key):
            declaration = self.version_map[version]
            self.loading[version] = tick + max(0.0, declaration.init_ticks)

    def activate_rollback(self, target: str, tick: float) -> None:
        self.rollback_target = target
        self.rollback_ready_tick = None
        if target not in self.version_map:
            return
        if target in self.ready:
            self.rollback_ready_tick = tick
        else:
            declaration = self.version_map[target]
            self.rollback_ready_tick = tick + max(0.0, declaration.init_ticks)
            self.loading.setdefault(target, self.rollback_ready_tick)

    def _promote_ready(self, tick: float) -> None:
        due = [version for version, ready_tick in self.loading.items() if ready_tick <= tick + EPSILON]
        for version in due:
            self.loading.pop(version, None)
            self.ready.add(version)

    def on_tick(
        self,
        tick: float,
        phase: Phase,
        in_window: bool,
    ) -> None:
        self._promote_ready(tick)
        if self.rollback_target is not None:
            target = self.rollback_target
            if target not in self.version_map:
                self.resident = set()
            elif self.version_map[target].memory_mib > self.memory_limit_mib + EPSILON:
                self.resident = set()
            elif target in self.ready:
                self.resident = {target}
            else:
                # Do not route new requests to a model that was rolled back.
                self.resident = set()
            return
        if in_window:
            candidates = set(self.pin_versions) & self.ready
            if candidates:
                self.resident = candidates
            return
        ready_targets = set(self.chosen_targets) & self.ready
        if ready_targets:
            self.resident = ready_targets
        # If no target is ready yet, the previous resident set remains the
        # bounded fallback. Requests are served immediately, never queued.

    def snapshot(self, phase: Phase, in_window: bool) -> dict[str, Any]:
        required = set(phase.required_versions())
        if self.rollback_target is not None:
            context_required = {self.rollback_target}
        else:
            context_required = set(required)
        required_memory = self.memory(context_required)
        resident = set(self.resident)
        resident_memory = self.memory(resident)
        kept = resident & context_required
        dropped = context_required - kept
        pressure = required_memory > self.memory_limit_mib + EPSILON
        decision_reason = self.last_decision_reason
        decision_basis = self.last_decision_basis
        if pressure:
            if self.rollback_target is not None:
                rollback_memory = self.memory(
                    [self.rollback_target] if self.rollback_target in self.version_map else []
                )
                if rollback_memory > self.memory_limit_mib + EPSILON:
                    decision_reason = "rollback_target_exceeds_memory_cap"
                    decision_basis = "rollback_target_alone_does_not_fit_memory_cap"
                elif len(self.chosen_targets) < len(required):
                    decision_reason = "rollback_target_displaces_stage_targets"
                    decision_basis = "rollback_target_is_mandatory; next_keep_max_target_weight"
                else:
                    decision_reason = "rollback_target_plus_stage_targets_exceeds_cap"
                    decision_basis = "rollback_target_has_precedence_over_nonessential_stage_residency"
            elif len(self.chosen_targets) < len(required):
                decision_reason = "target_subset_selected_under_memory_cap"
                decision_basis = (
                    "maximize_required_target_weight; then_preserve_already_resident_versions; "
                    "then_minimize_resident_count; then_version_id"
                )
            else:
                decision_reason = "required_target_set_exceeds_memory_cap"
                decision_basis = "deterministic_subset_has_not_yet_been_promoted"
        return {
            "phase_id": phase.phase_id,
            "in_switch_window": in_window,
            "rollback_target": self.rollback_target,
            "resident_versions": sorted(resident, key=_case_key),
            "resident_count": len(resident),
            "memory_mib": round(resident_memory, 6),
            "memory_limit_mib": self.memory_limit_mib,
            "over_limit": resident_memory > self.memory_limit_mib + EPSILON,
            "required_versions": sorted(context_required, key=_case_key),
            "required_memory_mib": round(required_memory, 6),
            "kept_versions": sorted(kept, key=_case_key),
            "dropped_versions": sorted(dropped, key=_case_key),
            "pressure": pressure,
            "loading_versions": {
                version: ready_tick
                for version, ready_tick in sorted(self.loading.items(), key=lambda item: _case_key(item[0]))
            },
            "ready_versions": sorted(self.ready, key=_case_key),
            "chosen_targets": sorted(self.chosen_targets, key=_case_key),
            "pin_versions": sorted(self.pin_versions, key=_case_key),
            "decision_reason": decision_reason,
            "decision_basis": decision_basis,
        }


@dataclass
class PhaseAccumulator:
    phase: Phase
    index: int
    target_expected: Counter[str] = field(default_factory=Counter)
    actual: Counter[str] = field(default_factory=Counter)
    failures: Counter[str] = field(default_factory=Counter)
    assignment_reasons: Counter[str] = field(default_factory=Counter)
    window_actual: Counter[str] = field(default_factory=Counter)
    window_request_count: int = 0
    window_failure_count: int = 0
    window_deflection_count: int = 0
    post_window_request_count: int = 0
    post_window_success_count: int = 0
    post_window_failure_count: int = 0
    rollback_override_count: int = 0
    required_memory_mib: float = 0.0
    required_versions: set[str] = field(default_factory=set)
    kept_versions: set[str] = field(default_factory=set)
    dropped_target_versions: set[str] = field(default_factory=set)
    target_version_late_count: int = 0

    def record_success(
        self,
        version: str,
        *,
        in_window: bool,
        rollback_override: bool,
        pin_versions: set[str],
        class_target: dict[str, float],
        assignment_reason: str,
    ) -> None:
        self.assignment_reasons[assignment_reason] += 1
        if in_window:
            self.window_request_count += 1
            self.window_actual[version] += 1
            if not rollback_override and version not in pin_versions:
                self.window_deflection_count += 1
            return
        self.post_window_request_count += 1
        if rollback_override:
            self.rollback_override_count += 1
            return
        self.post_window_success_count += 1
        self.actual[version] += 1
        for target_version, weight in class_target.items():
            self.target_expected[target_version] += weight
        if assignment_reason in {"resident_fallback", "no_target_resident"}:
            self.target_version_late_count += 1

    def record_failure(self, *, in_window: bool, reason: str) -> None:
        self.failures[reason] += 1
        if in_window:
            self.window_request_count += 1
            self.window_failure_count += 1
        else:
            self.post_window_request_count += 1
            self.post_window_failure_count += 1

    def update_memory(self, snapshot: dict[str, Any]) -> None:
        self.required_memory_mib = max(self.required_memory_mib, snapshot["required_memory_mib"])
        if not self.required_versions:
            self.required_versions = set(snapshot["required_versions"])
        if snapshot.get("rollback_target") is None:
            self.kept_versions = set(snapshot["kept_versions"])
            self.dropped_target_versions = set(snapshot["dropped_versions"])

    def finalize(self, previous_flagged: bool) -> dict[str, Any]:
        actual_total = sum(self.actual.values())
        expected_total = sum(self.target_expected.values())
        if actual_total:
            actual_ratios = {
                version: count / actual_total for version, count in sorted(self.actual.items())
            }
        else:
            actual_ratios = {}
        if expected_total > EPSILON:
            expected_ratios = {
                version: weight / expected_total
                for version, weight in sorted(self.target_expected.items())
            }
        else:
            expected_ratios = dict(self.phase.targets)
            if not expected_ratios and self.phase.class_targets:
                expected_ratios = {
                    version: 1.0 / len(self.phase.required_versions())
                    for version in self.phase.required_versions()
                }
        all_versions = set(actual_ratios) | set(expected_ratios)
        deviations_pp = {
            version: abs(actual_ratios.get(version, 0.0) - expected_ratios.get(version, 0.0))
            * 100.0
            for version in sorted(all_versions, key=_case_key)
        }
        max_deviation = max(deviations_pp.values(), default=0.0)
        flag_reasons: list[str] = []
        if self.post_window_success_count == 0:
            flag_reasons.append("insufficient_post_window_arrivals")
        if max_deviation > 2.0 + EPSILON:
            flag_reasons.append("target_ratio_deviation_gt_2pp")
        target_required = set(self.phase.required_versions())
        if self.required_memory_mib > 0 and self.dropped_target_versions:
            flag_reasons.append("required_versions_cannot_co_reside")
        if self.target_version_late_count:
            flag_reasons.append("target_version_not_resident_for_some_arrivals")
        if self.rollback_override_count:
            flag_reasons.append("stage_interrupted_by_rollback")
        flagged = bool(flag_reasons and (
            "insufficient_post_window_arrivals" in flag_reasons
            or "target_ratio_deviation_gt_2pp" in flag_reasons
            or "required_versions_cannot_co_reside" in flag_reasons
            or "target_version_not_resident_for_some_arrivals" in flag_reasons
        ))
        entry_claimed = self.index > 0 and not previous_flagged
        progression_claimed = not flagged
        stable_after_stage = not flagged
        if previous_flagged:
            commit_status = "held_uncommitted_after_flagged_previous"
        elif flagged:
            commit_status = "entered_but_flagged_not_committed"
        elif self.index == 0:
            commit_status = "baseline_stable"
        else:
            commit_status = "advanced_and_committed"
        window_total = sum(self.window_actual.values())
        window_ratios = (
            {version: count / window_total for version, count in sorted(self.window_actual.items())}
            if window_total
            else {}
        )
        return {
            "phase_id": self.phase.phase_id,
            "phase_index": self.index,
            "start_tick": self.phase.start_tick,
            "end_tick": self.phase.end_tick,
            "window_start": self.phase.effective_window_start,
            "window_end": self.phase.effective_window_end,
            "target_ratios": dict(self.phase.targets),
            "expected_target_ratios": expected_ratios,
            "actual_ratios": actual_ratios,
            "deviation_pp": deviations_pp,
            "max_deviation_pp": round(max_deviation, 9),
            "flagged": flagged,
            "flag_reasons": flag_reasons,
            "commit_status": commit_status,
            "entry_claimed": entry_claimed,
            "progression_claimed": progression_claimed,
            "stable_after_stage": stable_after_stage,
            "window_request_count": self.window_request_count,
            "window_actual_ratios": window_ratios,
            "window_deflection_count": self.window_deflection_count,
            "post_window_request_count": self.post_window_request_count,
            "post_window_success_count": self.post_window_success_count,
            "post_window_failure_count": self.post_window_failure_count,
            "rollback_override_count": self.rollback_override_count,
            "required_versions": sorted(target_required, key=_case_key),
            "required_memory_mib": round(self.required_memory_mib, 6),
            "kept_versions": sorted(self.kept_versions & target_required, key=_case_key),
            "dropped_target_versions": sorted(
                self.dropped_target_versions & target_required, key=_case_key
            ),
            "failures": dict(sorted(self.failures.items())),
            "assignment_reasons": dict(sorted(self.assignment_reasons.items())),
        }


@dataclass
class RollbackState:
    spec: RollbackSpec
    configured_effective_tick: float | None
    effective_tick: float | None = None
    status: str = "pending"
    trigger_reason: str = ""
    checked: bool = False
    source_versions: set[str] = field(default_factory=set)
    pre_request_count: int = 0
    post_request_count: int = 0
    post_success_count: int = 0
    post_failure_count: int = 0
    post_assignment_mismatch_count: int = 0
    residual_to_source_count: int = 0
    result_version_conflict_count: int = 0
    failures: Counter[str] = field(default_factory=Counter)
    active: bool = False

    def finalize(self) -> dict[str, Any]:
        return {
            "rollback_id": self.spec.rollback_id,
            "configured_effective_tick": self.configured_effective_tick,
            "effective_tick": self.effective_tick,
            "target_version": self.spec.target_version,
            "source_versions": sorted(self.source_versions, key=_case_key),
            "condition": _jsonable(self.spec.condition),
            "trigger_reason": self.trigger_reason or "not_triggered",
            "pre_request_count": self.pre_request_count,
            "post_request_count": self.post_request_count,
            "post_success_count": self.post_success_count,
            "post_failure_count": self.post_failure_count,
            "post_assignment_mismatch_count": self.post_assignment_mismatch_count,
            "residual_to_source_count": self.residual_to_source_count,
            "result_version_conflict_count": self.result_version_conflict_count,
            "failures": dict(sorted(self.failures.items())),
        }


@dataclass
class EngineOptions:
    record_ledger: bool = True
    append: bool = False
    high_rate_multiplier: float = 3.0


@dataclass
class RunResult:
    run_id: str
    summary: dict[str, Any]
    invariants: dict[str, Any]


class AdjudicationEngine:
    def __init__(self, inputs: LoadedInputs, options: EngineOptions | None = None):
        self.inputs = inputs
        self.options = options or EngineOptions()
        self.config: Config = inputs.config
        self.versions = inputs.versions
        self.version_map = {version.version_id: version for version in self.versions}
        self.alias_index = {
            alias.casefold(): version.version_id
            for version in self.versions
            for alias in (version.version_id, *version.aliases)
        }
        self.phases = sorted(self.config.phases, key=lambda phase: (phase.start_tick, phase.source_index))
        self.phase_starts = [phase.start_tick for phase in self.phases]
        self.phase_index_by_id = {
            phase.phase_id: index for index, phase in enumerate(self.phases)
        }
        self.phase_accumulators = [
            PhaseAccumulator(phase=phase, index=index) for index, phase in enumerate(self.phases)
        ]
        self.quota = QuotaAllocator()
        self.residency = ResidencyManager(self.versions, self.config.memory_limit_mib)
        self.current_phase_index = -1
        self.current_phase: Phase | None = None
        self.window_pin_versions: set[str] = set()
        self.window_class_choice: dict[str, str] = {}
        self.rollback_states = [
            RollbackState(
                spec=spec,
                configured_effective_tick=spec.effective_tick,
            )
            for spec in self.config.rollbacks
        ]
        self.active_rollbacks: list[RollbackState] = []
        self.ever_assigned: set[str] = set()
        self.request_tick_counts: Counter[float] = Counter()
        self.failure_reasons: Counter[str] = Counter()
        self.success_count = 0
        self.failure_count = 0
        self.version_mismatch_count = 0
        self.result_version_conflict_count = 0
        self.window_request_count = 0
        self.window_deflection_count = 0
        self.post_window_request_count = 0
        self.memory_over_limit_ticks = 0
        self.memory_pressure_ticks = 0
        self.memory_decision_ticks: set[float] = set()
        self.memory_decision_reason_counts: Counter[str] = Counter()
        self.memory_decision_by_phase: Counter[str] = Counter()
        self._previous_segment: dict[str, Any] | None = None
        self._processed = 0
        self._all_failure_rows: list[dict[str, Any]] = []
        self._requests_by_tick: dict[float, list[Request]] = defaultdict(list)
        self._invalid_requests: list[Request] = []
        self._runs_started = _utc_now()
        self._started_monotonic = time.monotonic()
        self._sink: Any | None = None
        self._segment_index = 0

    def run(self, sink: Any, run_id: str) -> RunResult:
        self._sink = sink
        sink.begin_run(
            self._runs_started,
            request_count=len(self.inputs.requests),
            phase_count=len(self.phases),
            rollback_count=len(self.rollback_states),
        )
        for version in self.versions:
            sink.add_version(version)

        for request in self.inputs.requests:
            if (
                request.validation_error is not None
                or not math.isfinite(request.tick)
            ):
                self._invalid_requests.append(request)
            else:
                self._requests_by_tick[request.tick].append(request)
                self.request_tick_counts[request.tick] += 1

        event_ticks: set[float] = set(self._requests_by_tick)
        for phase in self.phases:
            event_ticks.add(phase.start_tick)
            event_ticks.add(phase.end_tick)
            event_ticks.add(phase.effective_window_start)
            event_ticks.add(phase.effective_window_end)
            for version in self.versions:
                if version.init_ticks > 0:
                    event_ticks.add(phase.start_tick + version.init_ticks)
        for rollback in self.rollback_states:
            if rollback.spec.effective_tick is not None:
                event_ticks.add(rollback.spec.effective_tick)
                for version in self.versions:
                    if version.init_ticks > 0:
                        event_ticks.add(rollback.spec.effective_tick + version.init_ticks)
            if rollback.spec.check_tick is not None:
                event_ticks.add(rollback.spec.check_tick)
        event_ticks = {tick for tick in event_ticks if math.isfinite(tick)}

        for tick in sorted(event_ticks):
            self._start_tick_events(tick)
            self._activate_rollbacks(tick)
            if self.current_phase is None:
                # Requests before the declared first phase use the first phase
                # as the baseline rather than being silently dropped.
                self._begin_phase(0, tick)
            assert self.current_phase is not None
            in_window = self._in_switch_window(self.current_phase, tick)
            self.residency.on_tick(tick, self.current_phase, in_window)
            self._record_ledger(tick, in_window)
            requests = sorted(
                self._requests_by_tick.get(tick, ()),
                key=lambda request: (-request.priority, request.source_index),
            )
            for request in requests:
                self._process_request(request, tick, in_window)

        for request in sorted(self._invalid_requests, key=lambda item: item.source_index):
            self._record_failed_request(
                request,
                phase_id=None,
                in_window=False,
                rollback=None,
                reason=request.validation_error or "invalid_request",
                detail="request was rejected before model assignment",
                window_versions=[],
            )

        # Evaluate conditions that were configured without an explicit effective
        # time at the first phase boundary.
        self._evaluate_unchecked_rollbacks_at_end()

        # Close the final residency segment.
        if self._previous_segment is not None:
            last_tick = max(event_ticks) if event_ticks else 0.0
            self._previous_segment["valid_to"] = last_tick + 1.0
            sink.add_segment(self._previous_segment)
            self._previous_segment = None

        phase_rows = self._finalize_phases(sink)
        rollback_rows = self._finalize_rollbacks(sink)
        rate_overlap = self._rate_overlap(phase_rows, rollback_rows)
        sink.add_rate_overlap(rate_overlap)
        sink.flush()

        duration = time.monotonic() - self._started_monotonic
        peak_rss = _peak_rss_mib()
        summary, invariants = self._summary(
            duration_seconds=duration,
            peak_rss_mib=peak_rss,
            phase_rows=phase_rows,
            rollback_rows=rollback_rows,
            rate_overlap=rate_overlap,
        )
        summary["run_id"] = run_id
        sink.finish_run(
            finished_at=_utc_now(),
            duration_seconds=duration,
            peak_rss_mib=peak_rss,
            success_count=self.success_count,
            failure_count=self.failure_count,
            summary=summary,
            invariants=invariants,
        )
        return RunResult(run_id=run_id, summary=summary, invariants=invariants)

    def _start_tick_events(self, tick: float) -> None:
        while (
            self.current_phase_index + 1 < len(self.phases)
            and self.phases[self.current_phase_index + 1].start_tick <= tick + EPSILON
        ):
            self._begin_phase(self.current_phase_index + 1, tick)

    def _begin_phase(self, index: int, tick: float) -> None:
        phase = self.phases[index]
        if index == 0 and self.current_phase_index < 0:
            self.residency.begin_initial_phase(
                phase, tick, self.config.initial_version
            )
        else:
            self.residency.begin_phase(phase, tick)
        self.current_phase_index = index
        self.current_phase = phase
        self.window_pin_versions = set(self.residency.pin_versions)
        self.window_class_choice.clear()
        self.phase_accumulators[index].update_memory(
            self.residency.snapshot(phase, self._in_switch_window(phase, tick))
        )

    @staticmethod
    def _in_switch_window(phase: Phase, tick: float) -> bool:
        return (
            phase.effective_window_start <= tick + EPSILON
            and tick < phase.effective_window_end - EPSILON
            and phase.effective_window_end > phase.effective_window_start + EPSILON
        )

    def _phase_for_tick(self, tick: float) -> Phase:
        if self.current_phase is not None:
            return self.current_phase
        index = max(0, bisect_right(self.phase_starts, tick) - 1)
        return self.phases[index]

    def _activate_rollbacks(self, tick: float) -> None:
        for state in self.rollback_states:
            if state.status != "pending":
                continue
            if state.spec.triggered is False:
                state.status = "skipped"
                state.trigger_reason = "triggered_false_in_config"
                continue
            if state.spec.effective_tick is not None:
                if tick + EPSILON >= state.spec.effective_tick:
                    # An explicit effective tick is an already adjudicated
                    # rollback decision. The condition field remains useful as
                    # an audit explanation even when it is natural language.
                    self._activate_rollback_state(state, tick, "configured_effective_tick")
                continue
            if state.spec.check_tick is not None:
                if tick + EPSILON >= state.spec.check_tick and not state.checked:
                    state.checked = True
                    if state.spec.triggered is True or self._condition_truth(state.spec.condition):
                        self._activate_rollback_state(state, tick, "condition_true_at_check_tick")
                    else:
                        state.status = "skipped"
                        state.trigger_reason = "condition_false_at_check_tick"
                continue
            if state.spec.triggered is True:
                self._activate_rollback_state(state, tick, "triggered_without_explicit_tick")

    def _evaluate_unchecked_rollbacks_at_end(self) -> None:
        for state in self.rollback_states:
            if state.status != "pending":
                continue
            if state.spec.check_tick is not None:
                state.checked = True
                if self._condition_truth(state.spec.condition):
                    tick = max(state.spec.check_tick, self.current_phase.start_tick if self.current_phase else 0.0)
                    self._activate_rollback_state(state, tick, "condition_true_at_deferred_check")
                else:
                    state.status = "skipped"
                    state.trigger_reason = "condition_false_at_deferred_check"
            elif self._condition_truth(state.spec.condition):
                tick = self.current_phase.end_tick if self.current_phase else 0.0
                self._activate_rollback_state(state, tick, "condition_true_at_deferred_evaluation")
            else:
                state.status = "skipped"
                state.trigger_reason = "condition_false_at_deferred_evaluation"

    def _activate_rollback_state(self, state: RollbackState, tick: float, reason: str) -> None:
        if state.active:
            return
        # Close the prior rollback's accounting interval. A newer rollback is
        # authoritative for subsequent requests.
        for previous in self.active_rollbacks:
            previous.active = False
        state.effective_tick = tick
        state.status = "active"
        state.active = True
        state.trigger_reason = reason
        state.pre_request_count = self._processed
        state.post_request_count = 0
        if state.spec.source_versions:
            state.source_versions = set(state.spec.source_versions)
        else:
            state.source_versions = set(self.ever_assigned) - {state.spec.target_version}
        self.active_rollbacks = [state]
        self.residency.activate_rollback(state.spec.target_version, tick)

    def _condition_truth(self, condition: Any) -> bool:
        if condition is None:
            return True
        if isinstance(condition, bool):
            return condition
        if isinstance(condition, (int, float)):
            return bool(condition)
        if isinstance(condition, dict):
            metric, _ = self._pick_condition_value(
                condition, ("metric", "field", "name", "指标", "字段")
            )
            op, _ = self._pick_condition_value(condition, ("op", "operator", "comparison", "比较"))
            threshold, _ = self._pick_condition_value(
                condition, ("threshold", "value", "limit", "阈值")
            )
            if metric is not None and op is not None and threshold is not None:
                try:
                    return self._compare_metric(str(metric), str(op), float(threshold))
                except (TypeError, ValueError):
                    return False
            return bool(condition)
        text = str(condition).strip().casefold()
        if text in {"always", "manual", "true", "1", "总是", "手动", "立即"}:
            return True
        if text in {"never", "false", "0", "从不"}:
            return False
        match = re.search(
            r"([a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_\u4e00-\u9fff]*)\s*(>=|<=|==|!=|>|<|=)\s*([-+]?\d+(?:\.\d+)?)\s*(%?)",
            text,
        )
        if match:
            metric, operator, raw_threshold, percent = match.groups()
            threshold = float(raw_threshold)
            if percent:
                threshold /= 100.0
            if operator == "=":
                operator = "=="
            return self._compare_metric(metric, operator, threshold)
        return False

    @staticmethod
    def _pick_condition_value(mapping: dict[Any, Any], names: Iterable[str]) -> tuple[Any, Any]:
        normalized = {_case_key(key): key for key in mapping}
        for name in names:
            actual = normalized.get(_case_key(name))
            if actual is not None:
                return mapping[actual], actual
        return None, None

    def _current_phase_deviation(self) -> tuple[float, bool]:
        if self.current_phase_index < 0:
            return 0.0, True
        accumulator = self.phase_accumulators[self.current_phase_index]
        actual_total = sum(accumulator.actual.values())
        if actual_total == 0:
            return 0.0, False
        expected_total = sum(accumulator.target_expected.values())
        if expected_total <= 0:
            return 0.0, True
        max_deviation = 0.0
        for version in set(accumulator.actual) | set(accumulator.target_expected):
            actual = accumulator.actual.get(version, 0) / actual_total
            expected = accumulator.target_expected.get(version, 0.0) / expected_total
            max_deviation = max(max_deviation, abs(actual - expected) * 100.0)
        return max_deviation, max_deviation <= 2.0 + EPSILON

    def _compare_metric(self, metric: str, operator: str, threshold: float) -> bool:
        key = _case_key(metric)
        deviation_pp, stable = self._current_phase_deviation()
        metrics = {
            "requests": float(self._processed),
            "processed_requests": float(self._processed),
            "failure_count": float(self.failure_count),
            "failure_rate": (self.failure_count / self._processed) if self._processed else 0.0,
            "error_rate": (self.failure_count / self._processed) if self._processed else 0.0,
            "unknown_version_count": float(self.failure_reasons.get("unknown_requested_version", 0)),
            "memory_pressure_ticks": float(self.memory_pressure_ticks),
            "memory_over_limit_ticks": float(self.memory_over_limit_ticks),
            "window_deflection_count": float(self.window_deflection_count),
            "phase_deviation_pp": deviation_pp,
            "deviation_pp": deviation_pp,
            "max_deviation_pp": deviation_pp,
            "phase_stable": 1.0 if stable else 0.0,
        }
        if key not in metrics:
            # Common compact aliases.
            if "deviation" in key:
                key = "phase_deviation_pp"
            elif "failure" in key or "error" in key:
                key = "failure_rate"
            elif "memory" in key:
                key = "memory_pressure_ticks"
            else:
                return False
        value = metrics[key]
        return {
            ">": value > threshold,
            ">=": value >= threshold,
            "<": value < threshold,
            "<=": value <= threshold,
            "==": abs(value - threshold) <= EPSILON,
            "!=": abs(value - threshold) > EPSILON,
        }.get(operator, False)

    def _choose_window_version(self, request: Request) -> str:
        class_id = request.class_id
        cached = self.window_class_choice.get(class_id)
        if cached is not None:
            return cached
        candidates = sorted(self.window_pin_versions, key=_case_key)
        previous_target: dict[str, float] = {}
        if self.current_phase_index > 0:
            previous_target = self.phases[self.current_phase_index - 1].targets_for_class(class_id)
        weighted = [(version, previous_target.get(version, 0.0)) for version in candidates]
        if sum(weight for _, weight in weighted) <= EPSILON:
            weighted = [(version, 1.0) for version in candidates]
        selected = _stable_weighted_pick(
            weighted,
            f"{self.current_phase.phase_id}|{class_id}|{','.join(candidates)}",
        )
        self.window_class_choice[class_id] = selected
        return selected

    def _effective_class_target(self, phase: Phase, class_id: str) -> tuple[dict[str, float], str]:
        target = phase.targets_for_class(class_id)
        if target:
            return target, "declared"
        versions = phase.required_versions()
        if versions:
            return {version: 1.0 / len(versions) for version in versions}, "undeclared_class_equal_split"
        return {}, "no_target"

    def _process_request(self, request: Request, tick: float, in_window: bool) -> None:
        phase = self._phase_for_tick(tick)
        phase_index = self.phase_index_by_id.get(phase.phase_id, self.current_phase_index)
        if phase_index < 0:
            phase_index = 0
        accumulator = self.phase_accumulators[phase_index]
        rollback = self.active_rollbacks[-1] if self.active_rollbacks else None
        rollback_override = rollback is not None
        window_versions = sorted(self.window_pin_versions, key=_case_key) if in_window else []
        snapshot = self.residency.snapshot(phase, in_window)

        if request.requested_version is not None:
            # The platform still routes the request; an unknown explicit alias
            # is a receipt-integrity error and must not produce an empty result.
            if request.requested_version.strip().casefold() not in self.alias_index:
                self._record_failed_request(
                    request,
                    phase_id=phase.phase_id,
                    in_window=in_window,
                    rollback=rollback,
                    reason="unknown_requested_version",
                    detail=f"request references unknown version {request.requested_version!r}",
                    window_versions=window_versions,
                )
                accumulator.record_failure(in_window=in_window, reason="unknown_requested_version")
                return

        if rollback is not None:
            target = rollback.spec.target_version
            declaration = self.version_map[target]
            if declaration.memory_mib > self.config.memory_limit_mib + EPSILON:
                reason = "rollback_target_exceeds_memory_cap"
                detail = (
                    f"rollback {rollback.spec.rollback_id!r} target {target!r} declares "
                    f"{declaration.memory_mib:.3f} MiB > cap {self.config.memory_limit_mib:.3f} MiB"
                )
                self._record_failed_request(
                    request,
                    phase_id=phase.phase_id,
                    in_window=in_window,
                    rollback=rollback,
                    reason=reason,
                    detail=detail,
                    window_versions=window_versions,
                )
                accumulator.record_failure(in_window=in_window, reason=reason)
                return
            if target not in self.residency.resident:
                reason = "rollback_target_initializing"
                detail = (
                    f"rollback target {target!r} is not ready until tick "
                    f"{self.residency.rollback_ready_tick!r}; request was not queued"
                )
                self._record_failed_request(
                    request,
                    phase_id=phase.phase_id,
                    in_window=in_window,
                    rollback=rollback,
                    reason=reason,
                    detail=detail,
                    window_versions=window_versions,
                )
                accumulator.record_failure(in_window=in_window, reason=reason)
                return
            self._record_successful_request(
                request,
                phase=phase,
                phase_index=phase_index,
                in_window=in_window,
                rollback=rollback,
                version=target,
                assignment_reason="rollback_target",
                window_versions=window_versions,
            )
            return

        if in_window and self.window_pin_versions:
            version = self._choose_window_version(request)
            if version not in self.residency.resident:
                version = self._fallback_resident(phase)
            if version is not None:
                self._record_successful_request(
                    request,
                    phase=phase,
                    phase_index=phase_index,
                    in_window=True,
                    rollback=None,
                    version=version,
                    assignment_reason="window_switch_snapshot",
                    window_versions=window_versions,
                )
                return
        if in_window:
            version = self._fallback_resident(phase)
            if version is not None:
                self._record_successful_request(
                    request,
                    phase=phase,
                    phase_index=phase_index,
                    in_window=True,
                    rollback=None,
                    version=version,
                    assignment_reason="window_snapshot_fallback",
                    window_versions=window_versions,
                )
                return

        class_target, target_reason = self._effective_class_target(phase, request.class_id)
        resident = sorted(self.residency.resident, key=_case_key)
        available = [version for version in resident if class_target.get(version, 0.0) > 0]
        if available:
            version = self.quota.choose(
                (phase.phase_id, request.class_id),
                class_target,
                available,
            )
            all_target = {
                version for version, weight in class_target.items() if weight > 0
            }
            if set(available) == all_target:
                assignment_reason = "phase_target_quota"
            else:
                assignment_reason = "memory_subset_quota"
            self._record_successful_request(
                request,
                phase=phase,
                phase_index=phase_index,
                in_window=False,
                rollback=None,
                version=version,
                assignment_reason=assignment_reason,
                window_versions=[],
            )
            return

        fallback = self._fallback_resident(phase)
        if fallback is None:
            reason = "no_resident_model"
            detail = (
                f"no ready model fits memory cap {self.config.memory_limit_mib:.3f} MiB "
                f"for phase {phase.phase_id!r}"
            )
            self._record_failed_request(
                request,
                phase_id=phase.phase_id,
                in_window=in_window,
                rollback=None,
                reason=reason,
                detail=detail,
                window_versions=window_versions,
            )
            accumulator.record_failure(in_window=in_window, reason=reason)
            return
        reason = "resident_fallback" if target_reason == "declared" else target_reason
        self._record_successful_request(
            request,
            phase=phase,
            phase_index=phase_index,
            in_window=False,
            rollback=None,
            version=fallback,
            assignment_reason=reason,
            window_versions=[],
        )

    def _fallback_resident(self, phase: Phase) -> str | None:
        residents = sorted(self.residency.resident, key=_case_key)
        if not residents:
            return None
        weights = _target_weights(phase)
        return max(
            residents,
            key=lambda version: (
                weights.get(version, 0.0),
                -residents.index(version),
                tuple(-ord(char) for char in _case_key(version)),
            ),
        )

    def _record_successful_request(
        self,
        request: Request,
        *,
        phase: Phase,
        phase_index: int,
        in_window: bool,
        rollback: RollbackState | None,
        version: str,
        assignment_reason: str,
        window_versions: list[str],
    ) -> None:
        accumulator = self.phase_accumulators[phase_index]
        class_target, _ = self._effective_class_target(phase, request.class_id)
        rollback_override = rollback is not None
        accumulator.record_success(
            version,
            in_window=in_window,
            rollback_override=rollback_override,
            pin_versions=self.window_pin_versions,
            class_target=class_target,
            assignment_reason=assignment_reason,
        )
        if in_window:
            self.window_request_count += 1
            if not rollback_override and version not in self.window_pin_versions:
                self.window_deflection_count += 1
        else:
            self.post_window_request_count += 1
        score_version = version
        record_version = version
        model_version_used = version
        version_consistent = (
            score_version == record_version == model_version_used
        )
        if not version_consistent:
            self.version_mismatch_count += 1
            self.result_version_conflict_count += 1
        self.success_count += 1
        self.ever_assigned.add(version)
        self._processed += 1
        if rollback is not None:
            rollback.post_request_count += 1
            rollback.post_success_count += 1
            if version != rollback.spec.target_version:
                rollback.post_assignment_mismatch_count += 1
            if rollback.source_versions and version in rollback.source_versions:
                rollback.residual_to_source_count += 1
        row = {
            "source_index": request.source_index,
            "request_id": request.request_id,
            "arrival_tick": request.tick,
            "class_id": request.class_id,
            "video_duration": request.duration,
            "priority": request.priority,
            "phase_id": phase.phase_id,
            "in_switch_window": in_window,
            "rollback_id": rollback.spec.rollback_id if rollback else None,
            "window_version_set": window_versions,
            "assignment_reason": assignment_reason,
            "record_version": record_version,
            "score_version": score_version,
            "model_version_used": model_version_used,
            "version_consistent": version_consistent,
            "outcome": "success",
            "score": _stable_score(request, version),
            "completed_tick": request.tick,
        }
        self._emit_request(row)

    def _record_failed_request(
        self,
        request: Request,
        *,
        phase_id: str | None,
        in_window: bool,
        rollback: RollbackState | None,
        reason: str,
        detail: str,
        window_versions: list[str],
    ) -> None:
        if not reason:
            reason = "unspecified_failure"
        self.failure_count += 1
        self.failure_reasons[reason] += 1
        self._processed += 1
        if in_window:
            self.window_request_count += 1
        elif phase_id is not None:
            self.post_window_request_count += 1
        if rollback is not None:
            rollback.post_request_count += 1
            rollback.post_failure_count += 1
            rollback.failures[reason] += 1
        row = {
            "source_index": request.source_index,
            "request_id": request.request_id,
            "arrival_tick": request.tick if math.isfinite(request.tick) else None,
            "class_id": request.class_id,
            "video_duration": request.duration,
            "priority": request.priority,
            "phase_id": phase_id,
            "in_switch_window": in_window,
            "rollback_id": rollback.spec.rollback_id if rollback else None,
            "window_version_set": window_versions,
            "assignment_reason": "failed_before_assignment",
            "record_version": None,
            "score_version": None,
            "model_version_used": None,
            "version_consistent": True,
            "outcome": "failed",
            "failure_reason": reason,
            "failure_detail": detail,
            "completed_tick": request.tick if math.isfinite(request.tick) else None,
        }
        self._emit_request(row)
        self._all_failure_rows.append(row)

    def _emit_request(self, row: dict[str, Any]) -> None:
        if self._sink is None:
            raise RuntimeError("engine request stream is not attached to a sink")
        self._sink.add_request(row)

    def _record_ledger(self, tick: float, in_window: bool) -> None:
        assert self.current_phase is not None
        snapshot = self.residency.snapshot(self.current_phase, in_window)
        row = {
            "tick": tick,
            **snapshot,
        }
        if self._sink is None:
            raise RuntimeError("engine ledger is not attached to a sink")
        self._sink.add_ledger(row)
        if snapshot["over_limit"]:
            self.memory_over_limit_ticks += 1
        if snapshot["pressure"]:
            self.memory_pressure_ticks += 1
            if tick not in self.memory_decision_ticks:
                self.memory_decision_ticks.add(tick)
                self.memory_decision_by_phase[self.current_phase.phase_id] += 1
                reason = (
                    snapshot["decision_reason"]
                    if snapshot["decision_reason"]
                    else "target_subset_selected_under_memory_cap"
                )
                stage_required = set(self.current_phase.required_versions())
                if snapshot["rollback_target"] is not None:
                    decision_kept = set(snapshot["resident_versions"])
                    decision_dropped = set(snapshot["dropped_versions"])
                else:
                    decision_kept = set(snapshot["chosen_targets"]) & stage_required
                    decision_dropped = stage_required - decision_kept
                self.memory_decision_reason_counts[reason] += 1
                self._sink.add_memory_decision(
                    {
                        "tick": tick,
                        "phase_id": self.current_phase.phase_id,
                        "context": "switch_window" if in_window else (
                            "rollback_active" if snapshot["rollback_target"] else "post_window"
                        ),
                        "memory_limit_mib": self.config.memory_limit_mib,
                        "required_versions": snapshot["required_versions"],
                        "required_memory_mib": snapshot["required_memory_mib"],
                        "resident_before": snapshot["resident_versions"],
                        "resident_after": snapshot["resident_versions"],
                        "kept_versions": sorted(decision_kept, key=_case_key),
                        "dropped_versions": sorted(decision_dropped, key=_case_key),
                        "decision_reason": reason,
                        "basis": snapshot["decision_basis"],
                    }
                )
        self.phase_accumulators[self.current_phase_index].update_memory(snapshot)
        if self._previous_segment is not None:
            self._previous_segment["valid_to"] = tick
            self._sink.add_segment(self._previous_segment)
        self._previous_segment = {
            "segment_index": self._segment_index,
            "valid_from": tick,
            "valid_to": tick + 1.0,
            "phase_id": self.current_phase.phase_id,
            "resident_versions": snapshot["resident_versions"],
            "resident_count": snapshot["resident_count"],
            "memory_mib": snapshot["memory_mib"],
            "memory_limit_mib": snapshot["memory_limit_mib"],
            "over_limit": snapshot["over_limit"],
        }
        self._segment_index += 1

    def _finalize_phases(self, sink: Any) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        previous_flagged = False
        for accumulator in self.phase_accumulators:
            row = accumulator.finalize(previous_flagged)
            previous_flagged = row["flagged"]
            rows.append(row)
            sink.add_phase(row)
        return rows

    def _finalize_rollbacks(self, sink: Any) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for state in self.rollback_states:
            row = state.finalize()
            rows.append(row)
            sink.add_rollback(row)
        return rows

    def _rate_overlap(
        self,
        phase_rows: list[dict[str, Any]],
        rollback_rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ticks = sorted(self.request_tick_counts)
        total = sum(self.request_tick_counts.values())
        if self.config.average_rate is not None:
            average_rate = self.config.average_rate
        elif len(ticks) >= 2:
            average_rate = total / max(1.0, ticks[-1] - ticks[0] + 1.0)
        elif ticks:
            average_rate = float(total)
        else:
            average_rate = 0.0
        peak_rate = max(self.request_tick_counts.values(), default=0)
        peak_multiplier = (peak_rate / average_rate) if average_rate > EPSILON else 0.0
        hot_threshold = average_rate * max(1.0, self.options.high_rate_multiplier)
        hot_ticks = {
            tick for tick, count in self.request_tick_counts.items() if count >= hot_threshold
        }
        switch_windows = [
            (row["window_start"], row["window_end"])
            for row in phase_rows
            if row["window_end"] > row["window_start"] + EPSILON
        ]
        overlap_window = any(
            start <= tick < end for tick in hot_ticks for start, end in switch_windows
        )
        effective_rollbacks = [
            row["effective_tick"]
            for row in rollback_rows
            if row["effective_tick"] is not None
        ]
        overlap_rollback = any(
            any(abs(tick - rollback_tick) <= 1.0 + EPSILON for rollback_tick in effective_rollbacks)
            for tick in hot_ticks
        )
        decision_counts = dict(sorted(self.memory_decision_reason_counts.items()))
        failure_counts = dict(sorted(self.failure_reasons.items()))
        decision_concentrated = bool(
            decision_counts
            and max(decision_counts.values()) / sum(decision_counts.values()) >= 0.8
        )
        failure_concentrated = bool(
            failure_counts
            and max(failure_counts.values()) / sum(failure_counts.values()) >= 0.8
        )
        common_decision = (
            max(decision_counts, key=decision_counts.get) if decision_concentrated else None
        )
        common_failure = (
            max(failure_counts, key=failure_counts.get) if failure_concentrated else None
        )
        same_reason = bool(
            common_decision is not None
            and common_failure is not None
            and common_decision == common_failure
        )
        if same_reason:
            judgement = "集中在同一原因：" + str(common_decision)
        elif not decision_counts and not failure_counts:
            judgement = "无内存取舍时刻且无失败，无法形成同一原因集中判断"
        else:
            judgement = (
                "未集中在同一原因；内存取舍原因="
                f"{common_decision or '无单一主导'}，失败原因={common_failure or '无单一主导'}"
            )
        return {
            "average_rate": average_rate,
            "peak_rate": peak_rate,
            "peak_multiplier": peak_multiplier,
            "overlap_with_switch_window": overlap_window,
            "overlap_with_rollback": overlap_rollback,
            "memory_decision_ticks": len(self.memory_decision_ticks),
            "memory_decision_reason_counts": decision_counts,
            "failure_reason_counts": failure_counts,
            "memory_decisions_concentrated": decision_concentrated,
            "failures_concentrated": failure_concentrated,
            "same_reason_concentrated": same_reason,
            "common_reason": common_decision if same_reason else None,
            "judgement": judgement,
            "details": {
                "hot_tick_count": len(hot_ticks),
                "hot_threshold_requests_per_tick": hot_threshold,
                "switch_window_count": len(switch_windows),
                "effective_rollback_ticks": effective_rollbacks,
                "peak_tick": max(self.request_tick_counts, key=self.request_tick_counts.get)
                if self.request_tick_counts
                else None,
            },
        }

    def _summary(
        self,
        *,
        duration_seconds: float,
        peak_rss_mib: float,
        phase_rows: list[dict[str, Any]],
        rollback_rows: list[dict[str, Any]],
        rate_overlap: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        failures_without_reason = self.failure_count - sum(
            1 for row in self._all_failure_rows if row.get("failure_reason")
        )
        residual = sum(row["residual_to_source_count"] for row in rollback_rows)
        rollback_mismatch = sum(row["post_assignment_mismatch_count"] for row in rollback_rows)
        conflict = sum(row["result_version_conflict_count"] for row in rollback_rows)
        flagged_phases = [row["phase_id"] for row in phase_rows if row["flagged"]]
        false_advance = sum(
            1
            for index, row in enumerate(phase_rows)
            if index > 0
            and phase_rows[index - 1]["flagged"]
            and row["entry_claimed"]
        )
        unflagged_deviation = sum(
            1
            for row in phase_rows
            if not row["flagged"] and row["max_deviation_pp"] > 2.0 + EPSILON
        )
        flagged_stability_claims = sum(
            1
            for row in phase_rows
            if row["flagged"]
            and (row["stable_after_stage"] or row["progression_claimed"])
        )
        memory_decision_missing = self.memory_pressure_ticks - len(self.memory_decision_ticks)
        if duration_seconds < 600.0:
            resource_bucket = "under_10_minutes"
            peak_limit = 768.0
            runtime_limit = 600.0
        elif duration_seconds <= 1080.0:
            resource_bucket = "10_to_18_minutes"
            peak_limit = 640.0
            runtime_limit = 1080.0
        else:
            resource_bucket = "over_18_minutes"
            peak_limit = 640.0
            runtime_limit = 1080.0
        memory_abandonment = []
        for row in phase_rows:
            if row["required_memory_mib"] > self.config.memory_limit_mib + EPSILON or row["dropped_target_versions"]:
                memory_abandonment.append(
                    {
                        "phase_id": row["phase_id"],
                        "required_versions": row["required_versions"],
                        "required_memory_mib": row["required_memory_mib"],
                        "memory_limit_mib": self.config.memory_limit_mib,
                        "kept_versions": row["kept_versions"],
                        "dropped_target_versions": row["dropped_target_versions"],
                        "decision_ticks": self.memory_decision_by_phase.get(row["phase_id"], 0),
                        "basis": "maximize target weight, then preserve residency, then version id",
                    }
                )
        summary = {
            "run_id": None,
            "request_count": len(self.inputs.requests),
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "pre_assignment_failure_count": len(self._invalid_requests),
            "failure_reason_counts": dict(sorted(self.failure_reasons.items())),
            "version_mismatch_count": self.version_mismatch_count,
            "result_version_conflict_count": self.result_version_conflict_count
            + conflict,
            "window_request_count": self.window_request_count,
            "post_window_request_count": self.post_window_request_count,
            "window_deflection_count": self.window_deflection_count,
            "memory_over_limit_ticks": self.memory_over_limit_ticks,
            "memory_pressure_ticks": self.memory_pressure_ticks,
            "memory_decision_count": len(self.memory_decision_ticks),
            "memory_decision_missing_ticks": memory_decision_missing,
            "memory_abandonment": memory_abandonment,
            "rollback_residual_count": residual,
            "rollback_assignment_mismatch_count": rollback_mismatch,
            "failures_without_reason_count": failures_without_reason,
            "phase_count": len(phase_rows),
            "flagged_phase_count": len(flagged_phases),
            "flagged_phases": flagged_phases,
            "false_advance_count": false_advance,
            "unflagged_deviation_over_2pp": unflagged_deviation,
            "flagged_phase_stability_claims": flagged_stability_claims,
            "phases": phase_rows,
            "rollbacks": rollback_rows,
            "rate_overlap": rate_overlap,
            "duration_seconds": duration_seconds,
            "peak_rss_mib": peak_rss_mib,
            "resource_bucket": resource_bucket,
            "resource_limit": {
                "runtime_seconds": runtime_limit,
                "peak_rss_mib": peak_limit,
            },
            "resource_bound_ok": duration_seconds <= runtime_limit + EPSILON
            and peak_rss_mib <= peak_limit + EPSILON,
        }
        invariants = {
            "version_mismatch_zero": self.version_mismatch_count == 0,
            "result_version_conflict_zero": summary["result_version_conflict_count"] == 0,
            "window_deflection_zero": self.window_deflection_count == 0,
            "memory_over_limit_zero": self.memory_over_limit_ticks == 0,
            "memory_decision_complete": memory_decision_missing == 0,
            "rollback_residual_zero": residual == 0,
            "rollback_assignment_mismatch_zero": rollback_mismatch == 0,
            "failure_reason_complete": failures_without_reason == 0,
            "no_false_advance": false_advance == 0,
            "unflagged_deviation_zero": unflagged_deviation == 0,
            "flagged_phase_no_stability_claim": flagged_stability_claims == 0,
            "resource_bound_ok": summary["resource_bound_ok"],
        }
        invariants["all_hard_invariants_ok"] = all(invariants.values())
        return summary, invariants

