"""Input parsing and structural validation.

The module deliberately keeps parsing separate from estimation so that malformed
batches can be rejected before any numerical work is attempted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable


GROUPING_SCHEMES = ("operator", "part", "cross")

_GROUP_ALIASES = {
    "operator": "operator",
    "operators": "operator",
    "by_operator": "operator",
    "by-operators": "operator",
    "part": "part",
    "parts": "part",
    "by_part": "part",
    "by-parts": "part",
    "cross": "cross",
    "operator_part": "cross",
    "operator-part": "cross",
    "operator×part": "cross",
    "operator_x_part": "cross",
    "interaction": "cross",
}

_RESAMPLE_ALIASES = {
    "hierarchical": "hierarchical",
    "nested": "hierarchical",
    "cluster": "hierarchical",
    "operator": "operator",
    "part": "part",
    "cross": "cross",
    "operator_part": "cross",
    "flat": "flat",
    "iid": "flat",
    "observation": "flat",
    "rows": "flat",
    "row": "flat",
    "cell": "cell",
    "cells": "cell",
    "residual": "cell",
}


@dataclass(frozen=True)
class Record:
    operator: str
    part: str
    replicate: int
    measurement: float
    weight: float = 1.0


@dataclass
class Validation:
    valid: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    n_operators: int = 0
    n_parts: int = 0
    n_cells: int = 0
    n_replicates: int = 0
    min_reps_per_cell: int = 0
    max_reps_per_cell: int = 0
    expected_cells: int | None = None
    observed_cells: int | None = None
    empty_strata: list[str] = field(default_factory=list)
    low_confidence: bool = False


def normalize_grouping(value: Any) -> str:
    text = str(value or "cross").strip().lower()
    return _GROUP_ALIASES.get(text, text)


def normalize_resampling(value: Any) -> str:
    text = str(value or "hierarchical").strip().lower()
    return _RESAMPLE_ALIASES.get(text, text)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _finite_float(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def parse_records(raw_records: Any) -> tuple[list[Record], list[str]]:
    """Parse a list of record dictionaries.

    Returns records and non-fatal parse warnings.  A structurally ambiguous
    record is a fatal error because silently repairing it would corrupt the
    repeatability denominator.
    """

    if raw_records is None:
        return [], ["empty_batch"]
    if not isinstance(raw_records, list):
        raise ValueError("records must be a list")

    records: list[Record] = []
    warnings: list[str] = []
    seen: set[tuple[str, str, int]] = set()
    for index, item in enumerate(raw_records):
        if not isinstance(item, dict):
            raise ValueError(f"record {index} is not an object")
        operator = _text(item.get("operator", item.get("operator_id")))
        part = _text(item.get("part", item.get("part_id", item.get("workpiece"))))
        if not operator or not part:
            raise ValueError(f"record {index} is missing operator or part")
        try:
            replicate = int(item.get("replicate", item.get("repeat", item.get("rep"))))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"record {index} has an invalid replicate") from exc
        measurement = _finite_float(
            item.get("measurement", item.get("value", item.get("y"))),
            f"record {index} measurement",
        )
        weight = _finite_float(item.get("weight", 1.0), f"record {index} weight")
        if weight <= 0:
            raise ValueError(f"record {index} weight must be positive")
        key = (operator, part, replicate)
        if key in seen:
            raise ValueError(
                f"duplicate record for operator={operator}, part={part}, replicate={replicate}"
            )
        seen.add(key)
        records.append(Record(operator, part, replicate, measurement, weight))

    if not records:
        warnings.append("empty_batch")
    return records, warnings


def _expected_design(config: dict[str, Any]) -> tuple[list[str] | None, list[str] | None]:
    design = config.get("design")
    if not isinstance(design, dict):
        return None, None
    operators = design.get("operators")
    parts = design.get("parts")
    op_list = [_text(x) for x in operators] if isinstance(operators, list) else None
    part_list = [_text(x) for x in parts] if isinstance(parts, list) else None
    return op_list, part_list


def validate_records(
    records: Iterable[Record],
    config: dict[str, Any],
    parse_warnings: list[str] | None = None,
) -> Validation:
    """Validate hierarchy and design before estimation."""

    rows = list(records)
    warnings = list(parse_warnings or [])
    reasons: list[str] = []
    low_confidence = False

    if not rows:
        return Validation(False, ["empty_batch"], warnings)

    operators = sorted({r.operator for r in rows})
    parts = sorted({r.part for r in rows})
    cells = {(r.operator, r.part) for r in rows}
    reps_by_cell: dict[tuple[str, str], int] = {}
    for r in rows:
        reps_by_cell[(r.operator, r.part)] = reps_by_cell.get((r.operator, r.part), 0) + 1
    rep_counts = sorted(reps_by_cell.values())
    max_reps = rep_counts[-1]

    if len(operators) < 2:
        reasons.append("fewer_than_two_operators")
    if len(parts) < 2:
        reasons.append("fewer_than_two_parts")
    if max_reps < 2:
        reasons.append("no_within_cell_replication")

    if len(operators) == 1 and len(parts) == 1:
        reasons.append("single_operator_single_part")

    # A cell with only one observation does not contribute to repeatability.
    # A small number is allowed for unbalanced studies, but a dominant number
    # of such cells makes the ratio low-confidence.
    single_rep_cells = sum(1 for value in reps_by_cell.values() if value < 2)
    if single_rep_cells and single_rep_cells >= max(1, math.ceil(0.25 * len(cells))):
        low_confidence = True
        warnings.append("many_cells_without_replication")

    scheme = normalize_grouping(config.get("grouping_scheme", config.get("grouping")))
    if scheme not in GROUPING_SCHEMES:
        low_confidence = True
        warnings.append(f"unknown_grouping_scheme:{scheme}")

    expected_ops, expected_parts = _expected_design(config)
    empty_strata: list[str] = []
    expected_cells: int | None = None
    if expected_ops is not None or expected_parts is not None:
        op_list = expected_ops if expected_ops is not None else operators
        part_list = expected_parts if expected_parts is not None else parts
        expected_pairs = {(op, part) for op in op_list for part in part_list}
        expected_cells = len(expected_pairs)
        missing = expected_pairs - cells
        empty_strata = [f"{op}|{part}" for op, part in sorted(missing)]
        if missing:
            reasons.append("empty_stratum")
        extra = cells - expected_pairs
        if extra:
            warnings.append("records_outside_declared_design")
        missing_ops = sorted({op for op in op_list if op not in operators})
        missing_parts = sorted({part for part in part_list if part not in parts})
        if missing_ops:
            empty_strata.extend([f"operator:{op}" for op in missing_ops])
            reasons.append("empty_operator_stratum")
        if missing_parts:
            empty_strata.extend([f"part:{part}" for part in missing_parts])
            reasons.append("empty_part_stratum")

    # Cross grouping needs every declared operator-part cell to be populated.
    # In an undeclared design, the only meaningful empty-stratum check is the
    # operator and part stratification themselves, which are populated by
    # construction.
    if scheme == "cross" and expected_cells is None:
        if len(cells) < len(operators) * len(parts):
            reasons.append("empty_stratum")
            empty_strata.extend(
                f"{op}|{part}"
                for op in operators
                for part in parts
                if (op, part) not in cells
            )

    valid = not reasons
    return Validation(
        valid=valid,
        reasons=sorted(set(reasons)),
        warnings=warnings,
        n_operators=len(operators),
        n_parts=len(parts),
        n_cells=len(cells),
        n_replicates=len(rows),
        min_reps_per_cell=rep_counts[0],
        max_reps_per_cell=max_reps,
        expected_cells=expected_cells,
        observed_cells=len(cells),
        empty_strata=empty_strata,
        low_confidence=low_confidence,
    )


def config_defaults(config: dict[str, Any] | None) -> dict[str, Any]:
    cfg = dict(config or {})
    cfg["grouping_scheme"] = normalize_grouping(
        cfg.get("grouping_scheme", cfg.get("grouping", "cross"))
    )
    cfg["resample_scheme"] = normalize_resampling(
        cfg.get("resample_scheme", cfg.get("resample_mode", "hierarchical"))
    )
    cfg.setdefault("n_bootstrap", 400)
    cfg.setdefault("alpha", 0.05)
    cfg.setdefault("ci_expansion", 0.02)
    cfg.setdefault("max_repeatability", 0.55)
    cfg.setdefault("weight_expected_mean", 1.0)
    cfg.setdefault("min_ci_count", 200)
    return cfg


def as_float_list(values: Any, name: str) -> list[float]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError(f"{name} must be a list")
    return [_finite_float(value, name) for value in values]
