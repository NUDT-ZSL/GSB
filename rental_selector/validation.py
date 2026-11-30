from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import jsonschema


SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"

STATUS_ALIASES = {
    "a": "added",
    "add": "added",
    "added": "added",
    "create": "added",
    "created": "added",
    "新增": "added",
    "m": "modified",
    "modify": "modified",
    "modified": "modified",
    "update": "modified",
    "updated": "modified",
    "修改": "modified",
    "d": "deleted",
    "delete": "deleted",
    "deleted": "deleted",
    "remove": "deleted",
    "removed": "deleted",
    "删除": "deleted",
    "r": "renamed",
    "rename": "renamed",
    "renamed": "renamed",
    "重命名": "renamed",
}


@dataclass
class ValidationIssue:
    severity: str
    code: str
    message: str
    source: str
    path: str
    item: Any = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        result = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "source": self.source,
            "path": self.path,
        }
        if self.item is not None:
            result["item"] = self.item
        if self.details:
            result["details"] = self.details
        return result


class IssueCollector:
    def __init__(self) -> None:
        self.issues: list[ValidationIssue] = []

    def add(
        self,
        code: str,
        message: str,
        source: str,
        path: str,
        *,
        item: Any = None,
        severity: str = "blocking",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                severity=severity,
                code=code,
                message=message,
                source=source,
                path=path,
                item=item,
                details=dict(details or {}),
            )
        )

    @property
    def blocking(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "blocking"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": not self.blocking,
            "errors": [issue.as_dict() for issue in self.blocking],
            "warnings": [issue.as_dict() for issue in self.warnings],
        }


@dataclass
class InputBundle:
    diff: dict[str, Any]
    graph: dict[str, Any]
    pipeline: dict[str, Any]
    history: dict[str, Any]
    issues: IssueCollector
    now: datetime


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_pointer(parts: Iterable[Any]) -> str:
    pointer = "$"
    for part in parts:
        if isinstance(part, int):
            pointer += f"[{part}]"
        else:
            pointer += "." + str(part).replace("~", "~0").replace("/", "~1")
    return pointer


def _read_json(value: Any, source: str, issues: IssueCollector) -> Any:
    if isinstance(value, (dict, list)):
        return copy.deepcopy(value)
    if value is None:
        issues.add(
            "missing_input",
            f"{source} input was not provided",
            source,
            "$",
        )
        return None

    try:
        path = Path(value)
    except TypeError:
        issues.add(
            "unsupported_input_type",
            f"{source} must be a file path, JSON object, JSON array, or null",
            source,
            "$",
            item=type(value).__name__,
        )
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        issues.add(
            "input_not_found",
            f"{source} file does not exist",
            source,
            "$",
            details={"file": str(path)},
        )
    except (OSError, UnicodeError) as exc:
        issues.add(
            "input_unreadable",
            f"{source} file could not be read: {exc}",
            source,
            "$",
            details={"file": str(path)},
        )
    except json.JSONDecodeError as exc:
        issues.add(
            "invalid_json",
            f"{source} file is not valid JSON: {exc.msg}",
            source,
            f"$ (line {exc.lineno}, column {exc.colno})",
            details={"file": str(path), "line": exc.lineno, "column": exc.colno},
        )
    return None


def _validate_schema(
    value: Any,
    schema_name: str,
    source: str,
    issues: IssueCollector,
) -> bool:
    if value is None:
        return False
    with (SCHEMA_DIR / schema_name).open("r", encoding="utf-8") as handle:
        schema = json.load(handle)
    validator = jsonschema.Draft202012Validator(schema)
    schema_errors = sorted(
        validator.iter_errors(value),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    for error in schema_errors:
        error_path = list(error.absolute_path)
        if error.validator == "required":
            required_match = re.search(r"'([^']+)' is a required property", error.message)
            if required_match:
                error_path.append(required_match.group(1))
        issues.add(
            "schema_validation",
            error.message,
            source,
            _json_pointer(error_path),
            item=error.instance if isinstance(error.instance, (str, int, float)) else None,
        )
    return not schema_errors


def normalize_path(value: str, source: str, path: str, issues: IssueCollector) -> str:
    normalized = value.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        issues.add(
            "non_relative_path",
            "repository paths must be relative",
            source,
            path,
            item=value,
        )
        return normalized

    stack: list[str] = []
    for component in normalized.split("/"):
        if component in ("", "."):
            continue
        if component == "..":
            issues.add(
                "path_escapes_repository",
                "path must not escape the repository root",
                source,
                path,
                item=value,
            )
            return normalized
        stack.append(component)
    result = "/".join(stack)
    if not result:
        issues.add(
            "empty_path",
            "path normalizes to an empty value",
            source,
            path,
            item=value,
        )
    return result


def _normalize_status(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    lowered = value.strip().lower()
    if re.fullmatch(r"r\d{0,3}", lowered):
        return "renamed"
    return STATUS_ALIASES.get(lowered, lower_status_only(value.strip()))


def lower_status_only(value: str) -> str:
    return value.lower()


def _normalize_diff(value: Any, issues: IssueCollector) -> dict[str, Any]:
    if isinstance(value, list):
        value = {"changes": value}
    if not isinstance(value, dict):
        return {"changes": []}

    result = copy.deepcopy(value)
    changes = result.get("changes")
    if not isinstance(changes, list):
        return result

    seen_change_ids: set[str] = set()
    for index, raw in enumerate(changes):
        if not isinstance(raw, dict):
            continue
        change = raw
        change["status"] = _normalize_status(change.get("status"))
        change_id = change.get("change_id")
        if not isinstance(change_id, str) or not change_id:
            if "change_id" in change:
                issues.add(
                    "invalid_change_id",
                    "change_id must be a non-empty string",
                    "diff",
                    f"$.changes[{index}].change_id",
                    item=change_id,
                )
            change["change_id"] = f"change-{index + 1:04d}"
        elif change_id in seen_change_ids:
            issues.add(
                "duplicate_change_id",
                f"change_id {change_id!r} is declared more than once",
                "diff",
                f"$.changes[{index}].change_id",
                item=change_id,
            )
        seen_change_ids.add(change["change_id"])

        status = change.get("status")
        if status == "renamed" and "old_path" not in change and "new_path" not in change:
            path_value = change.get("path")
            if isinstance(path_value, str) and "->" in path_value:
                old_path, new_path = path_value.split("->", 1)
                change["old_path"] = old_path.strip()
                change["new_path"] = new_path.strip()
                change.pop("path", None)

        for path_key in ("path", "old_path", "new_path"):
            path_value = change.get(path_key)
            if isinstance(path_value, str):
                change[path_key] = normalize_path(
                    path_value,
                    "diff",
                    f"$.changes[{index}].{path_key}",
                    issues,
                )
    return result


def _normalize_graph(value: Any, issues: IssueCollector) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"modules": [], "tests": []}
    result = copy.deepcopy(value)

    modules = result.get("modules")
    if isinstance(modules, dict):
        converted = []
        for module_id, declaration in modules.items():
            if isinstance(declaration, dict):
                item = copy.deepcopy(declaration)
                item.setdefault("id", module_id)
                converted.append(item)
        modules = converted
        result["modules"] = modules
    if isinstance(modules, list):
        for index, module in enumerate(modules):
            if not isinstance(module, dict):
                continue
            if "paths" not in module:
                for alias in ("files", "prefixes"):
                    if alias in module:
                        module["paths"] = module[alias]
                        break
            if "dependencies" not in module and "depends_on" in module:
                module["dependencies"] = module["depends_on"]
            paths = module.get("paths")
            if isinstance(paths, list):
                module["paths"] = [
                    normalize_path(path, "graph", f"$.modules[{index}].paths[{path_index}]", issues)
                    if isinstance(path, str)
                    else path
                    for path_index, path in enumerate(paths)
                ]

    tests = result.get("tests")
    if isinstance(tests, dict):
        converted = []
        for test_id, declaration in tests.items():
            if isinstance(declaration, dict):
                item = copy.deepcopy(declaration)
                item.setdefault("id", test_id)
                converted.append(item)
        tests = converted
        result["tests"] = tests
    if isinstance(tests, list):
        for test in tests:
            if not isinstance(test, dict):
                continue
            if "modules" not in test:
                for alias in ("depends_on", "dependencies"):
                    if alias in test:
                        test["modules"] = test[alias]
                        break
            if "duration_seconds" not in test and "duration" in test:
                test["duration_seconds"] = test["duration"]
            if "duration_seconds" not in test:
                duration_ms = test.get("duration_ms")
                if isinstance(duration_ms, (int, float)) and not isinstance(duration_ms, bool):
                    test["duration_seconds"] = duration_ms / 1000.0
            if "risk_weight" not in test and "risk" in test:
                test["risk_weight"] = test["risk"]
    return result


def _normalize_pipeline(value: Any, issues: IssueCollector) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    result = copy.deepcopy(value)
    if "parallel_channels" not in result and "channels" in result:
        result["parallel_channels"] = result["channels"]
    if "parallel_channels" not in result and "max_parallel" in result:
        result["parallel_channels"] = result["max_parallel"]
    if "batch_time_limit_seconds" not in result:
        for alias in ("batch_limit_seconds", "max_batch_seconds", "batch_time_limit"):
            if alias in result:
                result["batch_time_limit_seconds"] = result[alias]
                break

    regression = result.get("regression")
    if regression is None:
        result["regression"] = {
            "enabled": False,
            "lookback_days": 1,
            "minimum_failures": 1,
            "statuses": ["failed"],
            "max_tests": None,
        }

    coverage = result.get("coverage_policy")
    if coverage is None:
        result["coverage_policy"] = {}
        coverage = result["coverage_policy"]
    if isinstance(coverage, dict):
        coverage.setdefault("minimum_module_coverage_ratio", 1.0)
        coverage.setdefault("block_on_coverage_gap", False)
        coverage.setdefault("block_on_unmapped_changes", False)
    return result


def _normalize_history(value: Any, issues: IssueCollector) -> dict[str, Any]:
    if isinstance(value, list):
        value = {"failures": value}
    if not isinstance(value, dict):
        return {"failures": []}
    result = copy.deepcopy(value)
    failures = result.get("failures")
    if isinstance(failures, list):
        for index, failure in enumerate(failures):
            if not isinstance(failure, dict):
                continue
            failure.setdefault("status", "failed")
            occurred_at = failure.get("occurred_at")
            if isinstance(occurred_at, str):
                try:
                    parse_datetime(occurred_at)
                except ValueError:
                    issues.add(
                        "invalid_timestamp",
                        "occurred_at must be an ISO-8601 timestamp",
                        "history",
                        f"$.failures[{index}].occurred_at",
                        item=occurred_at,
                    )
    return result


def _semantic_graph_checks(graph: dict[str, Any], issues: IssueCollector) -> None:
    modules = graph.get("modules", [])
    tests = graph.get("tests", [])
    module_ids: dict[str, int] = {}
    test_ids: dict[str, int] = {}

    if isinstance(modules, list):
        for index, module in enumerate(modules):
            if not isinstance(module, dict):
                continue
            module_id = module.get("id")
            if not isinstance(module_id, str):
                continue
            if module_id in module_ids:
                issues.add(
                    "duplicate_module_id",
                    f"module id {module_id!r} is declared more than once",
                    "graph",
                    f"$.modules[{index}].id",
                    item=module_id,
                    details={"first_index": module_ids[module_id]},
                )
            else:
                module_ids[module_id] = index

    if isinstance(tests, list):
        for index, test in enumerate(tests):
            if not isinstance(test, dict):
                continue
            test_id = test.get("id")
            if not isinstance(test_id, str):
                continue
            if test_id in test_ids:
                issues.add(
                    "duplicate_test_id",
                    f"test id {test_id!r} is declared more than once",
                    "graph",
                    f"$.tests[{index}].id",
                    item=test_id,
                    details={"first_index": test_ids[test_id]},
                )
            else:
                test_ids[test_id] = index

    dependencies: dict[str, list[str]] = {}
    if isinstance(modules, list):
        for module_index, module in enumerate(modules):
            if not isinstance(module, dict) or not isinstance(module.get("id"), str):
                continue
            module_id = module["id"]
            module_deps = module.get("dependencies", [])
            if not isinstance(module_deps, list):
                continue
            clean_deps = []
            for dep_index, dependency in enumerate(module_deps):
                if not isinstance(dependency, str):
                    continue
                if dependency not in module_ids:
                    issues.add(
                        "dangling_module_dependency",
                        f"module {module_id!r} depends on unknown module {dependency!r}",
                        "graph",
                        f"$.modules[{module_index}].dependencies[{dep_index}]",
                        item=dependency,
                    )
                else:
                    clean_deps.append(dependency)
            dependencies.setdefault(module_id, clean_deps)

    if isinstance(tests, list):
        for test_index, test in enumerate(tests):
            if not isinstance(test, dict):
                continue
            test_id = test.get("id", f"tests[{test_index}]")
            test_modules = test.get("modules", [])
            if not isinstance(test_modules, list):
                continue
            for dep_index, dependency in enumerate(test_modules):
                if isinstance(dependency, str) and dependency not in module_ids:
                    issues.add(
                        "dangling_test_dependency",
                        f"test {test_id!r} depends on unknown module {dependency!r}",
                        "graph",
                        f"$.tests[{test_index}].modules[{dep_index}]",
                        item=dependency,
                    )

    cycles = find_dependency_cycles(dependencies)
    for cycle in cycles:
        cycle_path = "$.modules"
        if isinstance(modules, list):
            for module_index, module in enumerate(modules):
                if not isinstance(module, dict) or module.get("id") != cycle[0]:
                    continue
                module_dependencies = module.get("dependencies", [])
                if isinstance(module_dependencies, list) and cycle[1] in module_dependencies:
                    dependency_index = module_dependencies.index(cycle[1])
                    cycle_path = f"$.modules[{module_index}].dependencies[{dependency_index}]"
                break
        issues.add(
            "module_dependency_cycle",
            "module dependency cycle detected: " + " -> ".join(cycle),
            "graph",
            cycle_path,
            item=cycle,
        )


def find_dependency_cycles(dependencies: Mapping[str, Iterable[str]]) -> list[list[str]]:
    state: dict[str, int] = {}
    stack: list[str] = []
    unique: dict[tuple[str, ...], list[str]] = {}

    def canonical(cycle: list[str]) -> tuple[str, ...]:
        edges = cycle[:-1]
        rotations = []
        for offset in range(len(edges)):
            rotated = edges[offset:] + edges[:offset]
            rotations.append(tuple(rotated))
        return min(rotations)

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for dependency in sorted(set(dependencies.get(node, []))):
            if dependency not in dependencies:
                continue
            if state.get(dependency, 0) == 0:
                visit(dependency)
            elif state.get(dependency) == 1:
                start = stack.index(dependency)
                edges = stack[start:] + [dependency]
                key = canonical(edges)
                unique[key] = list(key) + [key[0]]
        stack.pop()
        state[node] = 2

    for module_id in sorted(dependencies):
        if state.get(module_id, 0) == 0:
            visit(module_id)
    return sorted(unique.values(), key=lambda cycle: tuple(cycle))


def _semantic_history_checks(graph: dict[str, Any], history: dict[str, Any], issues: IssueCollector) -> None:
    known_tests = set()
    tests = graph.get("tests", [])
    if isinstance(tests, list):
        known_tests = {
            test["id"]
            for test in tests
            if isinstance(test, dict) and isinstance(test.get("id"), str)
        }
    failures = history.get("failures", [])
    if not isinstance(failures, list):
        return
    for index, failure in enumerate(failures):
        if not isinstance(failure, dict):
            continue
        test_id = failure.get("test_id")
        if isinstance(test_id, str) and test_id not in known_tests:
            issues.add(
                "unknown_history_test",
                f"history references test {test_id!r} which is not in the dependency graph",
                "history",
                f"$.failures[{index}].test_id",
                item=test_id,
                severity="warning",
            )


def _semantic_numeric_checks(
    graph: dict[str, Any],
    pipeline: dict[str, Any],
    issues: IssueCollector,
) -> None:
    tests = graph.get("tests", [])
    if isinstance(tests, list):
        for test_index, test in enumerate(tests):
            if not isinstance(test, dict):
                continue
            for field_name in ("duration_seconds", "risk_weight"):
                value = test.get(field_name)
                if isinstance(value, float) and not math.isfinite(value):
                    issues.add(
                        "non_finite_number",
                        f"{field_name} must be a finite number",
                        "graph",
                        f"$.tests[{test_index}].{field_name}",
                        item=str(value),
                    )

    numeric_paths = [
        ("batch_time_limit_seconds", "$.batch_time_limit_seconds"),
    ]
    regression = pipeline.get("regression")
    if isinstance(regression, dict):
        numeric_paths.append(("lookback_days", "$.regression.lookback_days"))
    coverage = pipeline.get("coverage_policy")
    if isinstance(coverage, dict):
        numeric_paths.append(
            (
                "minimum_module_coverage_ratio",
                "$.coverage_policy.minimum_module_coverage_ratio",
            )
        )
    for field_name, path in numeric_paths:
        container = pipeline
        if path.startswith("$.regression."):
            container = regression
        elif path.startswith("$.coverage_policy."):
            container = coverage
        value = container.get(field_name) if isinstance(container, dict) else None
        if isinstance(value, float) and not math.isfinite(value):
            issues.add(
                "non_finite_number",
                f"{field_name} must be a finite number",
                "pipeline",
                path,
                item=str(value),
            )


def prepare_inputs(
    diff: Any,
    graph: Any,
    pipeline: Any,
    history: Any = None,
    *,
    now: datetime | str | None = None,
) -> InputBundle:
    issues = IssueCollector()
    raw_diff = _read_json(diff, "diff", issues)
    raw_graph = _read_json(graph, "graph", issues)
    raw_pipeline = _read_json(pipeline, "pipeline", issues)
    raw_history = _read_json(history, "history", issues) if history is not None else {"failures": []}

    normalized_diff = _normalize_diff(raw_diff, issues) if raw_diff is not None else {"changes": []}
    normalized_graph = _normalize_graph(raw_graph, issues) if raw_graph is not None else {"modules": [], "tests": []}
    normalized_pipeline = _normalize_pipeline(raw_pipeline, issues) if raw_pipeline is not None else {}
    normalized_history = _normalize_history(raw_history, issues) if raw_history is not None else {"failures": []}

    _validate_schema(normalized_diff, "diff.schema.json", "diff", issues)
    _validate_schema(normalized_graph, "graph.schema.json", "graph", issues)
    _validate_schema(normalized_pipeline, "pipeline.schema.json", "pipeline", issues)
    _validate_schema(normalized_history, "history.schema.json", "history", issues)

    _semantic_graph_checks(normalized_graph, issues)
    _semantic_history_checks(normalized_graph, normalized_history, issues)
    _semantic_numeric_checks(normalized_graph, normalized_pipeline, issues)

    if now is None:
        current = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        current = now
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        current = current.astimezone(timezone.utc)
    else:
        try:
            current = parse_datetime(now)
        except ValueError:
            issues.add(
                "invalid_now",
                "now must be an ISO-8601 timestamp",
                "pipeline",
                "$.now",
                item=now,
            )
            current = datetime.now(timezone.utc)

    return InputBundle(
        diff=normalized_diff,
        graph=normalized_graph,
        pipeline=normalized_pipeline,
        history=normalized_history,
        issues=issues,
        now=current,
    )
