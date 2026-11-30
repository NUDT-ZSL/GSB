"""Configuration/data loading and strict validation."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any, Sequence

from .errors import OperatorError
from .quantization import normalize_precision


@dataclass(frozen=True)
class RunConfig:
    k: int
    p: float
    block_sizes: tuple[int, ...]
    seed: int
    precision: str
    tolerance: float


@dataclass(frozen=True)
class InputStep:
    step_id: int
    values: tuple[float, ...]

    @property
    def vocab_size(self) -> int:
        return len(self.values)


def _is_json_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _read_json(path: Path, kind: str) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OperatorError(
            f"E_{kind.upper()}_IO",
            f"cannot read {kind} file: {exc}",
            str(path),
            path=str(path),
        ) from exc
    try:
        return json.loads(text, parse_constant=lambda value: float(value))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise OperatorError(
            f"E_{kind.upper()}_PARSE",
            f"invalid JSON in {kind} file: {exc}",
            str(path),
            path=str(path),
        ) from exc


def _require_mapping(value: object, location: str, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OperatorError(code, "expected a JSON object", location)
    return value


def _require_int(value: object, location: str, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise OperatorError(code, "expected an integer", location, value=value)
    return int(value)


def _require_number(value: object, location: str, code: str) -> float:
    if not _is_json_number(value):
        raise OperatorError(code, "expected a finite number", location, value=value)
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise OperatorError(
            code, "number is outside the representable range", location, value=value
        ) from exc
    if not math.isfinite(number):
        raise OperatorError(code, "expected a finite number", location, value=value)
    return number


def parse_config(raw: object) -> RunConfig:
    config = _require_mapping(raw, "config", "E_CONFIG_SCHEMA")

    k_value = config.get("k", config.get("top_k"))
    if k_value is None:
        raise OperatorError("E_CONFIG_SCHEMA", "missing required field 'k'", "config.k")
    k = _require_int(k_value, "config.k", "E_TOPK_K_OUT_OF_RANGE")
    if k <= 0:
        raise OperatorError(
            "E_TOPK_K_OUT_OF_RANGE",
            "k must be a positive integer",
            "config.k",
            k=k,
        )

    p_value = config.get("p", config.get("nucleus_p"))
    if p_value is None:
        raise OperatorError("E_CONFIG_SCHEMA", "missing required field 'p'", "config.p")
    p = _require_number(p_value, "config.p", "E_NUCLEUS_P_OUT_OF_RANGE")
    if not (0.0 < p <= 1.0):
        raise OperatorError(
            "E_NUCLEUS_P_OUT_OF_RANGE",
            "p must satisfy 0 < p <= 1",
            "config.p",
            p=p,
        )

    if "block_sizes" in config:
        raw_block_sizes = config["block_sizes"]
        if not isinstance(raw_block_sizes, list) or not raw_block_sizes:
            raise OperatorError(
                "E_BLOCK_SIZE_INVALID",
                "block_sizes must be a non-empty array",
                "config.block_sizes",
            )
        block_sizes_list = raw_block_sizes
        block_location = "config.block_sizes"
        block_is_array = True
    elif "block_size" in config:
        block_sizes_list = [config["block_size"]]
        block_location = "config.block_size"
        block_is_array = False
    elif "chunk_sizes" in config:
        raw_block_sizes = config["chunk_sizes"]
        if not isinstance(raw_block_sizes, list) or not raw_block_sizes:
            raise OperatorError(
                "E_BLOCK_SIZE_INVALID",
                "chunk_sizes must be a non-empty array",
                "config.chunk_sizes",
            )
        block_sizes_list = raw_block_sizes
        block_location = "config.chunk_sizes"
        block_is_array = True
    elif "chunk_size" in config:
        block_sizes_list = [config["chunk_size"]]
        block_location = "config.chunk_size"
        block_is_array = False
    else:
        raise OperatorError(
            "E_CONFIG_SCHEMA",
            "missing required field 'block_sizes' or 'block_size'",
            "config.block_sizes",
        )

    block_sizes: list[int] = []
    for index, raw_size in enumerate(block_sizes_list):
        location = (
            f"{block_location}[{index}]"
            if block_is_array
            else block_location
        )
        size = _require_int(raw_size, location, "E_BLOCK_SIZE_INVALID")
        if size <= 0:
            raise OperatorError(
                "E_BLOCK_SIZE_INVALID",
                "block size must be a positive integer",
                location,
                block_size=size,
            )
        block_sizes.append(size)

    if "seed" not in config:
        raise OperatorError("E_CONFIG_SCHEMA", "missing required field 'seed'", "config.seed")
    seed = _require_int(config["seed"], "config.seed", "E_SEED_INVALID")
    if seed < 0 or seed >= 2**64:
        raise OperatorError(
            "E_SEED_INVALID",
            "seed must be in [0, 2**64)",
            "config.seed",
            seed=seed,
        )

    precision_raw = config.get("precision", "fp32")
    if not isinstance(precision_raw, str):
        raise OperatorError(
            "E_PRECISION_INVALID",
            "precision must be one of fp32, fp16, bf16",
            "config.precision",
            value=precision_raw,
        )
    try:
        precision = normalize_precision(precision_raw)
    except ValueError as exc:
        raise OperatorError(
            "E_PRECISION_INVALID",
            str(exc),
            "config.precision",
            value=precision_raw,
        ) from exc

    tolerance = _require_number(
        config.get("tolerance", 1e-9),
        "config.tolerance",
        "E_TOLERANCE_INVALID",
    )
    if tolerance <= 0.0:
        raise OperatorError(
            "E_TOLERANCE_INVALID",
            "tolerance must be positive",
            "config.tolerance",
            tolerance=tolerance,
        )

    return RunConfig(
        k=k,
        p=p,
        block_sizes=tuple(block_sizes),
        seed=seed,
        precision=precision,
        tolerance=tolerance,
    )


def parse_data(raw: object) -> list[InputStep]:
    if isinstance(raw, list):
        if raw and all(_is_json_number(value) for value in raw):
            raw_steps = [{"logits": raw}]
        else:
            raw_steps = raw
    elif isinstance(raw, dict) and "steps" in raw:
        raw_steps = raw["steps"]
    elif isinstance(raw, dict) and "logits" in raw:
        raw_steps = [raw]
    elif isinstance(raw, dict) and "samples" in raw:
        raw_steps = raw["samples"]
    else:
        raise OperatorError(
            "E_DATA_SCHEMA",
            "data must be an array of steps or an object containing 'steps'",
            "data",
        )
    if not isinstance(raw_steps, list) or not raw_steps:
        raise OperatorError(
            "E_DATA_SCHEMA",
            "steps must be a non-empty array",
            "data.steps",
        )

    steps: list[InputStep] = []
    seen_step_ids: set[int] = set()
    for step_index, raw_step in enumerate(raw_steps):
        step_location = f"data.steps[{step_index}]"
        if isinstance(raw_step, dict):
            if "logits" not in raw_step:
                raise OperatorError(
                    "E_DATA_SCHEMA",
                    "step is missing 'logits'",
                    f"{step_location}.logits",
                )
            raw_logits = raw_step["logits"]
            raw_step_id = raw_step.get("step_id", raw_step.get("step", step_index))
            step_id = _require_int(
                raw_step_id, f"{step_location}.step_id", "E_DATA_SCHEMA"
            )
            if step_id < 0:
                raise OperatorError(
                    "E_DATA_SCHEMA",
                    "step_id must be non-negative",
                    f"{step_location}.step_id",
                    step_id=step_id,
                )
        elif isinstance(raw_step, list):
            raw_logits = raw_step
            step_id = step_index
        else:
            raise OperatorError(
                "E_DATA_SCHEMA",
                "each step must be an object with logits or a logits array",
                step_location,
            )
        if step_id in seen_step_ids:
            raise OperatorError(
                "E_DATA_SCHEMA",
                "step_id values must be unique",
                f"{step_location}.step_id",
                step_id=step_id,
            )
        seen_step_ids.add(step_id)

        if not isinstance(raw_logits, list) or not raw_logits:
            raise OperatorError(
                "E_DATA_SCHEMA",
                "logits must be a non-empty array",
                f"{step_location}.logits",
            )
        values: list[float] = []
        for logit_index, raw_logit in enumerate(raw_logits):
            if not _is_json_number(raw_logit):
                raise OperatorError(
                    "E_DATA_SCHEMA",
                    "logit must be a finite number",
                    f"{step_location}.logits[{logit_index}]",
                    value=raw_logit,
                )
            try:
                logit = float(raw_logit)
            except (OverflowError, ValueError) as exc:
                raise OperatorError(
                    "E_LOGITS_NON_FINITE",
                    "logit is outside the representable range",
                    f"{step_location}.logits[{logit_index}]",
                ) from exc
            if not math.isfinite(logit):
                raise OperatorError(
                    "E_LOGITS_NON_FINITE",
                    "logit must be finite (NaN and Inf are rejected)",
                    f"{step_location}.logits[{logit_index}]",
                    value=str(raw_logit),
                )
            values.append(logit)

        steps.append(InputStep(step_id=step_id, values=tuple(values)))
    return steps


def validate_config_against_data(config: RunConfig, steps: Sequence[InputStep]) -> None:
    if config.k > max(step.vocab_size for step in steps):
        for step_index, step in enumerate(steps):
            if config.k > step.vocab_size:
                raise OperatorError(
                    "E_TOPK_K_OUT_OF_RANGE",
                    "k must not exceed the vocabulary size",
                    f"data.steps[{step_index}].logits",
                    k=config.k,
                    vocab_size=step.vocab_size,
                    step_id=step.step_id,
                )


def load_inputs(
    config_path: str | Path,
    data_path: str | Path | None = None,
) -> tuple[RunConfig, list[InputStep]]:
    config_file = Path(config_path).expanduser().resolve()
    raw_config = _read_json(config_file, "config")
    config = parse_config(raw_config)
    config_mapping = _require_mapping(raw_config, "config", "E_CONFIG_SCHEMA")

    if data_path is not None:
        data_file = Path(data_path).expanduser().resolve()
        raw_data = _read_json(data_file, "data")
    elif isinstance(config_mapping.get("data_file"), str):
        data_file = (config_file.parent / config_mapping["data_file"]).resolve()
        raw_data = _read_json(data_file, "data")
    elif "steps" in config_mapping or "logits" in config_mapping or "samples" in config_mapping:
        raw_data = config_mapping
    else:
        raise OperatorError(
            "E_DATA_SCHEMA",
            "no data source: provide --data, config.data_file, or inline steps",
            "config.data_file",
        )

    steps = parse_data(raw_data)
    validate_config_against_data(config, steps)
    return config, steps
