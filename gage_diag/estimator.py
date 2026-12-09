"""Canonical repeatability estimator and deterministic bootstrap interval.

Repeatability is the within-cell error variance divided by the sum of the
operator, part, interaction and error variance components in a two-way random
effects model.  The point estimate does not depend on the grouping scheme used
for reporting or on the scale of the sample weights.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Iterable

import numpy as np

from .schema import Record


@dataclass
class PreparedData:
    records: list[Record]
    operators: list[str]
    parts: list[str]
    cells: list[tuple[str, str]]
    y: np.ndarray
    w: np.ndarray
    operator_index: np.ndarray
    part_index: np.ndarray
    cell_index: np.ndarray
    cell_operator_index: np.ndarray
    cell_part_index: np.ndarray
    replicate_index: np.ndarray
    n_observations: int
    n_operators: int
    n_parts: int
    n_cells: int
    max_reps: int
    balanced: bool
    dense_y: np.ndarray | None
    dense_w: np.ndarray | None
    fingerprint: str


@dataclass
class FitResult:
    proportion: float
    variance_components: dict[str, float]
    mean_squares: dict[str, float]
    degrees_of_freedom: dict[str, float]
    sums_of_squares: dict[str, float]
    total_variance: float
    residual_sigma: float
    n_effective: float
    warnings: list[str] = field(default_factory=list)


@dataclass
class IntervalResult:
    low: float
    high: float
    bootstrap_mean: float
    bootstrap_std: float
    valid_replicates: int
    requested_replicates: int
    method: str

    @property
    def width(self) -> float:
        return max(0.0, self.high - self.low)


def stable_fingerprint(
    records: Iterable[Record], batch_id: str = "", salt: str = "kernel"
) -> str:
    """Fingerprint the measurement design, excluding weights and analysis flags.

    Weights are excluded so that a globally rescaled weight column yields the
    same bootstrap stream.  Grouping and resampling flags are also excluded: the
    published interval should not move merely because a report layout changed.
    """

    digest = hashlib.sha256()
    digest.update(salt.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(batch_id).encode("utf-8"))
    digest.update(b"\x00")
    for record in sorted(
        records, key=lambda r: (r.operator, r.part, r.replicate)
    ):
        digest.update(
            (
                f"{record.operator}\x1f{record.part}\x1f{record.replicate}\x1f"
                f"{record.measurement:.12g}\x1e"
            ).encode("utf-8")
        )
    return digest.hexdigest()


def seed_from_fingerprint(fingerprint: str) -> int:
    return int(fingerprint[:16], 16) % (2**63 - 1)


def prepare(records: Iterable[Record], batch_id: str = "") -> PreparedData:
    rows = sorted(
        list(records), key=lambda r: (r.operator, r.part, r.replicate)
    )
    operators = sorted({r.operator for r in rows})
    parts = sorted({r.part for r in rows})
    cells = sorted({(r.operator, r.part) for r in rows})
    op_map = {name: i for i, name in enumerate(operators)}
    part_map = {name: i for i, name in enumerate(parts)}
    cell_map = {name: i for i, name in enumerate(cells)}

    y = np.asarray([r.measurement for r in rows], dtype=np.float64)
    w = np.asarray([r.weight for r in rows], dtype=np.float64)
    w = w / float(np.mean(w))
    operator_index = np.asarray([op_map[r.operator] for r in rows], dtype=np.int64)
    part_index = np.asarray([part_map[r.part] for r in rows], dtype=np.int64)
    cell_index = np.asarray(
        [cell_map[(r.operator, r.part)] for r in rows], dtype=np.int64
    )
    cell_operator_index = np.asarray(
        [op_map[op] for op, _ in cells], dtype=np.int64
    )
    cell_part_index = np.asarray(
        [part_map[part] for _, part in cells], dtype=np.int64
    )
    replicate_index = np.asarray([r.replicate for r in rows], dtype=np.int64)

    I, J = len(operators), len(parts)
    cell_counts = np.bincount(cell_index, minlength=len(cells))
    max_reps = int(cell_counts.max()) if cell_counts.size else 0
    balanced = (
        len(cells) == I * J
        and cell_counts.size > 0
        and bool(np.all(cell_counts == cell_counts[0]))
        and int(cell_counts[0]) == max_reps
    )
    dense_y: np.ndarray | None = None
    dense_w: np.ndarray | None = None
    if balanced:
        R = max_reps
        dense_y = np.empty((I, J, R), dtype=np.float64)
        dense_w = np.empty((I, J, R), dtype=np.float64)
        seen: dict[tuple[int, int, int], int] = {}
        for pos, record in enumerate(rows):
            oi = int(operator_index[pos])
            pi = int(part_index[pos])
            # Replicate labels need not be 1..R; map distinct labels to slots.
            slot = seen.get((oi, pi), 0)
            if slot >= R:
                balanced = False
                break
            seen[(oi, pi)] = slot + 1
            dense_y[oi, pi, slot] = record.measurement
            dense_w[oi, pi, slot] = w[pos]
        if not balanced:
            dense_y = None
            dense_w = None

    fingerprint = stable_fingerprint(rows, batch_id=batch_id)
    return PreparedData(
        records=rows,
        operators=operators,
        parts=parts,
        cells=cells,
        y=y,
        w=w,
        operator_index=operator_index,
        part_index=part_index,
        cell_index=cell_index,
        cell_operator_index=cell_operator_index,
        cell_part_index=cell_part_index,
        replicate_index=replicate_index,
        n_observations=len(rows),
        n_operators=I,
        n_parts=J,
        n_cells=len(cells),
        max_reps=max_reps,
        balanced=balanced,
        dense_y=dense_y,
        dense_w=dense_w,
        fingerprint=fingerprint,
    )


def _weighted_group_means(
    values: np.ndarray,
    weights: np.ndarray,
    index: np.ndarray,
    n_groups: int,
) -> tuple[np.ndarray, np.ndarray]:
    weight_sum = np.bincount(index, weights=weights, minlength=n_groups)
    value_sum = np.bincount(index, weights=weights * values, minlength=n_groups)
    with np.errstate(divide="ignore", invalid="ignore"):
        means = np.divide(
            value_sum,
            weight_sum,
            out=np.zeros_like(value_sum),
            where=weight_sum > 0,
        )
    return means, weight_sum


def fit(data: PreparedData) -> FitResult:
    """Fit the canonical weighted two-way random effects model."""

    y = data.y
    w = data.w
    total_weight = float(w.sum())
    grand = float(np.sum(w * y) / total_weight)

    op_means, op_weights = _weighted_group_means(
        y, w, data.operator_index, data.n_operators
    )
    part_means, part_weights = _weighted_group_means(
        y, w, data.part_index, data.n_parts
    )
    cell_means, cell_weights = _weighted_group_means(
        y, w, data.cell_index, data.n_cells
    )
    if np.any(op_weights <= 0) or np.any(part_weights <= 0) or np.any(cell_weights <= 0):
        raise ValueError("empty_stratum")

    ssa = float(
        np.sum(op_weights * (op_means - grand) ** 2)
    )
    ssb = float(
        np.sum(part_weights * (part_means - grand) ** 2)
    )
    cell_effect = (
        cell_means
        - op_means[data.cell_operator_index]
        - part_means[data.cell_part_index]
        + grand
    )
    ssab = float(np.sum(cell_weights * cell_effect**2))
    sse = float(np.sum(w * (y - cell_means[data.cell_index]) ** 2))

    dfa = data.n_operators - 1
    dfb = data.n_parts - 1
    dfab = dfa * dfb
    dfe = data.n_observations - data.n_cells
    if dfa <= 0 or dfb <= 0 or dfab <= 0 or dfe <= 0:
        raise ValueError("insufficient_degrees_of_freedom")

    msa = ssa / dfa
    msb = ssb / dfb
    msab = ssab / dfab
    mse = sse / dfe

    # Balanced designs use exact multipliers.  Unbalanced designs use average
    # cell and replicate counts; this is the standard moment approximation and
    # is flagged as such in the report.
    r_eff = data.n_observations / data.n_cells
    j_eff = data.n_cells / data.n_operators
    i_eff = data.n_cells / data.n_parts
    warnings: list[str] = []
    if not data.balanced:
        warnings.append("unbalanced_design_moment_approximation")

    vo = max(0.0, (msa - msab) / (j_eff * r_eff))
    vp = max(0.0, (msb - msab) / (i_eff * r_eff))
    vop = max(0.0, (msab - mse) / r_eff)
    ve = max(0.0, mse)
    total = ve + vo + vp + vop
    if total <= 0 or not math.isfinite(total):
        raise ValueError("zero_total_variance")
    proportion = float(min(1.0, max(0.0, ve / total)))

    return FitResult(
        proportion=proportion,
        variance_components={
            "operator": vo,
            "part": vp,
            "interaction": vop,
            "repeatability": ve,
        },
        mean_squares={"operator": msa, "part": msb, "interaction": msab, "error": mse},
        degrees_of_freedom={
            "operator": float(dfa),
            "part": float(dfb),
            "interaction": float(dfab),
            "error": float(dfe),
        },
        sums_of_squares={"operator": ssa, "part": ssb, "interaction": ssab, "error": sse},
        total_variance=float(total),
        residual_sigma=float(math.sqrt(max(0.0, mse))),
        n_effective=float(data.n_observations),
        warnings=warnings,
    )


def _anova_batch_dense(
    values: np.ndarray,
    weights: np.ndarray,
    n_operators: int,
    n_parts: int,
    n_reps: int,
) -> np.ndarray:
    """Vectorized ANOVA ratio for a batch of dense simulated arrays.

    ``values`` has shape (B, I, J, R).  ``weights`` is broadcast over B.
    Invalid batches are returned as NaN and filtered by the caller.
    """

    B = values.shape[0]
    w = weights.reshape(1, n_operators, n_parts, n_reps)
    total_weight = np.sum(w, axis=(1, 2, 3), keepdims=True)
    grand = np.sum(values * w, axis=(1, 2, 3), keepdims=True) / total_weight
    w_op = np.sum(w, axis=(2, 3), keepdims=True)
    w_part = np.sum(w, axis=(1, 3), keepdims=True)
    w_cell = np.sum(w, axis=3, keepdims=True)
    op_means = np.sum(values * w, axis=(2, 3), keepdims=True) / w_op
    part_means = np.sum(values * w, axis=(1, 3), keepdims=True) / w_part
    cell_means = np.sum(values * w, axis=3, keepdims=True) / w_cell

    ssa = np.sum(w_op * (op_means - grand) ** 2, axis=(1, 2, 3))
    ssb = np.sum(w_part * (part_means - grand) ** 2, axis=(1, 2, 3))
    cell_effect = cell_means - op_means - part_means + grand
    ssab = np.sum(w_cell * cell_effect**2, axis=(1, 2, 3))
    sse = np.sum(w * (values - cell_means) ** 2, axis=(1, 2, 3))

    dfa = n_operators - 1
    dfb = n_parts - 1
    dfab = dfa * dfb
    dfe = n_operators * n_parts * (n_reps - 1)
    if dfa <= 0 or dfb <= 0 or dfab <= 0 or dfe <= 0:
        return np.full(B, np.nan)

    msa = ssa / dfa
    msb = ssb / dfb
    msab = ssab / dfab
    mse = sse / dfe
    vo = np.maximum(0.0, (msa - msab) / (n_parts * n_reps))
    vp = np.maximum(0.0, (msb - msab) / (n_operators * n_reps))
    vop = np.maximum(0.0, (msab - mse) / n_reps)
    ve = np.maximum(0.0, mse)
    total = ve + vo + vp + vop
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.divide(ve, total, out=np.full(B, np.nan), where=total > 0)
    return np.clip(p, 0.0, 1.0)


def _residual_bootstrap(
    data: PreparedData,
    fit_result: FitResult,
    n_bootstrap: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Residual bootstrap for unbalanced or unrepresentable designs."""

    y = data.y
    w = data.w
    grand = float(np.sum(w * y) / np.sum(w))
    op_means, _ = _weighted_group_means(
        y, w, data.operator_index, data.n_operators
    )
    part_means, _ = _weighted_group_means(
        y, w, data.part_index, data.n_parts
    )
    cell_means, _ = _weighted_group_means(y, w, data.cell_index, data.n_cells)
    residuals_by_cell: list[np.ndarray] = []
    for cell in range(data.n_cells):
        mask = data.cell_index == cell
        residuals_by_cell.append((y[mask] - cell_means[cell]).astype(np.float64))

    out = np.empty(n_bootstrap, dtype=np.float64)
    base_fitted = (
        grand
        + op_means[data.operator_index]
        + part_means[data.part_index]
        - 2.0 * grand
        + (cell_means[data.cell_index] - op_means[data.operator_index] - part_means[data.part_index] + grand)
    )
    for b in range(n_bootstrap):
        sampled = np.empty(data.n_observations, dtype=np.float64)
        for cell in range(data.n_cells):
            mask = data.cell_index == cell
            count = int(mask.sum())
            local = residuals_by_cell[cell]
            sampled[mask] = rng.choice(local, size=count, replace=True) if local.size else 0.0
        boot_y = base_fitted + sampled
        try:
            boot_data = PreparedData(
                records=data.records,
                operators=data.operators,
                parts=data.parts,
                cells=data.cells,
                y=boot_y,
                w=w,
                operator_index=data.operator_index,
                part_index=data.part_index,
                cell_index=data.cell_index,
                cell_operator_index=data.cell_operator_index,
                cell_part_index=data.cell_part_index,
                replicate_index=data.replicate_index,
                n_observations=data.n_observations,
                n_operators=data.n_operators,
                n_parts=data.n_parts,
                n_cells=data.n_cells,
                max_reps=data.max_reps,
                balanced=False,
                dense_y=None,
                dense_w=None,
                fingerprint=data.fingerprint,
            )
            out[b] = fit(boot_data).proportion
        except ValueError:
            out[b] = np.nan
    return out


def bootstrap_interval(
    data: PreparedData,
    fit_result: FitResult,
    n_bootstrap: int = 400,
    alpha: float = 0.05,
    min_valid: int = 200,
    seed_salt: str = "kernel",
    ci_expansion: float = 0.0,
) -> IntervalResult:
    """Deterministic parametric cluster bootstrap interval.

    The stream is keyed to the raw measurement design only.  Rescaling every
    weight or changing the reporting scheme therefore does not move the
    published interval.
    """

    n_bootstrap = max(1, int(n_bootstrap))
    alpha = min(0.5, max(0.001, float(alpha)))
    rng = np.random.default_rng(
        seed_from_fingerprint(data.fingerprint) ^ (0x9E3779B97F4A7C15 if seed_salt != "kernel" else 0)
    )

    if data.balanced and data.dense_y is not None and data.dense_w is not None:
        comps = fit_result.variance_components
        I, J, R = data.n_operators, data.n_parts, data.max_reps
        grand = float(
            np.sum(data.dense_w * data.dense_y) / np.sum(data.dense_w)
        )
        all_p = np.empty(n_bootstrap, dtype=np.float64)
        cursor = 0
        chunk_size = 100
        sd = np.sqrt(
            np.asarray(
                [
                    comps["operator"],
                    comps["part"],
                    comps["interaction"],
                    comps["repeatability"],
                ],
                dtype=np.float64,
            )
        )
        while cursor < n_bootstrap:
            count = min(chunk_size, n_bootstrap - cursor)
            a = rng.normal(0.0, sd[0], size=(count, I, 1, 1))
            b = rng.normal(0.0, sd[1], size=(count, 1, J, 1))
            ab = rng.normal(0.0, sd[2], size=(count, I, J, 1))
            e = rng.normal(0.0, sd[3], size=(count, I, J, R))
            simulated = grand + a + b + ab + e
            all_p[cursor : cursor + count] = _anova_batch_dense(
                simulated, data.dense_w, I, J, R
            )
            cursor += count
        method = "parametric_cluster_bootstrap"
    else:
        all_p = _residual_bootstrap(data, fit_result, n_bootstrap, rng)
        method = "cell_residual_bootstrap"

    valid = all_p[np.isfinite(all_p)]
    if valid.size < max(1, int(min_valid)):
        low, high = 0.0, 1.0
        method += "_fallback_full_interval"
    else:
        low, high = np.quantile(valid, [alpha / 2.0, 1.0 - alpha / 2.0])
        low = min(float(low), fit_result.proportion)
        high = max(float(high), fit_result.proportion)
        low = max(0.0, low - max(0.0, float(ci_expansion)))
        high = min(1.0, high + max(0.0, float(ci_expansion)))
    return IntervalResult(
        low=float(low),
        high=float(high),
        bootstrap_mean=float(np.mean(valid)) if valid.size else float(fit_result.proportion),
        bootstrap_std=float(np.std(valid, ddof=1)) if valid.size > 1 else float("nan"),
        valid_replicates=int(valid.size),
        requested_replicates=n_bootstrap,
        method=method,
    )


def weighted_mean_and_scale(data: PreparedData) -> dict[str, float]:
    raw = np.asarray([r.weight for r in data.records], dtype=np.float64)
    normalized = data.w
    mean_raw = float(np.mean(raw))
    return {
        "mean_raw_weight": mean_raw,
        "normalized_mean": float(np.mean(normalized)),
        "weight_cv": float(np.std(raw) / mean_raw) if mean_raw > 0 else 0.0,
    }
