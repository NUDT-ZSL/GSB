"""站点登记表读取与 E_SITE 冲突校验。"""

from __future__ import annotations

from typing import Any

from .constants import E_SITE


def load_registry(payload: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """解析登记表，返回 ``(有效站点表, E_SITE 发现列表)``。

    规则：
    - 站点编号重复：每条重复行都产生一条 E_SITE，聚合以首次出现的记录为准；
    - 父引用缺失（指向不存在的站点编号）：E_SITE，该站点按根站点处理；
    - 缺少必填字段（site_id）同样记 E_SITE 并跳过该行。
    """
    findings: list[dict[str, Any]] = []
    sites: dict[str, dict[str, Any]] = {}
    raw_rows = payload.get("sites", []) if isinstance(payload, dict) else []

    for row_index, row in enumerate(raw_rows, start=1):
        if not isinstance(row, dict):
            findings.append(
                {
                    "code": E_SITE,
                    "severity": "error",
                    "kind": "REGISTRY_ROW_NOT_OBJECT",
                    "row_index": row_index,
                    "message": f"登记表第 {row_index} 行不是对象，已跳过",
                    "details": {"row": row},
                }
            )
            continue
        sid = row.get("site_id")
        if not sid or not isinstance(sid, str):
            findings.append(
                {
                    "code": E_SITE,
                    "severity": "error",
                    "kind": "MISSING_SITE_ID",
                    "row_index": row_index,
                    "message": f"登记表第 {row_index} 行缺少 site_id，已跳过",
                }
            )
            continue
        if sid in sites:
            findings.append(
                {
                    "code": E_SITE,
                    "severity": "error",
                    "kind": "DUPLICATE_SITE_ID",
                    "site_id": sid,
                    "row_index": row_index,
                    "first_row_index": sites[sid].get("_row_index"),
                    "message": f"站点编号 {sid} 在登记表中重复（第 "
                    f"{sites[sid].get('_row_index')} 行与第 {row_index} 行），以首次登记为准",
                    "details": {
                        "first_name": sites[sid].get("name"),
                        "duplicate_name": row.get("name"),
                        "first_parent": sites[sid].get("parent_id"),
                        "duplicate_parent": row.get("parent_id"),
                    },
                }
            )
            continue
        record = dict(row)
        record["_row_index"] = row_index
        sites[sid] = record

    valid_ids = set(sites)
    for sid, record in sites.items():
        parent = record.get("parent_id")
        if parent is not None and parent != "" and parent not in valid_ids:
            findings.append(
                {
                    "code": E_SITE,
                    "severity": "error",
                    "kind": "PARENT_MISSING",
                    "site_id": sid,
                    "row_index": record.get("_row_index"),
                    "missing_parent": parent,
                    "message": f"站点 {sid} 的链路层级父引用 {parent} 在登记表中不存在，"
                    "按根站点处理并提请核对",
                    "details": {"parent_id": parent},
                }
            )
            record["_parent_missing"] = parent
            record["parent_id"] = None

    return sites, findings
