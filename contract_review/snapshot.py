from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


SNAPSHOT_FORMAT_VERSION = "1.0"


def contract_fingerprint(documents: list[Any]) -> str:
    payload = [
        {
            "path": document.relative_path,
            "content_hash": document.content_hash,
        }
        for document in sorted(documents, key=lambda item: item.relative_path)
    ]
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_snapshot(
    fingerprint: str,
    as_of: str,
    clauses: list[Any],
    confirmed_relations: list[Any],
    conflicts: list[dict[str, Any]],
    resolutions: dict[str, Any],
) -> dict[str, Any]:
    current_versions = []
    for topic in sorted(resolutions):
        resolution = resolutions[topic]
        current_versions.append(
            {
                "topic": topic,
                "status": resolution.status,
                "active_clause_ids": sorted(resolution.active_clause_ids),
                "current_clause_ids": sorted(resolution.current_clause_ids),
                "ambiguous": resolution.ambiguous,
            }
        )
    clause_current_versions = {}
    for clause in sorted(clauses, key=lambda item: item.clause_id):
        resolution = resolutions.get(clause.topic)
        clause_current_versions[clause.clause_id] = {
            "status": clause.version_status,
            "current_clause_ids": sorted(resolution.current_clause_ids) if resolution else [],
        }
    return {
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "contract_fingerprint": fingerprint,
        "as_of": as_of,
        "graph": {
            "node_count": len(clauses),
            "edge_count": len(confirmed_relations),
        },
        "conflict_count": len(conflicts),
        "current_versions": current_versions,
        "clause_current_versions": clause_current_versions,
    }


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
    temporary.replace(path)


def _compare_snapshots(
    previous: dict[str, Any] | None, current: dict[str, Any]
) -> dict[str, Any]:
    if previous is None:
        return {
            "status": "baseline",
            "same_contract_version": False,
            "previous_contract_fingerprint": None,
            "current_contract_fingerprint": current["contract_fingerprint"],
            "graph_count_changes": {
                "node_count_delta": 0,
                "edge_count_delta": 0,
                "conflict_count_delta": 0,
            },
            "changed_current_versions": [],
            "unchanged_topics": [
                item["topic"] for item in current.get("current_versions", [])
            ],
        }
    same = previous.get("contract_fingerprint") == current.get("contract_fingerprint")
    previous_topics = {
        item["topic"]: item for item in previous.get("current_versions", [])
    }
    current_topics = {
        item["topic"]: item for item in current.get("current_versions", [])
    }
    changes: list[dict[str, Any]] = []
    unchanged: list[str] = []
    for topic in sorted(set(previous_topics) | set(current_topics)):
        before = sorted(previous_topics.get(topic, {}).get("current_clause_ids", []))
        after = sorted(current_topics.get(topic, {}).get("current_clause_ids", []))
        if before == after:
            unchanged.append(topic)
            continue
        changes.append(
            {
                "topic": topic,
                "before": before,
                "after": after,
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after)),
            }
        )
    return {
        "status": "same_version" if same else "version_changed",
        "same_contract_version": same,
        "previous_contract_fingerprint": previous.get("contract_fingerprint"),
        "current_contract_fingerprint": current.get("contract_fingerprint"),
        "graph_count_changes": {
            "node_count_delta": current["graph"]["node_count"]
            - previous["graph"]["node_count"],
            "edge_count_delta": current["graph"]["edge_count"]
            - previous["graph"]["edge_count"],
            "conflict_count_delta": current["conflict_count"]
            - previous["conflict_count"],
        },
        "changed_current_versions": changes,
        "unchanged_topics": unchanged,
    }


class SnapshotStore:
    """持久化合同版本快照。

    每个合同内容指纹对应一个稳定文件；首次见到某版本时计算的变更报告也会
    缓存，从而保证同一版本再次审阅时输出逐字段一致。
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.state_path = directory / "state.json"

    def capture(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        self.directory.mkdir(parents=True, exist_ok=True)
        fingerprint = snapshot["contract_fingerprint"]
        state = _read_json(self.state_path) or {}
        comparisons = state.get("comparisons", {})
        snapshot_path = self.directory / f"{fingerprint}.json"

        if fingerprint in comparisons:
            comparison = comparisons[fingerprint]
        else:
            previous_path = state.get("latest_snapshot")
            previous = _read_json(self.directory / previous_path) if previous_path else None
            comparison = _compare_snapshots(previous, snapshot)
            comparisons[fingerprint] = comparison

        _write_json(snapshot_path, snapshot)
        _write_json(
            self.directory / "latest.json",
            snapshot,
        )
        new_state = {
            "latest_snapshot": snapshot_path.name,
            "latest_contract_fingerprint": fingerprint,
            "comparisons": comparisons,
        }
        _write_json(self.state_path, new_state)
        return {
            "path": str(snapshot_path),
            "comparison": comparison,
        }
