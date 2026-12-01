"""Deterministic synthetic task and runtime-statistics generator."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


CONDITION_PROFILES: dict[str, dict[str, Any]] = {
    "low": {
        "size_range": (16, 24),
        "diagonal_min": 0.65,
        "diagonal_max": 1.2,
        "offdiag_scale": 0.015,
        "difficulty": 1,
    },
    "medium": {
        "size_range": (28, 42),
        "diagonal_min": 0.15,
        "diagonal_max": 1.0,
        "offdiag_scale": 0.035,
        "difficulty": 2,
    },
    "high": {
        "size_range": (44, 60),
        "diagonal_min": 0.02,
        "diagonal_max": 0.9,
        "offdiag_scale": 0.06,
        "difficulty": 3,
    },
    "extreme": {
        "size_range": (60, 80),
        "diagonal_min": 0.002,
        "diagonal_max": 0.8,
        "offdiag_scale": 0.09,
        "difficulty": 4,
    },
}

ANOMALY_TYPES = ("numerical_anomaly", "resource_overdeclaration", "duration_outlier")


def _rng_for_seed(seed: int, stream_offset: int) -> np.random.Generator:
    seed_word = int(seed) % (2**32)
    return np.random.default_rng(
        np.random.SeedSequence([seed_word, int(stream_offset)])
    )


@dataclass(frozen=True)
class GeneratorConfig:
    """Configuration for the deterministic synthetic workload."""

    seed: int = 20261202
    n_tasks: int = 24
    dependency_density: float = 0.18
    anomaly_ratio: float = 0.20
    condition_tier: str = "medium"
    history_runs: int = 6
    steps_per_task: int = 10

    def validate(self) -> None:
        if not isinstance(self.seed, int):
            raise ValueError("seed must be an integer")
        if self.n_tasks < 2:
            raise ValueError("n_tasks must be at least 2")
        if not 0.0 <= self.dependency_density <= 1.0:
            raise ValueError("dependency_density must be in [0, 1]")
        if not 0.0 <= self.anomaly_ratio <= 1.0:
            raise ValueError("anomaly_ratio must be in [0, 1]")
        if self.condition_tier not in CONDITION_PROFILES:
            raise ValueError(
                f"condition_tier must be one of {sorted(CONDITION_PROFILES)}"
            )
        if self.history_runs < 3:
            raise ValueError("history_runs must be at least 3")
        if self.steps_per_task < 1:
            raise ValueError("steps_per_task must be at least 1")


def _task_id(index: int) -> str:
    return f"task-{index + 1:04d}"


def _descendants(task_index: int, children: list[list[int]]) -> int:
    seen: set[int] = set()
    stack = list(children[task_index])
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(children[node])
    return len(seen)


def _make_dependencies(
    n_tasks: int, density: float, rng: np.random.Generator
) -> list[list[int]]:
    dependencies: list[list[int]] = []
    for task_index in range(n_tasks):
        deps = [
            parent
            for parent in range(task_index)
            if rng.random() < density
        ]
        dependencies.append(deps)
    return dependencies


def _sample_system(
    task_index: int,
    profile: dict[str, Any],
    steps_per_task: int,
    rng: np.random.Generator,
    numerical_anomaly: bool,
) -> dict[str, Any]:
    low, high = profile["size_range"]
    matrix_size = int(rng.integers(low, high + 1))
    diagonal_min = profile["diagonal_min"] * float(rng.uniform(0.55, 1.8))
    diagonal_max = profile["diagonal_max"] * float(rng.uniform(0.8, 1.2))
    if diagonal_max <= diagonal_min:
        diagonal_max = diagonal_min * 2.0

    if numerical_anomaly:
        scales = 10.0 ** rng.uniform(-3.0, 0.2, size=steps_per_task)
        if steps_per_task >= 2:
            scales[steps_per_task // 3] = 1.0e-14
            scales[(2 * steps_per_task) // 3] = 1.0e4
    else:
        scales = 10.0 ** rng.uniform(-2.0, 0.35, size=steps_per_task)

    return {
        "matrix_size": matrix_size,
        "triangular": "lower" if task_index % 2 == 0 else "upper",
        "matrix_seed": int(rng.integers(0, 2**31 - 1)),
        "rhs_seed": int(rng.integers(0, 2**31 - 1)),
        "diagonal_min": float(diagonal_min),
        "diagonal_max": float(diagonal_max),
        "offdiag_scale": float(profile["offdiag_scale"] * rng.uniform(0.7, 1.3)),
        "rhs_scales": [float(value) for value in scales],
        "condition_tier": next(
            name for name, item in CONDITION_PROFILES.items() if item is profile
        ),
        "condition_difficulty": int(profile["difficulty"]),
    }


def generate_dataset(config: GeneratorConfig | None = None) -> dict[str, Any]:
    """Generate a deterministic workload description and synthetic history.

    The generator uses independent deterministic random streams for graph
    construction, task parameters, histories, and anomaly assignment. Random
    Python hashing and wall-clock time are deliberately avoided.
    """

    config = config or GeneratorConfig()
    config.validate()
    profile = CONDITION_PROFILES[config.condition_tier]

    graph_rng = _rng_for_seed(config.seed, 11)
    task_rng = _rng_for_seed(config.seed, 23)
    history_rng = _rng_for_seed(config.seed, 37)
    injection_rng = _rng_for_seed(config.seed, 53)

    dependencies = _make_dependencies(
        config.n_tasks, config.dependency_density, graph_rng
    )
    children: list[list[int]] = [[] for _ in range(config.n_tasks)]
    for child, parents in enumerate(dependencies):
        for parent in parents:
            children[parent].append(child)

    anomalies_to_inject = int(round(config.n_tasks * config.anomaly_ratio))
    if config.anomaly_ratio > 0.0 and anomalies_to_inject == 0:
        anomalies_to_inject = 1
    anomaly_indices = sorted(
        int(value)
        for value in injection_rng.choice(
            config.n_tasks, size=anomalies_to_inject, replace=False
        )
    )
    anomaly_assignments = {
        task_index: ANOMALY_TYPES[position % len(ANOMALY_TYPES)]
        for position, task_index in enumerate(anomaly_indices)
    }

    tasks: list[dict[str, Any]] = []
    for task_index in range(config.n_tasks):
        anomaly_type = anomaly_assignments.get(task_index)
        numerical_anomaly = anomaly_type == "numerical_anomaly"
        resource_anomaly = anomaly_type == "resource_overdeclaration"
        duration_anomaly = anomaly_type == "duration_outlier"

        system = _sample_system(
            task_index,
            profile,
            config.steps_per_task,
            task_rng,
            numerical_anomaly,
        )

        n = system["matrix_size"]
        indegree = len(dependencies[task_index])
        downstream = _descendants(task_index, children)
        base_duration = (
            18.0
            + 0.32 * n
            + 0.012 * n * n
            + 2.2 * indegree
            + 0.8 * downstream
            + 18.0 * profile["difficulty"]
        )
        base_gpu = 72.0 + 0.085 * n * n + 8.0 * profile["difficulty"]
        base_host = 210.0 + 1.7 * n + 5.0 * profile["difficulty"]

        durations = base_duration * history_rng.lognormal(0.0, 0.075, config.history_runs)
        peak_gpu = base_gpu * history_rng.lognormal(0.0, 0.055, config.history_runs)
        peak_host = base_host * history_rng.lognormal(0.0, 0.065, config.history_runs)
        exception_counts = np.zeros(config.history_runs, dtype=np.int64)
        nonfinite_runs = np.zeros(config.history_runs, dtype=np.int64)

        ordinary_exception_runs = history_rng.random(config.history_runs) < 0.05
        exception_counts[ordinary_exception_runs] = 1

        declared_cpu = float(np.clip(1 + n / 18.0, 2.0, 12.0) * history_rng.uniform(0.9, 1.35))
        declared_gpu = float(np.median(peak_gpu) * history_rng.uniform(1.08, 1.38))
        declared_host = float(np.median(peak_host) * history_rng.uniform(1.10, 1.45))

        if numerical_anomaly:
            exception_counts += injection_rng.integers(
                5, 19, size=config.history_runs
            )
            nonfinite_runs += injection_rng.integers(
                1, 4, size=config.history_runs
            )

        if resource_anomaly:
            declared_gpu *= float(injection_rng.uniform(3.0, 6.0))
            declared_host *= float(injection_rng.uniform(2.4, 4.5))
            declared_cpu *= float(injection_rng.uniform(2.0, 3.8))

        if duration_anomaly:
            durations *= float(injection_rng.uniform(4.0, 7.0))

        task = {
            "task_id": _task_id(task_index),
            "dependencies": [_task_id(index) for index in dependencies[task_index]],
            "declared": {
                "cpu_cores": declared_cpu,
                "gpu_memory_mb": declared_gpu,
                "host_memory_mb": declared_host,
            },
            "history": {
                "durations_ms": [float(value) for value in durations],
                "peak_gpu_memory_mb": [float(value) for value in peak_gpu],
                "peak_host_memory_mb": [float(value) for value in peak_host],
                "floating_exception_counts": [
                    int(value) for value in exception_counts
                ],
                "nonfinite_runs": [int(value) for value in nonfinite_runs],
            },
            "system": system,
            "synthetic_ground_truth": {
                "injected_anomaly": anomaly_type,
                "numerical_anomaly": numerical_anomaly,
                "resource_overdeclaration": resource_anomaly,
                "duration_outlier": duration_anomaly,
            },
        }
        tasks.append(task)

    metadata = {
        "format_version": "1.0",
        "generator": "triscale.deterministic",
        "config": asdict(config),
        "condition_profiles": sorted(CONDITION_PROFILES),
        "topological_order": [_task_id(index) for index in range(config.n_tasks)],
        "injected_anomaly_count": len(anomaly_indices),
        "injected_anomaly_types": {
            _task_id(index): anomaly_type
            for index, anomaly_type in anomaly_assignments.items()
        },
    }
    return {"metadata": metadata, "tasks": tasks}


def write_dataset(dataset: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(dataset, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target


def load_dataset(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def matrix_condition_estimate(task: dict[str, Any]) -> float:
    """Return an a-priori condition proxy stored with the generator output."""

    system = task["system"]
    return float(system["diagonal_max"] / max(system["diagonal_min"], 1e-12))


def _finite_float(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("generated non-finite value")
    return float(value)


def validate_dataset(dataset: dict[str, Any]) -> None:
    """Validate references, DAG ordering, and finite numeric fields."""

    tasks = dataset.get("tasks", [])
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("dataset must contain a non-empty tasks list")
    ids = [task["task_id"] for task in tasks]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate task_id")
    positions = {task_id: index for index, task_id in enumerate(ids)}
    for task in tasks:
        for dependency in task["dependencies"]:
            if dependency not in positions:
                raise ValueError(f"unknown dependency {dependency}")
            if positions[dependency] >= positions[task["task_id"]]:
                raise ValueError("dependencies must precede their downstream task")
        for key, value in task["declared"].items():
            if _finite_float(value) <= 0.0:
                raise ValueError(f"declared resource must be positive: {key}")
        for key, values in task["history"].items():
            if not values:
                raise ValueError(f"empty history field {key}")
            for value in values:
                if _finite_float(float(value)) < 0.0:
                    raise ValueError(f"history value must be non-negative: {key}")
        system = task["system"]
        if int(system["matrix_size"]) < 1:
            raise ValueError("matrix_size must be positive")
        if system["triangular"] not in {"lower", "upper"}:
            raise ValueError("triangular must be lower or upper")
        if _finite_float(system["diagonal_min"]) <= 0.0:
            raise ValueError("diagonal_min must be positive")
        if _finite_float(system["diagonal_max"]) < float(system["diagonal_min"]):
            raise ValueError("diagonal_max must be >= diagonal_min")
        if _finite_float(system["offdiag_scale"]) < 0.0:
            raise ValueError("offdiag_scale must be non-negative")
        scales = system.get("rhs_scales", [])
        if not scales:
            raise ValueError("rhs_scales must not be empty")
        for scale in scales:
            if _finite_float(scale) <= 0.0:
                raise ValueError("rhs_scales values must be positive")
