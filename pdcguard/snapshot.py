"""快照保存/加载与声明参数指纹（业务要求 7）。"""

import hashlib
import json

from . import errors
from .simulator import SNAPSHOT_VERSION


class SnapshotError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(errors.format_error(code, message))


def fingerprint(chain_raw, scenario):
    """链路声明与场景参数的规范指纹。"""
    canonical = json.dumps({"chain": chain_raw, "scenario": scenario},
                           sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_snapshot(sim, next_tick, fp, path):
    snap = sim.to_snapshot(next_tick, fp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, ensure_ascii=False)
    return snap


def load_snapshot(path):
    try:
        with open(path, encoding="utf-8") as fh:
            snap = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotError(errors.E_SNAP_CORRUPT, "快照读取或解析失败: {}".format(exc))
    if not isinstance(snap, dict) or snap.get("version") != SNAPSHOT_VERSION:
        raise SnapshotError(errors.E_SNAP_CORRUPT,
                            "快照版本不符或结构损坏（期望 version={}）".format(SNAPSHOT_VERSION))
    for key in ("fingerprint", "next_tick", "state", "metrics"):
        if key not in snap:
            raise SnapshotError(errors.E_SNAP_CORRUPT, "快照缺少字段 '{}'".format(key))
    return snap


def check_fingerprint(snap, fp):
    if snap["fingerprint"] != fp:
        raise SnapshotError(
            errors.E_SNAP_FINGERPRINT,
            "快照指纹不一致，拒绝续算：快照={} 当前={}（链路声明或场景参数已变更）".format(
                snap["fingerprint"], fp))
