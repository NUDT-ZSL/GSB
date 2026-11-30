"""Molecule schema validation and graph-derived chemistry features."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import (
    E_INPUT_BAD_JSON,
    E_INPUT_BAD_VALUE,
    E_INPUT_DUPLICATE_ATOM_ID,
    E_INPUT_DUPLICATE_BOND,
    E_INPUT_MISSING_FIELD,
    E_INPUT_SELF_BOND,
    E_INPUT_UNKNOWN_ATOM_REF,
    E_FILE_NOT_FOUND,
    fail,
)


ELEMENTS: dict[str, dict[str, Any]] = {
    "H": {"number": 1, "mass": 1.008, "radius": 0.31, "valence": 1},
    "B": {"number": 5, "mass": 10.81, "radius": 0.84, "valence": 3},
    "C": {"number": 6, "mass": 12.011, "radius": 0.76, "valence": 4},
    "N": {"number": 7, "mass": 14.007, "radius": 0.71, "valence": 3},
    "O": {"number": 8, "mass": 15.999, "radius": 0.66, "valence": 2},
    "F": {"number": 9, "mass": 18.998, "radius": 0.57, "valence": 1},
    "Si": {"number": 14, "mass": 28.085, "radius": 1.11, "valence": 4},
    "P": {"number": 15, "mass": 30.974, "radius": 1.07, "valence": 3},
    "S": {"number": 16, "mass": 32.06, "radius": 1.05, "valence": 2},
    "Cl": {"number": 17, "mass": 35.45, "radius": 1.02, "valence": 1},
    "Br": {"number": 35, "mass": 79.904, "radius": 1.20, "valence": 1},
    "I": {"number": 53, "mass": 126.904, "radius": 1.39, "valence": 1},
    "Se": {"number": 34, "mass": 78.971, "radius": 1.20, "valence": 2},
}
ELEMENT_ALIASES = {symbol.lower(): symbol for symbol in ELEMENTS}


@dataclass(frozen=True)
class Atom:
    id: int
    element: str
    aromatic: bool = False
    formal_charge: int = 0
    acceptor: bool | None = None
    donor: bool | None = None
    max_valence: int | None = None
    x2d: float | None = None
    y2d: float | None = None

    @property
    def atomic_number(self) -> int:
        return int(ELEMENTS[self.element]["number"])

    @property
    def mass(self) -> float:
        return float(ELEMENTS[self.element]["mass"])

    @property
    def radius(self) -> float:
        return float(ELEMENTS[self.element]["radius"])

    @property
    def default_valence(self) -> int:
        if self.max_valence is not None:
            return int(self.max_valence)
        base = int(ELEMENTS[self.element]["valence"])
        if self.formal_charge > 0 and self.element in {"N", "P"}:
            base += self.formal_charge
        elif self.formal_charge < 0 and self.element in {"O", "S"}:
            base += abs(self.formal_charge)
        return base

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "element": self.element,
            "aromatic": self.aromatic,
            "formal_charge": self.formal_charge,
        }
        if self.acceptor is not None:
            out["acceptor"] = self.acceptor
        if self.donor is not None:
            out["donor"] = self.donor
        if self.max_valence is not None:
            out["max_valence"] = self.max_valence
        if self.x2d is not None:
            out["x"] = self.x2d
        if self.y2d is not None:
            out["y"] = self.y2d
        return out


@dataclass(frozen=True)
class Bond:
    a: int
    b: int
    order: float = 1.0
    aromatic: bool = False

    @property
    def key(self) -> tuple[int, int]:
        return (min(self.a, self.b), max(self.a, self.b))

    def to_dict(self) -> dict[str, Any]:
        return {
            "a": self.a,
            "b": self.b,
            "order": self.order,
            "aromatic": self.aromatic,
        }


@dataclass
class Molecule:
    id: str
    atoms: list[Atom]
    bonds: list[Bond]
    name: str | None = None
    source_path: str | None = None
    atom_index: dict[int, int] = field(init=False, repr=False)
    _neighbors: dict[int, list[tuple[int, int]]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.atom_index = {atom.id: idx for idx, atom in enumerate(self.atoms)}
        neighbors: dict[int, list[tuple[int, int]]] = {atom.id: [] for atom in self.atoms}
        for bond_idx, bond in enumerate(self.bonds):
            neighbors[bond.a].append((bond.b, bond_idx))
            neighbors[bond.b].append((bond.a, bond_idx))
        self._neighbors = neighbors

    @property
    def heavy_atoms(self) -> list[Atom]:
        return [atom for atom in self.atoms if atom.element != "H"]

    def neighbors(self, atom_id: int) -> list[tuple[int, int]]:
        return self._neighbors[atom_id]

    def bond_between(self, a: int, b: int) -> Bond | None:
        key = (min(a, b), max(a, b))
        for bond in self.bonds:
            if bond.key == key:
                return bond
        return None

    def bond_order_sum(self, atom_id: int) -> float:
        return sum(self.bonds[bond_idx].order for _, bond_idx in self.neighbors(atom_id))

    def degree(self, atom_id: int) -> int:
        return len(self.neighbors(atom_id))

    def is_aromatic(self, atom_id: int) -> bool:
        atom = self.atoms[self.atom_index[atom_id]]
        if atom.aromatic:
            return True
        return any(self.bonds[bond_idx].aromatic for _, bond_idx in self.neighbors(atom_id))

    def aromatic_fraction(self) -> float:
        heavy = self.heavy_atoms
        if not heavy:
            return 0.0
        return sum(1 for atom in heavy if self.is_aromatic(atom.id)) / len(heavy)

    def hba_count(self) -> float:
        count = 0.0
        for atom in self.atoms:
            if atom.acceptor is True:
                count += 1.0
            elif atom.acceptor is None and atom.element in {"N", "O"}:
                count += 1.0
        return count

    def hbd_count(self) -> float:
        count = 0.0
        for atom in self.atoms:
            if atom.donor is True:
                count += 1.0
            elif atom.donor is None and atom.element in {"N", "O"}:
                has_h = any(
                    self.atoms[self.atom_index[nbr]].element == "H"
                    for nbr, _ in self.neighbors(atom.id)
                )
                if has_h:
                    count += 1.0
        return count

    def molecular_weight(self) -> float:
        return round(sum(atom.mass for atom in self.atoms), 6)

    def total_charge(self) -> int:
        return sum(atom.formal_charge for atom in self.atoms)

    def valence_issues(self) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        for atom in self.atoms:
            actual = self.bond_order_sum(atom.id)
            allowed = float(atom.default_valence)
            # Aromatic fusion atoms can carry three 1.5-order ring bonds.
            aromatic_slack = 0.5 if self.is_aromatic(atom.id) else 0.0
            if actual > allowed + aromatic_slack + 1e-8:
                issues.append(
                    {
                        "category": "valence_invalid",
                        "atom_id": atom.id,
                        "element": atom.element,
                        "bond_order_sum": round(actual, 4),
                        "allowed_valence": allowed,
                        "over_by": round(actual - allowed - aromatic_slack, 4),
                        "message": (
                            f"原子 {atom.id}({atom.element}) 键级和为 {actual:.1f}，"
                            f"超过允许价态 {allowed:g}"
                        ),
                    }
                )
        return issues

    def to_dict(self, include_source: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "atoms": [atom.to_dict() for atom in self.atoms],
            "bonds": [bond.to_dict() for bond in self.bonds],
        }
        if self.name:
            out["name"] = self.name
        if include_source and self.source_path:
            out["source_path"] = self.source_path
        return out


def _required(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        fail(
            E_INPUT_MISSING_FIELD,
            f"{where} 缺少必需字段 {key}",
            field=key,
            location=where,
        )
    return data[key]


def _first_present(data: dict[str, Any], keys: tuple[str, ...], label: str, where: str) -> Any:
    for key in keys:
        if key in data:
            return data[key]
    fail(
        E_INPUT_MISSING_FIELD,
        f"{where} 缺少必需字段 {label}",
        field=label,
        location=where,
    )


def _finite_number(value: Any, where: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        fail(E_INPUT_BAD_VALUE, f"{where} 必须是数值", value=value, location=where)
    if not math.isfinite(number):
        fail(E_INPUT_BAD_VALUE, f"{where} 必须是有限数值", value=value, location=where)
    return number


def _parse_atom(raw: Any, index: int, molecule_id: str) -> Atom:
    where = f"molecule[{molecule_id}].atoms[{index}]"
    if not isinstance(raw, dict):
        fail(E_INPUT_BAD_VALUE, f"{where} 必须是对象", location=where)
    atom_id = _first_present(raw, ("id", "atom_id", "index"), "id", where)
    if isinstance(atom_id, bool) or not isinstance(atom_id, int):
        fail(E_INPUT_BAD_VALUE, f"{where}.id 必须是整数", value=atom_id, location=where)
    element_raw = _first_present(raw, ("element", "symbol"), "element", where)
    element = (
        ELEMENT_ALIASES.get(element_raw.strip().lower())
        if isinstance(element_raw, str)
        else None
    )
    if element is None:
        fail(
            E_INPUT_BAD_VALUE,
            f"{where}.element 不受支持",
            value=element_raw,
            supported=sorted(ELEMENTS),
            location=where,
        )
    charge = raw.get("formal_charge", 0)
    if isinstance(charge, bool) or not isinstance(charge, int):
        fail(E_INPUT_BAD_VALUE, f"{where}.formal_charge 必须是整数", location=where)
    max_valence = raw.get("max_valence")
    if max_valence is not None and (
        isinstance(max_valence, bool) or not isinstance(max_valence, int)
    ):
        fail(E_INPUT_BAD_VALUE, f"{where}.max_valence 必须是整数", location=where)
    x2d = raw.get("x")
    y2d = raw.get("y")
    return Atom(
        id=atom_id,
        element=element,
        aromatic=bool(raw.get("aromatic", False)),
        formal_charge=charge,
        acceptor=raw.get("acceptor"),
        donor=raw.get("donor"),
        max_valence=max_valence,
        x2d=None if x2d is None else _finite_number(x2d, f"{where}.x"),
        y2d=None if y2d is None else _finite_number(y2d, f"{where}.y"),
    )


def _parse_bond(raw: Any, index: int, molecule_id: str, atom_ids: set[int]) -> Bond:
    where = f"molecule[{molecule_id}].bonds[{index}]"
    if not isinstance(raw, dict):
        fail(E_INPUT_BAD_VALUE, f"{where} 必须是对象", location=where)
    a = _first_present(raw, ("a", "atom1", "from"), "a", where)
    b = _first_present(raw, ("b", "atom2", "to"), "b", where)
    if isinstance(a, bool) or not isinstance(a, int) or isinstance(b, bool) or not isinstance(b, int):
        fail(E_INPUT_BAD_VALUE, f"{where}.a/b 必须是整数编号", location=where)
    if a == b:
        fail(E_INPUT_SELF_BOND, f"{where} 出现自环键", atom_id=a, location=where)
    if a not in atom_ids:
        fail(E_INPUT_UNKNOWN_ATOM_REF, f"{where} 引用了不存在的原子 {a}", atom_id=a)
    if b not in atom_ids:
        fail(E_INPUT_UNKNOWN_ATOM_REF, f"{where} 引用了不存在的原子 {b}", atom_id=b)
    order_raw = raw.get(
        "order",
        raw.get("bond_order", "aromatic" if raw.get("aromatic", False) else 1),
    )
    if isinstance(order_raw, str):
        normalized = order_raw.strip().lower()
        if normalized in {"aromatic", "ar", "1.5"}:
            order = 1.5
            aromatic = True
        elif normalized in {"single", "s", "1"}:
            order = 1.0
            aromatic = bool(raw.get("aromatic", False))
        elif normalized in {"double", "d", "2"}:
            order = 2.0
            aromatic = bool(raw.get("aromatic", False))
        elif normalized in {"triple", "t", "3"}:
            order = 3.0
            aromatic = bool(raw.get("aromatic", False))
        else:
            fail(E_INPUT_BAD_VALUE, f"{where}.order 无法识别", value=order_raw)
    else:
        order = _finite_number(order_raw, f"{where}.order")
        aromatic = bool(raw.get("aromatic", order == 1.5))
    if order not in {1.0, 1.5, 2.0, 3.0}:
        fail(E_INPUT_BAD_VALUE, f"{where}.order 必须是 1、1.5、2 或 3", value=order)
    if order == 1.5:
        aromatic = True
    return Bond(a=a, b=b, order=order, aromatic=aromatic)


def parse_molecule(raw: Any, source_path: str | None = None, default_id: str | None = None) -> Molecule:
    if not isinstance(raw, dict):
        fail(E_INPUT_BAD_VALUE, "分子 JSON 顶层必须是对象", source=source_path)
    molecule_id = raw.get("id", default_id)
    if not molecule_id:
        fail(
            E_INPUT_MISSING_FIELD,
            "分子缺少 id，且无法从文件名推断",
            field="id",
            source=source_path,
        )
    molecule_id = str(molecule_id)
    raw_atoms = _required(raw, "atoms", f"molecule[{molecule_id}]")
    raw_bonds = _required(raw, "bonds", f"molecule[{molecule_id}]")
    if not isinstance(raw_atoms, list) or not raw_atoms:
        fail(
            E_INPUT_BAD_VALUE,
            "atoms 必须是非空数组",
            molecule_id=molecule_id,
            field="atoms",
        )
    if not isinstance(raw_bonds, list):
        fail(E_INPUT_BAD_VALUE, "bonds 必须是数组", molecule_id=molecule_id, field="bonds")
    atoms = [_parse_atom(item, idx, molecule_id) for idx, item in enumerate(raw_atoms)]
    atom_ids: set[int] = set()
    for idx, atom in enumerate(atoms):
        if atom.id in atom_ids:
            fail(
                E_INPUT_DUPLICATE_ATOM_ID,
                f"原子编号 {atom.id} 重复",
                molecule_id=molecule_id,
                atom_id=atom.id,
                location=f"atoms[{idx}]",
            )
        atom_ids.add(atom.id)
    bonds = [_parse_bond(item, idx, molecule_id, atom_ids) for idx, item in enumerate(raw_bonds)]
    seen_bonds: set[tuple[int, int]] = set()
    for idx, bond in enumerate(bonds):
        if bond.key in seen_bonds:
            fail(
                E_INPUT_DUPLICATE_BOND,
                f"原子对 {bond.key} 存在重复键定义",
                molecule_id=molecule_id,
                atom_ids=list(bond.key),
                location=f"bonds[{idx}]",
            )
        seen_bonds.add(bond.key)
    return Molecule(
        id=molecule_id,
        atoms=atoms,
        bonds=bonds,
        name=raw.get("name"),
        source_path=source_path,
    )


def load_molecule_file(path: str | Path) -> list[Molecule]:
    """Load one molecule, or a manifest containing several molecules."""

    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        fail(E_FILE_NOT_FOUND, f"分子文件不存在: {path}", path=str(path))
    except IsADirectoryError:
        fail(E_INPUT_BAD_VALUE, f"分子路径是目录而不是文件: {path}", path=str(path))
    except OSError as exc:
        fail(E_INPUT_BAD_VALUE, f"无法读取分子文件: {exc}", path=str(path))
    try:
        import json

        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(
            E_INPUT_BAD_JSON,
            f"分子 JSON 无法解析: {path}",
            path=str(path),
            line=exc.lineno,
            column=exc.colno,
            reason=exc.msg,
        )
    if isinstance(data, list):
        return [
            parse_molecule(item, str(path), f"{path.stem}_{idx + 1}")
            for idx, item in enumerate(data)
        ]
    if isinstance(data, dict) and isinstance(data.get("candidates"), list):
        entries = data["candidates"]
        if all(isinstance(item, str) for item in entries):
            molecules: list[Molecule] = []
            for entry in entries:
                candidate_path = Path(entry)
                if not candidate_path.is_absolute():
                    candidate_path = path.parent / candidate_path
                molecules.extend(load_molecule_file(candidate_path))
            return molecules
        return [
            parse_molecule(item, str(path), f"{path.stem}_{idx + 1}")
            for idx, item in enumerate(entries)
        ]
    if isinstance(data, dict) and isinstance(data.get("molecules"), list):
        entries = data["molecules"]
        molecules = []
        for entry in entries:
            if isinstance(entry, str):
                candidate_path = Path(entry)
                if not candidate_path.is_absolute():
                    candidate_path = path.parent / candidate_path
                molecules.extend(load_molecule_file(candidate_path))
            else:
                molecules.append(
                    parse_molecule(entry, str(path), f"{path.stem}_{len(molecules) + 1}")
                )
        return molecules
    return [parse_molecule(data, str(path), path.stem)]


def load_molecules(paths: Iterable[str | Path]) -> list[Molecule]:
    molecules: list[Molecule] = []
    seen_ids: set[str] = set()
    for path in paths:
        candidate_path = Path(path)
        if candidate_path.is_dir():
            files = sorted(candidate_path.glob("*.json"))
            if not files:
                fail(
                    E_INPUT_MISSING_FIELD,
                    f"分子目录中没有 JSON 文件: {candidate_path}",
                    path=str(candidate_path),
                )
        else:
            files = [candidate_path]
        for molecule in (molecule for file in files for molecule in load_molecule_file(file)):
            if molecule.id in seen_ids:
                fail(
                    E_INPUT_BAD_VALUE,
                    f"候选分子 id 重复: {molecule.id}",
                    molecule_id=molecule.id,
                )
            seen_ids.add(molecule.id)
            molecules.append(molecule)
    if not molecules:
        fail(E_INPUT_MISSING_FIELD, "没有读取到任何候选分子", field="molecules")
    return molecules
