from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .generator import dataset_fingerprint
from .models import Dataset, GroupSpec, SparseCSR


SPARSITY_TOLERANCE = 1e-9


@dataclass(slots=True)
class ValidationReport:
    errors: list[dict[str, Any]] = field(default_factory=list)
    group_stats: list[dict[str, Any]] = field(default_factory=list)
    valid_groups: list[str] = field(default_factory=list)
    invalid_groups: list[str] = field(default_factory=list)
    fingerprint_match: bool = True

    def add_error(
        self,
        *,
        code: str,
        field_path: str,
        message: str,
        group_id: str | None = None,
    ) -> None:
        self.errors.append(
            {
                "code": code,
                "field_path": field_path,
                "message": message,
                "group_id": group_id,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "errors": self.errors,
            "group_stats": self.group_stats,
            "valid_groups": self.valid_groups,
            "invalid_groups": self.invalid_groups,
            "fingerprint_match": self.fingerprint_match,
        }


def _declared_sparsity(spec: GroupSpec) -> float:
    return 1.0 - spec.nnz / spec.cells if spec.cells else 1.0


def _stat_shell(
    index: int,
    spec: GroupSpec,
    status: str,
    error_codes: list[str],
    features: SparseCSR | None,
    weights: np.ndarray | None,
) -> dict[str, Any]:
    observed_nnz = features.nnz if features is not None else None
    actual_sparsity = (
        1.0 - observed_nnz / spec.cells
        if features is not None and spec.cells
        else (1.0 if features is not None and spec.cells == 0 else None)
    )
    return {
        "group_id": spec.group_id,
        "group_index": index,
        "config_field_path": f"groups[{index}]",
        "status": status,
        "error_codes": error_codes,
        "samples": spec.samples,
        "features": spec.features,
        "aliases": spec.aliases,
        "declared_nnz": spec.nnz,
        "observed_nnz": observed_nnz,
        "density": (
            float(observed_nnz / spec.cells)
            if observed_nnz is not None and spec.cells
            else 0.0
        ),
        "declared_sparsity": spec.sparsity,
        "observed_sparsity": actual_sparsity,
        "weight_nonzeros": int(np.count_nonzero(weights)) if weights is not None else None,
        "distribution": spec.distribution,
        "distribution_params": dict(spec.distribution_params),
    }


def validate_dataset(
    dataset: Dataset,
    *,
    sparsity_atol: float = SPARSITY_TOLERANCE,
) -> ValidationReport:
    """Validate each group independently; one bad group never blocks the rest."""
    report = ValidationReport()
    if dataset.config.seed < 0:
        report.add_error(
            code="negative_seed",
            field_path="dataset.seed",
            message="seed must be a nonnegative integer",
        )
    if dataset.config.value_scale <= 0:
        report.add_error(
            code="invalid_value_scale",
            field_path="dataset.value_scale",
            message="value_scale must be positive",
        )

    if dataset.fingerprint:
        computed = dataset_fingerprint(dataset.config, dataset)
        report.fingerprint_match = computed == dataset.fingerprint
        if not report.fingerprint_match:
            report.add_error(
                code="dataset_fingerprint_mismatch",
                field_path="fingerprint",
                message=(
                    f"manifest fingerprint {dataset.fingerprint} does not match "
                    f"recomputed payload fingerprint {computed}"
                ),
            )

    seen_ids: dict[str, list[int]] = {}
    for index, spec in enumerate(dataset.specs):
        seen_ids.setdefault(spec.group_id, []).append(index)
    for index, spec in enumerate(dataset.specs):
        codes: list[str] = []
        if not spec.group_id:
            codes.append("empty_group_id")
            report.add_error(
                code="empty_group_id",
                field_path=f"groups[{index}].group_id",
                message="group_id must be nonempty",
            )
        duplicate_positions = seen_ids.get(spec.group_id, [])
        if len(duplicate_positions) > 1:
            codes.append("duplicate_group_id")
            others = [position for position in duplicate_positions if position != index]
            report.add_error(
                code="duplicate_group_id",
                field_path=f"groups[{index}].group_id",
                message=(
                    f"group_id {spec.group_id!r} duplicates groups"
                    f"{others}.group_id; all occurrences are excluded so the "
                    "group identifier remains unique"
                ),
                group_id=spec.group_id,
            )

        if spec.samples < 0:
            codes.append("negative_sample_count")
            report.add_error(
                code="negative_sample_count",
                field_path=f"groups[{index}].samples",
                message="sample count must be nonnegative",
                group_id=spec.group_id,
            )
        if spec.features < 0:
            codes.append("negative_feature_count")
            report.add_error(
                code="negative_feature_count",
                field_path=f"groups[{index}].features",
                message="feature count must be nonnegative",
                group_id=spec.group_id,
            )
        if not spec.alias_names:
            codes.append("missing_alias_names")
            report.add_error(
                code="missing_alias_names",
                field_path=f"groups[{index}].alias_names",
                message="at least one alias name is required",
                group_id=spec.group_id,
            )
        if any(not name for name in spec.alias_names):
            codes.append("empty_alias_name")
            report.add_error(
                code="empty_alias_name",
                field_path=f"groups[{index}].alias_names",
                message="alias names must be nonempty",
                group_id=spec.group_id,
            )
        duplicate_aliases = sorted(
            {
                name
                for name in spec.alias_names
                if list(spec.alias_names).count(name) > 1
            }
        )
        if duplicate_aliases:
            codes.append("duplicate_alias_name")
            report.add_error(
                code="duplicate_alias_name",
                field_path=f"groups[{index}].alias_names",
                message=f"duplicate alias names: {duplicate_aliases}",
                group_id=spec.group_id,
            )
        if spec.nnz < 0:
            codes.append("negative_declared_nnz")
            report.add_error(
                code="negative_declared_nnz",
                field_path=f"groups[{index}].nnz",
                message="declared nnz must be nonnegative",
                group_id=spec.group_id,
            )
        if not np.isfinite(spec.sparsity) or not 0.0 <= spec.sparsity <= 1.0:
            codes.append("invalid_declared_sparsity")
            report.add_error(
                code="invalid_declared_sparsity",
                field_path=f"groups[{index}].sparsity",
                message="declared sparsity must be finite and in [0, 1]",
                group_id=spec.group_id,
            )
        if spec.cells > 0:
            expected = _declared_sparsity(spec)
            if not np.isclose(
                spec.sparsity, expected, rtol=0.0, atol=sparsity_atol
            ):
                codes.append("sparsity_declaration_mismatch")
                report.add_error(
                    code="sparsity_declaration_mismatch",
                    field_path=f"groups[{index}].sparsity",
                    message=(
                        f"declared sparsity {spec.sparsity:.12g} does not match "
                        f"nnz/size-derived {expected:.12g}"
                    ),
                    group_id=spec.group_id,
                )
        elif spec.sparsity != 1.0:
            codes.append("sparsity_declaration_mismatch")
            report.add_error(
                code="sparsity_declaration_mismatch",
                field_path=f"groups[{index}].sparsity",
                message="an empty matrix must declare sparsity 1.0",
                group_id=spec.group_id,
            )

        features = dataset.features.get(spec.group_id)
        weights = dataset.weights.get(spec.group_id)
        if features is None:
            codes.append("missing_feature_matrix")
            report.add_error(
                code="missing_feature_matrix",
                field_path=f"features[{spec.group_id}]",
                message="feature matrix is missing",
                group_id=spec.group_id,
            )
        else:
            structural_errors = features.validate_structure()
            for structural_error in structural_errors:
                codes.append("invalid_csr_structure")
                report.add_error(
                    code="invalid_csr_structure",
                    field_path=f"features[{spec.group_id}]",
                    message=structural_error,
                    group_id=spec.group_id,
                )
            if features.shape[0] != spec.samples:
                codes.append("feature_row_count_mismatch")
                report.add_error(
                    code="feature_row_count_mismatch",
                    field_path=f"features[{spec.group_id}].shape[0]",
                    message=(
                        f"observed rows {features.shape[0]} != declared "
                        f"samples {spec.samples}"
                    ),
                    group_id=spec.group_id,
                )
            if features.shape[1] != spec.features:
                codes.append("feature_column_mismatch")
                report.add_error(
                    code="feature_column_mismatch",
                    field_path=f"features[{spec.group_id}].shape[1]",
                    message=(
                        f"observed columns {features.shape[1]} != declared "
                        f"features {spec.features}"
                    ),
                    group_id=spec.group_id,
                )
            if spec.cells > 0 and features.nnz > spec.cells:
                codes.append("nnz_exceeds_capacity")
                report.add_error(
                    code="nnz_exceeds_capacity",
                    field_path=f"features[{spec.group_id}].nnz",
                    message=f"observed nnz {features.nnz} exceeds {spec.cells} cells",
                    group_id=spec.group_id,
                )
            if features.nnz != spec.nnz:
                codes.append("nnz_declaration_mismatch")
                report.add_error(
                    code="nnz_declaration_mismatch",
                    field_path=f"groups[{index}].nnz",
                    message=(
                        f"declared nnz {spec.nnz} != observed nonzeros "
                        f"{features.nnz}"
                    ),
                    group_id=spec.group_id,
                )
            if spec.cells == 0 and features.nnz != 0:
                codes.append("empty_group_nonzero")
                report.add_error(
                    code="empty_group_nonzero",
                    field_path=f"features[{spec.group_id}].nnz",
                    message="zero-sized matrix may not contain nonzeros",
                    group_id=spec.group_id,
                )
            if not np.all(np.isfinite(features.data)):
                codes.append("nonfinite_feature_value")
                report.add_error(
                    code="nonfinite_feature_value",
                    field_path=f"features[{spec.group_id}].data",
                    message="feature values must be finite",
                    group_id=spec.group_id,
                )
            if np.any(features.data == 0.0):
                codes.append("explicit_zero_value")
                report.add_error(
                    code="explicit_zero_value",
                    field_path=f"features[{spec.group_id}].data",
                    message="CSR data contains explicit zeros; declared nonzeros are ambiguous",
                    group_id=spec.group_id,
                )
            actual_sparsity = (
                1.0 - features.nnz / spec.cells if spec.cells else 1.0
            )
            if spec.cells > 0 and not np.isclose(
                spec.sparsity, actual_sparsity, rtol=0.0, atol=sparsity_atol
            ):
                codes.append("observed_sparsity_mismatch")
                report.add_error(
                    code="observed_sparsity_mismatch",
                    field_path=f"groups[{index}].sparsity",
                    message=(
                        f"declared sparsity {spec.sparsity:.12g} != observed "
                        f"{actual_sparsity:.12g}"
                    ),
                    group_id=spec.group_id,
                )

        if weights is None:
            codes.append("missing_weight_matrix")
            report.add_error(
                code="missing_weight_matrix",
                field_path=f"weights[{spec.group_id}]",
                message="reference weight matrix is missing",
                group_id=spec.group_id,
            )
        else:
            if weights.ndim != 2:
                codes.append("invalid_weight_rank")
                report.add_error(
                    code="invalid_weight_rank",
                    field_path=f"weights[{spec.group_id}].ndim",
                    message=f"weight matrix must be rank 2, got {weights.ndim}",
                    group_id=spec.group_id,
                )
            else:
                if weights.shape[0] != spec.features:
                    codes.append("weight_feature_mismatch")
                    report.add_error(
                        code="weight_feature_mismatch",
                        field_path=f"weights[{spec.group_id}].shape[0]",
                        message=(
                            f"weight rows {weights.shape[0]} != feature columns "
                            f"{spec.features}; feature/weight inner dimensions "
                            "must agree"
                        ),
                        group_id=spec.group_id,
                    )
                if weights.shape[1] != spec.aliases:
                    codes.append("weight_alias_mismatch")
                    report.add_error(
                        code="weight_alias_mismatch",
                        field_path=f"weights[{spec.group_id}].shape[1]",
                        message=(
                            f"weight columns {weights.shape[1]} != alias names "
                            f"{spec.aliases}"
                        ),
                        group_id=spec.group_id,
                    )
            if not np.all(np.isfinite(weights)):
                codes.append("nonfinite_weight_value")
                report.add_error(
                    code="nonfinite_weight_value",
                    field_path=f"weights[{spec.group_id}]",
                    message="reference weights must be finite",
                    group_id=spec.group_id,
                )

        status = "invalid" if codes else "valid"
        report.group_stats.append(
            _stat_shell(index, spec, status, sorted(set(codes)), features, weights)
        )
        if codes:
            report.invalid_groups.append(spec.group_id)
        else:
            report.valid_groups.append(spec.group_id)

    # Deduplicate reporting lists while preserving first-seen order.
    report.invalid_groups = list(dict.fromkeys(report.invalid_groups))
    report.valid_groups = list(dict.fromkeys(report.valid_groups))
    return report
