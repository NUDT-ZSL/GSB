"""按树种与材质标识组织实例化绘制批次。

硬约束：同一批次内所有实例必须共享 ``species_id`` 与 ``material_id``，并携带
完整实例变换（位置、尺度、朝向）。因此每个活跃 (树种,材质) 键至少对应一个批次，
这是批次数的下界。

可解释取舍：
- ``cap = None``（或无穷大）：每个键一个批次，批次数最少（= 活跃键数），
  单批实例数最大，draw call 最少，但单实例缓冲最大、无法按批做空间细分；
- ``cap = C``：把每个键的实例按稳定顺序切块，每块不超过 C 个实例，
  批次内仍共享树种/材质；批次总数 = Σ ceil(n_key / C)，换取有界的实例缓冲
  与可按批裁剪/上传的粒度。

默认 ``cap=8192``：园林场景单键峰值约 1–2 万，通常只切 1–2 块，
在 draw call 与缓冲粒度之间取得平衡。:func:`batch_tradeoff_table` 输出
不同容量下的批次数供设计复核。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import Batch, VegetationInstances


def group_key_indices(
    instances: VegetationInstances, visible_ids: np.ndarray
) -> list[tuple[int, int, np.ndarray]]:
    """按 (species_id, material_id) 稳定分组，返回 ``(species, material, ids)``。"""
    visible_ids = np.asarray(visible_ids, dtype=np.int64)
    if visible_ids.size == 0:
        return []
    order = np.argsort(visible_ids, kind="stable")
    sorted_ids = visible_ids[order]
    sp = instances.species_id[sorted_ids]
    ma = instances.material_id[sorted_ids]
    keys = np.column_stack([sp, ma])
    unique_keys, inverse = np.unique(keys, axis=0, return_inverse=True)
    groups: list[tuple[int, int, np.ndarray]] = []
    for gi, (species_id, material_id) in enumerate(unique_keys):
        ids = sorted_ids[inverse == gi]
        groups.append((int(species_id), int(material_id), ids))
    groups.sort(key=lambda g: (g[0], g[1]))
    return groups


def organize_batches(
    view_id: str,
    instances: VegetationInstances,
    visible_ids: np.ndarray,
    max_instances_per_batch: int | None = 8192,
) -> tuple[list[Batch], np.ndarray]:
    """组织批次。返回批次列表与与 ``visible_ids`` 同序的 ``batch_assign``。"""
    groups = group_key_indices(instances, visible_ids)
    batches: list[Batch] = []
    assign_map: dict[int, int] = {}
    assign = np.full(len(visible_ids), -1, dtype=np.int32)
    visible_position = {int(i): p for p, i in enumerate(np.asarray(visible_ids, dtype=np.int64))}

    for species_id, material_id, ids in groups:
        cap = max_instances_per_batch or len(ids) or 1
        chunks = [ids[i:i + cap] for i in range(0, len(ids), cap)]
        for chunk_index, chunk_ids in enumerate(chunks):
            batch_id = f"{view_id}__s{species_id}m{material_id}__c{chunk_index}"
            transforms = instances.transforms_7(chunk_ids)
            ordinal = len(batches)
            batches.append(Batch(
                batch_id=batch_id,
                view_id=view_id,
                species_id=species_id,
                material_id=material_id,
                chunk_index=chunk_index,
                instance_ids=np.asarray(chunk_ids, dtype=np.int64),
                transforms=transforms,
            ))
            for iid in chunk_ids:
                assign[visible_position[int(iid)]] = ordinal
                assign_map[int(iid)] = ordinal
    return batches, assign


def batch_tradeoff_table(
    instances: VegetationInstances, visible_ids: np.ndarray,
    caps: tuple[int | None, ...] = (1024, 2048, 4096, 8192, 16384, None),
) -> list[dict]:
    """容量-批次数取舍表；``cap=None`` 表示不切块（每键一批）。"""
    groups = group_key_indices(instances, visible_ids)
    key_sizes = [len(ids) for _, _, ids in groups]
    table: list[dict] = []
    for cap in caps:
        if cap is None:
            n_batches = len(groups)
            max_size = max(key_sizes, default=0)
            cap_label = "unbounded"
        else:
            n_batches = int(sum((n + cap - 1) // cap for n in key_sizes))
            max_size = int(min(max(key_sizes, default=0), cap))
            cap_label = str(cap)
        table.append({
            "max_instances_per_batch": cap_label,
            "n_key_groups": len(groups),
            "n_batches": n_batches,
            "max_batch_size": max_size,
            "min_batch_size": int(min(
                ((min(n, cap) if cap else n) for n in key_sizes), default=0)),
        })
    return table


@dataclass
class BatchPlan:
    batches: list[Batch]
    batch_assign: np.ndarray
    tradeoff: list[dict]


def plan_batches(
    view_id: str,
    instances: VegetationInstances,
    visible_ids: np.ndarray,
    max_instances_per_batch: int | None = 8192,
) -> BatchPlan:
    batches, assign = organize_batches(view_id, instances, visible_ids,
                                       max_instances_per_batch)
    tradeoff = batch_tradeoff_table(instances, visible_ids)
    return BatchPlan(batches=batches, batch_assign=assign, tradeoff=tradeoff)
