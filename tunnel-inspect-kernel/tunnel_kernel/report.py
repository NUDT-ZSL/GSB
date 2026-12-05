"""把运行束渲染为可读文本报告或结构化 JSON。"""

from __future__ import annotations

import json
from typing import Any, Optional

from .engine import timeout_advisory
from .pipeline import RunBundle
from .verify import CheckResult


def _join(items: list[str]) -> str:
    return "、".join(items) if items else "无"


def _short(text: str, limit: int = 34) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_text(bundle: RunBundle, checks: Optional[list[CheckResult]] = None) -> str:
    ds = bundle.ds
    repush = bundle.repush
    full = repush.full
    lines: list[str] = []

    lines.append("=" * 78)
    lines.append("隧道巡检班组 · 移动终端离线采集工作流推进内核")
    lines.append("=" * 78)
    lines.append(f"运行模式        : {bundle.mode}")
    lines.append(f"种子 seed       : {bundle.config['seed']}")
    lines.append(f"批次数量        : {bundle.config['batch_count']}")
    lines.append(f"超时上限        : {bundle.timeout_limit} 个逻辑时刻单位")
    lines.append(f"逻辑时刻视界 H  : {bundle.horizon}（超时判定统一基准）")
    if bundle.truth:
        lines.append(f"真值版本        : {bundle.truth.get('generator')}（内嵌对照真值已加载）")
    lines.append("")

    lines.append("一、资料解析与事件拒收")
    lines.append("-" * 78)
    lines.append(
        f"资料清单记录 {len(ds.raw.get('manifest_records', []))} 条，建立工作流实例 "
        f"{len(ds.manifests)} 个；"
        f"接受签署事件 {full.accepted_sign_count}、回执事件 {full.accepted_receipt_count}、"
        f"补传记录 {full.accepted_supplement_count}；拒收 {len(ds.rejections)} 条。"
    )
    if ds.rejections:
        lines.append(
            f"{'#':>2}  {'来源序列':<20} {'事件/清单ID':<22} {'终端/批次':<16} "
            f"{'逻辑时刻':<10} {'拒收原因码':<28}说明"
        )
        for index, rej in enumerate(ds.rejections, 1):
            owner = f"{rej.terminal_id or '-'}/{rej.batch_no or '-'}"
            lines.append(
                f"{index:>2}  {rej.source_sequence:<20} {_short(rej.event_id or '-', 22):<22} "
                f"{_short(owner, 16):<16} {str(rej.logical_time if rej.logical_time is not None else '-'):<10} "
                f"{rej.reason_code:<28}{_short(rej.reason, 60)}"
            )
    lines.append("")

    lines.append("二、逐批次双条件独立求值与状态轨迹")
    lines.append("-" * 78)
    ordered_uids = sorted(full.states.keys())
    labels = ds.meta.get("labels", {})
    for uid in ordered_uids:
        state = full.states[uid]
        label = labels.get(uid, "")
        lines.append(
            f"◆ {uid}  {state.manifest.batch_title}"
            + (f"  ［样本类型: {label}］" if label else "")
        )
        handover = state.handover
        commit = state.commit
        lines.append(
            f"  条件A 交接已确认 : {'[满足]' if handover.satisfied else '[未满足]'} "
            + (f"证据 {handover.event_id} @t={handover.logical_time}｜{handover.source_party}"
               if handover.satisfied else handover.basis)
        )
        lines.append(
            f"  条件B 事务已提交 : {'[满足]' if commit.satisfied else '[未满足]'} "
            + (f"证据 {commit.event_id} @t={commit.logical_time}｜{commit.source_party}"
               if commit.satisfied else commit.basis)
        )
        lines.append(
            f"  尚未满足信号类别 : {_join(state.current_waiting)}"
            f"｜首次挂起逻辑时刻 : {state.first_suspend_logical_time}"
            f"｜累计等待类别     : {_join(state.waiting_history)}"
        )
        lines.append(
            f"  当前阶段/复核    : {state.phase} / {state.review_status}"
            + (f"｜可复核逻辑时刻 : {state.ready_logical_time}" if state.ready_logical_time is not None else "")
            + ("｜同刻裁决: 是" if state.tie_adjudicated else "")
        )
        lines.append("  唤醒轨迹（按逻辑时刻重放；arr 为工作站实际到达序号）:")
        for step in state.trajectory:
            tie = f"  ⚖{step.tie_adjudication}" if step.tie_adjudication else ""
            arrival = step.arrival_seq if step.arrival_seq is not None else "-"
            lines.append(
                f"    #{step.step_no:>2} t={step.logical_time:<7} arr={arrival:>4} "
                f"{step.signal_kind:<15} {_short(step.event_id, 24):<24} | 来源: {_short(step.source_party, 30)}"
            )
            lines.append(f"         唤醒依据: {step.wake_basis}" + (f"｜{step.note}" if step.note else "") + tie)
            lines.append(f"         状态迁移: {step.state_before}  =>  {step.state_after}")
        business_steps = [
            step for step in state.trajectory
            if step.signal_kind in {"SIGN", "RECEIPT"} and step.arrival_seq is not None
        ]
        if (
            len(business_steps) == 2
            and business_steps[0].arrival_seq is not None
            and business_steps[1].arrival_seq is not None
            and business_steps[0].arrival_seq > business_steps[1].arrival_seq
        ):
            earlier_logical, later_logical = business_steps
            lines.append(
                "  ⚠ 到达/逻辑次序对照: 逻辑推进序为 "
                f"{earlier_logical.signal_kind}@t={earlier_logical.logical_time} -> "
                f"{later_logical.signal_kind}@t={later_logical.logical_time}；"
                f"实际到达序号 {earlier_logical.signal_kind}=arr{earlier_logical.arrival_seq}、"
                f"{later_logical.signal_kind}=arr{later_logical.arrival_seq}，二者相反；"
                "内核按信号逻辑时刻重建状态，同时保留实际到达序号作为唤醒轨迹证据。"
            )
        lines.append("")

    lines.append("三、挂起清单（双条件未同时满足）")
    lines.append("-" * 78)
    suspended = [state for state in full.states.values() if not state.is_ready()]
    if not suspended:
        lines.append("  无挂起批次。")
    else:
        lines.append(
            f"  {'批次':<16} {'样本类型':<32} {'阶段':<20} {'当前缺失信号':<34} "
            f"{'首次挂起t':>10} {'等待跨度':>8} {'超时':<6}"
        )
        for state in sorted(suspended, key=lambda item: item.first_suspend_logical_time):
            timeout_text = f"是@{state.timeout_observed_time}" if state.timeout else "否"
            lines.append(
                f"  {state.batch_uid:<16} {_short(labels.get(state.batch_uid, '-'), 32):<32} "
                f"{state.phase:<20} {_short(_join(state.current_waiting), 34):<34} "
                f"{state.first_suspend_logical_time:>10} "
                f"{bundle.horizon - state.first_suspend_logical_time:>8} {timeout_text:<6}"
            )
    lines.append("")

    lines.append("四、超时清单与补传/重投建议（逻辑时刻差判定）")
    lines.append("-" * 78)
    timed_out = [state for state in full.states.values() if state.timeout]
    if not timed_out:
        lines.append(f"  无超时批次（上限 {bundle.timeout_limit} 逻辑时刻单位）。")
    for state in sorted(timed_out, key=lambda item: item.timeout_observed_time or 0):
        advisory = timeout_advisory(state)
        lines.append(f"  ● {state.batch_uid} ［{labels.get(state.batch_uid, '-')}］")
        final_text = "；已在 t=" + str(state.ready_logical_time) + " 补齐并进入复核队列" if state.is_ready() else "；仍未补齐"
        lines.append(
            f"    超时应判时刻(首次挂起+上限+1)={advisory['timeout_due_time']}；"
            f"首次观测时刻={advisory['timeout_observed_time']}；"
            f"当前最终状态={state.phase}/{state.review_status}{final_text}"
        )
        lines.append(f"    超时缺失信号类别: {_join(advisory['missing_signal_categories'])}")
        scope = advisory["suggested_reupload_scope"]
        lines.append(f"    建议补传资料范围（按清单资料项，共 {len(scope)} 项）:")
        for item in scope:
            lines.append(
                f"      - {item['item_id']} [{item['kind']}] {item['mileage']} "
                f"资源={_join(item['resource_ids'])} {_short(item['name'], 24)}"
            )
        if advisory["handover_resign_required"]:
            lines.append(
                f"    建议重投交接逻辑时刻: {advisory['suggested_handover_resign_logical_time']}"
                f"（超时观测时刻 {advisory['timeout_observed_time']} 的下一逻辑时刻）"
            )
        else:
            lines.append(
                "    建议重投交接逻辑时刻: 不适用——交接证据 "
                f"{state.handover.event_id} @t={state.handover.logical_time} 已确认；"
                f"下一可用逻辑时刻参考 {advisory['next_available_logical_tick']}（仅补传资料/回执）"
            )
    lines.append("")

    lines.append("五、补传依赖闭包与局部/全量重推一致性")
    lines.append("-" * 78)
    if not repush.waves:
        lines.append("  本次输入无补传记录，跳过闭包重推比对（局部与全量均为同一内核结果）。")
    else:
        for wave in repush.waves:
            lines.append(
                f"  补传波次 {wave['supplement_id']} @t={wave['logical_time']} "
                f"根批次 {wave['root_batch_uid']}｜更新资源: {_join(wave['updated_resources'])}"
            )
            lines.append(f"    说明: {wave['note']}｜资料项: {_join(wave['item_ids'])}")
            single = _closure_for_wave(bundle, wave)
            for uid in single.affected_uids:
                info = single.members[uid]
                lines.append(f"    闭包成员 {uid:<16} 依据: {'; '.join(info.reasons)}")
                for path in info.paths:
                    lines.append(f"        传播路径: {path}")
        lines.append(
            f"  受影响并集（局部重推集合，{len(repush.affected_uids)} 批次）: "
            f"{_join(repush.affected_uids)}"
        )
        lines.append(
            f"  未受影响集合（{len(repush.unaffected_uids)} 批次，局部重推不触碰）: "
            f"{_join(repush.unaffected_uids)}"
        )
        lines.append(
            f"  重推规模: 局部重推 {len(repush.local.states)} 批次 vs "
            f"全量重推 {len(repush.full.states)} 批次"
        )
        lines.append(f"  差异集（局部重推 vs 全量重推，逐批次逐状态字段）: {_format_diffs(repush.local_full_diffs)}")
        pre_post = (
            "全部完全相同"
            if not repush.unaffected_pre_post_diffs
            else _format_diffs(repush.unaffected_pre_post_diffs)
        )
        full_cmp = (
            "全部完全相同"
            if not repush.unaffected_full_diffs
            else _format_diffs(repush.unaffected_full_diffs)
        )
        lines.append(f"  未受影响批次局部重推前后快照比对: {pre_post}")
        lines.append(f"  未受影响批次基线 vs 全量重推比对: {full_cmp}")
        if repush.affected_change_diffs:
            lines.append("  补传后受影响集合关键字段变化（轨迹追加不计入）:")
            for diff in repush.affected_change_diffs[:20]:
                before = _short(json.dumps(diff["before"], ensure_ascii=False), 40)
                after = _short(json.dumps(diff["after"], ensure_ascii=False), 40)
                lines.append(f"    - {diff['batch_uid']} {diff['path']}: {before} -> {after}")
        else:
            lines.append("  补传后受影响集合关键字段变化: 无（闭包内未直接收到补传的批次重推结果不变）")
        if repush.consistent:
            conclusion = "CONSISTENT：局部重推与全量重推逐批次逐状态一致，差异集为空，未受影响批次零扰动"
        else:
            conclusion = "INCONSISTENT：发现重推差异，请检查差异集"
        lines.append(f"  一致性结论: {conclusion}")
    lines.append("")

    lines.append("六、可开始复核队列（按可复核逻辑时刻排序）")
    lines.append("-" * 78)
    queue = sorted(
        (state for state in full.states.values() if state.is_ready()),
        key=lambda item: (item.ready_logical_time or 0, item.batch_uid),
    )
    if not queue:
        lines.append("  当前没有双条件齐备的批次。")
    else:
        lines.append(
            f"  {'排名':>4}  {'批次UID':<16} {'样本类型':<30} {'可复核t':>8} "
            f"{'交接证据':<20} {'提交证据':<22}"
        )
        for rank, state in enumerate(queue, 1):
            lines.append(
                f"  {rank:>4}  {state.batch_uid:<16} {_short(labels.get(state.batch_uid, '-'), 30):<30} "
                f"{state.ready_logical_time:>8} {_short(state.handover.event_id or '-', 20):<20} "
                f"{_short(state.commit.event_id or '-', 22):<22}"
            )
        suspended_count = len([state for state in full.states.values() if not state.is_ready()])
        lines.append(
            f"  共 {len(queue)} 批次可开始复核；{suspended_count} 批次不可排队，"
            "值班员按上表逻辑时刻顺序决定排队顺序。"
        )
    lines.append("")

    if checks is not None:
        lines.append("七、内嵌真值核对（本次配置）")
        lines.append("-" * 78)
        for check in checks:
            lines.append(check.line())
            if not check.ok and check.detail:
                for detail_line in check.detail.splitlines():
                    lines.append(f"      {detail_line}")
        lines.append("")

    lines.append("提示: 运行 `python run.py --verify` 可执行多配置验收（四类样本 + 确定性 + 重推一致性）。")
    return "\n".join(lines)


def _closure_for_wave(bundle: RunBundle, wave: dict[str, Any]):
    from .graph import compute_closure

    return compute_closure(bundle.ds, [wave["root_batch_uid"]], wave["updated_resources"])


def _batch_snapshots_with_arrival_flag(result: Any) -> list[dict[str, Any]]:
    snapshots = [result.states[uid].snapshot() for uid in sorted(result.states)]
    for snapshot in snapshots:
        business = [
            step
            for step in snapshot["trajectory"]
            if step["signal_kind"] in {"SIGN", "RECEIPT"} and step["arrival_seq"] is not None
        ]
        snapshot["arrival_order_inversion"] = bool(
            len(business) == 2 and business[0]["arrival_seq"] > business[1]["arrival_seq"]
        )
    return snapshots


def _format_diffs(diffs: list[dict[str, Any]]) -> str:
    if not diffs:
        return "空（0 条差异）"
    preview_parts = []
    for diff in diffs[:8]:
        before = _short(json.dumps(diff["before"], ensure_ascii=False), 20)
        after = _short(json.dumps(diff["after"], ensure_ascii=False), 20)
        preview_parts.append(f"{diff.get('batch_uid', '')}.{diff['path']}({before}->{after})")
    return f"{len(diffs)} 条差异: " + "; ".join(preview_parts)


def build_json_report(bundle: RunBundle, checks: Optional[list[CheckResult]] = None) -> dict[str, Any]:
    repush = bundle.repush
    full = repush.full
    ready_states = sorted(
        (state for state in full.states.values() if state.is_ready()),
        key=lambda item: (item.ready_logical_time or 0, item.batch_uid),
    )
    queue = [
        {
            "rank": rank,
            "batch_uid": state.batch_uid,
            "sample_class": bundle.ds.meta.get("labels", {}).get(state.batch_uid),
            "ready_logical_time": state.ready_logical_time,
            "handover_event_id": state.handover.event_id,
            "handover_logical_time": state.handover.logical_time,
            "commit_event_id": state.commit.event_id,
            "commit_logical_time": state.commit.logical_time,
        }
        for rank, state in enumerate(ready_states, 1)
    ]
    return {
        "config": bundle.config,
        "mode": bundle.mode,
        "generator_meta": bundle.ds.meta,
        "summary": {
            "manifest_records": len(bundle.ds.raw.get("manifest_records", [])),
            "instances": len(bundle.ds.manifests),
            "accepted_sign_events": full.accepted_sign_count,
            "accepted_receipt_events": full.accepted_receipt_count,
            "accepted_supplements": full.accepted_supplement_count,
            "rejections": len(bundle.ds.rejections),
            "ready_for_review": len(queue),
            "suspended": len([state for state in full.states.values() if not state.is_ready()]),
            "timeout_batches": [state.batch_uid for state in full.states.values() if state.timeout],
            "affected_uids": repush.affected_uids,
            "unaffected_uids": repush.unaffected_uids,
            "repush_consistent": repush.consistent,
            "local_full_diff_count": len(repush.local_full_diffs),
        },
        "rejections": [rej.to_dict() for rej in bundle.ds.rejections],
        "batches": _batch_snapshots_with_arrival_flag(full),
        "timeout_advisories": [
            timeout_advisory(state)
            for state in sorted(full.states.values(), key=lambda item: item.timeout_observed_time or 0)
            if state.timeout
        ],
        "repush": {
            "waves": repush.waves,
            "closures": {
                uid: {"reasons": info.reasons, "paths": info.paths}
                for uid, info in repush.closure.members.items()
            },
            "traversed_edges": repush.closure.traversed_edges,
            "affected_uids": repush.affected_uids,
            "unaffected_uids": repush.unaffected_uids,
            "local_full_diffs": repush.local_full_diffs,
            "unaffected_pre_post_diffs": repush.unaffected_pre_post_diffs,
            "unaffected_full_diffs": repush.unaffected_full_diffs,
            "affected_change_diffs": repush.affected_change_diffs,
            "consistent": repush.consistent,
        },
        "review_queue": queue,
        "truth_checks": (
            [{"name": check.name, "ok": check.ok, "detail": check.detail} for check in checks]
            if checks is not None
            else None
        ),
    }


def dumps_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, default=str)
