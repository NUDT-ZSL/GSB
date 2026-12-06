"""Conformer manifest loading."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .definitions import comparison_key, normalize_token


class SampleError(ValueError):
    """Raised when generated-conformer manifest data is malformed."""


@dataclass(frozen=True)
class ConformerSample:
    sample_id: str
    batch_id: str
    condition_text: str
    raw_backbone: str
    raw_psa: Any
    raw_mw: Any
    psa: float | None
    mw: float | None
    source_model: str
    raw_row: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    parse_errors: tuple[str, ...] = ()


def _first(row: Mapping[str, Any], names: tuple[str, ...], default: Any = None) -> Any:
    for name in names:
        if name in row and row[name] is not None and row[name] != "":
            return row[name]
    return default


def _parse_number(value: Any, field_name: str) -> tuple[float | None, str | None]:
    if value is None or value == "":
        return None, f"missing_{field_name}"
    if isinstance(value, bool):
        return None, f"invalid_{field_name}"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, f"invalid_{field_name}"
    if not math.isfinite(number):
        return None, f"invalid_{field_name}"
    return number, None


def _iter_payloads(path: Path) -> list[Mapping[str, Any]]:
    if not path.exists():
        raise SampleError(f"sample file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        rows: list[Mapping[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                try:
                    payload = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise SampleError(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
                if not isinstance(payload, Mapping):
                    raise SampleError(f"sample at {path}:{line_number} must be an object")
                rows.append(payload)
        return rows
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SampleError(f"invalid JSON in {path}: {exc}") from exc
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, Mapping):
        candidates = payload.get("samples", payload.get("conformers", payload.get("records")))
        if not isinstance(candidates, list):
            raise SampleError(
                f"{path} must contain a JSON array or a samples/conformers/records array"
            )
        rows = candidates
    else:
        raise SampleError(f"{path} must contain an array or object")
    result: list[Mapping[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise SampleError(f"sample #{index} in {path} must be an object")
        result.append(row)
    return result


def load_samples(
    path: str | Path,
    batch_id: str | None = None,
) -> tuple[str, list[ConformerSample]]:
    """Load a deterministic conformer manifest and resolve a single batch id."""

    sample_path = Path(path)
    rows = _iter_payloads(sample_path)
    if not rows:
        raise SampleError(f"sample file is empty: {sample_path}")
    fallback_batch_id = normalize_token(batch_id) or sample_path.stem
    row_batch_ids = {
        normalize_token(_first(row, ("batch_id", "generation_batch_id", "batch")))
        for row in rows
        if normalize_token(_first(row, ("batch_id", "generation_batch_id", "batch")))
    }
    if batch_id is None:
        if len(row_batch_ids) > 1:
            raise SampleError(
                "sample file contains multiple batch ids; use --batch-id or split the batches: "
                + ", ".join(sorted(row_batch_ids))
            )
        if row_batch_ids:
            fallback_batch_id = next(iter(row_batch_ids))
    resolved_batch_id = fallback_batch_id

    samples: list[ConformerSample] = []
    seen_ids: set[str] = set()
    for index, row in enumerate(rows, start=1):
        sample_id = normalize_token(
            _first(row, ("sample_id", "conformer_id", "id"))
        ) or f"{sample_path.stem}-{index:06d}"
        if comparison_key(sample_id) in seen_ids:
            raise SampleError(f"duplicate sample_id: {sample_id!r}")
        seen_ids.add(comparison_key(sample_id))

        condition_text = normalize_token(
            _first(row, ("condition_text", "prompt", "condition", "text"))
        )
        raw_backbone = normalize_token(
            _first(
                row,
                ("backbone_name", "scaffold", "scaffold_name", "backbone", "scaffold_raw"),
            )
        )
        raw_psa = _first(row, ("psa", "psa_value", "polar_surface_area"))
        raw_mw = _first(row, ("mw", "molecular_weight", "mol_weight"))
        psa, psa_error = _parse_number(raw_psa, "psa")
        mw, mw_error = _parse_number(raw_mw, "mw")
        errors = tuple(item for item in (psa_error, mw_error) if item)
        source_model = normalize_token(
            _first(row, ("source_model", "model_id", "generator_model"))
        )
        samples.append(
            ConformerSample(
                sample_id=sample_id,
                batch_id=resolved_batch_id,
                condition_text=condition_text,
                raw_backbone=raw_backbone,
                raw_psa=raw_psa,
                raw_mw=raw_mw,
                psa=psa,
                mw=mw,
                source_model=source_model,
                raw_row=row,
                parse_errors=errors,
            )
        )
    return resolved_batch_id, samples
