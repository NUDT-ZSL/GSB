"""Geometry-derived property metrics and auditable weighted scores."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import numpy as np

from .properties import Constraint
from .structure import Molecule


FAILURE_CATEGORIES = {
    "valence_invalid": "价态不合法",
    "geometry_out_of_bounds": "几何越界",
    "property_deviation_exceeded": "性质偏差超限",
    "constraint_conflict": "约束冲突",
}


def round4(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def format4(value: float) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP):.4f}"


def _planarity_score(coords: np.ndarray, molecule: Molecule) -> tuple[float, float]:
    heavy = [molecule.atom_index[atom.id] for atom in molecule.atoms if atom.element != "H"]
    aromatic = [
        molecule.atom_index[atom.id]
        for atom in molecule.atoms
        if atom.element != "H" and molecule.is_aromatic(atom.id)
    ]
    subset_indices = aromatic if len(aromatic) >= 4 else heavy
    if len(subset_indices) < 4:
        return 1.0, 0.0
    subset = coords[subset_indices]
    centered = subset - subset.mean(axis=0, keepdims=True)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    if vt.shape[0] < 3:
        return 1.0, 0.0
    normal = vt[-1]
    residuals = np.abs(centered @ normal)
    rms = float(np.sqrt(np.mean(residuals * residuals)))
    score = float(np.clip(1.0 - rms / 1.2, 0.0, 1.0))
    return score, rms


def _polar_extension(coords: np.ndarray, molecule: Molecule) -> tuple[float, float]:
    heavy = [molecule.atom_index[atom.id] for atom in molecule.atoms if atom.element != "H"]
    polar = [
        molecule.atom_index[atom.id]
        for atom in molecule.atoms
        if atom.element in {"N", "O", "S", "P"}
    ]
    if not heavy or not polar:
        return 0.5, 0.0
    center = coords[heavy].mean(axis=0)
    radii = np.linalg.norm(coords[heavy] - center, axis=1)
    maximum = float(radii.max())
    if maximum < 1e-9:
        return 0.0, 0.0
    polar_radii = np.linalg.norm(coords[polar] - center, axis=1)
    ratio = float(np.clip(polar_radii.mean() / maximum, 0.0, 1.0))
    return ratio, float(polar_radii.mean())


def _rotatable_bonds(molecule: Molecule) -> int:
    # A deliberately conservative graph estimate: single acyclic heavy-atom bonds
    # whose both endpoints have degree >= 2.
    count = 0
    for bond in molecule.bonds:
        if bond.order != 1.0:
            continue
        left = molecule.atoms[molecule.atom_index[bond.a]]
        right = molecule.atoms[molecule.atom_index[bond.b]]
        if left.element == "H" or right.element == "H":
            continue
        if molecule.degree(left.id) >= 2 and molecule.degree(right.id) >= 2:
            count += 1
    return count


def calculate_property_metrics(
    coords: np.ndarray, molecule: Molecule
) -> dict[str, float]:
    rigidity, plane_rmsd = _planarity_score(coords, molecule)
    extension, polar_mean_radius = _polar_extension(coords, molecule)
    solubility = float(np.clip(0.20 + 0.80 * extension, 0.0, 1.0))
    return {
        "solubility": round4(solubility),
        "rigidity": round4(rigidity),
        "polar_extension": round4(extension),
        "aromatic_ring_fraction": round4(molecule.aromatic_fraction()),
        "hba": round4(molecule.hba_count()),
        "hbd": round4(molecule.hbd_count()),
        "rotatable_bonds": round4(float(_rotatable_bonds(molecule))),
        "molecular_weight": round4(molecule.molecular_weight()),
        "_planarity_rmsd": round4(plane_rmsd),
        "_polar_mean_radius": round4(polar_mean_radius),
    }


def normalized_deviation(constraint: Constraint, value: float) -> tuple[float, float]:
    tolerance = max(float(constraint.tolerance), 1e-6)
    if constraint.direction == "maximize":
        target = constraint.target if constraint.target is not None else 1.0
        raw = max(0.0, target - value)
    elif constraint.direction == "minimize":
        target = constraint.target if constraint.target is not None else 0.0
        raw = max(0.0, value - target)
    elif constraint.direction == "upper_bound":
        upper = constraint.upper if constraint.upper is not None else value
        raw = max(0.0, value - upper)
    elif constraint.direction == "lower_bound":
        lower = constraint.lower if constraint.lower is not None else value
        raw = max(0.0, lower - value)
    elif constraint.direction == "target":
        target = constraint.target if constraint.target is not None else value
        raw = abs(value - target)
    else:
        lower = constraint.lower if constraint.lower is not None else -float("inf")
        upper = constraint.upper if constraint.upper is not None else float("inf")
        if value < lower:
            raw = lower - value
        elif value > upper:
            raw = value - upper
        else:
            raw = 0.0
    normalized = float(min(1.0, raw / tolerance))
    return round4(raw), round4(normalized)


def score_constraints(
    molecule: Molecule,
    coords: np.ndarray,
    constraints: list[Constraint],
    deviation_limit: float = 0.75,
) -> dict[str, Any]:
    metrics = calculate_property_metrics(coords, molecule)
    active = [c for c in constraints if c.enabled and c.applied_weight > 0]
    total_weight = sum(c.applied_weight for c in active)
    details: list[dict[str, Any]] = []
    rounded_contributions: list[Decimal] = []
    exceeded: list[dict[str, Any]] = []
    for constraint in constraints:
        actual = metrics[constraint.kind]
        raw, normalized = normalized_deviation(constraint, actual)
        if total_weight > 0 and constraint.enabled and constraint.applied_weight > 0:
            contribution_raw = constraint.applied_weight * normalized / total_weight
        else:
            contribution_raw = 0.0
        contribution = round4(contribution_raw)
        rounded_contributions.append(Decimal(str(contribution)))
        used = constraint.enabled and constraint.applied_weight > 0
        detail = {
            "constraint_id": constraint.constraint_id,
            "kind": constraint.kind,
            "label": constraint.label,
            "source_text": constraint.source_text,
            "direction": constraint.direction,
            "target": None if constraint.target is None else round4(constraint.target),
            "lower": None if constraint.lower is None else round4(constraint.lower),
            "upper": None if constraint.upper is None else round4(constraint.upper),
            "tolerance": round4(constraint.tolerance),
            "actual_value": actual,
            "actual_value_text": format4(actual),
            "raw_deviation": raw,
            "raw_deviation_text": format4(raw),
            "normalized_deviation": normalized,
            "normalized_deviation_text": format4(normalized),
            "weight": round4(constraint.applied_weight),
            "original_weight": round4(float(constraint.original_weight or 0.0)),
            "used_in_score": used,
            "downranked": constraint.downranked,
            "zero_weight_reason": constraint.zero_weight_reason,
            "weighted_contribution": contribution,
            "weighted_contribution_text": format4(contribution),
        }
        details.append(detail)
        if used and normalized > deviation_limit:
            exceeded.append(
                {
                    "category": "property_deviation_exceeded",
                    "constraint_id": constraint.constraint_id,
                    "kind": constraint.kind,
                    "actual_value": actual,
                    "normalized_deviation": normalized,
                    "limit": round4(deviation_limit),
                    "message": (
                        f"约束 {constraint.constraint_id} 的归一化偏差 {normalized:.4f} "
                        f"超过上限 {deviation_limit:.4f}（实际值 {actual:.4f}）"
                    ),
                }
            )
    score = float(sum(rounded_contributions)) if rounded_contributions else 0.0
    detail_sum = float(sum(Decimal(str(d["weighted_contribution"])) for d in details))
    return {
        "score": round4(score),
        "score_text": format4(score),
        "total_active_weight": round4(total_weight),
        "metrics": metrics,
        "constraints": details,
        "score_check": {
            "detail_sum": round4(detail_sum),
            "detail_sum_text": format4(detail_sum),
            "matches_score": abs(round4(detail_sum) - round4(score)) < 1e-9,
        },
        "exceeded_constraints": exceeded,
    }
