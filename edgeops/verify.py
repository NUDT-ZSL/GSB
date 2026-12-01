"""逐窗口回放验证与人工边界样本核对（业务要求 3/8 与验收）。"""
from __future__ import annotations

import filecmp
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .engine import evaluate_candidate, run_pipeline
from .model import R_CAPABILITY, R_CAPACITY, R_WINDOW, transfer_ticks, service_contains
from .catalog import build_catalog
from .store import load_dataset, read_json
from .generate import generate_dataset

CLI_ROOT = Path(__file__).resolve().parent.parent


def _check(checks: list[dict[str, Any]], check_id: str, name: str, passed: bool, detail: Any = "") -> bool:
    checks.append({"id": check_id, "name": name, "passed": bool(passed), "detail": detail})
    return bool(passed)


def verify_plan(catalog: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """独立从 catalog + plan 回放全部合法性不变量。"""
    checks: list[dict[str, Any]] = []
    packages = {p["package_id"]: p for p in catalog["packages"]}
    terminals = {t["terminal_id"]: t for t in catalog["terminals"]}
    stations = {s["station_id"]: s for s in catalog["stations"]}
    events = {e["event_id"]: e for e in catalog["events"]}
    decisions = {d["package_id"]: d for d in plan["package_decisions"]}
    assignments = [d["assignment"] for d in plan["package_decisions"] if d.get("assignment")]

    # 1) 不重复排程、引用完整
    assigned_ids = [a["package_id"] for a in assignments]
    _check(checks, "unique_schedule", "每个包至多排程一次且无重复排程",
           len(assigned_ids) == len(set(assigned_ids)) == plan["summary"]["packages_scheduled"],
           {"assigned": len(assigned_ids), "unique": len(set(assigned_ids))})
    ref_ok = True
    ref_detail = []
    for a in assignments:
        if a["package_id"] not in packages:
            ref_ok = False; ref_detail.append(f"{a['package_id']} 包不存在")
        if a["station_id"] not in stations:
            ref_ok = False; ref_detail.append(f"{a['package_id']} 站点不存在")
        if a["event_id"] not in events:
            ref_ok = False; ref_detail.append(f"{a['package_id']} 事件不存在")
        pkg = packages.get(a["package_id"])
        ev = events.get(a["event_id"])
        if pkg and ev and pkg["terminal_id"] != ev["terminal_id"]:
            ref_ok = False; ref_detail.append(f"{a['package_id']} 包终端与事件终端不一致")
        if pkg and pkg["terminal_id"] != a["terminal_id"]:
            ref_ok = False; ref_detail.append(f"{a['package_id']} assignment 终端字段不一致")
    _check(checks, "references", "排程引用的包/终端/站点/事件均存在且归属一致", ref_ok, ref_detail)

    # 2) 逐窗口回放链路接收顺序与窗口边界
    by_event: dict[str, list[dict[str, Any]]] = {}
    for a in assignments:
        by_event.setdefault(a["event_id"], []).append(a)
    link_ok = True
    link_detail: list[str] = []
    for event_id, rows in by_event.items():
        ev = events[event_id]
        ordered = sorted(rows, key=lambda a: (a["receive"]["start"], a["receive"]["end"], a["package_id"]))
        cursor = ev["online_at"]
        total_ticks = 0
        for a in ordered:
            recv = a["receive"]
            pkg = packages[a["package_id"]]
            expected_ticks = transfer_ticks(pkg["size"], ev["link_rate"])
            if recv["ticks"] != expected_ticks:
                link_ok = False
                link_detail.append(f"{a['package_id']} 接收时长 {recv['ticks']} != 公式 {expected_ticks}")
            if recv["start"] < ev["online_at"]:
                link_ok = False; link_detail.append(f"{a['package_id']} 接收早于窗口开始")
            if recv["end"] > ev["window_end"]:
                link_ok = False; link_detail.append(f"{a['package_id']} 接收 {recv['end']} 超出窗口 {ev['window_end']}")
            if recv["start"] < cursor:
                link_ok = False
                link_detail.append(f"事件 {event_id} 接收区间重叠：{a['package_id']} start {recv['start']} < 上一结束 {cursor}")
            cursor = recv["end"]
            total_ticks += recv["ticks"]
        if total_ticks > ev["window_len"]:
            link_ok = False; link_detail.append(f"事件 {event_id} 累计接收 {total_ticks} > 窗口 {ev['window_len']}")
    _check(checks, "link_replay", "逐窗口回放：接收串行、不重叠、不越窗、时长符合速率公式", link_ok, link_detail[:20])

    # 3) 终端电量累计
    batt_ok = True
    batt_detail: list[str] = []
    batt_used: dict[str, int] = {}
    for a in assignments:
        batt_used[a["terminal_id"]] = batt_used.get(a["terminal_id"], 0) + int(a["battery_energy"])
    for tid, used in batt_used.items():
        if used > terminals[tid]["battery"]:
            batt_ok = False; batt_detail.append(f"终端 {tid} 耗电 {used} > 电量 {terminals[tid]['battery']}")
    for ta in plan["terminal_accounts"]:
        if ta["battery_used"] != batt_used.get(ta["terminal_id"], 0):
            batt_ok = False; batt_detail.append(f"终端 {ta['terminal_id']} 账目电量不一致")
        if not ta["battery_within_limit"]:
            batt_ok = False
    _check(checks, "battery", "终端累计耗电不超过声明电量且账目一致", batt_ok, batt_detail)

    # 4) 站点存储上限与账目累加一致
    storage_ok = True
    storage_detail: list[str] = []
    reserved_by_station: dict[str, int] = {}
    count_by_station: dict[str, int] = {}
    tc_by_station: dict[str, int] = {}
    for a in assignments:
        sid = a["station_id"]
        reserved_by_station[sid] = reserved_by_station.get(sid, 0) + int(a["storage_reserved"])
        count_by_station[sid] = count_by_station.get(sid, 0) + 1
        tc_by_station[sid] = tc_by_station.get(sid, 0) + int(a["transcode"]["ticks"])
    for sid, station in stations.items():
        total = int(station["storage_used"]) + reserved_by_station.get(sid, 0)
        if total > int(station["storage_capacity"]):
            storage_ok = False
            storage_detail.append(f"站点 {sid} 累计存储 {total} > 上限 {station['storage_capacity']}")
    for account in plan["station_accounts"]:
        sid = account["station_id"]
        if account["storage_reserved_scheduled"] != reserved_by_station.get(sid, 0):
            storage_ok = False; storage_detail.append(f"站点 {sid} 预留存储账目不一致")
        if account["package_count"] != count_by_station.get(sid, 0):
            storage_ok = False; storage_detail.append(f"站点 {sid} 包数账目不一致")
        if account["transcode_unit_ticks_total"] != tc_by_station.get(sid, 0):
            storage_ok = False; storage_detail.append(f"站点 {sid} 转码工时账目不一致")
        expected_total = int(stations[sid]["storage_used"]) + account["storage_reserved_scheduled"]
        if account["storage_total_used"] != expected_total:
            storage_ok = False; storage_detail.append(f"站点 {sid} 累计存储字段不一致")
        if account["storage_remaining"] != int(stations[sid]["storage_capacity"]) - expected_total:
            storage_ok = False; storage_detail.append(f"站点 {sid} 剩余存储字段不一致")
        if not account["storage_within_limit"]:
            storage_ok = False
        for w in account["windows"]:
            w_rows = [a for a in assignments if a["station_id"] == sid and a["event_id"] == w["event_id"]]
            if w["package_count"] != len(w_rows):
                storage_ok = False; storage_detail.append(f"{sid}/{w['event_id']} 窗口包数不一致")
            if w["storage_reserved"] != sum(int(a["storage_reserved"]) for a in w_rows):
                storage_ok = False; storage_detail.append(f"{sid}/{w['event_id']} 窗口存储不一致")
            if w["transcode_unit_ticks"] != sum(int(a["transcode"]["ticks"]) for a in w_rows):
                storage_ok = False; storage_detail.append(f"{sid}/{w['event_id']} 窗口转码工时不一致")
    _check(checks, "storage_accounts", "逐站/逐窗口存储与工时按已排包累加一致且不超台账上限",
           storage_ok, storage_detail[:20])

    # 5) 转码单元串行、释放顺序、截止、服务时段、单元数
    tc_ok = True
    tc_detail: list[str] = []
    units: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for a in assignments:
        tc = a["transcode"]
        units.setdefault((a["station_id"], int(tc["unit"])), []).append(a)
        pkg = packages[a["package_id"]]
        station = stations[a["station_id"]]
        if int(tc["unit"]) >= int(station["transcode_units"]):
            tc_ok = False; tc_detail.append(f"{a['package_id']} 使用了不存在的转码单元 {tc['unit']}")
        if tc["ticks"] != int(pkg["transcode_ticks"]):
            tc_ok = False; tc_detail.append(f"{a['package_id']} 转码时长与声明不一致")
        if tc["start"] < a["receive"]["end"]:
            tc_ok = False; tc_detail.append(f"{a['package_id']} 转码早于接收完成")
        if tc["end"] > int(pkg["deadline"]):
            tc_ok = False; tc_detail.append(f"{a['package_id']} 转码完成 {tc['end']} 晚于截止 {pkg['deadline']}")
        if not service_contains(station["service_windows"], tc["start"], tc["end"]):
            tc_ok = False; tc_detail.append(f"{a['package_id']} 转码区间 {tc['start']}~{tc['end']} 不在服务时段")
    for (sid, unit), rows in units.items():
        rows_sorted = sorted(rows, key=lambda a: (a["transcode"]["start"], a["transcode"]["end"]))
        prev_end = -10**18
        for a in rows_sorted:
            if a["transcode"]["start"] < prev_end:
                tc_ok = False
                tc_detail.append(f"站点 {sid} 单元 {unit} 转码重叠：{a['package_id']}")
            prev_end = a["transcode"]["end"]
    _check(checks, "transcode_serial", "转码按单元串行不重叠、满足释放/截止/服务时段/单元数量约束",
           tc_ok, tc_detail[:20])

    # 5b) 站点级峰值并行度不得超过台账转码单元数
    peak_ok = True
    peak_detail: list[str] = []
    intervals_by_station: dict[str, list[tuple[int, int]]] = {}
    for a in assignments:
        tc = a["transcode"]
        intervals_by_station.setdefault(a["station_id"], []).append((tc["start"], tc["end"]))
    for sid, intervals in intervals_by_station.items():
        sweep: list[tuple[int, int]] = []
        for start, end in intervals:
            sweep.append((start, 1))
            sweep.append((end, -1))
        sweep.sort(key=lambda x: (x[0], x[1]))
        current = peak = 0
        for _, delta in sweep:
            current += delta
            peak = max(peak, current)
        if peak > int(stations[sid]["transcode_units"]):
            peak_ok = False
            peak_detail.append(f"站点 {sid} 峰值并行 {peak} > 单元数 {stations[sid]['transcode_units']}")
    _check(checks, "transcode_peak_within_units", "站点转码峰值并行度不超过台账转码单元数量",
           peak_ok, peak_detail)

    # 6) 每个已排包的匹配站点确实满足全部声明需求（重算候选评估）
    cap_ok = True
    cap_detail: list[str] = []
    for a in assignments:
        pkg = packages[a["package_id"]]
        term = terminals[a["terminal_id"]]
        station = stations[a["station_id"]]
        event = events[a["event_id"]]
        eva = evaluate_candidate(pkg, term, station, event)
        if not eva["viable"]:
            cap_ok = False
            cap_detail.append(f"{a['package_id']} -> {a['station_id']}@{a['event_id']} 重算不可行："
                              f"{[b['code'] for b in eva['blockers']]}")
    _check(checks, "match_satisfies_requirements", "每个已排包的站点/窗口重算满足编解码/暂存/电量/窗口/截止",
           cap_ok, cap_detail[:20])

    # 7) 回退记录与排程一致
    fb_ok = True
    fb_detail: list[str] = []
    fb_pkgs = set()
    for fb in plan["fallbacks"]:
        fb_pkgs.add(fb["package_id"])
        a = next((x for x in assignments if x["package_id"] == fb["package_id"]), None)
        if a is None:
            fb_ok = False; fb_detail.append(f"回退 {fb['fallback_id']} 对应包未排程")
            continue
        if fb["selected"]["station_id"] != a["station_id"] or fb["selected"]["event_id"] != a["event_id"]:
            fb_ok = False; fb_detail.append(f"{fb['fallback_id']} 选中站点与实际排程不一致")
        if not fb["attempts"] or not fb["attempts"][0]["blocker_codes"]:
            fb_ok = False; fb_detail.append(f"{fb['fallback_id']} 缺少首选阻断理由")
        decision = decisions.get(fb["package_id"], {})
        if not decision.get("fallback"):
            fb_ok = False; fb_detail.append(f"{fb['fallback_id']} 决策中缺少回退记录")
    for pid, decision in decisions.items():
        if decision.get("fallback") and pid not in fb_pkgs:
            fb_ok = False; fb_detail.append(f"包 {pid} 决策含回退但 fallback 列表缺失")
    _check(checks, "fallback_integrity", "每次回退均有理由、尝试链与最终排程一致", fb_ok, fb_detail)

    # 8) 未匹配归集一致
    um_ok = True
    um_detail: list[str] = []
    unmatched_ids = {u["package_id"] for u in plan["unmatched"]}
    decision_unmatched = {pid for pid, d in decisions.items() if d["status"] == "unmatched"}
    if unmatched_ids != decision_unmatched:
        um_ok = False; um_detail.append(f"未匹配集合不一致：plan={sorted(unmatched_ids)} decisions={sorted(decision_unmatched)}")
    if unmatched_ids & set(assigned_ids):
        um_ok = False; um_detail.append("存在包同时出现在已排程与未匹配集合")
    valid_classes = {R_CAPABILITY, R_CAPACITY, R_WINDOW}
    for u in plan["unmatched"]:
        if u["primary_reason"] not in valid_classes:
            um_ok = False; um_detail.append(f"{u['package_id']} 首要原因非法")
        if not set(u["all_reasons"]) <= valid_classes or not u["all_reasons"]:
            um_ok = False; um_detail.append(f"{u['package_id']} 全部原因列表非法")
        if u["primary_reason"] not in u["all_reasons"]:
            um_ok = False; um_detail.append(f"{u['package_id']} 首要原因不在全部命中列表中")
        if not u.get("ops_note"):
            um_ok = False; um_detail.append(f"{u['package_id']} 缺少运维说明")
    _check(checks, "unmatched_consistency", "未匹配集合、三类原因与运维说明完整一致", um_ok, um_detail)

    # 9) 汇总数字
    summary_ok = (plan["summary"]["packages_total"] == len(packages)
                  and plan["summary"]["packages_scheduled"] == len(assignments)
                  and plan["summary"]["packages_unmatched"] == len(plan["unmatched"])
                  and plan["summary"]["fallback_count"] == len(plan["fallbacks"]))
    _check(checks, "summary_counts", "summary 计数与明细一致", summary_ok, plan["summary"])

    passed = all(c["passed"] for c in checks)
    return {"passed": passed, "checks": checks,
            "failed": [c for c in checks if not c["passed"]]}


def verify_database(db_path: str | Path, plan: dict[str, Any]) -> dict[str, Any]:
    """交叉核对 SQLite 台账与 plan JSON 的关键计数。"""
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    try:
        issues: list[str] = []
        n_assign = conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
        if n_assign != plan["summary"]["packages_scheduled"]:
            issues.append(f"DB assignments {n_assign} != plan {plan['summary']['packages_scheduled']}")
        n_fb = conn.execute("SELECT COUNT(*) FROM fallbacks").fetchone()[0]
        if n_fb != plan["summary"]["fallback_count"]:
            issues.append(f"DB fallbacks {n_fb} != plan {plan['summary']['fallback_count']}")
        n_um = conn.execute("SELECT COUNT(*) FROM unmatched").fetchone()[0]
        if n_um != plan["summary"]["packages_unmatched"]:
            issues.append(f"DB unmatched {n_um} != plan {plan['summary']['packages_unmatched']}")
        over = conn.execute("SELECT station_id FROM station_totals WHERE storage_within_limit=0").fetchall()
        if over:
            issues.append(f"DB 超限站点：{[r[0] for r in over]}")
        overlap = conn.execute(
            """SELECT a.station_id, a.unit_idx, a.package_id FROM assignments a
               JOIN assignments b ON a.station_id=b.station_id AND a.unit_idx=b.unit_idx
               AND a.package_id < b.package_id
               WHERE a.tc_start < b.tc_end AND b.tc_start < a.tc_end""").fetchall()
        if overlap:
            issues.append(f"DB 转码单元重叠：{overlap[:5]}")
        return {"passed": not issues, "issues": issues}
    finally:
        conn.close()


def _compare_expected(case_dir: Path, expected: dict[str, Any], catalog: dict[str, Any],
                     plan: dict[str, Any], report: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    decisions = {d["package_id"]: d for d in plan["package_decisions"]}
    accounts = {a["station_id"]: a for a in plan["station_accounts"]}

    for pid, expectation in expected.get("packages", {}).items():
        decision = decisions.get(pid)
        if decision is None:
            diffs.append(f"{pid}: 决策缺失")
            continue
        if "status" in expectation and decision["status"] != expectation["status"]:
            diffs.append(f"{pid}: 状态 {decision['status']} != 期望 {expectation['status']}")
        assignment = decision.get("assignment")
        if expectation.get("status") == "scheduled" or "station_id" in expectation:
            if not assignment:
                diffs.append(f"{pid}: 期望排程但无 assignment")
                continue
            for field, path in (("station_id", ("station_id",)), ("event_id", ("event_id",))):
                if field in expectation and assignment[path[0]] != expectation[field]:
                    diffs.append(f"{pid}: {field}={assignment[field]} != 期望 {expectation[field]}")
            recv_fields = {"recv_start": "start", "recv_end": "end"}
            for exp_field, sub in recv_fields.items():
                if exp_field in expectation and assignment["receive"][sub] != expectation[exp_field]:
                    diffs.append(f"{pid}: receive.{sub}={assignment['receive'][sub]} != 期望 {expectation[exp_field]}")
            tc_fields = {"tc_start": "start", "tc_end": "end", "unit": "unit"}
            for exp_field, sub in tc_fields.items():
                if exp_field in expectation and assignment["transcode"][sub] != expectation[exp_field]:
                    diffs.append(f"{pid}: transcode.{sub}={assignment['transcode'][sub]} != 期望 {expectation[exp_field]}")
        if "primary_reason" in expectation and decision.get("primary_reason") != expectation["primary_reason"]:
            diffs.append(f"{pid}: primary_reason={decision.get('primary_reason')} != 期望 {expectation['primary_reason']}")
        for station_id, expected_codes in expectation.get("candidate_blockers", {}).items():
            wanted_event = expectation.get("candidate_events", {}).get(station_id)
            eva = next((e for e in decision.get("candidate_evaluation", [])
                        if e["station_id"] == station_id and (wanted_event is None or e["event_id"] == wanted_event)), None)
            if eva is None:
                eva = next((e for e in decision.get("candidate_evaluation", []) if e["station_id"] == station_id), None)
            if eva is None:
                diffs.append(f"{pid}: 缺少站点 {station_id} 的候选评估")
                continue
            actual_codes = {b["code"] for b in eva["blockers"]}
            missing = [code for code in expected_codes if code not in actual_codes]
            if missing:
                diffs.append(f"{pid}: 站点 {station_id} 候选缺少阻断码 {missing}，实际 {sorted(actual_codes)}")

    for pid in expected.get("unmatched", []):
        decision = decisions.get(pid)
        if decision is None or decision["status"] != "unmatched":
            diffs.append(f"{pid}: 期望未匹配，实际 {decision['status'] if decision else '缺失'}")
    for pid, reason in expected.get("reasons", {}).items():
        decision = decisions.get(pid, {})
        if decision.get("primary_reason") != reason:
            diffs.append(f"{pid}: 原因 {decision.get('primary_reason')} != 手工推导 {reason}")

    fb_by_pkg = {fb["package_id"]: fb for fb in plan["fallbacks"]}
    for exp_fb in expected.get("fallbacks", []):
        fb = fb_by_pkg.get(exp_fb["package_id"])
        if fb is None:
            diffs.append(f"回退期望缺失：{exp_fb['package_id']}")
            continue
        if "trigger_code" in exp_fb and fb["trigger_code"] != exp_fb["trigger_code"]:
            diffs.append(f"{exp_fb['package_id']}: trigger {fb['trigger_code']} != 期望 {exp_fb['trigger_code']}")
        if "from_station" in exp_fb and fb["preferred"]["station_id"] != exp_fb["from_station"]:
            diffs.append(f"{exp_fb['package_id']}: 回退前站 {fb['preferred']['station_id']} != {exp_fb['from_station']}")
        if "to_station" in exp_fb and fb["selected"]["station_id"] != exp_fb["to_station"]:
            diffs.append(f"{exp_fb['package_id']}: 回退后站 {fb['selected']['station_id']} != {exp_fb['to_station']}")
        if "from_event" in exp_fb and fb["preferred"]["event_id"] != exp_fb["from_event"]:
            diffs.append(f"{exp_fb['package_id']}: 回退前窗口 {fb['preferred']['event_id']} != {exp_fb['from_event']}")
        if "to_event" in exp_fb and fb["selected"]["event_id"] != exp_fb["to_event"]:
            diffs.append(f"{exp_fb['package_id']}: 回退后窗口 {fb['selected']['event_id']} != {exp_fb['to_event']}")

    for sid, exp_total in expected.get("station_totals", {}).items():
        account = accounts.get(sid)
        if account is None:
            diffs.append(f"站点账目缺失：{sid}")
            continue
        for field in ("package_count", "storage_total_used", "storage_capacity", "storage_remaining",
                      "storage_reserved_scheduled", "transcode_unit_ticks_total"):
            if field in exp_total and account[field] != exp_total[field]:
                diffs.append(f"站点 {sid}.{field}={account[field]} != 手工核算 {exp_total[field]}")

    if expected.get("verify_passed", True) and not report["passed"]:
        diffs.append("内置回放验证未通过：" + "; ".join(c["id"] for c in report["checks"] if not c["passed"]))
    for key, value in expected.get("summary", {}).items():
        actual = plan["summary"].get(key)
        if isinstance(value, dict):
            if not isinstance(actual, dict):
                diffs.append(f"summary.{key}={actual!r} 不是字典，无法做子集核对")
            else:
                for sub_key, sub_value in value.items():
                    if actual.get(sub_key) != sub_value:
                        diffs.append(f"summary.{key}.{sub_key}={actual.get(sub_key)} != 手工期望 {sub_value}")
        elif actual != value:
            diffs.append(f"summary.{key}={actual} != 手工期望 {value}")
    return diffs


def run_boundary_suite(samples_dir: str | Path) -> dict[str, Any]:
    root = Path(samples_dir)
    cases: list[dict[str, Any]] = []
    for case_dir in sorted(p for p in root.iterdir() if p.is_dir() and (p / "expected.json").is_file()):
        expected = read_json(case_dir / "expected.json")
        dataset = load_dataset(case_dir)
        catalog = build_catalog(dataset)
        plan = run_pipeline(catalog)
        report = verify_plan(catalog, plan)
        diffs = _compare_expected(case_dir, expected, catalog, plan, report)
        cases.append({
            "case_id": expected.get("case_id", case_dir.name),
            "dir": str(case_dir),
            "description": expected.get("description", ""),
            "passed": not diffs and report["passed"],
            "diffs": diffs,
            "verify_passed": report["passed"],
            "summary": plan["summary"],
        })
    all_passed = all(c["passed"] for c in cases) and bool(cases)
    return {"all_passed": all_passed, "cases": cases}


def reproducibility_check(seed: int = 20261202, **params: Any) -> dict[str, Any]:
    """用子进程在两个不同工作目录各生成一次，逐字节比较四个输入文件与清单。"""
    files = ["packages.json", "terminals.json", "stations.json", "events.json", "generation_manifest.json"]
    with tempfile.TemporaryDirectory(prefix="edgeops-repro-") as tmp:
        root = Path(tmp)
        dir_a = root / "cwdA"
        dir_b = root / "cwdB"
        dir_a.mkdir(); dir_b.mkdir()
        out_a = dir_a / "input"
        out_b = dir_b / "input"
        cmd_base = [sys.executable, str(CLI_ROOT / "cli.py"), "gen", "--seed", str(seed)]
        for key, value in params.items():
            cmd_base += [f"--{key.replace('_', '-')}", str(value)]
        proc_a = subprocess.run(cmd_base + ["--out", str(out_a)], cwd=str(dir_a),
                                capture_output=True, text=True)
        proc_b = subprocess.run(cmd_base + ["--out", str(out_b)], cwd=str(dir_b),
                                capture_output=True, text=True)
        if proc_a.returncode != 0 or proc_b.returncode != 0:
            return {"passed": False, "issues": [
                f"gen 子进程失败 A rc={proc_a.returncode}: {proc_a.stderr}",
                f"gen 子进程失败 B rc={proc_b.returncode}: {proc_b.stderr}"]}
        issues: list[str] = []
        for name in files:
            pa, pb = out_a / name, out_b / name
            if not pa.is_file() or not pb.is_file():
                issues.append(f"缺少产物 {name}")
            elif not filecmp.cmp(pa, pb, shallow=False):
                issues.append(f"文件 {name} 两次生成不一致")
        return {"passed": not issues, "issues": issues, "files_checked": files}


def run_generated_selftest(input_dir: str | Path) -> dict[str, Any]:
    dataset = load_dataset(input_dir)
    catalog = build_catalog(dataset)
    plan = run_pipeline(catalog)
    report = verify_plan(catalog, plan)
    return {"catalog_counts": catalog["counts"], "summary": plan["summary"],
            "verify": report, "plan": plan, "catalog": catalog}
