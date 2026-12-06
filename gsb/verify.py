"""验收核对：内嵌真值核对健康态切换与归因，独立参考实现比对端到端判定。"""
from __future__ import annotations

from typing import Any

from gsb.health import INTERRUPTED, DEGRADED, PROBE_DEAD


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: Any) -> bool:
    checks.append({"check": name, "passed": bool(ok), "detail": detail})
    return bool(ok)


def verify(cfg: dict[str, Any], loaded: dict[str, Any], health: dict[str, Any],
           propagation: dict[str, Any], attribution: dict[str, Any],
           reference: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    series = health["health_series"]
    n_windows = int(cfg["window"]["n_windows"])
    tolerance = int(cfg["thresholds"]["interrupt_enter_streak"])
    gt = cfg["ground_truth"]

    # 1) 内嵌中断真值：候选清单须覆盖该（网段,跳），起始切换在容差内
    for outage in gt["outages"]:
        pids = [p["probe_id"] for p in cfg["probes"] if p["subnet"] == outage["subnet"]]
        matched = [c for c in attribution["outage_candidates"]
                   if c["subnet"] == outage["subnet"] and c["hop"] == outage["hop"]
                   and c["category"] == outage["kind"]]
        start_ok = any(abs(c["start_window"] - outage["start_window"]) <= tolerance for c in matched)
        recover_ok = any(abs(c["end_window"] - outage["end_window"]) <= 1 for c in matched)
        per_probe_states = {pid: series[pid][outage["hop"]][outage["start_window"] + 1]["state"]
                            for pid in pids}
        _check(checks, f"truth outage {outage['subnet']} hop{outage['hop']} 候选存在",
               bool(matched), {"candidates": matched})
        _check(checks, f"truth outage {outage['subnet']} hop{outage['hop']} 切换时刻容差",
               start_ok and recover_ok,
               {"expected_start": outage["start_window"],
                "actual_starts": [c["start_window"] for c in matched],
                "tolerance_windows": tolerance,
                "per_probe_state_at_start+1": per_probe_states})

    # 2) 内嵌降级真值
    for deg in gt["degradations"]:
        matched = [c for c in attribution["degradation_candidates"]
                   if c["subnet"] == deg["subnet"] and c["hop"] == deg["hop"]]
        window_mid = (deg["start_window"] + deg["end_window"]) // 2
        pids = [p["probe_id"] for p in cfg["probes"] if p["subnet"] == deg["subnet"]]
        mid_states = {pid: series[pid][deg["hop"]][window_mid]["state"] for pid in pids}
        _check(checks, f"truth degradation {deg['subnet']} hop{deg['hop']}",
               bool(matched) and all(s in (DEGRADED, INTERRUPTED) for s in mid_states.values()),
               {"candidates": matched, "mid_window": window_mid, "states": mid_states})

    # 3) 探针失联真值：探针侧异常 + 区间对齐
    for lost in gt["probe_loss"]:
        matched = [a for a in attribution["probe_anomalies"]
                   if a["probe_id"] == lost["probe_id"] and a["category"] == "probe_anomaly"]
        aligned = any(a["start_window"] == lost["start_window"]
                      and a["end_window"] == lost["end_window"] for a in matched)
        dead_states = [series[lost["probe_id"]][hop][lost["start_window"]]["state"]
                       for hop in next(p for p in cfg["probes"]
                                       if p["probe_id"] == lost["probe_id"])["path"]]
        _check(checks, f"truth probe loss {lost['probe_id']}",
               bool(matched) and aligned and all(s == PROBE_DEAD for s in dead_states),
               {"anomalies": matched, "dead_states": dead_states})

    # 4) 设备静默真值：处置类别与期望原因一致
    device_map = {d["device_id"]: d for d in attribution["affected_devices"]}
    for dev in gt["device_silence"]:
        if dev["expected_cause"] == "none":
            _check(checks, f"truth device {dev['device_id']} 不应判停滞",
                   dev["device_id"] not in device_map,
                   {"present": dev["device_id"] in device_map})
            continue
        actual = device_map.get(dev["device_id"])
        if dev["expected_cause"] == "link":
            ok = actual is not None and actual["disposition"] == "link_caused"
        else:
            ok = actual is not None and actual["disposition"] == "device_side_suspect"
        _check(checks, f"truth device {dev['device_id']} 归因 {dev['expected_cause']}",
               ok, {"actual": actual})

    # 5) 独立参考实现逐窗口比对端到端判定
    ref_index = {(r["probe_id"], r["window"]): r for r in reference["reference_end_to_end"]}
    mismatches: list[dict[str, Any]] = []
    for row in propagation["end_to_end_table"]:
        ref = ref_index[(row["probe_id"], row["window"])]
        if row["end_to_end_state"] != ref["end_to_end_state"] or row["boundary_hop"] != ref["boundary_hop"]:
            mismatches.append({"probe_id": row["probe_id"], "window": row["window"],
                               "main": {"state": row["end_to_end_state"],
                                        "boundary_hop": row["boundary_hop"]},
                               "reference": {"state": ref["end_to_end_state"],
                                             "boundary_hop": ref["boundary_hop"]}})
    _check(checks, "参考实现端到端判定逐窗口一致", not mismatches,
           {"mismatch_count": len(mismatches), "mismatches": mismatches[:10],
            "compared_windows": len(propagation["end_to_end_table"])})

    # 参考实现逐跳健康态比对
    hop_mismatches: list[dict[str, Any]] = []
    for pid, hops in reference["reference_health"].items():
        for hop, states in hops.items():
            for window, ref_state in enumerate(states):
                main_state = series[pid][hop][window]["state"]
                if main_state != ref_state:
                    hop_mismatches.append({"probe_id": pid, "hop": hop, "window": window,
                                           "main": main_state, "reference": ref_state})
    _check(checks, "参考实现逐跳健康态逐窗口一致", not hop_mismatches,
           {"mismatch_count": len(hop_mismatches), "mismatches": hop_mismatches[:10]})

    # 6) 装载错误核对：注入的脏记录全部被拦截且带字段路径/行位
    caught_keys = {(e["file"], e["line_no"]) for e in loaded["load_errors"]}
    injected_rows = [{"key": f"{e['file']}#L{e['line_no']}", "kind": e["kind"]}
                     for e in manifest["injected_errors"]]
    missing = [row for row in injected_rows
               if (row["key"].split("#L")[0], int(row["key"].split("#L")[1])) not in caught_keys]
    injected = {row["key"]: row["kind"] for row in injected_rows}
    shape_ok = all(e.get("field_path") and isinstance(e.get("line_no"), int)
                   for e in loaded["load_errors"])
    _check(checks, "注入脏记录全部被结构化拦截", not missing and shape_ok,
            {"injected": injected, "caught_count": len(caught_keys), "missing": missing,
            "error_codes": sorted({e["code"] for e in loaded["load_errors"]})})
    _check(checks, "错误记录未进入健康判定",
           loaded["stats"]["valid_sample_records"] > 0 and len(missing) == 0,
           loaded["stats"])

    # 7) 矛盾采样：A 段 hop3 中断窗口内 hop4 存在偶发应答证据
    contradiction_windows = sorted({r["window"] for r in propagation["contradictions"]
                                    if r["probe_id"].startswith("probe-A")
                                    and r["boundary_hop"] == 3})
    outage_a3 = next(o for o in gt["outages"] if o["subnet"] == "10.10.0.0/16" and o["hop"] == 3)
    inside = [w for w in contradiction_windows
              if outage_a3["start_window"] <= w <= outage_a3["end_window"]]
    _check(checks, "上游中断下游偶答的矛盾分界证据存在", bool(inside),
           {"boundary_hop": 3, "contradiction_windows_inside_outage": inside})

    passed = all(c["passed"] for c in checks)
    return {
        "passed": passed,
        "total_checks": len(checks),
        "passed_checks": sum(1 for c in checks if c["passed"]),
        "failed_checks": sum(1 for c in checks if not c["passed"]),
        "checks": checks,
    }
