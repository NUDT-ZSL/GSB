from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .model import write_json


def _load(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _tx_map(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item["transaction_id"]): item
        for item in payload.get("transactions", [])
        if isinstance(item, dict) and item.get("transaction_id")
    }


def _action_names(transaction: dict[str, Any]) -> list[str]:
    return [
        str(item.get("action_name"))
        for item in transaction.get("compensation_actions", [])
        if item.get("status") in {"APPLIED", "RECONCILED_FROM_CHECKPOINT"}
    ]


def _state_signature(transaction: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": transaction.get("status"),
        "step_states": transaction.get("step_states", {}),
        "completion_order": transaction.get("completion_order", []),
        "compensated_steps": transaction.get("compensated_steps", []),
        "compensation_actions": _action_names(transaction),
        "resource_holdings": transaction.get("resource_holdings", {}),
    }


def _type_totals(snapshot: Iterable[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {"DEVICE": 0, "DOOR": 0}
    for item in snapshot:
        resource_type = str(item.get("resource_type"))
        if resource_type in totals:
            totals[resource_type] += int(item.get("quantity", 0))
    return totals


def compare_with_baseline(
    run: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    run_map = _tx_map(run)
    baseline_map = _tx_map(baseline)
    mismatches: list[dict[str, Any]] = []
    success_mismatches: list[dict[str, Any]] = []
    for transaction_id in sorted(set(run_map) | set(baseline_map)):
        current = run_map.get(transaction_id)
        expected = baseline_map.get(transaction_id)
        if current is None or expected is None:
            mismatches.append(
                {
                    "transaction_id": transaction_id,
                    "reason": "TRANSACTION_MISSING",
                    "kernel": current is not None,
                    "baseline": expected is not None,
                }
            )
            continue
        if current.get("status") != expected.get("status"):
            mismatches.append(
                {
                    "transaction_id": transaction_id,
                    "reason": "STATUS_MISMATCH",
                    "kernel_status": current.get("status"),
                    "baseline_status": expected.get("status"),
                }
            )
        if current.get("status") == "SUCCEEDED":
            if current.get("resource_holdings", {}) != expected.get("resource_holdings", {}):
                success_mismatches.append(
                    {
                        "transaction_id": transaction_id,
                        "kernel_holdings": current.get("resource_holdings", {}),
                        "baseline_holdings": expected.get("resource_holdings", {}),
                    }
                )
    occupancy_match = (
        run.get("current_resource_occupancy", [])
        == baseline.get("current_resource_occupancy", [])
    )
    counts_match = run.get("terminal_counts", {}) == {
        key: value
        for key, value in baseline.get("terminal_counts", {}).items()
        if value
    }
    return {
        "baseline_kind": baseline.get("benchmark_kind"),
        "status_match": not mismatches,
        "terminal_counts_match": counts_match,
        "success_resources_match": not success_mismatches,
        "global_occupancy_match": occupancy_match,
        "status_mismatches": mismatches,
        "success_resource_mismatches": success_mismatches,
        "successful_transaction_count": sum(
            1 for item in run_map.values() if item.get("status") == "SUCCEEDED"
        ),
        "passed": not mismatches and not success_mismatches and occupancy_match,
    }


def compare_with_reference(
    run: dict[str, Any], reference: dict[str, Any]
) -> dict[str, Any]:
    run_map = _tx_map(run)
    mismatches: list[dict[str, Any]] = []
    checked = 0
    for expected in reference.get("transactions", []):
        transaction_id = str(expected.get("transaction_id"))
        current = run_map.get(transaction_id)
        checked += 1
        if current is None:
            mismatches.append(
                {"transaction_id": transaction_id, "reason": "TRANSACTION_MISSING"}
            )
            continue
        expected_status = (
            "COMPENSATED"
            if expected.get("reference_status") == "COMPENSATED"
            else "NEEDS_REVIEW"
        )
        if current.get("status") != expected_status:
            mismatches.append(
                {
                    "transaction_id": transaction_id,
                    "reason": "STATUS_MISMATCH",
                    "kernel_status": current.get("status"),
                    "reference_status": expected_status,
                }
            )
        if current.get("resource_holdings", {}) != expected.get(
            "expected_resource_holdings", {}
        ):
            mismatches.append(
                {
                    "transaction_id": transaction_id,
                    "reason": "HOLDINGS_MISMATCH",
                    "kernel_holdings": current.get("resource_holdings", {}),
                    "reference_holdings": expected.get("expected_resource_holdings", {}),
                }
            )
        if expected.get("reference_status") == "COMPENSATED":
            kernel_actions = _action_names(current)
            reference_actions = [
                str(item.get("action_name"))
                for item in expected.get("compensation_actions", [])
            ]
            if kernel_actions != reference_actions:
                mismatches.append(
                    {
                        "transaction_id": transaction_id,
                        "reason": "COMPENSATION_ORDER_MISMATCH",
                        "kernel_actions": kernel_actions,
                        "reference_actions": reference_actions,
                    }
                )
            if not expected.get("idempotent_retry_verified", False):
                mismatches.append(
                    {
                        "transaction_id": transaction_id,
                        "reason": "REFERENCE_IDEMPOTENT_RETRY_NOT_VERIFIED",
                    }
                )
    ledger_keys = [
        str(item.get("idempotency_key")) for item in run.get("compensation_ledger", [])
    ]
    unique_ledger_keys = len(ledger_keys) == len(set(ledger_keys))
    return {
        "reference_kind": reference.get("reference_kind"),
        "checked_transaction_count": checked,
        "result_match": not mismatches,
        "ledger_idempotency_keys_unique": unique_ledger_keys,
        "mismatches": mismatches,
        "passed": not mismatches and unique_ledger_keys,
    }


def consistency_audit(
    run: dict[str, Any], checkpoints: Iterable[dict[str, Any]]
) -> dict[str, Any]:
    checkpoint_by_tx: dict[str, list[dict[str, Any]]] = {}
    for checkpoint in checkpoints:
        checkpoint_by_tx.setdefault(str(checkpoint.get("transaction_id")), []).append(
            checkpoint
        )
    for items in checkpoint_by_tx.values():
        items.sort(key=lambda item: int(item.get("checkpoint_seq", 0)))

    reports: list[dict[str, Any]] = []
    inconsistent: list[dict[str, Any]] = []
    attention_items: list[dict[str, Any]] = []
    compensated_ids: list[str] = []
    review_ids: list[str] = []
    for transaction in run.get("transactions", []):
        status = transaction.get("status")
        if status not in {"COMPENSATED", "NEEDS_REVIEW"}:
            continue
        transaction_id = str(transaction["transaction_id"])
        holdings = dict(transaction.get("resource_holdings", {}))
        device_holdings = {
            key: quantity
            for key, quantity in holdings.items()
            if key.startswith("DEVICE:")
        }
        access_holdings = {
            key: quantity
            for key, quantity in holdings.items()
            if key.startswith("DOOR:")
        }
        expected_reverse = list(reversed(transaction.get("completed_steps", [])))
        actual_steps = [
            str(item.get("step_id"))
            for item in transaction.get("compensation_actions", [])
            if item.get("status") in {"APPLIED", "RECONCILED_FROM_CHECKPOINT"}
        ]
        action_keys = [
            str(item.get("idempotency_key"))
            for item in transaction.get("compensation_actions", [])
            if item.get("status") in {"APPLIED", "RECONCILED_FROM_CHECKPOINT"}
        ]
        unique_actions = len(action_keys) == len(set(action_keys))
        reverse_order_valid = actual_steps == expected_reverse
        tx_checkpoints = checkpoint_by_tx.get(transaction_id, [])
        residual_trace = []
        for key, quantity in sorted(holdings.items()):
            sources = []
            for checkpoint in tx_checkpoints:
                effects = checkpoint.get("applied_resource_effects", [])
                if any(effect.get("resource_key") == key for effect in effects):
                    sources.append(
                        {
                            "checkpoint_id": checkpoint.get("checkpoint_id"),
                            "position_id": checkpoint.get("position_id"),
                            "step_id": checkpoint.get("step_id"),
                            "checkpoint_kind": checkpoint.get("checkpoint_kind"),
                        }
                    )
            residual_trace.append(
                {
                    "resource_key": key,
                    "quantity": quantity,
                    "acquisition_checkpoints": sources,
                }
            )
        if status == "COMPENSATED":
            compensated_ids.append(transaction_id)
            all_consistent = (
                not holdings
                and not device_holdings
                and not access_holdings
                and unique_actions
                and reverse_order_valid
            )
            conclusion = "CONSISTENT" if all_consistent else "INCONSISTENT"
            if not all_consistent:
                item = {
                    "transaction_id": transaction_id,
                    "device_holdings": device_holdings,
                    "access_holdings": access_holdings,
                    "residual_trace": residual_trace,
                    "compensation_actions": transaction.get(
                        "compensation_actions", []
                    ),
                }
                inconsistent.append(item)
                attention_items.append(item)
        else:
            review_ids.append(transaction_id)
            all_consistent = None
            conclusion = "NEEDS_REVIEW"
            item = {
                "transaction_id": transaction_id,
                "reason": "NO_TRUSTED_EXIT_RECORD",
                "device_holdings": device_holdings,
                "access_holdings": access_holdings,
                "residual_trace": residual_trace,
                "latest_checkpoint_id": transaction.get("latest_checkpoint_id"),
                "compensation_actions": transaction.get(
                    "compensation_actions", []
                ),
            }
            attention_items.append(item)
        reports.append(
            {
                "transaction_id": transaction_id,
                "status": status,
                "equipment_consistent": not device_holdings,
                "access_consistent": not access_holdings,
                "all_resources_consistent": not holdings,
                "all_consistent": all_consistent,
                "conclusion": conclusion,
                "residual_holdings": holdings,
                "residual_trace": residual_trace,
                "expected_reverse_order": expected_reverse,
                "actual_compensation_order": actual_steps,
                "reverse_order_valid": reverse_order_valid,
                "idempotency_keys_unique": unique_actions,
                "compensation_skips": transaction.get("compensation_skips", []),
                "latest_checkpoint_id": transaction.get("latest_checkpoint_id"),
            }
        )

    ledger_errors = []
    for resource in run.get("current_resource_occupancy", []):
        holders_total = sum(int(value) for value in resource.get("holders", {}).values())
        if holders_total != int(resource.get("quantity", 0)):
            ledger_errors.append(
                {
                    "resource_key": resource.get("resource_key"),
                    "quantity": resource.get("quantity"),
                    "holders_total": holders_total,
                }
            )
    compensated_set = set(compensated_ids)
    for resource in run.get("current_resource_occupancy", []):
        for holder in resource.get("holders", {}):
            if holder in compensated_set:
                ledger_errors.append(
                    {
                        "resource_key": resource.get("resource_key"),
                        "holder": holder,
                        "reason": "COMPENSATED_TRANSACTION_STILL_HOLDS_RESOURCE",
                    }
                )
    compensated_reports = [item for item in reports if item["status"] == "COMPENSATED"]
    return {
        "compensated_transactions": compensated_ids,
        "needs_review_transactions": review_ids,
        "transaction_reports": reports,
        "inconsistent_items": inconsistent,
        "needs_review_items": [
            item for item in attention_items if item.get("reason") == "NO_TRUSTED_EXIT_RECORD"
        ],
        "attention_items": attention_items,
        "global_ledger_errors": ledger_errors,
        "all_compensated_consistent": all(
            item["all_consistent"] for item in compensated_reports
        ),
        "passed": not inconsistent and not ledger_errors,
    }


def compare_resume(
    run: dict[str, Any],
    resumed: dict[str, Any],
    pre_resume_state: dict[str, Any],
) -> dict[str, Any]:
    run_map = _tx_map(run)
    resumed_map = _tx_map(resumed)
    pre_transactions = pre_resume_state.get("transactions", {})
    per_transaction = []
    mismatches = []
    prevented_duplicates = []
    for transaction_id in sorted(run_map):
        expected = run_map[transaction_id]
        actual = resumed_map.get(transaction_id)
        pre = pre_transactions.get(transaction_id, {})
        if actual is None:
            mismatches.append(
                {"transaction_id": transaction_id, "reason": "MISSING_AFTER_RESUME"}
            )
            continue
        state_match = _state_signature(expected) == _state_signature(actual)
        if not state_match:
            mismatches.append(
                {
                    "transaction_id": transaction_id,
                    "reason": "STATE_MISMATCH",
                    "uninterrupted": _state_signature(expected),
                    "resumed": _state_signature(actual),
                }
            )
        skip_keys = [
            item.get("idempotency_key")
            for item in actual.get("compensation_skips", [])
        ]
        if skip_keys:
            prevented_duplicates.append(
                {"transaction_id": transaction_id, "skipped_keys": skip_keys}
            )
        per_transaction.append(
            {
                "transaction_id": transaction_id,
                "pre_resume_status": pre.get("status"),
                "post_resume_status": actual.get("status"),
                "uninterrupted_status": expected.get("status"),
                "state_match": state_match,
                "prevented_duplicate_actions": skip_keys,
            }
        )
    ledger_keys = [
        item.get("idempotency_key") for item in resumed.get("compensation_ledger", [])
    ]
    return {
        "all_transactions_match_uninterrupted": not mismatches,
        "mismatches": mismatches,
        "per_transaction": per_transaction,
        "prevented_duplicate_actions": prevented_duplicates,
        "compensation_ledger_keys_unique": len(ledger_keys) == len(set(ledger_keys)),
        "resumed_transactions": resumed.get("recovery", {}).get(
            "resumed_transactions", []
        ),
        "version_changes": resumed.get("recovery", {}).get("version_changes", []),
        "forced_reconstructions": resumed.get("recovery", {}).get(
            "forced_reconstructions", []
        ),
        "passed": not mismatches and len(ledger_keys) == len(set(ledger_keys)),
    }


def build_verification(
    run: dict[str, Any],
    baseline: dict[str, Any],
    reference: dict[str, Any],
    resumed: dict[str, Any],
    pre_resume_state: dict[str, Any],
    checkpoints: Iterable[dict[str, Any]],
    validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    baseline_check = compare_with_baseline(run, baseline)
    reference_check = compare_with_reference(run, reference)
    consistency = consistency_audit(run, checkpoints)
    resume_check = compare_resume(run, resumed, pre_resume_state)
    checks = {
        "workflow_validation": bool(validation.get("passed")) if validation else True,
        "event_duplicates_and_order_rejected": len(run.get("event_rejections", []))
        >= 3,
        "baseline_match": baseline_check["passed"],
        "idempotent_reference_match": reference_check["passed"],
        "compensated_consistency": consistency["all_compensated_consistent"],
        "forced_termination_marked_for_review": bool(
            consistency["needs_review_transactions"]
        )
        and all(
            item["conclusion"] == "NEEDS_REVIEW"
            for item in consistency["transaction_reports"]
            if item["status"] == "NEEDS_REVIEW"
        ),
        "resume_matches_uninterrupted": resume_check["passed"],
        "incremental_edits_kept_outside_unchanged": all(
            item.get("outside_interval_unchanged", False)
            for item in run.get("edits", [])
        )
        and bool(run.get("edits")),
    }
    return {
        "schema_version": 1,
        "verdict": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "terminal_counts": run.get("terminal_counts"),
        "aggregations": run.get("aggregations"),
        "baseline_comparison": baseline_check,
        "reference_comparison": reference_check,
        "consistency_audit": consistency,
        "resume_comparison": resume_check,
        "edits": run.get("edits", []),
        "event_rejections": run.get("event_rejections", []),
        "validation": validation or {},
    }


def _md_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return lines


def _fmt_holdings(holdings: dict[str, Any]) -> str:
    if not holdings:
        return "无"
    return ", ".join(f"{key}={value}" for key, value in sorted(holdings.items()))


def render_markdown(
    run: dict[str, Any],
    verification: dict[str, Any],
    baseline: dict[str, Any],
    reference: dict[str, Any],
) -> str:
    counts = run.get("terminal_counts", {})
    checks = verification.get("checks", {})
    lines: list[str] = []
    lines.append("# 校园实验台长事务协调内核验收报告")
    lines.append("")
    lines.append(
        f"**总体结论：{verification['verdict']}**  "
        f"工作流版本 `v{run.get('workflow_version')}`，"
        f"事务数 `{len(run.get('transactions', []))}`。"
    )
    lines.append("")
    lines.append("## 核心结果")
    lines.append("")
    lines.extend(
        _md_table(
            ["结果", "数量"],
            [
                ["成功 SUCCEEDED", counts.get("SUCCEEDED", 0)],
                ["已补偿 COMPENSATED", counts.get("COMPENSATED", 0)],
                ["待核对 NEEDS_REVIEW", counts.get("NEEDS_REVIEW", 0)],
                ["运行中 RUNNING/COMPENSATING", counts.get("RUNNING", 0) + counts.get("COMPENSATING", 0)],
                [
                    "悬挂（含待核对）",
                    run.get("aggregations", {})
                    .get("overall", {})
                    .get("hanging", 0),
                ],
            ],
        )
    )
    lines.append("")
    lines.extend(
        _md_table(
            ["核对项", "结果"],
            [[name, "PASS" if value else "FAIL"] for name, value in checks.items()],
        )
    )
    lines.append("")

    lines.append("## 逐事务步骤序列")
    lines.append("")
    rows = []
    for transaction in run.get("transactions", []):
        sequence = " → ".join(
            f"{step['step_id']}:{step['status']}"
            for step in transaction.get("step_sequence", [])
        )
        compensation = " → ".join(_action_names(transaction)) or "无"
        rows.append(
            [
                transaction["transaction_id"],
                transaction["status"],
                sequence,
                compensation,
                _fmt_holdings(transaction.get("resource_holdings", {})),
            ]
        )
    lines.extend(
        _md_table(["事务", "终态", "步骤状态序列", "补偿顺序", "保留资源"], rows)
    )
    lines.append("")

    lines.append("## 资源占用终态")
    lines.append("")
    if run.get("current_resource_occupancy"):
        rows = [
            [
                item["resource_type"],
                item["resource_id"],
                item["quantity"],
                ", ".join(
                    f"{holder}={quantity}"
                    for holder, quantity in item.get("holders", {}).items()
                ),
            ]
            for item in run["current_resource_occupancy"]
        ]
        lines.extend(_md_table(["类型", "资源", "占用", "持有事务"], rows))
    else:
        lines.append("无资源占用。")
    lines.append("")

    lines.append("## 逆序补偿与前后对比")
    lines.append("")
    rows = []
    for entry in run.get("compensation_ledger", []):
        before = _type_totals(entry.get("device_access_before", []))
        after = _type_totals(entry.get("device_access_after", []))
        rows.append(
            [
                entry["transaction_id"],
                entry["step_id"],
                entry["action_name"],
                entry["checkpoint_id"],
                f"DEVICE {before['DEVICE']} / DOOR {before['DOOR']}",
                f"DEVICE {after['DEVICE']} / DOOR {after['DOOR']}",
                entry["status"],
            ]
        )
    if rows:
        lines.extend(
            _md_table(
                [
                    "事务",
                    "回退步骤",
                    "补偿动作",
                    "检查点",
                    "回退前设备/门禁",
                    "回退后设备/门禁",
                    "账目",
                ],
                rows,
            )
        )
    else:
        lines.append("没有已执行的补偿动作。")
    lines.append("")

    lines.append("## 编辑后的增量续算")
    lines.append("")
    if run.get("edits"):
        for edit in run["edits"]:
            affected_ids = ", ".join(
                item["transaction_id"] for item in edit["affected_transactions"]
            ) or "无"
            lines.append(
                f"- `{edit['edit_id']}` {edit['op']}：版本 `v{edit['version_from']}` → "
                f"`v{edit['version_to']}`，步骤区间 `{edit['affected_step_range']}`，"
                f"受影响事务：{affected_ids}；区间外保持不变="
                f"`{edit['outside_interval_unchanged']}`。"
            )
    else:
        lines.append("无编辑操作。")
    lines.append("")

    lines.append("## 检查点中断续算")
    lines.append("")
    resume = verification["resume_comparison"]
    lines.append(
        f"- 与未中断执行逐事务一致：`{resume['all_transactions_match_uninterrupted']}`"
    )
    lines.append(
        f"- 补偿账目幂等键唯一：`{resume['compensation_ledger_keys_unique']}`"
    )
    for item in resume.get("prevented_duplicate_actions", []):
        lines.append(
            f"- `{item['transaction_id']}` 重启后跳过已补偿动作："
            f"{', '.join(item['skipped_keys'])}"
        )
    for item in resume.get("resumed_transactions", []):
        lines.append(
            f"- `{item['transaction_id']}` 从 `{item.get('resume_position_id')}` "
            f"继续补偿，已有补偿步骤："
            f"{', '.join(item.get('already_compensated_steps', [])) or '无'}。"
        )
    for item in resume.get("version_changes", []):
        lines.append(
            f"- `{item['transaction_id']}` 的最近检查点版本为 "
            f"`v{item['latest_checkpoint_version']}`，当前流程为 "
            f"`v{item['current_workflow_version']}`；按位点标识识别为版本变化，"
            "保留其区间外终态而不重启事务。"
        )
    for item in resume.get("forced_reconstructions", []):
        lines.append(
            f"- `{item['transaction_id']}` 无退出记录，仅依据检查点与补偿账目重建；"
            f"重建资源为 "
            f"{_fmt_holdings(item.get('checkpoint_derived_holdings', {}))}，"
            f"状态是否需要修正=`{item.get('rebuilt')}`，仍保持 `NEEDS_REVIEW`。"
        )
    lines.append("")

    lines.append("## 补偿后一致性")
    lines.append("")
    rows = []
    for item in verification["consistency_audit"]["transaction_reports"]:
        rows.append(
            [
                item["transaction_id"],
                item["status"],
                "是" if item["equipment_consistent"] else "否",
                "是" if item["access_consistent"] else "否",
                "是"
                if item["all_consistent"]
                else ("待核对" if item["all_consistent"] is None else "否"),
                item["conclusion"],
            ]
        )
    lines.extend(
        _md_table(
            ["事务", "终态", "设备一致", "门禁一致", "全部资源一致", "结论"], rows
        )
    )
    residual = verification["consistency_audit"]["attention_items"]
    if residual:
        lines.append("")
        lines.append("待核对/不一致明细：")
        for item in residual:
            lines.append(
                f"- `{item['transaction_id']}`："
                f"设备 {_fmt_holdings(item.get('device_holdings', {}))}；"
                f"门禁 {_fmt_holdings(item.get('access_holdings', {}))}；"
                f"追溯 {json.dumps(item.get('residual_trace', []), ensure_ascii=False)}"
            )
    lines.append("")

    lines.append("## 按院系与资源类型汇总")
    lines.append("")
    rows = []
    for item in run.get("aggregations", {}).get("by_department_resource_type", []):
        rows.append(
            [
                item["department"],
                item["resource_type"],
                item["total"],
                item["succeeded"],
                item["compensated"],
                item["hanging"],
                item["success_rate"],
                item["compensation_rate"],
            ]
        )
    lines.extend(
        _md_table(
            [
                "院系",
                "资源类型",
                "总数",
                "成功",
                "已补偿",
                "悬挂",
                "成功率",
                "补偿率",
            ],
            rows,
        )
    )
    lines.append("")

    lines.append("## 基准与参考核对")
    lines.append("")
    baseline_check = verification["baseline_comparison"]
    reference_check = verification["reference_comparison"]
    lines.extend(
        _md_table(
            ["核对", "结果", "说明"],
            [
                [
                    "全量顺序执行基准",
                    "PASS" if baseline_check["passed"] else "FAIL",
                    f"成功事务资源终态一致={baseline_check['success_resources_match']}，"
                    f"全局占用一致={baseline_check['global_occupancy_match']}，"
                    f"状态一致={baseline_check['status_match']}",
                ],
                [
                    "独立幂等补偿参考",
                    "PASS" if reference_check["passed"] else "FAIL",
                    f"核对事务数={reference_check['checked_transaction_count']}，"
                    f"账目键唯一={reference_check['ledger_idempotency_keys_unique']}",
                ],
            ],
        )
    )
    lines.append("")

    lines.append("## 事件位次裁决")
    lines.append("")
    if run.get("event_rejections"):
        rows = [
            [
                item["event_id"],
                item["transaction_id"],
                item.get("position"),
                item["code"],
                item.get("decision"),
            ]
            for item in run["event_rejections"]
        ]
        lines.extend(_md_table(["事件", "事务", "位次", "错误码", "裁决"], rows))
    else:
        lines.append("没有拒绝事件。")
    lines.append("")

    validation = verification.get("validation", {})
    if validation:
        lines.append("## 流程装载校验")
        lines.append("")
        valid = validation.get("valid", {})
        lines.append(
            f"- 正式流程：`{valid.get('workflow_id')}` 装载成功，"
            f"归一化步骤数 `{len(valid.get('steps', []))}`。"
        )
        for item in validation.get("invalid", []):
            codes = ", ".join(issue["code"] for issue in item.get("errors", []))
            lines.append(f"- `{item['path']}` 被拒绝，错误码：`{codes}`。")
        lines.append("")

    lines.append("## 复现入口")
    lines.append("")
    lines.append("- 一键验收：`python3 -m lab_saga demo`")
    lines.append("- 单元测试：`python3 -m unittest discover -s tests -v`")
    lines.append("- 存储目录：`var/main`（正常）、`var/crash`（中断续算）")
    lines.append("- 本报告：`artifacts/verification_report.md`")
    lines.append("")
    return "\n".join(lines)


def write_verification_bundle(
    json_path: str | Path,
    markdown_path: str | Path,
    run: dict[str, Any],
    verification: dict[str, Any],
    baseline: dict[str, Any],
    reference: dict[str, Any],
) -> None:
    write_json(json_path, verification)
    markdown = render_markdown(run, verification, baseline, reference)
    Path(markdown_path).parent.mkdir(parents=True, exist_ok=True)
    Path(markdown_path).write_text(markdown + "\n", encoding="utf-8")
