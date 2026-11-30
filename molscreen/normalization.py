from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rdkit import Chem
from rdkit.Chem.MolStandardize import rdMolStandardize


@dataclass
class NormalizationResult:
    source_index: int
    record_id: str
    original_smiles: str
    normalized_smiles: str | None
    status: str
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    steps: dict[str, Any] = field(default_factory=dict)
    heavy_atom_count: int = 0
    formal_charge_after: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "success"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_index": self.source_index,
            "record_id": self.record_id,
            "original_smiles": self.original_smiles,
            "normalized_smiles": self.normalized_smiles,
            "status": self.status,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "warnings": self.warnings,
            "steps": self.steps,
            "heavy_atom_count": self.heavy_atom_count,
            "formal_charge_after": self.formal_charge_after,
        }


def _fragment_rank(mol: Chem.Mol) -> tuple[int, int, int]:
    heavy = mol.GetNumHeavyAtoms()
    carbons = sum(atom.GetAtomicNum() == 6 for atom in mol.GetAtoms())
    organics = sum(
        atom.GetAtomicNum() in {6, 7, 8, 9, 15, 16, 17, 35, 53}
        for atom in mol.GetAtoms()
    )
    return heavy, carbons, organics


class StructureNormalizer:
    """Deterministic salt stripping, charge neutralisation and tautomer canonicalisation."""

    def __init__(self, choose_tautomer: bool = True) -> None:
        self.choose_tautomer = choose_tautomer
        self._cleanup = rdMolStandardize.Cleanup
        self._normalizer = rdMolStandardize.Normalizer()
        self._uncharger = rdMolStandardize.Uncharger()
        self._tautomers = rdMolStandardize.TautomerEnumerator() if choose_tautomer else None

    def normalize(self, smiles: str, source_index: int, record_id: str) -> NormalizationResult:
        original = "" if smiles is None else str(smiles).strip()
        result = NormalizationResult(
            source_index=source_index,
            record_id=record_id,
            original_smiles=original,
            normalized_smiles=None,
            status="skipped",
            steps={
                "parsed": False,
                "cleaned": False,
                "fragments_before": 0,
                "fragments_removed": 0,
                "fragment_selection": None,
                "uncharged": False,
                "normalized": False,
                "tautomer_canonicalized": False,
                "aromaticity_reassigned": False,
            },
        )
        if not original:
            result.error_code = "E_EMPTY_SMILES"
            result.error_message = "SMILES 为空。"
            return result

        try:
            mol = Chem.MolFromSmiles(original)
        except Exception as exc:
            mol = None
            result.error_message = f"RDKit 解析异常：{exc}"
        if mol is None:
            result.error_code = "E_INVALID_SMILES"
            result.error_message = result.error_message or "RDKit 无法解析该 SMILES。"
            return result
        result.steps["parsed"] = True
        result.steps["canonical_before"] = Chem.MolToSmiles(mol, canonical=True)

        try:
            mol = self._cleanup(mol)
            result.steps["cleaned"] = True

            fragments = Chem.GetMolFrags(mol, asMols=True, sanitizeFrags=False)
            result.steps["fragments_before"] = len(fragments)
            if len(fragments) > 1:
                selected = max(
                    fragments,
                    key=lambda frag: _fragment_rank(frag) + (frag.GetNumAtoms(),),
                )
                removed = [
                    Chem.MolToSmiles(frag, canonical=True)
                    for frag in fragments
                    if frag is not selected
                ]
                result.steps["fragments_removed"] = len(removed)
                result.steps["removed_fragments"] = removed
                result.steps["fragment_selection"] = "largest_organic_fragment"
                result.warnings.append(
                    {
                        "code": "W_SALT_FRAGMENTS_REMOVED",
                        "message": f"去盐时移除了 {len(removed)} 个较小片段。",
                    }
                )
                mol = selected

            mol = Chem.RemoveHs(mol)
            uncharged = self._uncharger.uncharge(mol)
            if Chem.MolToSmiles(uncharged, canonical=True) != Chem.MolToSmiles(mol, canonical=True):
                result.steps["uncharged"] = True
            mol = uncharged

            normalised = self._normalizer.normalize(mol)
            if Chem.MolToSmiles(normalised, canonical=True) != Chem.MolToSmiles(mol, canonical=True):
                result.steps["normalized"] = True
            mol = normalised

            if self._tautomers is not None:
                tautomer = self._tautomers.Canonicalize(mol)
                if Chem.MolToSmiles(tautomer, canonical=True) != Chem.MolToSmiles(mol, canonical=True):
                    result.steps["tautomer_canonicalized"] = True
                mol = tautomer

            mol = self._cleanup(mol)
            mol = self._uncharger.uncharge(mol)
            Chem.SanitizeMol(mol)
            Chem.AssignStereochemistry(mol, cleanIt=True, force=True)
            Chem.SetAromaticity(mol, Chem.AromaticityModel.AROMATICITY_RDKIT)
            result.steps["aromaticity_reassigned"] = True
            Chem.Kekulize(mol, clearAromaticFlags=False)

            canonical = Chem.MolToSmiles(mol, canonical=True, isomericSmiles=True)
            if not canonical:
                raise ValueError("规范化后 SMILES 为空。")
            heavy = mol.GetNumHeavyAtoms()
            if heavy == 0:
                result.error_code = "E_NO_HEAVY_ATOMS"
                result.error_message = "规范化结构不含重原子。"
                return result
            result.normalized_smiles = canonical
            result.status = "success"
            result.heavy_atom_count = heavy
            result.formal_charge_after = sum(atom.GetFormalCharge() for atom in mol.GetAtoms())
            if result.formal_charge_after != 0:
                result.warnings.append(
                    {
                        "code": "W_RESIDUAL_FORMAL_CHARGE",
                        "message": (
                            "中和后仍有形式电荷 "
                            f"{result.formal_charge_after:+d}（可能为不可中和的季铵/两性离子）。"
                        ),
                    }
                )
            result.steps["canonical_after"] = canonical
            return result
        except Exception as exc:
            result.error_code = "E_NORMALIZATION_FAILED"
            result.error_message = f"规范化失败：{exc}"
            result.normalized_smiles = None
            result.status = "skipped"
            return result

