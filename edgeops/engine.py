"""匹配判定、排程、回退与缺失原因归集（业务要求 2-5）。

设计要点
========
- 候选宇宙：作业包所属终端的全部上线事件（链路窗口）× 该事件基站有台账路由的边缘站。
- 静态匹配（要求 2）逐候选给出编解码/暂存/电量/窗口/理论截止的子检查与阻断码，
  并区分“无任何站点具备能力”（CAPABILITY_MISSING）与“能力具备但窗口/资源放不下”。
- 排程（要求 3）按 ``(deadline, priority, size, package_id)`` 确定性排序（EDF + 小包优先），
  链路在同一事件上串行占用；每个转码单元内区间不重叠，跨单元并行度不超过台账单元数；
  转码完成不得晚于包声明截止时刻。
- 回退（要求 4）按路由优先级排序候选 ``(站点, 窗口)``，首选放置失败即尝试次优，
  存储突破等每次回退都留痕；所有累计账目最终由 verify 独立回放核对。
- 诊断（要求 5）聚合静态阻断与动态放置失败，输出首要原因 + 全部命中类 + 班组运维说明。
"""
from __future__ import annotations

from typing import Any, Optional

from .model import (
    PRIMARY_PRECEDENCE,
    R_CAPABILITY,
    R_CAPACITY,
    R_WINDOW,
    earliest_service_slot,
    package_conversion_tuple,
    transfer_ticks,
)


SCHEDULING_RULES = {
    "ordering_key": "(deadline 升序, priority 升序(1最高), size 升序(同截止小包优先), package_id 升序)",
    "link": "同一上线事件(链路窗口)内所有包的接收区间串行排列：recv_start=max(window_start, 上一包 recv_end)，且 recv_end <= window_end（半开区间，恰好关闭时刻完成合法）。",
    "transcode": "每个边缘站有 transcode_units 个转码单元；同一单元内任务区间严格串行不重叠；任务在该包接收完成后释放，分配给能最早完成的单元；[start,end) 必须完整落在站点 service_windows 内且 end <= 包 deadline。",
    "storage": "站点累计占用 = 台账 storage_used 基线 + 所有已排包 staging_need 之和（接收+就地转码归档全程保留），必须 <= storage_capacity。",
    "battery": "终端累计耗电 = Σ(传输 tick × battery_drain_per_tick)，必须 <= 终端 battery。",
    "candidate_preference": "(route_rank 升序, station_id 升序, event.online_at 升序, event_id 升序)；route_rank 来自台账 serves_base_stations。",
    "fallback": "按候选偏好顺序逐个尝试放置；首选失败而次优成功时记录一条 fallback（含每个被拒候选的阻断码与证据）。",
    "reason_precedence": list(PRIMARY_PRECEDENCE),
}


def json_safe(value: Any) -> Any:
    """把可能含 tuple 的证据转成 JSON 安全结构（tuple→list）。"""
    if isinstance(value, tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    return value


def _station_conv_set(station: dict[str, Any]) -> set[tuple[Any, ...]]:
    return {tuple(rule) for rule in station.get("conversion_tuples", [])}


def evaluate_candidate(
    pkg: dict[str, Any],
    terminal: dict[str, Any],
    station: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    """对单个 (包, 终端, 站点, 窗口) 候选做归一化约束判定。"""
    blockers: list[dict[str, Any]] = []
    src_tup = package_conversion_tuple(pkg)
    conv_required = bool(pkg["requires_conversion"])
    conv_set = _station_conv_set(station)

    ingest_ok = pkg["source_format"] in station["ingest_codecs"]
    if not ingest_ok:
        blockers.append({
            "code": "codec_ingest_unsupported",
            "message": f"站点 {station['station_id']} 的可收格式不含 {pkg['source_format']}（包源格式）",
            "evidence": {"required_format": pkg["source_format"], "station_ingest": station["ingest_codecs"]},
        })

    conv_ok = (not conv_required) or (src_tup in conv_set)
    if conv_required and not conv_ok:
        blockers.append({
            "code": "codec_conversion_unsupported",
            "message": f"站点 {station['station_id']} 不支持所需转换 {pkg['conversion_key']}",
            "evidence": {"required_conversion": pkg["conversion_key"],
                         "station_rules": [r["key"] for r in station["transcode_rules"]]},
        })

    precision_ok = True
    precision_missing: list[dict[str, Any]] = []
    for value, supported, label in (
        (pkg["source_sample_bits"], station["sample_precisions"], "源采样精度(bits)"),
        (pkg["target_sample_bits"], station["sample_precisions"], "目标采样精度(bits)"),
        (pkg["source_sample_rate"], station["sample_rates"], "源采样率(Hz)"),
        (pkg["target_sample_rate"], station["sample_rates"], "目标采样率(Hz)"),
    ):
        if value is not None and supported and value not in supported:
            precision_ok = False
            precision_missing.append({"dimension": label, "required": value, "supported": supported})
    if not precision_ok:
        blockers.append({
            "code": "sample_precision_unsupported",
            "message": f"站点 {station['station_id']} 采样精度/率不满足声明：{precision_missing}",
            "evidence": {"missing": precision_missing},
        })
    codec_ok = ingest_ok and conv_ok and precision_ok

    recv_ticks = transfer_ticks(pkg["size"], event["link_rate"])
    energy_cost = recv_ticks * int(terminal["battery_drain_per_tick"])

    storage_static_ok = pkg["staging_need"] <= int(station["storage_remaining_ledger"])
    if not storage_static_ok:
        blockers.append({
            "code": "storage_ledger_insufficient",
            "message": (f"站点 {station['station_id']} 台账剩余空间 {station['storage_remaining_ledger']} "
                        f"< 包暂存需求 {pkg['staging_need']}（容量 {station['storage_capacity']}，已用 {station['storage_used']}）"),
            "evidence": {"need": pkg["staging_need"], "ledger_remaining": station["storage_remaining_ledger"],
                         "capacity": station["storage_capacity"], "used_baseline": station["storage_used"]},
        })

    battery_static_ok = energy_cost <= int(terminal["battery"])
    if not battery_static_ok:
        blockers.append({
            "code": "battery_insufficient",
            "message": (f"终端 {terminal['terminal_id']} 电量 {terminal['battery']} 不足以完成本包传输："
                        f"需 {recv_ticks} tick × 耗电 {terminal['battery_drain_per_tick']}/tick = {energy_cost}"),
            "evidence": {"energy_cost": energy_cost, "battery": terminal["battery"],
                         "recv_ticks": recv_ticks, "drain_per_tick": terminal["battery_drain_per_tick"]},
        })

    window_fit_ok = recv_ticks <= int(event["window_len"])
    if not window_fit_ok:
        blockers.append({
            "code": "link_window_too_short",
            "message": (f"窗口 {event['event_id']} 长度 {event['window_len']} tick 放不下传输："
                        f"包体积 {pkg['size']} / 速率 {event['link_rate']} => 需 {recv_ticks} tick"),
            "evidence": {"recv_ticks": recv_ticks, "window_len": event["window_len"],
                          "window_start": event["online_at"], "window_end": event["window_end"],
                          "would_finish_at": event["online_at"] + recv_ticks},
        })

    theory_recv_end = int(event["online_at"]) + recv_ticks
    theory_slot = earliest_service_slot(theory_recv_end, int(pkg["transcode_ticks"]), station["service_windows"])
    if theory_slot is None:
        deadline_theory_ok = False
        theory_tc_end = None
        blockers.append({
            "code": "transcode_service_unavailable",
            "message": f"站点 {station['station_id']} 的可服务时段无法容纳 {pkg['transcode_ticks']} tick 的转码",
            "evidence": {"transcode_ticks": pkg["transcode_ticks"], "service_windows": station["service_windows"]},
        })
    else:
        theory_tc_end = theory_slot + int(pkg["transcode_ticks"])
        deadline_theory_ok = theory_tc_end <= int(pkg["deadline"])
        if not deadline_theory_ok:
            blockers.append({
                "code": "deadline_unreachable",
                "message": (f"即使独占资源，站点 {station['station_id']} 最早转码完成时刻 {theory_tc_end} "
                            f"也晚于包截止 {pkg['deadline']}（接收完成 {theory_recv_end} + 转码 {pkg['transcode_ticks']}）"),
                "evidence": {"theory_tc_end": theory_tc_end, "deadline": pkg["deadline"],
                             "theory_recv_end": theory_recv_end, "transcode_ticks": pkg["transcode_ticks"]},
            })

    checks = {
        "codec_ingest": ingest_ok,
        "codec_conversion": conv_ok,
        "sample_precision": precision_ok,
        "codec_ok": codec_ok,
        "storage_static": storage_static_ok,
        "battery_static": battery_static_ok,
        "window_fit": window_fit_ok,
        "deadline_theory": deadline_theory_ok,
    }
    return {
        "station_id": station["station_id"],
        "event_id": event["event_id"],
        "base_station_id": event["base_station_id"],
        "window_start": event["online_at"],
        "window_end": event["window_end"],
        "window_len": event["window_len"],
        "link_rate": event["link_rate"],
        "recv_ticks": recv_ticks,
        "energy_cost": energy_cost,
        "theory_tc_end": theory_tc_end,
        "checks": checks,
        "blockers": blockers,
        "viable": all(checks.values()),
    }


def _choose_unit(station: dict[str, Any], release: int, duration: int,
                 unit_free: list[int]) -> Optional[tuple[int, int, int]]:
    """在各转码单元上找最早完成的串行槽位，返回 (unit_index, start, end)。"""
    best: Optional[tuple[int, int, int]] = None
    for unit in range(int(station["transcode_units"])):
        floor = max(int(release), int(unit_free[unit]))
        start = earliest_service_slot(floor, int(duration), station["service_windows"])
        if start is None:
            continue
        end = start + int(duration)
        candidate = (end, unit, start)
        if best is None or candidate < best:
            best = candidate
    if best is None:
        return None
    end, unit, start = best
    return unit, start, end


def _reason_class_for_code(code: str) -> Optional[str]:
    if code in {"codec_ingest_unsupported", "codec_conversion_unsupported",
                "sample_precision_unsupported", "no_reachable_station"}:
        return R_CAPABILITY
    if code in {"storage_ledger_insufficient", "storage_overflow",
                "battery_insufficient", "battery_cumulative_exhausted"}:
        return R_CAPACITY
    if code in {"link_window_too_short", "link_queue_overflow", "deadline_unreachable",
                "deadline_miss", "transcode_service_unavailable"}:
        return R_WINDOW
    return None


def _ops_note(pkg: dict[str, Any], primary: str, details: list[dict[str, Any]]) -> str:
    pid = pkg["package_id"]
    title = pkg.get("title") or pid
    if primary == R_CAPABILITY:
        keys = sorted({
            d.get("evidence", {}).get("required_conversion")
            for d in details if d["code"] == "codec_conversion_unsupported"
        } - {None})
        key_text = keys[0] if keys else pkg["conversion_key"]
        stations = sorted({
            d["message"].split("站点 ")[1].split(" ")[0]
            for d in details if "站点 " in d.get("message", "")
        })
        station_text = f"（{'、'.join(stations)}）" if stations else ""
        return (
            f"【能力缺失】{pid}《{title}》要求 {pkg['source_format']}→{pkg['target_format']} 的归一化处理"
            f"（{key_text}），但终端 {pkg['terminal_id']} 本次可连窗口可达的边缘站{station_text}均不具备该编解码/采样转换能力。"
            f"请班组把该包改派到支持 {key_text} 的站点，或在终端侧先转成站点支持的格式后随下一次巡检窗口上传；"
            f"高优先级裂缝资料建议立即联系运维开通专用转码站。"
        )
    if primary == R_CAPACITY:
        storage_ev = next((d["evidence"] for d in details
                           if d["code"] in {"storage_overflow", "storage_ledger_insufficient"}), None)
        battery_ev = next((d["evidence"] for d in details
                           if d["code"] in {"battery_cumulative_exhausted", "battery_insufficient"}), None)
        parts: list[str] = []
        if storage_ev:
            if "remaining_now" in storage_ev:
                parts.append(f"目标站当前累计后剩余 {storage_ev.get('remaining_now')}，本包需 {storage_ev.get('need')}，超出 {storage_ev.get('overflow')}")
            else:
                parts.append(f"台账剩余空间 {storage_ev.get('ledger_remaining')} < 本包暂存需求 {storage_ev.get('need')}")
        if battery_ev:
            parts.append(
                f"终端电量预算 {battery_ev.get('battery')}，本包传输需 {battery_ev.get('energy_cost', battery_ev.get('energy_total'))}"
            )
        return (
            f"【容量不足】{pid}《{title}》的格式有站点能处理，但可达站点的暂存空间或终端电量接不住："
            f"{'；'.join(parts) if parts else '累计资源已被同窗口其他包占满'}。"
            f"请清理/扩容对应边缘站归档空间、为转码暂存腾出余量，或让终端满电上线并减少同一窗口的并发包；"
            f"也可把大包拆小后分多个窗口回传。"
        )
    window_ev = next((d["evidence"] for d in details
                      if d["code"] in {"link_window_too_short", "link_queue_overflow"}), None)
    deadline_ev = next((d["evidence"] for d in details
                        if d["code"] in {"deadline_unreachable", "deadline_miss"}), None)
    if window_ev:
        gap = window_ev.get("overflow")
        if gap is None:
            gap = window_ev["recv_ticks"] - window_ev["window_len"]
        return (
            f"【窗口过期】{pid}《{title}》需要 {window_ev.get('recv_ticks')} tick 传输，"
            f"而链路窗口只有 {window_ev.get('window_len')} tick（窗口 {window_ev.get('window_start')}~{window_ev.get('window_end')}），"
            f"接收最早也要到窗口关闭后 {gap} tick 才能完成。请安排终端提前上线、申请延长该基站窗口、"
            f"提高链路速率或把该包拆小；雨季高优先级包请运维员联系就近边缘站人工接应，不要等下一次巡检。"
        )
    if deadline_ev:
        finish = deadline_ev.get("theory_tc_end", deadline_ev.get("tc_end"))
        return (
            f"【窗口过期/截止不可达】{pid}《{title}》即使接收与转码独占资源，最早完成时刻 {finish} "
            f"仍晚于声明截止 {deadline_ev.get('deadline')}。请改走更早的上线事件、为该包预留更快的转码单元，"
            f"或与班组确认放宽截止时刻。"
        )
    return f"【无法排程】{pid}《{title}》在现有窗口与台账约束下无可行放置方案，请运维员人工核对候选台账。"


def _unmatched_decision(pkg: dict[str, Any], seq: int, explanation: str,
                        evas: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "package_id": pkg["package_id"],
        "order_seq": seq,
        "status": "unmatched",
        "order_key": {"deadline": int(pkg["deadline"]), "priority": int(pkg["priority"]), "size": int(pkg["size"])},
        "order_explanation": explanation,
        "candidate_evaluation": evas,
        "assignment": None,
        "fallback": None,
        "selection_rationale": "没有任何静态可行候选，进入缺失原因归集。",
    }


def _fallback_reason(pkg: dict[str, Any], attempts: list[dict[str, Any]],
                     selected_index: int, assignment: dict[str, Any]) -> str:
    first = attempts[0]
    first_codes = "、".join(first["blocker_codes"]) or "无放置槽位"
    chain = "；".join(
        f"第{i + 1}候选 {a['station_id']}@{a['event_id']} 失败[{ '、'.join(a['blocker_codes']) or '?'}]"
        for i, a in enumerate(attempts[:-1])
    )
    return (
        f"包 {pkg['package_id']} 首选候选 {first['station_id']}@{first['event_id']} "
        f"（路由优先级 {first['route_rank']}）无法放置，阻断码 {first_codes}。"
        f"尝试链：{chain}。"
        f"最终回退到次优可行候选 {assignment['station_id']}@{assignment['event_id']} 成功："
        f"接收 {assignment['receive']['start']}~{assignment['receive']['end']}，"
        f"转码单元 {assignment['transcode']['unit']} {assignment['transcode']['start']}~{assignment['transcode']['end']}。"
        f"回退严格按候选偏好顺序进行，各站累计占用均在台账上限内（由 verify 回放核对）。"
    )


def _build_schedule_view(assignments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for a in assignments:
        key = (a["station_id"], a["event_id"])
        group = groups.setdefault(key, {
            "station_id": a["station_id"],
            "station_name": a["station_name"],
            "event_id": a["event_id"],
            "base_station_id": a["base_station_id"],
            "window_start": a["window_start"],
            "window_end": a["window_end"],
            "window_len": a["window_end"] - a["window_start"],
            "link_rate": a["link_rate"],
            "receive_order": [],
            "transcode_jobs": [],
        })
        group["receive_order"].append({
            "package_id": a["package_id"], "order_seq": a["order_seq"], "size": a["size"],
            "start": a["receive"]["start"], "end": a["receive"]["end"], "ticks": a["receive"]["ticks"],
        })
        group["transcode_jobs"].append({
            "package_id": a["package_id"], "unit": a["transcode"]["unit"],
            "start": a["transcode"]["start"], "end": a["transcode"]["end"], "ticks": a["transcode"]["ticks"],
        })
    view = list(groups.values())
    for group in view:
        group["receive_order"].sort(key=lambda r: (r["start"], r["end"], r["package_id"]))
        group["transcode_jobs"].sort(key=lambda j: (j["unit"], j["start"], j["end"], j["package_id"]))
    view.sort(key=lambda g: (g["station_id"], g["window_start"], g["event_id"]))
    return view


def _peak_parallel(intervals: list[tuple[int, int]]) -> int:
    """区间集合的最大重叠数（诊断用；单元内合法性由 verify 按单元核对）。"""
    events: list[tuple[int, int]] = []
    for start, end in intervals:
        events.append((start, 1))
        events.append((end, -1))
    events.sort(key=lambda x: (x[0], x[1]))
    current = peak = 0
    for _, delta in events:
        current += delta
        peak = max(peak, current)
    return peak


def run_pipeline(catalog: dict[str, Any]) -> dict[str, Any]:
    packages = catalog["packages"]
    terminals = {t["terminal_id"]: t for t in catalog["terminals"]}
    stations = {s["station_id"]: s for s in catalog["stations"]}
    events = {e["event_id"]: e for e in catalog["events"]}
    events_by_terminal: dict[str, list[dict[str, Any]]] = {}
    for event in catalog["events"]:
        events_by_terminal.setdefault(event["terminal_id"], []).append(event)

    # ---- 1) 逐包静态候选评估（要求 2）----
    evaluations: dict[str, list[dict[str, Any]]] = {}
    for pkg in packages:
        cand_list: list[dict[str, Any]] = []
        terminal = terminals.get(pkg["terminal_id"])
        if terminal is not None:
            for event in sorted(events_by_terminal.get(pkg["terminal_id"], []),
                                 key=lambda e: (e["online_at"], e["event_id"])):
                for sid in catalog["base_station_routes"].get(event["base_station_id"], []):
                    station = stations.get(sid)
                    if station is not None:
                        cand_list.append(evaluate_candidate(pkg, terminal, station, event))
        evaluations[pkg["package_id"]] = cand_list

    # ---- 2) 确定性排序（要求 3）----
    ordered = sorted(
        packages,
        key=lambda p: (int(p["deadline"]), int(p["priority"]), int(p["size"]), p["package_id"]),
    )

    # ---- 运行时资源状态 ----
    link_cursor: dict[str, int] = {eid: int(e["online_at"]) for eid, e in events.items()}
    battery_used: dict[str, int] = {tid: 0 for tid in terminals}
    storage_used: dict[str, int] = {sid: int(s["storage_used"]) for sid, s in stations.items()}
    unit_free: dict[str, list[int]] = {sid: [0] * int(s["transcode_units"]) for sid, s in stations.items()}

    decisions: list[dict[str, Any]] = []
    assignments: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []
    attempt_log: dict[str, list[dict[str, Any]]] = {}

    for seq, pkg in enumerate(ordered, start=1):
        pid = pkg["package_id"]
        evas = evaluations[pid]

        order_explanation = (
            f"排程序 #{seq}：截止时刻 {pkg['deadline']}（主序 EDF），优先级 {pkg['priority']}，"
            f"体积 {pkg['size']}、暂存需求 {pkg['staging_need']}，转码工时 {pkg['transcode_ticks']} tick；"
            f"同截止时小包优先占位以提升窗口吞吐。"
        )

        terminal = terminals.get(pkg["terminal_id"])
        if terminal is None:
            decisions.append(_unmatched_decision(pkg, seq, order_explanation, evas))
            continue

        viable = [e for e in evas if e["viable"]]
        viable.sort(key=lambda e: (
            stations[e["station_id"]]["route_map"].get(e["base_station_id"], 99),
            e["station_id"], e["window_start"], e["event_id"],
        ))

        if not viable:
            decisions.append(_unmatched_decision(pkg, seq, order_explanation, evas))
            continue

        attempts: list[dict[str, Any]] = []
        selected: Optional[tuple[int, dict[str, Any], dict[str, Any]]] = None
        for option_index, eva in enumerate(viable):
            station = stations[eva["station_id"]]
            event = events[eva["event_id"]]
            recv_ticks = int(eva["recv_ticks"])
            r_start = int(link_cursor[event["event_id"]])
            r_end = r_start + recv_ticks
            blockers: list[dict[str, Any]] = []

            if r_end > int(event["window_end"]):
                blockers.append({
                    "code": "link_queue_overflow",
                    "message": f"事件 {event['event_id']} 链路串行队列已排到 {r_start}，本包需 {recv_ticks} tick，"
                               f"接收完成将在 {r_end}，晚于窗口关闭 {event['window_end']}",
                    "evidence": {"cursor_start": r_start, "recv_ticks": recv_ticks, "would_end": r_end,
                                 "window_end": event["window_end"],
                                 "overflow": r_end - int(event["window_end"])},
                })

            energy_total = int(battery_used[terminal["terminal_id"]]) + int(eva["energy_cost"])
            if energy_total > int(terminal["battery"]):
                blockers.append({
                    "code": "battery_cumulative_exhausted",
                    "message": f"终端 {terminal['terminal_id']} 系列传输累计耗电 {energy_total} 超过电量 {terminal['battery']}",
                    "evidence": {"energy_used_before": battery_used[terminal["terminal_id"]],
                                 "energy_cost": eva["energy_cost"], "energy_total": energy_total,
                                 "battery": terminal["battery"],
                                 "overflow": energy_total - int(terminal["battery"])},
                })

            storage_after = int(storage_used[station["station_id"]]) + int(pkg["staging_need"])
            if storage_after > int(station["storage_capacity"]):
                blockers.append({
                    "code": "storage_overflow",
                    "message": f"站点 {station['station_id']} 累计存储将达 {storage_after}，超过上限 {station['storage_capacity']}"
                               f"（当前累计 {storage_used[station['station_id']]}，本包需 {pkg['staging_need']}）",
                    "evidence": {"used_before": storage_used[station["station_id"]], "need": pkg["staging_need"],
                                 "storage_after": storage_after, "capacity": station["storage_capacity"],
                                 "remaining_now": int(station["storage_capacity"]) - int(storage_used[station["station_id"]]),
                                 "overflow": storage_after - int(station["storage_capacity"])},
                })

            tc_choice = _choose_unit(station, r_end, int(pkg["transcode_ticks"]),
                                     unit_free[station["station_id"]])
            tc_start = tc_end = unit_idx = None
            if tc_choice is None:
                blockers.append({
                    "code": "transcode_service_unavailable",
                    "message": f"站点 {station['station_id']} 可服务时段无法安排 {pkg['transcode_ticks']} tick 转码",
                    "evidence": {"transcode_ticks": pkg["transcode_ticks"],
                                 "service_windows": station["service_windows"]},
                })
            else:
                unit_idx, tc_start, tc_end = tc_choice
                if tc_end > int(pkg["deadline"]):
                    blockers.append({
                        "code": "deadline_miss",
                        "message": f"站点 {station['station_id']} 转码最早完成 {tc_end} 晚于截止 {pkg['deadline']}（单元 {unit_idx}）",
                        "evidence": {"unit": unit_idx, "tc_start": tc_start, "tc_end": tc_end,
                                     "deadline": pkg["deadline"],
                                     "overflow": tc_end - int(pkg["deadline"])},
                    })

            attempt = {
                "option_index": option_index,
                "station_id": station["station_id"],
                "event_id": event["event_id"],
                "route_rank": station["route_map"].get(event["base_station_id"], 99),
                "receive": {"start": r_start, "end": r_end, "ticks": recv_ticks},
                "transcode": ({"unit": unit_idx, "start": tc_start, "end": tc_end,
                               "ticks": int(pkg["transcode_ticks"])} if tc_choice is not None else None),
                "storage_after": storage_after,
                "battery_after": energy_total,
                "ok": not blockers,
                "blocker_codes": [b["code"] for b in blockers],
                "blockers": blockers,
            }
            attempts.append(attempt)
            if not blockers:
                selected = (option_index, eva, attempt)
                break

        attempt_log[pid] = attempts
        if selected is None:
            decisions.append(_unmatched_decision(pkg, seq, order_explanation, evas))
            continue

        option_index, eva, attempt = selected
        station = stations[eva["station_id"]]
        event = events[eva["event_id"]]
        recv = attempt["receive"]
        tc = attempt["transcode"]

        link_cursor[event["event_id"]] = recv["end"]
        battery_used[terminal["terminal_id"]] += int(eva["energy_cost"])
        storage_used[station["station_id"]] = attempt["storage_after"]
        unit_free[station["station_id"]][tc["unit"]] = tc["end"]

        assignment = {
            "package_id": pid,
            "order_seq": seq,
            "terminal_id": pkg["terminal_id"],
            "size": int(pkg["size"]),
            "station_id": station["station_id"],
            "station_name": station["name"],
            "event_id": event["event_id"],
            "base_station_id": event["base_station_id"],
            "window_start": event["online_at"],
            "window_end": event["window_end"],
            "link_rate": event["link_rate"],
            "receive": recv,
            "transcode": tc,
            "storage_reserved": int(pkg["staging_need"]),
            "battery_energy": int(eva["energy_cost"]),
            "deadline": int(pkg["deadline"]),
            "deadline_slack": int(pkg["deadline"]) - tc["end"],
            "conversion_key": pkg["conversion_key"],
        }
        assignments.append(assignment)

        fallback_record = None
        if option_index > 0:
            preferred = attempts[0]
            trigger = preferred["blockers"][0] if preferred["blockers"] else {
                "code": "preferred_unavailable", "message": "首选候选不可放置"}
            fallback_record = {
                "fallback_id": f"FB-{len(fallbacks) + 1:04d}",
                "package_id": pid,
                "order_seq": seq,
                "trigger_code": trigger["code"],
                "trigger_message": trigger.get("message", str(trigger)),
                "preferred": {
                    "station_id": preferred["station_id"], "event_id": preferred["event_id"],
                    "route_rank": preferred["route_rank"],
                    "blocker_codes": preferred["blocker_codes"],
                },
                "attempts": [
                    {"station_id": a["station_id"], "event_id": a["event_id"],
                     "route_rank": a["route_rank"], "ok": a["ok"],
                     "blocker_codes": a["blocker_codes"], "blockers": a["blockers"],
                     "receive": a["receive"]}
                    for a in attempts
                ],
                "selected": {
                    "station_id": assignment["station_id"], "event_id": assignment["event_id"],
                    "receive": recv, "transcode": tc,
                },
                "reason": _fallback_reason(pkg, attempts, option_index, assignment),
            }
            fallbacks.append(fallback_record)

        rationale = (
            f"选择 {station['station_id']}（经 {event['event_id']} / {event['base_station_id']}，路由优先级 "
            f"{station['route_map'].get(event['base_station_id'], 99)}）：接收 {recv['start']}~{recv['end']}"
            f"（{recv['ticks']} tick）落在窗口 [{event['online_at']},{event['window_end']}) 内；"
            f"转码单元 {tc['unit']} {tc['start']}~{tc['end']}（{tc['ticks']} tick），"
            f"截止 {pkg['deadline']} 余量 {assignment['deadline_slack']}；"
            f"存储预留 {pkg['staging_need']}，本站累计 {storage_used[station['station_id']]}/{station['storage_capacity']}。"
        )
        decisions.append({
            "package_id": pid,
            "order_seq": seq,
            "status": "scheduled",
            "order_key": {"deadline": int(pkg["deadline"]), "priority": int(pkg["priority"]),
                          "size": int(pkg["size"])},
            "order_explanation": order_explanation,
            "candidate_evaluation": evas,
            "assignment": assignment,
            "fallback": fallback_record,
            "selection_rationale": rationale + (
                f" 本包触发 {fallback_record['fallback_id']} 回退。" if fallback_record else ""),
        })

    # ---- 3) 归集未匹配原因（要求 5）----
    unmatched: list[dict[str, Any]] = []
    decision_by_pid = {d["package_id"]: d for d in decisions}
    for pkg in packages:
        decision = decision_by_pid[pkg["package_id"]]
        if decision["status"] == "scheduled":
            continue
        evas = evaluations[pkg["package_id"]]
        attempts = attempt_log.get(pkg["package_id"], [])
        details: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for eva in evas:
            for blocker in eva["blockers"]:
                key = (blocker["code"], json_safe(blocker.get("evidence")))
                key = (key[0], str(key[1]))
                if key in seen:
                    continue
                seen.add(key)
                details.append({"class": _reason_class_for_code(blocker["code"]), **blocker})
        for attempt in attempts:
            for blocker in attempt["blockers"]:
                key = (blocker["code"], str(json_safe(blocker.get("evidence"))))
                if key in seen:
                    continue
                seen.add(key)
                details.append({"class": _reason_class_for_code(blocker["code"]), **blocker})

        # 包级缺失条件判定（漏斗口径，不能把某个次选站点的阻断当成整包结论）：
        # 1) 能力缺失：可达候选中没有任何一个通过编解码/采样能力；
        # 2) 容量不足：具备能力的候选在静态容量门（暂存/电量）或动态放置上被容量阻断；
        # 3) 窗口过期：具备能力（且容量门可过）的候选在链路长度/截止/服务时段上失败，
        #    或动态串行队列/转码截止导致放置失败。
        hits: set[str] = set()
        codec_pass = [e for e in evas if e["checks"]["codec_ok"]]
        if not evas:
            hits.add(R_CAPABILITY)
            details.insert(0, {
                "class": R_CAPABILITY, "code": "no_reachable_station",
                "message": f"终端 {pkg['terminal_id']} 的上线窗口所连基站没有任何边缘站台账路由",
                "evidence": {"terminal_id": pkg["terminal_id"]},
            })
        elif not codec_pass:
            hits.add(R_CAPABILITY)
        else:
            capacity_gate_failed = any(
                not (e["checks"]["storage_static"] and e["checks"]["battery_static"])
                for e in codec_pass
            )
            time_gate_failed = any(
                not (e["checks"]["window_fit"] and e["checks"]["deadline_theory"])
                for e in codec_pass
            )
            dynamic_capacity = any(
                code in {"storage_overflow", "battery_cumulative_exhausted"}
                for attempt in attempts for code in attempt["blocker_codes"]
            )
            dynamic_time = any(
                code in {"link_queue_overflow", "deadline_miss", "transcode_service_unavailable"}
                for attempt in attempts for code in attempt["blocker_codes"]
            )
            if capacity_gate_failed or dynamic_capacity:
                hits.add(R_CAPACITY)
            if time_gate_failed or dynamic_time:
                hits.add(R_WINDOW)
            if not hits:
                # 理论上不会发生（无可行候选才会进入此分支），兜底归为窗口过期。
                hits.add(R_WINDOW)

        primary = next((cls for cls in PRIMARY_PRECEDENCE if cls in hits), R_WINDOW)
        all_reasons = [cls for cls in PRIMARY_PRECEDENCE if cls in hits]
        note = _ops_note(pkg, primary, details)
        unmatched.append({
            "package_id": pkg["package_id"],
            "terminal_id": pkg["terminal_id"],
            "title": pkg.get("title", ""),
            "data_kind": pkg.get("data_kind"),
            "priority": pkg["priority"],
            "deadline": pkg["deadline"],
            "conversion_key": pkg["conversion_key"],
            "primary_reason": primary,
            "primary_reason_label": {
                R_CAPABILITY: "能力缺失", R_CAPACITY: "容量不足", R_WINDOW: "窗口过期",
            }[primary],
            "all_reasons": all_reasons,
            "reason_details": json_safe(details),
            "ops_note": note,
        })
        decision["primary_reason"] = primary
        decision["all_reasons"] = all_reasons
        decision["reason_details"] = json_safe(details)
        decision["ops_note"] = note

    # ---- 4) 逐站逐窗口账目（要求 4/7）----
    schedule_view = _build_schedule_view(assignments)
    station_accounts = _build_station_accounts(catalog, assignments)
    terminal_accounts = _build_terminal_accounts(catalog, assignments, battery_used)

    summary = {
        "packages_total": len(packages),
        "packages_scheduled": len(assignments),
        "packages_unmatched": len(unmatched),
        "fallback_count": len(fallbacks),
        "stations_used": len({a["station_id"] for a in assignments}),
        "windows_used": len({a["event_id"] for a in assignments}),
        "unmatched_by_primary": {
            R_CAPABILITY: sum(1 for u in unmatched if u["primary_reason"] == R_CAPABILITY),
            R_CAPACITY: sum(1 for u in unmatched if u["primary_reason"] == R_CAPACITY),
            R_WINDOW: sum(1 for u in unmatched if u["primary_reason"] == R_WINDOW),
        },
        "total_storage_reserved": sum(int(a["storage_reserved"]) for a in assignments),
        "total_transcode_unit_ticks": sum(int(a["transcode"]["ticks"]) for a in assignments),
    }

    return {
        "schema_version": "1.0",
        "kind": "edgeops_plan",
        "scheduling_rules": SCHEDULING_RULES,
        "summary": summary,
        "package_decisions": decisions,
        "schedule_by_station_window": schedule_view,
        "station_accounts": station_accounts,
        "terminal_accounts": terminal_accounts,
        "fallbacks": fallbacks,
        "unmatched": unmatched,
    }


def _build_station_accounts(catalog: dict[str, Any], assignments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events_index = {e["event_id"]: e for e in catalog["events"]}
    link_usage: dict[str, int] = {}
    for a in assignments:
        link_usage[a["event_id"]] = link_usage.get(a["event_id"], 0) + int(a["receive"]["ticks"])

    accounts = []
    for station in sorted(catalog["stations"], key=lambda s: s["station_id"]):
        sid = station["station_id"]
        mine = [a for a in assignments if a["station_id"] == sid]
        reserved = sum(int(a["storage_reserved"]) for a in mine)
        tc_ticks = sum(int(a["transcode"]["ticks"]) for a in mine)
        total_used = int(station["storage_used"]) + reserved

        window_map: dict[str, dict[str, Any]] = {}
        for a in mine:
            w = window_map.setdefault(a["event_id"], {
                "event_id": a["event_id"], "base_station_id": a["base_station_id"],
                "window_start": a["window_start"], "window_end": a["window_end"],
                "package_count": 0, "storage_reserved": 0, "transcode_unit_ticks": 0,
                "receive_ticks_used": 0, "packages": [],
            })
            w["package_count"] += 1
            w["storage_reserved"] += int(a["storage_reserved"])
            w["transcode_unit_ticks"] += int(a["transcode"]["ticks"])
            w["receive_ticks_used"] += int(a["receive"]["ticks"])
            w["packages"].append(a["package_id"])

        windows_out = []
        for event_id, w in sorted(window_map.items(), key=lambda kv: (kv[1]["window_start"], kv[0])):
            event = events_index.get(event_id, {})
            w["link_window_len"] = int(event.get("window_len", w["window_end"] - w["window_start"]))
            w["link_total_receive_ticks_all_stations"] = link_usage.get(event_id, w["receive_ticks_used"])
            w["link_fits"] = w["link_total_receive_ticks_all_stations"] <= w["link_window_len"]
            windows_out.append(w)

        peak_parallel = _peak_parallel([(a["transcode"]["start"], a["transcode"]["end"]) for a in mine])
        accounts.append({
            "station_id": sid,
            "station_name": station["name"],
            "storage_capacity": int(station["storage_capacity"]),
            "storage_ledger_used": int(station["storage_used"]),
            "storage_reserved_scheduled": reserved,
            "storage_total_used": total_used,
            "storage_remaining": int(station["storage_capacity"]) - total_used,
            "storage_within_limit": total_used <= int(station["storage_capacity"]),
            "transcode_units_configured": int(station["transcode_units"]),
            "transcode_unit_ticks_total": tc_ticks,
            "transcode_peak_parallel": peak_parallel,
            "package_count": len(mine),
            "windows": windows_out,
        })
    return accounts


def _build_terminal_accounts(catalog: dict[str, Any], assignments: list[dict[str, Any]],
                             battery_used: dict[str, int]) -> list[dict[str, Any]]:
    accounts = []
    for terminal in sorted(catalog["terminals"], key=lambda t: t["terminal_id"]):
        tid = terminal["terminal_id"]
        mine = [a for a in assignments if a["terminal_id"] == tid]
        used = int(battery_used.get(tid, sum(int(a["battery_energy"]) for a in mine)))
        accounts.append({
            "terminal_id": tid,
            "name": terminal["name"],
            "battery": int(terminal["battery"]),
            "battery_used": used,
            "battery_remaining": int(terminal["battery"]) - used,
            "battery_within_limit": used <= int(terminal["battery"]),
            "package_count": len(mine),
        })
    return accounts
