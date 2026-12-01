"""Operation-instruction SFT sample loading, validation, and deterministic batching."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .utils import relative_path, sha256_json


@dataclass(frozen=True)
class Step:
    step_id: int
    text: str
    omission_label: int
    source_position: int


@dataclass(frozen=True)
class Sample:
    sample_id: str
    steps: tuple[Step, ...]
    declared_length: int | None
    source_file: str
    split: str

    @property
    def length(self) -> int:
        return len(self.steps)

    def canonical(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "length": self.length,
            "source_file": self.source_file,
            "split": self.split,
            "steps": [
                {
                    "step_id": step.step_id,
                    "text": step.text,
                    "omission_label": step.omission_label,
                }
                for step in self.steps
            ],
        }


@dataclass(frozen=True)
class RejectedSample:
    source_file: str
    sample_id: str | None
    reason_codes: tuple[str, ...]
    detail: str

    def canonical(self) -> dict[str, Any]:
        return {
            "source_file": self.source_file,
            "sample_id": self.sample_id,
            "reason_codes": list(self.reason_codes),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class LoadResult:
    accepted: tuple[Sample, ...]
    rejected: tuple[RejectedSample, ...]
    warnings: tuple[dict[str, Any], ...]
    source_files: tuple[str, ...]
    digest: str

    @property
    def has_e_sample(self) -> bool:
        return bool(self.rejected)


@dataclass(frozen=True)
class Batch:
    epoch: int
    batch_index: int
    zero_based_indices: tuple[int, ...]
    sample_ids: tuple[str, ...]

    def canonical(self) -> dict[str, Any]:
        return {
            "epoch": self.epoch,
            "batch_index": self.batch_index,
            "zero_based_indices": list(self.zero_based_indices),
            "sample_ids": list(self.sample_ids),
        }


@dataclass(frozen=True)
class BatchPlan:
    seed: int
    batch_size: int
    epochs: int
    drop_last: bool
    batches: tuple[Batch, ...]
    digest: str

    def canonical(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "batch_size": self.batch_size,
            "epochs": self.epochs,
            "drop_last": self.drop_last,
            "batches": [batch.canonical() for batch in self.batches],
            "digest": self.digest,
        }


def _source_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (
            path
            for path in directory.rglob("*")
            if path.is_file() and path.suffix.lower() in {".json", ".jsonl"}
        ),
        key=lambda item: item.relative_to(directory).as_posix(),
    )


def _expand_json_payload(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("samples"), list):
            return list(payload["samples"])
        return [payload]
    return [payload]


def _records_from_file(path: Path) -> tuple[list[Any], str | None]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [], f"READ_ERROR:{exc.__class__.__name__}"
    if path.suffix.lower() == ".jsonl":
        records: list[Any] = []
        try:
            for line in text.splitlines():
                if line.strip():
                    records.append(json.loads(line))
        except ValueError:
            return [], "INVALID_JSON"
        return records, None
    try:
        return _expand_json_payload(json.loads(text)), None
    except ValueError:
        return [], "INVALID_JSON"


def _pick(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _as_id(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _as_step_id(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if float(value) != float(number):
        return None
    return number


def _label_value(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not number.is_integer() or number not in (0.0, 1.0):
        return None
    return int(number)


def _normalise_steps(record: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    reasons: list[str] = []
    raw_steps = record.get("steps")

    if isinstance(raw_steps, list) and raw_steps:
        normalised: list[dict[str, Any]] = []
        labels = record.get("omission_labels", record.get("labels"))
        for index, item in enumerate(raw_steps):
            if isinstance(item, dict):
                normalised.append(
                    {
                        "step_id": _pick(item, ("step_id", "step_no", "id", "编号")),
                        "text": _pick(item, ("text", "step_text", "content", "说明")),
                        "label": _pick(
                            item,
                            ("omission_label", "omitted", "label", "遗漏标签"),
                        ),
                    }
                )
            else:
                normalised.append(
                    {
                        "step_id": index + 1,
                        "text": item,
                        "label": (
                            labels[index]
                            if isinstance(labels, list) and index < len(labels)
                            else None
                        ),
                    }
                )
        return normalised, reasons

    step_texts = record.get("step_texts")
    step_ids = record.get("step_ids", record.get("step_numbers"))
    labels = record.get(
        "omission_labels",
        record.get("step_labels", record.get("labels")),
    )
    if isinstance(step_texts, list):
        normalised = []
        for index, text in enumerate(step_texts):
            normalised.append(
                {
                    "step_id": (
                        step_ids[index]
                        if isinstance(step_ids, list) and index < len(step_ids)
                        else index + 1
                    ),
                    "text": text,
                    "label": (
                        labels[index]
                        if isinstance(labels, list) and index < len(labels)
                        else None
                    ),
                }
            )
        return normalised, reasons

    scalar_text = record.get("text", record.get("step_text"))
    scalar_label = record.get("omission_label", record.get("label"))
    if scalar_text is not None:
        return [
            {
                "step_id": record.get("step_id", 1),
                "text": scalar_text,
                "label": scalar_label,
            }
        ], reasons

    reasons.append("MISSING_STEPS")
    return [], reasons


def _parse_sample(
    record: Any, source_file: str, split: str, declared_index: int
) -> tuple[Sample | None, RejectedSample | None, dict[str, Any] | None]:
    if not isinstance(record, dict):
        rejected = RejectedSample(
            source_file,
            None,
            ("SAMPLE_NOT_OBJECT",),
            f"record {declared_index} is not an object",
        )
        return None, rejected, None

    sample_id = _as_id(_pick(record, ("sample_id", "id", "编号")))
    raw_steps, reasons = _normalise_steps(record)
    if sample_id is None:
        reasons.append("MISSING_SAMPLE_ID")
    if not raw_steps and "MISSING_STEPS" not in reasons:
        reasons.append("EMPTY_STEPS")

    parsed_steps: list[Step] = []
    missing_label = False
    invalid_label = False
    nonpositive_step_id = False
    missing_text = False
    for position, item in enumerate(raw_steps):
        step_id = _as_step_id(item.get("step_id"))
        if step_id is None or step_id <= 0:
            nonpositive_step_id = True
        label = _label_value(item.get("label"))
        if item.get("label") is None:
            missing_label = True
        elif label is None:
            invalid_label = True
        text_value = item.get("text")
        if text_value is None or not str(text_value).strip():
            missing_text = True
        parsed_steps.append(
            Step(
                step_id=step_id if step_id is not None else 0,
                text=str(text_value).strip() if text_value is not None else "",
                omission_label=label if label is not None else 0,
                source_position=position,
            )
        )

    if missing_label:
        reasons.append("MISSING_OMISSION_LABEL")
    if invalid_label:
        reasons.append("INVALID_OMISSION_LABEL")
    if nonpositive_step_id:
        reasons.append("NONPOSITIVE_STEP_ID")
    if missing_text:
        reasons.append("MISSING_STEP_TEXT")

    declared_length: int | None = None
    raw_length = _pick(record, ("length", "sample_length", "n_steps", "样本长度"))
    warning = None
    if raw_length is not None:
        maybe_length = _as_step_id(raw_length)
        if maybe_length is None or maybe_length < 0:
            reasons.append("INVALID_LENGTH")
        else:
            declared_length = maybe_length
            if declared_length != len(parsed_steps):
                warning = {
                    "source_file": source_file,
                    "sample_id": sample_id,
                    "code": "W_LENGTH_MISMATCH",
                    "declared_length": declared_length,
                    "actual_length": len(parsed_steps),
                }
    else:
        warning = {
            "source_file": source_file,
            "sample_id": sample_id,
            "code": "W_LENGTH_MISSING",
            "declared_length": None,
            "actual_length": len(parsed_steps),
        }

    if reasons:
        rejected = RejectedSample(
            source_file=source_file,
            sample_id=sample_id,
            reason_codes=tuple(dict.fromkeys(reasons)),
            detail=(
                f"index={declared_index}; steps={len(raw_steps)}; "
                f"length={declared_length}"
            ),
        )
        return None, rejected, warning

    assert sample_id is not None
    sample = Sample(
        sample_id=sample_id,
        steps=tuple(parsed_steps),
        declared_length=declared_length,
        source_file=source_file,
        split=split,
    )
    return sample, None, warning


def load_sample_directory(directory: Path, split: str) -> LoadResult:
    directory = directory.resolve()
    files = _source_files(directory)
    accepted: list[Sample] = []
    rejected: list[RejectedSample] = []
    warnings: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if not directory.is_dir():
        rejected.append(
            RejectedSample(
                source_file="<directory>",
                sample_id=None,
                reason_codes=("SAMPLE_DIRECTORY_NOT_FOUND",),
                detail=str(directory),
            )
        )

    for path in files:
        source = relative_path(path, directory)
        records, error = _records_from_file(path)
        if error:
            rejected.append(
                RejectedSample(
                    source_file=source,
                    sample_id=None,
                    reason_codes=(error,),
                    detail=f"cannot parse {path.name}",
                )
            )
            continue
        for index, record in enumerate(records):
            sample, rejection, warning = _parse_sample(record, source, split, index)
            if warning is not None:
                warnings.append(warning)
            if rejection is not None:
                rejected.append(rejection)
                continue
            assert sample is not None
            if sample.sample_id in seen_ids:
                rejected.append(
                    RejectedSample(
                        source_file=source,
                        sample_id=sample.sample_id,
                        reason_codes=("DUPLICATE_SAMPLE_ID",),
                        detail=f"index={index}",
                    )
                )
                continue
            seen_ids.add(sample.sample_id)
            accepted.append(sample)

    accepted.sort(key=lambda item: (item.source_file, item.sample_id))
    digest = sha256_json([sample.canonical() for sample in accepted])
    return LoadResult(
        accepted=tuple(accepted),
        rejected=tuple(rejected),
        warnings=tuple(warnings),
        source_files=tuple(relative_path(path, directory) for path in files),
        digest=digest,
    )


def build_batch_plan(
    samples: list[Sample] | tuple[Sample, ...],
    *,
    seed: int,
    batch_size: int,
    epochs: int,
    drop_last: bool,
) -> BatchPlan:
    if not samples:
        return BatchPlan(seed, batch_size, epochs, drop_last, (), sha256_json([]))
    rng = random.Random(seed)
    indices = list(range(len(samples)))
    batches: list[Batch] = []
    for epoch in range(1, epochs + 1):
        rng.shuffle(indices)
        for start in range(0, len(indices), batch_size):
            selected = indices[start : start + batch_size]
            if len(selected) < batch_size and drop_last:
                continue
            batches.append(
                Batch(
                    epoch=epoch,
                    batch_index=len(
                        [batch for batch in batches if batch.epoch == epoch]
                    )
                    + 1,
                    zero_based_indices=tuple(selected),
                    sample_ids=tuple(samples[index].sample_id for index in selected),
                )
            )
    digest = hashlib.sha256(
        sha256_json([batch.canonical() for batch in batches]).encode("ascii")
    ).hexdigest()
    return BatchPlan(
        seed=seed,
        batch_size=batch_size,
        epochs=epochs,
        drop_last=drop_last,
        batches=tuple(batches),
        digest=digest,
    )
