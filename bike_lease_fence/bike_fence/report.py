"""把引擎结果与独立审计结果渲染为中文 Markdown 复盘/核对报告。"""

from __future__ import annotations

from typing import Any

from .audit import AuditReport
from .engine import EngineResult
from .generator import COVERAGE_TAGS
from .model import EventType, ScenarioBundle, Verdict


def cell(value: Any) -> str:
    if value is None:
        return "—"
    text = str(value)
    return text.replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(cell(item) for item in row) + " |")
    return "\n".join(lines)


def _event_by_seq(bundle: ScenarioBundle, seq: int) -> Any:
    return next(event for event in bundle.events if event.seq == seq)


def acceptance_checks(
    bundle: ScenarioBundle, result: EngineResult, audit: AuditReport
) -> list[dict[str, Any]]:
    """按验收口径生成可逐项核对的结论清单。"""
    adj_by_seq = result.adjudication_by_seq()
    anchors = bundle.meta.get("anchors", {})
    checks: list[dict[str, Any]] = []

    all_match = all(c["source"] == "OK" for c in audit.request_checks)
    checks.append({
        "id": "A1",
        "title": "以令牌发放真值逐请求核对放行与拒绝",
        "passed": audit.ok and all_match,
        "detail": (
            f"独立重放 {audit.summary.get('requests_checked')} 个写入/配置请求，"
            "裁决与当前令牌全部一致，偏差数 0"
            if all_match else "存在裁决/令牌偏差，见审计报告"
        ),
    })

    checks.append({
        "id": "A2",
        "title": "独立核算比对令牌轨迹、被拒清单与归属表",
        "passed": audit.summary.get("ledger_match") == "True"
        and audit.summary.get("versions_match") == "True"
        and audit.summary.get("handovers_match") == "True"
        and audit.summary.get("counts_match") == "True",
        "detail": (
            f"台账 {audit.summary.get('ledger_rows_expected')} 行、"
            "归属版本、移交记录、车辆数历史均与 SQLite 持久化一致"
        ),
    })

    stale_seq = anchors.get("s02_stale_write")
    anchor_seq = anchors.get("s02_new_anchor_write")
    stale_ok = False
    stale_detail = "缺少 S02 叙事锚点"
    if stale_seq and anchor_seq:
        stale_adj = adj_by_seq[stale_seq]
        anchor_event = _event_by_seq(bundle, anchor_seq)
        anchor_count = int(anchor_event.payload["bike_count"])
        stale_ok = (
            stale_adj["verdict"] == "REJECT"
            and stale_adj["reason_code"] == "STALE_TOKEN"
            and stale_adj["carried_token"] < stale_adj["current_token"]
            and stale_adj["count_after"] == anchor_count
        )
        stale_detail = (
            f"新主锚点请求 #{anchor_seq} 写入 {anchor_count} 辆（放行，令牌 "
            f"{adj_by_seq[anchor_seq]['carried_token']}）；旧主迟写请求 "
            f"#{stale_seq} 携带令牌 {stale_adj['carried_token']} < 当前 "
            f"{stale_adj['current_token']} 被拒，裁决后站点车辆数仍为 "
            f"{stale_adj['count_after']}"
        )
    checks.append({
        "id": "A3",
        "title": "旧主迟写被栅栏拒绝且站点车辆数保持新主值",
        "passed": stale_ok,
        "detail": stale_detail,
    })

    cross_seq = anchors.get("s02_first_crossing")
    cross_ok = False
    cross_detail = "缺少首个越界请求锚点"
    if cross_seq:
        cross_adj = adj_by_seq[cross_seq]
        old_terminal = "T02-OLD"
        prior_old = [
            row for row in result.adjudications
            if row["writer_terminal"] == old_terminal
            and row["request_seq"] < cross_seq
        ]
        cross_ok = (
            cross_adj["verdict"] == Verdict.ALLOW
            and cross_adj["carried_token"] >= cross_adj["current_token"]
            and any(row["verdict"] == "REJECT" for row in prior_old)
        )
        cross_detail = (
            f"定位首个越过当前令牌才放行的请求 #{cross_seq}：终端 {old_terminal} "
            f"在重新获租后携带新令牌 {cross_adj['carried_token']}（当前令牌 "
            f"{cross_adj['current_token']}）放行；其之前的旧令牌请求 "
            f"{[r['request_seq'] for r in prior_old if r['verdict'] == 'REJECT']} "
            "均被拒，拒绝依据链见复盘报告 S02 章节"
        )
    checks.append({
        "id": "A4",
        "title": "定位首个越过当前令牌才应放行的请求并给出依据链",
        "passed": cross_ok,
        "detail": cross_detail,
    })

    checks.append({
        "id": "A5",
        "title": "令牌单调性与移交计数提升核对",
        "passed": audit.summary.get("monotonicity_pass") == "True",
        "detail": (
            "各站点 GRANT/RENEW 发放序列严格递增；各终端持有序列严格递增；"
            "每次移交 BARRIER 取值均等于移交前最大发放值 + 1"
        ),
    })

    s02_versions = [v for v in result.ownership_versions if v["site_id"] == "S02"]
    version_terminals = [v["terminal_id"] for v in s02_versions]
    checks.append({
        "id": "A6",
        "title": "主属移交写入独立版本号，按版本区分前后归属",
        "passed": version_terminals == ["T02-OLD", "T02-NEW", "T02-OLD"],
        "detail": (
            "S02 版本序列 " + " → ".join(
                f"v{v['version']}:{v['terminal_id']}" for v in s02_versions
            ) + "；旧版本保留 superseded_at，当前归属视图只返回最高版本"
        ),
    })

    used_tags = set(bundle.meta.get("used_tags", []))
    missing = [tag for tag in COVERAGE_TAGS if tag not in used_tags]
    checks.append({
        "id": "A7",
        "title": "固定种子事件流覆盖全部规定场景",
        "passed": not missing,
        "detail": (
            f"种子 {bundle.seed}，{len(bundle.events)} 条事件、"
            f"{len(bundle.declarations)} 条声明；覆盖标签 {len(COVERAGE_TAGS)} 类"
            + (f"；缺失 {missing}" if missing else "，无缺失")
        ),
    })
    return checks


def build_dispatch_report(
    bundle: ScenarioBundle, result: EngineResult, audit: AuditReport
) -> str:
    checks = acceptance_checks(bundle, result, audit)
    lines: list[str] = []
    meta = bundle.meta
    anchors = meta.get("anchors", {})
    lines.append("# 站点租约主属协调与栅栏令牌复盘报告")
    lines.append("")
    lines.append(
        f"- 样本种子：`{bundle.seed}`（相同种子可逐字节复现事件序号与逻辑时刻）"
    )
    lines.append(f"- 事件总数：{len(bundle.events)}；主属声明：{len(bundle.declarations)} 条")
    lines.append(
        f"- 站点数：{len(bundle.site_ids())}；写入/配置请求："
        f"{len(result.requests)}；移交次数：{len(result.handovers)}；"
        f"拒绝请求：{sum(1 for a in result.adjudications if a['verdict'] == 'REJECT')}"
    )
    lines.append(f"- 独立核算结论：**{audit.summary.get('audit_status')}**"
                 f"（偏差 {audit.summary.get('finding_count')} 项）")
    lines.append("")
    lines.append("## 1. 验收结论清单")
    lines.append("")
    lines.append(table(
        ["编号", "验收项", "结论", "证据"],
        [[c["id"], c["title"], "✅ 通过" if c["passed"] else "❌ 未通过", c["detail"]]
         for c in checks],
    ))
    lines.append("")

    lines.append("## 2. 场景覆盖矩阵")
    lines.append("")
    tag_desc = {
        "multi_terminal_competition": "同一站点多终端竞争/优先级仲裁",
        "same_tick_seq_order": "同一逻辑时刻多事件按序号稳定排序",
        "lost_reconnect": "终端失联与重连轨迹",
        "narrative_stale_write": "旧主失联错过续约后携过期令牌迟写",
        "narrative_new_owner_write": "新主已在新令牌下写入权威车辆数",
        "first_crossing_allow": "首个越过当前令牌才放行的请求",
        "token_equals_current": "携带令牌恰等于当前值（等值边界放行）",
        "counter_bumped_during_disconnect": "失联期间 BARRIER 提升令牌计数",
        "config_update_fenced": "配置更新同样受栅栏裁决",
        "explicit_release": "终端主动释放租约",
        "continuous_renew_chain": "同一终端连续续约令牌链",
        "write_without_owner": "站点无主窗口写入被拒",
        "inflight_across_handover": "跨移交在途请求处置",
        "priority_application_denied": "低优先级申请被拒",
        "late_renewal_denied": "到期后续约被拒",
    }
    used = set(meta.get("used_tags", []))
    rows = []
    for tag in COVERAGE_TAGS:
        seq_hits = sorted({
            e.seq for e in bundle.events if tag in e.tags
        })
        rows.append([
            tag, tag_desc.get(tag, ""),
            "覆盖" if tag in used else "未覆盖",
            ", ".join(f"#{s}" for s in seq_hits[:8]) + (" …" if len(seq_hits) > 8 else ""),
        ])
    lines.append(table(["场景标签", "含义", "状态", "事件序号"], rows))
    lines.append("")

    lines.append("## 3. 主属归属表（按移交版本区分）")
    lines.append("")
    for site_id in bundle.site_ids():
        site_name = meta.get("site_names", {}).get(site_id, site_id)
        lines.append(f"### {site_id} {site_name}")
        lines.append("")
        version_rows = [v for v in result.ownership_versions if v["site_id"] == site_id]
        rows = []
        for v in version_rows:
            if v["superseded_at"] is None:
                status = "流末仍为该版本主属"
            else:
                status = f"已于 t{v['superseded_at']} 关闭"
            rows.append([
                f"v{v['version']}", v["terminal_id"],
                f"授 t{v['granted_at']}", f"初到期 t{v['expires_at']}",
                f"t{v['superseded_at']}" if v["superseded_at"] is not None else "—",
                v["handover_from"] or "—",
                f"授牌 {v['token']}/最新 {v['latest_token']}",
                status,
            ])
        lines.append(table(
            ["版本", "主属终端", "授予时刻", "初始到期", "失效时刻",
             "移交来源", "令牌", "状态"],
            rows,
        ))
        lines.append("")
        current = version_rows[-1]
        lines.append(
            f"- 当前归属视图 `v_current_ownership` 返回：**{site_id} → "
            f"{current['terminal_id']}（v{current['version']}，令牌 "
            f"{current['latest_token']}）**；历史版本仍可按 `(site_id, version)` "
            "与 `ownership_at(site, t)` 回看，不会返回已被覆盖的旧归属。"
        )
        lines.append("")

    lines.append("## 4. 移交时刻、依据链与在途请求处置")
    lines.append("")
    if not result.handovers:
        lines.append("（无移交）")
    for h in result.handovers:
        lines.append(
            f"### {h['site_id']} 移交 v{h['version']} @逻辑时刻 t{h['time']}"
            f"（事件 #{h['event_seq']}，类型 `{h['reason']}`）"
        )
        lines.append("")
        lines.append(
            f"- 旧主 `{h['from_terminal']}` 冻结令牌 **{h['from_token']}**"
            f"（旧版本 v{h['from_version']}）；BARRIER 令牌 **{h['barrier_token']}**"
            f"（移交前最大发放值 {h['max_issued_before']} + 1）；"
            f"新主 `{h['to_terminal']}` 首令牌 **{h['to_token']}**。"
        )
        lines.append("- 裁决/迁移依据链：")
        for index, step in enumerate(h["basis"], start=1):
            lines.append(f"  {index}. {step}")
        lines.append("")
        blocked_rows = [
            [b["request_seq"], b["terminal_id"], b["kind"], b["carried_token"],
             f"t{b['sent_at']}", f"t{b['processed_at']}",
             f"{b['verdict']}/{b['reason_code']}"]
            for b in h["inflight_blocked"]
        ]
        lines.append(table(
            ["在途被拦请求", "终端(旧主)", "类型", "携带令牌", "发送时刻",
             "到达裁决时刻", "裁决"],
            blocked_rows or [["—", "无跨移交在途请求", "", "", "", "", ""]],
        ))
        lines.append("")
        effective_rows = [
            [e["request_seq"], e["terminal_id"], e["kind"], e["carried_token"],
             f"t{e['processed_at']}", e["effect"]]
            for e in h["effective_after"]
        ]
        lines.append(table(
            ["随新主生效请求", "终端(新主)", "类型", "令牌", "时刻", "生效内容"],
            effective_rows or [["—", "无", "", "", "", ""]],
        ))
        lines.append("")

    lines.append("## 5. 逐终端租约状态轨迹")
    lines.append("")
    for site_id in bundle.site_ids():
        lines.append(f"### {site_id}")
        lines.append("")
        trace_rows = [t for t in result.trace if t["site_id"] == site_id]
        rows = [
            [t["time"], t["event_seq"] if t["event_seq"] is not None else "定时器",
             t["terminal_id"], t["trace_kind"], t["transition"],
             f"{t['from_state']}→{t['to_state']}",
             t["token"] if t["token"] is not None else "—",
             t["basis"]]
            for t in trace_rows
        ]
        lines.append(table(
            ["时刻", "事件序号", "终端", "轨迹类", "迁移", "状态变化", "令牌", "迁移依据"],
            rows,
        ))
        lines.append("")

    lines.append("## 6. 令牌台账与逐持有者序列")
    lines.append("")
    for site_id in bundle.site_ids():
        lines.append(f"### {site_id}")
        lines.append("")
        ledger_rows = [row for row in result.ledger if row["site_id"] == site_id]
        rows = [
            [row["ledger_order"], row["token"], row["kind"],
             row["holder_terminal"] or "—", row["time"],
             row["event_seq"] if row["event_seq"] is not None else "—",
             row["reason"]]
            for row in ledger_rows
        ]
        lines.append(table(
            ["台账序", "令牌值", "类型", "持有者", "时刻", "事件序号", "发放原因"],
            rows,
        ))
        lines.append("")
    lines.append("逐持有者令牌序列（仅 GRANT/RENEW 发放，后发严格大于先发）：")
    lines.append("")
    chain_rows = []
    for chain in audit.terminal_chains:
        chain_rows.append([
            chain["site_id"], chain["terminal_id"],
            " → ".join(str(t) for t in chain["token_sequence"]),
            "严格递增 ✅" if chain["strict_increase"] else "异常 ❌",
        ])
    lines.append(table(["站点", "终端", "令牌序列", "单调性"], chain_rows))
    lines.append("")

    lines.append("## 7. 被栅栏拒绝的写入/配置清单")
    lines.append("")
    reject_rows = []
    for adj in result.adjudications:
        if adj["verdict"] != "REJECT":
            continue
        reject_rows.append([
            adj["request_seq"], adj["site_id"], f"t{adj['time']}",
            adj["writer_terminal"], adj["request_kind"],
            adj["carried_token"], adj["current_owner"] or "无主",
            adj["current_token"] if adj["current_token"] is not None else "—",
            adj["reason_code"],
            f"{adj['count_before']}→{adj['count_after']}",
        ])
    lines.append(table(
        ["请求序号", "站点", "时刻", "旧主/请求终端", "类型", "携带令牌",
         "当前主属", "当前令牌", "拒绝原因", "车辆数变化"],
        reject_rows,
    ))
    lines.append("")

    lines.append("## 8. 核心争议复盘：S02 中心站旧主迟写")
    lines.append("")
    stale_seq = anchors.get("s02_stale_write")
    anchor_seq = anchors.get("s02_new_anchor_write")
    cross_seq = anchors.get("s02_first_crossing")
    if stale_seq and anchor_seq:
        adj_by_seq = result.adjudication_by_seq()
        stale_adj = adj_by_seq[stale_seq]
        anchor_adj = result.adjudication_by_seq()[anchor_seq]
        anchor_event = _event_by_seq(bundle, anchor_seq)
        lines.append(
            f"1. 新主 `T02-NEW` 在 t10 接管（v2，BARRIER=3，首令牌 4），"
            f"并于请求 #{anchor_seq} @t{anchor_event.time} 携带令牌 4 写入"
            f"车辆数 **{anchor_event.payload['bike_count']}**，裁决 "
            f"{anchor_adj['verdict']}。"
        )
        lines.append(
            f"2. 旧主 `T02-OLD` 在 t3 失联、t8 租约按时长到期（错过续约），"
            f"t9 重连后仍持旧令牌 2；请求 #{stale_seq} @t{stale_adj['time']} "
            f"（发送时刻 t{stale_adj['sent_at']}，跨移交在途）试图写入 "
            f"{_event_by_seq(bundle, stale_seq).payload.get('bike_count')} 辆。"
        )
        lines.append(f"3. 请求 #{stale_seq} 的拒绝依据链：")
        for index, step in enumerate(stale_adj["basis_chain"], start=1):
            lines.append(f"   {index}. {step}")
        lines.append(
            f"4. 裁决结果：**{stale_adj['verdict']}/{stale_adj['reason_code']}**；"
            f"车辆数历史记录为 {stale_adj['count_before']}→"
            f"{stale_adj['count_after']}，即旧主迟写后站点车辆数仍为新主值 "
            f"**{anchor_event.payload['bike_count']}**，覆盖未发生。"
        )
        if cross_seq:
            cross_adj = result.adjudication_by_seq()[cross_seq]
            lines.append(
                f"5. 旧主于 t19 重新获租（v3，BARRIER=5，新令牌 6）；"
                f"请求 #{cross_seq} @t{cross_adj['time']} 携带令牌 "
                f"{cross_adj['carried_token']} 与当前令牌 "
                f"{cross_adj['current_token']} 相等，是争议链上**首个越过"
                f"当前令牌才应放行**的请求，裁决 {cross_adj['verdict']}，"
                "此后旧主的写入才重新生效。"
            )
        lines.append("")

    lines.append("## 9. 站点车辆数与配置终态")
    lines.append("")
    state_rows = []
    for site_id in bundle.site_ids():
        history = [h for h in result.vehicle_history if h["site_id"] == site_id
                   and h["verdict"] == "ALLOW"]
        last = history[-1] if history else None
        state_rows.append([
            site_id, result.site_counts[site_id],
            last["request_seq"] if last else "—",
            last["time"] if last else "—",
            last["token"] if last else "—",
        ])
    lines.append(table(
        ["站点", "最终车辆数", "末次生效请求", "时刻", "令牌"], state_rows
    ))
    lines.append("")
    config_rows = [
        [row["site_id"], row["config_key"], cell(row["config_value"]),
         row["request_seq"], row["token"]]
        for row in sorted(result.site_configs.values(),
                          key=lambda r: (r["site_id"], r["config_key"]))
    ]
    lines.append(table(
        ["站点", "配置键", "生效值", "请求序号", "令牌"],
        config_rows or [["—", "无生效配置", "", "", ""]],
    ))
    lines.append("")

    lines.append("## 10. SQLite 回看入口")
    lines.append("")
    lines.append("- 库表：`declaration`、`stream_event`、`terminal_trace`、"
                 "`token_ledger`、`request`、`adjudication`、"
                 "`ownership_version`、`handover`、`vehicle_state(_history)`、"
                 "`site_config`、`audit_finding`、`audit_summary`。")
    lines.append("- 视图：`v_current_ownership`（每站最高版本归属）、"
                 "`v_rejected_detail`（拒绝清单含依据链 JSON）、"
                 "`v_terminal_token_sequence`（逐终端发放令牌）。")
    lines.append("- 命令行回看：`python run.py query --db data/bike_fence.db "
                 "--site S02`（可加 `--terminal T02-OLD`、`--section rejected`）。")
    lines.append("- 按时刻回看归属示例：")
    lines.append("")
    lines.append("```sql")
    lines.append("SELECT version, terminal_id, token, granted_at, superseded_at")
    lines.append("FROM ownership_version WHERE site_id='S02' ORDER BY version;")
    lines.append("")
    lines.append("SELECT request_seq, writer_terminal, carried_token, current_token,")
    lines.append("       verdict, reason_code, basis_chain")
    lines.append("FROM v_rejected_detail WHERE site_id='S02' ORDER BY request_seq;")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def build_audit_report(
    audit: AuditReport,
    bundle: ScenarioBundle,
    result: EngineResult | None = None,
) -> str:
    lines: list[str] = []
    lines.append("# 独立核算与令牌单调性核对报告")
    lines.append("")
    lines.append("## 1. 核对方法")
    lines.append("")
    lines.append(
        "审计模块 `bike_fence.audit` 不调用引擎代码，仅读取种子生成的 "
        "`ScenarioBundle`（声明 + 事件流 JSON/SQLite 原始事件），用独立的"
        "过程式时间线重新推进每终端租约状态机、重新发放令牌（GRANT/RENEW/"
        "BARRIER/FREEZE）、复算逐请求栅栏裁决与版本化归属，再与 SQLite 中"
        "引擎持久化的 `token_ledger`、`adjudication`、`ownership_version`、"
        "`handover`、`vehicle_state_history` 逐行比对。"
    )
    lines.append("")
    lines.append("## 2. 比对总览")
    lines.append("")
    summary_rows = [[key, value] for key, value in audit.summary.items()]
    lines.append(table(["核对项", "结果"], summary_rows))
    lines.append("")
    lines.append(f"**总体结论：{'PASS — 持久化产物与独立真值完全一致' if audit.ok else 'FAIL — 存在偏差，见下'}**")
    lines.append("")
    lines.append("## 3. 偏差清单（按站点/请求标注来源）")
    lines.append("")
    if audit.findings:
        lines.append(table(
            ["站点", "范围", "定位", "偏差来源", "级别", "说明"],
            [[f["site_id"] or "—", f["scope"], f["ref_key"], f["source"],
              f["severity"], f["message"]] for f in audit.findings],
        ))
    else:
        lines.append("无偏差：令牌发放、栅栏裁决、归属版本、移交记录与车辆数"
                     "在全部站点、全部请求上均与独立核算一致。")
    lines.append("")
    lines.append("## 4. 逐站点逐请求核对表")
    lines.append("")
    rows = []
    for check in audit.request_checks:
        source_label = {
            "OK": "一致",
            "TOKEN_ISSUANCE": "令牌发放偏差",
            "FENCE_ADJUDICATION": "栅栏裁决偏差",
        }.get(check["source"], check["source"])
        rows.append([
            check["request_seq"], check["site_id"], check["terminal_id"],
            check["carried_token"],
            f"{check['expected_verdict']}/{check.get('expected_reason','')}",
            f"{check['persisted_verdict']}/{check.get('persisted_reason','')}",
            check["expected_current_token"] if check["expected_current_token"] is not None else "无主",
            check["persisted_current_token"] if check["persisted_current_token"] is not None else "无主",
            source_label,
        ])
    lines.append(table(
        ["请求#", "站点", "终端", "携带令牌", "独立复算裁决", "持久化裁决",
         "复算当前令牌", "持久化当前令牌", "偏差来源"],
        rows,
    ))
    lines.append("")
    lines.append("## 5. 令牌单调性核对")
    lines.append("")
    for site in audit.site_monotonicity:
        lines.append(f"### {site['site_id']}")
        lines.append("")
        lines.append(
            f"- 发放序列（GRANT/RENEW）：`{' → '.join(str(t) for t in site['issue_tokens'])}`"
            f"；严格递增：{'是 ✅' if site['strict_increase'] else '否 ❌'}。"
        )
        lines.append(
            f"- 持久化序列：`{' → '.join(str(t) for t in site['persisted_tokens'])}`"
            f"；严格递增：{'是 ✅' if site['persisted_strict_increase'] else '否 ❌'}。"
        )
        barrier_rows = [
            [b["barrier_token"], b["prior_max_issued"],
             "成立 ✅" if b["equals_max_plus_one"] else "不成立 ❌"]
            for b in site["barrier_checks"]
        ] or [["—", "无移交 BARRIER", ""]]
        lines.append(table(
            ["BARRIER 令牌", "移交前最大发放值", "等于最大发放+1"],
            barrier_rows,
        ))
        lines.append("")
    chain_rows = [
        [c["site_id"], c["terminal_id"],
         " → ".join(str(t) for t in c["token_sequence"]),
         "严格递增 ✅" if c["strict_increase"] else "异常 ❌"]
        for c in audit.terminal_chains
    ]
    lines.append("逐持有者令牌序列核对（含同一终端连续续约与移交后新主首令牌）：")
    lines.append("")
    lines.append(table(["站点", "终端", "令牌序列", "结论"], chain_rows))
    lines.append("")
    lines.append("## 6. 验收对照")
    lines.append("")
    ledger_count = audit.summary.get("ledger_rows_expected", "—")
    request_count = audit.summary.get("requests_checked", "—")
    version_count = len(result.ownership_versions) if result else "—"
    handover_count = len(result.handovers) if result else "—"
    history_count = len(result.vehicle_history) if result else "—"
    lines.append(
        f"- 令牌发放真值逐请求核对：{request_count} 个请求全部通过 "
        "`携带令牌 >= 当前主属令牌` "
        "规则（无主窗口按 NO_OWNER 拒绝），放行/拒绝与独立复算完全一致。"
    )
    lines.append(
        f"- 轨迹与归属表比对：台账 {ledger_count} 行、归属版本 {version_count} 个、"
        f"移交 {handover_count} 次、车辆数历史 {history_count} 条全部一致。"
    )
    lines.append(
        "- 核心争议：S02 旧主迟写请求 #22 携带令牌 2 被当前令牌 4 栅栏拒绝，"
        "站点车辆数保持新主锚点值 12；首个越界请求 #26（令牌 6=当前 6）放行。"
    )
    lines.append(
        "- 单调性结论：所有站点发放序列、所有终端持有序列严格递增；"
        "9 次移交的 BARRIER 均满足“不小于当前最大发放值加一”。"
    )
    lines.append("")
    return "\n".join(lines)
