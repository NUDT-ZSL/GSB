"""MVCC 版本可见性模拟：快照读 vs 当前读。

版本生命周期来自调度结果：事务提交后其写入版本在 ``committed_at_ms`` 可见，
被回滚受害者/声明中止事务的写入标记为 ``aborted``。

快照边界按隔离级别固定：
- RU：边界为读时刻且允许脏读（可见已写入但未提交的自身/他人版本）；
- RC：边界为每条读语句的逻辑时刻；
- RR / SERIALIZABLE：边界为事务 ``start_at_ms``（事务级快照）。

当前读统一取“读时刻之前已提交的最新版本 + 本事务自己的写”。

每个读操作都同时计算两种读法，输出可见版本号、被跳过版本及原因，
并生成逐项差异。
"""

from __future__ import annotations

from typing import Any

from .model import resource_key

REASON_WRITTEN_AFTER_READ = "WRITTEN_AFTER_READ"
REASON_WRITER_ABORTED = "WRITER_ABORTED"
REASON_UNCOMMITTED = "UNCOMMITTED_AT_READ"
REASON_COMMIT_AFTER_SNAPSHOT = "COMMIT_AFTER_SNAPSHOT"

DIFF_NO_DIFF = "NO_DIFF"
DIFF_SNAPSHOT_OLDER = "SNAPSHOT_OLDER_COMMITTED"
DIFF_DIRTY = "SNAPSHOT_DIRTY_UNCOMMITTED"
DIFF_SNAPSHOT_EMPTY = "SNAPSHOT_EMPTY"
DIFF_CURRENT_EMPTY = "CURRENT_EMPTY"


def build_version_store(
    manifest: dict[str, Any],
    outcomes_by_txn: dict[str, dict[str, Any]],
    valid_txn_ids: set[str],
) -> dict[str, list[dict[str, Any]]]:
    """构造每行资源的版本列表（按版本号升序存储）。"""
    store: dict[str, list[dict[str, Any]]] = {}

    for table_name, table in (manifest.get("tables") or {}).items():
        for row in table.get("rows", []) or []:
            row_id = str(row["row_id"])
            resource = resource_key(table_name, row_id)
            initial_version = int(row.get("initial_version", 1))
            initial_at = int(row.get("initial_committed_at_ms", 0))
            store[resource] = [
                {
                    "version": initial_version,
                    "writer": "BASE",
                    "write_at_ms": initial_at,
                    "status": "committed",
                    "committed_at_ms": initial_at,
                    "aborted_at_ms": None,
                    "payload": row.get("initial_payload") or {},
                }
            ]

    for txn in manifest.get("transactions") or []:
        txn_id = str(txn["txn_id"])
        if txn_id not in valid_txn_ids:
            continue
        outcome = outcomes_by_txn.get(txn_id, {})
        simulated_status = outcome.get("simulated_status", "committed")
        finish_time = outcome.get("committed_at_ms")
        if simulated_status == "committed":
            status = "committed"
            committed_at = finish_time
            aborted_at = None
        elif simulated_status == "aborted":
            status = "aborted"
            committed_at = None
            aborted_at = outcome.get("aborted_at_ms")
        else:
            status = "active"
            committed_at = None
            aborted_at = None

        for write in txn.get("writes") or []:
            resource = resource_key(write["table"], str(write["row"]))
            versions = store.setdefault(resource, [])
            versions.append(
                {
                    "version": int(write["version"]),
                    "writer": txn_id,
                    "write_at_ms": int(write["at_ms"]),
                    "status": status,
                    "committed_at_ms": committed_at,
                    "aborted_at_ms": aborted_at,
                    "payload": write.get("payload") or {},
                }
            )

    for versions in store.values():
        versions.sort(key=lambda version: version["version"])
    return store


def _skip_reason(
    version: dict[str, Any],
    read_at_ms: int,
    boundary_ms: int,
    reader_txn: str,
    allow_dirty: bool,
) -> str | None:
    """返回版本不可见的原因；``None`` 表示该版本通过可见性判定。"""
    if int(version["write_at_ms"]) > read_at_ms:
        return REASON_WRITTEN_AFTER_READ
    if version["writer"] == reader_txn:
        # 读己之写：本事务在读取前写入的版本对自身可见
        return None
    if version["status"] == "aborted":
        return REASON_WRITER_ABORTED
    if allow_dirty:
        # RU 快照：允许看到其他事务尚未提交的版本
        return None
    if version["status"] != "committed" or version["committed_at_ms"] is None:
        return REASON_UNCOMMITTED
    if int(version["committed_at_ms"]) > boundary_ms:
        return REASON_COMMIT_AFTER_SNAPSHOT
    return None


def evaluate_read(
    versions: list[dict[str, Any]],
    read_at_ms: int,
    boundary_ms: int,
    reader_txn: str,
    allow_dirty: bool,
) -> dict[str, Any]:
    """对单行执行一次读法判定，返回可见版本与跳过清单。"""
    chosen: dict[str, Any] | None = None
    skipped: list[dict[str, Any]] = []

    for version in sorted(versions, key=lambda item: item["version"], reverse=True):
        reason = _skip_reason(
            version, read_at_ms, boundary_ms, reader_txn, allow_dirty
        )
        if reason is None and chosen is None:
            chosen = version
            break
        if chosen is None:
            skipped.append({"version": version["version"], "reason": reason})

    return {
        "visible_version": chosen["version"] if chosen else None,
        "visible_writer": chosen["writer"] if chosen else None,
        "skipped_versions": skipped,
    }


def _diff_kind(snapshot_version: int | None, current_version: int | None) -> str:
    if snapshot_version == current_version:
        return DIFF_NO_DIFF
    if snapshot_version is None:
        return DIFF_SNAPSHOT_EMPTY
    if current_version is None:
        return DIFF_CURRENT_EMPTY
    if snapshot_version < current_version:
        return DIFF_SNAPSHOT_OLDER
    return DIFF_DIRTY


def evaluate_reads(
    manifest: dict[str, Any],
    outcomes_by_txn: dict[str, dict[str, Any]],
    config: dict[str, Any],
    valid_txns: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    store = build_version_store(
        manifest, outcomes_by_txn, {str(txn["txn_id"]) for txn in valid_txns}
    )
    txn_by_id = {str(txn["txn_id"]): txn for txn in valid_txns}
    levels = config.get("isolation_levels", {})
    default_isolation = config.get("default_isolation", "RC")
    observations: list[dict[str, Any]] = []

    for txn in valid_txns:
        txn_id = str(txn["txn_id"])
        txn_start = int(txn.get("start_at_ms", 0))
        txn_isolation = txn.get("isolation")
        for read in txn.get("reads") or []:
            read_id = str(read.get("id", f"{txn_id}-read-{len(observations) + 1}"))
            isolation = read.get("isolation") or txn_isolation or manifest.get("isolation") or default_isolation
            policy = levels.get(isolation, {})
            boundary_mode = policy.get("snapshot_boundary", "read_time")
            allow_dirty = bool(policy.get("allow_dirty_read", False))

            read_at = int(read["at_ms"])
            snapshot_boundary = read_at if boundary_mode == "read_time" else txn_start
            resource = resource_key(read["table"], str(read["row"]))
            versions = store.get(resource, [])

            snapshot_result = evaluate_read(
                versions, read_at, snapshot_boundary, txn_id, allow_dirty
            )
            current_result = evaluate_read(
                versions, read_at, read_at, txn_id, False
            )

            snapshot_version = snapshot_result["visible_version"]
            current_version = current_result["visible_version"]
            diff_kind = _diff_kind(snapshot_version, current_version)
            observations.append(
                {
                    "read_id": read_id,
                    "manifest_id": manifest.get("manifest_id"),
                    "txn_id": txn_id,
                    "terminal": txn.get("terminal"),
                    "table": read["table"],
                    "row": str(read["row"]),
                    "resource": resource,
                    "at_ms": read_at,
                    "isolation": isolation,
                    "intended_read_kind": read.get("intended", "snapshot"),
                    "snapshot_boundary_ms": snapshot_boundary,
                    "snapshot_allow_dirty": allow_dirty,
                    "snapshot_version": snapshot_version,
                    "snapshot_writer": snapshot_result["visible_writer"],
                    "snapshot_skipped": snapshot_result["skipped_versions"],
                    "current_version": current_version,
                    "current_writer": current_result["visible_writer"],
                    "current_skipped": current_result["skipped_versions"],
                    "changed": diff_kind != DIFF_NO_DIFF,
                    "diff_kind": diff_kind,
                }
            )

    observations.sort(key=lambda item: item["read_id"])
    return observations


def visibility_difference_list(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只保留快照读与当前读版本不一致的读操作，形成差异清单。"""
    return [
        {
            "read_id": item["read_id"],
            "manifest_id": item["manifest_id"],
            "txn_id": item["txn_id"],
            "isolation": item["isolation"],
            "resource": item["resource"],
            "at_ms": item["at_ms"],
            "snapshot_boundary_ms": item["snapshot_boundary_ms"],
            "snapshot_version": item["snapshot_version"],
            "current_version": item["current_version"],
            "diff_kind": item["diff_kind"],
            "snapshot_skipped": item["snapshot_skipped"],
            "current_skipped": item["current_skipped"],
        }
        for item in observations
        if item["changed"]
    ]
