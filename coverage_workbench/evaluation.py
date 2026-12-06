"""Assign conformers to layers and compute coverage statistics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .definitions import LayerDefinitions, ReferenceCell
from .samples import ConformerSample

LayerKey = tuple[str, str, str]


@dataclass(frozen=True)
class SampleAssignment:
    sample: ConformerSample
    key: LayerKey | None
    reason_codes: tuple[str, ...]
    reason_text: str

    @property
    def is_layerable(self) -> bool:
        return self.key is not None

    def to_dict(self, definitions: LayerDefinitions) -> dict[str, Any]:
        backbone = "" if self.key is None else self.key[0]
        psa_interval = "" if self.key is None else self.key[1]
        mw_interval = "" if self.key is None else self.key[2]
        return {
            "sample_id": self.sample.sample_id,
            "batch_id": self.sample.batch_id,
            "layerable": self.key is not None,
            "backbone": backbone,
            "backbone_label": definitions.backbone(backbone).label if backbone else "",
            "psa_interval": psa_interval,
            "psa_label": (
                definitions.psa_interval(psa_interval).label if psa_interval else ""
            ),
            "mw_interval": mw_interval,
            "mw_label": definitions.mw_interval(mw_interval).label if mw_interval else "",
            "condition_text": self.sample.condition_text,
            "scaffold_raw": self.sample.raw_backbone,
            "psa": self.sample.psa,
            "psa_raw": self.sample.raw_psa,
            "mw": self.sample.mw,
            "mw_raw": self.sample.raw_mw,
            "source_model": self.sample.source_model,
            "reason_codes": list(self.reason_codes),
            "reason_text": self.reason_text,
            "raw_metadata_json": self.sample.raw_row,
        }


def assign_sample(definitions: LayerDefinitions, sample: ConformerSample) -> SampleAssignment:
    """Map one sample to exactly one valid layer, or expose every failure reason."""

    reasons: list[str] = []
    details: list[str] = []
    backbone = definitions.resolve_backbone(sample.raw_backbone)
    if not sample.raw_backbone:
        reasons.append("missing_backbone")
        details.append("骨架名缺失")
    elif backbone is None:
        reasons.append("unknown_backbone")
        details.append(f"骨架名 {sample.raw_backbone!r} 不在约定名单")

    for field_name, value, missing_code, invalid_code in (
        ("PSA", sample.psa, "missing_psa", "invalid_psa"),
        ("MW", sample.mw, "missing_mw", "invalid_mw"),
    ):
        if missing_code in sample.parse_errors:
            reasons.append(missing_code)
            details.append(f"{field_name} 缺失")
        elif invalid_code in sample.parse_errors:
            reasons.append(invalid_code)
            details.append(f"{field_name} 不是有限数值")

    psa_interval = definitions.resolve_psa(sample.psa) if sample.psa is not None else None
    mw_interval = definitions.resolve_mw(sample.mw) if sample.mw is not None else None
    if sample.psa is not None and psa_interval is None:
        reasons.append("psa_out_of_range")
        details.append(f"PSA={sample.psa:g} 不在任何约定区间")
    if sample.mw is not None and mw_interval is None:
        reasons.append("mw_out_of_range")
        details.append(f"MW={sample.mw:g} 不在任何约定区间")

    if reasons:
        return SampleAssignment(
            sample=sample,
            key=None,
            reason_codes=tuple(reasons),
            reason_text="；".join(details),
        )
    assert backbone is not None and psa_interval is not None and mw_interval is not None
    return SampleAssignment(
        sample=sample,
        key=(backbone.canonical, psa_interval.interval_id, mw_interval.interval_id),
        reason_codes=(),
        reason_text="",
    )


def _coverage_score(
    actual_count: float,
    expected_count: float,
    expected_share: float,
    smoothing_alpha: float,
) -> tuple[float | None, float | None]:
    """Return (capped coverage score, uncapped actual/expected-style ratio).

    The pseudo-count is alpha * expected_share rather than a flat alpha, so the
    correction preserves the relative size of each reference layer. This keeps
    the score stable for tiny expected cells while still sending a zero-count
    cell toward zero.
    """

    if expected_count <= 0 or expected_share <= 0:
        if actual_count > 0:
            return 1.0, None
        return None, None
    prior = smoothing_alpha * expected_share
    ratio = (actual_count + prior) / (expected_count + prior)
    return min(1.0, ratio), ratio


def _deviation_direction(actual: float, expected: float) -> str:
    if actual < expected:
        return "under"
    if actual > expected:
        return "over"
    return "aligned"


def _interval_bounds(interval: Any) -> tuple[float | None, float | None]:
    return interval.minimum, interval.maximum


@dataclass
class EvaluationResult:
    batch_id: str
    definitions: LayerDefinitions
    samples: list[ConformerSample]
    assignments: list[SampleAssignment]
    layers: list[dict[str, Any]]
    unlayerable_records: list[dict[str, Any]]
    backbone_coverage: list[dict[str, Any]]
    psa_coverage: list[dict[str, Any]]
    mw_coverage: list[dict[str, Any]]
    metrics: dict[str, Any]

    @property
    def sparse_layers(self) -> list[dict[str, Any]]:
        return [item for item in self.layers if item["is_sparse"]]

    @property
    def layerable_samples(self) -> int:
        return int(self.metrics["layerable_samples"])

    @property
    def unlayerable_samples(self) -> int:
        return int(self.metrics["unlayerable_samples"])


def _aggregate_metric_rows(
    definitions: LayerDefinitions,
    actual_by_key: dict[LayerKey, int],
    expected_by_key: dict[LayerKey, float],
    reference_keys: set[LayerKey],
    smoothing_alpha: float,
    dimension: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if dimension == "backbone":
        targets = [(item.canonical, item) for item in definitions.backbones]
        reference_keys_for_target = {
            canonical: {key for key in reference_keys if key[0] == canonical}
            for canonical, _ in targets
        }
        key_index = 0
    elif dimension == "psa":
        targets = [(item.interval_id, item) for item in definitions.psa_intervals]
        reference_keys_for_target = {
            interval_id: {key for key in reference_keys if key[1] == interval_id}
            for interval_id, _ in targets
        }
        key_index = 1
    elif dimension == "mw":
        targets = [(item.interval_id, item) for item in definitions.mw_intervals]
        reference_keys_for_target = {
            interval_id: {key for key in reference_keys if key[2] == interval_id}
            for interval_id, _ in targets
        }
        key_index = 2
    else:  # pragma: no cover - internal guard
        raise ValueError(f"unknown aggregate dimension: {dimension}")

    total_expected = sum(expected_by_key.values())
    for target_id, definition in targets:
        target_keys = reference_keys_for_target[target_id]
        expected = sum(expected_by_key.get(key, 0.0) for key in target_keys)
        actual = sum(
            count
            for key, count in actual_by_key.items()
            if key[key_index] == target_id
        )
        expected_share = expected / total_expected if total_expected > 0 else 0.0
        score, raw_ratio = _coverage_score(actual, expected, expected_share, smoothing_alpha)
        threshold = definitions.config.min_coverage_score
        is_uncovered = expected > 0 and score is not None and score < threshold
        row = {
            "target": target_id,
            "label": definition.label,
            "critical": definition.critical,
            "actual_count": int(actual),
            "expected_count": expected,
            "expected_share": expected_share,
            "coverage_score": score,
            "coverage_ratio": raw_ratio,
            "threshold": threshold,
            "deficit": max(expected - actual, 0.0),
            "surplus": max(actual - expected, 0.0),
            "deviation_direction": _deviation_direction(actual, expected),
            "is_sparse": bool(is_uncovered),
            "is_absent": bool(expected > 0 and actual == 0),
        }
        if dimension == "backbone":
            row["canonical"] = target_id
        elif dimension == "psa":
            row["interval_id"] = target_id
            row["min"], row["max"] = _interval_bounds(definition)
            row["include_min"] = definition.include_minimum
            row["include_max"] = definition.include_maximum
        else:
            row["interval_id"] = target_id
            row["min"], row["max"] = _interval_bounds(definition)
            row["include_min"] = definition.include_minimum
            row["include_max"] = definition.include_maximum
        rows.append(row)
    return rows


def evaluate_batch(
    definitions: LayerDefinitions,
    batch_id: str,
    samples: list[ConformerSample],
) -> EvaluationResult:
    """Evaluate every sample and all reference/observed cross-layers."""

    assignments = [assign_sample(definitions, sample) for sample in samples]
    actual_by_key: dict[LayerKey, int] = {}
    unlayerable_records: list[dict[str, Any]] = []
    unlayerable_by_reason: dict[str, int] = {}
    for assignment in assignments:
        if assignment.key is None:
            for code in assignment.reason_codes:
                unlayerable_by_reason[code] = unlayerable_by_reason.get(code, 0) + 1
            row = assignment.to_dict(definitions)
            row["reason_codes_json"] = list(assignment.reason_codes)
            unlayerable_records.append(row)
        else:
            actual_by_key[assignment.key] = actual_by_key.get(assignment.key, 0) + 1

    total_samples = len(samples)
    layerable_samples = total_samples - len(unlayerable_records)
    reference_keys = set(definitions.reference_cells)
    observed_keys = set(actual_by_key)
    evaluated_keys = sorted(reference_keys | observed_keys)
    expected_by_key = {
        key: definitions.reference_cells[key].share * layerable_samples
        for key in reference_keys
    }

    layers: list[dict[str, Any]] = []
    for key in evaluated_keys:
        backbone_id, psa_id, mw_id = key
        backbone_def = definitions.backbone(backbone_id)
        psa_def = definitions.psa_interval(psa_id)
        mw_def = definitions.mw_interval(mw_id)
        reference_cell: ReferenceCell | None = definitions.reference_cells.get(key)
        expected_share = 0.0 if reference_cell is None else reference_cell.share
        expected_count = expected_by_key.get(key, 0.0)
        actual_count = actual_by_key.get(key, 0)
        threshold = (
            reference_cell.threshold
            if reference_cell is not None
            else definitions.config.min_coverage_score
        )
        score, raw_ratio = _coverage_score(
            actual_count,
            expected_count,
            expected_share,
            definitions.config.smoothing_alpha,
        )
        is_sparse = bool(
            expected_count > 0
            and score is not None
            and score < threshold
        )
        layers.append(
            {
                "backbone": backbone_id,
                "backbone_label": backbone_def.label,
                "psa_interval": psa_id,
                "psa_label": psa_def.label,
                "psa_min": psa_def.minimum,
                "psa_max": psa_def.maximum,
                "psa_include_min": psa_def.include_minimum,
                "psa_include_max": psa_def.include_maximum,
                "mw_interval": mw_id,
                "mw_label": mw_def.label,
                "mw_min": mw_def.minimum,
                "mw_max": mw_def.maximum,
                "mw_include_min": mw_def.include_minimum,
                "mw_include_max": mw_def.include_maximum,
                "actual_count": actual_count,
                "expected_count": expected_count,
                "expected_share": expected_share,
                "coverage_score": score,
                "coverage_ratio": raw_ratio,
                "threshold": threshold,
                "is_sparse": is_sparse,
                "deviation_direction": _deviation_direction(actual_count, expected_count),
                "deficit": max(expected_count - actual_count, 0.0),
                "surplus": max(actual_count - expected_count, 0.0),
                "in_reference": reference_cell is not None,
                "is_critical": (
                    reference_cell.critical
                    if reference_cell is not None
                    else backbone_def.critical or psa_def.critical or mw_def.critical
                ),
            }
        )

    total_expected = sum(expected_by_key.values())
    aggregate_coverage = (
        sum(
            min(actual_by_key.get(key, 0), expected_by_key.get(key, 0.0))
            for key in reference_keys
        )
        / total_expected
        if total_expected > 0
        else 0.0
    )
    aggregate_ratio = (
        sum(actual_by_key.get(key, 0) for key in reference_keys) / total_expected
        if total_expected > 0
        else 0.0
    )
    expected_weighted_coverage_score = (
        sum(
            float(layer["coverage_score"]) * float(layer["expected_share"])
            for layer in layers
            if layer["in_reference"]
            and layer["coverage_score"] is not None
            and layer["expected_share"] > 0
        )
        / sum(
            float(layer["expected_share"])
            for layer in layers
            if layer["in_reference"] and layer["expected_share"] > 0
        )
        if reference_keys
        else 0.0
    )
    sparse_layers = [item for item in layers if item["is_sparse"]]
    sparse_reference_layers = [
        item for item in sparse_layers if item["in_reference"]
    ]
    critical_sparse_layers = [item for item in sparse_layers if item["is_critical"]]

    backbone_coverage = _aggregate_metric_rows(
        definitions,
        actual_by_key,
        expected_by_key,
        reference_keys,
        definitions.config.smoothing_alpha,
        "backbone",
    )
    psa_coverage = _aggregate_metric_rows(
        definitions,
        actual_by_key,
        expected_by_key,
        reference_keys,
        definitions.config.smoothing_alpha,
        "psa",
    )
    mw_coverage = _aggregate_metric_rows(
        definitions,
        actual_by_key,
        expected_by_key,
        reference_keys,
        definitions.config.smoothing_alpha,
        "mw",
    )
    uncovered_backbones = [
        item for item in backbone_coverage if item["is_absent"] and item["expected_count"] > 0
    ]
    uncovered_psa_intervals = [
        item for item in psa_coverage if item["is_sparse"]
    ]
    uncovered_mw_intervals = [
        item for item in mw_coverage if item["is_sparse"]
    ]
    absent_psa_intervals = [
        item for item in psa_coverage if item["is_absent"]
    ]
    absent_mw_intervals = [
        item for item in mw_coverage if item["is_absent"]
    ]

    metrics: dict[str, Any] = {
        "total_samples": total_samples,
        "layerable_samples": layerable_samples,
        "unlayerable_samples": len(unlayerable_records),
        "unlayerable_rate": (
            len(unlayerable_records) / total_samples if total_samples else 0.0
        ),
        "unlayerable_by_reason": unlayerable_by_reason,
        "reference_layer_count": len(reference_keys),
        "observed_layer_count": len(observed_keys),
        "evaluated_layer_count": len(layers),
        "sparse_layer_count": len(sparse_layers),
        "sparse_reference_layer_count": len(sparse_reference_layers),
        "sparse_rate": (
            len(sparse_reference_layers) / len(reference_keys) if reference_keys else 0.0
        ),
        "critical_sparse_layer_count": len(critical_sparse_layers),
        "aggregate_expected_count": total_expected,
        "aggregate_actual_count_in_reference": sum(
            actual_by_key.get(key, 0) for key in reference_keys
        ),
        "aggregate_coverage": aggregate_coverage,
        "aggregate_actual_expected_ratio": aggregate_ratio,
        "expected_weighted_coverage_score": expected_weighted_coverage_score,
        "uncovered_backbone_count": len(uncovered_backbones),
        "uncovered_backbones": [
            {
                "backbone": item["canonical"],
                "label": item["label"],
                "expected_count": item["expected_count"],
                "actual_count": item["actual_count"],
                "deficit": item["deficit"],
                "critical": item["critical"],
            }
            for item in uncovered_backbones
        ],
        "uncovered_psa_interval_count": len(uncovered_psa_intervals),
        "uncovered_psa_intervals": [
            {
                "interval_id": item["interval_id"],
                "label": item["label"],
                "min": item["min"],
                "max": item["max"],
                "include_min": item["include_min"],
                "include_max": item["include_max"],
                "expected_count": item["expected_count"],
                "actual_count": item["actual_count"],
                "deficit": item["deficit"],
                "coverage_score": item["coverage_score"],
                "critical": item["critical"],
            }
            for item in uncovered_psa_intervals
        ],
        "uncovered_mw_interval_count": len(uncovered_mw_intervals),
        "uncovered_mw_intervals": [
            {
                "interval_id": item["interval_id"],
                "label": item["label"],
                "min": item["min"],
                "max": item["max"],
                "include_min": item["include_min"],
                "include_max": item["include_max"],
                "expected_count": item["expected_count"],
                "actual_count": item["actual_count"],
                "deficit": item["deficit"],
                "coverage_score": item["coverage_score"],
                "critical": item["critical"],
            }
            for item in uncovered_mw_intervals
        ],
        "absent_psa_interval_count": len(absent_psa_intervals),
        "absent_mw_interval_count": len(absent_mw_intervals),
    }
    return EvaluationResult(
        batch_id=batch_id,
        definitions=definitions,
        samples=samples,
        assignments=assignments,
        layers=layers,
        unlayerable_records=unlayerable_records,
        backbone_coverage=backbone_coverage,
        psa_coverage=psa_coverage,
        mw_coverage=mw_coverage,
        metrics=metrics,
    )
