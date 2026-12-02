"""Versioned snapshot directories, parameter-version reconciliation and diffs."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from . import SNAPSHOT_SCHEMA
from .config import PipelineConfig, config_from_dict
from .imaging import (
    draw_diff_overlay,
    pixel_diff,
    resize_mask_nearest,
    save_float_view,
    save_gray_u8,
    significant_change_regions,
    sha256_array,
    sha256_file,
)


class SnapshotVersionError(RuntimeError):
    """Raised when an old snapshot's parameter version is rejected for a run."""


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class SnapshotStore:
    def __init__(self, root: str | Path = "snapshots") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "INDEX.json"

    def load_index(self) -> dict:
        if self.index_path.exists():
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        return {"schema": SNAPSHOT_SCHEMA, "snapshots": []}

    def _save_index(self, index: dict) -> None:
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.index_path)

    def next_seq(self) -> int:
        return len(self.load_index()["snapshots"]) + 1

    def create_dir(self, tag: str, param_version: str, seq: int | None = None) -> Path:
        if seq is None:
            seq = self.next_seq()
        safe_tag = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag)[:40]
        name = f"snap_{seq:03d}_{safe_tag}_{param_version[:8]}_{_utc_stamp()}"
        path = self.root / name
        (path / "layers").mkdir(parents=True, exist_ok=True)
        return path

    def register(self, entry: dict) -> None:
        index = self.load_index()
        index["snapshots"].append(entry)
        self._save_index(index)


def _write_npy(path: Path, arr: np.ndarray) -> dict:
    np.save(path, np.asarray(arr, dtype=np.float64))
    return {
        "file": str(path.relative_to(path.parent.parent)),
        "sha256_file": sha256_file(path),
        "sha256_array": sha256_array(np.asarray(arr, dtype=np.float64)),
        "shape": list(arr.shape),
        "dtype": "float64",
    }


def _save_gain_view(path: Path, gain: np.ndarray) -> None:
    view = np.clip(gain / 2.5 * 255.0, 0, 255).astype(np.uint8)
    Image.fromarray(view, mode="L").save(path)


def write_snapshot(store: SnapshotStore, cfg: PipelineConfig, result, *,
                   tag: str | None = None, parent_dir: str | Path | None = None,
                   reuse_plan: dict | None = None,
                   report: dict | None = None) -> Path:
    """Persist every decomposition layer, processed layer, gain, output and report."""
    tag = tag or cfg.tag
    version = cfg.param_version()
    seq = store.next_seq()
    snap = store.create_dir(tag, version, seq=seq)
    layers_dir = snap / "layers"
    artifacts: dict[str, Any] = {}
    provenance: dict[str, str] = {}

    dataset_sha = result.dataset_sha
    for k, lv in enumerate(result.levels):
        for key, arr, stage, view_name in (
            (f"approx_{k}", result.pyramid.approxs[k], "approx", f"approx_{k}_view.png"),
            (f"detail_{k}", lv.detail, "detail", f"detail_{k}_view.png"),
            (f"filtered_detail_{k}", lv.filtered, "filtered_detail",
             f"filtered_detail_{k}_view.png"),
            (f"gain_{k}", lv.gain_map, "gain", f"gain_{k}_view.png"),
            (f"enhanced_detail_{k}", lv.enhanced, "enhanced_detail",
             f"enhanced_detail_{k}_view.png"),
        ):
            meta = _write_npy(layers_dir / f"{key}.npy", arr)
            meta["param_hash"] = cfg.layer_param_hash(stage, k, dataset_sha)
            artifacts[key] = meta
            if key.startswith("gain_"):
                _save_gain_view(layers_dir / view_name, arr)
            elif key.startswith("approx_"):
                save_gray_u8(layers_dir / view_name, arr)
            else:
                save_float_view(layers_dir / view_name, arr)
        prov = (reuse_plan or {}).get("provenance", {}).get(f"filtered_detail_{k}")
        provenance[f"filtered_detail_{k}"] = prov or "recomputed"
        provenance[f"enhanced_detail_{k}"] = prov or "recomputed"

    top_key = f"approx_{cfg.pyramid.levels}"
    top_arr = result.pyramid.approxs[cfg.pyramid.levels]
    artifacts[top_key] = _write_npy(layers_dir / f"{top_key}.npy", top_arr)
    artifacts[top_key]["param_hash"] = cfg.layer_param_hash("approx", cfg.pyramid.levels, dataset_sha)
    save_gray_u8(layers_dir / f"{top_key}_view.png", top_arr)

    save_gray_u8(snap / "enhanced.png", result.enhanced_u8)
    np.save(snap / "enhanced_float.npy", result.enhanced_float)

    params_doc = {
        "param_schema": "cavity-bench.params/v1",
        "param_version": version,
        "config": cfg.canonical_dict(),
        "decomposition": [info.to_dict() for info in result.pyramid.infos],
    }
    (snap / "params.json").write_text(
        json.dumps(params_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (snap / "decomposition_params.json").write_text(
        json.dumps({"param_version": version,
                    "levels": params_doc["decomposition"]},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = report or result.report
    (snap / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from .report import render_markdown
    (snap / "report.md").write_text(render_markdown(report), encoding="utf-8")
    (snap / "metrics.json").write_text(
        json.dumps(report["metrics"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if reuse_plan is not None:
        (snap / "reuse_plan.json").write_text(
            json.dumps(reuse_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "dir": snap.name,
        "tag": tag,
        "created_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "param_version": version,
        "param_schema": "cavity-bench.params/v1",
        "parent_dir": Path(parent_dir).name if parent_dir else None,
        "dataset_sha256_cavity": dataset_sha,
        "seed": cfg.seed,
        "pyramid_levels": cfg.pyramid.levels,
        "boundary": cfg.pyramid.boundary,
        "artifacts": artifacts,
        "provenance": provenance,
        "reuse_plan_present": reuse_plan is not None,
        "enhanced_png_sha256": sha256_file(snap / "enhanced.png"),
    }
    (snap / "snapshot_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    store.register({
        "seq": seq,
        "dir": snap.name,
        "tag": tag,
        "param_version": version,
        "created_at_utc": manifest["created_at_utc"],
        "parent_dir": manifest["parent_dir"],
        "pyramid_levels": cfg.pyramid.levels,
        "enhanced_sha256": manifest["enhanced_png_sha256"],
    })
    return snap


def load_manifest(snap_dir: str | Path) -> dict:
    snap_dir = Path(snap_dir)
    return json.loads((snap_dir / "snapshot_manifest.json").read_text(encoding="utf-8"))


def load_snapshot_config(snap_dir: str | Path) -> PipelineConfig:
    doc = json.loads((Path(snap_dir) / "params.json").read_text(encoding="utf-8"))
    return config_from_dict(doc["config"])


def load_artifact_array(snap_dir: str | Path, key: str) -> np.ndarray:
    manifest = load_manifest(snap_dir)
    rel = manifest["artifacts"][key]["file"]
    return np.load(Path(snap_dir) / rel)


def changed_config_paths(old_cfg: PipelineConfig, new_cfg: PipelineConfig) -> list[str]:
    old = old_cfg.parameter_dict()
    new = new_cfg.parameter_dict()
    changes: list[str] = []

    def walk(a: Any, b: Any, prefix: str) -> None:
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                path = f"{prefix}.{key}" if prefix else key
                if key not in a:
                    changes.append(f"{path} (added)")
                elif key not in b:
                    changes.append(f"{path} (removed)")
                else:
                    walk(a[key], b[key], path)
        elif isinstance(a, list) and isinstance(b, list):
            if a != b:
                changes.append(f"{prefix} (list changed: len {len(a)} -> {len(b)})")
        elif a != b:
            changes.append(f"{prefix}: {a!r} -> {b!r}")

    walk(old, new, "")
    return changes


def version_audit(parent_dir: str | Path, cfg_new: PipelineConfig) -> dict:
    """Identify parameter-version drift between an old snapshot and current config."""
    parent_dir = Path(parent_dir)
    manifest = load_manifest(parent_dir)
    old_cfg = load_snapshot_config(parent_dir)
    old_version = manifest["param_version"]
    new_version = cfg_new.param_version()
    changes = changed_config_paths(old_cfg, cfg_new)
    return {
        "old_snapshot": parent_dir.name,
        "old_param_version": old_version,
        "new_param_version": new_version,
        "global_version_match": old_version == new_version,
        "changed_parameter_paths": changes,
        "stale_snapshot_rejected_for_strict_load": old_version != new_version,
        "rule": "全局参数版本不一致时，严格加载拒绝把旧快照层结果直接参与当前重构；"
                "增量引擎改用逐层 param_hash 对账，仅复用哈希匹配的层。",
    }


def strict_load_for_reconstruction(parent_dir: str | Path, cfg_new: PipelineConfig) -> dict:
    audit = version_audit(parent_dir, cfg_new)
    if not audit["global_version_match"]:
        raise SnapshotVersionError(
            f"快照 {audit['old_snapshot']} 参数版本 {audit['old_param_version'][:12]} "
            f"与当前 {audit['new_param_version'][:12]} 不一致；"
            f"过期层结果已被拒绝参与重构。变更: {audit['changed_parameter_paths'][:6]}"
        )
    return audit


def reconcile_cache(parent_dir: str | Path, cfg_new: PipelineConfig,
                   dataset_sha: str) -> dict[str, Any]:
    """Per-layer content-hash reconciliation for incremental recomputation."""
    parent_dir = Path(parent_dir)
    manifest = load_manifest(parent_dir)
    parent_cfg = load_snapshot_config(parent_dir)
    audit = version_audit(parent_dir, cfg_new)
    artifacts = manifest["artifacts"]
    n_new = cfg_new.pyramid.levels
    n_old = parent_cfg.pyramid.levels

    plan_levels: list[dict[str, Any]] = []
    stale_rejected: list[str] = []
    reused: list[str] = []

    def check(key: str, stage: str, level: int) -> dict:
        expected = cfg_new.layer_param_hash(stage, level, dataset_sha)
        art = artifacts.get(key)
        if art is None:
            return {"key": key, "status": "missing", "expected_param_hash": expected}
        file_path = parent_dir / art["file"]
        file_ok = file_path.exists() and sha256_file(file_path) == art["sha256_file"]
        hash_ok = art.get("param_hash") == expected
        if file_ok and hash_ok:
            reused.append(key)
            return {"key": key, "status": "reuse", "parent_file": str(file_path),
                    "param_hash": expected, "file_integrity": "ok"}
        stale_rejected.append(key)
        reason = "param_hash_mismatch" if not hash_ok else "file_missing_or_corrupt"
        return {"key": key, "status": "stale", "reason": reason,
                "expected_param_hash": expected,
                "actual_param_hash": art.get("param_hash"),
                "file_integrity": "ok" if file_ok else "bad"}

    for k in range(n_new):
        entry: dict[str, Any] = {"level": k}
        entry["approx"] = check(f"approx_{k}", "approx", k)
        entry["detail"] = check(f"detail_{k}", "detail", k)
        entry["filtered_detail"] = check(f"filtered_detail_{k}", "filtered_detail", k)
        entry["gain"] = check(f"gain_{k}", "gain", k)
        entry["enhanced_detail"] = check(f"enhanced_detail_{k}", "enhanced_detail", k)
        plan_levels.append(entry)
    top_key = f"approx_{n_new}"
    top_entry = check(top_key, "approx", n_new)

    provenance: dict[str, str] = {}
    for entry in plan_levels:
        k = entry["level"]
        fstatus = entry["filtered_detail"]["status"]
        if fstatus == "reuse":
            provenance[f"filtered_detail_{k}"] = f"reused_from:{parent_dir.name}/layers/filtered_detail_{k}.npy"
            provenance[f"enhanced_detail_{k}"] = f"derived_from_reused_filtered_k{k}"
        else:
            provenance[f"filtered_detail_{k}"] = "recomputed"
            provenance[f"enhanced_detail_{k}"] = "recomputed"

    return {
        "plan_schema": "cavity-bench.reuse-plan/v1",
        "parent_snapshot": parent_dir.name,
        "parent_param_version": audit["old_param_version"],
        "new_param_version": audit["new_param_version"],
        "global_version_match": audit["global_version_match"],
        "changed_parameter_paths": audit["changed_parameter_paths"],
        "parent_levels": n_old,
        "new_levels": n_new,
        "dataset_sha256": dataset_sha,
        "levels": plan_levels,
        "top_approx": top_entry,
        "reused_artifacts": reused,
        "stale_rejected_artifacts": stale_rejected,
        "provenance": provenance,
        "summary": {
            "levels_filtered_reused": [e["level"] for e in plan_levels
                                        if e["filtered_detail"]["status"] == "reuse"],
            "levels_filtered_recomputed": [e["level"] for e in plan_levels
                                           if e["filtered_detail"]["status"] != "reuse"],
        },
    }


def compare_enhanced_images(old_snap: str | Path, new_snap: str | Path,
                           csv_path: str | Path, overlay_path: str | Path | None = None,
                            label_old: str = "old", label_new: str = "new",
                            zone_masks: dict[str, np.ndarray] | None = None,
                            change_threshold: int = 8) -> dict:
    old_img = load_gray_u8_local(Path(old_snap) / "enhanced.png")
    new_img = load_gray_u8_local(Path(new_snap) / "enhanced.png")
    report = pixel_diff(new_img, old_img, csv_path=csv_path, max_regions=0)
    sig = significant_change_regions(old_img, new_img, threshold=change_threshold,
                                     dilate_radius=2, max_regions=30)
    if overlay_path is not None and sig["regions"]:
        draw_diff_overlay(new_img, sig["sig_mask"], sig["regions"], overlay_path)

    zone_stats: dict[str, dict] = {}
    magnitude = sig["magnitude"]
    if zone_masks:
        for name, mask in zone_masks.items():
            mask = np.asarray(mask, dtype=bool)
            if mask.shape != magnitude.shape:
                mask = resize_mask_nearest(mask, magnitude.shape)
            zone_stats[name] = {
                "pixels": int(mask.sum()),
                "mean_abs_delta": float(magnitude[mask].mean()),
                "max_abs_delta": int(magnitude[mask].max()),
                "changed_fraction": float((magnitude[mask] > 0).mean()),
                "significant_change_fraction": float(
                    (magnitude[mask] >= change_threshold).mean()),
            }
    result = {
        "comparison": f"{label_old} -> {label_new}",
        "old_snapshot": Path(old_snap).name,
        "new_snapshot": Path(new_snap).name,
        **report.to_dict(),
        "significant_change": {
            "threshold": sig["threshold"],
            "significant_pixels": sig["significant_pixels"],
            "regions_total": sig["regions_total"],
            "regions": sig["regions"],
        },
        "zone_change_stats": zone_stats,
    }
    # The exact per-pixel manifest stays in the CSV; the localized regions are
    # the semantically meaningful significant-change clusters.
    result["raw_diff_component_count"] = result.pop("regions_total")
    result["regions"] = sig["regions"]
    result["regions_total"] = sig["regions_total"]
    return result


def equivalence_check(incremental_snap: str | Path, full_snap: str | Path,
                     out_json: str | Path) -> dict:
    inc = Path(incremental_snap)
    full = Path(full_snap)
    inc_u8 = load_gray_u8_local(inc / "enhanced.png")
    full_u8 = load_gray_u8_local(full / "enhanced.png")
    out_json = Path(out_json)
    csv_path = out_json.parent / "equivalence_diff_pixels.csv"
    diff = pixel_diff(inc_u8, full_u8, csv_path=csv_path, max_regions=50)
    inc_float = np.load(inc / "enhanced_float.npy")
    full_float = np.load(full / "enhanced_float.npy")
    float_max_diff = float(np.max(np.abs(inc_float - full_float)))
    result = {
        "check_schema": "cavity-bench.equivalence/v1",
        "incremental_snapshot": inc.name,
        "full_snapshot": full.name,
        "uint8_pixel_exact": diff.count == 0 and inc_u8.shape == full_u8.shape,
        "differing_pixels": diff.count,
        "total_pixels": diff.total,
        "max_abs_uint8_diff": diff.max_abs_diff,
        "float64_max_abs_diff": float_max_diff,
        "diff_pixels_csv": diff.pixels_csv,
        "diff_regions": diff.regions,
        "diff_regions_total": diff.regions_total,
        "conclusion": ("局部重算（仅受影响层级）与最终参数全量重算的增强图逐像素一致，"
                       "增量链路与全量链路等价。"
                       if diff.count == 0 and float_max_diff == 0.0
                       else "存在差异，需检查层级缓存哈希与重算范围。"),
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def load_gray_u8_local(path: Path) -> np.ndarray:
    from .imaging import load_gray_u8
    return load_gray_u8(path)


def copy_snapshot_for_archive(src: str | Path, dst: str | Path) -> None:
    shutil.copytree(src, dst)
