"""方案目录持久化：条件向量/种子/逐轮快照/块索引/网格/表格/核验结论。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import VECTOR_DIM
from .vectors import VECTOR_LAYOUT, vector_hash


SCHEME_FILES = [
    "scheme.json", "constraints.json", "params.json", "spec.json",
    "condition_vector.json", "verification.json",
    "rounds/round_0.json", "rounds/round_1.json", "rounds/round_2.json", "rounds/round_3.json",
    "rounds/round_0.npz", "rounds/round_1.npz", "rounds/round_2.npz", "rounds/round_3.npz",
    "blocks/block_index.npz", "blocks/block_checksums.json", "grid.json",
    "mesh/body.obj", "mesh/body.npz", "mesh/body.stl", "mesh_info.json",
    "tables/thickness_regions.csv", "tables/stations.csv",
    "tables/contour_dimensions.csv",
]


def scheme_dir_name(sample_id: str, policy: str, seed: int, vector: list[float],
                    mod_hash: str | None = None) -> str:
    name = f"{sample_id}__{policy}__s{seed}__{vector_hash(vector)}"
    if mod_hash:
        name += f"__mod_{mod_hash}"
    return name


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False),
                     encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def save_scheme(root: str | Path, bundle: dict[str, Any]) -> Path:
    """Persist a full scheme bundle; returns the scheme directory path."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    sdir = root / bundle["scheme_id"]
    sdir.mkdir(parents=True, exist_ok=True)

    vector = bundle["vector"]
    assert len(vector) == VECTOR_DIM
    _write_json(sdir / "scheme.json", {
        "scheme_id": bundle["scheme_id"],
        "sample_id": bundle["sample_id"],
        "policy": bundle["policy"],
        "seed": bundle["seed"],
        "vector_hash": vector_hash(vector),
        "modification": bundle.get("modification"),
        "parent_scheme": bundle.get("parent_scheme"),
        "created_by": "luthier_geom",
        "summary": bundle.get("summary", {}),
    })
    _write_json(sdir / "constraints.json", bundle["analysis"])
    _write_json(sdir / "params.json", bundle["params"])
    _write_json(sdir / "spec.json", bundle["spec"].to_dict())
    _write_json(sdir / "condition_vector.json", {
        "dim": len(vector), "layout": VECTOR_LAYOUT, "vector": vector,
        "vector_hash": vector_hash(vector),
    })
    _write_json(sdir / "verification.json", bundle["verification"])
    _write_json(sdir / "grid.json", {
        "axes": [list(map(float, ax)) for ax in bundle["voxel"].axes],
        "shape": [int(len(ax)) for ax in bundle["voxel"].axes],
        "spacing_mm": float(bundle["spec"].h),
    })
    _write_json(sdir / "blocks" / "block_checksums.json", bundle["voxel"].block_checksums)

    for record in bundle["voxel"].rounds:
        r = record.round
        _write_json(sdir / "rounds" / f"round_{r}.json", record.to_dict())
        indices = bundle["round_indices"][r]
        np.savez_compressed(sdir / "rounds" / f"round_{r}.npz",
                            indices=np.asarray(indices, dtype=np.int64),
                            shape=np.asarray(bundle["voxel"].occ.shape, dtype=np.int64))

    block_npz = sdir / "blocks" / "block_index.npz"
    block_arrays = {bid: idx for bid, idx in bundle["voxel"].block_index.items()}
    np.savez_compressed(block_npz, **block_arrays)

    mesh_info = bundle.get("mesh_info") or {"skipped": True}
    _write_json(sdir / "mesh_info.json", mesh_info)
    if bundle.get("verts") is not None and bundle.get("faces") is not None:
        from .mesh import write_mesh_bundle
        info = write_mesh_bundle(sdir / "mesh", bundle["verts"], bundle["faces"])
        _write_json(sdir / "mesh_info.json", info)

    region_rows = bundle["verification"]["region_thickness"]
    write_csv(sdir / "tables" / "thickness_regions.csv", region_rows,
              ["region", "part", "station_count", "thick_min_mm", "thick_mean_mm",
               "thick_max_mm", "process_min_mm", "process_max_mm", "compliant"])
    stations = bundle["verification"]["stations"]
    write_csv(sdir / "tables" / "stations.csv", stations,
              ["station_id", "region", "x_bin", "y_fraction", "x_mm", "y_mm",
               "top_thick_mm", "back_thick_mm"])
    contour_dims = bundle["verification"].get("contour_dimensions", [])
    write_csv(sdir / "tables" / "contour_dimensions.csv", contour_dims,
              ["region", "x_start_mm", "x_end_mm", "length_mm",
               "max_half_width_mm", "max_width_mm"])
    return sdir


def load_scheme_meta(sdir: str | Path) -> dict[str, Any]:
    sdir = Path(sdir)
    meta = json.loads((sdir / "scheme.json").read_text(encoding="utf-8"))
    meta["dir"] = str(sdir)
    meta["vector"] = json.loads((sdir / "condition_vector.json").read_text(encoding="utf-8"))["vector"]
    meta["verification"] = json.loads((sdir / "verification.json").read_text(encoding="utf-8"))
    meta["analysis"] = json.loads((sdir / "constraints.json").read_text(encoding="utf-8"))
    meta["params"] = json.loads((sdir / "params.json").read_text(encoding="utf-8"))
    return meta


def list_schemes(root: str | Path) -> list[Path]:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "scheme.json").exists())


def scheme_complete(sdir: str | Path) -> list[str]:
    """Return missing required files (empty list when complete)."""
    sdir = Path(sdir)
    missing = []
    for rel in SCHEME_FILES:
        if not (sdir / rel).exists():
            missing.append(rel)
    return missing
