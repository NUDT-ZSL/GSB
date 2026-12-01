"""Configuration loading and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ErrorRecord, error
from .models import RunConfig


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def load_config(path: str | Path) -> tuple[RunConfig | None, list[ErrorRecord]]:
    errors: list[ErrorRecord] = []
    config_path = Path(path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return None, [
            error(
                "CONFIG_FILE_NOT_FOUND",
                "Configuration file does not exist.",
                field=str(config_path),
            )
        ]
    except json.JSONDecodeError as exc:
        return None, [
            error(
                "CONFIG_JSON_INVALID",
                "Configuration file is not valid JSON.",
                field=str(config_path),
                line=exc.lineno,
                column=exc.colno,
            )
        ]
    except OSError as exc:
        return None, [
            error(
                "CONFIG_READ_ERROR",
                "Configuration file could not be read.",
                field=str(config_path),
                reason=str(exc),
            )
        ]

    if not isinstance(raw, dict):
        return None, [
            error(
                "CONFIG_NOT_OBJECT",
                "Configuration root must be a JSON object.",
                field="$",
            )
        ]

    chunk_value = raw.get("chunk_sizes", raw.get("chunk_candidates"))
    chunk_sizes: list[int] = []
    if not isinstance(chunk_value, list):
        errors.append(
            error(
                "CHUNK_CANDIDATES_INVALID",
                "chunk_sizes must be a non-empty list of positive integers.",
                field="chunk_sizes",
            )
        )
    else:
        for index, value in enumerate(chunk_value):
            if _positive_int(value):
                chunk_sizes.append(value)
            else:
                errors.append(
                    error(
                        "CHUNK_CANDIDATE_INVALID",
                        "Chunk candidate must be a positive integer.",
                        field=f"chunk_sizes[{index}]",
                        value=value,
                    )
                )
        if not chunk_sizes:
            errors.append(
                error(
                    "CHUNK_CANDIDATES_EMPTY",
                    "No valid chunk candidate remains after validation.",
                    field="chunk_sizes",
                )
            )

    budget_value = raw.get("memory_budgets_bytes", raw.get("memory_budgets"))
    budgets: list[int] = []
    if not isinstance(budget_value, list):
        errors.append(
            error(
                "MEMORY_BUDGETS_INVALID",
                "memory_budgets_bytes must be a non-empty list of positive integers.",
                field="memory_budgets_bytes",
            )
        )
    else:
        for index, value in enumerate(budget_value):
            if _positive_int(value):
                budgets.append(value)
            else:
                errors.append(
                    error(
                        "MEMORY_BUDGET_INVALID",
                        "Memory budget must be a positive integer number of bytes.",
                        field=f"memory_budgets_bytes[{index}]",
                        value=value,
                    )
                )
        if not budgets:
            errors.append(
                error(
                    "MEMORY_BUDGETS_EMPTY",
                    "No valid memory budget remains after validation.",
                    field="memory_budgets_bytes",
                )
            )

    width = raw.get("segment_width")
    if not _positive_int(width):
        errors.append(
            error(
                "SEGMENT_WIDTH_INVALID",
                "segment_width must be a positive integer.",
                field="segment_width",
                value=width,
            )
        )
        width = None

    overhead = raw.get("fixed_overhead_bytes", 65536)
    if not _nonnegative_int(overhead):
        errors.append(
            error(
                "FIXED_OVERHEAD_INVALID",
                "fixed_overhead_bytes must be a non-negative integer.",
                field="fixed_overhead_bytes",
                value=overhead,
            )
        )
        overhead = None

    if not chunk_sizes or not budgets or width is None or overhead is None:
        return None, errors

    return (
        RunConfig(
            chunk_sizes=tuple(sorted(set(chunk_sizes))),
            memory_budgets_bytes=tuple(budgets),
            segment_width=width,
            fixed_overhead_bytes=overhead,
        ),
        errors,
    )
