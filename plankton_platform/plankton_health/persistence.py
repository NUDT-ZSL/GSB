"""版本化快照持久化。

按逻辑时刻整体替换快照：每次写入是一个不可变版本目录，``latest.json`` 原子指向
最新版本。重新装载时识别版本号，若请求装载的版本低于已见最高版本则拒绝回退。
快照包含分级结果、预算余额与切换账目，可复盘某次摘除是阈值触发还是预算耗尽。
"""

from __future__ import annotations

import glob
import json
import os
import tempfile

from . import config


class SnapshotRollbackError(RuntimeError):
    """装载旧版本快照（版本回退）时抛出。"""


def _atomic_write(path: str, payload: dict) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def save_snapshot(snapshot_dir: str, tick: int,
                  classifications: dict, ledger: list,
                  dispatch_summary: dict) -> str:
    """以逻辑时刻为版本号整体写入快照，并原子更新 latest 指针。"""
    version = int(tick)
    snapshot = {
        config.SNAPSHOT_VERSION_KEY: version,
        "classifications": {
            node_id: [item.to_dict() for item in series]
            for node_id, series in classifications.items()
        },
        "budget_balances": {
            node_id: [
                {"tick": item.tick, "budget_balance": item.budget_balance,
                 "forced_by_budget": item.forced_by_budget, "state": item.state}
                for item in series
            ]
            for node_id, series in classifications.items()
        },
        "ledger": [entry.to_dict() for entry in ledger],
        "dispatch_summary": dispatch_summary,
    }
    version_path = os.path.join(snapshot_dir, f"snapshot-v{version}.json")
    _atomic_write(version_path, snapshot)
    _atomic_write(os.path.join(snapshot_dir, "latest.json"),
                  {"latest_version": version,
                   "snapshot_file": os.path.basename(version_path)})
    return version_path


def list_versions(snapshot_dir: str) -> list[int]:
    paths = glob.glob(os.path.join(snapshot_dir, "snapshot-v*.json"))
    versions = []
    for path in paths:
        name = os.path.basename(path)
        versions.append(int(name[len("snapshot-v"):-len(".json")]))
    return sorted(versions)


def _highest_seen_version(snapshot_dir: str) -> int:
    versions = list_versions(snapshot_dir)
    return max(versions) if versions else 0


def load_snapshot(snapshot_dir: str, version: int | None = None) -> dict:
    """装载指定版本（默认 latest）；若版本低于已见最高版本则拒绝回退。"""
    highest = _highest_seen_version(snapshot_dir)
    if version is None:
        latest_path = os.path.join(snapshot_dir, "latest.json")
        with open(latest_path, "r", encoding="utf-8") as handle:
            pointer = json.load(handle)
        version = pointer["latest_version"]
    if version < highest:
        raise SnapshotRollbackError(
            f"拒绝装载旧版本快照: 请求 v{version}，已存在最高版本 v{highest}")
    path = os.path.join(snapshot_dir, f"snapshot-v{version}.json")
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload[config.SNAPSHOT_VERSION_KEY] != version:
        raise SnapshotRollbackError(
            f"快照文件内部版本 {payload[config.SNAPSHOT_VERSION_KEY]} 与请求 v{version} 不一致")
    return payload
