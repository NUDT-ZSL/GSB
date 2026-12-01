"""SQLite 占用台账与逐站诊断视图（业务要求 7，使用标准库 sqlite3）。

``run`` 会把排程结论落入 ``ledger.sqlite3``；``diagnose`` 子命令通过 SQL 按
站点/窗口筛选已排包、累计存储、累计转码工时与回退记录，供运维员核对账目。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional


SCHEMA_SQL = """
DROP TABLE IF EXISTS assignments;
DROP TABLE IF EXISTS station_window_accounts;
DROP TABLE IF EXISTS station_totals;
DROP TABLE IF EXISTS terminal_accounts;
DROP TABLE IF EXISTS fallbacks;
DROP TABLE IF EXISTS unmatched;
DROP TABLE IF EXISTS candidate_checks;
DROP TABLE IF EXISTS meta;

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE assignments (
    package_id TEXT PRIMARY KEY,
    order_seq INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    base_station_id TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    recv_start INTEGER NOT NULL,
    recv_end INTEGER NOT NULL,
    recv_ticks INTEGER NOT NULL,
    unit_idx INTEGER NOT NULL,
    tc_start INTEGER NOT NULL,
    tc_end INTEGER NOT NULL,
    tc_ticks INTEGER NOT NULL,
    size INTEGER NOT NULL,
    storage_reserved INTEGER NOT NULL,
    battery_energy INTEGER NOT NULL,
    deadline INTEGER NOT NULL,
    deadline_slack INTEGER NOT NULL
);

CREATE TABLE station_window_accounts (
    station_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    base_station_id TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    package_count INTEGER NOT NULL,
    storage_reserved INTEGER NOT NULL,
    transcode_unit_ticks INTEGER NOT NULL,
    receive_ticks_used INTEGER NOT NULL,
    link_window_len INTEGER NOT NULL,
    link_total_ticks_all_stations INTEGER NOT NULL,
    link_fits INTEGER NOT NULL,
    PRIMARY KEY (station_id, event_id)
);

CREATE TABLE station_totals (
    station_id TEXT PRIMARY KEY,
    station_name TEXT,
    storage_capacity INTEGER NOT NULL,
    storage_ledger_used INTEGER NOT NULL,
    storage_reserved_scheduled INTEGER NOT NULL,
    storage_total_used INTEGER NOT NULL,
    storage_remaining INTEGER NOT NULL,
    storage_within_limit INTEGER NOT NULL,
    transcode_units_configured INTEGER NOT NULL,
    transcode_unit_ticks_total INTEGER NOT NULL,
    transcode_peak_parallel INTEGER NOT NULL,
    package_count INTEGER NOT NULL
);

CREATE TABLE terminal_accounts (
    terminal_id TEXT PRIMARY KEY,
    name TEXT,
    battery INTEGER NOT NULL,
    battery_used INTEGER NOT NULL,
    battery_remaining INTEGER NOT NULL,
    battery_within_limit INTEGER NOT NULL,
    package_count INTEGER NOT NULL
);

CREATE TABLE fallbacks (
    fallback_id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL,
    order_seq INTEGER NOT NULL,
    trigger_code TEXT NOT NULL,
    trigger_message TEXT NOT NULL,
    preferred_station TEXT NOT NULL,
    preferred_event TEXT NOT NULL,
    selected_station TEXT NOT NULL,
    selected_event TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE unmatched (
    package_id TEXT PRIMARY KEY,
    terminal_id TEXT NOT NULL,
    title TEXT,
    primary_reason TEXT NOT NULL,
    all_reasons_json TEXT NOT NULL,
    ops_note TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE candidate_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    package_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    viable INTEGER NOT NULL,
    codec_ok INTEGER NOT NULL,
    storage_static INTEGER NOT NULL,
    battery_static INTEGER NOT NULL,
    window_fit INTEGER NOT NULL,
    deadline_theory INTEGER NOT NULL,
    blockers_json TEXT NOT NULL
);

CREATE INDEX idx_assign_station ON assignments(station_id);
CREATE INDEX idx_assign_event ON assignments(event_id);
CREATE INDEX idx_sw_station ON station_window_accounts(station_id);
CREATE INDEX idx_fb_package ON fallbacks(package_id);
CREATE INDEX idx_cc_package ON candidate_checks(package_id);
"""


def write_ledger(db_path: str | Path, catalog: dict[str, Any], plan: dict[str, Any]) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (plan.get("schema_version", "1.0"),))
        conn.execute("INSERT INTO meta(key, value) VALUES('kind', ?)", (plan.get("kind", "edgeops_plan"),))

        for account in plan["station_accounts"]:
            conn.execute(
                """INSERT INTO station_totals(station_id, station_name, storage_capacity,
                   storage_ledger_used, storage_reserved_scheduled, storage_total_used,
                   storage_remaining, storage_within_limit, transcode_units_configured,
                   transcode_unit_ticks_total, transcode_peak_parallel, package_count)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (account["station_id"], account["station_name"], account["storage_capacity"],
                 account["storage_ledger_used"], account["storage_reserved_scheduled"],
                 account["storage_total_used"], account["storage_remaining"],
                 1 if account["storage_within_limit"] else 0,
                 account["transcode_units_configured"], account["transcode_unit_ticks_total"],
                 account["transcode_peak_parallel"], account["package_count"]),
            )
            for window in account["windows"]:
                conn.execute(
                    """INSERT INTO station_window_accounts(station_id, event_id, base_station_id,
                       window_start, window_end, package_count, storage_reserved,
                       transcode_unit_ticks, receive_ticks_used, link_window_len,
                       link_total_ticks_all_stations, link_fits)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (account["station_id"], window["event_id"], window["base_station_id"],
                     window["window_start"], window["window_end"], window["package_count"],
                     window["storage_reserved"], window["transcode_unit_ticks"],
                     window["receive_ticks_used"], window["link_window_len"],
                     window["link_total_receive_ticks_all_stations"],
                     1 if window["link_fits"] else 0),
                )

        for term in plan["terminal_accounts"]:
            conn.execute(
                """INSERT INTO terminal_accounts(terminal_id, name, battery, battery_used,
                   battery_remaining, battery_within_limit, package_count)
                   VALUES(?,?,?,?,?,?,?)""",
                (term["terminal_id"], term["name"], term["battery"], term["battery_used"],
                 term["battery_remaining"], 1 if term["battery_within_limit"] else 0,
                 term["package_count"]),
            )

        for decision in plan["package_decisions"]:
            assignment = decision.get("assignment")
            if assignment:
                conn.execute(
                    """INSERT INTO assignments(package_id, order_seq, terminal_id, station_id,
                       event_id, base_station_id, window_start, window_end, recv_start, recv_end,
                       recv_ticks, unit_idx, tc_start, tc_end, tc_ticks, size, storage_reserved,
                       battery_energy, deadline, deadline_slack)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (assignment["package_id"], assignment["order_seq"], assignment["terminal_id"],
                     assignment["station_id"], assignment["event_id"], assignment["base_station_id"],
                     assignment["window_start"], assignment["window_end"],
                     assignment["receive"]["start"], assignment["receive"]["end"],
                     assignment["receive"]["ticks"], assignment["transcode"]["unit"],
                     assignment["transcode"]["start"], assignment["transcode"]["end"],
                     assignment["transcode"]["ticks"], assignment["size"],
                     assignment["storage_reserved"], assignment["battery_energy"],
                     assignment["deadline"], assignment["deadline_slack"]),
                )
            for eva in decision.get("candidate_evaluation", []):
                conn.execute(
                    """INSERT INTO candidate_checks(package_id, station_id, event_id, viable,
                       codec_ok, storage_static, battery_static, window_fit, deadline_theory,
                       blockers_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (decision["package_id"], eva["station_id"], eva["event_id"],
                     1 if eva["viable"] else 0, 1 if eva["checks"]["codec_ok"] else 0,
                     1 if eva["checks"]["storage_static"] else 0,
                     1 if eva["checks"]["battery_static"] else 0,
                     1 if eva["checks"]["window_fit"] else 0,
                     1 if eva["checks"]["deadline_theory"] else 0,
                     json.dumps(eva["blockers"], ensure_ascii=False, sort_keys=True)),
                )

        for fb in plan["fallbacks"]:
            conn.execute(
                """INSERT INTO fallbacks(fallback_id, package_id, order_seq, trigger_code,
                   trigger_message, preferred_station, preferred_event, selected_station,
                   selected_event, reason, detail_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (fb["fallback_id"], fb["package_id"], fb["order_seq"], fb["trigger_code"],
                 fb["trigger_message"], fb["preferred"]["station_id"], fb["preferred"]["event_id"],
                 fb["selected"]["station_id"], fb["selected"]["event_id"], fb["reason"],
                 json.dumps(fb, ensure_ascii=False, sort_keys=True)),
            )

        for item in plan["unmatched"]:
            conn.execute(
                """INSERT INTO unmatched(package_id, terminal_id, title, primary_reason,
                   all_reasons_json, ops_note, detail_json) VALUES(?,?,?,?,?,?,?)""",
                (item["package_id"], item["terminal_id"], item.get("title", ""),
                 item["primary_reason"], json.dumps(item["all_reasons"], ensure_ascii=False),
                 item["ops_note"], json.dumps(item, ensure_ascii=False, sort_keys=True)),
            )
        conn.commit()
    finally:
        conn.close()
    return path


def _connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def query_diagnosis(db_path: str | Path, station: Optional[str] = None,
                    window: Optional[str] = None, package: Optional[str] = None) -> dict[str, Any]:
    conn = _connect(db_path)
    try:
        result: dict[str, Any] = {"filters": {"station": station, "window": window, "package": package}}
        if package:
            row = conn.execute("SELECT * FROM assignments WHERE package_id=?", (package,)).fetchone()
            result["assignment"] = dict(row) if row else None
            um = conn.execute("SELECT * FROM unmatched WHERE package_id=?", (package,)).fetchone()
            result["unmatched"] = dict(um) if um else None
            ccs = conn.execute("SELECT * FROM candidate_checks WHERE package_id=? ORDER BY station_id, event_id",
                               (package,)).fetchall()
            result["candidate_checks"] = [dict(r) for r in ccs]
            fbs = conn.execute("SELECT * FROM fallbacks WHERE package_id=?", (package,)).fetchall()
            result["fallbacks"] = [dict(r) for r in fbs]
            return result

        station_sql = ""
        params: list[Any] = []
        if station:
            station_sql = " WHERE station_id=?"
            params.append(station)
        result["station_totals"] = [dict(r) for r in conn.execute(
            f"SELECT * FROM station_totals{station_sql} ORDER BY station_id", params).fetchall()]

        wsql = "WHERE 1=1"
        wparams: list[Any] = []
        if station:
            wsql += " AND station_id=?"
            wparams.append(station)
        if window:
            wsql += " AND event_id=?"
            wparams.append(window)
        result["station_window_accounts"] = [dict(r) for r in conn.execute(
            f"SELECT * FROM station_window_accounts {wsql} ORDER BY station_id, window_start, event_id",
            wparams).fetchall()]

        asql = "WHERE 1=1"
        aparams: list[Any] = []
        if station:
            asql += " AND station_id=?"
            aparams.append(station)
        if window:
            asql += " AND event_id=?"
            aparams.append(window)
        result["assignments"] = [dict(r) for r in conn.execute(
            f"SELECT * FROM assignments {asql} ORDER BY station_id, recv_start, package_id", aparams).fetchall()]

        fsql = "WHERE 1=1"
        fparams: list[Any] = []
        if station:
            fsql += " AND (preferred_station=? OR selected_station=?)"
            fparams.extend([station, station])
        if window:
            fsql += " AND (preferred_event=? OR selected_event=?)"
            fparams.extend([window, window])
        result["fallbacks"] = [dict(r) for r in conn.execute(
            f"SELECT * FROM fallbacks {fsql} ORDER BY fallback_id", fparams).fetchall()]

        usql = "WHERE 1=1"
        uparams: list[Any] = []
        if station:
            usql += " AND terminal_id IN (SELECT terminal_id FROM assignments WHERE station_id=?)"
            uparams.append(station)
        result["unmatched"] = [dict(r) for r in conn.execute(
            f"SELECT package_id, terminal_id, title, primary_reason, all_reasons_json, ops_note "
            f"FROM unmatched {usql} ORDER BY package_id", uparams).fetchall()]
        return result
    finally:
        conn.close()


def render_diagnosis_text(view: dict[str, Any]) -> str:
    lines: list[str] = []
    filters = view["filters"]
    filter_text = []
    if filters.get("station"):
        filter_text.append(f"station={filters['station']}")
    if filters.get("window"):
        filter_text.append(f"window={filters['window']}")
    if filters.get("package"):
        filter_text.append(f"package={filters['package']}")
    lines.append("=== 逐站占用诊断视图 ===" + (f"（筛选：{', '.join(filter_text)}）" if filter_text else "（全部站点/窗口）"))

    if filters.get("package"):
        pkg = filters["package"]
        if view.get("assignment"):
            a = view["assignment"]
            lines.append(f"包 {pkg} 已排入：{a['station_id']} / {a['event_id']}")
            lines.append(f"  接收 [{a['recv_start']},{a['recv_end']}) {a['recv_ticks']} tick；"
                         f"转码单元{a['unit_idx']} [{a['tc_start']},{a['tc_end']}) {a['tc_ticks']} tick；"
                         f"存储预留 {a['storage_reserved']}；截止 {a['deadline']}（余量 {a['deadline_slack']}）")
        elif view.get("unmatched"):
            u = view["unmatched"]
            lines.append(f"包 {pkg} 未匹配，首要原因：{u['primary_reason']}")
            lines.append(f"  全部命中：{u['all_reasons_json']}")
            lines.append(f"  运维说明：{u['ops_note']}")
        else:
            lines.append(f"包 {pkg} 不在台账中。")
        for fb in view.get("fallbacks", []):
            lines.append(f"  回退 {fb['fallback_id']}：{fb['package_id']} {fb['preferred_station']}@{fb['preferred_event']} "
                         f"[{fb['trigger_code']}] -> {fb['selected_station']}@{fb['selected_event']}")
        return "\n".join(lines)

    totals_by_station = {t["station_id"]: t for t in view["station_totals"]}
    windows_by_station: dict[str, list[dict[str, Any]]] = {}
    for w in view["station_window_accounts"]:
        windows_by_station.setdefault(w["station_id"], []).append(w)
    assignments_by_sw: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for a in view["assignments"]:
        assignments_by_sw.setdefault((a["station_id"], a["event_id"]), []).append(a)

    if not view["station_totals"]:
        lines.append("没有符合筛选条件的站点账目。")
    for total in view["station_totals"]:
        sid = total["station_id"]
        flag = "OK" if total["storage_within_limit"] else "超限!"
        lines.append("")
        lines.append(
            f"[{sid}] {total['station_name']}  容量 {total['storage_capacity']} / 台账已用 {total['storage_ledger_used']} "
            f"/ 排程预留 {total['storage_reserved_scheduled']} => 累计 {total['storage_total_used']} "
            f"(剩余 {total['storage_remaining']}, {flag})"
        )
        lines.append(
            f"  转码单元 {total['transcode_units_configured']} 个；累计转码工时 {total['transcode_unit_ticks_total']} tick；"
            f"峰值并行 {total['transcode_peak_parallel']}；已排包数 {total['package_count']}"
        )
        for w in windows_by_station.get(sid, []):
            link_flag = "OK" if w["link_fits"] else "链路溢出!"
            lines.append(
                f"  └─ 窗口 {w['event_id']} @{w['base_station_id']} [{w['window_start']},{w['window_end']}) "
                f"包数 {w['package_count']}，存储 {w['storage_reserved']}，转码工时 {w['transcode_unit_ticks']} tick，"
                f"本站接收 {w['receive_ticks_used']} tick；事件链路合计 {w['link_total_ticks_all_stations']}/"
                f"{w['link_window_len']} tick ({link_flag})"
            )
            for a in sorted(assignments_by_sw.get((sid, w["event_id"]), []), key=lambda x: x["recv_start"]):
                lines.append(
                    f"       · #{a['order_seq']} {a['package_id']} 体积{a['size']} "
                    f"接收[{a['recv_start']},{a['recv_end']}) 转码u{a['unit_idx']}[{a['tc_start']},{a['tc_end']}) "
                    f"存储{a['storage_reserved']} 截止{a['deadline']}"
                )

    if view["fallbacks"]:
        lines.append("")
        lines.append("--- 回退记录 ---")
        for fb in view["fallbacks"]:
            lines.append(
                f"{fb['fallback_id']} 包 {fb['package_id']}：{fb['preferred_station']}@{fb['preferred_event']} "
                f"因 [{fb['trigger_code']}] 失败 -> 回退 {fb['selected_station']}@{fb['selected_event']}"
            )
            lines.append(f"    理由：{fb['trigger_message']}")

    if view["unmatched"]:
        lines.append("")
        lines.append("--- 未匹配包（被挤出原因）---")
        for u in view["unmatched"]:
            lines.append(f"{u['package_id']} [{u['primary_reason']}] {u['title']}")
            lines.append(f"    {u['ops_note']}")
    return "\n".join(lines)
