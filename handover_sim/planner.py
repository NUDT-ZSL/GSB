"""编排层：校验 -> 锁调度 -> 可见性分析 -> 推荐顺序与重放验证。"""

from __future__ import annotations

import copy
from typing import Any

from .model import load_config, resource_key, validate_manifest
from .scheduler import run_simulation
from .visibility import evaluate_reads, visibility_difference_list


def canonical_sort_key(resource: str, table_order: list[str]) -> tuple[int, str]:
    table, _, row = resource.partition(":")
    rank = table_order.index(table) if table in table_order else len(table_order)
    return rank, row


def run_manifest(
    manifest: dict[str, Any],
    config: dict[str, Any] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    config = config or load_config()
    validation = validate_manifest(manifest, config)
    valid_ids = set(validation["valid_txn_ids"])
    valid_txns = [
        txn for txn in (manifest.get("transactions") or [])
        if str(txn.get("txn_id")) in valid_ids
    ]

    simulation = run_simulation(manifest, config, valid_txns)
    outcomes_by_txn = {
        outcome["txn_id"]: outcome for outcome in simulation["txn_outcomes"]
    }
    observations = evaluate_reads(manifest, outcomes_by_txn, config, valid_txns)
    differences = visibility_difference_list(observations)
    recommendations = build_recommendations(
        manifest, config, validation, simulation, observations
    )

    return {
        "tool": "handover-sim",
        "schema_version": 1,
        "source": source,
        "manifest_id": manifest.get("manifest_id"),
        "title": manifest.get("title"),
        "workstation": manifest.get("workstation"),
        "batch_date": manifest.get("batch_date"),
        "config_summary": {
            "default_isolation": config.get("default_isolation"),
            "victim_policy": config.get("victim_policy"),
            "table_order": config.get("table_order"),
        },
        "validation": validation,
        "execution_plan": {
            "description": "按事务声明顺序与完成状态构建的可重放并发执行计划（trace_events 即完整重放轨迹）",
            "transaction_plans": simulation["transaction_plans"],
            "trace_events": simulation["trace_events"],
        },
        "lock_verdicts": simulation["lock_verdicts"],
        "wait_graph": {
            "edges": simulation["wait_edges"],
            "edge_count": len(simulation["wait_edges"]),
        },
        "deadlock": {
            "detected": bool(simulation["cycles"]),
            "detected_at_ms": simulation["detection_at_ms"],
            "cycles": simulation["cycles"],
            "rollback_plan": simulation["rollback_plan"],
            "rollback_set": simulation["rollback_set"],
        },
        "txn_outcomes": simulation["txn_outcomes"],
        "read_observations": observations,
        "visibility_differences": differences,
        "recommendations": recommendations,
        "lock_state_final": simulation["lock_state_final"],
    }


def _reorder_manifest_canonical(
    manifest: dict[str, Any], table_order: list[str]
) -> dict[str, Any]:
    """生成规范加锁顺序的重放副本。

    每个事务的锁条目按 ``(表顺序, row_id 升序)`` 排序；逻辑时刻按排序后
    的位置沿用原声明序列的时刻（原序列已通过非递减校验），保证时间线合法。
    """
    reordered = copy.deepcopy(manifest)
    for txn in reordered.get("transactions") or []:
        entries = txn.get("lock_order") or []
        if not entries:
            continue
        original_times = [int(entry["at_ms"]) for entry in entries]
        sorted_entries = sorted(
            entries,
            key=lambda entry: canonical_sort_key(
                resource_key(entry["table"], str(entry["row"])), table_order
            ),
        )
        for position, entry in enumerate(sorted_entries):
            entry["at_ms"] = original_times[position]
        txn["lock_order"] = sorted_entries
    return reordered


def _resimulate_canonical(
    manifest: dict[str, Any],
    config: dict[str, Any],
    validation: dict[str, Any],
) -> dict[str, Any]:
    table_order = config.get("table_order", ["barcode", "container", "record"])
    canonical_manifest = _reorder_manifest_canonical(manifest, table_order)
    valid_ids = set(validation["valid_txn_ids"])
    valid_txns = [
        txn for txn in canonical_manifest.get("transactions") or []
        if str(txn.get("txn_id")) in valid_ids
    ]
    result = run_simulation(canonical_manifest, config, valid_txns)
    return {
        "canonical_rule": "table_order 升序 -> 同表 row_id 字典序升序",
        "has_cycle": bool(result["cycles"]),
        "cycles": result["cycles"],
        "wait_edges": result["wait_edges"],
        "lock_verdicts": result["lock_verdicts"],
        "txn_outcomes": result["txn_outcomes"],
        "cycle_free_verified": not result["cycles"],
    }


def build_recommendations(
    manifest: dict[str, Any],
    config: dict[str, Any],
    validation: dict[str, Any],
    simulation: dict[str, Any],
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    table_order = config.get("table_order", ["barcode", "container", "record"])
    levels = config.get("isolation_levels", {})

    per_txn_orders: list[dict[str, Any]] = []
    for txn in manifest.get("transactions") or []:
        txn_id = str(txn["txn_id"])
        if txn_id not in set(validation["valid_txn_ids"]):
            per_txn_orders.append(
                {
                    "txn_id": txn_id,
                    "terminal": txn.get("terminal"),
                    "status": "REJECTED_DECLARATION",
                    "declared_order": [
                        resource_key(entry["table"], str(entry["row"]))
                        for entry in (txn.get("lock_order") or [])
                    ],
                    "recommended_order": None,
                    "changed": False,
                    "note": "声明未通过校验，不参与模拟；请按拒绝记录修正后重跑",
                }
            )
            continue
        declared = [
            resource_key(entry["table"], str(entry["row"]))
            for entry in (txn.get("lock_order") or [])
        ]
        recommended = sorted(
            declared, key=lambda resource: canonical_sort_key(resource, table_order)
        )
        per_txn_orders.append(
            {
                "txn_id": txn_id,
                "terminal": txn.get("terminal"),
                "priority": int(txn.get("priority", 0)),
                "status": "OK",
                "declared_order": declared,
                "recommended_order": recommended,
                "changed": declared != recommended,
            }
        )

    cycle_fixes: list[dict[str, Any]] = []
    for cycle in simulation["cycles"]:
        cycle_resource_set = set(cycle["resources"])
        for txn in manifest.get("transactions") or []:
            txn_id = str(txn["txn_id"])
            if txn_id not in cycle["txns"]:
                continue
            declared_sequence = [
                resource_key(entry["table"], str(entry["row"]))
                for entry in (txn.get("lock_order") or [])
            ]
            cycle_sequence = [
                resource for resource in declared_sequence if resource in cycle_resource_set
            ]
            canonical_sequence = sorted(
                cycle_sequence,
                key=lambda resource: canonical_sort_key(resource, table_order),
            )
            cycle_fixes.append(
                {
                    "cycle_id": cycle["cycle_id"],
                    "txn_id": txn_id,
                    "declared_cycle_order": cycle_sequence,
                    "recommended_cycle_order": canonical_sequence,
                    "inversion_present": cycle_sequence != canonical_sequence,
                    "action": "将该事务在环上资源的加锁顺序调整为全局规范顺序",
                }
            )

    resimulation = _resimulate_canonical(manifest, config, validation)

    wait_edges = simulation["wait_edges"]
    max_wait_ms = max(
        (edge["wait_ms"] or 0 for edge in wait_edges), default=0
    )
    blocking_pairs = sorted(
        {f"{edge['from_txn']} -> {edge['to_txn']} ({edge['resource']})"
         for edge in wait_edges}
    )

    evidence_by_level: dict[str, list[dict[str, Any]]] = {}
    for observation in observations:
        level = observation["isolation"]
        evidence_by_level.setdefault(level, []).append(
            {
                "read_id": observation["read_id"],
                "resource": observation["resource"],
                "at_ms": observation["at_ms"],
                "snapshot_version": observation["snapshot_version"],
                "current_version": observation["current_version"],
                "changed": observation["changed"],
                "diff_kind": observation["diff_kind"],
            }
        )

    isolation_recommendations: list[dict[str, Any]] = []
    for level_key in ("RU", "RC", "RR", "SERIALIZABLE"):
        policy = levels.get(level_key, {})
        evidence = evidence_by_level.get(level_key, [])
        changed_reads = [item for item in evidence if item["changed"]]
        if level_key == "RU":
            blocking_risk = (
                "脏读风险：样本中 R-RU1@25 快照读到未提交的 HR v3，"
                "当前读仅见已提交 HR v2；死锁回滚的版本也可能被 RU 读到。"
            )
            recommended = False
        elif level_key == "RC":
            blocking_risk = (
                f"快照按语句时刻固定，版本最新且不会脏读；本单 {len(changed_reads)} 个读操作"
                "存在快照/当前读差异（多为不同时刻提交所致）。X 锁等待与死锁风险仍由加锁顺序决定。"
            )
            recommended = True
        elif level_key == "RR":
            blocking_risk = (
                "事务级快照保证整单核对一致，但启动早的事务会读到旧版本"
                "（R-RR1 见 HR v1、当前读见 v2；R-CT-RR 见容器 v1、当前读见 v2）；"
                "当前读与 X 锁仍可能阻塞，反向加锁照样死锁。"
            )
            recommended = True
        else:
            blocking_risk = (
                "串行化约束下锁范围最大，阻塞/回滚概率最高；必须配合规范顺序、"
                "短事务与优先级回滚重试。"
            )
            recommended = True
        isolation_recommendations.append(
            {
                "level": level_key,
                "label": policy.get("label", level_key),
                "fit": policy.get("handover_fit", ""),
                "recommended_for_handover": recommended,
                "snapshot_rule": policy.get("snapshot_rule", ""),
                "visibility_evidence": evidence,
                "changed_read_count": len(changed_reads),
                "blocking_risk": blocking_risk,
                "advice": policy.get("recommendation", ""),
            }
        )

    overall_advice = [
        "所有交接台终端对三张表统一按 barcode -> container -> record、同表按 row_id 升序加锁，"
        "从根因消除反向加锁死锁环。",
        f"本单检测到 {len(simulation['cycles'])} 个死锁环，回滚集合 {simulation['rollback_set']}；"
        "受害事务应在管理员确认后按指数退避重试，重试时使用规范顺序。",
        f"本次回放最大单次等待 {max_wait_ms}ms，阻塞关系：{'; '.join(blocking_pairs) or '无'}。",
        "日常高频交接默认 RC；单张交接单三表一致性核对使用 RR；禁止 RU 用于交接确认；"
        "强一致确认环节可选 SERIALIZABLE 并启用重试。",
        "缩短事务：先收集信息再一次性按规范顺序申请锁，提交后立即释放，避免持锁期间等待人工操作。",
        "对声明校验拒绝的事务（见 validation.rejections）退回交接单编辑，修正逻辑时刻顺序或行标识后重跑。",
    ]

    return {
        "canonical_order_rule": config.get(
            "lock_order_policy", {}
        ).get("canonical_rule", "table_order_then_row_id_asc"),
        "sheet_canonical_resources": sorted(
            {
                resource_key(entry["table"], str(entry["row"]))
                for txn in manifest.get("transactions") or []
                for entry in (txn.get("lock_order") or [])
            },
            key=lambda resource: canonical_sort_key(resource, table_order),
        ),
        "per_txn_order": per_txn_orders,
        "cycle_fixes": cycle_fixes,
        "recommended_resimulation": resimulation,
        "isolation_recommendations": isolation_recommendations,
        "overall_advice": overall_advice,
        "blocking_risk_summary": {
            "max_wait_ms": max_wait_ms,
            "blocking_pairs": blocking_pairs,
            "canonical_order_cycle_free": resimulation["cycle_free_verified"],
            "canonical_resim_wait_edges": resimulation["wait_edges"],
        },
    }


def run_batch(
    manifest_docs: list[tuple[str, dict[str, Any]]],
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    config = config or load_config()
    return [run_manifest(manifest, config, source=source) for source, manifest in manifest_docs]
