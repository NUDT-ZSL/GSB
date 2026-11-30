"""Unified condition vector encoding, persistence, and read-back checks."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import E_INPUT_BAD_VALUE, E_IO, fail
from .properties import (
    DIRECTION_CODE,
    KIND_CODE,
    METRIC_SCALE,
    PRIORITY_POLICY,
    ConflictResolution,
    Constraint,
    parse_property_text,
)
from .structure import Molecule, parse_molecule


CONDITION_VERSION = 1
ATOM_FEATURE_NAMES = [
    "atomic_number",
    "aromatic",
    "formal_charge",
    "max_valence",
    "degree",
    "acceptor",
    "donor",
    "x2d",
    "y2d",
    "has_2d",
]
BOND_FEATURE_NAMES = ["atom_a", "atom_b", "bond_order", "aromatic", "has_bond"]
PROPERTY_FEATURE_NAMES = [
    "kind_code",
    "direction_code",
    "target",
    "lower",
    "upper",
    "weight",
    "original_weight",
    "priority",
    "enabled",
]


def canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    if not cleaned:
        cleaned = "candidate"
    if cleaned != value:
        cleaned = f"{cleaned}-{sha256_text(value)[:8]}"
    return cleaned


def _direction_code(direction: str) -> float:
    return DIRECTION_CODE[direction]


def _scaled(value: float | None, kind: str) -> float:
    if value is None:
        return -1.0
    return float(value) / METRIC_SCALE.get(kind, 1.0)


def encode_condition(
    molecule: Molecule, constraints: list[Constraint]
) -> tuple[np.ndarray, dict[str, Any]]:
    n_atoms = len(molecule.atoms)
    n_bonds = len(molecule.bonds)
    header = np.asarray(
        [
            float(n_atoms) / 64.0,
            float(n_bonds) / 64.0,
            molecule.aromatic_fraction(),
            float(molecule.total_charge()) / 10.0,
            molecule.hba_count() / 10.0,
            float(len(constraints)) / 16.0,
            sum(c.applied_weight for c in constraints) / 16.0,
            float(CONDITION_VERSION) / 10.0,
        ],
        dtype=np.float64,
    )
    atom_rows: list[list[float]] = []
    for atom in molecule.atoms:
        acceptor_default = atom.element in {"N", "O"}
        donor_default = (
            atom.element in {"N", "O"}
            and any(molecule.atoms[molecule.atom_index[nbr]].element == "H" for nbr, _ in molecule.neighbors(atom.id))
        )
        atom_rows.append(
            [
                atom.atomic_number / 118.0,
                1.0 if molecule.is_aromatic(atom.id) else 0.0,
                atom.formal_charge / 4.0,
                atom.default_valence / 6.0,
                molecule.degree(atom.id) / 6.0,
                1.0 if (atom.acceptor if atom.acceptor is not None else acceptor_default) else 0.0,
                1.0 if (atom.donor if atom.donor is not None else donor_default) else 0.0,
                (atom.x2d or 0.0) / 10.0,
                (atom.y2d or 0.0) / 10.0,
                1.0 if atom.x2d is not None and atom.y2d is not None else 0.0,
            ]
        )
    atoms_array = np.asarray(atom_rows, dtype=np.float64).reshape(-1)
    adjacency = np.zeros((n_atoms, n_atoms), dtype=np.float64)
    for bond in molecule.bonds:
        i = molecule.atom_index[bond.a]
        j = molecule.atom_index[bond.b]
        adjacency[i, j] = bond.order / 2.0
        adjacency[j, i] = bond.order / 2.0
    bond_rows: list[list[float]] = []
    for idx, bond in enumerate(molecule.bonds):
        bond_rows.append(
            [
                (molecule.atom_index[bond.a] + 1) / max(1, n_atoms),
                (molecule.atom_index[bond.b] + 1) / max(1, n_atoms),
                bond.order / 2.0,
                1.0 if bond.aromatic else 0.0,
                float(idx + 1) / max(1, n_bonds),
            ]
        )
    bonds_array = np.asarray(bond_rows, dtype=np.float64).reshape(-1)
    property_rows: list[list[float]] = []
    for constraint in constraints:
        property_rows.append(
            [
                KIND_CODE[constraint.kind] / 8.0,
                _direction_code(constraint.direction) / 2.0,
                _scaled(constraint.target, constraint.kind),
                _scaled(constraint.lower, constraint.kind),
                _scaled(constraint.upper, constraint.kind),
                constraint.applied_weight / 2.0,
                float(constraint.original_weight or constraint.weight) / 2.0,
                constraint.priority / 100.0,
                1.0 if constraint.enabled else 0.0,
            ]
        )
    properties_array = np.asarray(property_rows, dtype=np.float64).reshape(-1)
    vector = np.concatenate(
        [header, atoms_array, adjacency.reshape(-1), bonds_array, properties_array]
    ).astype(np.float64)
    if not np.all(np.isfinite(vector)):
        fail(E_INPUT_BAD_VALUE, "条件向量包含非有限数值")
    atom_offset = 8
    adjacency_offset = atom_offset + atoms_array.size
    bond_offset = adjacency_offset + adjacency.size
    property_offset = bond_offset + bonds_array.size
    layout = {
        "version": CONDITION_VERSION,
        "dimension": int(vector.size),
        "dtype": "float64",
        "header": {"offset": 0, "size": 8},
        "atoms": {
            "offset": atom_offset,
            "rows": n_atoms,
            "width": len(ATOM_FEATURE_NAMES),
            "size": int(atoms_array.size),
            "features": ATOM_FEATURE_NAMES,
        },
        "adjacency": {
            "offset": adjacency_offset,
            "rows": n_atoms,
            "cols": n_atoms,
            "size": int(adjacency.size),
        },
        "bonds": {
            "offset": bond_offset,
            "rows": n_bonds,
            "width": len(BOND_FEATURE_NAMES),
            "size": int(bonds_array.size),
            "features": BOND_FEATURE_NAMES,
        },
        "properties": {
            "offset": property_offset,
            "rows": len(constraints),
            "width": len(PROPERTY_FEATURE_NAMES),
            "size": int(properties_array.size),
            "features": PROPERTY_FEATURE_NAMES,
        },
    }
    return vector, layout


@dataclass
class ConditionBundle:
    candidate_id: str
    molecule: Molecule
    property_text: str
    constraints: list[Constraint]
    conflict: ConflictResolution
    vector: np.ndarray
    layout: dict[str, Any]
    source_hashes: dict[str, str]
    vector_sha256: str

    @classmethod
    def from_inputs(cls, molecule: Molecule, property_text: str) -> "ConditionBundle":
        constraints, conflict = parse_property_text(property_text)
        vector, layout = encode_condition(molecule, constraints)
        molecule_hash = sha256_text(canonical_json(molecule.to_dict()))
        property_hash = sha256_text(property_text)
        vector_hash = sha256_bytes(vector.astype("<f8", copy=False).tobytes(order="C"))
        return cls(
            candidate_id=molecule.id,
            molecule=molecule,
            property_text=property_text,
            constraints=constraints,
            conflict=conflict,
            vector=vector,
            layout=layout,
            source_hashes={
                "molecule_sha256": molecule_hash,
                "property_text_sha256": property_hash,
            },
            vector_sha256=vector_hash,
        )

    @classmethod
    def from_snapshot(cls, raw: dict[str, Any]) -> "ConditionBundle":
        molecule = parse_molecule(raw["molecule"], default_id=str(raw["candidate_id"]))
        property_text = str(raw["property_text"])
        constraints = [Constraint.from_dict(item) for item in raw["constraints"]]
        conflict_raw = raw.get("conflict", {})
        conflict = ConflictResolution(
            has_conflict=bool(conflict_raw.get("has_conflict", False)),
            resolved=bool(conflict_raw.get("resolved", True)),
            policy=dict(conflict_raw.get("policy", PRIORITY_POLICY)),
            decisions=list(conflict_raw.get("decisions", [])),
            unresolved=list(conflict_raw.get("unresolved", [])),
        )
        vector = np.asarray(raw["vector"], dtype=np.float64)
        layout = dict(raw["layout"])
        expected_hash = sha256_bytes(vector.astype("<f8", copy=False).tobytes(order="C"))
        if expected_hash != raw["vector_sha256"]:
            fail(E_INPUT_BAD_VALUE, "快照条件向量哈希不匹配", candidate_id=raw["candidate_id"])
        return cls(
            candidate_id=str(raw["candidate_id"]),
            molecule=molecule,
            property_text=property_text,
            constraints=constraints,
            conflict=conflict,
            vector=vector,
            layout=layout,
            source_hashes=dict(raw["source_hashes"]),
            vector_sha256=expected_hash,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "dimension": int(self.vector.size),
            "vector_sha256": self.vector_sha256,
            "vector_norm": round(float(np.linalg.norm(self.vector)), 4),
            "vector_head": [round(float(x), 4) for x in self.vector[:8]],
            "source_hashes": self.source_hashes,
            "atom_count": len(self.molecule.atoms),
            "bond_count": len(self.molecule.bonds),
            "property_count": len(self.constraints),
            "property_ids": [c.constraint_id for c in self.constraints],
            "active_property_ids": [c.constraint_id for c in self.constraints if c.applied_weight > 0],
            "conflict": self.conflict.to_dict(),
        }

    def meta(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "molecule": self.molecule.to_dict(),
            "property_text": self.property_text,
            "constraints": [c.to_dict() for c in self.constraints],
            "conflict": self.conflict.to_dict(),
            "layout": self.layout,
            "source_hashes": self.source_hashes,
            "vector_sha256": self.vector_sha256,
            "vector_dimension": int(self.vector.size),
        }

    def to_snapshot(self) -> dict[str, Any]:
        payload = self.meta()
        payload["vector"] = self.vector.astype(np.float64).tolist()
        return payload

    def verify(self) -> None:
        molecule_hash = sha256_text(canonical_json(self.molecule.to_dict()))
        property_hash = sha256_text(self.property_text)
        if molecule_hash != self.source_hashes.get("molecule_sha256"):
            fail(
                E_INPUT_BAD_VALUE,
                "落盘分子与其来源哈希不匹配",
                candidate_id=self.candidate_id,
            )
        if property_hash != self.source_hashes.get("property_text_sha256"):
            fail(
                E_INPUT_BAD_VALUE,
                "落盘性质文本与其来源哈希不匹配",
                candidate_id=self.candidate_id,
            )
        recomputed, _ = encode_condition(self.molecule, self.constraints)
        if recomputed.shape != self.vector.shape or not np.array_equal(recomputed, self.vector):
            fail(
                E_INPUT_BAD_VALUE,
                "条件向量无法从落盘的分子与约束原样重建",
                candidate_id=self.candidate_id,
            )
        if self.vector_sha256 != sha256_bytes(self.vector.astype("<f8", copy=False).tobytes(order="C")):
            fail(E_INPUT_BAD_VALUE, "条件向量哈希不匹配", candidate_id=self.candidate_id)


def save_condition(bundle: ConditionBundle, output_dir: str | Path) -> dict[str, str]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_filename(bundle.candidate_id)
    npz_path = output_dir / f"{stem}.npz"
    meta_path = output_dir / f"{stem}.json"
    try:
        np.savez_compressed(npz_path, condition_vector=bundle.vector.astype("<f8"))
        meta_path.write_text(
            json.dumps(bundle.meta(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        fail(E_IO, f"写入条件向量失败: {exc}", path=str(output_dir))
    return {"npz": str(npz_path), "meta": str(meta_path)}


def load_condition(npz_path: str | Path) -> ConditionBundle:
    npz_path = Path(npz_path)
    meta_path = npz_path.with_suffix(".json")
    try:
        data = np.load(npz_path, allow_pickle=False)
        vector = np.asarray(data["condition_vector"], dtype=np.float64)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, KeyError, ValueError) as exc:
        fail(E_IO, f"回读条件向量失败: {exc}", path=str(npz_path))
    if vector.size != int(meta["vector_dimension"]):
        fail(E_INPUT_BAD_VALUE, "条件向量维度与元数据不一致", path=str(npz_path))
    actual_hash = sha256_bytes(vector.astype("<f8", copy=False).tobytes(order="C"))
    if actual_hash != meta["vector_sha256"]:
        fail(E_INPUT_BAD_VALUE, "条件向量哈希校验失败", path=str(npz_path))
    raw = dict(meta)
    raw["vector"] = vector.tolist()
    bundle = ConditionBundle.from_snapshot(raw)
    bundle.verify()
    return bundle


def condition_blob(bundle: ConditionBundle) -> bytes:
    return bundle.vector.astype("<f8", copy=False).tobytes(order="C")


def condition_from_blob(
    blob: bytes,
    layout: dict[str, Any],
    molecule_raw: dict[str, Any],
    property_text: str,
    constraints_raw: list[dict[str, Any]],
    conflict_raw: dict[str, Any],
    source_hashes: dict[str, str],
    vector_sha256: str,
    candidate_id: str,
) -> ConditionBundle:
    vector = np.frombuffer(blob, dtype="<f8").astype(np.float64, copy=True)
    raw = {
        "candidate_id": candidate_id,
        "molecule": molecule_raw,
        "property_text": property_text,
        "constraints": constraints_raw,
        "conflict": conflict_raw,
        "layout": layout,
        "source_hashes": source_hashes,
        "vector_sha256": vector_sha256,
        "vector": vector.tolist(),
    }
    bundle = ConditionBundle.from_snapshot(raw)
    bundle.verify()
    return bundle
