from __future__ import annotations

from decimal import ROUND_CEILING, Decimal
from typing import Any

from .accounting import decimal_ratio
from .common import D
from .loader import InputBundle


ZERO = Decimal("0")
HALF = Decimal("0.5")


def _ceil_increment(value: Decimal, increment: Decimal) -> Decimal:
    if value <= 0:
        return increment
    multiples = (value / increment).to_integral_value(rounding=ROUND_CEILING)
    return multiples * increment


def build_advice(bundle: InputBundle, result: dict[str, Any]) -> dict[str, Any]:
    accounts = result["accounts"]
    group_rows: dict[tuple[str, str], dict[str, Any]] = {}
    cabin_rows: dict[str, dict[str, Any]] = {}

    def ensure_group(cabin_id: str, priority: str) -> dict[str, Any]:
        key = (cabin_id, priority)
        if key not in group_rows:
            cabin = bundle.cabins.get(cabin_id)
            group_rows[key] = {
                "cabin_id": cabin_id,
                "cabin_name": cabin.cabin_name if cabin else cabin_id,
                "cargo_category": cabin.cargo_category if cabin else "",
                "priority": priority,
                "total": 0,
                "sent": 0,
                "dropped": 0,
                "timeout": 0,
                "queue_wait_sum": ZERO,
                "queue_wait_count": 0,
                "sent_wait_sum": ZERO,
                "sent_wait_count": 0,
                "max_queue_wait": ZERO,
                "peak_queue_length": int(result["group_peak_queue_length"].get(f"{cabin_id}|{priority}", 0)),
                "window_ids": set(),
                "drop_sequence_nos": [],
                "timeout_sequence_nos": [],
                "sent_sequence_nos": [],
            }
        return group_rows[key]

    def ensure_cabin(cabin_id: str) -> dict[str, Any]:
        if cabin_id not in cabin_rows:
            cabin = bundle.cabins.get(cabin_id)
            cabin_rows[cabin_id] = {
                "cabin_id": cabin_id,
                "cabin_name": cabin.cabin_name if cabin else cabin_id,
                "total": 0,
                "sent": 0,
                "dropped": 0,
                "timeout": 0,
                "queue_wait_sum": ZERO,
                "queue_wait_count": 0,
                "peak_queue_length": 0,
                "window_ids": set(),
            }
        return cabin_rows[cabin_id]

    for account in accounts:
        cabin_id = str(account["cabin_id"])
        priority = str(account["priority"])
        group = ensure_group(cabin_id, priority)
        cabin_stat = ensure_cabin(cabin_id)
        group["total"] += 1
        cabin_stat["total"] += 1
        status = str(account["final_status"])
        wait = account.get("queue_wait_seconds")
        wait_value = D(wait) if wait is not None else None
        if wait_value is not None:
            group["queue_wait_sum"] += wait_value
            group["queue_wait_count"] += 1
            cabin_stat["queue_wait_sum"] += wait_value
            cabin_stat["queue_wait_count"] += 1
            group["max_queue_wait"] = max(group["max_queue_wait"], wait_value)
        window_id = account.get("disposition_window_id") or account.get("window_id")
        if window_id:
            group["window_ids"].add(str(window_id))
            cabin_stat["window_ids"].add(str(window_id))

        if status == "SENT":
            group["sent"] += 1
            cabin_stat["sent"] += 1
            group["sent_sequence_nos"].append(int(account["sequence_no"]))
            if wait_value is not None:
                group["sent_wait_sum"] += wait_value
                group["sent_wait_count"] += 1
            if account.get("window_id"):
                group["window_ids"].add(str(account["window_id"]))
        elif status == "DROPPED":
            group["dropped"] += 1
            cabin_stat["dropped"] += 1
            group["drop_sequence_nos"].append(int(account["sequence_no"]))
        elif status == "TIMEOUT":
            group["timeout"] += 1
            cabin_stat["timeout"] += 1
            group["timeout_sequence_nos"].append(int(account["sequence_no"]))

    group_statistics: list[dict[str, Any]] = []
    for key in sorted(group_rows):
        row = group_rows[key]
        total = int(row["total"])
        avg_wait = (
            row["queue_wait_sum"] / Decimal(row["queue_wait_count"])
            if row["queue_wait_count"]
            else None
        )
        avg_sent_wait = (
            row["sent_wait_sum"] / Decimal(row["sent_wait_count"])
            if row["sent_wait_count"]
            else None
        )
        group_statistics.append(
            {
                "cabin_id": row["cabin_id"],
                "cabin_name": row["cabin_name"],
                "cargo_category": row["cargo_category"],
                "priority": row["priority"],
                "total_events": total,
                "sent_count": row["sent"],
                "dropped_count": row["dropped"],
                "timeout_count": row["timeout"],
                "drop_rate": decimal_ratio(row["dropped"], total),
                "timeout_rate": decimal_ratio(row["timeout"], total),
                "average_queue_wait_seconds": format(avg_wait.quantize(Decimal("0.001")), "f") if avg_wait is not None else None,
                "average_sent_queue_wait_seconds": format(avg_sent_wait.quantize(Decimal("0.001")), "f") if avg_sent_wait is not None else None,
                "max_queue_wait_seconds": format(row["max_queue_wait"].quantize(Decimal("0.001")), "f"),
                "peak_queue_length": row["peak_queue_length"],
                "affected_window_ids": sorted(row["window_ids"]),
                "drop_sequence_nos": sorted(row["drop_sequence_nos"]),
                "timeout_sequence_nos": sorted(row["timeout_sequence_nos"]),
                "sent_sequence_nos": sorted(row["sent_sequence_nos"]),
            }
        )

    cabin_statistics: list[dict[str, Any]] = []
    for cabin_id in sorted(cabin_rows):
        row = cabin_rows[cabin_id]
        total = int(row["total"])
        avg_wait = (
            row["queue_wait_sum"] / Decimal(row["queue_wait_count"])
            if row["queue_wait_count"]
            else None
        )
        cabin_statistics.append(
            {
                "cabin_id": cabin_id,
                "cabin_name": row["cabin_name"],
                "total_events": total,
                "sent_count": row["sent"],
                "dropped_count": row["dropped"],
                "timeout_count": row["timeout"],
                "drop_rate": decimal_ratio(row["dropped"], total),
                "timeout_rate": decimal_ratio(row["timeout"], total),
                "average_queue_wait_seconds": format(avg_wait.quantize(Decimal("0.001")), "f") if avg_wait is not None else None,
                "window_ids": sorted(row["window_ids"]),
            }
        )

    over_windows = [window for window in result["window_accounts"] if window["verdict"] == "OVER_LIMIT"]
    queue_full_drops = [d for d in result["drop_records"] if d["reason_code"] == "queue_full"]
    token_drops = [d for d in result["drop_records"] if d["reason_code"] == "token_insufficient"]
    timeout_records = result["timeout_records"]
    current_queue_capacity = bundle.configs[-1].queue_capacity
    current_burst = bundle.configs[0].burst_capacity

    max_group_arrival = max(
        (int(obs["arrival_count"]) for obs in result["pressure_observations"]),
        default=0,
    )
    max_post_group_queue = max(
        (int(obs["queue_length_after_group"]) for obs in result["pressure_observations"]),
        default=0,
    )
    max_queue_after_enforcement = max(
        (
            int(obs.get("queue_length_after_enforcement", obs["queue_length_after_group"]))
            for obs in result["pressure_observations"]
        ),
        default=0,
    )
    suggested_queue_capacity = max(
        current_queue_capacity + 4,
        int(result["peak_raw_queue_length"]) + 3,
        max_post_group_queue + 2,
        max_queue_after_enforcement + 2,
        max_group_arrival + 2,
    )
    suggested_burst = _ceil_increment(
        Decimal(max(max_post_group_queue, max_group_arrival)) + ONE_HEADROOM,
        HALF,
    )
    suggested_burst_text = format(suggested_burst, "f")
    if suggested_burst < bundle.configs[0].burst_capacity:
        suggested_burst_text = format(bundle.configs[0].burst_capacity, "f")

    recommendations: list[dict[str, Any]] = []

    if queue_full_drops or result["capacity_triggers"]:
        evidence_cabins = sorted({d["cabin_id"] for d in queue_full_drops})
        evidence_windows = sorted({d["window_id"] for d in queue_full_drops})
        trigger_seqs = [t["trigger_sequence_no"] for t in result["capacity_triggers"]]
        recommendations.append(
            {
                "recommendation_id": "REC-QUEUE-CAPACITY-01",
                "parameter": "queue_capacity",
                "current_value": current_queue_capacity,
                "suggested_value": int(suggested_queue_capacity),
                "priority": "HIGH",
                "action": "下一次集中到港前将限速队列上限调大，并按舱位设置可观测队列水位告警。",
                "basis_statistics": {
                    "capacity_trigger_count": len(result["capacity_triggers"]),
                    "queue_full_drop_count": len(queue_full_drops),
                    "global_peak_queue_length": result["peak_queue_length"],
                    "peak_raw_queue_length_before_eviction": result["peak_raw_queue_length"],
                    "max_post_group_queue_length": max_post_group_queue,
                    "max_queue_after_enforcement": max_queue_after_enforcement,
                    "max_same_time_arrival": max_group_arrival,
                    "trigger_sequence_nos": trigger_seqs,
                    "drop_ids": [d["drop_id"] for d in queue_full_drops],
                },
                "evidence_cabin_ids": evidence_cabins,
                "evidence_window_ids": evidence_windows,
                "rationale": (
                    f"本次在 {len(result['capacity_triggers'])} 次入队触发上限，"
                    f"并产生 {len(queue_full_drops)} 条 queue_full 丢弃；"
                    f"最大同刻到达 {max_group_arrival} 条，容量裁决后队列峰值 {max_queue_after_enforcement}，"
                    f"建议上限取 {suggested_queue_capacity}，覆盖整批突发并为优先级重排保留余量。"
                ),
            }
        )

    if token_drops or any(w["verdict"] == "OVER_LIMIT" for w in result["window_accounts"]):
        evidence_cabins = sorted({d["cabin_id"] for d in token_drops} | {
            cabin for window in over_windows for cabin in window["cabin_breakdown"]
        })
        evidence_windows = sorted(
            {d["window_id"] for d in token_drops} | {w["window_id"] for w in over_windows}
        )
        recommendations.append(
            {
                "recommendation_id": "REC-BURST-CAPACITY-01",
                "parameter": "burst_capacity",
                "current_value": format(current_burst, "f"),
                "suggested_value": suggested_burst_text,
                "priority": "MEDIUM",
                "action": (
                    "将初始突发容量提高到建议值，同时把同一时刻到港事件按 0.5–1 秒粒度打散；"
                    "若窗口仍越界，应在合同允许范围内提高补充速率或提前开始整形。"
                ),
                "basis_statistics": {
                    "token_insufficient_drop_count": len(token_drops),
                    "token_drop_ids": [d["drop_id"] for d in token_drops],
                    "max_arrival_group_size": max_group_arrival,
                    "max_post_group_queue_length": max_post_group_queue,
                    "over_window_ids": [w["window_id"] for w in over_windows],
                    "over_window_token_consumed": {
                        w["window_id"]: w["token_consumed"] for w in over_windows
                    },
                    "over_window_excess_tokens": {
                        w["window_id"]: w["excess_tokens"] for w in over_windows
                    },
                },
                "evidence_cabin_ids": evidence_cabins,
                "evidence_window_ids": evidence_windows,
                "rationale": (
                    f"突发组最大同刻到达 {max_group_arrival} 条，组后队列峰值 {max_post_group_queue}；"
                    f"令牌不足丢弃 {len(token_drops)} 条，越界窗口 {[w['window_id'] for w in over_windows]}。"
                    f"建议突发容量至少覆盖组后待整形量并加 1 个令牌余量，取值 {suggested_burst_text}。"
                ),
            }
        )

    aging_groups = [
        row
        for row in group_statistics
        if int(row["timeout_count"]) > 0 or Decimal(row["average_queue_wait_seconds"] or "0") >= Decimal("5")
    ]
    if aging_groups:
        recommendations.append(
            {
                "recommendation_id": "REC-AGING-PRIORITY-01",
                "parameter": "priority_aging_and_timeout",
                "current_value": "static_priority_order",
                "suggested_value": "low_priority_age_boost_and_shorter_freshness",
                "priority": "HIGH" if timeout_records else "MEDIUM",
                "action": (
                    "对低优先级但采集时刻最早的事件增加老化提权；超时事件立即转人工补录，"
                    "不要继续占用队列和令牌。"
                ),
                "basis_statistics": {
                    "timeout_count": len(timeout_records),
                    "timeout_ids": [item["timeout_id"] for item in timeout_records],
                    "timeout_sequence_nos": [item["sequence_no"] for item in timeout_records],
                    "groups": [
                        {
                            "cabin_id": row["cabin_id"],
                            "priority": row["priority"],
                            "timeout_rate": row["timeout_rate"],
                            "average_queue_wait_seconds": row["average_queue_wait_seconds"],
                            "max_queue_wait_seconds": row["max_queue_wait_seconds"],
                            "affected_window_ids": row["affected_window_ids"],
                        }
                        for row in aging_groups
                    ],
                },
                "evidence_cabin_ids": sorted({row["cabin_id"] for row in aging_groups}),
                "evidence_window_ids": sorted({
                    window_id
                    for row in aging_groups
                    for window_id in row["affected_window_ids"]
                }),
                "rationale": "超时与长等待集中在下列舱位/优先级组，扩容队列会延长旧事件等待，必须配合老化和超时转出。",
            }
        )

    window_recommendations = []
    for window in over_windows:
        required_rate = Decimal(window["average_token_rate"])
        spread_seconds = max(
            ZERO,
            D(window["token_consumed"]) / bundle.configs[0].contract_rate
            - D(window["window_seconds"]),
        )
        window_recommendations.append(
            {
                "window_id": window["window_id"],
                "cabin_ids": sorted(window["cabin_breakdown"]),
                "observed_average_token_rate": window["average_token_rate"],
                "contract_rate": window["contract_rate"],
                "excess_tokens": window["excess_tokens"],
                "cause_sequence_nos": window["cause_event_sequence_nos"],
                "suggested_spread_extra_seconds": format(
                    _ceil_increment(spread_seconds, Decimal("0.5")), "f"
                ),
                "action": "将成因事件向相邻窗口打散，或在合同版本允许时上调核验速率；不得用事后补录集中重放。",
            }
        )

    return {
        "advice_id": "ADVICE-NEXT-PEAK-001",
        "scope": "next_concentrated_arrival",
        "seed_reference": result.get("seed"),
        "generated_from_run_id": result["run_id"],
        "group_statistics": group_statistics,
        "cabin_statistics": cabin_statistics,
        "window_compliance": result["window_accounts"],
        "parameter_recommendations": recommendations,
        "window_spread_recommendations": window_recommendations,
        "suggested_next_config": {
            "queue_capacity": int(suggested_queue_capacity),
            "burst_capacity": suggested_burst_text,
            "token_refill_rate": format(bundle.configs[0].token_refill_rate, "f"),
            "window_seconds": format(bundle.configs[0].window_seconds, "f"),
            "note": "建议值由本次账目统计推导；速率是否上调需以链路合同新版本为准。",
        },
        "conservation_ok": result["conservation_ok"],
    }


ONE_HEADROOM = Decimal("1")
