"""布局结果快照持久化与版本识别。

快照内容: 分区布局、逐月遮蔽状态与可达结论、冠层终态、长期阴影结论。
写入时计算内容哈希；加载时校验版本与哈希，不符即拒绝（E_VERSION）。
"""

import hashlib
import json
import os

from .errors import KernelError

SNAPSHOT_FORMAT = "garden-snapshot/1"


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(payload):
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def snapshot_path(directory, scene_id, version):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in version)
    return os.path.join(directory, "snapshot_%s_%s.json" % (scene_id, safe))


def save_snapshot(directory, result):
    os.makedirs(directory, exist_ok=True)
    payload = {
        "format": SNAPSHOT_FORMAT,
        "scene_id": result["scene_id"],
        "version": result["version"],
        "layout": result["layout"],
        "months": result["months"],
        "canopy": result["canopy"],
        "long_shade": result["long_shade"],
    }
    doc = {"payload": payload, "content_hash": _digest(payload)}
    path = snapshot_path(directory, result["scene_id"], result["version"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def load_snapshot(path, expect_version=None, expect_scene_id=None):
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    payload = doc.get("payload") or {}
    if payload.get("format") != SNAPSHOT_FORMAT:
        raise KernelError("E_VERSION", "快照格式版本不受支持: %r" % payload.get("format"),
                          {"file": path})
    if _digest(payload) != doc.get("content_hash"):
        raise KernelError("E_VERSION", "快照内容校验失败，拒绝加载（内容已被改动）",
                          {"file": path})
    if expect_version is not None and payload.get("version") != expect_version:
        raise KernelError(
            "E_VERSION",
            "快照版本 %r 与请求版本 %r 不符，拒绝加载旧版本结论" % (
                payload.get("version"), expect_version),
            {"file": path},
        )
    if expect_scene_id is not None and payload.get("scene_id") != expect_scene_id:
        raise KernelError(
            "E_VERSION",
            "快照场景 %r 与当前场景 %r 不符" % (
                payload.get("scene_id"), expect_scene_id),
            {"file": path},
        )
    return payload
