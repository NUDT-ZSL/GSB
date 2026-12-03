"""按跳汇总报表与逐跳记录。"""

from .model import HOPS, TERMINALS


def build_hop_report(engine_state):
    calls = list(engine_state["calls"].values())
    report = {"position": engine_state["position"], "hops": {}}
    for hop_index, hop_name in enumerate(HOPS):
        touched = [call for call in calls if _hop_touched(call, hop_index)]
        total_calls = len(calls)
        retry_attempts = sum(call["retry_attempts"][hop_index] for call in calls)
        retry_calls = sum(1 for call in calls if call["retry_attempts"][hop_index] > 0)
        delays = [
            item["delay_ms"]
            for call in calls
            for item in call["retry_delays"]
            if item["hop"] == hop_index + 1 and item["delay_ms"] is not None
        ]
        terminal_distribution = {terminal: 0 for terminal in TERMINALS}
        for call in calls:
            if call["terminal"] is not None and call["terminal_hop"] == hop_index + 1:
                terminal_distribution[call["terminal"]] += 1
        exhausted_calls = [
            call for call in calls if call["exhausted_before_terminal"][hop_index]
        ]
        report["hops"][hop_name] = {
            "hop_index": hop_index + 1,
            "allocation_total": sum(call["allocation"][hop_index] for call in calls),
            "remaining_total": sum(call["remaining"][hop_index] for call in calls),
            "retry_attempts": retry_attempts,
            "retry_call_count": retry_calls,
            "retry_rate": _safe_ratio(retry_calls, total_calls),
            "retry_arrival_delay_ms": {
                "samples": len(delays),
                "min": min(delays) if delays else None,
                "max": max(delays) if delays else None,
                "avg": round(sum(delays) / len(delays), 3) if delays else None,
            },
            "terminal_distribution": terminal_distribution,
            "budget_exhausted_before_terminal": bool(exhausted_calls),
            "exhausted_call_ratio": _safe_ratio(len(exhausted_calls), total_calls),
            "exhausted_call_ids": [call["call_id"] for call in exhausted_calls],
            "touched_call_count": len(touched),
        }
    report["hotspot_hop"] = _find_hotspot(report)
    return report


def build_per_call_records(engine_state):
    records = []
    for call_id in sorted(engine_state["calls"]):
        call = engine_state["calls"][call_id]
        records.append({
            "call_id": call_id,
            "start_time": call["start_time"],
            "allocation": {HOPS[idx]: call["allocation"][idx] for idx in range(3)},
            "remaining": {HOPS[idx]: call["remaining"][idx] for idx in range(3)},
            "retry_attempts": {HOPS[idx]: call["retry_attempts"][idx] for idx in range(3)},
            "exhausted_before_terminal": {
                HOPS[idx]: call["exhausted_before_terminal"][idx] for idx in range(3)
            },
            "terminal": call["terminal"],
            "terminal_time": call["terminal_time"],
            "terminal_hop": call["terminal_hop"],
            "terminal_basis": call["terminal_basis"],
            "ignored_retries": call["ignored_retries"],
            "trajectory": call["trajectory"],
        })
    return records


def _hop_touched(call, hop_index):
    return any(entry["hop"] == hop_index + 1 for entry in call["trajectory"])


def _safe_ratio(numerator, denominator):
    if denominator == 0:
        return 0.0
    return round(numerator / denominator, 6)


def _find_hotspot(report):
    candidates = []
    for hop_name, hop_report in report["hops"].items():
        candidates.append((
            hop_report["exhausted_call_ratio"],
            hop_report["retry_rate"],
            hop_report["retry_attempts"],
            hop_name,
        ))
    return sorted(candidates, reverse=True)[0][3]
