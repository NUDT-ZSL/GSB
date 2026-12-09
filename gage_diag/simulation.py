"""Deterministic synthetic repeatability studies and offset injections.

The generator defines the repeat-experiment truth independently of the kernel:
truth proportions come from analytic variance-component expectations and truth
offset classes come from the injection switch, never from a diagnosis.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class StudyDesign:
    name: str
    operators: int
    parts: int
    replicates: int

    @property
    def n_observations(self) -> int:
        return self.operators * self.parts * self.replicates


BASELINE_DESIGN = StudyDesign("baseline", operators=5, parts=10, replicates=3)
LARGE_DESIGN = StudyDesign("three_x", operators=10, parts=15, replicates=3)

DEFAULT_COMPONENTS = {
    "operator": 1.5**2,
    "part": 2.5**2,
    "interaction": 0.8**2,
    "repeatability": 2.0**2,
}

OFFSET_TYPES = ("none", "grouping", "weight", "resampling")


def _operators(design: StudyDesign) -> list[str]:
    return [f"O{i + 1}" for i in range(design.operators)]


def _parts(design: StudyDesign) -> list[str]:
    return [f"P{j + 1}" for j in range(design.parts)]


def base_proportion(components: dict[str, float]) -> float:
    total = sum(components.values())
    return components["repeatability"] / total if total > 0 else math.nan


def _grouping_truth(
    components: dict[str, float],
    design: StudyDesign,
    shift: float,
    shifted_cells: int,
) -> float:
    """Population target after a fixed operator-part cell-block shift."""

    adjusted = dict(components)
    I, J = design.operators, design.parts
    K = shifted_cells
    if 0 < K < J and I > 1:
        # Non-centrality of the interaction contrast for K cells in one
        # operator row, divided by the interaction degrees of freedom.
        increment = (
            K
            * shift**2
            * (1.0 - K / J)
            * (1.0 - 1.0 / I)
            / ((I - 1) * (J - 1))
        )
        adjusted["interaction"] = adjusted["interaction"] + increment
    elif K >= J:
        adjusted["operator"] = adjusted["operator"] + shift**2 / I
    return base_proportion(adjusted)


def generate_case(
    design: StudyDesign,
    grouping_scheme: str,
    offset_type: str = "none",
    repeat_index: int = 0,
    base_seed: int = 20261209,
    components: dict[str, float] | None = None,
    weight_scales: tuple[float, ...] = (0.65, 0.75, 0.85, 1.15, 1.25, 1.4),
    group_shift_sigma: float = 3.5,
    include_baseline: bool = True,
) -> dict[str, Any]:
    """Generate one batch plus its independent truth metadata."""

    components = dict(components or DEFAULT_COMPONENTS)
    if offset_type not in OFFSET_TYPES:
        raise ValueError(f"unknown offset type: {offset_type}")
    if grouping_scheme not in {"operator", "part", "cross"}:
        raise ValueError(f"unknown grouping scheme: {grouping_scheme}")

    seed = (
        base_seed
        + 100003 * repeat_index
        + 1009 * design.operators
        + 101 * design.parts
        + 17 * design.replicates
        + 7 * {"operator": 0, "part": 1, "cross": 2}[grouping_scheme]
    )
    rng = np.random.default_rng(seed)
    I, J, R = design.operators, design.parts, design.replicates
    a = rng.normal(0.0, math.sqrt(components["operator"]), size=(I, 1, 1))
    b = rng.normal(0.0, math.sqrt(components["part"]), size=(1, J, 1))
    ab = rng.normal(0.0, math.sqrt(components["interaction"]), size=(I, J, 1))
    e = rng.normal(0.0, math.sqrt(components["repeatability"]), size=(I, J, R))
    values = 10.0 + a + b + ab + e

    target_operator: str | None = None
    target_parts: list[str] = []
    shift = 0.0
    weight_scale = 1.0
    resample_mode = "hierarchical"
    truth_proportion = base_proportion(components)

    if offset_type == "grouping":
        op_index = int(seed % I)
        sign = 1.0 if (seed // max(1, I)) % 2 == 0 else -1.0
        k = max(3, min(J - 1, int(math.ceil(J / 3.0))))
        part_offset = int((seed // 7) % J)
        part_indices = sorted({(part_offset + 2 * t) % J for t in range(k)})
        shift = sign * group_shift_sigma * math.sqrt(components["repeatability"])
        values[op_index, part_indices, :] += shift
        target_operator = _operators(design)[op_index]
        target_parts = [_parts(design)[j] for j in part_indices]
        truth_proportion = _grouping_truth(
            components, design, shift, len(part_indices)
        )
    elif offset_type == "weight":
        weight_scale = float(weight_scales[seed % len(weight_scales)])
    elif offset_type == "resampling":
        resample_mode = "flat" if seed % 2 == 0 else "cell"

    weights = np.full((I, J, R), weight_scale, dtype=np.float64)
    records: list[dict[str, Any]] = []
    for i, operator in enumerate(_operators(design)):
        for j, part in enumerate(_parts(design)):
            for r in range(R):
                records.append(
                    {
                        "operator": operator,
                        "part": part,
                        "replicate": r + 1,
                        "measurement": float(values[i, j, r]),
                        "weight": float(weights[i, j, r]),
                    }
                )

    config: dict[str, Any] = {
        "grouping_scheme": grouping_scheme,
        "resample_scheme": resample_mode,
        "n_bootstrap": 400,
        "alpha": 0.05,
        "max_repeatability": 0.55,
        "weight_expected_mean": 1.0,
        "design": {
            "operators": _operators(design),
            "parts": _parts(design),
        },
    }
    batch_id = (
        f"{design.name}-{grouping_scheme}-{offset_type}-{repeat_index:04d}"
    )
    payload = {
        "batch_id": batch_id,
        "records": records,
        "config": config,
        "truth": {
            "proportion": float(truth_proportion),
            "offset_type": offset_type,
            "operator": target_operator,
            "parts": target_parts,
            "weight_scale": weight_scale,
            "shift": shift,
            "resample_scheme": resample_mode,
        },
        "injection": {
            "type": offset_type,
            "operator": target_operator,
            "parts": target_parts,
            "weight_scale": weight_scale,
            "resample_scheme": resample_mode,
        },
    }
    if include_baseline and offset_type != "none":
        baseline = generate_case(
            design,
            grouping_scheme,
            offset_type="none",
            repeat_index=repeat_index,
            base_seed=base_seed,
            components=components,
            include_baseline=False,
        )
        payload["baseline"] = {
            "batch_id": f"{batch_id}-baseline",
            "records": baseline["records"],
            "config": baseline["config"],
        }
    return payload


def boundary_cases() -> dict[str, dict[str, Any]]:
    """Four required boundary inputs, each with an independent expectation."""

    base_config = {
        "grouping_scheme": "cross",
        "resample_scheme": "hierarchical",
        "n_bootstrap": 50,
        "design": {"operators": ["O1", "O2"], "parts": ["P1", "P2"]},
    }

    def record(op: str, part: str, rep: int, value: float = 10.0) -> dict[str, Any]:
        return {
            "operator": op,
            "part": part,
            "replicate": rep,
            "measurement": value,
            "weight": 1.0,
        }

    return {
        "empty": {
            "batch_id": "boundary-empty",
            "records": [],
            "config": dict(base_config),
            "truth": {"percent": None, "offset_type": "none"},
        },
        "single_operator_single_part": {
            "batch_id": "boundary-single-cell",
            "records": [record("O1", "P1", r, 10.0 + r) for r in range(1, 4)],
            "config": {
                **base_config,
                "design": {"operators": ["O1"], "parts": ["P1"]},
            },
            "truth": {"proportion": None, "offset_type": "none"},
        },
        "one_replicate": {
            "batch_id": "boundary-one-replicate",
            "records": [
                record(op, part, 1, 10.0 + i + j)
                for i, op in enumerate(["O1", "O2"])
                for j, part in enumerate(["P1", "P2"])
            ],
            "config": dict(base_config),
            "truth": {"proportion": None, "offset_type": "none"},
        },
        "empty_stratum": {
            "batch_id": "boundary-empty-stratum",
            "records": [
                record(op, part, rep, 10.0 + i + j + rep)
                for i, op in enumerate(["O1", "O2"])
                for j, part in enumerate(["P1", "P2"])
                for rep in range(1, 4)
                if not (op == "O2" and part == "P2")
            ],
            "config": dict(base_config),
            "truth": {"proportion": None, "offset_type": "none"},
        },
    }
