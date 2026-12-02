"""逐视角可见集合与批次统计的持久化快照。

快照目录包含：

- ``snapshot.json``：格式版本、运行 id、场景/视角集合/遮挡体版本标识、
  配置、逐视角统计与批次元数据；
- ``visibility.npz``：逐视角可见 id、候选 id、分类标签、批次归属与实例变换。

视图应用加载快照时用当前场景的 ``occluder_version`` 校验：不一致即抛出
:class:`StaleSnapshotError` 并拒绝显示过期结果；相机路径调整后旧快照保留，
可通过 :func:`compare_snapshots` 生成两轮可见差异。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .model import Scene, ViewResult

SNAPSHOT_FORMAT = "gardenvis-snapshot/1"


class StaleSnapshotError(RuntimeError):
    """快照的遮挡体几何版本与当前场景不一致。"""


@dataclass
class Snapshot:
    directory: Path
    meta: dict[str, Any]

    @property
    def occluder_version(self) -> str:
        return self.meta["occluder_version"]

    @property
    def view_set_id(self) -> str:
        return self.meta["view_set_id"]

    @property
    def run_id(self) -> str:
        return self.meta["run_id"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def save_snapshot(
    directory: str | Path,
    scene: Scene,
    results: dict[str, ViewResult],
    cfg_dict: dict[str, Any] | None = None,
    run_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Snapshot:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    run_id = run_id or f"{scene.profile}-{_utc_now()}-{scene.occluder_version[:8]}"

    arrays: dict[str, np.ndarray] = {"instance_ids": scene.instances.ids}
    view_meta: list[dict[str, Any]] = []
    batch_meta: list[dict[str, Any]] = []
    for view in sorted(scene.views, key=lambda v: v.index):
        vr = results[view.view_id]
        vid = view.view_id
        arrays[f"visible__{vid}"] = vr.visible_ids.astype(np.int64)
        arrays[f"candidate__{vid}"] = vr.frustum.candidate_ids.astype(np.int64)
        arrays[f"frustum_labels__{vid}"] = vr.frustum.labels.astype(np.int8)
        if vr.occlusion is not None:
            arrays[f"occ_labels__{vid}"] = vr.occlusion.labels.astype(np.int8)
            arrays[f"occ_term__{vid}"] = vr.occlusion.term_level.astype(np.int32)
        arrays[f"batch_assign__{vid}"] = vr.batch_assign.astype(np.int32)
        # 与 visible_ids 对齐的变换
        arrays[f"transforms__{vid}"] = scene.instances.transforms_7(vr.visible_ids)
        vs = vr.summary()
        vs["tradeoff"] = _tradeoff_for(view, scene, vr)
        view_meta.append(vs)
        for b in vr.batches:
            bm = b.to_meta()
            batch_meta.append(bm)

    np.savez_compressed(directory / "visibility.npz", **arrays)
    meta = {
        "format": SNAPSHOT_FORMAT,
        "run_id": run_id,
        "created_utc": _utc_now(),
        "profile": scene.profile,
        "seed": scene.seed,
        "scene_id": scene.scene_id,
        "view_set_id": scene.view_set_id,
        "occluder_version": scene.occluder_version,
        "generator_version": scene.meta.get("generator_version", ""),
        "config": cfg_dict or {},
        "n_instances": len(scene.instances),
        "n_views": len(scene.views),
        "views": view_meta,
        "batches": batch_meta,
        "extra": extra or {},
    }
    (directory / "snapshot.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    pointer = {
        "latest_run_id": run_id,
        "snapshot_dir": str(directory),
        "view_set_id": scene.view_set_id,
        "occluder_version": scene.occluder_version,
        "created_utc": meta["created_utc"],
    }
    (directory.parent / f"latest_{scene.profile}.json").write_text(
        json.dumps(pointer, ensure_ascii=False, indent=2), encoding="utf-8")
    return Snapshot(directory=directory, meta=meta)


def _tradeoff_for(view, scene: Scene, vr: ViewResult) -> list[dict[str, Any]]:
    from .batches import batch_tradeoff_table

    return batch_tradeoff_table(scene.instances, vr.visible_ids)


def load_snapshot(directory: str | Path) -> Snapshot:
    directory = Path(directory)
    meta = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
    return Snapshot(directory=directory, meta=meta)


def load_snapshot_arrays(snap: Snapshot) -> np.lib.npyio.NpzFile:
    return np.load(snap.directory / "visibility.npz")


def assert_fresh(snap: Snapshot, scene: Scene, *, check_view_set: bool = False) -> None:
    """视图应用加载前的版本校验；遮挡体版本不一致即拒绝。"""
    if snap.occluder_version != scene.occluder_version:
        raise StaleSnapshotError(
            f"快照 {snap.run_id} 的遮挡体版本 {snap.occluder_version} 与当前场景 "
            f"{scene.occluder_version} 不一致：遮挡体几何已变化，快照结果已过期，拒绝显示。"
        )
    if check_view_set and snap.view_set_id != scene.view_set_id:
        raise StaleSnapshotError(
            f"快照 {snap.run_id} 的视角集合标识 {snap.view_set_id} 与当前相机路径 "
            f"{scene.view_set_id} 不一致：相机路径已调整，请使用比较模式或重新预演。"
        )


def compare_snapshots(old: Snapshot, new: Snapshot) -> dict[str, Any]:
    """比较两轮快照的逐视角可见集合与批次统计，返回稳定结构的差异。"""
    old_arr = load_snapshot_arrays(old)
    new_arr = load_snapshot_arrays(new)
    old_views = {v["view_id"]: v for v in old.meta["views"]}
    new_views = {v["view_id"]: v for v in new.meta["views"]}
    all_vids = sorted(set(old_views) | set(new_views),
                      key=lambda vid: new_views.get(vid, old_views.get(vid, {})).get("view_index", 0))
    per_view: dict[str, Any] = {}
    total_added = total_removed = 0
    for vid in all_vids:
        old_ids = set(int(i) for i in old_arr[f"visible__{vid}"]) if f"visible__{vid}" in old_arr.files else set()
        new_ids = set(int(i) for i in new_arr[f"visible__{vid}"]) if f"visible__{vid}" in new_arr.files else set()
        added = sorted(new_ids - old_ids)
        removed = sorted(old_ids - new_ids)
        total_added += len(added)
        total_removed += len(removed)
        per_view[vid] = {
            "n_old_visible": len(old_ids),
            "n_new_visible": len(new_ids),
            "n_added": len(added),
            "n_removed": len(removed),
            "added_instance_ids": added,
            "removed_instance_ids": removed,
            "old_n_batches": old_views.get(vid, {}).get("n_batches"),
            "new_n_batches": new_views.get(vid, {}).get("n_batches"),
        }
    return {
        "format": "gardenvis-snapshot-diff/1",
        "old_run_id": old.run_id,
        "new_run_id": new.run_id,
        "old_occluder_version": old.occluder_version,
        "new_occluder_version": new.occluder_version,
        "old_view_set_id": old.view_set_id,
        "new_view_set_id": new.view_set_id,
        "total_added": total_added,
        "total_removed": total_removed,
        "per_view": per_view,
    }


def write_comparison(comparison: dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
