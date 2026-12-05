from __future__ import annotations

from pathlib import Path
from typing import Any

from .crosscheck import CrossVersionReport
from .model import (
    EngineResult,
    NormalizedConfig,
    ResourceCategory,
    SessionState,
    RESOURCE_CATEGORY_LABELS,
    STATE_LABELS,
)
from .residual import ResidualReport


def _header(title: str, width: int = 88) -> list[str]:
    return ["=" * width, title, "=" * width]


def _short_path(path: str) -> str:
    return f"configs/{Path(path).name}"


def _category_label(category_value: str) -> str:
    try:
        return RESOURCE_CATEGORY_LABELS[ResourceCategory(category_value)]
    except ValueError:
        return category_value


def render_normalization_report(configs: list[NormalizedConfig]) -> str:
    lines = _header("会话—资源 Schema 归一化报告")
    lines.append("刻度约定：所有租约与预警时长均归一为整数毫秒；逻辑时间不读取系统时钟。")
    lines.append("")
    for config in configs:
        lines.extend(_header(f"Schema {config.schema_id} / 版本 {config.schema_version}", 88))
        lines.append(f"配置文件: {_short_path(config.source_path)}")
        lines.append("归一范围: 会话标识、终端标识、租约时长、临期预警、资源类别与规范资源键、释放动作声明。")
        lines.append("")
        for session in config.sessions:
            lines.append("-" * 88)
            lines.append(
                f"会话 {session.session_id} | 终端 {session.terminal_id} | "
                f"原生会话 {session.native_session_id} | 原生终端 {session.native_terminal_id}"
            )
            lines.append(
                f"租约时长: 原始声明 {session.raw_lease_display} -> 统一 {session.lease_ms} ms；"
                f"临期预警: {session.raw_warning_display} -> {session.warning_ms} ms"
            )
            lines.append("关联资源列表:")
            for resource in session.resources:
                lines.append(
                    f"  - {resource.canonical_id} | 统一类别={resource.category.value} "
                    f"({RESOURCE_CATEGORY_LABELS[resource.category]}) | 原生ID={resource.local_id} "
                    f"| 原始枚举={resource.schema_enum}"
                )
            lines.append("释放动作声明（保持配置声明顺序）:")
            for release in session.releases:
                lines.append(
                    f"  {release.order:02d}. 原始声明: {release.raw_declaration}"
                )
                lines.append(
                    f"      归一动作: {release.action} -> 对象 {release.resource_id} "
                    f"(原生目标 {release.target_local})"
                )
            lines.append("字段映射证据:")
            for note in session.provenance:
                lines.append(
                    f"  * {note.field_path}: {note.raw_value} => {note.normalized_value}；规则: {note.rule}"
                )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_trajectory(result: EngineResult) -> str:
    lines = _header(f"会话状态轨迹报告 / {result.schema_id}")
    lines.append(f"事件总数: {result.event_count}；输出顺序: 会话规范标识升序，轨迹按事件处理顺序。")
    lines.append("")
    state_values = {state.value for state in SessionState}
    for session_id in sorted(result.sessions):
        runtime = result.sessions[session_id]
        config = runtime.config
        lines.append("-" * 88)
        lines.append(
            f"会话 {session_id} | 终端 {config.terminal_id} | 租约 {config.lease_ms}ms | "
            f"预警 {config.warning_ms}ms | 最终状态={STATE_LABELS[runtime.state]} ({runtime.state.value})"
        )
        if runtime.deadline_ms is not None:
            lines.append(
                f"激活时刻={runtime.activated_at_ms}ms(seq={runtime.activation_seq})；"
                f"最近续约={runtime.last_renewal_at_ms}ms(seq={runtime.last_renewal_seq})；"
                f"到期时刻={runtime.deadline_ms}ms；临期阈值={runtime.warning_start_ms}ms"
            )
        if runtime.offline_seq is not None:
            lines.append(f"终端离线: @{runtime.offline_at_ms}ms, seq={runtime.offline_seq}")
        chain = ["DORMANT"]
        for transition in runtime.transitions:
            if transition.to_state in state_values:
                chain.append(
                    f"{transition.to_state}@{transition.at_ms}ms#seq{transition.event_seq}"
                )
        lines.append("状态链: " + " -> ".join(chain))
        lines.append("轨迹明细:")
        for index, transition in enumerate(runtime.transitions, start=1):
            seq_text = f"seq={transition.event_seq:04d}" if transition.event_seq is not None else "seq=----"
            lines.append(
                f"  {index:02d}. @{transition.at_ms:>7}ms {seq_text} "
                f"{transition.kind:<24} {transition.from_state or '-'} -> {transition.to_state or '-'}"
            )
            lines.append(f"       {transition.detail}")
        if runtime.ignored_events:
            lines.append("终止后到达/无效事件:")
            for ignored in runtime.ignored_events:
                lines.append(
                    f"  - seq={ignored['seq']} @{ignored['time_ms']}ms {ignored['type']}: {ignored['reason']}"
                )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"

def render_attribution(result: EngineResult) -> str:
    lines = _header(f"超时归属理由与释放清单 / {result.schema_id}")
    lines.append("理由中的序号均为输入事件的稳定到达序号；到期时刻仅由租约与最近接受续约计算。")
    lines.append("")
    records_by_session: dict[str, list[Any]] = {}
    for record in result.release_records:
        records_by_session.setdefault(record.session_id, []).append(record)
    for session_id in sorted(result.sessions):
        runtime = result.sessions[session_id]
        lines.append("-" * 88)
        attribution = runtime.attribution
        if attribution is None:
            lines.append(
                f"会话 {session_id}: 未超时；最终状态={runtime.state.value}；"
                f"到期时刻={runtime.deadline_ms}ms"
            )
            lines.append("  触发资源释放清单: 无")
            lines.append("")
            continue
        lines.append(f"会话 {session_id} 超时归属")
        lines.append(f"  原因码: {attribution.reason_code}")
        lines.append(f"  归属理由: {attribution.reason_label}")
        lines.append(
            f"  到期时刻: {attribution.deadline_ms}ms；超时生效时刻: {attribution.timeout_at_ms}ms"
        )
        lines.append(f"  触发事件: seq={attribution.trigger_event_seq} type={attribution.trigger_event_type}")
        lines.append(
            f"  对应序号: 边界续约seq={attribution.boundary_renewal_seq}; "
            f"被抢占续约seq={attribution.preempted_renewal_seq}; "
            f"离线seq={attribution.offline_event_seq}; 最近接受续约seq={attribution.last_renewal_seq}"
        )
        lines.append("  证据链:")
        for evidence in attribution.evidence:
            lines.append(
                f"    - seq={evidence.seq} @{evidence.time_ms}ms [{evidence.event_type}] {evidence.summary}"
            )
        lines.append("  该会话触发的资源释放清单:")
        session_records = records_by_session.get(session_id, [])
        if not session_records:
            lines.append("    - 无")
        for record in session_records:
            outcome_label = "真正释放" if record.outcome == "ACTUAL_RELEASE" else "引用计数递减"
            lines.append(
                f"    - {record.record_id} | {record.action} | {record.resource_id} "
                f"[{_category_label(record.resource_category)}] "
                f"| 触发seq={record.trigger_event_seq} | {outcome_label} | "
                f"释放前归属={record.before_owners} | 释放后归属={record.after_owners}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_release_records(result: EngineResult) -> str:
    lines = _header(f"资源释放记录 / {result.schema_id}")
    lines.append(f"释放记录总数: {len(result.release_records)}；记录号按全局事件处理顺序分配。")
    lines.append("每条记录保留释放动作、对象标识以及释放前资源占用归属快照。")
    lines.append("")
    for record in result.release_records:
        category_label = _category_label(record.resource_category)
        outcome_label = (
            "真正释放（最后活跃引用归零）"
            if record.outcome == "ACTUAL_RELEASE"
            else "引用计数递减（资源仍被其他会话占用）"
        )
        lines.append("-" * 88)
        lines.append(f"{record.record_id} | 会话={record.session_id} | 声明顺序={record.order}")
        lines.append(f"  释放动作: {record.action}（{record.action_label}）")
        lines.append(
            f"  释放对象: {record.resource_id} | 类别={record.resource_category}（{category_label}） "
            f"| 原生目标={record.target_local}"
        )
        lines.append(
            f"  触发依据: 事件序号 seq={record.trigger_event_seq}；超时逻辑时刻 {record.logical_at_ms}ms"
        )
        lines.append(f"  处理结果: {record.outcome} — {outcome_label}")
        lines.append(
            f"  释放前快照: status={record.before_status}; ref_count={record.before_ref_count}; "
            f"owners={record.before_owners}"
        )
        lines.append(
            f"  释放后状态: status={record.after_status}; ref_count={record.after_ref_count}; "
            f"owners={record.after_owners}"
        )
        lines.append(f"  判定说明: {record.note}")
    lines.append("")
    lines.append("资源台账终态:")
    for resource_id in sorted(result.resources):
        resource = result.resources[resource_id]
        lines.append(
            f"  - {resource_id} [{resource.category.value}] status={resource.status}; "
            f"active_owners={resource.active_owners()}; last_owner={resource.last_owner_session}; "
            f"last_change_seq={resource.last_change_seq}; records={resource.release_record_ids}"
        )
    return "\n".join(lines).rstrip() + "\n"


def render_residual_report(report: ResidualReport, schema_label: str) -> str:
    lines = _header(f"残留资源检测报告 / {schema_label}")
    lines.append(
        f"扫描资源数={report.runtime_resource_count}；协调台账条目数={report.ledger_entry_count}；"
        f"残留数={report.residual_count}；正常活跃占用={len(report.legitimate_occupied)}；"
        f"台账已释放={len(report.observed_released)}"
    )
    lines.append("判定口径: 资源在协调侧或内核台账仍为 OCCUPIED，但其最后占用会话不处于 ACTIVE/EXPIRING。")
    lines.append("")
    if report.findings:
        lines.append("** 残留资源明细 **")
        for index, finding in enumerate(report.findings, start=1):
            category_label = _category_label(finding.category)
            lines.append("-" * 88)
            lines.append(f"[{index:02d}] scope={finding.scope} resource={finding.resource_id}")
            lines.append(f"  资源类别: {finding.category}（{category_label}）")
            lines.append(f"  观测状态: {finding.observed_status}；内核状态: {finding.kernel_status}")
            lines.append(f"  最后占用会话: {finding.owner_session_id}；会话状态: {finding.owner_state}")
            lines.append(
                f"  最后变更事件: seq={finding.last_change_event_seq} "
                f"type={finding.last_change_event_type}"
            )
            lines.append(
                f"  内核释放核对: latest={finding.latest_release_record_id} "
                f"outcome={finding.kernel_outcome}"
            )
            lines.append(f"  检测结论: {finding.explanation}")
            if finding.note:
                lines.append(f"  台账备注: {finding.note}")
    else:
        lines.append("未发现无活跃/临期会话归属的残留资源。")
    lines.append("")
    if report.legitimate_occupied:
        lines.append("** 仍被活跃或临期会话合法占用（不计残留） **")
        for finding in report.legitimate_occupied:
            lines.append(
                f"  - {finding.resource_id} owner={finding.owner_session_id} "
                f"state={finding.owner_state} last_seq={finding.last_change_event_seq}"
            )
    if report.observed_released:
        lines.append("")
        lines.append("** 协调台账已释放（核对通过） **")
        for item in report.observed_released:
            lines.append(
                f"  - {item['resource_id']} owner={item['owner_session_id']} "
                f"last_seq={item['last_change_event_seq']}"
            )
    return "\n".join(lines).rstrip() + "\n"


def render_cross_version_report(report: CrossVersionReport) -> str:
    lines = _header("三 Schema 版本归一对照与跨版本差异清单")
    lines.append("对照输入: 同一份确定性事件序列；三个配置归一后的规范会话/资源模型。")
    lines.append(
        f"版本顺序: {' / '.join(report.labels)}；语义不一致项={report.semantic_mismatch_count}；"
        f"归一匹配项={report.normalized_match_count}；可解释 schema 表层差异项={report.explainable_surface_count}；"
        f"总体一致={'是' if report.consistent else '否'}"
    )
    lines.append("")
    lines.append("一、归一后行为与语义字段对照")
    for row in report.rows:
        if row.category == "schema_surface":
            continue
        lines.append(f"[{row.status}] {row.category} session={row.session_id or '-'} field={row.field}")
        for label in report.labels:
            lines.append(f"  {label} 归一取值: {row.normalized_values.get(label, row.values.get(label))}")
        lines.append(f"  说明: {row.explanation}")
    lines.append("")
    lines.append("二、Schema 表层差异及归一规则可解释性")
    surface_rows = [row for row in report.rows if row.category == "schema_surface"]
    if not surface_rows:
        lines.append("无。")
    for index, row in enumerate(surface_rows, start=1):
        lines.append(f"{index:03d}. [{row.status}] session={row.session_id or '-'} field={row.field}")
        for label in report.labels:
            lines.append(f"  {label} 原始取值: {row.values.get(label)}")
        for label in report.labels:
            lines.append(f"  {label} 归一取值: {row.normalized_values.get(label)}")
        lines.append(f"  是否可解释: 是，属于归一规则覆盖的命名/单位/枚举/动作声明差异；{row.explanation}")
    lines.append("")
    lines.append("三、语义差异清单")
    mismatch_rows = [row for row in report.rows if row.status == "SEMANTIC_MISMATCH"]
    if not mismatch_rows and report.consistent:
        lines.append("三个版本归一后的状态轨迹、超时归属、释放清单与资源终态完全一致。")
    for row in mismatch_rows:
        lines.append(f"[SEMANTIC_MISMATCH] {row.field} session={row.session_id}")
        for label in report.labels:
            lines.append(
                f"  {label}: raw={row.values.get(label)} normalized={row.normalized_values.get(label)}"
            )
        lines.append(f"  依据: {row.explanation}")
    return "\n".join(lines).rstrip() + "\n"


def render_reference_report(checks: list[tuple[str, Any]], edge_results: list[Any]) -> str:
    lines = _header("独立参考判定器逐项比对报告")
    for label, comparison in checks:
        lines.append("-" * 88)
        lines.append(f"版本 {label}: {'PASS' if comparison.ok else 'FAIL'}")
        lines.append(
            f"核对会话={comparison.checked_sessions}；事件={comparison.checked_events}；"
            f"释放记录={comparison.checked_releases}；不一致项={len(comparison.mismatches)}"
        )
        if comparison.first_mismatch is None:
            lines.append("首个不一致: NONE；状态轨迹、超时归属与释放清单逐项一致。")
        else:
            mismatch = comparison.first_mismatch
            lines.append(
                f"首个不一致: session={mismatch.session_id} event_seq={mismatch.event_seq} "
                f"field={mismatch.field}"
            )
            lines.append(f"  被测实现: {mismatch.actual}")
            lines.append(f"  参考判定: {mismatch.expected}")
            lines.append(f"  判定依据: {mismatch.basis}")
    lines.append("-" * 88)
    lines.append("人工构造边界样本核对")
    for edge in edge_results:
        lines.append(f"[{'PASS' if edge.ok else 'FAIL'}] {edge.name}")
        lines.append(f"  {edge.detail}")
        if edge.comparison is not None and not edge.comparison.ok:
            mismatch = edge.comparison.first_mismatch
            lines.append(
                f"  参考比对首个不一致: session={mismatch.session_id} seq={mismatch.event_seq} "
                f"field={mismatch.field} basis={mismatch.basis}"
            )
    return "\n".join(lines).rstrip() + "\n"
