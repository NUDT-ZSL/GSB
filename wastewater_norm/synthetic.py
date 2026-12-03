"""Deterministic synthetic wastewater process matrices."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError


@dataclass
class SyntheticCase:
    name: str
    matrix: np.ndarray
    gamma: np.ndarray
    beta: np.ndarray
    metadata: dict[str, Any]


def _config_error(message: str, *, field: str | None = None, detail: Any = None):
    return BusinessError(
        code="E_CONFIG",
        message=message,
        field=field,
        detail=detail,
    )


def _require_int(case: dict[str, Any], key: str, minimum: int) -> int:
    value = case.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _config_error(
            f"case field {key} must be an integer >= {minimum}",
            field=key,
            detail={"value": value},
        )
    return value


def _case_seed(case: dict[str, Any], index: int, global_seed: int) -> int:
    value = case.get("seed")
    if value is None:
        return global_seed + 1009 * index
    if isinstance(value, bool) or not isinstance(value, int):
        raise _config_error(
            "case seed must be an integer", field="seed", detail={"value": value}
        )
    return value


def generate_case(
    case: dict[str, Any],
    layernorm: dict[str, Any],
    *,
    index: int = 0,
    global_seed: int = 0,
) -> SyntheticCase:
    """Create one deterministic case from generator parameters."""

    name = str(case.get("name", f"case_{index}"))
    rows = _require_int(case, "batch_size", 1)
    features = _require_int(case, "feature_length", 1)
    seed = _case_seed(case, index, global_seed)

    log10_min = float(case.get("log10_scale_min", -2.0))
    log10_max = float(case.get("log10_scale_max", 3.6))
    if log10_min > log10_max:
        raise _config_error(
            "log10_scale_min must not exceed log10_scale_max", field="log10_scale_min"
        )
    center_min = float(case.get("center_min", 0.3))
    center_max = float(case.get("center_max", 1.6))
    if center_min > center_max:
        raise _config_error(
            "center_min must not exceed center_max", field="center_min"
        )
    noise_fraction = float(case.get("noise_fraction", 0.08))
    row_gain_sigma = float(case.get("row_gain_sigma", 0.015))
    if noise_fraction < 0 or row_gain_sigma < 0:
        raise _config_error("noise parameters must be non-negative")

    rng = np.random.default_rng(seed)
    feature_scale = np.power(
        10.0, rng.uniform(log10_min, log10_max, size=features)
    )
    feature_center = rng.uniform(center_min, center_max, size=features) * feature_scale
    noise = rng.normal(0.0, noise_fraction, size=(rows, features)) * feature_scale
    row_gain = (1.0 + rng.normal(0.0, row_gain_sigma, size=(rows, 1))).clip(
        min=0.5, max=1.5
    )
    matrix = (feature_center[None, :] + noise) * row_gain

    equal_rows = case.get("equal_rows", [])
    if not isinstance(equal_rows, list):
        raise _config_error("equal_rows must be a list", field="equal_rows")
    applied_equal_rows: list[dict[str, Any]] = []
    for item in equal_rows:
        if isinstance(item, int) and not isinstance(item, bool):
            row = item
            value = float(case.get("equal_value", 0.0))
        elif isinstance(item, dict):
            row = item.get("row")
            value = float(item.get("value", 0.0))
        else:
            raise _config_error(
                "each equal_rows entry must be a row index or an object",
                field="equal_rows",
            )
        if not isinstance(row, int) or isinstance(row, bool) or not (0 <= row < rows):
            raise _config_error(
                f"equal row index {row!r} is outside [0, {rows})",
                field="equal_rows",
                detail={"row": row},
            )
        matrix[row, :] = value
        applied_equal_rows.append({"row": row, "value": value})

    spikes = case.get("spikes", [])
    if not isinstance(spikes, list):
        raise _config_error("spikes must be a list", field="spikes")
    applied_spikes: list[dict[str, Any]] = []
    for item in spikes:
        if not isinstance(item, dict):
            raise _config_error(
                "each spike must be an object with row, feature and value",
                field="spikes",
            )
        row = item.get("row")
        feature = item.get("feature")
        value = item.get("value")
        finite_value = (
            isinstance(value, (int, float, np.integer, np.floating))
            and not isinstance(value, bool)
            and np.isfinite(float(value))
        )
        if (
            not isinstance(row, int)
            or isinstance(row, bool)
            or not (0 <= row < rows)
            or not isinstance(feature, int)
            or isinstance(feature, bool)
            or not (0 <= feature < features)
            or not finite_value
        ):
            raise _config_error(
                "spike coordinates or value are invalid",
                field="spikes",
                detail={"row": row, "feature": feature, "value": value},
            )
        matrix[row, feature] = float(value)
        applied_spikes.append(
            {"row": row, "feature": feature, "value": float(value)}
        )

    tail_row = case.get("tail_row")
    if tail_row is not None and (
        not isinstance(tail_row, int) or isinstance(tail_row, bool) or not (0 <= tail_row < rows)
    ):
        raise _config_error(
            "tail_row must be a valid row index",
            field="tail_row",
            detail={"value": tail_row},
        )
    if tail_row is None:
        tail_row = rows - 1

    gamma_seed = int(layernorm.get("gamma_seed", 7001)) + seed
    beta_seed = int(layernorm.get("beta_seed", 7002)) + seed
    gamma_min = float(layernorm.get("gamma_min", 0.7))
    gamma_max = float(layernorm.get("gamma_max", 1.3))
    beta_scale = float(layernorm.get("beta_scale", 0.15))
    if gamma_min > gamma_max or beta_scale < 0:
        raise _config_error("LayerNorm generator parameters are invalid")
    gamma_rng = np.random.default_rng(gamma_seed)
    beta_rng = np.random.default_rng(beta_seed)
    gamma = gamma_rng.uniform(gamma_min, gamma_max, size=features)
    beta = beta_rng.normal(0.0, beta_scale, size=features)

    if not np.all(np.isfinite(matrix)):
        raise _config_error("generated matrix contains non-finite values")

    metadata = {
        "name": name,
        "shape": [rows, features],
        "seed": seed,
        "generator": {
            "log10_scale_min": log10_min,
            "log10_scale_max": log10_max,
            "center_min": center_min,
            "center_max": center_max,
            "noise_fraction": noise_fraction,
            "row_gain_sigma": row_gain_sigma,
            "tail_row": tail_row,
        },
        "spikes": applied_spikes,
        "equal_rows": applied_equal_rows,
        "layernorm_generator": {
            "gamma_seed": gamma_seed,
            "beta_seed": beta_seed,
            "gamma_min": gamma_min,
            "gamma_max": gamma_max,
            "beta_scale": beta_scale,
        },
    }
    return SyntheticCase(
        name=name,
        matrix=np.asarray(matrix, dtype=np.float64),
        gamma=np.asarray(gamma, dtype=np.float64),
        beta=np.asarray(beta, dtype=np.float64),
        metadata=metadata,
    )


def load_config(path: str | Path) -> dict[str, Any]:
    import json

    config_path = Path(path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            config = json.load(handle)
    except OSError as exc:
        raise _config_error(f"cannot read config {config_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise _config_error(f"invalid JSON in {config_path}: {exc}") from exc

    if not isinstance(config, dict):
        raise _config_error("config root must be a JSON object")
    cases = config.get("cases")
    if not isinstance(cases, list) or not cases:
        raise _config_error("config must contain a non-empty cases list", field="cases")
    seen_names: set[str] = set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise _config_error(
                f"case {index} must be an object", field="cases", detail={"index": index}
            )
        case_name = str(case.get("name", f"case_{index}"))
        if case_name in seen_names:
            raise _config_error(
                f"duplicate case name {case_name!r}", field="name", detail={"index": index}
            )
        seen_names.add(case_name)
    return config


def generate_cases(
    config: dict[str, Any], selected_names: list[str] | None = None
) -> list[SyntheticCase]:
    layernorm = config.get("layernorm", {})
    if not isinstance(layernorm, dict):
        raise _config_error("layernorm config must be an object", field="layernorm")
    global_seed = int(config.get("seed", 0))
    all_cases = config.get("cases", [])
    available = {
        str(case.get("name", f"case_{index}")) for index, case in enumerate(all_cases)
    }
    if selected_names and "all" not in selected_names:
        missing = sorted(set(selected_names) - available)
        if missing:
            raise _config_error(
                f"unknown case(s): {missing}", field="case", detail={"available": sorted(available)}
            )
    result: list[SyntheticCase] = []
    for index, case in enumerate(all_cases):
        name = str(case.get("name", f"case_{index}"))
        if selected_names and "all" not in selected_names and name not in selected_names:
            continue
        result.append(
            generate_case(case, layernorm, index=index, global_seed=global_seed)
        )
    return result
