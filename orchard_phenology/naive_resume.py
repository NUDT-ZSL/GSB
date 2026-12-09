"""朴素（有缺陷）恢复实现，用于反向验证审计有效性。

该实现模拟技术负责人排查到的真实故障：恢复时只记住参数与已消费偏移，
却把“尚未写满的累积窗口”丢弃并从空窗口重新累积。
结果是部分窗口样本从未计入；若同时重置偏移则会重复计入。
本模块不参与正确训练路径，仅供 run_all 的故障注入对照。
"""

from __future__ import annotations

from .config import DatasetConfig
from .dataset import PhenologyDataset
from .engine import Checkpoint, EpochResult, MergeRecord
from .model import WindowUpdate, accumulate_and_step, snapshot_params


def run_epoch_naive(
    ds: PhenologyDataset,
    tier: str,
    shard: str,
    resume: Checkpoint,
    *,
    duplicate: bool = False,
) -> EpochResult:
    """有缺陷的恢复，两种故障彼此独立：

    duplicate=False（丢窗口）：参数/偏移正确，但把未满窗口内容清空，
        窗口内已累积样本从未计入。
    duplicate=True（重放）：保留未满窗口，却把消费偏移回退到上一窗口边界，
        整段已消费样本被第二次计入（重复计入）。
    """
    cfg: DatasetConfig = ds.cfg
    stream = ds.occurrence_stream(tier, shard)
    total = len(stream)

    params = snapshot_params(resume.params)
    next_update_index = resume.next_update_index
    segment = resume.segment + 1
    cp_label = resume.checkpoint_name

    if duplicate:
        # 重放故障：保留窗口，偏移回退到上一个窗口边界
        window_ids = list(resume.window_ids)
        window_weights = list(resume.window_weights)
        window_offsets = list(resume.window_offsets)
        boundary = (resume.consumed_offset // cfg.window_capacity) * cfg.window_capacity
        start_offset = boundary
    else:
        # 丢窗口故障：偏移不变，未满窗口被清空
        window_ids: list[int] = []
        window_weights: list[int] = []
        window_offsets: list[int] = []
        start_offset = resume.consumed_offset
    consumed = start_offset

    # 接续检查点前段账目，才能在整轮口径上暴露“多算/少算”
    account_counts: dict[int, int] = dict(resume.account_counts)
    merge_records: list[MergeRecord] = list(resume.merge_records)
    updates: list[WindowUpdate] = list(resume.completed_updates)

    def flush() -> None:
        nonlocal next_update_index
        if not window_ids:
            return
        update = accumulate_and_step(
            params, window_ids, window_weights,
            ds.inputs, ds.valid_masks, ds.labels, cfg, next_update_index,
        )
        updates.append(update)
        ordered = sorted(
            zip(window_ids, window_weights, window_offsets),
            key=lambda item: (item[0], item[2]),
        )
        for rank, (sample_id, weight, offset) in enumerate(ordered):
            merge_records.append(MergeRecord(
                update_index=next_update_index,
                sample_id=sample_id,
                plot_id=int(ds.plot_ids[sample_id]),
                tree_id=int(ds.tree_ids[sample_id]),
                week_id=int(ds.week_ids[sample_id]),
                weight=1,
                merge_rank=rank,
                stream_offset=offset,
                segment=segment,
                checkpoint_name=cp_label,
            ))
            account_counts[sample_id] = account_counts.get(sample_id, 0) + 1
        window_ids.clear()
        window_weights.clear()
        window_offsets.clear()
        next_update_index += 1

    for offset in range(start_offset, total):
        sample_id = stream[offset]
        weight = int(ds.weights[tier][sample_id])
        window_ids.append(sample_id)
        window_weights.append(weight)
        window_offsets.append(offset)
        consumed = offset + 1
        if len(window_ids) >= cfg.window_capacity:
            flush()

    tail = len(window_ids)
    if window_ids:
        flush()

    return EpochResult(
        tier=tier,
        shard=shard,
        resume_path=f"naive:{cp_label}:{'dup' if duplicate else 'drop'}",
        params=params,
        updates=updates,
        merge_records=merge_records,
        account_counts=account_counts,
        tail_sample_count=tail,
        total_occurrences=total,
    )
