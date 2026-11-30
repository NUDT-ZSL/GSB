from __future__ import annotations

import copy
import fnmatch
import math
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from .validation import (
    InputBundle,
    IssueCollector,
    canonical_json,
    prepare_inputs,
    parse_datetime,
)


REPORT_VERSION = "1.0"


def analyze(
    diff: Any,
    graph: Any,
    pipeline: Any,
    history: Any = None,
    *,
    now: Any = None,
    previous_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    report, _ = analyze_with_state(
        diff,
        graph,
        pipeline,
        history,
        now=now,
        previous_state=previous_state,
    )
    return report


def analyze_with_state(
    diff: Any,
    graph: Any,
    pipeline: Any,
    history: Any = None,
    *,
    now: Any = None,
    previous_state: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    bundle = prepare_inputs(diff, graph, pipeline, history, now=now)
    engine = SelectionEngine(bundle)
    if previous_state is not None:
        report = engine.run_incremental(previous_state)
    else:
        report = engine.run_full()
    return report, engine.state


class SelectionEngine:
    def __init__(self, bundle: InputBundle) -> None:
        self.bundle = bundle
        self.issues: IssueCollector = bundle.issues
        self.modules = self._index_definitions(bundle.graph.get("modules"), "id")
        self.tests = self._index_definitions(bundle.graph.get("tests"), "id")
        self.module_dependencies = self._build_module_dependencies()
        self.reverse_dependencies = self._build_reverse_dependencies()
        self.changes, self.changed_modules, self.unmapped_changes, self.changed_paths = self._map_changes()
        self.module_closures: dict[str, list[str]] = {}
        self.test_closures: dict[str, list[str]] = {}
        self.test_evidence: dict[str, list[dict[str, Any]]] = {}
        self.test_affected: dict[str, bool] = {}
        self.affected_modules: list[str] = []
        self.state: dict[str, Any] = {}
        self._incremental_meta: dict[str, Any] = {
            "mode": "full",
            "recomputed_module_closure_ids": sorted(self.modules),
            "reused_module_closure_ids": [],
            "recomputed_test_ids": sorted(self.tests),
            "reused_test_ids": [],
            "fallback_reason": None,
        }

    @staticmethod
    def _index_definitions(values: Any, id_field: str) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if not isinstance(values, list):
            return result
        for value in values:
            if not isinstance(value, dict) or not isinstance(value.get(id_field), str):
                continue
            definition_id = value[id_field]
            if definition_id not in result:
                result[definition_id] = value
        return result

    def _build_module_dependencies(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for module_id, module in self.modules.items():
            raw = module.get("dependencies", [])
            dependencies = []
            if isinstance(raw, list):
                for dependency in raw:
                    if isinstance(dependency, str) and dependency in self.modules:
                        dependencies.append(dependency)
            result[module_id] = sorted(set(dependencies))
        return result

    def _build_reverse_dependencies(self) -> dict[str, list[str]]:
        reverse = {module_id: [] for module_id in self.modules}
        for module_id, dependencies in self.module_dependencies.items():
            for dependency in dependencies:
                reverse.setdefault(dependency, []).append(module_id)
        return {module_id: sorted(set(dependents)) for module_id, dependents in reverse.items()}

    @staticmethod
    def _path_matches(pattern: str, path: str) -> bool:
        normalized = pattern.replace("\\", "/").rstrip("/")
        if not normalized:
            return False
        if any(character in normalized for character in "*?["):
            return fnmatch.fnmatchcase(path, normalized) or fnmatch.fnmatchcase(path, normalized + "/**")
        return path == normalized or path.startswith(normalized + "/")

    @staticmethod
    def _pattern_specificity(pattern: str) -> tuple[int, int, int]:
        literal_length = len(pattern.replace("*", "").replace("?", "").replace("[", "").replace("]", ""))
        wildcard_count = pattern.count("*") + pattern.count("?")
        return literal_length, -wildcard_count, len(pattern)

    def _modules_for_path(self, path: str) -> list[str]:
        matches = []
        for module_id, module in self.modules.items():
            paths = module.get("paths", [])
            if not isinstance(paths, list):
                continue
            best = None
            for pattern in paths:
                if isinstance(pattern, str) and self._path_matches(pattern, path):
                    score = self._pattern_specificity(pattern)
                    if best is None or score > best:
                        best = score
            if best is not None:
                matches.append((best, module_id))
        matches.sort(key=lambda item: item[1])
        matches.sort(key=lambda item: item[0], reverse=True)
        return [module_id for _, module_id in matches]

    def _map_changes(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, list[str]]]:
        mapped_changes: list[dict[str, Any]] = []
        changed_module_ids: set[str] = set()
        unmapped: list[dict[str, Any]] = []
        changed_paths: dict[str, set[str]] = {}

        raw_changes = self.bundle.diff.get("changes", [])
        if not isinstance(raw_changes, list):
            raw_changes = []

        for index, raw in enumerate(raw_changes):
            if not isinstance(raw, dict):
                continue
            status = raw.get("status")
            change_id = raw.get("change_id", f"change-{index + 1:04d}")
            path_entries: list[tuple[str, str]] = []
            if status == "renamed":
                if isinstance(raw.get("old_path"), str):
                    path_entries.append(("old", raw["old_path"]))
                if isinstance(raw.get("new_path"), str):
                    path_entries.append(("new", raw["new_path"]))
            elif isinstance(raw.get("path"), str):
                path_entries.append(("path", raw["path"]))

            mapped_paths = []
            change_modules: set[str] = set()
            for role, path in path_entries:
                matches = self._modules_for_path(path)
                selected = matches[0] if matches else None
                if selected is None:
                    unmapped_item = {
                        "change_id": change_id,
                        "status": status,
                        "role": role,
                        "path": path,
                        "reason": "no module path declaration matches this repository path",
                    }
                    unmapped.append(unmapped_item)
                else:
                    change_modules.add(selected)
                    changed_module_ids.add(selected)
                    changed_paths.setdefault(selected, set()).add(path)
                    if len(matches) > 1:
                        self.issues.add(
                            "ambiguous_module_mapping",
                            f"path {path!r} matches multiple modules; the most specific declaration was selected",
                            "graph",
                            "$.modules",
                            item=path,
                            severity="warning",
                            details={
                                "selected_module_id": selected,
                                "matched_module_ids": matches,
                            },
                        )
                mapped_paths.append(
                    {
                        "role": role,
                        "path": path,
                        "selected_module_id": selected,
                        "matched_module_ids": matches,
                    }
                )

            mapped_changes.append(
                {
                    "change_id": change_id,
                    "status": status,
                    **(
                        {"path": raw["path"]}
                        if status != "renamed" and isinstance(raw.get("path"), str)
                        else {}
                    ),
                    **(
                        {"old_path": raw["old_path"]}
                        if status == "renamed" and isinstance(raw.get("old_path"), str)
                        else {}
                    ),
                    **(
                        {"new_path": raw["new_path"]}
                        if status == "renamed" and isinstance(raw.get("new_path"), str)
                        else {}
                    ),
                    "module_ids": sorted(change_modules),
                    "paths": mapped_paths,
                }
            )

        changed_modules = []
        for module_id in sorted(changed_module_ids):
            module = self.modules[module_id]
            changed_modules.append(
                {
                    "module_id": module_id,
                    "declared_paths": copy.deepcopy(module.get("paths", [])),
                    "dependencies": list(self.module_dependencies.get(module_id, [])),
                    "changed_paths": sorted(changed_paths.get(module_id, set())),
                }
            )
        unmapped.sort(key=lambda item: (item["change_id"], item["role"], item["path"]))
        return mapped_changes, changed_modules, unmapped, {
            module_id: sorted(paths) for module_id, paths in changed_paths.items()
        }

    def _forward_closure(self, module_id: str) -> list[str]:
        if module_id not in self.modules:
            return []
        visited = {module_id}
        queue = deque([module_id])
        while queue:
            current = queue.popleft()
            for dependency in self.module_dependencies.get(current, []):
                if dependency not in visited:
                    visited.add(dependency)
                    queue.append(dependency)
        return sorted(visited)

    def _reverse_closure(self, seeds: Iterable[str]) -> list[str]:
        visited = {seed for seed in seeds if seed in self.modules}
        queue = deque(sorted(visited))
        while queue:
            current = queue.popleft()
            for dependent in self.reverse_dependencies.get(current, []):
                if dependent not in visited:
                    visited.add(dependent)
                    queue.append(dependent)
        return sorted(visited)

    @staticmethod
    def _reverse_closure_from_graph(
        seeds: Iterable[str],
        modules: Mapping[str, Any],
        reverse: Mapping[str, list[str]],
    ) -> set[str]:
        visited = {seed for seed in seeds if seed in modules}
        queue = deque(sorted(visited))
        while queue:
            current = queue.popleft()
            for dependent in reverse.get(current, []):
                if dependent in visited:
                    continue
                visited.add(dependent)
                queue.append(dependent)
        return visited

    def _shortest_dependency_path(self, start: str, target: str) -> list[str] | None:
        if start == target:
            return [start]
        queue = deque([[start]])
        visited = {start}
        while queue:
            path = queue.popleft()
            for dependency in self.module_dependencies.get(path[-1], []):
                if dependency in visited:
                    continue
                next_path = path + [dependency]
                if dependency == target:
                    return next_path
                visited.add(dependency)
                queue.append(next_path)
        return None

    def _evidence_for_test(self, test: Mapping[str, Any], closure: Iterable[str], affected: set[str]) -> list[dict[str, Any]]:
        direct_modules = test.get("modules", [])
        if not isinstance(direct_modules, list):
            return []
        starts = sorted({module for module in direct_modules if isinstance(module, str) and module in self.modules})
        evidence = []
        for target in sorted(set(closure) & affected):
            best_path = None
            for start in starts:
                path = self._shortest_dependency_path(start, target)
                if path is None:
                    continue
                candidate = (len(path), path)
                if best_path is None or candidate < best_path:
                    best_path = candidate
            if best_path is not None:
                evidence.append(
                    {
                        "module_id": target,
                        "dependency_path": best_path[1],
                    }
                )
        return evidence

    def _select_full(self) -> None:
        self.module_closures = {module_id: self._forward_closure(module_id) for module_id in self.modules}
        self.affected_modules = self._reverse_closure(
            module["module_id"] for module in self.changed_modules
        )
        affected_set = set(self.affected_modules)
        self.test_closures = {}
        self.test_evidence = {}
        self.test_affected = {}
        for test_id, test in self.tests.items():
            closure = self._forward_test_closure(test)
            evidence = self._evidence_for_test(test, closure, affected_set)
            self.test_closures[test_id] = closure
            self.test_evidence[test_id] = evidence
            self.test_affected[test_id] = bool(evidence)

    def _forward_test_closure(self, test: Mapping[str, Any]) -> list[str]:
        direct_modules = test.get("modules", [])
        if not isinstance(direct_modules, list):
            return []
        starts = {
            module
            for module in direct_modules
            if isinstance(module, str) and module in self.modules
        }
        visited = set(starts)
        queue = deque(sorted(starts))
        while queue:
            current = queue.popleft()
            for dependency in self.module_dependencies.get(current, []):
                if dependency not in visited:
                    visited.add(dependency)
                    queue.append(dependency)
        return sorted(visited)

    def _module_changes_between(
        self,
        previous_graph: Mapping[str, Any],
    ) -> tuple[set[str], set[str], set[str], set[str]]:
        old_modules = self._index_definitions(previous_graph.get("modules"), "id")
        new_modules = self.modules
        old_ids = set(old_modules)
        new_ids = set(new_modules)
        changed = old_ids ^ new_ids
        for module_id in old_ids & new_ids:
            if canonical_json(old_modules[module_id]) != canonical_json(new_modules[module_id]):
                changed.add(module_id)
        return old_ids, new_ids, old_modules, changed

    @staticmethod
    def _module_dependencies_from_graph(modules: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
        dependencies = {}
        for module_id, module in modules.items():
            raw = module.get("dependencies", [])
            dependencies[module_id] = sorted(
                {
                    dependency
                    for dependency in raw
                    if isinstance(dependency, str) and dependency in modules
                }
            ) if isinstance(raw, list) else []
        return dependencies

    @staticmethod
    def _reverse_from_dependencies(dependencies: Mapping[str, list[str]]) -> dict[str, list[str]]:
        reverse = {module_id: [] for module_id in dependencies}
        for module_id, module_dependencies in dependencies.items():
            for dependency in module_dependencies:
                reverse.setdefault(dependency, []).append(module_id)
        return {module_id: sorted(set(values)) for module_id, values in reverse.items()}

    def _select_incremental(self, previous_state: Mapping[str, Any]) -> None:
        old_modules, new_modules, old_definitions, graph_changed = self._module_changes_between(
            previous_state.get("graph", {})
        )
        old_dependencies = self._module_dependencies_from_graph(old_definitions)
        old_reverse = self._reverse_from_dependencies(old_dependencies)
        old_seeds = {
            module_id
            for module_id in previous_state.get("changed_module_ids", [])
            if isinstance(module_id, str)
        }
        new_seeds = {module["module_id"] for module in self.changed_modules}

        seed_difference = old_seeds ^ new_seeds
        recompute_modules = set(graph_changed)
        recompute_modules |= self._reverse_closure_from_graph(graph_changed, old_definitions, old_reverse)
        recompute_modules |= self._reverse_closure_from_graph(graph_changed, new_modules, self.reverse_dependencies)
        recompute_modules |= seed_difference
        recompute_modules &= set(new_modules)

        old_closures = previous_state.get("module_closures", {})
        if not isinstance(old_closures, dict):
            old_closures = {}
        self.module_closures = {}
        for module_id in sorted(new_modules):
            cached = old_closures.get(module_id)
            if module_id not in recompute_modules and isinstance(cached, list):
                self.module_closures[module_id] = sorted(
                    value for value in cached if value in new_modules
                )
            else:
                self.module_closures[module_id] = self._forward_closure(module_id)

        closure_changed = set(graph_changed)
        for module_id in old_modules | new_modules:
            if old_closures.get(module_id) != self.module_closures.get(module_id):
                closure_changed.add(module_id)
        closure_changed &= new_modules | old_modules

        self.affected_modules = self._reverse_closure(new_seeds)
        affected_set = set(self.affected_modules)

        old_tests = self._index_definitions(previous_state.get("graph", {}).get("tests"), "id")
        old_test_closures = previous_state.get("test_closures", {})
        old_test_evidence = previous_state.get("test_evidence", {})
        old_test_affected = previous_state.get("test_affected", {})
        if not isinstance(old_test_closures, dict):
            old_test_closures = {}
        if not isinstance(old_test_evidence, dict):
            old_test_evidence = {}
        if not isinstance(old_test_affected, dict):
            old_test_affected = {}

        invalid_tests = set(self.tests) ^ set(old_tests)
        for test_id in set(self.tests) & set(old_tests):
            if canonical_json(self.tests[test_id]) != canonical_json(old_tests[test_id]):
                invalid_tests.add(test_id)
                continue
            direct_modules = {
                module
                for module in self.tests[test_id].get("modules", [])
                if isinstance(module, str)
            }
            if direct_modules & closure_changed:
                invalid_tests.add(test_id)

        self.test_closures = {}
        for test_id, test in self.tests.items():
            cached = old_test_closures.get(test_id)
            if test_id not in invalid_tests and isinstance(cached, list):
                self.test_closures[test_id] = sorted(
                    value for value in cached if value in new_modules
                )
            else:
                self.test_closures[test_id] = self._forward_test_closure(test)
                invalid_tests.add(test_id)

        recomputed_tests: set[str] = set()
        self.test_evidence = {}
        self.test_affected = {}
        for test_id, test in self.tests.items():
            closure = self.test_closures[test_id]
            new_flag = bool(set(closure) & affected_set)
            cached_flag = bool(old_test_affected.get(test_id, False))
            cached_evidence = old_test_evidence.get(test_id)
            can_reuse = (
                test_id not in invalid_tests
                and not (set(closure) & seed_difference)
                and new_flag == cached_flag
                and isinstance(cached_evidence, list)
            )
            if can_reuse:
                self.test_evidence[test_id] = copy.deepcopy(cached_evidence)
                self.test_affected[test_id] = cached_flag
            else:
                evidence = self._evidence_for_test(test, closure, affected_set)
                self.test_evidence[test_id] = evidence
                self.test_affected[test_id] = bool(evidence)
                recomputed_tests.add(test_id)

        removed_tests = set(old_tests) - set(self.tests)
        self._incremental_meta = {
            "mode": "incremental",
            "graph_changed_module_ids": sorted(graph_changed),
            "seed_changed_module_ids": sorted(seed_difference),
            "recomputed_module_closure_ids": sorted(recompute_modules),
            "reused_module_closure_ids": sorted(set(self.modules) - recompute_modules),
            "recomputed_test_ids": sorted(recomputed_tests),
            "reused_test_ids": sorted(set(self.tests) - recomputed_tests),
            "removed_test_ids": sorted(removed_tests),
            "fallback_reason": None,
        }

    def _select_regression(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        regression = self.bundle.pipeline.get("regression", {})
        if not isinstance(regression, dict):
            regression = {}
        enabled = regression.get("enabled", False) is True
        try:
            lookback_days = float(regression.get("lookback_days", 7))
        except (TypeError, ValueError):
            lookback_days = 7.0
        if not math.isfinite(lookback_days) or lookback_days <= 0:
            lookback_days = 7.0
        try:
            minimum_failures = int(regression.get("minimum_failures", 1))
        except (TypeError, ValueError):
            minimum_failures = 1
        statuses = regression.get("statuses", ["failed"])
        if not isinstance(statuses, list):
            statuses = ["failed"]
        statuses = {str(status).lower() for status in statuses}
        max_tests = regression.get("max_tests")
        if not isinstance(max_tests, int) or isinstance(max_tests, bool) or max_tests < 1:
            max_tests = None

        try:
            cutoff = self.bundle.now - timedelta(days=lookback_days)
        except OverflowError:
            cutoff = datetime.min.replace(tzinfo=timezone.utc)
        failures_by_test: dict[str, list[Any]] = {}
        raw_failures = self.bundle.history.get("failures", [])
        if not isinstance(raw_failures, list):
            raw_failures = []
        for failure in raw_failures:
            if not isinstance(failure, dict):
                continue
            test_id = failure.get("test_id")
            occurred_at = failure.get("occurred_at")
            status = str(failure.get("status", "failed")).lower()
            if not isinstance(test_id, str) or not isinstance(occurred_at, str):
                continue
            try:
                timestamp = parse_datetime(occurred_at)
            except ValueError:
                continue
            if status not in statuses or timestamp < cutoff or timestamp > self.bundle.now:
                continue
            failures_by_test.setdefault(test_id, []).append(timestamp)

        candidates = []
        eligible = []
        for test_id, timestamps in failures_by_test.items():
            test = self.tests.get(test_id)
            if test is None:
                continue
            latest = max(timestamps)
            if self.test_affected.get(test_id, False):
                candidates.append(
                    {
                        "test_id": test_id,
                        "eligible": False,
                        "failure_count": len(timestamps),
                        "latest_failure_at": latest.isoformat(),
                        "reason": "already selected by affected dependency closure",
                    }
                )
                continue
            is_eligible = enabled and len(timestamps) >= minimum_failures
            candidate = {
                "test_id": test_id,
                "eligible": is_eligible,
                "failure_count": len(timestamps),
                "latest_failure_at": latest.isoformat(),
                "reason": (
                    "recent failures satisfy the configured regression admission rule"
                    if is_eligible
                    else (
                        "regression admission is disabled"
                        if not enabled
                        else "failure count is below minimum_failures"
                    )
                ),
            }
            candidates.append(candidate)
            if is_eligible:
                eligible.append((latest, test, candidate))

        eligible.sort(
            key=lambda item: (
                -item[0].timestamp(),
                -self._risk_value(item[1]),
                item[1]["id"],
            )
        )
        if max_tests is not None:
            eligible = eligible[:max_tests]
        selected = []
        for latest, test, candidate in eligible:
            selected.append(
                {
                    "test_id": test["id"],
                    "failure_count": candidate["failure_count"],
                    "latest_failure_at": latest.isoformat(),
                    "duration_seconds": self._duration_value(test),
                    "risk_weight": self._risk_value(test),
                    "source": "regression",
                    "reason": candidate["reason"],
                }
            )
        candidates.sort(key=lambda item: item["test_id"])
        selected.sort(key=lambda item: (-item["risk_weight"], item["test_id"]))
        return selected, candidates

    @staticmethod
    def _duration_value(test: Mapping[str, Any]) -> float:
        value = test.get("duration_seconds")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        if not math.isfinite(float(value)) or float(value) <= 0:
            return 0.0
        return float(value)

    @staticmethod
    def _risk_value(test: Mapping[str, Any]) -> float:
        value = test.get("risk_weight")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        if not math.isfinite(float(value)) or float(value) <= 0:
            return 0.0
        return float(value)

    @staticmethod
    def _decimal_duration(test: Mapping[str, Any]) -> Decimal | None:
        value = test.get("duration_seconds")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return None
        if not result.is_finite() or result <= 0:
            return None
        return result

    def _schedule(
        self,
        affected_ids: set[str],
        regression_ids: set[str],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        conflicts: list[dict[str, Any]] = []
        parallel_channels = self.bundle.pipeline.get("parallel_channels")
        if (
            isinstance(parallel_channels, bool)
            or not isinstance(parallel_channels, int)
            or parallel_channels < 1
            or parallel_channels > 10000
        ):
            parallel_channels = 1
            conflicts.append(
                {
                    "code": "INVALID_PARALLEL_CHANNELS",
                    "message": "parallel_channels must be an integer between 1 and 10000; no feasible schedule can be produced",
                    "path": "$.parallel_channels",
                }
            )

        limit_value = self.bundle.pipeline.get("batch_time_limit_seconds")
        limit = None
        if not isinstance(limit_value, bool) and isinstance(limit_value, (int, float)):
            try:
                candidate = Decimal(str(limit_value))
                if candidate.is_finite() and candidate > 0:
                    limit = candidate
            except InvalidOperation:
                limit = None
        if limit is None:
            conflicts.append(
                {
                    "code": "INVALID_BATCH_TIME_LIMIT",
                    "message": "batch_time_limit_seconds must be a positive number; no feasible schedule can be produced",
                    "path": "$.batch_time_limit_seconds",
                }
            )
            return (
                {
                    "feasible": False,
                    "parallel_channels": parallel_channels,
                    "batch_time_limit_seconds": (
                        float(limit_value)
                        if isinstance(limit_value, (int, float))
                        and not isinstance(limit_value, bool)
                        and math.isfinite(float(limit_value))
                        else None
                    ),
                    "batches": [],
                    "conflicts": conflicts,
                    "unscheduled_test_ids": sorted(affected_ids | regression_ids),
                    "estimated_makespan_seconds": None,
                },
                conflicts,
            )

        selected_ids = affected_ids | regression_ids
        candidates = []
        unscheduled = []
        for test_id in sorted(selected_ids):
            test = self.tests.get(test_id)
            if test is None:
                unscheduled.append(test_id)
                conflicts.append(
                    {
                        "code": "UNKNOWN_SELECTED_TEST",
                        "message": f"selected test {test_id!r} is absent from the dependency graph",
                        "test_id": test_id,
                    }
                )
                continue
            duration = self._decimal_duration(test)
            if duration is None:
                unscheduled.append(test_id)
                conflicts.append(
                    {
                        "code": "INVALID_TEST_DURATION",
                        "message": f"test {test_id!r} has no positive finite duration_seconds",
                        "test_id": test_id,
                    }
                )
                continue
            if duration > limit:
                unscheduled.append(test_id)
                conflicts.append(
                    {
                        "code": "TEST_EXCEEDS_BATCH_LIMIT",
                        "message": (
                            f"test {test_id!r} needs {float(duration)} seconds, "
                            f"which exceeds the {float(limit)} second batch limit"
                        ),
                        "test_id": test_id,
                        "test_duration_seconds": float(duration),
                        "batch_time_limit_seconds": float(limit),
                    }
                )
                continue
            candidates.append(
                {
                    "test_id": test_id,
                    "duration": duration,
                    "duration_seconds": float(duration),
                    "risk_weight": self._risk_value(test),
                    "source": "affected" if test_id in affected_ids else "regression",
                }
            )

        candidates.sort(key=lambda item: (-item["risk_weight"], -item["duration"], item["test_id"]))
        bins: list[dict[str, Any]] = []
        for candidate in candidates:
            placed = False
            for batch in bins:
                if batch["total"] + candidate["duration"] <= limit:
                    batch["tests"].append(candidate)
                    batch["total"] += candidate["duration"]
                    placed = True
                    break
            if not placed:
                bins.append(
                    {
                        "tests": [candidate],
                        "total": candidate["duration"],
                    }
                )

        for batch in bins:
            batch["max_risk"] = max(test["risk_weight"] for test in batch["tests"])
            batch["tests"].sort(
                key=lambda item: (-item["risk_weight"], -item["duration"], item["test_id"])
            )
        bins.sort(
            key=lambda batch: (
                -batch["max_risk"],
                -batch["total"],
                batch["tests"][0]["test_id"],
            )
        )

        loads = [Decimal("0") for _ in range(parallel_channels)]
        batches = []
        for index, batch in enumerate(bins, start=1):
            channel = min(range(parallel_channels), key=lambda value: (loads[value], value))
            start = loads[channel]
            end = start + batch["total"]
            loads[channel] = end
            batches.append(
                {
                    "batch_id": f"batch-{index:03d}",
                    "sequence": index,
                    "channel_index": channel,
                    "start_offset_seconds": round(float(start), 6),
                    "end_offset_seconds": round(float(end), 6),
                    "total_duration_seconds": round(float(batch["total"]), 6),
                    "max_risk_weight": batch["max_risk"],
                    "test_ids": [test["test_id"] for test in batch["tests"]],
                    "tests": [
                        {
                            "test_id": test["test_id"],
                            "duration_seconds": round(test["duration_seconds"], 6),
                            "risk_weight": test["risk_weight"],
                            "source": test["source"],
                        }
                        for test in batch["tests"]
                    ],
                }
            )

        makespan = max(loads) if loads else Decimal("0")
        feasible = not conflicts and not unscheduled
        return (
            {
                "feasible": feasible,
                "parallel_channels": parallel_channels,
                "batch_time_limit_seconds": round(float(limit), 6),
                "batches": batches,
                "batch_count": len(batches),
                "conflicts": conflicts,
                "unscheduled_test_ids": sorted(set(unscheduled)),
                "estimated_makespan_seconds": round(float(makespan), 6),
                "ordering": "descending risk weight, then descending duration, then test id",
            },
            conflicts,
        )

    def _coverage(
        self,
        selected_ids: set[str],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        policy = self.bundle.pipeline.get("coverage_policy", {})
        if not isinstance(policy, dict):
            policy = {}
        try:
            minimum_ratio = float(policy.get("minimum_module_coverage_ratio", 1.0))
        except (TypeError, ValueError):
            minimum_ratio = 1.0
        minimum_ratio = min(1.0, max(0.0, minimum_ratio))

        dependent_tests: dict[str, list[str]] = {module_id: [] for module_id in self.modules}
        for test_id, closure in self.test_closures.items():
            for module_id in closure:
                dependent_tests.setdefault(module_id, []).append(test_id)
        for module_id in dependent_tests:
            dependent_tests[module_id].sort()

        module_evidence = []
        gaps = []
        uncovered = []
        unselected_risk_points = []
        for module_id in self.affected_modules:
            all_dependent = dependent_tests.get(module_id, [])
            selected_covering = [test_id for test_id in all_dependent if test_id in selected_ids]
            ratio = (len(selected_covering) / len(all_dependent)) if all_dependent else 0.0
            evidence = []
            for test_id in selected_covering:
                dependency_path = None
                for item in self.test_evidence.get(test_id, []):
                    if item.get("module_id") == module_id:
                        dependency_path = item.get("dependency_path")
                        break
                evidence.append(
                    {
                        "test_id": test_id,
                        "module_id": module_id,
                        "dependency_path": dependency_path,
                    }
                )
            item = {
                "module_id": module_id,
                "changed_paths": self.changed_paths.get(module_id, []),
                "dependent_test_ids": all_dependent,
                "selected_test_ids": selected_covering,
                "dependent_test_count": len(all_dependent),
                "selected_test_count": len(selected_covering),
                "coverage_ratio": round(ratio, 6),
                "minimum_required_ratio": round(minimum_ratio, 6),
                "covered": ratio >= minimum_ratio,
                "evidence": evidence,
            }
            module_evidence.append(item)
            if ratio < minimum_ratio:
                gaps.append(
                    {
                        "module_id": module_id,
                        "coverage_ratio": round(ratio, 6),
                        "minimum_required_ratio": round(minimum_ratio, 6),
                        "reason": (
                            "no test depends on this changed module"
                            if not all_dependent
                            else "selected tests cover fewer dependencies than required"
                        ),
                    }
                )
            if not all_dependent:
                uncovered.append(
                    {
                        "module_id": module_id,
                        "changed_paths": self.changed_paths.get(module_id, []),
                        "risk": "changed module has no depending tests",
                    }
                )
            elif not selected_covering:
                unselected_risk_points.append(
                    {
                        "module_id": module_id,
                        "changed_paths": self.changed_paths.get(module_id, []),
                        "risk": "depending tests exist but none were selected",
                    }
                )

        overall = (
            sum(item["coverage_ratio"] for item in module_evidence) / len(module_evidence)
            if module_evidence
            else 1.0
        )
        coverage = {
            "minimum_module_coverage_ratio": round(minimum_ratio, 6),
            "overall_module_coverage_ratio": round(overall, 6),
            "modules": module_evidence,
            "coverage_gaps": gaps,
            "uncovered_risk_points": uncovered,
            "unselected_risk_points": unselected_risk_points,
            "unmapped_changes": copy.deepcopy(self.unmapped_changes),
        }
        return coverage, gaps

    def _build_report(self) -> dict[str, Any]:
        affected_ids = {
            test_id for test_id, is_affected in self.test_affected.items() if is_affected
        }
        regression_selected, regression_candidates = self._select_regression()
        regression_ids = {item["test_id"] for item in regression_selected}
        overlap = affected_ids & regression_ids
        if overlap:
            regression_ids -= overlap
            regression_selected = [
                item for item in regression_selected if item["test_id"] not in overlap
            ]
        selected_ids = affected_ids | regression_ids

        scheduling, scheduling_conflicts = self._schedule(affected_ids, regression_ids)
        coverage, coverage_gaps = self._coverage(selected_ids)
        validation = self.issues.as_dict()
        coverage_policy = self.bundle.pipeline.get("coverage_policy", {})
        if not isinstance(coverage_policy, dict):
            coverage_policy = {}
        block_on_gap = coverage_policy.get("block_on_coverage_gap", False) is True
        block_on_unmapped = coverage_policy.get("block_on_unmapped_changes", False) is True

        blocking_reasons = copy.deepcopy(validation["errors"])
        if scheduling_conflicts:
            blocking_reasons.extend(
                {
                    "severity": "blocking",
                    "code": conflict["code"],
                    "message": conflict["message"],
                    "source": "scheduling",
                    "path": conflict.get("path", "$.scheduling"),
                    "details": copy.deepcopy(conflict),
                }
                for conflict in scheduling_conflicts
            )

        conditional_reasons = []
        if coverage_gaps:
            gap_reason = {
                "code": "coverage_gap",
                "message": f"{len(coverage_gaps)} affected module(s) do not meet the configured coverage ratio",
                "source": "coverage",
                "module_ids": [gap["module_id"] for gap in coverage_gaps],
                "details": {"gaps": coverage_gaps},
            }
            if block_on_gap:
                blocking_reasons.append({**gap_reason, "severity": "blocking"})
            else:
                conditional_reasons.append(gap_reason)

        if self.unmapped_changes:
            unmapped_reason = {
                "code": "unmapped_changes",
                "message": f"{len(self.unmapped_changes)} changed path(s) could not be mapped to a module",
                "source": "diff",
                "paths": [item["path"] for item in self.unmapped_changes],
            }
            if block_on_unmapped:
                blocking_reasons.append({**unmapped_reason, "severity": "blocking"})
            else:
                conditional_reasons.append(unmapped_reason)

        if blocking_reasons:
            conclusion = "blocked"
        elif conditional_reasons:
            conclusion = "conditional"
        else:
            conclusion = "passed"

        basis = [
            {
                "code": "input_validation",
                "result": "fail" if not validation["valid"] else "pass",
                "blocking": not validation["valid"],
                "summary": (
                    f"{len(validation['errors'])} blocking validation error(s)"
                    if validation["errors"]
                    else "all structured inputs are valid"
                ),
            },
            {
                "code": "dependency_cycle_check",
                "result": (
                    "fail"
                    if any(error.get("code") == "module_dependency_cycle" for error in validation["errors"])
                    else "pass"
                ),
                "blocking": any(
                    error.get("code") == "module_dependency_cycle" for error in validation["errors"]
                ),
                "summary": "module cycles are treated as configuration errors",
            },
            {
                "code": "batch_feasibility",
                "result": "pass" if scheduling["feasible"] else "fail",
                "blocking": not scheduling["feasible"],
                "summary": (
                    f"{scheduling.get('batch_count', 0)} batch(es) fit within the configured limit"
                    if scheduling["feasible"]
                    else f"{len(scheduling_conflicts)} scheduling conflict(s)"
                ),
            },
            {
                "code": "coverage_completeness",
                "result": "pass" if not coverage_gaps else ("fail" if block_on_gap else "warn"),
                "blocking": bool(coverage_gaps and block_on_gap),
                "summary": (
                    "all affected modules meet the minimum coverage ratio"
                    if not coverage_gaps
                    else f"{len(coverage_gaps)} module coverage gap(s)"
                ),
            },
            {
                "code": "unmapped_change_check",
                "result": (
                    "pass"
                    if not self.unmapped_changes
                    else ("fail" if block_on_unmapped else "warn")
                ),
                "blocking": bool(self.unmapped_changes and block_on_unmapped),
                "summary": (
                    "every changed path maps to a module"
                    if not self.unmapped_changes
                    else f"{len(self.unmapped_changes)} changed path(s) are unmapped"
                ),
            },
            {
                "code": "regression_admission",
                "result": "info",
                "blocking": False,
                "summary": f"{len(regression_ids)} unimpacted historically failing test(s) were admitted",
            },
        ]

        report = {
            "report_version": REPORT_VERSION,
            "generated_at": self.bundle.now.isoformat(),
            "conclusion": conclusion,
            "conclusion_label": {
                "passed": "通过",
                "conditional": "有条件通过",
                "blocked": "阻塞",
            }[conclusion],
            "decision": {
                "blocking_reasons": blocking_reasons,
                "conditional_reasons": conditional_reasons,
                "basis": basis,
            },
            "inputs": {
                "diff_sha256": _sha256(canonical_json(self.bundle.diff)),
                "graph_sha256": _sha256(canonical_json(self.bundle.graph)),
                "pipeline_sha256": _sha256(canonical_json(self.bundle.pipeline)),
                "history_sha256": _sha256(canonical_json(self.bundle.history)),
            },
            "validation": validation,
            "changes": {
                "normalized": copy.deepcopy(self.changes),
                "changed_modules": copy.deepcopy(self.changed_modules),
                "unmapped_changes": copy.deepcopy(self.unmapped_changes),
            },
            "affected": {
                "module_closure": copy.deepcopy(self.affected_modules),
                "test_ids": sorted(affected_ids),
                "tests": [
                    {
                        "test_id": test_id,
                        "source": "affected",
                        "dependency_evidence": self.test_evidence.get(test_id, []),
                        "duration_seconds": self._duration_value(self.tests[test_id]),
                        "risk_weight": self._risk_value(self.tests[test_id]),
                    }
                    for test_id in sorted(affected_ids)
                ],
            },
            "regression": {
                "policy": copy.deepcopy(self.bundle.pipeline.get("regression", {})),
                "selected_test_ids": sorted(regression_ids),
                "selected": regression_selected,
                "candidates": regression_candidates,
            },
            "selection": {
                "affected_test_ids": sorted(affected_ids),
                "regression_test_ids": sorted(regression_ids),
                "all_test_ids": sorted(selected_ids),
                "overlap_removed": sorted(overlap),
            },
            "scheduling": scheduling,
            "coverage": coverage,
            "incremental": copy.deepcopy(self._incremental_meta),
        }
        return _json_safe(report)

    def _finalize_state(self) -> None:
        self.state = {
            "graph": copy.deepcopy(self.bundle.graph),
            "diff": copy.deepcopy(self.bundle.diff),
            "pipeline": copy.deepcopy(self.bundle.pipeline),
            "history": copy.deepcopy(self.bundle.history),
            "changed_module_ids": sorted(
                module["module_id"] for module in self.changed_modules
            ),
            "affected_module_ids": copy.deepcopy(self.affected_modules),
            "module_closures": copy.deepcopy(self.module_closures),
            "test_closures": copy.deepcopy(self.test_closures),
            "test_evidence": copy.deepcopy(self.test_evidence),
            "test_affected": copy.deepcopy(self.test_affected),
        }

    def run_full(self) -> dict[str, Any]:
        self._select_full()
        report = self._build_report()
        self._finalize_state()
        return report

    def run_incremental(self, previous_state: Mapping[str, Any]) -> dict[str, Any]:
        state = previous_state.get("selection_state", previous_state)
        if not isinstance(state, Mapping) or not isinstance(state.get("graph"), Mapping):
            self._select_full()
            self._incremental_meta = {
                "mode": "incremental",
                "recomputed_module_closure_ids": sorted(self.modules),
                "reused_module_closure_ids": [],
                "recomputed_test_ids": sorted(self.tests),
                "reused_test_ids": [],
                "fallback_reason": "previous selection state is missing or incomplete",
            }
            report = self._build_report()
            self._finalize_state()
            return report

        try:
            self._select_incremental(state)
        except (KeyError, TypeError, ValueError) as exc:
            self._select_full()
            self._incremental_meta = {
                "mode": "incremental",
                "recomputed_module_closure_ids": sorted(self.modules),
                "reused_module_closure_ids": [],
                "recomputed_test_ids": sorted(self.tests),
                "reused_test_ids": [],
                "fallback_reason": f"incremental state was unusable: {type(exc).__name__}: {exc}",
            }
        report = self._build_report()
        self._finalize_state()
        return report


def _sha256(value: str) -> str:
    import hashlib

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def selection_fingerprint(report: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "conclusion": report.get("conclusion"),
        "validation": report.get("validation", {}),
        "changes": report.get("changes", {}),
        "affected_module_closure": report.get("affected", {}).get("module_closure", []),
        "affected_tests": report.get("affected", {}).get("tests", []),
        "affected_test_ids": report.get("selection", {}).get("affected_test_ids", []),
        "regression": report.get("regression", {}),
        "regression_selected": report.get("regression", {}).get("selected", []),
        "regression_test_ids": report.get("selection", {}).get("regression_test_ids", []),
        "all_test_ids": report.get("selection", {}).get("all_test_ids", []),
        "scheduling": report.get("scheduling", {}),
        "coverage": report.get("coverage", {}),
    }


def compare_with_full(report: Mapping[str, Any], full_report: Mapping[str, Any]) -> dict[str, Any]:
    incremental_fingerprint = selection_fingerprint(report)
    full_fingerprint = selection_fingerprint(full_report)
    matches = incremental_fingerprint == full_fingerprint
    return {
        "performed": True,
        "matches_full": matches,
        "incremental_fingerprint_sha256": _sha256(canonical_json(incremental_fingerprint)),
        "full_fingerprint_sha256": _sha256(canonical_json(full_fingerprint)),
        "differences": [] if matches else [
            {
                "field": key,
                "incremental": incremental_fingerprint.get(key),
                "full": full_fingerprint.get(key),
            }
            for key in sorted(set(incremental_fingerprint) | set(full_fingerprint))
            if incremental_fingerprint.get(key) != full_fingerprint.get(key)
        ],
    }
