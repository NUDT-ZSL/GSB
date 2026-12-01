"""把四类原始输入解析为统一目录（业务要求 1）。

去重/合并规则（输出在 catalog["dedup_rules"] 中明文给出）：
- 作业包：按 ``package_id`` 分组；规范声明取 ``revision`` 最大者，
  并列取 ``declared_at`` 最大者，再并列取输入顺序最前者；其余声明仅计数。
- 终端：按 ``terminal_id`` 分组，采用与作业包相同的“最新快照”规则。
- 边缘站：按 ``station_id`` 分组；标量台账字段（容量、已用空间、转码单元数、
  服务时段、登记时间）取最新快照；能力集合（可收格式、转码规则、服务基站路由、
  采样精度/率）跨重复登记做规范化去重并集。
- 上线事件：按 ``event_id`` 去重保留首次出现，再按 ``(online_at, event_id)`` 排序。
"""
from __future__ import annotations

from typing import Any

from .model import (
    SCHEMA_VERSION,
    FORMAT_REGISTRY,
    canon_format,
    conv_key,
    package_conversion_tuple,
    opt_int,
    rule_conversion_tuple,
    transfer_ticks,
)
from .store import Dataset


DEDUP_RULES = {
    "packages": "按 package_id 分组：revision 最大的声明为规范条目；revision 相同取 declared_at 最大；仍相同取文件中最先出现的记录；其余重复声明计入 declaration_count。",
    "terminals": "按 terminal_id 分组，采用与 packages 相同的最新快照规则（revision/declared_at/输入顺序）。",
    "stations": "按 station_id 分组：storage_capacity/storage_used/transcode_units/service_windows 等标量取 revision 最大（并列 registered_at 最大、输入最前）的最新台账快照；ingest_codecs、transcode_rules、serves_base_stations、sample_precisions、sample_rates 等能力集合跨所有重复登记规范化后取并集去重。",
    "events": "按 event_id 去重（保留首次出现），随后按 (online_at, event_id) 升序排列。",
}


def _revision_key(record: dict[str, Any], index: int) -> tuple[int, int, int]:
    return (opt_int(record.get("revision")) or 0, opt_int(record.get("declared_at", record.get("registered_at"))) or 0, -index)


def _dedupe_snapshot(records: list[dict[str, Any]], id_field: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, record in enumerate(records):
        rid = str(record[id_field])
        groups.setdefault(rid, []).append((index, record))
    canonical: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for rid, rows in groups.items():
        rows_sorted = sorted(rows, key=lambda item: _revision_key(item[1], item[0]), reverse=True)
        canonical_record = dict(rows_sorted[0][1])
        canonical_record.setdefault("_canonical_input_index", rows_sorted[0][0])
        canonical.append(canonical_record)
        counts[rid] = len(rows)
    canonical.sort(key=lambda r: str(r[id_field]))
    return canonical, counts


def _normalize_route(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return {"base_station_id": raw, "route_rank": 99}
    return {
        "base_station_id": str(raw.get("base_station_id")),
        "route_rank": opt_int(raw.get("route_rank")) or 99,
    }


def build_catalog(dataset: Dataset) -> dict[str, Any]:
    warnings: list[dict[str, str]] = []

    # ---- 作业包去重合并 ----
    pkg_canonical, pkg_counts = _dedupe_snapshot(dataset.packages, "package_id")
    packages: list[dict[str, Any]] = []
    for raw in pkg_canonical:
        pid = str(raw["package_id"])
        conv_tup = package_conversion_tuple(raw)
        entry = {
            "package_id": pid,
            "terminal_id": str(raw["terminal_id"]),
            "title": raw.get("title", ""),
            "data_kind": raw.get("data_kind", "unknown"),
            "priority": opt_int(raw.get("priority")) or 3,
            "declared_at": opt_int(raw.get("declared_at")) or 0,
            "revision": opt_int(raw.get("revision")) or 1,
            "size": opt_int(raw.get("size")) or 0,
            "staging_need": opt_int(raw.get("staging_need"))
            if raw.get("staging_need") is not None
            else (opt_int(raw.get("size")) or 0),
            "source_format": canon_format(raw.get("source_format")),
            "source_format_raw": raw.get("source_format"),
            "target_format": canon_format(raw.get("target_format") or raw.get("source_format")),
            "source_sample_bits": conv_tup[1],
            "source_sample_rate": conv_tup[2],
            "target_sample_bits": conv_tup[4],
            "target_sample_rate": conv_tup[5],
            "requires_conversion": conv_tup[0] != conv_tup[3] or conv_tup[1] != conv_tup[4] or conv_tup[2] != conv_tup[5],
            "conversion_key": conv_key(conv_tup),
            "transcode_ticks": opt_int(raw.get("transcode_ticks"))
            if raw.get("transcode_ticks") is not None
            else max(1, (opt_int(raw.get("size")) or 0) // 10),
            "deadline": opt_int(raw.get("deadline")) or 0,
            "declaration_count": pkg_counts[pid],
            "dedup": {"rule": DEDUP_RULES["packages"], "declaration_count": pkg_counts[pid]},
        }
        if entry["source_format"].startswith("CUSTOM:") or entry["source_format"] == "UNKNOWN":
            warnings.append({"code": "unknown_format", "ref": pid, "message": f"作业包 {pid} 源格式 {raw.get('source_format')!r} 不在注册表中，按自定义格式比较"})
        packages.append(entry)

    # ---- 终端去重合并 ----
    term_canonical, term_counts = _dedupe_snapshot(dataset.terminals, "terminal_id")
    terminals: list[dict[str, Any]] = []
    terminal_ids: set[str] = set()
    for raw in term_canonical:
        tid = str(raw["terminal_id"])
        terminal_ids.add(tid)
        codecs = sorted({canon_format(c) for c in raw.get("codecs", [])})
        base_stations = sorted({str(b) for b in raw.get("base_stations", [])})
        terminals.append({
            "terminal_id": tid,
            "name": raw.get("name", tid),
            "model": raw.get("model", ""),
            "storage_free": opt_int(raw.get("storage_free")) or 0,
            "battery": opt_int(raw.get("battery")) or 0,
            "battery_drain_per_tick": opt_int(raw.get("battery_drain_per_tick")) or 1,
            "codecs": codecs,
            "base_stations": base_stations,
            "declaration_count": term_counts[tid],
        })

    # ---- 边缘站去重 + 能力并集合并 ----
    station_groups: dict[str, list[dict[str, Any]]] = {}
    for record in dataset.stations:
        station_groups.setdefault(str(record["station_id"]), []).append(record)
    stations: list[dict[str, Any]] = []
    station_ids: set[str] = set()
    for sid, rows in station_groups.items():
        station_ids.add(sid)
        latest = sorted(rows, key=lambda r: _revision_key(r, dataset.stations.index(r)), reverse=True)[0]
        ingest: set[str] = set()
        rule_tuples: set[tuple[Any, ...]] = set()
        rules_out: list[dict[str, Any]] = []
        precisions: set[int] = set()
        rates: set[int] = set()
        routes: dict[str, int] = {}
        service_windows: list[list[int]] = []
        for row in rows:
            for codec in row.get("ingest_codecs", []):
                ingest.add(canon_format(codec))
            for rule in row.get("transcode_rules", []):
                tup = rule_conversion_tuple(rule)
                if tup not in rule_tuples:
                    rule_tuples.add(tup)
                    rules_out.append({
                        "key": conv_key(tup),
                        "from_format": tup[0], "from_sample_bits": tup[1], "from_sample_rate": tup[2],
                        "to_format": tup[3], "to_sample_bits": tup[4], "to_sample_rate": tup[5],
                    })
            for bits in row.get("sample_precisions", []) or []:
                value = opt_int(bits)
                if value is not None:
                    precisions.add(value)
            for rate in row.get("sample_rates", []) or []:
                value = opt_int(rate)
                if value is not None:
                    rates.add(value)
            for route in row.get("serves_base_stations", []) or []:
                norm_route = _normalize_route(route)
                bs = norm_route["base_station_id"]
                rank = norm_route["route_rank"]
                routes[bs] = min(routes.get(bs, 99), rank)
            for window in row.get("service_windows", []) or []:
                service_windows.append([opt_int(window[0]), opt_int(window[1])])
        rules_out.sort(key=lambda r: r["key"])
        service_windows = sorted(set(tuple(w) for w in service_windows))
        capacity = opt_int(latest.get("storage_capacity")) or 0
        used = opt_int(latest.get("storage_used")) or 0
        stations.append({
            "station_id": sid,
            "name": latest.get("name", sid),
            "storage_capacity": capacity,
            "storage_used": used,
            "storage_remaining_ledger": capacity - used,
            "transcode_units": opt_int(latest.get("transcode_units")) or 1,
            "service_windows": [list(w) for w in service_windows],
            "ingest_codecs": sorted(ingest),
            "transcode_rules": rules_out,
            "conversion_tuples": [list(t) for t in sorted(rule_tuples, key=conv_key)],
            "sample_precisions": sorted(precisions),
            "sample_rates": sorted(rates),
            "routes": [{"base_station_id": bs, "route_rank": rank} for bs, rank in sorted(routes.items())],
            "route_map": routes,
            "registration_count": len(rows),
            "dedup": {"rule": DEDUP_RULES["stations"], "registration_count": len(rows), "merged_from_rows": len(rows)},
        })
    stations.sort(key=lambda s: s["station_id"])

    # ---- 事件去重排序 + 派生传输量 ----
    seen_events: set[str] = set()
    events: list[dict[str, Any]] = []
    duplicate_events = 0
    for raw in dataset.events:
        eid = str(raw["event_id"])
        if eid in seen_events:
            duplicate_events += 1
            continue
        seen_events.add(eid)
        online = opt_int(raw.get("online_at")) or 0
        end = opt_int(raw.get("window_end")) or online
        rate = opt_int(raw.get("link_rate")) or 1
        events.append({
            "event_id": eid,
            "terminal_id": str(raw["terminal_id"]),
            "base_station_id": str(raw["base_station_id"]),
            "online_at": online,
            "window_end": end,
            "window_len": end - online,
            "link_rate": rate,
        })
    events.sort(key=lambda e: (e["online_at"], e["event_id"]))

    # ---- 引用一致性校验告警 ----
    bs_served: dict[str, list[str]] = {}
    for station in stations:
        for route in station["routes"]:
            bs_served.setdefault(route["base_station_id"], []).append(station["station_id"])
    for pkg in packages:
        if pkg["terminal_id"] not in terminal_ids:
            warnings.append({"code": "missing_terminal", "ref": pkg["package_id"], "message": f"作业包引用了不存在的终端 {pkg['terminal_id']}"})
    for event in events:
        if event["terminal_id"] not in terminal_ids:
            warnings.append({"code": "missing_terminal", "ref": event["event_id"], "message": f"事件引用了不存在的终端 {event['terminal_id']}"})
        terminal = next((t for t in terminals if t["terminal_id"] == event["terminal_id"]), None)
        if terminal and event["base_station_id"] not in terminal["base_stations"]:
            warnings.append({"code": "route_not_declared", "ref": event["event_id"], "message": f"事件基站 {event['base_station_id']} 不在终端 {event['terminal_id']} 声明的可连基站列表中"})
        if event["base_station_id"] not in bs_served:
            warnings.append({"code": "no_station_for_bs", "ref": event["event_id"], "message": f"基站 {event['base_station_id']} 没有任何边缘站台账登记服务路由"})
        if event["window_len"] <= 0:
            warnings.append({"code": "bad_window", "ref": event["event_id"], "message": "链路窗口长度非正"})

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "edgeops_catalog",
        "time_semantics": {
            "unit": "integer_logical_tick",
            "interval": "half_open [start,end)",
            "completion_rule": "finish <= boundary 视为恰好按时；finish == boundary+1 视为越界",
            "encoding": "UTF-8",
        },
        "dedup_rules": DEDUP_RULES,
        "format_registry": {
            cid: {
                "label": meta["label"],
                "kind": meta["kind"],
                "default_bits": meta.get("default_bits"),
                "default_rate": meta.get("default_rate"),
            }
            for cid, meta in FORMAT_REGISTRY.items()
        },
        "counts": {
            "packages_unique": len(packages),
            "package_declaration_records": len(dataset.packages),
            "terminals": len(terminals),
            "stations_unique": len(stations),
            "station_registration_records": len(dataset.stations),
            "events": len(events),
            "duplicate_events_removed": duplicate_events,
            "warnings": len(warnings),
        },
        "packages": packages,
        "terminals": terminals,
        "stations": stations,
        "events": events,
        "base_station_routes": bs_served,
        "warnings": warnings,
    }
