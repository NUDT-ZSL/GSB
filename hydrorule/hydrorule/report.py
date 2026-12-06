"""版本化报告持久化、复现校验与历史对比。"""

import hashlib
import json
import os
from typing import Any, Dict, List


def canonical_json(payload: Any) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def content_hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _window_key(report: Dict[str, Any]) -> str:
    return "win_" + "_".join(report["metadata"]["window_ids"])


def persist_versioned_report(report: Dict[str, Any], reports_dir: str) -> Dict[str, str]:
    """按分析窗口维护版本目录；内容不变则复用既有版本，保证可复现。"""
    os.makedirs(reports_dir, exist_ok=True)
    window_key = _window_key(report)
    window_root = os.path.join(reports_dir, window_key)
    os.makedirs(window_root, exist_ok=True)
    digest = content_hash(report)

    existing_versions = sorted(
        name for name in os.listdir(window_root)
        if name.startswith("v") and os.path.isdir(os.path.join(window_root, name))
    )
    for version_name in existing_versions:
        version_dir = os.path.join(window_root, version_name)
        manifest_path = os.path.join(version_dir, "manifest.json")
        if os.path.exists(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
            if manifest.get("content_hash") == digest:
                return {
                    "window_key": window_key,
                    "version": version_name,
                    "report_dir": version_dir,
                    "reused": "true",
                    "content_hash": digest,
                }

    version_name = f"v{len(existing_versions) + 1}"
    version_dir = os.path.join(window_root, version_name)
    os.makedirs(version_dir, exist_ok=True)

    file_map = {
        "coverage.json": report["coverage"],
        "redundancy.json": report["redundancy"],
        "never_triggered.json": report["never_triggered"],
        "over_triggered.json": report["over_triggered"],
        "priority.json": report["priority"],
        "index.json": report["index"],
        "metadata.json": {
            "metadata": report["metadata"], "config": report["config"]
        },
    }
    for filename, payload in file_map.items():
        with open(os.path.join(version_dir, filename), "w",
                  encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

    manifest = {
        "window_key": window_key,
        "version": version_name,
        "content_hash": digest,
        "files": sorted(file_map),
    }
    with open(os.path.join(version_dir, "manifest.json"), "w",
              encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    with open(os.path.join(window_root, "latest.json"), "w",
              encoding="utf-8") as handle:
        json.dump({"window_key": window_key, "latest": version_name,
                   "content_hash": digest}, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return {
        "window_key": window_key,
        "version": version_name,
        "report_dir": version_dir,
        "reused": "false",
        "content_hash": digest,
    }


def list_versions(reports_dir: str) -> List[Dict[str, str]]:
    if not os.path.isdir(reports_dir):
        return []
    versions: List[Dict[str, str]] = []
    for window_key in sorted(os.listdir(reports_dir)):
        window_root = os.path.join(reports_dir, window_key)
        if not os.path.isdir(window_root):
            continue
        for version_name in sorted(os.listdir(window_root)):
            version_dir = os.path.join(window_root, version_name)
            manifest_path = os.path.join(version_dir, "manifest.json")
            if os.path.isfile(manifest_path):
                with open(manifest_path, "r", encoding="utf-8") as handle:
                    manifest = json.load(handle)
                versions.append(manifest)
    return versions


def compare_versions(reports_dir: str, window_key: str,
                     left_version: str, right_version: str) -> Dict[str, Any]:
    """对比同一分析窗口两个版本中逐规则优先级得分与建议动作。"""
    def load(version: str) -> Dict[str, Any]:
        path = os.path.join(reports_dir, window_key, version, "priority.json")
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    left = {item["rule_id"]: item for item in load(left_version)["suggestions"]}
    right = {item["rule_id"]: item for item in load(right_version)["suggestions"]}
    changes = []
    for rule_id in sorted(set(left) | set(right)):
        old = left.get(rule_id)
        new = right.get(rule_id)
        if old is None or new is None:
            changes.append({"rule_id": rule_id, "change": "added_or_removed"})
            continue
        if (old["action"] != new["action"]
                or old["priority_score"] != new["priority_score"]):
            changes.append({
                "rule_id": rule_id,
                "old_action": old["action"],
                "new_action": new["action"],
                "old_score": old["priority_score"],
                "new_score": new["priority_score"],
            })
    return {
        "window_key": window_key,
        "left_version": left_version,
        "right_version": right_version,
        "changed_rules": changes,
    }

