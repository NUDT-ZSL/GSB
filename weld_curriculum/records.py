from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from .config import CLASS_NAMES, FEATURE_NAMES
from .errors import BusinessError


@dataclass
class SampleRecord:
    sample_id: str
    features: tuple[float, ...]
    label: str
    initial_loss: float
    confidence: float
    analytic_difficulty: float | None = None
    difficulty_score: float | None = None
    rank: int | None = None
    bucket: str | None = None
    truth_bucket: str | None = None

    def feature_dict(self) -> dict[str, float]:
        return {
            name: value for name, value in zip(FEATURE_NAMES, self.features, strict=True)
        }

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "sample_id": self.sample_id,
            "label": self.label,
            "initial_loss": self.initial_loss,
            "confidence": self.confidence,
            "analytic_difficulty": self.analytic_difficulty,
            "difficulty_score": self.difficulty_score,
            "rank": self.rank,
            "bucket": self.bucket,
            "truth_bucket": self.truth_bucket,
        }
        payload.update(self.feature_dict())
        return payload


@dataclass
class ValidationReport:
    valid_samples: list[SampleRecord] = field(default_factory=list)
    issues: list[BusinessError] = field(default_factory=list)

    @property
    def rejected_count(self) -> int:
        return len(self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid_sample_count": len(self.valid_samples),
            "rejected_count": self.rejected_count,
            "issues": [issue.to_dict() for issue in self.issues],
        }


def _finite(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def validate_sample_row(
    row: Mapping[str, Any],
    *,
    require_analytic_truth: bool = True,
) -> SampleRecord:
    sample_id_value = row.get("sample_id")
    sample_id = str(sample_id_value) if sample_id_value is not None else None
    if not sample_id:
        raise BusinessError(
            "E_SAMPLE_FIELD_MISSING",
            "sample_id",
            "sample_id is required",
            sample_id=sample_id,
        )

    missing_features = [name for name in FEATURE_NAMES if name not in row]
    if missing_features:
        raise BusinessError(
            "E_SAMPLE_FEATURE_DIM",
            missing_features[0],
            "weld feature dimension is missing",
            sample_id=sample_id,
            details={
                "missing": missing_features,
                "expected_features": list(FEATURE_NAMES),
            },
        )
    feature_values: list[float] = []
    for name in FEATURE_NAMES:
        value = row[name]
        if not _finite(value):
            raise BusinessError(
                "E_SAMPLE_FEATURE_NONFINITE",
                name,
                "weld feature must be a finite number",
                sample_id=sample_id,
                details={"value": value},
            )
        value = float(value)
        if not (0.0 <= value <= 1.0):
            raise BusinessError(
                "E_SAMPLE_FEATURE_RANGE",
                name,
                "normalized weld feature must be within [0, 1]",
                sample_id=sample_id,
                details={"value": value},
            )
        feature_values.append(value)

    label = row.get("label")
    if label not in CLASS_NAMES:
        raise BusinessError(
            "E_SAMPLE_LABEL_UNKNOWN",
            "label",
            "defect class label is not declared",
            sample_id=sample_id,
            details={"value": label, "allowed": list(CLASS_NAMES)},
        )

    initial_loss = row.get("initial_loss")
    if not _finite(initial_loss) or float(initial_loss) < 0.0:
        raise BusinessError(
            "E_SAMPLE_LOSS_RANGE",
            "initial_loss",
            "initial loss must be a finite non-negative number",
            sample_id=sample_id,
            details={"value": initial_loss},
        )

    confidence = row.get("confidence")
    if not _finite(confidence) or not (0.0 <= float(confidence) <= 1.0):
        raise BusinessError(
            "E_SAMPLE_CONFIDENCE_RANGE",
            "confidence",
            "confidence must be within [0, 1]",
            sample_id=sample_id,
            details={"value": confidence},
        )

    truth = row.get("analytic_difficulty")
    if truth is None:
        if require_analytic_truth:
            raise BusinessError(
                "E_SAMPLE_FIELD_MISSING",
                "analytic_difficulty",
                "analytic difficulty truth is required for boundary derivation",
                sample_id=sample_id,
            )
    elif not _finite(truth) or not (0.0 <= float(truth) <= 1.0):
        raise BusinessError(
            "E_SAMPLE_TRUTH_RANGE",
            "analytic_difficulty",
            "analytic difficulty truth must be within [0, 1]",
            sample_id=sample_id,
            details={"value": truth},
        )

    return SampleRecord(
        sample_id=sample_id,
        features=tuple(feature_values),
        label=str(label),
        initial_loss=float(initial_loss),
        confidence=float(confidence),
        analytic_difficulty=None if truth is None else float(truth),
    )


def validate_sample_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    require_analytic_truth: bool = True,
) -> ValidationReport:
    report = ValidationReport()
    seen_ids: set[str] = set()
    for row_index, row in enumerate(rows, start=1):
        try:
            sample = validate_sample_row(
                row, require_analytic_truth=require_analytic_truth
            )
        except BusinessError as issue:
            if issue.sample_id is None:
                issue.sample_id = f"row_index={row_index}"
            issue.details.setdefault("row_index", row_index)
            report.issues.append(issue)
            continue
        if sample.sample_id in seen_ids:
            report.issues.append(
                BusinessError(
                    "E_SAMPLE_DUPLICATE_ID",
                    "sample_id",
                    "duplicate sample_id was rejected",
                    sample_id=sample.sample_id,
                    details={"row_index": row_index},
                )
            )
            continue
        seen_ids.add(sample.sample_id)
        report.valid_samples.append(sample)
    return report


def attach_difficulty(record: SampleRecord, **values: Any) -> SampleRecord:
    return replace(record, **values)
