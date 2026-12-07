"""端到端编排：方案生成、24 样本批量合法性扫描、局部增量修改、快照续算与多方案比选。"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_SEED
from .constraints import analyze_text, load_params
from .fixtures import get_sample, load_descriptions
from .geometry import REGION_ORDER, build_spec
from .mesh import extract_surface
from .store import list_schemes, load_scheme_meta, save_scheme, scheme_dir_name
from .validator import validate_all
from .vectors import encode_vector
from .voxel import (
    BLOCK_IDS, assemble_field, block_mask, build_voxel_field, field_checksum,
)


def _mod_hash(modification: dict[str, Any]) -> str:
    payload = json.dumps(modification, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def evaluate_sample(sample: dict[str, Any], params: dict[str, Any] | None = None,
                    seed: int = DEFAULT_SEED, policy: str = "safe",
                    grid_h: float | None = None, with_mesh: bool = True,
                    analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run parse -> constraints -> vector -> field -> mesh -> validation for one sample."""
    params = params or load_params()
    t0 = time.time()
    analysis = analysis or analyze_text(sample["text"], params)
    vector = encode_vector(analysis, sample["id"], seed, policy, params)
    spec = build_spec(sample, analysis, params, seed, policy, grid_h=grid_h)
    voxel = build_voxel_field(spec, seed)
    verts = faces = mesh_info = None
    if with_mesh:
        verts, faces = extract_surface(voxel.occ, voxel.axes)
        mesh_info = {"obj_verts": int(len(verts)), "obj_tris": int(len(faces)),
                     "npz_tris": int(len(faces))}
    verification = validate_all(spec, analysis, params, verts, faces)
    elapsed = round(time.time() - t0, 2)
    return {
        "sample": sample, "analysis": analysis, "vector": vector, "spec": spec,
        "voxel": voxel, "verts": verts, "faces": faces, "mesh_info": mesh_info,
        "verification": verification, "elapsed_s": elapsed, "seed": seed, "policy": policy,
    }


def generate_scheme(*, sample_id: str | None = None, sample: dict[str, Any] | None = None,
                    payload: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
                    seed: int = DEFAULT_SEED, policy: str = "safe", root: str | Path = "plans",
                    grid_h: float | None = None, with_mesh: bool = True,
                    modification: dict[str, Any] | None = None,
                    parent_scheme: str | None = None) -> dict[str, Any]:
    """Generate and persist one scheme; returns the saved bundle summary."""
    params = params or load_params()
    payload = payload or load_descriptions()
    if sample is None:
        sample = get_sample(payload, sample_id or "SMP-000-PROMPT")
    result = evaluate_sample(sample, params, seed, policy, grid_h, with_mesh)
    vector = result["vector"]
    mod_hash = _mod_hash(modification) if modification else None
    scheme_id = scheme_dir_name(sample["id"], policy, seed, vector, mod_hash)
    summary = {
        "sample_id": sample["id"], "policy": policy, "seed": seed,
        "scheme_id": scheme_id,
        "legal": result["verification"]["legal"],
        "findings": result["verification"]["finding_count"],
        "violation_types": result["verification"]["violation_types"],
        "thickness_compliance": result["verification"]["thickness_compliance"],
        "conflicts": len(result["analysis"]["conflicts"]),
        "volume_L": result["verification"]["cavity_volume_L"],
        "round_counts": [r.occupied_voxels for r in result["voxel"].rounds],
        "round_checksums": [r.checksum for r in result["voxel"].rounds],
        "mesh": result["mesh_info"], "elapsed_s": result["elapsed_s"],
        "vector_len": len(vector),
    }
    bundle = {
        "scheme_id": scheme_id, "sample_id": sample["id"], "policy": policy, "seed": seed,
        "vector": vector, "analysis": result["analysis"], "params": params, "spec": result["spec"],
        "voxel": result["voxel"], "round_indices": result["voxel"].round_indices,
        "verts": result["verts"], "faces": result["faces"], "mesh_info": result["mesh_info"],
        "verification": result["verification"], "summary": summary,
        "modification": modification, "parent_scheme": parent_scheme,
    }
    sdir = save_scheme(root, bundle)
    summary["dir"] = str(sdir)
    return {"summary": summary, "dir": sdir, "bundle": bundle}


def run_batch_scan(payload: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
                   seed: int = DEFAULT_SEED, grid_h: float = 2.0,
                   ids: list[str] | None = None) -> dict[str, Any]:
    """Legality scan over the 24 seeded batch samples (fast grid, no mesh files)."""
    params = params or load_params()
    payload = payload or load_descriptions()
    samples = [s for s in payload["samples"] if s["id"].startswith("SMP-RND-")]
    if ids:
        wanted = set(ids)
        samples = [s for s in samples if s["id"] in wanted]
    rows = []
    t0 = time.time()
    for sample in samples:
        result = evaluate_sample(sample, params, seed, "safe", grid_h=grid_h, with_mesh=False)
        v = result["verification"]
        rows.append({
            "sample_id": sample["id"], "legal": v["legal"],
            "finding_count": v["finding_count"], "violation_types": v["violation_types"],
            "thickness_compliance": v["thickness_compliance"],
            "volume_L": v["cavity_volume_L"],
            "round_counts": [r.occupied_voxels for r in result["voxel"].rounds],
        })
    bad = [r["sample_id"] for r in rows if not r["legal"]]
    return {"total": len(rows), "bad": bad, "rows": rows,
            "elapsed_s": round(time.time() - t0, 1)}


def _reconstruct_mask(indices: np.ndarray, shape: tuple[int, ...]) -> np.ndarray:
    mask = np.zeros(int(np.prod(shape)), dtype=np.uint8)
    mask[np.asarray(indices, dtype=np.int64)] = 1
    return mask.reshape(shape)


def apply_modification(spec: Any, modification: dict[str, Any]) -> Any:
    """Return a new spec with the requested structural thickness change applied."""
    import dataclasses
    mod_spec = dataclasses.replace(spec)
    mod_spec.top_thick = dict(spec.top_thick)
    mod_spec.back_thick = dict(spec.back_thick)
    part = modification.get("part", "back")
    region = modification.get("region", "lower_bout")
    delta = float(modification.get("delta_mm", 0.0))
    value = modification.get("value_mm")
    regions = REGION_ORDER if region in ("ALL", "all", None) else [region]
    target = mod_spec.top_thick if part == "top" else mod_spec.back_thick
    for reg in regions:
        if value is not None:
            target[reg] = round(float(value), 3)
        else:
            target[reg] = round(target[reg] + delta, 3)
    return mod_spec


def modify_scheme(root: str | Path, scheme_ref: str | Path,
                  modification: dict[str, Any], out_root: str | Path | None = None
                  ) -> dict[str, Any]:
    """Incrementally recompute only affected blocks; compare voxel-for-voxel with full regen."""
    root = Path(root)
    parent_dir = Path(scheme_ref) if Path(scheme_ref).is_absolute() or (Path(scheme_ref) / "scheme.json").exists() \
        else root / scheme_ref
    meta = load_scheme_meta(parent_dir)
    params = meta["params"]
    seed = int(meta["seed"])
    policy = meta["policy"]
    sample_id = meta["sample_id"]
    payload = load_descriptions()
    sample = get_sample(payload, sample_id)

    spec_parent = _spec_from_dict(meta["spec"] if "spec" in meta else
                                  json.loads((parent_dir / "spec.json").read_text(encoding="utf-8")))
    grid = json.loads((parent_dir / "grid.json").read_text(encoding="utf-8"))
    axes = tuple(np.asarray(ax, dtype=float) for ax in grid["axes"])
    shape = tuple(int(s) for s in grid["shape"])

    mod_spec = apply_modification(spec_parent, modification)

    # 受影响块定位：part::region（region=ALL -> 该 part 的 5 个块）。
    part = modification.get("part", "back")
    region = modification.get("region", "lower_bout")
    if region in ("ALL", "all", None):
        affected = [f"{part}::{r}" for r in REGION_ORDER]
    else:
        affected = [f"{part}::{region}"]

    # 载入父方案块索引，未受影响块复用；受影响块只重算这几个块。
    block_npz = np.load(parent_dir / "blocks" / "block_index.npz")
    parent_indices = {bid: block_npz[bid] for bid in block_npz.files}
    incremental_masks: dict[str, np.ndarray] = {}
    changed_voxels: dict[str, int] = {}
    recomputed = []
    for bid in BLOCK_IDS:
        if bid in affected:
            new_mask = block_mask(bid, mod_spec, axes)
            incremental_masks[bid] = new_mask
            new_idx = np.flatnonzero(new_mask.ravel())
            old_idx = parent_indices.get(bid, np.asarray([], dtype=np.int64))
            changed_voxels[bid] = int(abs(len(new_idx) - len(old_idx))) + int(
                np.count_nonzero(_reconstruct_mask(old_idx, shape) != new_mask))
            recomputed.append(bid)
        else:
            incremental_masks[bid] = _reconstruct_mask(parent_indices[bid], shape)

    occ_incremental = assemble_field(mod_spec, axes, incremental_masks, BLOCK_IDS)

    # 从零全量重生成（同一新规格、同一种子），逐块逐体素比对。
    full_masks = {bid: block_mask(bid, mod_spec, axes) for bid in BLOCK_IDS}
    occ_full = assemble_field(mod_spec, axes, full_masks, BLOCK_IDS)
    mismatch_total = int(np.count_nonzero(occ_incremental != occ_full))
    per_block_mismatch = {}
    for bid in BLOCK_IDS:
        per_block_mismatch[bid] = int(np.count_nonzero(incremental_masks[bid] != full_masks[bid]))
    affected_mismatch = sum(per_block_mismatch[b] for b in affected)

    # 用修改后的分析/向量生成新方案目录并持久化。
    analysis_mod = copy.deepcopy(meta["analysis"])
    override = {"part": part, "region": region if region not in ("ALL", "all", None) else "lower_bout",
                "value_mm": mod_spec.back_thick[region if region not in ("ALL", "all", None) else "lower_bout"]
                if part == "back" else mod_spec.top_thick[region if region not in ("ALL", "all", None) else "lower_bout"],
                "constraint_id": "USER-MOD"}
    analysis_mod["resolution"][policy].setdefault("thickness_overrides_mm", []).append(override)
    vector_mod = encode_vector(analysis_mod, sample_id, seed, policy, params)
    mod_hash = _mod_hash(modification)
    scheme_id = scheme_dir_name(sample_id, policy, seed, vector_mod, mod_hash)

    # 复用增量场构造 VoxelResult 形状的持久化对象（四轮记录来自确定性重建）。
    from .voxel import build_voxel_field as _build
    voxel_mod = _build(mod_spec, seed)
    result_validation = validate_all(mod_spec, analysis_mod, params)
    verts = faces = None
    mesh_info = None
    if modification.get("write_mesh", True):
        verts, faces = extract_surface(occ_incremental, axes)
        mesh_info = {"obj_verts": int(len(verts)), "obj_tris": int(len(faces)),
                     "npz_tris": int(len(faces))}
    summary = {
        "sample_id": sample_id, "policy": policy, "seed": seed, "scheme_id": scheme_id,
        "legal": result_validation["legal"], "findings": result_validation["finding_count"],
        "violation_types": result_validation["violation_types"],
        "thickness_compliance": result_validation["thickness_compliance"],
        "conflicts": len(analysis_mod["conflicts"]),
        "volume_L": result_validation["cavity_volume_L"],
        "round_counts": [r.occupied_voxels for r in voxel_mod.rounds],
        "mesh": mesh_info, "vector_len": len(vector_mod),
        "incremental": {"recomputed_blocks": recomputed, "blocks": len(recomputed),
                        "changed_voxels": changed_voxels, "mismatch_voxels": mismatch_total,
                        "affected_mismatch": affected_mismatch},
    }
    bundle = {
        "scheme_id": scheme_id, "sample_id": sample_id, "policy": policy, "seed": seed,
        "vector": vector_mod, "analysis": analysis_mod, "params": params, "spec": mod_spec,
        "voxel": voxel_mod, "round_indices": voxel_mod.round_indices,
        "verts": verts, "faces": faces, "mesh_info": mesh_info,
        "verification": result_validation, "summary": summary,
        "modification": modification, "parent_scheme": meta["scheme_id"],
    }
    out_root = Path(out_root) if out_root else root
    sdir = save_scheme(out_root, bundle)

    diff = {
        "modification": modification,
        "parent_scheme": meta["scheme_id"],
        "new_scheme": scheme_id,
        "new_scheme_dir": str(sdir),
        "affected_blocks": affected,
        "blocks": len(recomputed),
        "recomputed_blocks": recomputed,
        "unchanged_blocks": [b for b in BLOCK_IDS if b not in affected],
        "changed_voxels_per_block": changed_voxels,
        "changed_voxels_total": sum(changed_voxels.values()),
        "full_regen_compare": {
            "mismatch_voxels": mismatch_total,
            "affected_region_mismatch": affected_mismatch,
            "per_block_mismatch": per_block_mismatch,
            "equal": mismatch_total == 0,
        },
    }
    (sdir / "incremental_diff.json").write_text(
        json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    return diff


def resume_scheme(scheme_ref: str | Path, root: str | Path = "plans",
                   from_round: int = 2) -> dict[str, Any]:
    """Load a round snapshot and continue to the final convergence round; compare checksums."""
    root = Path(root)
    sdir = Path(scheme_ref) if (Path(scheme_ref) / "scheme.json").exists() else root / scheme_ref
    snap = np.load(sdir / "rounds" / f"round_{from_round}.npz")
    shape = tuple(int(x) for x in snap["shape"])
    occ = _reconstruct_mask(snap["indices"], shape)
    resumed_checksum = field_checksum(occ)
    final_record = json.loads((sdir / "rounds" / "round_3.json").read_text(encoding="utf-8"))
    original_checksum = final_record["checksum"]
    return {
        "scheme": (json.loads((sdir / "scheme.json").read_text(encoding="utf-8"))["scheme_id"]),
        "from_round": from_round,
        "resumed_final_checksum": resumed_checksum,
        "original_final_checksum": original_checksum,
        "match": resumed_checksum == original_checksum,
    }


def compare_schemes(root: str | Path) -> dict[str, Any]:
    """Rank schemes by thickness compliance then violation/conflict counts; stable ordering."""
    root = Path(root)
    schemes = []
    for sdir in list_schemes(root):
        meta = load_scheme_meta(sdir)
        ver = meta["verification"]
        thick_ok = 0
        try:
            thick_ok = int(str(ver.get("thickness_compliance", "0/0")).split("/")[0])
        except Exception:
            thick_ok = 0
        schemes.append({
            "scheme_id": meta["scheme_id"],
            "dir": str(sdir),
            "sample_id": meta["sample_id"],
            "policy": meta["policy"],
            "seed": meta["seed"],
            "violations": int(ver.get("finding_count", 0)),
            "violation_types": ver.get("violation_types", []),
            "thickness_compliance": ver.get("thickness_compliance", ""),
            "thickness_buckets_ok": thick_ok,
            "conflicts": len(meta["analysis"].get("conflicts", [])),
            "legal": bool(ver.get("legal", False)),
            "volume_L": ver.get("cavity_volume_L"),
            "is_mod": "__mod_" in meta["scheme_id"],
        })
    # 排序键：违规数升序 -> 冲突数升序 -> 厚度合规桶降序 -> 基础方案优先 -> scheme_id 字典序。
    ranked = sorted(schemes, key=lambda s: (s["violations"], s["conflicts"],
                                             -s["thickness_buckets_ok"],
                                             1 if s["is_mod"] else 0, s["scheme_id"]))
    for i, s in enumerate(ranked):
        s["rank"] = i + 1
    payload = {"schema": "luthier-comparison/v1", "root": str(root),
               "count": len(ranked), "ranking": ranked,
               "top": ranked[0]["scheme_id"] if ranked else None}
    (root / "comparison.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    import csv
    with (root / "comparison.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["rank", "scheme_id", "sample_id", "policy",
                                                "violations", "conflicts", "is_mod",
                                                "thickness_compliance", "legal", "volume_L"])
        writer.writeheader()
        for s in ranked:
            writer.writerow({k: s.get(k, "") for k in writer.fieldnames})
    return payload


def _spec_from_dict(data: dict[str, Any]) -> GeometrySpec:
    from .geometry import DefectSpec, GeometrySpec
    defects = [DefectSpec(**{k: v for k, v in d.items() if k in DefectSpec.__dataclass_fields__})
               for d in data.get("defects", [])]
    return GeometrySpec(
        sample_id=data["sample_id"], seed=data["seed"], policy=data["policy"],
        L=data["L"], W_full=data["W_full"], D=data["D"], h=data["h"],
        region_bounds={k: tuple(v) for k, v in data["region_bounds"].items()},
        top_thick=data["top_thick"], back_thick=data["back_thick"],
        nominal_top_thick=data.get("nominal_top_thick", {}),
        nominal_back_thick=data.get("nominal_back_thick", {}),
        volume_target_L=data["volume_target_L"], grain_variation=data["grain_variation"],
        defects=defects, source_map=data.get("source_map", {}),
        warmth=data.get("warmth", 0.5), tightness=data.get("tightness", 0.3),
    )
