"""Human-readable Markdown report rendering for kernel runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .canonical import write_json


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = []
        for cell in row:
            text = "" if cell is None else str(cell)
            text = text.replace("|", "\\|").replace("\n", " ")
            if len(text) > 120:
                text = text[:117] + "..."
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _row_brief(row: dict[str, Any], columns: list[str]) -> str:
    return ", ".join(f"{col}={row.get(col)}" for col in columns if col in row)


def build_markdown(
    record: dict[str, Any],
    verification: dict[str, Any] | None = None,
    determinism: dict[str, Any] | None = None,
) -> str:
    out: list[str] = []
    outcome = record["outcome"] or {}
    out.append(f"# 闸口放行裁决内核运行报告 — {record.get('case_id')}")
    out.append("")
    out.append(f"- 事务号：`{record.get('transaction_id')}`")
    out.append(f"- 脚本：`{record.get('script_id')}`（{record['savepoint_plan']['total_statements']} 条语句）")
    decision = outcome.get("decision", "—")
    badge = "✅ COMMIT（继续并提交）" if decision == "COMMIT" else "⛔ ROLLBACK_ALL（整体回滚）"
    out.append(f"- **最终裁决：{badge}**")
    out.append(f"- 裁决依据码：`{outcome.get('reason_code')}` / 业务码 `{outcome.get('business_code')}`")
    if outcome.get("conclusion"):
        out.append(f"- 结论：{outcome['conclusion']}")
    out.append(f"- 结果指纹：`{record.get('fingerprint', '')[:24]}`")
    out.append("")

    # ---- Savepoint stack -------------------------------------------------
    plan = record["savepoint_plan"]
    out.append("## 1. 保存点栈结构")
    out.append("")
    out.append(_md_table(
        ["实例", "保存点", "类型", "所属班组", "父保存点", "语句区间(偏移)", "状态"],
        [[
            sp["instance"], f"`{sp['name']}`", sp["kind"], sp.get("team") or "—",
            sp.get("parent") or "（根）",
            f"[{sp['interval']['from_offset']}, {sp['interval']['to_offset']}]",
            sp["status"],
        ] for sp in plan["savepoints"]],
    ))
    out.append("")
    out.append("嵌套树：")
    for node in plan["tree"]:
        out.append(_tree_lines(node, depth=0))
    out.append("")
    if plan.get("failure_annotations"):
        out.append("失败注入标注点：")
        out.append(_md_table(
            ["偏移", "步骤", "标注", "所在栈顶"],
            [[a["offset"], a["step_id"], f"`{a['marker']}`",
              a["ownership"].get("top_after") or "—"] for a in plan["failure_annotations"]],
        ))
        out.append("")

    # ---- Execution trace -------------------------------------------------
    out.append("## 2. 执行轨迹（语句级）")
    out.append("")
    out.append(_md_table(
        ["偏移", "步骤", "操作", "状态", "执行时保存点", "恢复到"],
        [[
            entry.get("offset"), entry.get("step_id"), entry.get("op"),
            entry.get("status"), entry.get("source_savepoint") or "—",
            entry.get("recovered_to") or "—",
        ] for entry in record["execution_trace"]["step_log"]],
    ))
    out.append("")

    # ---- Failures --------------------------------------------------------
    if record.get("failures"):
        out.append("## 3. 失败注入记录")
        out.append("")
        for failure in record["failures"]:
            out.append(f"- **{failure['failure_id']}** @ 偏移 {failure['offset']}（`{failure['step_id']}`）"
                       f"，业务码 `{failure['error_code']}`，目标保存点 `{failure.get('target_savepoint')}`")
            out.append(f"  - 原因：{failure.get('message')}")
            out.append(f"  - 回滚前栈：{' > '.join(failure.get('stack_before', [])) or '（空）'}")
        out.append("")

    # ---- Rollbacks -------------------------------------------------------
    out.append("## 4. 保存点回滚与行版本撤销")
    out.append("")
    for rb in record.get("rollbacks", []):
        out.append(f"### 回滚 #{rb['rollback_seq']} → `{rb['target_savepoint']}`"
                   f"（班组 {rb.get('target_team') or '—'}，目标偏移 {rb['target_offset']}，"
                   f"失败偏移 {rb['requested_at_offset']}）")
        out.append("")
        scope = rb["scope"]
        out.append(f"- 本次撤销语句偏移：{scope['statement_offsets']}")
        if scope.get("already_undone_offsets"):
            out.append(f"- 已被前序回滚处理、本次不再撤销的偏移：{scope['already_undone_offsets']}")
        out.append(f"- 回滚后栈：{' > '.join(rb['stack_after'])}")
        out.append("")
        rows = []
        for item in rb["undo"]["reversed_statements"]:
            transition = ""
            if item["action"] == "RESTORE_BEFORE_IMAGE":
                transition = f"v{item.get('version_from')}→v{item.get('version_to')}，"
                transition += f"sp {item.get('last_sp_from')}→{item.get('last_sp_to')}"
            rows.append([
                item["offset"], item["step_id"], item["op"], item["action"],
                f"{item['table']}({','.join(map(str, item['pk_values']))})",
                transition or "删除新插入行",
                "是" if item.get("double_modified") else "",
            ])
        out.append(_md_table(
            ["偏移", "步骤", "类型", "逆序动作", "行", "版本/保存点回退", "二次修改"],
            rows,
        ))
        out.append("")
        for chain in rb["undo"].get("double_modified_rows", []):
            out.append(f"- 二次修改行 `{chain['table']}({chain['pk_key']})` 版本链（执行顺序）：")
            for hop in chain["mutation_chain_in_execution_order"]:
                out.append(f"  - 偏移 {hop['offset']} `{hop['step_id']}`："
                           f"v{hop['version_before']}→v{hop['version_after']}（last_sp={hop['last_sp_after']}）")
            out.append(f"  - 回滚结果：{chain['rollback_effect']}")
        checks = rb["undo"]["baseline_checks"]
        out.append(f"- 保存点初始镜像核对：{sum(1 for c in checks if c['match'])}/{len(checks)} 行一致"
                   f"（`baseline_restore_ok={rb['undo']['baseline_restore_ok']}`）")
        out.append("")

    # ---- Locks -----------------------------------------------------------
    out.append("## 5. 闸口资源锁释放与保留清单")
    out.append("")
    for rb in record.get("rollbacks", []):
        out.append(f"### 回滚 #{rb['rollback_seq']} → `{rb['target_savepoint']}`")
        out.append("")
        released = rb["locks"]["released"]
        out.append("**释放清单（仅目标保存点及其后代）**")
        out.append("")
        if released:
            out.append(_md_table(
                ["锁标识", "资源键", "模式", "持有保存点", "所属班组", "加锁偏移"],
                [[l["lock_id"], f"`{l['resource_key']}`", l["mode"], f"`{l['owner_savepoint']}`",
                  l.get("owner_team") or "—", l["acquired_offset"]] for l in released],
            ))
        else:
            out.append("（无）")
        out.append("")
        retained = rb["locks"]["retained"]
        out.append("**保留清单（祖先/外层与其他班组）**")
        out.append("")
        if retained:
            out.append(_md_table(
                ["锁标识", "资源键", "模式", "持有保存点", "所属班组", "加锁偏移"],
                [[l["lock_id"], f"`{l['resource_key']}`", l["mode"], f"`{l['owner_savepoint']}`",
                  l.get("owner_team") or "—", l["acquired_offset"]] for l in retained],
            ))
        else:
            out.append("（无）")
        out.append("")
        granted = rb["locks"].get("queue_granted", [])
        if granted:
            out.append("回滚释放后排队请求获准：" +
                       ", ".join(f"{g.get('request_id')}({g.get('session')} on `{g.get('resource_key')}`)"
                                 for g in granted))
            out.append("")
        waiting = rb["locks"].get("still_waiting", [])
        if waiting:
            out.append("仍在排队的外部请求：" +
                       ", ".join(f"{w.get('request_id')}({w.get('session')} `{w.get('resource_key')}`)"
                                 for w in waiting))
            out.append("")

    out.append("**全部锁的最终处置**")
    out.append("")
    out.append(_md_table(
        ["锁标识", "资源键", "模式", "持有保存点", "处置"],
        [[l["lock_id"], f"`{l['resource_key']}`", l["mode"], f"`{l['owner_savepoint']}`", l["disposition"]]
         for l in record["locks"]["our_locks"]],
    ))
    out.append("")

    # ---- Views -----------------------------------------------------------
    out.append("## 6. 会话可见视图差集（闸口 / 堆场 / 拖车）")
    out.append("")
    for diff_entry in record.get("session_views", {}).get("rollback_diffs", []):
        out.append(f"### 回滚 #{diff_entry['rollback_seq']} → `{diff_entry['target_savepoint']}`"
                   f"（聚焦班组 {diff_entry.get('target_team') or '—'}）")
        out.append("")
        for view_name, payload in diff_entry["diff"]["views"].items():
            out.append(f"**{payload['title']}（{view_name}）**："
                       f"回滚前 {payload['before_count']} 行 → 回滚后 {payload['after_count']} 行；"
                       f"消失 {payload['counts']['disappeared']}，恢复旧值 {payload['counts']['restored']}，"
                       f"不变 {payload['counts']['unchanged']}")
            if payload["disappeared"]:
                ids = [row.get("appointment_id") for row in payload["disappeared"]]
                out.append(f"- 因撤销而消失：{', '.join(str(i) for i in ids)}")
            for item in payload["restored"]:
                changed = "; ".join(
                    f"{col}: {chg['before']!r}→{chg['after']!r}"
                    for col, chg in item["changed_fields"].items()
                )
                out.append(f"- 因还原恢复旧值：`{item['appointment_id']}`（v{item['version_before']}→v{item['version_after']}，"
                           f"last_sp {item['last_sp_before']}→{item['last_sp_after']}）字段：{changed}")
            focus = payload.get("team_focus")
            if focus and focus.get("before_rows") is not None:
                out.append(f"- 聚焦班组 `{focus['team_id']}` 回滚后可见行："
                           f"{[r.get('appointment_id') for r in focus['after_rows']]}")
            out.append("")

    # ---- Adjudication ----------------------------------------------------
    out.append("## 7. 最终裁决与决定性依据")
    out.append("")
    for verdict in record.get("adjudications", []):
        out.append(f"- 回滚 #{verdict['rollback_seq']} 后裁决：**{verdict['decision']}**"
                   f"（`{verdict['reason_code']}`）— {verdict.get('conclusion', '')}")
        for evidence in verdict.get("evidence", []):
            check = evidence.get("check")
            passed = evidence.get("passed")
            mark = "✅" if passed is True else ("❌" if passed is False else "•")
            detail = ""
            if check == "lock_conflict_free":
                unresolved = evidence.get("unresolved_requests", [])
                if unresolved:
                    pairs = []
                    for req in unresolved:
                        for conflict in req.get("conflicts", []):
                            pairs.append(
                                f"{req['session']} {req['requested_mode']} `{req['resource_key']}` "
                                f"vs 持有锁 {conflict.get('lock_id')}({conflict.get('held_mode')},"
                                f"owner={conflict.get('owner_savepoint')})"
                            )
                    detail = "；冲突：" + "；".join(pairs)
                else:
                    detail = f"；当前持有锁 {evidence.get('held_lock_ids')}"
            elif check == "remaining_statement_interval":
                detail = f"；未执行区间 {evidence.get('pending_interval')}，活动区间 {evidence.get('active_ranges_after_rollback')}"
            elif check == "savepoint_baseline_restore":
                detail = f"；核对 {evidence.get('checked_rows')} 行"
            elif check == "outer_savepoint_active":
                detail = f"；外层保存点 {evidence.get('outer_savepoints')}"
            out.append(f"  - {mark} {check}{detail}")
    if outcome.get("decision") == "ROLLBACK_ALL" and outcome.get("evidence"):
        out.append("")
        out.append("整体回滚的决定性证据：")
        for evidence in outcome["evidence"]:
            out.append(f"- {evidence.get('check')}: passed={evidence.get('passed')}")
            if evidence.get("unresolved_requests"):
                out.append("```json")
                out.append(json_dumps(evidence["unresolved_requests"]))
                out.append("```")
    out.append("")

    # ---- Drift -----------------------------------------------------------
    if record.get("script_drift"):
        drift = record["script_drift"]
        out.append("## 8. 脚本归属漂移标记")
        out.append("")
        out.append(f"基准脚本 `{drift.get('base_script_id')}` vs 修改脚本 `{drift.get('modified_script_id')}`，"
                   f"变更步骤 {drift.get('changed_step_count')} 个，受影响区间 {len(drift.get('affected_intervals', []))} 个。")
        out.append("")
        out.append(_md_table(
            ["标记", "基准区间", "修改后区间", "受影响步骤", "变化摘要"],
            [[m["marker_id"], f"[{m['base_interval']['from_offset']},{m['base_interval']['to_offset']}]",
              f"[{m['modified_interval']['from_offset']},{m['modified_interval']['to_offset']}]",
              ", ".join(m["step_ids"]), _compact_summary(m["summary"])]
             for m in drift.get("trace_markers", [])],
        ))
        out.append("")

    # ---- Verification ----------------------------------------------------
    out.append("## 9. 重复运行一致性与独立参考核对")
    out.append("")
    if determinism:
        out.append(f"- 两次重复运行指纹一致：**{'是' if determinism.get('identical') else '否'}**")
        for run in determinism.get("runs", []):
            out.append(f"  - {run['run_id']}: `{run['fingerprint'][:24]}` outcome={run['outcome']}/{run['outcome_reason']}")
    if verification:
        out.append(f"- 独立参考执行核对：**{verification.get('status')}**"
                   f"（{verification.get('passed')}/{verification.get('check_count')} 项通过）")
        failed = [c for c in verification.get("checks", []) if c["status"] != "PASS"]
        for check in verification.get("checks", []):
            mark = "✅" if check["status"] == "PASS" else "❌"
            out.append(f"  - {mark} {check['name']}")
        if failed:
            out.append("")
            out.append("失败项详情见 `verification.json`。")
    out.append("")
    return "\n".join(out)


def _tree_lines(node: dict[str, Any], depth: int) -> str:
    prefix = "  " * depth + ("- " if depth else "")
    team = f" [{node.get('team')}]" if node.get("team") else ""
    line = f"{prefix}`{node['name']}` ({node['kind']}{team}) 区间[{node['interval']['from_offset']},{node['interval']['to_offset']}]"
    children = [_tree_lines(child, depth + 1) for child in node.get("child_savepoints", [])]
    return "\n".join([line, *children])


def _compact_summary(summary: dict[str, Any]) -> str:
    parts = []
    for field, values in summary.items():
        parts.append(f"{field}: {'; '.join(values)[:160]}")
    return " | ".join(parts)[:300]


def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def write_output_bundle(
    outdir: Path,
    record: dict[str, Any],
    verification: dict[str, Any] | None = None,
    determinism: dict[str, Any] | None = None,
) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    write_json(outdir / "run_record.json", record)
    write_json(outdir / "savepoint_stack.json", record["savepoint_plan"])
    write_json(outdir / "execution_trace.json", record["execution_trace"])
    write_json(outdir / "session_views.json", record["session_views"])
    write_json(outdir / "lock_ledger.json", record["locks"])
    write_json(outdir / "row_versions.json", record["row_versions"])
    write_json(outdir / "adjudication.json", {
        "outcome": record["outcome"],
        "adjudications": record["adjudications"],
    })
    if record.get("script_drift"):
        write_json(outdir / "script_drift.json", record["script_drift"])
    markdown = build_markdown(record, verification=verification, determinism=determinism)
    (outdir / "run_report.md").write_text(markdown, encoding="utf-8")
