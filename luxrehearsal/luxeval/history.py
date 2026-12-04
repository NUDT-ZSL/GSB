"""历史变更统计、多指标审批建议与重点监控终端清单。"""

from __future__ import annotations

from typing import Any

from .rules import (
    AP_APPROVE,
    AP_BLOCK,
    AP_CONDITIONAL,
    APPROVAL_LABELS,
    ST_FAILED,
    ST_STALE,
    ST_UNCONFIRMED,
    severity_rank,
)


def touched_zones(data: dict[str, Any], impact: dict[str, Any]) -> list[str]:
    zones: set[str] = set()
    for node in impact["seed_nodes"]:
        if node["type"] == "terminal":
            term = next((t for t in data["terminals"]["terminals"] if t["terminal_id"] == node["id"]), None)
            if term:
                zones.add(term["zone"])
        elif node["type"] == "channel":
            channel = next((c for c in data["channels"]["channels"] if c["channel_id"] == node["id"]), None)
            if channel:
                zones.add(channel["zone"])
    for tid in impact["reached_terminal_ids"]:
        term = next(t for t in data["terminals"]["terminals"] if t["terminal_id"] == tid)
        zones.add(term["zone"])
    return sorted(zones)


def compute_history_stats(data: dict[str, Any], impact: dict[str, Any]) -> dict[str, Any]:
    change_type = data["change"]["change_type"]
    zones = touched_zones(data, impact)
    matched: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for record in data["history"]["records"]:
        if record["change_type"] == change_type and record["zone"] in zones:
            matched.append(record)
        else:
            excluded.append({"record_id": record["record_id"], "zone": record["zone"],
                              "change_type": record["change_type"], "reason": _exclude_reason(record, change_type, zones)})

    term_total = sum(r["terminal_total"] for r in matched)
    confirmed = sum(r["confirmed_count"] for r in matched)
    pending = sum(r["nonconfirm_count"] for r in matched)
    failed = sum(r["failed_count"] for r in matched)
    exhibit_total = sum(r["affected_exhibit_count"] for r in matched)
    deviated = sum(r["deviated_exhibit_count"] for r in matched)

    def rate(num: int, den: int) -> float:
        return round(num / den, 6) if den else 0.0

    per_zone: list[dict[str, Any]] = []
    for zone in zones:
        zr = [r for r in matched if r["zone"] == zone]
        zt = sum(r["terminal_total"] for r in zr)
        zc = sum(r["confirmed_count"] for r in zr)
        zp = sum(r["nonconfirm_count"] for r in zr)
        zf = sum(r["failed_count"] for r in zr)
        ze = sum(r["affected_exhibit_count"] for r in zr)
        zd = sum(r["deviated_exhibit_count"] for r in zr)
        per_zone.append({
            "zone": zone,
            "record_count": len(zr),
            "terminal_total": zt,
            "confirmed_count": zc,
            "unconfirmed_including_failed_rate": rate(zp + zf, zt),
            "failed_rate": rate(zf, zt),
            "illuminance_deviation_rate": rate(zd, ze),
            "matched_record_ids": [r["record_id"] for r in zr],
        })

    return {
        "filter": {"change_type": change_type, "zones": zones,
                   "match_rule": "same change_type AND same zone (zone touched by this change)"},
        "matched_record_count": len(matched),
        "matched_record_ids": [r["record_id"] for r in matched],
        "excluded_records": excluded,
        "pooled": {
            "terminal_total": term_total,
            "confirmed_count": confirmed,
            "pending_count": pending,
            "failed_count": failed,
            "unconfirmed_rate": rate(pending + failed, term_total),
            "pending_rate": rate(pending, term_total),
            "failed_rate": rate(failed, term_total),
            "affected_exhibit_total": exhibit_total,
            "deviated_exhibit_count": deviated,
            "illuminance_deviation_rate": rate(deviated, exhibit_total),
        },
        "per_zone": per_zone,
    }


def _exclude_reason(record: dict[str, Any], change_type: str, zones: list[str]) -> str:
    reasons = []
    if record["change_type"] != change_type:
        reasons.append(f"变更类型不同({record['change_type']}≠{change_type})")
    if record["zone"] not in zones:
        reasons.append(f"展区不在本次涉及范围({record['zone']})")
    return "；".join(reasons) or "不匹配"


def build_watch_list(
    data: dict[str, Any],
    state_rows: list[dict[str, Any]],
    risk_rows: list[dict[str, Any]],
    history_stats: dict[str, Any],
    rollback_flags: dict[str, dict[str, Any]] | None = None,
    comparison_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    approval_policy = data["change"]["policy"]["approval"]
    watch_min = float(approval_policy["watch_score_min"])
    rollback_flags = rollback_flags or {}
    risk_by_exhibit = {r["exhibit_id"]: r for r in risk_rows}
    zone_rate = {z["zone"]: z["unconfirmed_including_failed_rate"] for z in history_stats["per_zone"]}
    zone_dev = {z["zone"]: z["illuminance_deviation_rate"] for z in history_stats["per_zone"]}

    # 终端 → 其绑定展项的归因项
    binding_terms: dict[str, list[dict[str, Any]]] = {}
    for risk in risk_rows:
        for term in risk["attribution"]:
            binding_terms.setdefault(term["terminal_id"], []).append({
                "exhibit_id": risk["exhibit_id"],
                "risk_level": risk["risk_level"],
                "attributed": abs(term["attributed_rel_deviation"]),
            })

    # 回滚残留差异归因到终端
    residual_by_terminal: dict[str, float] = {}
    for row in comparison_rows or []:
        tid = row.get("root_terminal_id")
        if tid:
            residual_by_terminal[tid] = max(residual_by_terminal.get(tid, 0.0), abs(float(row.get("diff_ratio", 0.0))))

    watch: list[dict[str, Any]] = []
    for row in state_rows:
        tid = row["terminal_id"]
        state = row["state"]
        reasons: list[str] = []
        score = 0.0

        if state == ST_FAILED:
            score += 45
            reasons.append(f"传播失败：{row['reason_text']}（判定时刻 t={row['decision_tick']}）")
            if row["reason_code"] == "FAIL_CHANNEL_MISSING":
                score += 10
            elif row["reason_code"] == "FAIL_UPSTREAM_UNCONFIRMED":
                score += 6
            else:
                score += 4
        elif state == ST_UNCONFIRMED:
            score += 28
            reasons.append(f"评估时刻 t={row['horizon_tick']} 仍未确认，确认时限 t={row['deadline_tick']}")
        elif state == ST_STALE:
            score += 22
            reasons.append(f"状态回报过期，最近回报 t={row['last_report_tick']}，过期判定 t={row['decision_tick']}")
        elif state == "confirmed":
            score += 4

        terms = binding_terms.get(tid, [])
        exposure = min(25.0, sum(t["attributed"] for t in terms) * 100.0)
        if exposure > 0:
            score += exposure
            top = sorted(terms, key=lambda t: t["attributed"], reverse=True)[0]
            reasons.append(f"对展项照度偏差有归因贡献，最大单项 {top['attributed']:.4f}（{top['exhibit_id']}）")
        high_bound = sorted({t["exhibit_id"] for t in terms if t["risk_level"] == "high"})
        if high_bound:
            score += 5 * len(high_bound)
            reasons.append(f"绑定 {len(high_bound)} 个高风险展项：{', '.join(high_bound)}")

        rb = rollback_flags.get(tid)
        if rb and str(rb.get("rollback_state", "")).startswith("rollback_failed"):
            score += 18
            reasons.append(f"回滚步骤未成功（{rb.get('reason_code')}），配置可能停留新档")

        residual = residual_by_terminal.get(tid, 0.0)
        if residual > 0:
            points = min(25.0, residual * 100.0)
            score += points
            reasons.append(f"回滚后相对基准残留差异 {residual:.2%}，构成回滚不可恢复点")

        zr = zone_rate.get(row["zone"], 0.0)
        score += zr * 20.0
        if zr > 0:
            reasons.append(f"所属展区 {row['zone']} 同类变更历史未确认率 {zr:.1%}、偏离率 {zone_dev.get(row['zone'], 0):.1%}")

        score = round(min(100.0, score), 2)
        if score >= watch_min:
            watch.append({
                "terminal_id": tid,
                "zone": row["zone"],
                "state": state,
                "reason_code": row["reason_code"],
                "watch_score": score,
                "reasons": reasons,
            })

    watch.sort(key=lambda w: (-w["watch_score"], w["terminal_id"]))
    for rank, item in enumerate(watch, start=1):
        item["rank"] = rank
    return watch


def evaluate_approval(
    data: dict[str, Any],
    state_rows: list[dict[str, Any]],
    risk_rows: list[dict[str, Any]],
    history_stats: dict[str, Any],
    watch_list: list[dict[str, Any]],
    rollback_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    policy = data["change"]["policy"]["approval"]
    pooled = history_stats["pooled"]
    high = [r for r in risk_rows if r["risk_level"] == "high"]
    medium = [r for r in risk_rows if r["risk_level"] == "medium"]
    failed = [r for r in state_rows if r["state"] == ST_FAILED]
    missing_channel = [r for r in failed if r["reason_code"] == "FAIL_CHANNEL_MISSING"]
    upstream_block = [r for r in failed if r["reason_code"] == "FAIL_UPSTREAM_UNCONFIRMED"]
    timeout = [r for r in failed if r["reason_code"] == "FAIL_CONFIRM_TIMEOUT"]
    unconfirmed = [r for r in state_rows if r["state"] == ST_UNCONFIRMED]
    stale = [r for r in state_rows if r["state"] == ST_STALE]

    intolerable = 0
    rollback_failed_steps = 0
    if rollback_summary:
        intolerable = int(rollback_summary.get("intolerable_count", 0))
        rollback_failed_steps = int(rollback_summary.get("failed_step_count", 0))

    signals = {
        "high_risk_exhibit_count": len(high),
        "medium_risk_exhibit_count": len(medium),
        "max_risk_score": max((r["risk_score"] for r in risk_rows), default=0.0),
        "propagation_failed_count": len(failed),
        "channel_missing_count": len(missing_channel),
        "upstream_unconfirmed_count": len(upstream_block),
        "confirm_timeout_count": len(timeout),
        "unconfirmed_count": len(unconfirmed),
        "stale_count": len(stale),
        "history_matched_records": history_stats["matched_record_count"],
        "history_unconfirmed_rate": pooled["unconfirmed_rate"],
        "history_deviation_rate": pooled["illuminance_deviation_rate"],
        "rollback_intolerable_diff_count": intolerable,
        "rollback_failed_step_count": rollback_failed_steps,
        "watch_list_size": len(watch_list),
    }

    trace: list[dict[str, Any]] = []

    def rule(rule_id: str, description: str, fired: bool, severity: str, evidence: Any) -> None:
        trace.append({"rule_id": rule_id, "description": description, "fired": bool(fired),
                      "severity": severity if fired else "none", "evidence": evidence})

    rule("R1_CHANNEL_MISSING", "存在通道不存在类传播失败（变更引用了下发时刻无有效实例的通道）",
         bool(missing_channel), AP_BLOCK,
         [{"terminal_id": r["terminal_id"], "decision_tick": r["decision_tick"]} for r in missing_channel])
    rule("R2_MASS_HIGH_RISK",
         f"高风险展项数 ≥ {policy['high_risk_block_count']}（幅度+时长综合分越线）",
         len(high) >= int(policy["high_risk_block_count"]), AP_BLOCK,
         [{"exhibit_id": r["exhibit_id"], "risk_score": r["risk_score"]} for r in high])
    rule("R3_ROLLBACK_UNRECOVERABLE",
         f"回滚后仍存在 ≥ {policy['rollback_intolerable_block']} 个不可容忍基准差异（回滚不能完全恢复）",
         intolerable >= int(policy["rollback_intolerable_block"]), AP_BLOCK,
         {"intolerable_count": intolerable})
    hist_both_high = (
        pooled["unconfirmed_rate"] >= float(policy["hist_nonconfirm_high"])
        and pooled["illuminance_deviation_rate"] >= float(policy["hist_dev_high"])
    )
    rule("R4_HISTORY_COMBO",
         "同类变更同展区历史未确认率与照度偏离率同时偏高（双指标共振）且本次存在传播失败/高风险",
         hist_both_high and (bool(failed) or bool(high)), AP_BLOCK,
         {"unconfirmed_rate": pooled["unconfirmed_rate"], "deviation_rate": pooled["illuminance_deviation_rate"]})
    rule("R5_HIGH_RISK_EXHIBIT",
         f"存在 ≥ {policy['high_risk_conditional_count']} 个高风险展项，需条件放行并盯防",
         len(high) >= int(policy["high_risk_conditional_count"]), AP_CONDITIONAL,
         [r["exhibit_id"] for r in high])
    rule("R6_PROPAGATION_ANOMALY",
         "存在传播失败 / 未确认 / 状态过期终端，配置生效链不完整",
         bool(failed or unconfirmed or stale), AP_CONDITIONAL,
         {"failed": [r["terminal_id"] for r in failed],
          "unconfirmed": [r["terminal_id"] for r in unconfirmed],
          "stale": [r["terminal_id"] for r in stale]})
    hist_elevated = (
        pooled["unconfirmed_rate"] >= float(policy["hist_elevated_nonconfirm"])
        or pooled["illuminance_deviation_rate"] >= float(policy["hist_elevated_dev"])
    )
    rule("R7_HISTORY_ELEVATED",
         "同类历史任一指标偏高，需按历史薄弱展区加强监控",
         hist_elevated, AP_CONDITIONAL,
         {"unconfirmed_rate": pooled["unconfirmed_rate"], "deviation_rate": pooled["illuminance_deviation_rate"],
          "per_zone": [{"zone": z["zone"], "unconfirmed_rate": z["unconfirmed_including_failed_rate"],
                       "deviation_rate": z["illuminance_deviation_rate"]} for z in history_stats["per_zone"]]})
    rule("R8_ROLLBACK_PARTIAL",
         "回滚剧本存在失败步骤或可容忍残留差异，需先演练修复",
         bool(rollback_summary and (rollback_summary.get("failed_step_count", 0) > 0
                                    or rollback_summary.get("tolerable_count", 0) > 0)),
         AP_CONDITIONAL,
         {"failed_step_count": rollback_failed_steps,
          "tolerable_count": (rollback_summary or {}).get("tolerable_count", 0)})
    rule("R9_ALL_CLEAR",
         "全部终端按时确认、展项风险均为低、历史指标平稳且回滚可完全恢复",
         not (failed or unconfirmed or stale or high or medium or hist_elevated or intolerable or rollback_failed_steps),
         AP_APPROVE, {})

    decision = AP_APPROVE
    for item in trace:
        if item["fired"]:
            decision = max((decision, item["severity"]), key=severity_rank)

    conditions = build_conditions(decision, signals, watch_list)
    return {
        "decision": decision,
        "decision_label": APPROVAL_LABELS[decision],
        "rule_trace": trace,
        "signals": signals,
        "conditions": conditions,
        "rationale": build_rationale(decision, signals),
    }


def build_conditions(decision: str, signals: dict[str, Any], watch_list: list[dict[str, Any]]) -> list[str]:
    if decision == AP_APPROVE:
        return ["按既定窗口下发，巡查时核对全部终端确认回执与展项照度读数。"]
    conditions: list[str] = []
    if signals["channel_missing_count"]:
        conditions.append(
            f"下发前必须移除或重建 {signals['channel_missing_count']} 个已停用/不存在通道的变更目标，"
            "并核对通道台账版本（对应 E_REF/运行期 FAIL_CHANNEL_MISSING）。")
    if signals["propagation_failed_count"]:
        conditions.append(
            f"对 {signals['propagation_failed_count']} 台传播失败终端逐台排查总线/中继与确认回执，"
            "未恢复前不得扩大下发范围。")
    if signals["high_risk_exhibit_count"]:
        conditions.append(
            f"对 {signals['high_risk_exhibit_count']} 个高风险展项在天亮巡查前加密照度采样，"
            "偏差超阈值即启动对应回滚步骤。")
    if signals["rollback_intolerable_diff_count"]:
        conditions.append(
            "回滚剧本存在不可容忍残留：先修复回滚失败终端（重点 LT-A02 类“已生效但回滚无确认”），"
            "并补做一次回滚演练后再放行。")
    if signals["history_unconfirmed_rate"] >= 0.15 or signals["history_deviation_rate"] >= 0.20:
        conditions.append(
            "按历史薄弱展区（见历史分区统计）安排值守，重点监控清单终端需在每个上报周期核对回执。")
    if decision == AP_CONDITIONAL and not conditions:
        conditions.append("限定夜间窗口小范围下发，保留回滚剧本待命，按监控清单逐终端核对。")
    if decision == AP_BLOCK:
        conditions.insert(0, "本次变更不予放行：上述阻断信号未消除前不得执行批量下发。")
    return conditions


def build_rationale(decision: str, s: dict[str, Any]) -> str:
    if decision == AP_BLOCK:
        return (
            f"多指标共振支持阻断：高风险展项 {s['high_risk_exhibit_count']} 个、"
            f"传播失败终端 {s['propagation_failed_count']} 台（通道缺失 {s['channel_missing_count']}、"
            f"上游未确认 {s['upstream_unconfirmed_count']}、超时 {s['confirm_timeout_count']}）、"
            f"历史同类未确认率 {s['history_unconfirmed_rate']:.1%}/照度偏离率 {s['history_deviation_rate']:.1%}、"
            f"回滚不可容忍差异 {s['rollback_intolerable_diff_count']} 处。任一单指标均不足以定论，"
            "但风险面、生效链、历史基线与回滚可恢复性同时越线。"
        )
    if decision == AP_CONDITIONAL:
        return (
            f"存在可管控信号：高风险展项 {s['high_risk_exhibit_count']} 个、"
            f"传播异常终端 {s['propagation_failed_count'] + s['unconfirmed_count'] + s['stale_count']} 台、"
            f"历史未确认率 {s['history_unconfirmed_rate']:.1%}、偏离率 {s['history_deviation_rate']:.1%}；"
            "满足附加监控与回滚条件后可带条件放行。"
        )
    return "全部关键指标平稳：终端确认完整、展项风险低、历史同类表现良好且回滚可恢复，建议放行。"
