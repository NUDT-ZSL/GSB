"""热点阶段与热点节点排序。

分量 A：阶段自身耗时占作业总耗时的千分比。
分量 B：阶段在节点上的资源消耗占该节点同资源总量比例的平均值（千分比）。
总分 = weight_a * A + weight_b * B，均为整数运算。
"""

from __future__ import annotations

from .common import RESOURCE_TYPES, byte_key, permille


def _stage_component_b(account: dict, node_totals: dict) -> tuple[int, dict]:
    per_resource = {}
    present = 0
    total = 0
    for resource in RESOURCE_TYPES:
        value = account["values"].get(resource, 0)
        share = permille(value, node_totals.get(resource, 0))
        per_resource[resource] = share
        present += share
        total += 1
    return present // total, per_resource


def rank_stage_hotspots(tree_result: dict, node_accounts: dict, weight_a: int, weight_b: int) -> list[dict]:
    job_totals = {job_id: payload["total_duration"] for job_id, payload in tree_result["trees"].items()}
    duration_index = {(row["job_id"], row["stage_id"]): row for row in tree_result["durations"]}

    rows = []
    for node_id in sorted(node_accounts, key=byte_key):
        account_payload = node_accounts[node_id]
        node_totals = account_payload["node_totals"]
        for account in account_payload["stage_accounts"]:
            stage_key = account["stage_key"]
            job_id = account["job_id"]
            stage_id = account["stage_id"]
            duration_row = duration_index.get((job_id, stage_id))
            self_duration = duration_row["self_duration"] if duration_row else None
            if self_duration is None:
                component_a = 0
            else:
                component_a = permille(self_duration, job_totals.get(job_id, 0))
            component_b, per_resource = _stage_component_b(account, node_totals)
            score = weight_a * component_a + weight_b * component_b
            rows.append(
                {
                    "stage_key": stage_key,
                    "job_id": job_id,
                    "stage_id": stage_id,
                    "node_id": node_id,
                    "component_a_permille": component_a,
                    "component_b_permille": component_b,
                    "component_b_by_resource": per_resource,
                    "hotspot_score": score,
                }
            )

    rows.sort(key=lambda row: (-row["hotspot_score"], byte_key(row["stage_key"]), byte_key(row["node_id"])))
    for index, row in enumerate(rows):
        row["rank"] = index + 1
    return rows


def rank_node_hotspots(node_accounts: dict, stage_hotspots: list[dict], weight_a: int, weight_b: int) -> list[dict]:
    per_node_a: dict[str, list[int]] = {}
    per_node_b: dict[str, dict[str, list[int]]] = {}
    distinct_stage_count: dict[str, set] = {}
    for row in stage_hotspots:
        node_id = row["node_id"]
        per_node_a.setdefault(node_id, []).append(row["component_a_permille"])
        bucket = per_node_b.setdefault(node_id, {resource: [] for resource in RESOURCE_TYPES})
        for resource, share in row["component_b_by_resource"].items():
            bucket[resource].append(share)
        distinct_stage_count.setdefault(node_id, set()).add(row["stage_key"])

    rows = []
    for node_id in sorted(node_accounts, key=byte_key):
        a_values = per_node_a.get(node_id, [])
        component_a = sum(a_values) // len(a_values) if a_values else 0
        bucket = per_node_b.get(node_id, {})
        resource_shares = {}
        b_parts = []
        for resource in RESOURCE_TYPES:
            values = bucket.get(resource, [])
            share = sum(values) // len(values) if values else 0
            resource_shares[resource] = share
            b_parts.append(share)
        component_b = sum(b_parts) // len(b_parts)
        score = weight_a * component_a + weight_b * component_b
        rows.append(
            {
                "node_id": node_id,
                "component_a_permille": component_a,
                "component_b_permille": component_b,
                "component_b_by_resource": resource_shares,
                "hotspot_stage_count": len(distinct_stage_count.get(node_id, set())),
                "hotspot_score": score,
            }
        )

    rows.sort(key=lambda row: (-row["hotspot_score"], byte_key(row["node_id"])))
    for index, row in enumerate(rows):
        row["rank"] = index + 1
    return rows
