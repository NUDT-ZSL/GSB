"""按逻辑时刻推进的终端配置传播状态机。

最终状态四选一：confirmed / unconfirmed / stale / propagation_failed。
传播失败三层原因（按判定优先级）：
1. FAIL_CHANNEL_MISSING        通道在下发时刻无有效实例（不存在/已停用）
2. FAIL_UPSTREAM_UNCONFIRMED   中继上游终端最终未确认
3. FAIL_CONFIRM_TIMEOUT        超过 上报周期×confirm_timeout_periods 的确认时限
"""

from __future__ import annotations

from typing import Any

from .physics import channel_active_at
from .rules import (
    RC_CONFIRMED,
    RC_PENDING,
    RC_STALE,
    REASON_LABELS,
    RS_CHANNEL_MISSING,
    RS_CONFIRM_TIMEOUT,
    RS_UPSTREAM_UNCONFIRMED,
    ST_CONFIRMED,
    ST_FAILED,
    ST_STALE,
    ST_UNCONFIRMED,
)

STATE_NOT_AFFECTED = "not_affected"
RC_NOT_AFFECTED = "NOT_AFFECTED_BY_CHANGE"


def build_obligations(data: dict[str, Any], impact: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """为每台终端构建本次变更的传播义务（期望确认的版本）。"""
    obligations: dict[str, list[dict[str, Any]]] = {t["terminal_id"]: [] for t in data["terminals"]["terminals"]}
    target_by_channel = {
        t["channel_id"]: t for t in data["change"]["targets"] if t.get("kind") == "channel"
    }
    for target in data["change"]["targets"]:
        if target["kind"] == "terminal":
            obligations.setdefault(target["terminal_id"], []).append({
                "channel_id": None,
                "expected_version": target["to_version"],
                "source": "terminal_target",
            })
    relay_version_by_channel: dict[str, dict[str, Any]] = {}
    for edge in data["topology"].get("channel_dependencies", []):
        if edge.get("to_version_after") is not None:
            relay_version_by_channel[edge["to_channel"]] = edge
    for term in data["terminals"]["terminals"]:
        tid = term["terminal_id"]
        for cid in term["subscribed_channels"]:
            if cid in target_by_channel:
                target = target_by_channel[cid]
                obligations[tid].append({
                    "channel_id": cid,
                    "expected_version": target["to_version"],
                    "source": "direct_channel_target",
                })
            elif cid in relay_version_by_channel:
                edge = relay_version_by_channel[cid]
                obligations[tid].append({
                    "channel_id": cid,
                    "expected_version": edge["to_version_after"],
                    "source": "downstream_channel_relay",
                    "via_channel": edge["from_channel"],
                })
    return obligations


def topological_terminal_order(data: dict[str, Any]) -> list[str]:
    ids = [t["terminal_id"] for t in data["terminals"]["terminals"]]
    graph = {tid: [] for tid in ids}
    indegree = {tid: 0 for tid in ids}
    for link in data["topology"].get("terminal_links", []):
        src, dst = link["from_terminal"], link["to_terminal"]
        if src in graph and dst in graph and dst not in graph[src]:
            graph[src].append(dst)
            indegree[dst] += 1
    ready = sorted(tid for tid in ids if indegree[tid] == 0)
    order: list[str] = []
    while ready:
        node = ready.pop(0)
        order.append(node)
        for nxt in sorted(graph[node]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
        ready.sort()
    if len(order) != len(ids):  # 环已在装载阶段拦截，此处兜底
        order = ids
    return order


def _terminal_events(data: dict[str, Any], tid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    confirms: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    for event in data["events"]["events"]:
        if event.get("terminal_id") != tid:
            continue
        if event["type"] == "terminal_confirm" and event.get("phase", "forward") == "forward":
            confirms.append(event)
        elif event["type"] == "terminal_status":
            reports.append(event)
        elif event["type"] == "terminal_confirm" and event.get("phase") == "forward":
            confirms.append(event)
    confirms.sort(key=lambda e: e["time"])
    reports.sort(key=lambda e: e["time"])
    return confirms, reports


def evaluate_terminal_states(data: dict[str, Any], impact: dict[str, Any], idx: dict[str, Any]) -> list[dict[str, Any]]:
    policy = data["change"]["policy"]
    risk_policy = policy  # noqa: F841 (policy 整体传入)
    horizon = int(policy["state_horizon_tick"])
    timeout_periods = float(policy["confirm_timeout_periods"])
    stale_periods = float(policy["stale_after_periods"])
    issued_at = int(data["change"]["issued_at_tick"])
    obligations = build_obligations(data, impact)
    channels_by_id = idx["channels_by_id"]

    incoming_links: dict[str, list[str]] = {t["terminal_id"]: [] for t in data["terminals"]["terminals"]}
    for link in data["topology"].get("terminal_links", []):
        incoming_links.setdefault(link["to_terminal"], []).append(link["from_terminal"])

    state_by_terminal: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []

    for tid in topological_terminal_order(data):
        term = idx["terminals_by_id"][tid]
        period = int(term["report_period_ticks"])
        deadline = issued_at + int(timeout_periods * period)
        term_obligations = obligations.get(tid, [])
        confirms, reports = _terminal_events(data, tid)
        confirms_up_to_h = [e for e in confirms if int(e["time"]) <= horizon]
        report_times = [int(e["time"]) for e in reports if int(e["time"]) <= horizon]
        report_times.extend(int(e["time"]) for e in confirms_up_to_h)
        last_report_tick = max(report_times) if report_times else None
        freshness_tick = last_report_tick if last_report_tick is not None else issued_at

        transition_log: list[dict[str, Any]] = []
        row: dict[str, Any] = {
            "terminal_id": tid,
            "name": term.get("name", tid),
            "zone": term["zone"],
            "role": term.get("role", "lamp"),
            "report_period_ticks": period,
            "subscribed_channels": list(term["subscribed_channels"]),
            "deadline_tick": deadline,
            "horizon_tick": horizon,
            "last_report_tick": last_report_tick,
            "obligations": [],
            "transition_log": transition_log,
        }

        if not term_obligations:
            row.update({
                "state": STATE_NOT_AFFECTED,
                "reason_code": RC_NOT_AFFECTED,
                "reason_text": REASON_LABELS.get(RC_NOT_AFFECTED, "不在本次变更影响范围内"),
                "decision_tick": issued_at,
                "confirmation_tick": None,
                "checks": {"channel_resolved": True, "upstream_confirmed": True, "within_window": True},
            })
            state_by_terminal[tid] = row
            rows.append(row)
            continue

        # 逐层评估每条义务
        obligation_results: list[dict[str, Any]] = []
        missing_channel = False
        for obl in term_obligations:
            cid = obl["channel_id"]
            channel = channels_by_id.get(cid) if cid else None
            channel_ok = True if channel is None else channel_active_at(channel, issued_at)
            result = {**obl, "channel_resolved": channel_ok, "confirmation_tick": None, "matched": False}
            if not channel_ok:
                missing_channel = True
                result["status"] = RS_CHANNEL_MISSING
                obligation_results.append(result)
                continue
            matched_event = None
            for event in confirms_up_to_h:
                if event.get("result") != "applied":
                    continue
                if event.get("config_version") != obl["expected_version"]:
                    continue
                event_channel = event.get("channel_id")
                if cid is None:
                    if event_channel is not None:
                        continue
                elif event_channel != cid:
                    continue
                matched_event = event
                break
            if matched_event is not None and int(matched_event["time"]) <= deadline:
                result["status"] = ST_CONFIRMED
                result["confirmation_tick"] = int(matched_event["time"])
                result["matched"] = True
            elif matched_event is not None:
                result["status"] = RS_CONFIRM_TIMEOUT
                result["late_confirmation_tick"] = int(matched_event["time"])
            else:
                result["status"] = "pending"
            obligation_results.append(result)
        row["obligations"] = obligation_results

        upstream_ids = incoming_links.get(tid, [])
        upstream_states = {u: state_by_terminal.get(u, {}).get("state") for u in upstream_ids}
        upstream_blocking = [
            u for u in upstream_ids
            if state_by_terminal.get(u, {}).get("state") in (ST_FAILED, ST_UNCONFIRMED)
        ]
        upstream_ok = not upstream_blocking
        row["checks"] = {
            "channel_resolved": not missing_channel,
            "upstream_confirmed": upstream_ok,
            "upstream_states": upstream_states,
            "within_confirm_window_at_horizon": horizon < deadline,
        }

        confirmed_obls = [o for o in obligation_results if o["status"] == ST_CONFIRMED]
        missing_obls = [o for o in obligation_results if o["status"] == RS_CHANNEL_MISSING]
        timeout_obls = [o for o in obligation_results if o["status"] == RS_CONFIRM_TIMEOUT]
        pending_obls = [o for o in obligation_results if o["status"] == "pending"]

        state: str
        reason: str
        decision_tick: int
        confirmation_tick = None

        transition_log.append({
            "tick": issued_at, "from": "not_dispatched", "to": "pending",
            "note": f"变更下发，生成 {len(term_obligations)} 条传播义务，确认时限 {deadline}",
        })

        if missing_obls:
            state, reason, decision_tick = ST_FAILED, RS_CHANNEL_MISSING, issued_at
            transition_log.append({"tick": issued_at, "from": "pending", "to": ST_FAILED,
                                   "reason": RS_CHANNEL_MISSING,
                                   "note": "目标通道在下发时刻无有效实例（不存在或已停用）"})
        elif len(confirmed_obls) == len(obligation_results):
            confirmation_tick = min(int(o["confirmation_tick"]) for o in confirmed_obls)
            transition_log.append({"tick": confirmation_tick, "from": "pending", "to": ST_CONFIRMED,
                                    "note": "全部义务收到时限内 applied 确认"})
            stale_window = stale_periods * period
            if horizon - freshness_tick > stale_window:
                decision_tick = min(int(freshness_tick + stale_window), horizon)
                state, reason = ST_STALE, RC_STALE
                transition_log.append({
                    "tick": decision_tick, "from": ST_CONFIRMED, "to": ST_STALE, "reason": RC_STALE,
                    "note": f"最近回报 {freshness_tick}，超过过期窗 {int(stale_window)}",
                })
            else:
                state, reason, decision_tick = ST_CONFIRMED, RC_CONFIRMED, confirmation_tick
        elif horizon < deadline and pending_obls and not timeout_obls:
            state, reason, decision_tick = ST_UNCONFIRMED, RC_PENDING, horizon
            transition_log.append({"tick": horizon, "from": "pending", "to": ST_UNCONFIRMED,
                                   "reason": RC_PENDING,
                                   "note": f"评估时刻 {horizon} 早于确认时限 {deadline}，仍在等待回报"})
        else:
            # 时限已到且未全部确认：先判上游层，再判超时层
            if upstream_blocking:
                state, reason, decision_tick = ST_FAILED, RS_UPSTREAM_UNCONFIRMED, deadline
                transition_log.append({
                    "tick": deadline, "from": "pending", "to": ST_FAILED,
                    "reason": RS_UPSTREAM_UNCONFIRMED,
                    "note": f"上游中继终端 {upstream_blocking} 未处于已确认状态",
                })
            else:
                state, reason, decision_tick = ST_FAILED, RS_CONFIRM_TIMEOUT, deadline
                late = [o.get("late_confirmation_tick") for o in obligation_results if o.get("late_confirmation_tick")]
                note = "确认时限到达仍无匹配 applied 确认"
                if late:
                    note += f"；迟到确认时刻 {min(late)} 晚于时限，不改变判定"
                transition_log.append({"tick": deadline, "from": "pending", "to": ST_FAILED,
                                       "reason": RS_CONFIRM_TIMEOUT, "note": note})

        row.update({
            "state": state,
            "reason_code": reason,
            "reason_text": REASON_LABELS.get(reason, reason),
            "decision_tick": decision_tick,
            "confirmation_tick": confirmation_tick,
        })
        state_by_terminal[tid] = row
        rows.append(row)

    return rows


def terminal_state_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {ST_CONFIRMED: 0, ST_UNCONFIRMED: 0, ST_STALE: 0, ST_FAILED: 0,
              STATE_NOT_AFFECTED: 0}
    reasons: dict[str, int] = {}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
        reasons[row["reason_code"]] = reasons.get(row["reason_code"], 0) + 1
    return {"state_counts": counts, "reason_counts": reasons}
