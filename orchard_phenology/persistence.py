"""计权账目、参数偏差表、归并记录与对照摘要的跨会话留存与回看。

产物以 JSON / CSV / NPY 落盘，不依赖数据库；每条结论都记录数据集版本与
地块修订哈希。回看时若地块观测数据已修订，则标记 needs_recheck=True，
绝不静默沿用旧结果。
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict, is_dataclass
from pathlib import Path

import numpy as np

from .dataset import PhenologyDataset
from .engine import EpochResult, MergeRecord
from .metrics import AccountingAudit, ParamAudit


def _to_jsonable(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    if is_dataclass(value):
        return _to_jsonable(asdict(value))
    return value


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(_to_jsonable(payload), fh, ensure_ascii=False,
                  indent=2, sort_keys=True)


def save_run_artifacts(
    out_dir: str | Path,
    ds: PhenologyDataset,
    combo_key: str,
    reference: EpochResult,
    resumed: EpochResult,
    accounting: AccountingAudit,
    param_audit: ParamAudit,
    stat_diffs: dict[str, float],
    extra: dict,
) -> Path:
    base = Path(out_dir) / combo_key
    base.mkdir(parents=True, exist_ok=True)

    # 计权账目（逐样本）
    declared = ds.weights[resumed.tier]
    with (base / "accounting.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["sample_id", "plot_id", "tree_id", "week_id",
                         "declared_weight", "counted_weight", "difference",
                         "is_rare", "high_weight"])
        for sample_id in ds.sample_ids:
            counted = resumed.account_counts.get(int(sample_id), 0)
            writer.writerow([
                int(sample_id), int(ds.plot_ids[sample_id]),
                int(ds.tree_ids[sample_id]), int(ds.week_ids[sample_id]),
                int(declared[sample_id]), counted, counted - int(declared[sample_id]),
                bool(ds.is_rare[sample_id]),
                bool(declared[sample_id] >= ds.cfg.high_weight_threshold),
            ])

    # 归并记录（可按地块/树体/周次回看恢复来源）
    with (base / "merge_records.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["update_index", "sample_id", "plot_id", "tree_id",
                         "week_id", "weight", "merge_rank", "stream_offset",
                         "segment", "checkpoint_name"])
        rec: MergeRecord
        for rec in resumed.merge_records:
            writer.writerow([
                rec.update_index, rec.sample_id, rec.plot_id, rec.tree_id,
                rec.week_id, rec.weight, rec.merge_rank, rec.stream_offset,
                rec.segment, rec.checkpoint_name,
            ])

    # 参数偏差表（逐标量，含稳定标识）
    from .model import scalar_param_ids
    param_ids = scalar_param_ids(ds.cfg)
    with (base / "param_diffs.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["param_id", "relative_diff", "within_1e-5"])
        for param_id, diff in zip(param_ids, param_audit.diffs):
            writer.writerow([param_id, repr(float(diff)),
                             bool(diff <= ds.cfg.param_rel_tol)])
    np.save(base / "param_diffs.npy", param_audit.diffs)

    summary = {
        "combo_key": combo_key,
        "data_version": ds.data_version,
        "tier": resumed.tier,
        "shard": resumed.shard,
        "resume_path": resumed.resume_path,
        "plot_revision": {str(k): v for k, v in ds.plot_revision.items()},
        "accounting": _to_jsonable(accounting),
        "param_audit": {
            "num_params": param_audit.num_params,
            "within_tol": param_audit.within_tol,
            "within_ratio": param_audit.within_ratio,
            "first_violation": param_audit.first_violation,
            "max_relative_diff": param_audit.max_relative_diff,
        },
        "stat_diffs": stat_diffs,
        "tail": {
            "reference_tail": reference.tail_sample_count,
            "resumed_tail": resumed.tail_sample_count,
            "reference_updates": len(reference.updates),
            "resumed_updates": len(resumed.updates),
        },
        "extra": extra,
    }
    write_json(base / "summary.json", summary)
    return base


def load_summary(out_dir: str | Path, combo_key: str) -> dict:
    path = Path(out_dir) / combo_key / "summary.json"
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def lookup_plot_week(
    out_dir: str | Path,
    ds: PhenologyDataset,
    combo_key: str,
    plot_id: int,
    week_id: int | None = None,
) -> dict:
    """按地块（可再限定观测周次）回看某次恢复的归并口径并做修订检查。"""
    base = Path(out_dir) / combo_key
    summary = load_summary(out_dir, combo_key)
    rows: list[dict] = []
    with (base / "merge_records.csv").open("r", encoding="utf-8") as fh:
        for record in csv.DictReader(fh):
            if int(record["plot_id"]) != plot_id:
                continue
            if week_id is not None and int(record["week_id"]) != week_id:
                continue
            rows.append(record)

    stored_revision = summary.get("plot_revision", {}).get(str(plot_id))
    current_revision = ds.plot_revision.get(plot_id)
    needs_recheck = stored_revision != current_revision
    return {
        "combo_key": combo_key,
        "plot_id": plot_id,
        "week_id": week_id,
        "data_version_at_run": summary.get("data_version"),
        "current_data_version": ds.data_version,
        "stored_plot_revision": stored_revision,
        "current_plot_revision": current_revision,
        "needs_recheck": needs_recheck,
        "recheck_reason": (
            "该地块观测数据在训练后已修订，旧结论需重核，禁止静默沿用"
            if needs_recheck else "地块未修订，可沿用旧口径"
        ),
        "records": rows,
    }


def mark_plot_revision(ds: PhenologyDataset, plot_id: int) -> None:
    """测试/数据治理用：模拟某地块观测数据在训练后被修订。"""
    current = ds.plot_revision[plot_id]
    digest = hashlib.sha256(current.encode("utf-8")).hexdigest()[:16]
    ds.plot_revision[plot_id] = f"rev-{digest}"
