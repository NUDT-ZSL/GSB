"""健康态/归因结果持久化与快照版本守卫。

快照整体替换（原子写临时文件后 rename）；加载时校验 config_version、
探针指纹与场景 ID，旧版本快照与新探针对端配置混用时拒绝并报告版本冲突。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from typing import Any

SNAPSHOT_NAME = "health_snapshot.json"


def probe_fingerprint(cfg: dict[str, Any]) -> str:
    payload = json.dumps(
        sorted([(p["probe_id"], p["subnet"], p["ip"], tuple(p["path"])) for p in cfg["probes"]]),
        ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def write_snapshot(cfg: dict[str, Any], out_dir: str, payload: dict[str, Any]) -> str:
    os.makedirs(out_dir, exist_ok=True)
    snapshot = {
        "snapshot_schema_version": 1,
        "config_version": cfg["config_version"],
        "scenario_id": cfg["scenario_id"],
        "seed": cfg["seed"],
        "probe_fingerprint": probe_fingerprint(cfg),
        "payload": payload,
    }
    path = os.path.join(out_dir, SNAPSHOT_NAME)
    fd, tmp = tempfile.mkstemp(prefix=".snapshot-", dir=out_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


class SnapshotVersionConflict(RuntimeError):
    def __init__(self, report: dict[str, Any]):
        super().__init__(report["message"])
        self.report = report


def load_snapshot(cfg: dict[str, Any], out_dir: str) -> dict[str, Any]:
    path = os.path.join(out_dir, SNAPSHOT_NAME)
    if not os.path.exists(path):
        raise FileNotFoundError(f"快照不存在: {path}")
    with open(path, encoding="utf-8") as fh:
        snapshot = json.load(fh)
    conflicts: list[dict[str, str]] = []
    if snapshot.get("config_version") != cfg["config_version"]:
        conflicts.append({
            "field": "config_version",
            "snapshot_value": str(snapshot.get("config_version")),
            "current_value": str(cfg["config_version"]),
            "message": "快照配置版本与当前探针对端配置不一致，拒绝混用",
        })
    if snapshot.get("scenario_id") != cfg["scenario_id"]:
        conflicts.append({
            "field": "scenario_id",
            "snapshot_value": str(snapshot.get("scenario_id")),
            "current_value": str(cfg["scenario_id"]),
            "message": "快照场景 ID 与当前配置不一致",
        })
    current_fp = probe_fingerprint(cfg)
    if snapshot.get("probe_fingerprint") != current_fp:
        conflicts.append({
            "field": "probe_fingerprint",
            "snapshot_value": str(snapshot.get("probe_fingerprint")),
            "current_value": current_fp,
            "message": "探针对端/路径配置指纹变化，旧快照不可与新配置混用",
        })
    if conflicts:
        raise SnapshotVersionConflict({
            "code": "SNAPSHOT_VERSION_CONFLICT",
            "message": "快照版本冲突，已拒绝加载旧版本快照与新探针对端配置混用",
            "snapshot_path": path,
            "conflicts": conflicts,
        })
    return snapshot


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
