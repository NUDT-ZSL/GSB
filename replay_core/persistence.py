"""带版本号的持久化：按重演批次与条件表修订版本组织目录。

目录结构：
    <root>/batch_<批次>/rev_<条件表版本>/
        meta.json         版本号、指纹、帧区间等元数据
        snapshots.json    快照序列
        trajectory.json   状态轨迹（含逐帧事件与求值轨迹）
        divergence.json   分歧帧清单
        report.json       重演一致性报告
读取时校验版本号与帧区间元数据，不匹配则拒绝加载并报告具体不匹配项。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import List, Optional, Sequence, Tuple

from .engine import Trajectory
from .divergence import DivergenceReport
from .model import BucketedEvent, InputEvent, MechState
from .snapshots import Snapshot

SCHEMA_VERSION = 1


class PersistenceError(Exception):
    """版本号或帧区间元数据校验失败时抛出。"""


def batch_dir(root: str, batch_id: str, table_version: str) -> str:
    return os.path.join(root, "batch_%s" % batch_id, "rev_%s" % table_version)


def _event_to_dict(be: BucketedEvent) -> dict:
    return {
        "seq": be.event.seq,
        "timestamp": be.event.timestamp,
        "op": be.event.op,
        "target": be.event.target,
        "frame": be.frame,
        "anomaly": be.anomaly,
    }


def trajectory_to_dict(traj: Trajectory) -> dict:
    return {
        "version": traj.version,
        "frame_ms": traj.frame_ms,
        "records": [
            {
                "frame": rec.frame,
                "events": [_event_to_dict(be) for be in rec.events],
                "mech_states": {str(k): v.value for k, v in rec.mech_states.items()},
                "clue_reachable": {str(k): v for k, v in rec.clue_reachable.items()},
                "held_clues": sorted(rec.held_clues),
                "eval_traces": {str(k): v for k, v in rec.eval_traces.items()},
            }
            for rec in traj.records
        ],
    }


def _write_json(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)


def save_batch(
    root: str,
    batch_id: str,
    table,
    trajectory: Trajectory,
    snapshots: Sequence[Snapshot],
    divergence: Optional[DivergenceReport],
    report: dict,
    frame_range: Tuple[int, int],
) -> str:
    out_dir = batch_dir(root, batch_id, table.version)
    os.makedirs(out_dir, exist_ok=True)
    meta = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "table_version": table.version,
        "table_fingerprint": table.fingerprint(),
        "frame_range": [int(frame_range[0]), int(frame_range[1])],
        "frame_ms": trajectory.frame_ms,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(os.path.join(out_dir, "meta.json"), meta)
    _write_json(
        os.path.join(out_dir, "snapshots.json"),
        {"snapshots": [s.to_dict() for s in snapshots]},
    )
    _write_json(os.path.join(out_dir, "trajectory.json"), trajectory_to_dict(trajectory))
    _write_json(
        os.path.join(out_dir, "divergence.json"),
        {"divergence": divergence.to_dict() if divergence else None},
    )
    _write_json(os.path.join(out_dir, "report.json"), report)
    return out_dir


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_batch(
    root: str,
    batch_id: str,
    expected_version: str,
    required_frame_range: Optional[Tuple[int, int]] = None,
) -> dict:
    """加载一个批次目录；版本不匹配或帧区间越界时拒绝加载并说明具体不匹配项。"""
    out_dir = batch_dir(root, batch_id, expected_version)
    meta_path = os.path.join(out_dir, "meta.json")
    if not os.path.isfile(meta_path):
        raise PersistenceError(
            "找不到批次目录或 meta.json: %s（版本 %s 下无此批次）"
            % (out_dir, expected_version)
        )
    meta = _read_json(meta_path)

    mismatches: List[str] = []
    if meta.get("schema_version") != SCHEMA_VERSION:
        mismatches.append(
            "schema_version: 期望 %d, 实际 %r"
            % (SCHEMA_VERSION, meta.get("schema_version"))
        )
    if meta.get("table_version") != expected_version:
        mismatches.append(
            "table_version: 期望 %s, 实际 %r"
            % (expected_version, meta.get("table_version"))
        )
    if required_frame_range is not None:
        stored = meta.get("frame_range")
        lo, hi = int(required_frame_range[0]), int(required_frame_range[1])
        if (
            not isinstance(stored, list)
            or len(stored) != 2
            or lo < int(stored[0])
            or hi > int(stored[1])
        ):
            mismatches.append(
                "frame_range: 请求 [%d, %d] 超出已存区间 %r" % (lo, hi, stored)
            )
    if mismatches:
        raise PersistenceError("拒绝加载 %s: %s" % (out_dir, "; ".join(mismatches)))

    return {
        "meta": meta,
        "snapshots": [
            Snapshot.from_dict(d)
            for d in _read_json(os.path.join(out_dir, "snapshots.json"))["snapshots"]
        ],
        "trajectory": _read_json(os.path.join(out_dir, "trajectory.json")),
        "divergence": _read_json(os.path.join(out_dir, "divergence.json"))["divergence"],
        "report": _read_json(os.path.join(out_dir, "report.json")),
    }
