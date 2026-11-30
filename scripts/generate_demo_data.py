"""Generate the bundled synthetic demonstration screening data."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from rdkit import Chem
from rdkit.Chem import Crippen, Descriptors, Lipinski


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


EXPLICIT_SMILES = [
    "CCO",
    "CC(=O)O",
    "CC(C)O",
    "CC(C)(C)O",
    "CC(=O)C",
    "CC(=O)CC(=O)C",
    "CC(=O)N",
    "CC(=O)NC",
    "CC(=O)N(C)C",
    "CC(=O)OCC",
    "CCOC(=O)C",
    "CC#N",
    "N#Cc1ccccc1",
    "c1ccccc1",
    "c1ccncc1",
    "c1ccncc1C(=O)O",
    "c1ccc(O)cc1",
    "c1ccc(N)cc1",
    "c1ccc(F)cc1",
    "c1ccc(Cl)cc1",
    "c1ccc(Br)cc1",
    "c1ccc(C)cc1",
    "c1ccc(CC)cc1",
    "c1ccc(CCC)cc1",
    "c1ccc(OC)cc1",
    "c1ccc(OCC)cc1",
    "c1ccc(CO)cc1",
    "c1ccc(CN)cc1",
    "c1ccc(C(=O)O)cc1",
    "c1ccc(CC(=O)O)cc1",
    "c1ccc(C(=O)N)cc1",
    "c1ccc(S(=O)(=O)N)cc1",
    "c1ccc(C#N)cc1",
    "c1ccc(C(F)(F)F)cc1",
    "c1ccc(OC(F)(F)F)cc1",
    "c1ccc(N(C)C)cc1",
    "c1ccc(NC(=O)C)cc1",
    "c1ccc(C(=O)OC)cc1",
    "c1ccc2c(c1)cccc2",
    "c1ccc2ccccc2c1",
    "c1ccc2[nH]ccc2c1",
    "c1ccc2[nH]c3ccccc3c2c1",
    "c1cnc2[nH]ccc2c1",
    "c1ccoc1",
    "c1ccsc1",
    "c1cc[nH]c1",
    "c1ncc[nH]1",
    "c1ncc[nH]1C",
    "C1CCCCC1",
    "C1CCNCC1",
    "C1CCOCC1",
    "C1COCCN1",
    "C1CCN(CC1)C",
    "C1CCN(CC1)C(=O)C",
    "C1CN(CCN1)C",
    "C1CCN(CC1)c2ccccc2",
    "c1ccc(cc1)N2CCN(CC2)C",
    "c1ccc(cc1)N2CCOCC2",
    "c1ccc(cc1)N2CCCC2",
    "c1ccc(cc1)N2CCCCC2",
    "c1ccc(cc1)CN2CCN(CC2)C",
    "c1ccc(cc1)CCN2CCN(CC2)C",
    "CC(=O)N1CCN(CC1)c2ccccc2",
    "O=C(c1ccccc1)N2CCN(CC2)C",
    "CC(=O)Oc1ccccc1C(=O)O",
    "CC(C)Cc1ccc(cc1)C(C)C(=O)O",
    "CN1C=NC2=C1C(=O)N(C(=O)N2C)C",
    "CC(=O)Nc1ccc(O)cc1",
    "O=C(O)c1ccccc1O",
    "CC(N)Cc1ccccc1",
    "CN(C)CCc1ccccc1",
    "CC(=O)NC1=CC=C(C=C1)S(=O)(=O)N",
    "CC(C)CC(=O)O",
    "CCCC",
    "CCCCC",
    "CCCCCC",
    "CCCCCCC",
    "CC(C)CC",
    "CC(C)(C)CC",
    "CCN",
    "CCCN",
    "CCCNC",
    "CCNCC",
    "NCCN",
    "NCCCN",
    "OCCN",
    "OCCCN",
    "COC",
    "COCO",
    "CCOCC",
    "CCOCCO",
    "C1CC1",
    "C1CCC1",
    "C1CCCC1",
    "C1CCCCCC1",
    "CC1CC1",
    "CC1CCC1",
    "CC1CCCC1",
    "CC1CCCCC1",
    "O=C(O)CCN",
    "O=C(O)CCCN",
    "CC(N)C(=O)O",
    "N[C@@H](Cc1ccccc1)C(=O)O",
    "N[C@@H](CO)C(=O)O",
    "O=C(O)C1CCCCC1",
    "O=C(O)c1ccncc1",
    "CCOc1ccccc1",
    "CC(=O)c1ccccc1",
    "CN(C)c1ccccc1",
    "CS(=O)(=O)c1ccccc1",
    "c1ccc(cc1)C(=O)OCc2ccccc2",
    "c1ccc(cc1)NC(=O)OC",
    "c1ccc(cc1)S(=O)(=O)N(C)C",
    "c1ccc(cc1)C(=O)N(C)C",
    "CC(C)NC(=O)c1ccccc1",
    "CC(C)OC(=O)c1ccccc1",
    "c1ccc(cc1)C(=O)NCC",
    "c1ccc(cc1)NC(=O)CC",
    "O=C(N)c1ccc(F)cc1",
    "O=C(N)c1ccc(Cl)cc1",
    "c1cc(F)cc(F)c1",
    "c1cc(Cl)cc(Cl)c1",
    "c1cc(OC)cc(OC)c1",
    "c1cc(N)cc(N)c1",
    "c1cc(C(=O)O)cc(C(=O)O)c1",
    "c1cc(S(=O)(=O)N)cc(S(=O)(=O)N)c1",
]


def _generate_combinatorial() -> list[str]:
    cores = [
        "c1ccccc1",
        "c1ccncc1",
        "c1cccnc1",
        "c1ccncc1",
        "c1ccoc1",
        "c1ccsc1",
        "c1cc[nH]c1",
        "C1CCCCC1",
        "C1CCNCC1",
        "C1CCOCC1",
    ]
    substituents = [
        "C",
        "CC",
        "CCC",
        "O",
        "OC",
        "N",
        "NC",
        "F",
        "Cl",
        "Br",
        "C#N",
        "C(=O)O",
        "C(=O)N",
        "S(=O)(=O)N",
        "C(F)(F)F",
        "OC(F)(F)F",
        "N(C)C",
        "CN(C)C",
        "C(=O)OC",
        "OCC",
        "C(=O)C",
        "NC(=O)C",
    ]
    return [core + substituent for core in cores for substituent in substituents]


def _canonical(smiles: str) -> str | None:
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    return Chem.MolToSmiles(mol, canonical=True, isomericSmiles=True)


def _target(smiles: str) -> float:
    mol = Chem.MolFromSmiles(smiles)
    assert mol is not None
    logp = Crippen.MolLogP(mol)
    mw = Descriptors.MolWt(mol)
    hbd = Lipinski.NumHDonors(mol)
    hba = Lipinski.NumHAcceptors(mol)
    tpsa = Descriptors.TPSA(mol)
    rings = Descriptors.RingCount(mol)
    aromatic = Lipinski.NumAromaticRings(mol)
    heavy = Lipinski.HeavyAtomCount(mol)
    noise = (int(hashlib.sha256(smiles.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF - 0.5) * 0.18
    score = (
        5.2
        + 0.34 * logp
        - 0.0022 * mw
        + 0.22 * rings
        - 0.009 * tpsa
        + 0.12 * hbd
        - 0.055 * hba
        + 0.06 * aromatic
        + 0.018 * heavy
        + noise
    )
    return round(max(0.4, min(9.9, score)), 4)


def _hash_key(smiles: str) -> str:
    return hashlib.sha256(smiles.encode("utf-8")).hexdigest()


def _unique_pool() -> list[str]:
    candidates = EXPLICIT_SMILES + _generate_combinatorial()
    unique: dict[str, str] = {}
    for smiles in candidates:
        canonical = _canonical(smiles)
        if canonical and canonical not in unique:
            unique[canonical] = canonical
    return sorted(unique.values(), key=_hash_key)


def _stratified_splits(rows: list[tuple[str, str, float]]) -> list[tuple[str, str, float, str]]:
    ordered = sorted(rows, key=lambda item: (item[2], _hash_key(item[1])))
    assigned: list[tuple[str, str, float, str]] = []
    for index, row in enumerate(ordered):
        modulo = index % 6
        split = "train" if modulo < 4 else ("validation" if modulo == 4 else "holdout")
        assigned.append((*row, split))
    return assigned


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    pool = _unique_pool()
    if len(pool) < 120:
        raise RuntimeError(f"Only {len(pool)} unique molecules generated.")

    label_smiles = pool[:60]
    validation_smiles = pool[60:84]
    candidate_smiles = pool[84:118]

    labeled_rows = _stratified_splits(
        [(f"L{index + 1:03d}", smiles, _target(smiles)) for index, smiles in enumerate(label_smiles)]
    )
    write_csv(
        DATA / "labeled_set.csv",
        ["id", "smiles", "activity_pIC50", "split"],
        [
            {"id": record_id, "smiles": smiles, "activity_pIC50": target, "split": split}
            for record_id, smiles, target, split in labeled_rows
        ],
    )

    write_csv(
        DATA / "validation_library.csv",
        ["id", "smiles", "activity_pIC50", "note"],
        [
            {
                "id": f"V{index + 1:03d}",
                "smiles": smiles,
                "activity_pIC50": _target(smiles),
                "note": "synthetic_demo_known_property",
            }
            for index, smiles in enumerate(validation_smiles)
        ],
    )

    candidate_rows: list[dict[str, str]] = []
    for index, smiles in enumerate(candidate_smiles, start=1):
        candidate_rows.append(
            {
                "id": f"C{index:03d}",
                "smiles": smiles,
                "supplier": ["vendor_A", "vendor_B", "vendor_C"][index % 3],
            }
        )

    candidate_rows.extend(
        [
            {"id": "C901_salt_form", "smiles": "CC(=O)[O-].[Na+]", "supplier": "vendor_A"},
            {"id": "C902_acid_form", "smiles": "CC(=O)O", "supplier": "vendor_B"},
            {"id": "C903_kekule_benzene", "smiles": "C1=CC=CC=C1", "supplier": "vendor_C"},
            {"id": "C904_aromatic_benzene", "smiles": "c1ccccc1", "supplier": "vendor_A"},
            {"id": "C905_tautomer_enol", "smiles": "CC(O)=CC(=O)C", "supplier": "vendor_B"},
            {"id": "C906_tautomer_diketone", "smiles": "CC(=O)CC(=O)C", "supplier": "vendor_C"},
            {"id": "C907_invalid_bracket", "smiles": "C1CC", "supplier": "vendor_A"},
            {"id": "C908_invalid_text", "smiles": "not_a_smiles", "supplier": "vendor_B"},
            {"id": "C909_empty", "smiles": "", "supplier": "vendor_C"},
            {"id": "C910_too_large", "smiles": "C" * 220, "supplier": "vendor_A"},
            {
                "id": "C911_ood_fluorinated",
                "smiles": "FC(F)(F)C(F)(F)C(F)(F)C(F)(F)C(F)(F)C(F)(F)C(F)(F)F",
                "supplier": "vendor_B",
            },
        ]
    )
    write_csv(
        DATA / "candidate_library.csv",
        ["id", "smiles", "supplier"],
        candidate_rows,
    )

    manifest = {
        "description": "Offline molecular screening demonstration data",
        "target_name": "activity_pIC50",
        "target_direction": "higher_is_better",
        "data_kind": "synthetic_demo_not_experimental_measurements",
        "target_formula_note": (
            "The demo labels are generated from a fixed linear physicochemical proxy plus "
            "deterministic small noise; do not interpret them as wet-lab measurements."
        ),
        "candidate_rows": len(candidate_rows),
        "labeled_rows": len(labeled_rows),
        "validation_rows": len(validation_smiles),
        "split_counts": {
            split: sum(row[3] == split for row in labeled_rows)
            for split in ("train", "validation", "holdout")
        },
    }
    (DATA / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    Path(DATA / "README.md").write_text(
        "\n".join(
            [
                "# 演示数据说明",
                "",
                "本目录数据用于离线验收流水线，不代表真实湿实验活性。",
                "",
                "- `candidate_library.csv`：待筛选候选，含盐形式、芳香/Kekulé、互变异构、",
                "  非法 SMILES、空 SMILES 和超分子量记录。",
                "- `labeled_set.csv`：60 个带 `split` 的合成标注分子。",
                "- `validation_library.csv`：独立人工构造校验集。",
                "- `manifest.json`：数据说明与划分统计。",
                "",
                "目标值由固定的物化性质线性代理公式加确定性小扰动生成；",
                "验收重点是规范化、建模、误差和排序逻辑，而非真实生物活性。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

