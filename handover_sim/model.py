"""交接单/配置的加载与声明校验。

交接单 JSON 结构见 samples/manifests/*.json。核心概念：
- 三张关联表固定为 ``barcode``（样本条码）、``container``（容器位置）、``record``（交接记录）。
- 每个事务声明 ``lock_order``：按数组顺序逐行加锁，条目含逻辑时刻 ``at_ms``、
  ``table``、``row`` 与锁模式 ``mode``（S 共享 / X 排他）。
- 校验失败的事务产出可定位到 ``manifest_id + txn_id`` 的拒绝记录，
  该事务不进入模拟，但不影响同单其余事务。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "samples" / "isolation_config.json"

TABLE_NAMES = ("barcode", "container", "record")
LOCK_MODES = ("S", "X")


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    return load_json(path or DEFAULT_CONFIG_PATH)


def resource_key(table: str, row: str) -> str:
    return f"{table}:{row}"


def parse_resource(key: str) -> tuple[str, str]:
    table, _, row = key.partition(":")
    return table, row


def _is_handover_doc(doc: dict[str, Any]) -> bool:
    return "manifest_id" in doc or "manifest_files" in doc or "manifests" in doc


def load_handover_file(path: str | Path) -> list[tuple[str, dict[str, Any]]]:
    """加载交接单文件，返回 ``[(来源标签, manifest 文档), ...]``。

    支持三种形态：单个交接单对象、``{"manifests": [...]}`` 内联批次、
    ``{"manifest_files": [...]}`` 外部文件批次（路径相对批次文件解析）。
    隔离配置等非交接单 JSON 返回空列表。
    """
    path = Path(path).resolve()
    doc = load_json(path)
    if not isinstance(doc, dict) or not _is_handover_doc(doc):
        return []

    results: list[tuple[str, dict[str, Any]]] = []
    if "manifest_id" in doc:
        results.append((str(path), doc))

    for index, manifest in enumerate(doc.get("manifests", []) or []):
        label = f"{path}#manifests[{index}]"
        results.append((label, manifest))

    for rel in doc.get("manifest_files", []) or []:
        child_path = (path.parent / rel).resolve()
        for label, manifest in load_handover_file(child_path):
            results.append((f"{path} -> {label}", manifest))

    return results


def collect_handover_paths(path: str | Path) -> list[Path]:
    """命令行入口：文件直接返回；目录递归收集其中的交接单 JSON。"""
    path = Path(path)
    if path.is_file():
        return [path]
    if path.is_dir():
        return sorted(p for p in path.rglob("*.json") if load_handover_file(p))
    raise FileNotFoundError(f"交接单路径不存在: {path}")


def _row_index(manifest: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    index: dict[tuple[str, str], dict[str, Any]] = {}
    for table_name, table in (manifest.get("tables") or {}).items():
        for row in table.get("rows", []) or []:
            index[(table_name, str(row.get("row_id")))] = row
    return index


def validate_manifest(
    manifest: dict[str, Any], config: dict[str, Any] | None = None
) -> dict[str, Any]:
    """校验一张交接单的全部事务声明。

    返回 ``{"rejections": [...], "valid_txn_ids": [...], "invalid_txn_ids": [...]}``。
    每条拒绝记录包含 ``manifest_id``、``txn_id``、``code``、``detail``，
    可直接定位到交接单与事务编号。
    """
    config = config or load_config()
    manifest_id = str(manifest.get("manifest_id", "<unknown-manifest>"))
    rejections: list[dict[str, Any]] = []
    row_index = _row_index(manifest)
    declared_tables = set((manifest.get("tables") or {}).keys())

    def reject(txn_id: str | None, code: str, detail: str) -> None:
        rejections.append(
            {
                "manifest_id": manifest_id,
                "txn_id": txn_id,
                "code": code,
                "detail": detail,
            }
        )

    tables = manifest.get("tables") or {}
    for required in TABLE_NAMES:
        if required not in tables:
            reject(
                None,
                "MISSING_TABLE",
                f"交接单缺少必需关联表 '{required}'（{config.get('table_labels', {}).get(required, '')}）",
            )

    transactions = manifest.get("transactions") or []
    seen_txn_ids: set[str] = set()
    valid_ids: list[str] = []
    invalid_ids: list[str] = []

    for txn in transactions:
        txn_id = str(txn.get("txn_id", "<missing-txn-id>"))
        txn_issues: list[str] = []

        if txn_id in seen_txn_ids:
            reject(txn_id, "DUPLICATE_TXN_ID", f"事务编号 {txn_id} 在交接单 {manifest_id} 中重复声明")
            txn_issues.append("duplicate")
        seen_txn_ids.add(txn_id)

        completion = txn.get("completion") or {}
        completion_status = completion.get("status", "committed")
        if completion_status not in ("committed", "aborted"):
            reject(
                txn_id,
                "BAD_COMPLETION_STATUS",
                f"completion.status={completion_status!r} 非法，只支持 committed/aborted",
            )
            txn_issues.append("completion")

        completion_at = completion.get("at_ms")
        if not isinstance(completion_at, int):
            reject(txn_id, "BAD_LOGICAL_TIME", "completion.at_ms 必须是整数毫秒逻辑时刻")
            txn_issues.append("time")
            completion_at = None

        lock_order = txn.get("lock_order") or []
        prev_at: int | None = None
        max_op_at = completion_at if isinstance(completion_at, int) else -1

        for position, entry in enumerate(lock_order):
            if not isinstance(entry, dict):
                reject(txn_id, "BAD_LOCK_ENTRY", f"lock_order[{position}] 不是对象: {entry!r}")
                txn_issues.append("lock-entry")
                continue
            at_ms = entry.get("at_ms")
            table = entry.get("table")
            row = entry.get("row")
            mode = entry.get("mode")

            if not isinstance(at_ms, int):
                reject(txn_id, "BAD_LOGICAL_TIME",
                       f"{txn_id} lock_order[{position}] at_ms 必须是整数毫秒，实际 {at_ms!r}")
                txn_issues.append("time")
            else:
                max_op_at = max(max_op_at, at_ms)
                if prev_at is not None and at_ms < prev_at:
                    reject(
                        txn_id,
                        "ORDER_TIMESTAMP_REVERSAL",
                        f"加锁顺序第 {position} 步逻辑时刻 {at_ms}ms 早于上一步 {prev_at}ms："
                        f"声明顺序与逻辑时刻自相矛盾（资源 {table}:{row}）",
                    )
                    txn_issues.append("order-reversal")
                prev_at = at_ms

            if mode not in LOCK_MODES:
                reject(txn_id, "BAD_LOCK_MODE",
                       f"{txn_id} lock_order[{position}] mode={mode!r} 非法，只支持 S/X")
                txn_issues.append("mode")

            if table not in TABLE_NAMES:
                reject(txn_id, "UNKNOWN_TABLE",
                       f"{txn_id} 引用了不存在的表 '{table}'（第 {position} 步，行 {row!r}）")
                txn_issues.append("table")
            elif (table, str(row)) not in row_index:
                reject(txn_id, "UNKNOWN_ROW",
                       f"{txn_id} 加锁引用了表 '{table}' 中不存在的行标识 '{row}'（第 {position} 步）")
                txn_issues.append("row")
            elif table not in declared_tables:
                reject(txn_id, "UNKNOWN_TABLE", f"{txn_id} 引用表 '{table}'，但交接单未提供该表定义")
                txn_issues.append("table")

        for write in txn.get("writes") or []:
            at_ms = write.get("at_ms")
            if isinstance(at_ms, int):
                max_op_at = max(max_op_at, at_ms)
            table = write.get("table")
            row = write.get("row")
            if table in TABLE_NAMES and (table, str(row)) not in row_index:
                reject(txn_id, "UNKNOWN_ROW",
                       f"{txn_id} 写操作引用了表 '{table}' 中不存在的行标识 '{row}'")
                txn_issues.append("row")

        for read in txn.get("reads") or []:
            at_ms = read.get("at_ms") if isinstance(read, dict) else None
            if isinstance(at_ms, int):
                max_op_at = max(max_op_at, at_ms)
            if isinstance(read, dict):
                table = read.get("table")
                row = read.get("row")
                if table in TABLE_NAMES and (table, str(row)) not in row_index:
                    reject(txn_id, "UNKNOWN_ROW",
                           f"{txn_id} 读操作 {read.get('id')} 引用了表 '{table}' 中不存在的行标识 '{row}'")
                    txn_issues.append("row")

        if isinstance(completion_at, int) and max_op_at > completion_at:
            reject(
                txn_id,
                "COMPLETION_BEFORE_OP",
                f"事务声明 {completion_status} 时刻 {completion_at}ms 早于其最后一个操作时刻 "
                f"{max_op_at}ms，完成状态与操作时间线自相矛盾",
            )
            txn_issues.append("completion-time")

        if txn_issues:
            invalid_ids.append(txn_id)
        else:
            valid_ids.append(txn_id)

    return {
        "manifest_id": manifest_id,
        "rejections": rejections,
        "valid_txn_ids": valid_ids,
        "invalid_txn_ids": invalid_ids,
    }
