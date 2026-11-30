from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

from rdkit import Chem
from rdkit.Chem import (
    Crippen,
    Descriptors,
    Lipinski,
    rdFingerprintGenerator,
)


CORE_FEATURES = [
    "molecular_weight",
    "logp",
    "hbd",
    "hba",
    "rotatable_bonds",
    "tpsa",
    "ring_count",
]

GRAPH_BITS = 64


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    compute: Callable[[Chem.Mol], float]
    lower: float | None = None
    upper: float | None = None
    hard_bound: bool = False


def _specs() -> list[FeatureSpec]:
    return [
        FeatureSpec("molecular_weight", Descriptors.MolWt, 10.0, 2000.0, True),
        FeatureSpec("logp", Crippen.MolLogP, -20.0, 30.0),
        FeatureSpec("hbd", Lipinski.NumHDonors, 0.0, 50.0),
        FeatureSpec("hba", Lipinski.NumHAcceptors, 0.0, 100.0),
        FeatureSpec("rotatable_bonds", Lipinski.NumRotatableBonds, 0.0, 200.0),
        FeatureSpec("tpsa", Descriptors.TPSA, 0.0, 1000.0),
        FeatureSpec("ring_count", Descriptors.RingCount, 0.0, 100.0),
        FeatureSpec("aromatic_ring_count", Lipinski.NumAromaticRings, 0.0, 50.0),
        FeatureSpec("aliphatic_ring_count", Lipinski.NumAliphaticRings, 0.0, 50.0),
        FeatureSpec("saturated_ring_count", Lipinski.NumSaturatedRings, 0.0, 50.0),
        FeatureSpec("heterocycle_count", Lipinski.NumHeterocycles, 0.0, 50.0),
        FeatureSpec("heavy_atom_count", Lipinski.HeavyAtomCount, 1.0, 300.0),
        FeatureSpec("heteroatom_count", Lipinski.NumHeteroatoms, 0.0, 100.0),
        FeatureSpec("fraction_csp3", Lipinski.FractionCSP3, 0.0, 1.0),
        FeatureSpec("labute_asa", Descriptors.LabuteASA, 0.0, 2000.0),
        FeatureSpec("bertz_ct", Descriptors.BertzCT, 0.0, 10000.0),
        FeatureSpec("chi0", Descriptors.Chi0, 0.0, 100.0),
        FeatureSpec("chi1", Descriptors.Chi1, 0.0, 100.0),
        FeatureSpec("kappa1", Descriptors.Kappa1, 0.0, 50.0),
        FeatureSpec("kappa2", Descriptors.Kappa2, 0.0, 50.0),
        FeatureSpec("max_abs_estate", Descriptors.MaxAbsEStateIndex, 0.0, 100.0),
        FeatureSpec("min_abs_estate", Descriptors.MinAbsEStateIndex, 0.0, 100.0),
        FeatureSpec("balaban_j", Descriptors.BalabanJ, 0.0, 100.0),
    ]


@dataclass
class FeatureResult:
    record_id: str
    source_index: int
    normalized_smiles: str
    values: dict[str, float] = field(default_factory=dict)
    missing_features: list[str] = field(default_factory=list)
    out_of_range_features: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    is_valid: bool = True

    def vector(self, feature_names: list[str]) -> list[float]:
        return [float(self.values[name]) for name in feature_names]

    def to_row(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "source_index": self.source_index,
            "normalized_smiles": self.normalized_smiles,
            **self.values,
            "missing_features": self.missing_features,
            "out_of_range_features": self.out_of_range_features,
            "error_codes": self.error_codes,
            "warnings": self.warnings,
            "is_valid": self.is_valid,
        }


class FeatureEngine:
    """Fixed dense descriptor + hashed Morgan graph encoding."""

    def __init__(self) -> None:
        self._descriptor_specs = _specs()
        self._morgan = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=GRAPH_BITS)
        self.feature_names = [spec.name for spec in self._descriptor_specs] + [
            f"graph_morgan_r2_b{index:02d}" for index in range(GRAPH_BITS)
        ]

    @property
    def required_features(self) -> list[str]:
        return list(CORE_FEATURES)

    def compute(
        self,
        normalized_smiles: str,
        record_id: str,
        source_index: int,
        min_mw: float = 10.0,
        max_mw: float = 2000.0,
    ) -> FeatureResult:
        result = FeatureResult(
            record_id=record_id,
            source_index=source_index,
            normalized_smiles=normalized_smiles,
        )
        mol = Chem.MolFromSmiles(normalized_smiles)
        if mol is None:
            result.is_valid = False
            result.error_codes.append("E_INVALID_SMILES")
            result.warnings.append(
                {"code": "E_INVALID_SMILES", "message": "规范 SMILES 无法再次解析。"}
            )
            return result

        for spec in self._descriptor_specs:
            lower = min_mw if spec.name == "molecular_weight" else spec.lower
            upper = max_mw if spec.name == "molecular_weight" else spec.upper
            try:
                value = float(spec.compute(mol))
            except Exception as exc:
                value = math.nan
                result.warnings.append(
                    {
                        "code": "W_DESCRIPTOR_COMPUTE_FAILED",
                        "feature": spec.name,
                        "message": str(exc),
                    }
                )
            if not math.isfinite(value):
                result.values[spec.name] = math.nan
                result.missing_features.append(spec.name)
                continue
            result.values[spec.name] = value
            if (lower is not None and value < lower) or (upper is not None and value > upper):
                result.out_of_range_features.append(spec.name)
                result.warnings.append(
                    {
                        "code": "W_FEATURE_OUT_OF_RANGE",
                        "feature": spec.name,
                        "value": value,
                        "bounds": [lower, upper],
                    }
                )
                if spec.hard_bound:
                    result.error_codes.append("E_MOLECULAR_WEIGHT_OUT_OF_RANGE")
                    result.warnings.append(
                        {
                            "code": "E_MOLECULAR_WEIGHT_OUT_OF_RANGE",
                            "feature": spec.name,
                            "value": value,
                            "bounds": [lower, upper],
                            "message": "分子量超出候选筛选合理范围。",
                        }
                    )

        try:
            fingerprint = self._morgan.GetFingerprint(mol)
            for index in range(GRAPH_BITS):
                result.values[f"graph_morgan_r2_b{index:02d}"] = float(
                    fingerprint.GetBit(index)
                )
        except Exception as exc:
            for index in range(GRAPH_BITS):
                result.values[f"graph_morgan_r2_b{index:02d}"] = math.nan
                result.missing_features.append(f"graph_morgan_r2_b{index:02d}")
            result.warnings.append(
                {
                    "code": "W_DESCRIPTOR_COMPUTE_FAILED",
                    "feature": "graph_morgan_r2",
                    "message": str(exc),
                }
            )

        result.missing_features = sorted(set(result.missing_features))
        result.out_of_range_features = sorted(set(result.out_of_range_features))
        if result.missing_features:
            result.is_valid = False
            if "E_NONFINITE_FEATURE" not in result.error_codes:
                result.error_codes.append("E_NONFINITE_FEATURE")
            result.warnings.append(
                {
                    "code": "E_NONFINITE_FEATURE",
                    "message": "特征向量含 NaN/无穷，候选已被跳过。",
                    "features": result.missing_features,
                }
            )
        if "E_MOLECULAR_WEIGHT_OUT_OF_RANGE" in result.error_codes:
            result.is_valid = False
        return result

