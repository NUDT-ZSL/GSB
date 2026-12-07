from __future__ import annotations

from typing import Any

from .constants import ISOLATION_LABELS


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = [str(cell).replace("\n", " ").replace("|", "\\|") if cell is not None else "" for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def render_console_summary(result: dict[str, Any], roundtrip: dict[str, Any] | None = None) -> str:
    meta = result["meta"]
    inv = result["duplicate_investigation"]
    lock = result["lock_graph"]
    checks = result["acceptance_checks"]
    passed = sum(check["passed"] for check in checks)
    lines = [
        "样本交接诊断内核运行完成",
        f"  run_id: {meta['run_id']}",
        f"  seed/batch: {meta['seed']} / {meta['batch_id']}",
        f"  逻辑终点: seq={meta['analysis_seq']}（非挂钟时间）",
        f"  事务/读请求/事件: {meta['transaction_count']}/{meta['read_request_count']}/{meta['event_count']}",
        f"  验收检查: {passed}/{len(checks)} 通过",
    ]
    if inv.get("available"):
        lines.append(
            f"  两次汇总差异: {inv['before_value']} -> {inv['after_value']}，"
            f"首差异 {inv['first_diff_barcode']} @位置 {inv['first_diff_position']}，"
            f"快照 SV{inv['before_snapshot_version']} -> SV{inv['after_snapshot_version']}"
        )
    lines.append(
        f"  锁图: 边 {lock['edge_count']}，环 {lock['cycle_count']}，链 {lock['chain_count']}，裁决 {lock['decision_count']}"
    )
    for cycle in lock["cycles"]:
        lines.append(f"    环 {cycle['cycle_id']}: {' -> '.join(cycle['path'])}；受害者 {cycle.get('victim_txn_id')}")
    for decision in lock["decisions"]:
        lines.append(f"    裁决 {decision['txn_id']}: {decision['action_label']}（{decision['action']}）")
    if roundtrip is not None:
        lines.append(
            f"  SQLite 回读校验: {'OK' if roundtrip['ok'] else 'FAIL'} "
            f"（裁决 {roundtrip['decision_count']} 项，明细 {roundtrip['visibility_detail_count']} 行）"
        )
    return "\n".join(lines)


def render_markdown_report(result: dict[str, Any]) -> str:
    meta = result["meta"]
    inv = result["duplicate_investigation"]
    lock = result["lock_graph"]
    lines: list[str] = []
    lines.extend([
        "# 样本交接事务流诊断报告",
        "",
        f"- Run ID：`{meta['run_id']}`",
        f"- 固定种子：`{meta['seed']}`；批次：`{meta['batch_id']}`",
        f"- 逻辑时钟：`{meta['clock_kind']}`；逻辑终点：`{meta['analysis_seq']}`",
        f"- 场景指纹：`{meta['scenario_fingerprint']}`",
        f"- 验收检查：{sum(item['passed'] for item in result['acceptance_checks'])}/{len(result['acceptance_checks'])} 通过",
        "",
        "## 1. 两次汇总差异定位",
        "",
    ])
    if inv.get("available"):
        lines.extend([
            f"- 指标：`{inv['metric']}`",
            f"- {inv['before_request_id']}：SV{inv['before_snapshot_version']}（逻辑时刻 {inv['before_snapshot_seq']}），汇总值 **{inv['before_value']}**",
            f"- {inv['after_request_id']}：SV{inv['after_snapshot_version']}（逻辑时刻 {inv['after_snapshot_seq']}），汇总值 **{inv['after_value']}**",
            f"- 数值差异：**{inv['numeric_difference']}**；首个差异位置：**{inv['first_diff_position']}**；首差异条码：**`{inv['first_diff_barcode']}`**",
            f"- 结论：{inv['conclusion']}",
            "",
            _table(
                ["位置", "条码", "字段", "前状态", "后状态", "责任事务/提交序"],
                [
                    [
                        change["position"], change["barcode"], ",".join(change["changed_fields"]),
                        change["before_handover_status"], change["after_handover_status"],
                        "; ".join(
                            f"{item['txn_id']}@{item['commit_order']}拍(commit seq {item['commit_seq']})"
                            for item in change["responsible_versions"]
                        ) or "—",
                    ]
                    for change in inv["changes"]
                ],
            ),
        ])

    lines.extend(["", "## 2. 事务时间线与快照版本对照", ""])
    lines.append(_table(
        ["事务", "开始序", "开始时刻", "开始快照", "隔离", "优先级", "结果", "提交序", "提交时刻", "提交快照", "回滚时刻"],
        [
            [
                txn["txn_id"], txn["begin_rank"], txn["begin_seq"], f"SV{txn['begin_snapshot_version']}",
                ISOLATION_LABELS.get(txn["isolation"], txn["isolation"]), txn["priority"],
                {"committed": "已提交", "rolled_back": "已回滚", "open": "未结束"}.get(txn["outcome"], txn["outcome"]),
                txn["commit_order"] or "—", txn["commit_seq"] or "—",
                f"SV{txn['commit_snapshot_version']}" if txn["commit_snapshot_version"] is not None else "—",
                txn["rollback_seq"] or "—",
            ]
            for txn in result["transaction_snapshot_table"]
        ],
    ))

    lines.extend(["", "### 逻辑事件时间线", ""])
    lines.append(_table(
        ["逻辑时刻", "事件", "参与者", "条码", "快照", "标识"],
        [
            [event["logical_seq"], event["event_label"], event["actor"], event.get("barcode") or "—",
             f"SV{event['snapshot_version']}" if event.get("snapshot_version") is not None else "—",
             event.get("detail") or "—"]
            for event in result["timeline"]["events"]
        ],
    ))

    lines.extend(["", "## 3. 读请求快照可见性", ""])
    for read in result["read_results"]:
        summary = read["summary"]
        lines.extend([
            f"### {read['request_id']}",
            "",
            f"- 时刻：`seq={read['seq']}`；隔离：{read['isolation_label']}；声明快照：`SV{read['declared_snapshot_version']}`"
            f"（边界 seq={read['bound_snapshot_seq']}）；读时刻提交水位：SV{read['current_commit_watermark_at_request']}"
            f"；绑定校验：{'通过' if read['snapshot_binding_ok'] else '需关注'}",
            f"- 汇总：`{summary['metric']}={summary['summary_value']}`，可见行数 {summary['total_visible_rows']}，"
            f"状态分布 {json_dumps(summary['status_counts'])}",
            f"- 可见条码：{', '.join(read['visible_barcodes']) or '（无）'}",
            "",
            _table(
                ["条码", "候选版本/事务", "候选状态", "判定", "原因解释"],
                [
                    [
                        check["barcode"],
                        f"{check['candidate_version_id']} / {check['candidate_txn_id']}",
                        check.get("candidate_handover_status") or check["candidate_change_type"],
                        check["reason_label"],
                        check["explanation"],
                    ]
                    for check in read["row_checks"]
                ],
            ),
            "",
        ])

    lines.extend(["## 4. 行锁等待图、等待链与裁决", ""])
    lines.append(
        f"诊断逻辑终点 `seq={lock['analysis_seq']}`；超时阈值 `{lock['wait_timeout_ticks']}` 逻辑拍；"
        f"长持锁阈值 `{lock['holder_long_hold_ticks']}` 逻辑拍。"
    )
    lines.extend(["", "### 写写冲突边", ""])
    lines.append(_table(
        ["冲突", "时刻", "等待事务", "持有者", "条码", "等待时长", "持有者持锁", "状态"],
        [
            [
                edge["conflict_id"], edge["seq"], edge["waiting_txn_id"], edge["holder_txn_id"],
                edge["barcode"], edge["wait_duration"], edge.get("holder_hold_duration"), edge["status"],
            ]
            for edge in lock["edges"]
        ],
    ))

    lines.extend(["", "### 等待环", ""])
    if lock["cycles"]:
        for cycle in lock["cycles"]:
            lines.append(f"- `{cycle['cycle_id']}`：{' → '.join(cycle['path'])}")
            lines.append(f"  - 环上条码：{', '.join(cycle['barcodes'])}")
            lines.append(f"  - 选定受害者：`{cycle.get('victim_txn_id')}`，裁决分 `{cycle.get('victim_score')}`")
    else:
        lines.append("- 未检测到等待环。")

    lines.extend(["", "### 等待链与持有者时长", ""])
    lines.append(_table(
        ["链 ID", "被阻塞事务", "等待链", "直接首个持有者", "链根持有者", "环"],
        [
            [
                chain["chain_id"], chain["blocked_txn_id"], chain["chain_text"],
                chain.get("first_holder_id") or "—", chain.get("root_holder_id") or "—",
                chain.get("cycle_id") or "—",
            ]
            for chain in lock["wait_chains"]
        ],
    ))

    lines.extend(["", "### 长持锁持有者", ""])
    lines.append(_table(
        ["事务", "条码", "获得锁时刻", "释放时刻", "持锁时长", "是否被阻塞"],
        [
            [
                holder["txn_id"], holder["barcode"], holder["acquired_seq"],
                holder["released_seq"] if holder["released_seq"] is not None else "未释放",
                holder["hold_duration"], "是" if holder["is_blocked"] else "否",
            ]
            for holder in lock["long_holders"]
        ],
    ))

    lines.extend(["", "### 裁决与依据", ""])
    for decision in lock["decisions"]:
        basis = decision["basis"]
        lines.extend([
            f"#### {decision['txn_id']} → {decision['action_label']}",
            "",
            f"- 动作代码：`{decision['action']}`",
            f"- 最大等待：{basis['max_wait_duration']} 拍；阈值：{basis['wait_timeout_ticks']} 拍；超时：{'是' if basis['timeout_exceeded'] else '否'}",
            f"- 优先级：{basis['priority']}（rank={basis['priority_rank']}）；链上最大持锁：{basis['max_chain_holder_hold_duration']} 拍",
            f"- 受影响行：{', '.join(decision['affected_barcodes']) or '—'}",
            f"- 依据：{decision['reason']}",
            "",
        ])

    lines.extend(["## 5. 提交序重放核对", ""])
    lines.append(_table(
        ["读请求", "快照", "快照重放一致", "全量基准差异数", "首个差异位置", "首个差异条码"],
        [
            [
                item["request_id"], f"SV{item['snapshot_version']}",
                "是" if item["snapshot_replay_match"] else "否",
                item["final_mismatch_count"], item["first_diff_position"] or "—",
                item["mismatches"][0]["barcode"] if item["mismatches"] else "—",
            ]
            for item in result["reconciliations"]
        ],
    ))

    lines.extend(["", "## 6. 验收检查", ""])
    lines.append(_table(
        ["检查 ID", "检查项", "结果", "明细"],
        [
            [check["id"], check["name"], "通过" if check["passed"] else "失败", check["detail"]]
            for check in result["acceptance_checks"]
        ],
    ))
    lines.append("")
    return "\n".join(lines)


def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
