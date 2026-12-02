"""把调度、归一、核对结果渲染为 Markdown / JSON / CSV 报告产物。"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from .model import logical_to_clock, write_json
from .quota import write_ledger_csv


def md_escape(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def write_text(path: pathlib.Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def clock(t: Any) -> str:
    if t is None:
        return "-"
    return f"{t}′/{logical_to_clock(int(t))}"


# ---------------------------------------------------------------------------
# 输入与归一报告
# ---------------------------------------------------------------------------

def write_generated_inputs(out_dir: pathlib.Path, raw: Any) -> pathlib.Path:
    path = out_dir / "generated_inputs.json"
    write_json(str(path), raw.to_dict() if hasattr(raw, "to_dict") else raw)
    return path


def write_normalization_report(out_dir: pathlib.Path, norm_result: Any) -> dict[str, pathlib.Path]:
    bundle = norm_result.bundle
    model_json = {
        "seed": bundle.seed,
        "meta": bundle.generator_meta,
        "unified_model": {
            "instruments": [i.to_dict() for i in bundle.instruments],
            "reservations": [r.to_dict() for r in bundle.reservations],
            "tasks": [t.to_dict() for t in bundle.tasks],
            "quota_specs": [s.to_dict() for s in bundle.quota_specs],
            "baseline_jobs": [j.to_dict() for j in bundle.baseline_jobs],
            "events": [e.to_dict() for e in bundle.events],
        },
        "field_mappings": norm_result.field_mappings,
        "capability_crosswalk": norm_result.capability_crosswalk,
        "cross_version_diffs": norm_result.diffs,
        "parse_notes": norm_result.parse_notes,
    }
    json_path = out_dir / "normalized_model.json"
    write_json(str(json_path), model_json)

    lines: list[str] = []
    lines.append("# 多版本配额声明归一与字段映射报告\n")
    lines.append(f"- 固定种子：`{bundle.seed}`")
    lines.append(f"- 仪器声明 {len(bundle.instruments)} 份；预约时段 {len(bundle.reservations)} 个；"
                 f"任务 {len(bundle.tasks)} 个；配额归一记录 {len(bundle.quota_specs)} 条；"
                 f"规范事件 {len(bundle.events)} 条")
    schema_used = sorted({s.schema_version for s in bundle.quota_specs})
    lines.append(f"- 覆盖配额 schema 版本：{', '.join(f'v{v}' for v in schema_used)}"
                 "（v1 小时/时钟遗留方言、v2 分钟/数组、v3 驼峰/统一能力标识）")
    lines.append("- 统一计量：所有配额上限归一为占用分钟 `limit_min`；逻辑时刻以 08:00 为 `t=0`。")
    lines.append("- 统一能力：原始别名经能力目录归一为 `CAP-MS/CAP-GC/CAP-NMR/CAP-SEM`。\n")

    lines.append("## 字段映射总表\n")
    lines.append("| 记录类型 | Schema | 原始路径 | 原始示例 | 统一字段 | 转换规则 | 说明 |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in norm_result.field_mappings:
        lines.append("| {record_type} | {schema_version} {schema_marker} | `{raw_path}` | "
                     "{raw_example} | `{unified_field}` | {transform} | {description} |".format(
                         **{k: md_escape(v) for k, v in row.items()}))

    lines.append("\n## 能力别名对照\n")
    lines.append("| 统一能力 | 中文名 | 原始别名 |")
    lines.append("|---|---|---|")
    for item in norm_result.capability_crosswalk:
        lines.append(f"| `{item['unified_capability']}` | {md_escape(item['name_zh'])} | "
                     f"{md_escape(', '.join(item['raw_aliases']))} |")

    lines.append("\n## 归一后的配额规格（统一模型）\n")
    lines.append("| spec_id | 预约 | 时间窗(逻辑/时钟) | 上限(分钟) | 折合小时 | 能力范围 | schema | revision | 生效时刻 |")
    lines.append("|---|---|---|---:|---:|---|---|---:|---:|")
    for spec in bundle.quota_specs:
        scope = ",".join(spec.cap_scope) if spec.cap_scope else "*全部"
        lines.append(
            f"| `{spec.spec_id}` | {spec.reservation_id} | {spec.window_start}-{spec.window_end} "
            f"({logical_to_clock(spec.window_start)}-{logical_to_clock(spec.window_end)}) | "
            f"{spec.limit_min} | {spec.limit_min / 60:.2f} | {md_escape(scope)} | "
            f"v{spec.schema_version} | r{spec.revision} | {spec.effective_time} |"
        )

    lines.append(f"\n## 跨版本差异清单（{len(norm_result.diffs)} 条字段级差异）\n")
    lines.append("每条差异定位到 `预约.窗口.字段`，并给出新旧来源的 schema 版本、revision 与原始路径。\n")
    lines.append("| diff_id | 定位 | 字段 | 类型 | 旧来源 | 旧值 | 新来源 | 新值 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for diff in norm_result.diffs:
        old_v = diff["from_version"]
        new_v = diff["to_version"]
        old_src = f"v{old_v['schema_version']} {old_v['schema_marker']} r{old_v['revision']} `{old_v['doc_id']}`"
        new_src = f"v{new_v['schema_version']} {new_v['schema_marker']} r{new_v['revision']} `{new_v['doc_id']}`"
        lines.append(
            f"| {diff['diff_id']} | `{diff['location']}` | {diff['field_label']}(`{diff['field']}`) | "
            f"{diff['change_type']} | {md_escape(old_src)} | {md_escape(old_v['normalized_value'])} | "
            f"{md_escape(new_src)} | {md_escape(new_v['normalized_value'])} |"
        )
    if norm_result.parse_notes:
        lines.append("\n## 解析备注\n")
        for note in norm_result.parse_notes:
            lines.append(f"- {md_escape(note)}")

    md_path = out_dir / "normalization_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"json": json_path, "markdown": md_path}


# ---------------------------------------------------------------------------
# 调度报告
# ---------------------------------------------------------------------------

def write_schedule_report(out_dir: pathlib.Path, result: Any, boundary: dict[str, Any]) -> dict[str, pathlib.Path]:
    trace = result.trace_view()
    trace_path = out_dir / "schedule_trace.json"
    write_json(str(trace_path), trace)

    lines: list[str] = []
    lines.append("# 逐任务调度裁决与队列位置报告\n")
    lines.append(f"- 运行标识：`{result.run_id}`；种子：`{result.seed}`；模式：`{result.mode}`")
    lines.append(f"- 逻辑检查点 {len(result.checkpoints)} 个；裁决记录 {len(result.records)} 条；"
                 f"准入 {len(result.admission_order)} 个任务")
    unadmitted = [tid for tid, f in result.task_final.items() if f["status"] not in ("completed", "running")]
    lines.append(f"- 时间线结束仍未准入：{len(unadmitted)} 个"
                 + (f"（{', '.join(unadmitted)}）" if unadmitted else "（全部任务均已准入并完成）"))

    lines.append("\n## 边界场景核对\n")
    lines.append("| 边界 | 时刻 | 观测证据 | 结论 |")
    lines.append("|---|---:|---|---|")
    for item in boundary.get("findings", []):
        lines.append(f"| {md_escape(item['name'])} | {item['time']} | {md_escape(item['evidence'])} | "
                     f"{'✅ 覆盖' if item['matched'] else '❌ 未覆盖'} |")

    lines.append("\n## 准入顺序（含目标仪器与能力校验）\n")
    lines.append("| 准入序 | 任务 | 时刻(逻辑/时钟) | 等待(分) | 仪器 | 能力 | 优先级 | 轮内名次 |")
    lines.append("|---:|---|---|---:|---|---|---|---:|")
    for item in result.admission_order:
        lines.append(
            f"| {item['admit_seq']} | `{item['task_id']}` | {clock(item['time'])} | {item['wait_min']} | "
            f"`{item['instrument_id']}` | {item['required_cap']} | L{item['priority_level']} | {item['rank_no']} |"
        )

    lines.append("\n## 逐任务裁决与等待时长\n")
    lines.append("| 任务 | 预约 | 能力 | 优先级(原始→等级) | 提交 | 准入 | 等待 | 仪器 | 结束 | 状态 | 排队轮次 |")
    lines.append("|---|---|---|---|---|---|---:|---|---|---|---:|")
    for tid in sorted(result.task_final):
        final = result.task_final[tid]
        lines.append(
            f"| `{tid}` | {final['reservation_id']} | {final['required_cap']} | "
            f"{md_escape(final['priority_raw'])}→L{final['priority_level']} | {clock(final['submit_time'])} | "
            f"{clock(final['admit_time'])} | {final['wait_min'] if final['wait_min'] is not None else '-'} | "
            f"{final['instrument_id'] or '-'} | {clock(final['end_time'])} | {final['status']} | "
            f"{final['rounds_queued']} |"
        )

    lines.append("\n## 关键检查点队列快照（存在等待任务的时刻）\n")
    lines.append("| 时刻 | 触发事件序号 | 本轮准入 | 轮后队列（位置:任务） |")
    lines.append("|---:|---|---|---|")
    for cp in result.checkpoints:
        order = result.queue_at.get(cp["time"], [])
        if not order and not cp["admitted"]:
            continue
        seq_text = ",".join(str(s) for s in cp["trigger_seqs"]) or "派生完成"
        queue_text = " ".join(f"{pos}:{tid}" for pos, tid in enumerate(order, start=1)) or "-"
        admit_text = ",".join(cp["admitted"]) or "-"
        lines.append(f"| {cp['time']} ({logical_to_clock(cp['time'])}) | {seq_text} | {admit_text} | {md_escape(queue_text)} |")

    lines.append("\n## 排队依据留痕（锚点任务全部轮次）\n")
    anchor_ids = ["T-A03", "T-B01", "T-B02", "T-G03", "T-G04", "T-G05", "T-P0",
                  "T-Q02", "T-Q03", "T-Q04"]
    for tid in anchor_ids:
        rows = result.records_for_task(tid)
        if not rows:
            continue
        lines.append(f"\n### `{tid}`")
        for rec in rows:
            pos = rec.get("queue_position")
            lines.append(
                f"- t={rec['time']}：{rec['decision']}，rank_no={rec.get('rank_no')}，"
                f"queue_position={pos if pos is not None else '-'}，waited={rec.get('waited')}，"
                f"key={rec.get('rank_key')}；依据：{md_escape(rec.get('reason'))}"
            )

    md_path = out_dir / "schedule_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"json": trace_path, "markdown": md_path}


# ---------------------------------------------------------------------------
# 配额账目报告
# ---------------------------------------------------------------------------

def write_quota_report(out_dir: pathlib.Path, result: Any, key_times: list[int]) -> dict[str, pathlib.Path]:
    csv_path = out_dir / "quota_ledger.csv"
    write_ledger_csv(str(csv_path), result.ledger)
    accounts = result.ledger.final_accounts()
    accounts_path = out_dir / "quota_accounts.json"
    write_json(str(accounts_path), {"final_accounts": accounts,
                                    "balance_at_key_times": {
                                        str(t): result.ledger.balance_at(t) for t in key_times}})

    kind_counts: dict[str, int] = {}
    release_events = []
    debit_events = []
    for entry in result.ledger.entries:
        kind_counts[entry.kind] = kind_counts.get(entry.kind, 0) + 1
        if entry.kind == "release" and entry.task_id:
            release_events.append(entry)
        if entry.kind == "debit":
            debit_events.append(entry)

    lines: list[str] = []
    lines.append("# 按预约归属的配额账目报告\n")
    lines.append("账本为只追加事件流：`hold` 为轮内评估预占，准入转 `debit` 扣减，"
                 "被挤出则 `release` 释放；任意逻辑时刻余额可由 `quota_ledger.csv` 重放复核。\n")
    lines.append(f"账本条目统计：" + "，".join(f"`{k}`={v}" for k, v in sorted(kind_counts.items())))

    lines.append("\n## 各预约时间窗期末账目\n")
    lines.append("| 预约 | 窗口 | 配额上限(分) | 已用(分) | 预占(分) | 剩余(分) | 利用率 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    for acc in accounts:
        limit = acc["limit_min"] or 0
        used = acc["used_min"]
        util = f"{used / limit * 100:.1f}%" if limit else "-"
        lines.append(f"| {acc['reservation_id']} | {acc['window_id']} | {limit} | {used} | "
                     f"{acc['held_min']} | {acc['remaining_min']} | {util} |")

    lines.append("\n## 关键逻辑时刻余额复核\n")
    lines.append("| 时刻 | 账户 | 上限 | 已用 | 预占 | 剩余 |")
    lines.append("|---:|---|---:|---:|---:|---:|")
    for t in key_times:
        balances = result.ledger.balance_at(t)
        for key, acc in sorted(balances.items()):
            lines.append(f"| {t} ({logical_to_clock(t)}) | {key} | {acc['limit_min']} | "
                         f"{acc['used_min']} | {acc['held_min']} | {acc['remaining_min']} |")

    lines.append(f"\n## 准入扣减明细（{len(debit_events)} 笔）\n")
    lines.append("| 账本序号 | 时刻 | 任务 | 预约/窗口 | 扣减分钟 | 依据 |")
    lines.append("|---:|---:|---|---|---:|---|")
    for entry in debit_events:
        lines.append(f"| {entry.seq} | {entry.time} | `{entry.task_id}` | "
                     f"{entry.reservation_id}/{entry.window_id} | {entry.amount_min} | "
                     f"{md_escape(entry.reason)} |")

    lines.append(f"\n## 被挤出任务的额度释放记录（共 {len(release_events)} 条，列示边界时刻）\n")
    boundary_releases = [e for e in release_events if e.time in (45, 56, 57, 60, 100, 118, 119, 125, 128, 130, 96, 97)]
    lines.append("| 账本序号 | 释放时刻 | 任务 | 预约/窗口 | 释放预占分钟 | 释放原因 |")
    lines.append("|---:|---:|---|---|---:|---|")
    for entry in boundary_releases:
        lines.append(f"| {entry.seq} | {entry.time} | `{entry.task_id}` | "
                     f"{entry.reservation_id}/{entry.window_id} | {entry.amount_min} | "
                     f"{md_escape(entry.reason)} |")

    md_path = out_dir / "quota_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"csv": csv_path, "json": accounts_path, "markdown": md_path}


# ---------------------------------------------------------------------------
# 参考排队器核对报告
# ---------------------------------------------------------------------------

def write_reference_report(out_dir: pathlib.Path, comparison: dict[str, Any],
                           reference_payload: dict[str, Any]) -> dict[str, pathlib.Path]:
    json_path = out_dir / "reference_comparison.json"
    write_json(str(json_path), {"comparison": comparison,
                                "reference_debits": reference_payload.get("debits", [])})
    lines: list[str] = []
    lines.append("# 独立参考排队器核对报告（等待时长与准入顺序）\n")
    verdict = "✅ 全部一致" if comparison["matched"] else "❌ 存在差异"
    lines.append(f"- 核对结论：**{verdict}**")
    lines.append(f"- 逐任务逐时刻比较点：{comparison['compared_points']}；"
                 f"检查点 main={comparison['checkpoint_count_a']} / reference={comparison['checkpoint_count_b']}；"
                 f"任务数 main={comparison['task_count_a']} / reference={comparison['task_count_b']}")
    lines.append(f"- 不一致条目：{comparison['mismatch_count']}")
    if comparison.get("first_diff"):
        fd = comparison["first_diff"]
        lines.append(f"- 首个差异：{fd['dimension']}.{fd['field']} 任务={fd['task_id']} "
                     f"时刻={fd['time']} 事件序号={fd['event_seq']}；{fd['detail']}")

    lines.append("\n## 逐任务等待时长与准入顺序对照\n")
    lines.append("| 任务 | 主流程准入 | 参考准入 | 主流程等待 | 参考等待 | 主仪器 | 参考仪器 | 主状态 | 参考状态 | 结论 |")
    lines.append("|---|---|---|---:|---:|---|---|---|---|---|")
    for row in comparison["per_task"]:
        main_admit = clock(row["main_admit_time"]) if row["main_admit_time"] is not None else "-"
        ref_admit = clock(row["ref_admit_time"]) if row["ref_admit_time"] is not None else "-"
        main_wait = row["main_wait_min"] if row["main_wait_min"] is not None else "-"
        ref_wait = row["ref_wait_min"] if row["ref_wait_min"] is not None else "-"
        lines.append(
            f"| `{row['task_id']}` | {main_admit} | {ref_admit} | {main_wait} | {ref_wait} | "
            f"{row['main_instrument'] or '-'} | {row['ref_instrument'] or '-'} | "
            f"{row['main_status']} | {row['ref_status']} | **{row['conclusion']}**"
            + (f"（{row['mismatch_count']} 处）" if row["mismatch_count"] else "") + " |"
        )

    lines.append("\n## 全局准入顺序对照\n")
    lines.append("| 序 | 主流程 (任务@时刻→仪器) | 参考器 (任务@时刻→仪器) | 一致 |")
    lines.append("|---:|---|---|:---:|")
    main_order = comparison.get("_main_order", [])
    ref_order = comparison.get("_ref_order", [])
    for idx in range(max(len(main_order), len(ref_order))):
        m = main_order[idx] if idx < len(main_order) else None
        r = ref_order[idx] if idx < len(ref_order) else None
        m_text = f"`{m['task_id']}`@{m['time']}→`{m['instrument_id']}`" if m else "-"
        r_text = f"`{r['task_id']}`@{r['time']}→`{r['instrument_id']}`" if r else "-"
        lines.append(f"| {idx + 1} | {m_text} | {r_text} | {'✅' if m == r else '❌'} |")

    md_path = out_dir / "reference_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"json": json_path, "markdown": md_path}


# ---------------------------------------------------------------------------
# 增量重算报告
# ---------------------------------------------------------------------------

def write_incremental_report(out_dir: pathlib.Path, outcomes: list[dict[str, Any]],
                             locator_self_test: dict[str, Any]) -> dict[str, pathlib.Path]:
    json_path = out_dir / "incremental_result.json"
    write_json(str(json_path), {"scenarios": outcomes, "locator_self_test": locator_self_test})
    lines: list[str] = []
    lines.append("# 容量/配额变更增量重算与全量比对报告\n")
    lines.append("对事件流中每个容量变化与配额声明事件，按交互图闭包推导受影响任务，"
                 "执行检查点后缀重算并与全量重算逐任务逐时刻比对。\n")
    lines.append("| 事件序号 | 时刻 | 类型 | 变更目标 | 闭包任务数 | 重算记录点 | 继承记录点 | "
                 "后缀一致 | 闭包完备 | 合并账目一致 | 闭包任务前后变化 |")
    lines.append("|---:|---:|---|---|---:|---:|---:|:---:|:---:|:---:|---:|")
    for out in outcomes:
        target = out["target"]
        target_text = f"{target['type']}:{target['id']}" + (f"/{target.get('doc_id','')}" if target.get("doc_id") else "")
        stats = out["recompute_stats"]
        lines.append(
            f"| {out['event_seq']} | {out['time']} | {out['kind']} | {md_escape(target_text)} | "
            f"{stats['closure_task_count']} | {stats['closure_record_points_after_change']} | "
            f"{stats['inherited_record_points_after_change']} | "
            f"{'✅' if out['suffix_equality']['matched'] else '❌'} | "
            f"{'✅' if out['closure_completeness']['matched'] else '❌'} | "
            f"{'✅' if out['merged_ledger']['matched'] else '❌'} | "
            f"{out['before_after']['changed_count']} |"
        )

    lines.append("\n## 主场景闭包路径与前后对比\n")
    for out in outcomes:
        role = out["closure"]["target"].get("doc_id") or out["target"].get("id")
        is_primary = (
            (out["kind"] == "capacity_change" and out["target"]["id"] == "INST-MS-A" and out["time"] == 60)
            or (out["kind"] == "quota_decl" and out["target"].get("doc_id") == "QD-RC-R3")
        )
        if not is_primary:
            continue
        lines.append(f"\n### 事件 #{out['event_seq']} t={out['time']} {out['kind']} -> {md_escape(role)}")
        lines.append(f"- 闭包集合：任务 {len(out['closure']['task_ids'])} 个"
                     f"（{', '.join(out['closure']['task_ids'][:12])}{'...' if len(out['closure']['task_ids']) > 12 else ''}）；"
                     f"仪器 {', '.join(out['closure']['instrument_ids'])}；"
                     f"预约 {', '.join(out['closure']['reservation_ids'])}")
        lines.append("- 影响路径样例：")
        for sample in out["closure"]["path_samples"][:6]:
            lines.append(f"  - `{sample['task_id']}`：" + " → ".join(sample["path"]))
        lines.append(f"- 后缀重算 vs 全量：matched={out['suffix_equality']['matched']}，"
                     f"比较点 {out['suffix_equality']['compared_points']}，"
                     f"差异 {out['suffix_equality']['mismatch_count']}")
        if out["suffix_equality"]["first_diff"]:
            fd = out["suffix_equality"]["first_diff"]
            lines.append(f"  - 首个差异：{fd}")
        lines.append(f"- 闭包完备性（非闭包任务新旧生命周期不变）："
                     f"{'通过' if out['closure_completeness']['matched'] else '失败'}")
        lines.append(f"- 合并配额账目 vs 全量余额：{'一致' if out['merged_ledger']['matched'] else '不一致'}，"
                     f"差异 {out['merged_ledger']['mismatch_count']} 条")
        changes = out["before_after"]["changed_closure_tasks"]
        if changes:
            lines.append("- 变更前后闭包任务裁决对比：")
            lines.append("  | 任务 | 字段 | 旧基线 | 新全量 |")
            lines.append("  |---|---|---|---|")
            for ch in changes:
                for field, vals in ch["changes"].items():
                    lines.append(f"  | `{ch['task_id']}` | {field} | {md_escape(vals['old'])} | {md_escape(vals['new'])} |")
        else:
            lines.append("- 变更前后闭包任务生命周期无变化（该事件为配置/扩容但当前队列未受影响）。")

    lines.append("\n## 首差异定位器自检（故障注入）\n")
    st = locator_self_test
    lines.append(f"- 注入差异任务 `{st.get('injected_task')}` @t={st.get('injected_time')} 字段 "
                 f"`{st.get('injected_field')}`；定位结果："
                 f"{'✅ 成功定位' if st.get('located') else '❌ 未定位'}")
    if st.get("first_diff"):
        fd = st["first_diff"]
        lines.append(f"- 定位到：任务=`{fd.get('task_id')}`，时刻=`{fd.get('time')}`，"
                     f"事件序号=`{fd.get('event_seq')}`，字段=`{fd.get('field')}`，"
                     f"期望=`{fd.get('expected')}`，实际=`{fd.get('actual')}`")

    md_path = out_dir / "incremental_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"json": json_path, "markdown": md_path}


def write_acceptance_report(out_dir: pathlib.Path, checks: list[dict[str, Any]],
                            db_counts: dict[str, int], artifacts: dict[str, str]) -> dict[str, pathlib.Path]:
    summary = {
        "all_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "db_table_counts": db_counts,
        "artifacts": artifacts,
    }
    json_path = out_dir / "acceptance_summary.json"
    write_json(str(json_path), summary)
    lines: list[str] = []
    lines.append("# 验收核对总报告\n")
    lines.append(f"**总体结论：{'✅ 全部验收项通过' if summary['all_passed'] else '❌ 存在未通过项'}**\n")
    lines.append("| # | 验收项 | 结果 | 证据 |")
    lines.append("|---:|---|:---:|---|")
    for idx, check in enumerate(checks, start=1):
        lines.append(f"| {idx} | {md_escape(check['name'])} | {'✅ PASS' if check['passed'] else '❌ FAIL'} | "
                     f"{md_escape(check.get('detail', ''))} |")
    lines.append("\n## SQLite 持久化行数\n")
    lines.append("| 表 | 行数 |")
    lines.append("|---|---:|")
    for table, count in db_counts.items():
        lines.append(f"| `{table}` | {count} |")
    lines.append("\n## 产物文件\n")
    for name, path in artifacts.items():
        lines.append(f"- `{name}`: `{path}`")
    lines.append("\n## 回查示例\n")
    lines.append("```bash")
    lines.append("python run.py query --task T-A03 --at 60")
    lines.append("python run.py query --task T-Q02")
    lines.append("```")
    md_path = out_dir / "acceptance_report.md"
    write_text(md_path, "\n".join(lines) + "\n")
    return {"json": json_path, "markdown": md_path}
