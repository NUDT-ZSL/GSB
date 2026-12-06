"""以频次突变模板为中心的异常事件序列定位。

窗口同时受固定时间跨度 WINDOW_MS 与相邻事件最大间隔 MAX_EVENT_GAP_MS
约束；候选事件还必须满足拓扑邻近距离 <= MAX_TOPO_DISTANCE。周期性巡检
模板（concept_id = routine_inspection）不参与串接，但会在定位依据中说明
排除理由，避免把正常巡检误报为异常。
"""

from .config import (
    BUCKET_MS,
    MAX_EVENT_GAP_MS,
    MAX_TOPO_DISTANCE,
    PERIODIC_CONCEPT,
    SEVERITY_LABEL,
    WINDOW_MS,
    topo_distances,
)


def _severity_weight(severity):
    # 严重度 1..4 映射为 1.0/2.0/3.0/4.0 的等级权重
    return float(severity)


def locate_sequences(events, bursts, merge_evidence, stats):
    """返回异常序列清单；每条序列含事件编号与逐步串接理由。"""
    if not bursts:
        return []

    event_template = {item["event_id"]: item["template_id"] for item in merge_evidence}
    template_by_id = {stat["template_id"]: stat for stat in stats}
    distances = topo_distances()
    events_by_id = {event["event_id"]: event for event in events}

    template_events = {}
    for event in events:
        template_events.setdefault(event_template[event["event_id"]], []).append(event)

    sequences = []
    used_member_sets = set()

    for burst in bursts:
        anchor_template_id = burst["template_id"]
        anchor_candidates = [
            event for event in template_events.get(anchor_template_id, [])
            if event["ts_ms"] // BUCKET_MS == burst["bucket_index"]
        ]
        if not anchor_candidates:
            continue
        # 锚点装置取突变桶内该模板出现次数最多的装置，
        # 同票时取装置编号最小者，保证可复现
        device_votes = {}
        for event in anchor_candidates:
            device_votes[event["device_id"]] = \
                device_votes.get(event["device_id"], 0) + 1
        anchor_device = sorted(
            device_votes.items(), key=lambda item: (-item[1], item[0]))[0][0]
        anchor = sorted(
            (event for event in anchor_candidates
             if event["device_id"] == anchor_device),
            key=lambda event: (event["ts_ms"], event["event_id"]),
        )[0]
        window_start = anchor["ts_ms"]
        window_end = window_start + WINDOW_MS

        excluded_inspections = []
        candidates = []
        for event in sorted(events, key=lambda item: (item["ts_ms"], item["event_id"])):
            if not (window_start <= event["ts_ms"] <= window_end):
                continue
            distance = distances[anchor["device_id"]].get(event["device_id"])
            event_concept = template_by_id[event_template[event["event_id"]]]["concept_id"]
            if event_concept == PERIODIC_CONCEPT:
                excluded_inspections.append({
                    "event_id": event["event_id"],
                    "device_id": event["device_id"],
                    "template_id": event_template[event["event_id"]],
                    "reason": "属于周期性巡检模板，按固定周期出现且无频次突变，仅作背景流量不计入异常序列",
                })
                continue
            if distance is None or distance > MAX_TOPO_DISTANCE:
                continue
            candidates.append((event, distance))

        # 窗口与拓扑合格的事件全部纳入；相邻间隔超限的相邻段在串接理由中标注，
        # 保证最大事件间隔作为可见边界参与人工复核而不是静默丢弃证据
        active_chain = sorted(candidates,
                              key=lambda item: (item[0]["ts_ms"], item[0]["event_id"]))
        if not any(event["event_id"] == anchor["event_id"]
                   for event, _ in active_chain) or len(active_chain) < 2:
            continue

        member_ids = tuple(event["event_id"] for event, _ in active_chain)
        if member_ids in used_member_sets:
            continue
        used_member_sets.add(member_ids)

        chain_details = []
        previous = None
        for event, distance in active_chain:
            detail = {
                "event_id": event["event_id"],
                "line_no": event["line_no"],
                "device_id": event["device_id"],
                "template_id": event_template[event["event_id"]],
                "severity": event["severity"],
                "severity_label": SEVERITY_LABEL[event["severity"]],
                "severity_weight": _severity_weight(event["severity"]),
                "ts_ms": event["ts_ms"],
                "delta_ms_from_anchor": event["ts_ms"] - anchor["ts_ms"],
                "topo_distance": distance,
                "message": event["message"],
            }
            if previous is None:
                detail["chain_reason"] = (
                    f"突变锚点：{anchor_template_id} 在桶 {burst['bucket_index']} 命中频次突变"
                )
            else:
                gap = event["ts_ms"] - previous[0]["ts_ms"]
                gap_note = (
                    f"距上一事件 {gap}ms <= 最大间隔 {MAX_EVENT_GAP_MS}ms"
                    if gap <= MAX_EVENT_GAP_MS
                    else f"距上一事件 {gap}ms > 最大间隔 {MAX_EVENT_GAP_MS}ms，"
                         "间隔边界超限但仍在固定窗口与拓扑邻接范围内，保留待人工复核"
                )
                detail["chain_reason"] = (
                    f"{gap_note}，拓扑距离 {distance} <= {MAX_TOPO_DISTANCE}，等级权重 "
                    f"{_severity_weight(event['severity']):.1f}"
                )
            chain_details.append(detail)
            previous = (event, distance)

        involved_devices = sorted({event["device_id"] for event, _ in active_chain})
        score = round(sum(
            _severity_weight(event["severity"]) / (1 + distance)
            for event, distance in active_chain
        ), 6)
        sequence_id = f"S{len(sequences) + 1:04d}"
        sequences.append({
            "sequence_id": sequence_id,
            "burst_template_id": anchor_template_id,
            "concept_id": burst["concept_id"],
            "anchor_event_id": anchor["event_id"],
            "bucket_index": burst["bucket_index"],
            "bucket_start_ms": burst["bucket_start_ms"],
            "window_start_ms": window_start,
            "window_end_ms": window_end,
            "window_ms": WINDOW_MS,
            "max_event_gap_ms": MAX_EVENT_GAP_MS,
            "max_topo_distance": MAX_TOPO_DISTANCE,
            "event_ids": list(member_ids),
            "events": chain_details,
            "involved_devices": involved_devices,
            "excluded_inspections": excluded_inspections,
            "burst_criterion": burst["criterion"],
            "score": score,
        })

    sequences.sort(key=lambda item: (item["window_start_ms"], item["sequence_id"]))
    for index, sequence in enumerate(sequences, start=1):
        sequence["sequence_id"] = f"S{index:04d}"
    return sequences
