"""独立参考推演（oracle）：直接从输入 JSON 用直白实现重算关键真值。

本模块不调用 kernel 的 states/risk/rollback/history 实现，
仅共享 JSON 数据与题目既定公式，用于生成 ground_truth.json 与验收比对。
"""

from __future__ import annotations

from typing import Any


def _risk_formula(max_dev: float, duration: float, rp: dict[str, Any]) -> tuple[float, str]:
    amp = min(1.0, max_dev / float(rp["amplitude_full_scale"])) * 50.0
    dur = min(1.0, duration / float(rp["duration_full_ticks"])) * 50.0
    score = round(amp + dur, 6)
    if score >= float(rp["high_score"]):
        level = "high"
    elif score >= float(rp["medium_score"]):
        level = "medium"
    else:
        level = "low"
    return score, level


def compute_risk_truth(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rp = data["change"]["policy"]["risk"]
    breach = float(rp["breach_ratio"])
    design = {e["exhibit_id"]: float(e["design_lux"]) for e in data["exhibits"]["exhibits"]}
    by_ex: dict[str, list[dict[str, Any]]] = {}
    for ev in data["events"]["events"]:
        if ev["type"] == "exhibit_measurement":
            by_ex.setdefault(ev["exhibit_id"], []).append(ev)
    out: dict[str, dict[str, Any]] = {}
    for eid, events in by_ex.items():
        events = sorted(events, key=lambda e: e["time"])
        ds = design[eid]
        devs = [(float(e["lux"]) - ds) / ds for e in events]
        max_dev = max(abs(d) for d in devs)
        times = [e["time"] for e in events]
        interval = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 600.0
        count = 0
        duration = 0.0
        run = 0
        for i, d in enumerate(devs):
            if abs(d) > breach:
                run += 1
                count += 1
            else:
                if run:
                    duration += run * interval
                    run = 0
        if run:
            duration += run * interval
        score, level = _risk_formula(max_dev, duration, rp)
        out[eid] = {
            "risk_level": level,
            "risk_score": score,
            "max_abs_rel_deviation": round(max_dev, 6),
            "breach_sample_count": count,
            "breach_duration_ticks": int(round(duration)),
        }
    return out


def _ratio_index(data: dict[str, Any]) -> dict[tuple[str, str], float]:
    idx: dict[tuple[str, str], float] = {}
    for c in data["channels"]["channels"]:
        idx[(c["channel_id"], c["baseline_version"])] = 1.0
    for t in data["change"]["targets"]:
        if t["kind"] == "channel":
            idx[(t["channel_id"], t["from_version"])] = 1.0
            idx[(t["channel_id"], t["to_version"])] = float(t["level_ratio"])
    for e in data["topology"].get("channel_dependencies", []):
        if e.get("to_version_after"):
            idx[(e["to_channel"], e["to_version_after"])] = float(e.get("level_ratio_after", 1.0))
    return idx


def compute_rollback_truth(data: dict[str, Any]) -> dict[str, Any]:
    rb = data["change"]["policy"]["rollback"]
    timeout = int(rb["confirm_timeout_ticks"])
    horizon = int(rb["horizon_tick"])
    state_horizon = int(data["change"]["policy"]["state_horizon_tick"])
    tol = float(rb["tolerance_ratio"])
    ridx = _ratio_index(data)
    base_lux = {b["exhibit_id"]: float(b["baseline_lux"]) for b in data["baseline"]["exhibits"]}

    # 初始（前向推演结束时）生效版本：取最后一条时限内前向 applied 确认，
    # 无确认则为通道基准版本。回滚失败的绑定保持该版本（可能停留在新档 → 残留）。
    final_version: dict[tuple[str, str], str] = {}
    for dep in data["topology"]["exhibit_dependencies"]:
        key = (dep["terminal_id"], dep["channel_id"])
        if key not in final_version:
            ch = next(c for c in data["channels"]["channels"] if c["channel_id"] == dep["channel_id"])
            current = ch["baseline_version"]
            best_t = -1
            for ev in data["events"]["events"]:
                if (ev["type"] == "terminal_confirm" and ev.get("phase", "forward") == "forward"
                        and ev.get("terminal_id") == dep["terminal_id"]
                        and ev.get("channel_id") == dep["channel_id"]
                        and ev.get("result") == "applied" and int(ev["time"]) <= state_horizon
                        and int(ev["time"]) > best_t):
                    best_t = int(ev["time"])
                    current = ev.get("config_version")
            final_version[key] = current

    terminal_only_versions: dict[str, str] = {}

    failed_steps: list[str] = []
    for step in sorted(data["change"]["rollback_script"]["steps"], key=lambda s: int(s["step_no"])):
        step_failed = False
        for b in step["bindings"]:
            tid, cid, rv = b["terminal_id"], b.get("channel_id"), b["restore_version"]
            if cid is not None:
                ch = next(c for c in data["channels"]["channels"] if c["channel_id"] == cid)
                active = ch.get("active", True)
                retired = ch.get("retired_at_tick")
                if active is False and (retired is None or int(retired) <= int(step["at_tick"])):
                    step_failed = True
                    continue
            ok = None
            for ev in data["events"]["events"]:
                if ev["type"] == "terminal_confirm" and ev.get("phase") == "rollback":
                    if ev.get("terminal_id") == tid and ev.get("channel_id") == cid:
                        if ev.get("config_version") == rv and ev.get("result") == "applied":
                            if int(step["at_tick"]) <= int(ev["time"]) <= min(int(step["at_tick"]) + timeout, horizon):
                                ok = ev
                                break
            if ok is not None and cid is not None:
                final_version[(tid, cid)] = rv
            elif ok is not None and cid is None:
                terminal_only_versions[tid] = rv
            elif cid is not None:
                step_failed = True
        if step_failed:
            failed_steps.append(step["step_id"])

    rows: dict[str, dict[str, Any]] = {}
    first_nonzero = None
    first_intol = None
    for ex in data["exhibits"]["exhibits"]:
        eid = ex["exhibit_id"]
        diff_ratio = 0.0
        for dep in data["topology"]["exhibit_dependencies"]:
            if dep["exhibit_id"] != eid:
                continue
            key = (dep["terminal_id"], dep["channel_id"])
            ver = final_version.get(key)
            eff = ridx.get((dep["channel_id"], ver), 1.0)
            diff_ratio += float(dep["weight"]) * (eff - 1.0)
        diff_ratio = round(diff_ratio, 6)
        status = "intolerable" if abs(diff_ratio) > tol else "within_tolerance"
        rows[eid] = {"diff_ratio": diff_ratio, "tolerance_status": status}
        if abs(diff_ratio) > 1e-9 and first_nonzero is None:
            first_nonzero = eid
        if status == "intolerable" and first_intol is None:
            first_intol = eid
    return {"comparison": rows, "first_difference": first_nonzero,
            "first_intolerable": first_intol, "failed_steps": failed_steps}


def compute_terminal_truth(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """独立状态机重算（用于与生成器脚本真值互相印证）。"""
    pol = data["change"]["policy"]
    H = int(pol["state_horizon_tick"])
    tper = float(pol["confirm_timeout_periods"])
    sper = float(pol["stale_after_periods"])
    I = int(data["change"]["issued_at_tick"])
    terms = data["terminals"]["terminals"]
    chans = {c["channel_id"]: c for c in data["channels"]["channels"]}

    obligations: dict[str, list[dict[str, Any]]] = {t["terminal_id"]: [] for t in terms}
    for t in data["change"]["targets"]:
        if t["kind"] == "terminal":
            obligations[t["terminal_id"]].append({"cid": None, "ver": t["to_version"]})
        else:
            for sub in data["subscriptions"]["edges"]:
                if sub["channel_id"] == t["channel_id"]:
                    obligations[sub["terminal_id"]].append({"cid": t["channel_id"], "ver": t["to_version"]})
    for e in data["topology"].get("channel_dependencies", []):
        if e.get("to_version_after"):
            for sub in data["subscriptions"]["edges"]:
                if sub["channel_id"] == e["to_channel"]:
                    obligations[sub["terminal_id"]].append({"cid": e["to_channel"], "ver": e["to_version_after"]})

    links: dict[str, list[str]] = {t["terminal_id"]: [] for t in terms}
    for l in data["topology"].get("terminal_links", []):
        links[l["to_terminal"]].append(l["from_terminal"])

    order = [t["terminal_id"] for t in terms]  # 样本拓扑顺序与脚本一致；oracle 不依赖跨终端顺序的场景外
    result: dict[str, dict[str, Any]] = {}
    states: dict[str, str] = {}
    for tid in order:
        term = next(t for t in terms if t["terminal_id"] == tid)
        period = int(term["report_period_ticks"])
        deadline = I + int(tper * period)
        obs = obligations[tid]
        confs = [e for e in data["events"]["events"]
                 if e["type"] == "terminal_confirm" and e.get("terminal_id") == tid
                 and e.get("phase", "forward") == "forward" and int(e["time"]) <= H]
        reports = [e for e in data["events"]["events"]
                   if e["type"] == "terminal_status" and e.get("terminal_id") == tid and int(e["time"]) <= H]
        last_report = max([int(e["time"]) for e in reports] + [int(e["time"]) for e in confs] + [I])
        if not obs:
            result[tid] = {"state": "not_affected", "reason_code": "NOT_AFFECTED_BY_CHANGE", "decision_tick": I}
            states[tid] = "not_affected"
            continue
        missing = False
        confirmed_all = True
        first_confirm = None
        pending = False
        for o in obs:
            c = chans.get(o["cid"]) if o["cid"] else None
            if c is not None and c.get("active", True) is False:
                retired = c.get("retired_at_tick")
                if retired is None or int(retired) <= I:
                    missing = True
                    confirmed_all = False
                    continue
            match = [e for e in confs if e.get("result") == "applied"
                     and e.get("config_version") == o["ver"] and e.get("channel_id") == o["cid"]
                     and int(e["time"]) <= deadline]
            if match:
                ct = min(int(e["time"]) for e in match)
                first_confirm = ct if first_confirm is None else min(first_confirm, ct)
            else:
                confirmed_all = False
                if H < deadline:
                    pending = True
        if missing:
            result[tid] = {"state": "propagation_failed", "reason_code": "FAIL_CHANNEL_MISSING", "decision_tick": I}
        elif confirmed_all:
            window = sper * period
            if H - last_report > window:
                result[tid] = {"state": "stale", "reason_code": "STALE_REPORT_EXPIRED",
                                "decision_tick": min(int(last_report + window), H)}
            else:
                result[tid] = {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": first_confirm}
        elif H < deadline and pending:
            result[tid] = {"state": "unconfirmed", "reason_code": "PENDING_CONFIRM", "decision_tick": H}
        else:
            blocking = [u for u in links[tid] if states.get(u) in ("propagation_failed", "unconfirmed")]
            if blocking:
                result[tid] = {"state": "propagation_failed", "reason_code": "FAIL_UPSTREAM_UNCONFIRMED",
                                "decision_tick": deadline}
            else:
                result[tid] = {"state": "propagation_failed", "reason_code": "FAIL_CONFIRM_TIMEOUT",
                                "decision_tick": deadline}
        states[tid] = result[tid]["state"]
    return result


def compute_approval_truth(data: dict[str, Any], risk_truth: dict[str, dict[str, Any]],
                           rollback_truth: dict[str, Any], terminal_truth: dict[str, dict[str, Any]],
                           history_stats: dict[str, Any]) -> str:
    p = data["change"]["policy"]["approval"]
    high = sum(1 for r in risk_truth.values() if r["risk_level"] == "high")
    failed = [t for t in terminal_truth.values() if t["state"] == "propagation_failed"]
    missing = sum(1 for t in failed if t["reason_code"] == "FAIL_CHANNEL_MISSING")
    intolerable = sum(1 for r in rollback_truth["comparison"].values() if r["tolerance_status"] == "intolerable")
    pooled = history_stats["pooled"]
    block = (
        missing >= 1
        or high >= int(p["high_risk_block_count"])
        or intolerable >= int(p["rollback_intolerable_block"])
        or (pooled["unconfirmed_rate"] >= float(p["hist_nonconfirm_high"])
            and pooled["illuminance_deviation_rate"] >= float(p["hist_dev_high"])
            and (bool(failed) or high > 0))
    )
    if block:
        return "block"
    cond = (
        high >= int(p["high_risk_conditional_count"])
        or any(t["state"] in ("propagation_failed", "unconfirmed", "stale") for t in terminal_truth.values())
        or pooled["unconfirmed_rate"] >= float(p["hist_elevated_nonconfirm"])
        or pooled["illuminance_deviation_rate"] >= float(p["hist_elevated_dev"])
        or bool(rollback_truth["failed_steps"])
    )
    return "conditional_approve" if cond else "approve"
