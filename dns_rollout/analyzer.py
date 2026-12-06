"""Core attribution, correlation, causal inference and adjudication."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .consistency import build_consistency
from .domain import DECISION_LABELS, is_resolution_error_alert
from .io_utils import write_json, write_jsonl
from .loader import LoadResult


@dataclass(frozen=True)
class AnalysisOptions:
    grace_seconds: float = 30.0
    causal_window_seconds: float = 120.0
    service_id: str | None = None
    release_filter: tuple[str, ...] = ()


def _event_ref(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event.get("event_id"),
        "sequence": event.get("sequence"),
        "event_type": event.get("event_type"),
        "logical_time": event.get("logical_time"),
        "batch_id": event.get("batch_id"),
        "release_id": event.get("release_id"),
    }


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def _severity_score(severity: str | None) -> float:
    from .domain import SEVERITY_SCORES

    return float(SEVERITY_SCORES.get((severity or "").lower(), 0.4))


def _conflict_sort_key(batch_seq_by_key: dict[tuple[str, str], int | None]):
    def key(conflict: dict[str, Any]):
        seq = batch_seq_by_key.get(
            (conflict["release_id"], conflict.get("primary_batch_id"))
        )
        return (
            conflict["release_id"],
            seq is None,
            seq if seq is not None else 10**18,
            conflict.get("primary_batch_id") or "",
            conflict["instance_id"],
        )

    return key


def _filter_release(load_result: LoadResult, options: AnalysisOptions) -> tuple[
    list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
]:
    if not options.release_filter:
        return load_result.batch_events, load_result.alerts, load_result.mappings
    allowed = set(options.release_filter)
    return (
        [event for event in load_result.batch_events if event.get("release_id") in allowed],
        [alert for alert in load_result.alerts if alert.get("release_id") in allowed],
        [mapping for mapping in load_result.mappings if mapping.get("release_id") in allowed],
    )


def _build_attribution(
    events: list[dict[str, Any]],
    mappings: list[dict[str, Any]],
) -> tuple[
    list[dict[str, Any]],
    dict[tuple[str, str], dict[str, Any]],
    dict[tuple[str, str], list[dict[str, Any]]],
    list[dict[str, Any]],
]:
    mapping_by_instance: dict[tuple[str, str], dict[str, Any]] = {
        (mapping["release_id"], mapping["instance_id"]): mapping for mapping in mappings
    }
    mapping_count_by_batch: dict[tuple[str, str], int] = defaultdict(int)
    for mapping in mappings:
        mapping_count_by_batch[(mapping["release_id"], mapping["batch_id"])] += 1

    events_by_instance: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    events_by_batch: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    batch_seq_by_key: dict[tuple[str, str], int | None] = {}
    for event in events:
        instance_key = (event["release_id"], event["instance_id"])
        batch_key = (event["release_id"], event["batch_id"])
        events_by_instance[instance_key].append(event)
        events_by_batch[batch_key].append(event)
        if event.get("batch_seq") is not None:
            batch_seq_by_key.setdefault(batch_key, event["batch_seq"])

    for mapping in mappings:
        batch_key = (mapping["release_id"], mapping["batch_id"])
        if mapping.get("batch_seq") is not None:
            batch_seq_by_key.setdefault(batch_key, mapping["batch_seq"])

    batch_windows: dict[tuple[str, str], tuple[Any, Any]] = {}
    for batch_key, batch_events in events_by_batch.items():
        created_times = [e["logical_time"] for e in batch_events if e["event_type"] == "created"]
        terminated_times = [e["logical_time"] for e in batch_events if e["event_type"] == "terminated"]
        start = min(created_times) if created_times else min(e["logical_time"] for e in batch_events)
        end = max(terminated_times) if terminated_times else None
        batch_windows[batch_key] = (start, end)

    conflicts: list[dict[str, Any]] = []
    instance_records: dict[tuple[str, str], dict[str, Any]] = {}
    governed_by_batch: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    excluded_by_batch: dict[tuple[str, str], list[str]] = defaultdict(list)

    for instance_key in sorted(events_by_instance, key=lambda key: (key[0], key[1])):
        release_id, instance_id = instance_key
        instance_events = sorted(
            events_by_instance[instance_key],
            key=lambda event: (event["logical_time"], event["sequence"]),
        )
        batch_keys = sorted({(e["release_id"], e["batch_id"]) for e in instance_events})
        batch_ids = sorted({batch_id for _, batch_id in batch_keys})
        all_sequences = [event["sequence"] for event in instance_events]

        creates = [e for e in instance_events if e["event_type"] == "created"]
        ready_events = [e for e in instance_events if e["event_type"] == "ready"]
        probe_events = [e for e in instance_events if e["event_type"] == "probe_failed"]
        terminated_events = [e for e in instance_events if e["event_type"] == "terminated"]

        conflict_codes: list[str] = []
        conflict_details: dict[str, Any] = {}

        if not creates:
            conflict_codes.append("INSTANCE_CREATION_NOT_FOUND")
            conflict_details["message"] = "实例没有创建事件，无法确定归属批次"
        else:
            distinct_create_batches = sorted({e["batch_id"] for e in creates})
            if len(distinct_create_batches) > 1:
                conflict_codes.append("DUPLICATE_CREATION_ACROSS_BATCHES")
                conflict_details["create_batch_ids"] = distinct_create_batches

        creation = creates[0] if creates else None
        termination = terminated_events[0] if terminated_events else None
        active_start = creation["logical_time"] if creation else None
        active_end = termination["logical_time"] if termination else None

        ignored_after_termination: list[dict[str, Any]] = []
        for event in ready_events + probe_events:
            if active_start is not None and event["logical_time"] < active_start:
                if "EVENT_BEFORE_CREATION" not in conflict_codes:
                    conflict_codes.append("EVENT_BEFORE_CREATION")
                conflict_details.setdefault("out_of_window_event_sequences", []).append(event["sequence"])
            if active_end is not None and event["logical_time"] > active_end:
                ignored_after_termination.append(_event_ref(event))
                if event["event_type"] == "ready":
                    if "TERMINATED_BEFORE_READY" not in conflict_codes:
                        conflict_codes.append("TERMINATED_BEFORE_READY")
                        conflict_details["terminated_sequence"] = _event_ref(termination).get("sequence") if termination else None
                        conflict_details["ready_sequence"] = event["sequence"]
                        conflict_details["terminated_time"] = active_end
                        conflict_details["ready_time"] = event["logical_time"]
                else:
                    if "EVENT_AFTER_TERMINATION" not in conflict_codes:
                        conflict_codes.append("EVENT_AFTER_TERMINATION")

        ready_batch_ids = sorted({event["batch_id"] for event in ready_events})
        if len(ready_batch_ids) > 1:
            conflict_codes.append("CROSS_BATCH_DUPLICATE_READY")
            conflict_details["ready_batch_ids"] = ready_batch_ids
            conflict_details["ready_event_sequences"] = [e["sequence"] for e in ready_events]

        # Check readiness/probe events against the aggregate batch window.
        for event in ready_events + probe_events:
            batch_key = (event["release_id"], event["batch_id"])
            window = batch_windows.get(batch_key)
            if window:
                batch_start, batch_end = window
                if event["logical_time"] < batch_start or (
                    batch_end is not None and event["logical_time"] > batch_end
                ):
                    code = "READY_PROBE_OUTSIDE_BATCH_WINDOW"
                    if code not in conflict_codes:
                        conflict_codes.append(code)
                    conflict_details.setdefault("batch_window_violations", []).append(
                        {"sequence": event["sequence"], "batch_id": event["batch_id"],
                         "time": event["logical_time"], "window": [batch_start, batch_end]}
                    )

        if conflict_codes:
            conflict = {
                "record_type": "attribution_conflict",
                "release_id": release_id,
                "instance_id": instance_id,
                "batch_keys": [list(key) for key in batch_keys],
                "batch_ids": batch_ids,
                "primary_batch_id": creation["batch_id"] if creation else batch_ids[0] if batch_ids else None,
                "codes": conflict_codes,
                "details": conflict_details,
                "event_sequences": all_sequences,
                "event_refs": [_event_ref(event) for event in instance_events],
                "action": "excluded_from_correlation",
            }
            conflicts.append(conflict)
            for batch_key in batch_keys:
                excluded_by_batch[batch_key].append(instance_id)
            continue

        assert creation is not None and active_start is not None
        usable_ready = [
            event for event in ready_events
            if active_end is None or event["logical_time"] <= active_end
        ]
        usable_probe = [
            event for event in probe_events
            if active_end is None or event["logical_time"] <= active_end
        ]
        readiness_refs = sorted(
            [_event_ref(event) for event in usable_ready + usable_probe],
            key=lambda ref: ref["sequence"],
        )
        last_readiness = readiness_refs[-1]["event_type"] if readiness_refs else None
        mapping = mapping_by_instance.get(instance_key)
        scenario_key = (
            (mapping or {}).get("scenario_key")
            or next((e.get("scenario_key") for e in instance_events if e.get("scenario_key")), None)
        )
        instance_role = (
            (mapping or {}).get("instance_role")
            or next((e.get("instance_role") for e in instance_events if e.get("instance_role")), None)
        )
        record = {
            "release_id": release_id,
            "instance_id": instance_id,
            "batch_id": creation["batch_id"],
            "batch_seq": batch_seq_by_key.get((release_id, creation["batch_id"])),
            "mapping_batch_id": (mapping or {}).get("batch_id"),
            "endpoint": (mapping or {}).get("endpoint"),
            "endpoint_key": (mapping or {}).get("endpoint_key"),
            "traffic_state": (mapping or {}).get("traffic_state", "active"),
            "scenario_key": scenario_key,
            "instance_role": instance_role,
            "ownership_source": "created_event",
            "created_event": _event_ref(creation),
            "terminated_event": _event_ref(termination) if termination else None,
            "active_interval": {
                "start": active_start,
                "end": active_end,
                "is_open": active_end is None,
                "boundary_basis": "created_to_terminated" if termination else "created_to_open",
            },
            "ready_events": [_event_ref(event) for event in usable_ready],
            "probe_failure_events": [_event_ref(event) for event in usable_probe],
            "ignored_after_termination": ignored_after_termination,
            "probe_failure_count": len(usable_probe),
            "ever_ready": bool(usable_ready),
            "last_readiness_state": (
                "ready" if last_readiness == "ready"
                else "not_ready" if last_readiness == "probe_failed"
                else "unknown"
            ),
        }
        instance_records[instance_key] = record
        governed_by_batch[(release_id, creation["batch_id"])].append(record)

    all_batch_keys = set(events_by_batch) | {
        (mapping["release_id"], mapping["batch_id"]) for mapping in mappings
    }
    batch_attribution: list[dict[str, Any]] = []
    for batch_key in sorted(
        all_batch_keys,
        key=lambda key: (
            key[0],
            batch_seq_by_key.get(key) is None,
            batch_seq_by_key.get(key) if batch_seq_by_key.get(key) is not None else 10**18,
            key[1],
        ),
    ):
        release_id, batch_id = batch_key
        start, end = batch_windows.get(batch_key, (None, None))
        batch_conflicts = [
            conflict for conflict in conflicts if batch_key in [tuple(item) for item in conflict["batch_keys"]]
        ]
        governed = sorted(
            governed_by_batch.get(batch_key, []), key=lambda item: item["instance_id"]
        )
        batch_attribution.append(
            {
                "release_id": release_id,
                "batch_id": batch_id,
                "batch_seq": batch_seq_by_key.get(batch_key),
                "batch_start_time": start,
                "batch_end_time": end,
                "mapping_instance_count": mapping_count_by_batch.get(batch_key, 0),
                "governed_instance_count": len(governed),
                "governed_instance_ids": [item["instance_id"] for item in governed],
                "excluded_instance_ids": sorted(set(excluded_by_batch.get(batch_key, []))),
                "instances": governed,
                "conflicts": batch_conflicts,
            }
        )

    conflicts.sort(
        key=_conflict_sort_key(batch_seq_by_key),
    )
    for index, conflict in enumerate(conflicts, start=1):
        conflict["conflict_id"] = f"CONF-{index:04d}"
        conflict["conflict_sequence"] = index

    return batch_attribution, instance_records, governed_by_batch, conflicts


def _build_associations(
    alerts: list[dict[str, Any]],
    mappings: list[dict[str, Any]],
    instance_records: dict[tuple[str, str], dict[str, Any]],
    governed_by_batch: dict[tuple[str, str], list[dict[str, Any]]],
    options: AnalysisOptions,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    endpoint_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for mapping in mappings:
        endpoint_index[mapping["endpoint_key"]].append(mapping)

    pairs: list[dict[str, Any]] = []
    associated_alert_keys: set[tuple[str, str]] = set()

    for alert in alerts:
        alert_key = (alert["release_id"], alert["alert_id"])
        candidate_mappings = list(endpoint_index.get(alert["endpoint_key"], []))
        same_release = [m for m in candidate_mappings if m["release_id"] == alert["release_id"]]
        if same_release:
            candidate_mappings = same_release

        alert_pairs: list[dict[str, Any]] = []
        seen_instance_keys: set[tuple[str, str]] = set()
        for mapping in sorted(candidate_mappings, key=lambda m: (m["release_id"], m["batch_id"], m["instance_id"])):
            instance_key = (mapping["release_id"], mapping["instance_id"])
            if instance_key in seen_instance_keys:
                continue
            seen_instance_keys.add(instance_key)
            instance = instance_records.get(instance_key)
            if instance is None:
                continue

            interval = instance["active_interval"]
            trigger_time = alert["trigger_time"]
            start = interval["start"]
            end = interval["end"]
            if trigger_time < start:
                continue
            if end is None or trigger_time <= end:
                distance = 0
                position = "inside_active_interval"
            else:
                gap = trigger_time - end
                if gap > options.grace_seconds:
                    continue
                distance = gap
                position = "after_termination_grace"

            batch_key = (instance["release_id"], instance["batch_id"])
            pair = {
                "pair_id": None,
                "association_sequence": None,
                "alert_id": alert["alert_id"],
                "alert_release_id": alert["release_id"],
                "release_id": instance["release_id"],
                "batch_id": instance["batch_id"],
                "batch_seq": instance["batch_seq"],
                "instance_id": instance["instance_id"],
                "endpoint": alert["endpoint"],
                "alert_trigger_time": trigger_time,
                "alert_recover_time": alert["recover_time"],
                "alert_severity": alert["severity"],
                "alert_type": alert["alert_type"],
                "alert_category": alert["category"],
                "time_distance_seconds": distance,
                "time_distance_position": position,
                "grace_seconds": options.grace_seconds,
                "endpoint_candidate_mapping_count": len(candidate_mappings),
                "batch_governed_instance_count": len(governed_by_batch.get(batch_key, [])),
                "scenario_key": instance.get("scenario_key") or alert.get("scenario_key"),
                "instance_role": instance.get("instance_role") or alert.get("instance_role"),
            }
            alert_pairs.append(pair)

        if alert_pairs:
            associated_alert_keys.add(alert_key)
            participant_count = len(alert_pairs)
            for pair in alert_pairs:
                distance = pair["time_distance_seconds"]
                time_score = 1.0 if distance == 0 else max(
                    0.0, 1.0 - distance / options.grace_seconds
                ) if options.grace_seconds > 0 else 0.0
                instance_score = 1.0 / math.sqrt(participant_count)
                pair["participating_instance_count"] = participant_count
                pair["time_score"] = _round(time_score, 4)
                pair["instance_count_score"] = _round(instance_score, 4)
                pair["association_strength"] = _round(
                    100.0 * pair["time_score"] * pair["instance_count_score"], 2
                )
                pair["strength_formula"] = (
                    "strength = 100 * time_score * instance_count_score; "
                    "time_score = 1 - time_distance/grace_seconds (distance=0 时为 1); "
                    "instance_count_score = 1/sqrt(participating_instance_count)"
                )
                pair["strength_components"] = {
                    "time_distance_seconds": distance,
                    "grace_seconds": options.grace_seconds,
                    "time_score": pair["time_score"],
                    "participating_instance_count": participant_count,
                    "instance_count_score": pair["instance_count_score"],
                    "time_component_explanation": (
                        "告警触发点位于实例活跃区间内时时间距为 0；"
                        "若在终止后余量内，则时间距为触发时刻减终止时刻"
                    ),
                    "instance_component_explanation": (
                        "参与同一告警关联的不同实例数；跨批次共享端点时数量增加，"
                        "实例数分项按平方根衰减"
                    ),
                }
            pairs.extend(alert_pairs)

    pairs_by_alert: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for pair in pairs:
        pairs_by_alert[(pair["alert_release_id"], pair["alert_id"])].append(pair)
    for group in pairs_by_alert.values():
        batch_ids = sorted({pair["batch_id"] for pair in group})
        cross_batch = len(batch_ids) > 1
        for pair in group:
            pair["cross_batch_simultaneous"] = cross_batch
            pair["cross_batch_batches"] = batch_ids

    pairs.sort(
        key=lambda pair: (
            pair["release_id"],
            pair["batch_seq"] is None,
            pair["batch_seq"] if pair["batch_seq"] is not None else 10**18,
            pair["batch_id"],
            pair["alert_trigger_time"],
            pair["alert_id"],
            pair["instance_id"],
        )
    )
    for index, pair in enumerate(pairs, start=1):
        pair["association_sequence"] = index
        pair["pair_id"] = f"PAIR-{index:05d}"

    unassociated: list[dict[str, Any]] = []
    for alert in alerts:
        if (alert["release_id"], alert["alert_id"]) not in associated_alert_keys:
            unassociated.append(
                {
                    "alert_id": alert["alert_id"],
                    "release_id": alert["release_id"],
                    "endpoint": alert["endpoint"],
                    "trigger_time": alert["trigger_time"],
                    "reason": (
                        "端点映射存在，但没有未排除且活跃区间覆盖告警触发时刻"
                        "（含终止后判定余量）的管辖实例"
                    ),
                }
            )
    unassociated.sort(key=lambda item: (item["release_id"], item["trigger_time"], item["alert_id"]))
    return pairs, unassociated


def _build_causal_chains(
    associations: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    instance_records: dict[tuple[str, str], dict[str, Any]],
    options: AnalysisOptions,
) -> list[dict[str, Any]]:
    alert_by_key = {(alert["release_id"], alert["alert_id"]): alert for alert in alerts}
    chains: list[dict[str, Any]] = []

    for association in associations:
        alert = alert_by_key[(association["alert_release_id"], association["alert_id"])]
        instance = instance_records[(association["release_id"], association["instance_id"])]
        trigger_time = alert["trigger_time"]
        probe_refs = instance["probe_failure_events"]
        prior_failures = [ref for ref in probe_refs if ref["logical_time"] < trigger_time]
        after_failures = [ref for ref in probe_refs if ref["logical_time"] > trigger_time]
        resolution_error = is_resolution_error_alert(alert)
        interval = instance["active_interval"]
        inside_lifecycle = (
            interval["start"] <= trigger_time
            and (interval["end"] is None or trigger_time <= interval["end"])
        )
        traffic_state = str(instance.get("traffic_state") or "active").lower()
        traffic_enabled = traffic_state in {"active", "enabled", "routing", "true", "1"}
        traffic_assigned = bool(instance.get("endpoint")) and inside_lifecycle and traffic_enabled

        if not resolution_error:
            status = "not_established"
            code = "ALERT_TYPE_NOT_RESOLUTION_ERROR"
            conclusion = (
                f"告警类型 {alert.get('alert_type')} 不属于解析错误类，"
                "不能据此判定就绪门控失败导致解析告警。"
            )
        elif not prior_failures:
            status = "not_established"
            if after_failures:
                code = "PROBE_FAILURE_AFTER_ALERT"
                future_text = "、".join(
                    f"序号 {ref['sequence']}（时刻 {ref['logical_time']}，晚 {ref['logical_time'] - trigger_time:g} 个逻辑时刻）"
                    for ref in sorted(after_failures, key=lambda ref: ref["sequence"])
                )
                conclusion = (
                    f"告警触发时刻 {trigger_time:g} 早于探测失败：{future_text}；"
                    "不满足“探测失败先于告警”的因果时序，因果关系不成立。"
                )
            else:
                code = "NO_PRIOR_PROBE_FAILURE"
                conclusion = "同一实例在告警触发前没有就绪探测失败记录，无法建立门控失败因果链。"
        elif not traffic_assigned:
            status = "not_established"
            code = "TRAFFIC_NOT_ASSIGNED_AT_ALERT"
            conclusion = (
                "虽然告警前存在探测失败，但告警时刻实例已不在活跃流量分配区间或映射状态非 active，"
                "缺少“仍被分配流量”这一因果条件。"
            )
        else:
            status = "established"
            code = "GATE_FAILURE_CAUSES_RESOLUTION_ALERT"
            latest_failure = max(
                prior_failures, key=lambda ref: (ref["logical_time"], ref["sequence"])
            )
            time_gap = trigger_time - latest_failure["logical_time"]
            recency_score = (
                max(0.0, 1.0 - time_gap / options.causal_window_seconds)
                if options.causal_window_seconds > 0 else 1.0
            )
            ordering_score = 1.0
            time_score = _round(0.5 * ordering_score + 0.5 * recency_score, 4)
            failure_count = len(prior_failures)
            failure_score = _round(min(1.0, 0.6 + 0.2 * failure_count), 4)
            severity_score = _severity_score(alert.get("severity"))
            weights = {"time_ordering_recency": 0.45, "probe_failure_count": 0.25, "alert_severity": 0.30}
            confidence = _round(
                100.0
                * (
                    weights["time_ordering_recency"] * time_score
                    + weights["probe_failure_count"] * failure_score
                    + weights["alert_severity"] * severity_score
                ),
                2,
            )
            timing_evidence = [
                {
                    "probe_event_id": ref["event_id"],
                    "probe_sequence": ref["sequence"],
                    "probe_time": ref["logical_time"],
                    "seconds_before_alert": trigger_time - ref["logical_time"],
                }
                for ref in sorted(prior_failures, key=lambda ref: ref["sequence"])
            ]
            conclusion = (
                f"同一实例在告警前发生 {failure_count} 次就绪探测失败，最近一次早于告警 "
                f"{time_gap:g} 个逻辑时刻；告警为解析错误类（{alert.get('severity')}），"
                "且告警触发时实例仍在归属映射与活跃区间内并处于 active 流量状态，"
                "满足门控失败导致解析告警的全部条件。"
            )
            chain = {
                "chain_id": None,
                "causal_sequence": None,
                "pair_id": association["pair_id"],
                "association_sequence": association["association_sequence"],
                "release_id": association["release_id"],
                "batch_id": association["batch_id"],
                "batch_seq": association["batch_seq"],
                "alert_id": alert["alert_id"],
                "instance_id": instance["instance_id"],
                "endpoint": association["endpoint"],
                "alert_trigger_time": trigger_time,
                "alert_severity": alert["severity"],
                "alert_type": alert["alert_type"],
                "is_resolution_error": True,
                "traffic_assigned_at_trigger": True,
                "traffic_assignment_basis": (
                    f"归属映射 endpoint={instance.get('endpoint')}；创建于 "
                    f"{interval['start']:g}，终止于 {interval['end'] if interval['end'] is not None else '开放'}；"
                    f"traffic_state={traffic_state}"
                ),
                "causal_status": status,
                "causal_code": code,
                "conclusion": conclusion,
                "timing_evidence": timing_evidence,
                "latest_prior_probe_failure_sequence": latest_failure["sequence"],
                "latest_prior_probe_failure_time": latest_failure["logical_time"],
                "alert_minus_latest_failure": time_gap,
                "probe_failure_count_total": len(probe_refs),
                "probe_failure_count_before_alert": failure_count,
                "prior_probe_failure_refs": prior_failures,
                "after_alert_probe_failure_refs": after_failures,
                "confidence_score": confidence,
                "confidence_formula": (
                    "confidence = 100 * (0.45*time_score + 0.25*failure_count_score + "
                    "0.30*severity_score)"
                ),
                "confidence_components": {
                    "time_ordering_score": ordering_score,
                    "time_recency_score": _round(recency_score, 4),
                    "time_score": time_score,
                    "time_gap_to_latest_failure": time_gap,
                    "causal_window_seconds": options.causal_window_seconds,
                    "probe_failure_count": failure_count,
                    "failure_count_score": failure_score,
                    "severity": alert.get("severity"),
                    "severity_score": severity_score,
                    "weights": weights,
                },
            }
            chains.append(chain)
            continue

        chains.append(
            {
                "chain_id": None,
                "causal_sequence": None,
                "pair_id": association["pair_id"],
                "association_sequence": association["association_sequence"],
                "release_id": association["release_id"],
                "batch_id": association["batch_id"],
                "batch_seq": association["batch_seq"],
                "alert_id": alert["alert_id"],
                "instance_id": instance["instance_id"],
                "endpoint": association["endpoint"],
                "alert_trigger_time": trigger_time,
                "alert_severity": alert["severity"],
                "alert_type": alert["alert_type"],
                "is_resolution_error": resolution_error,
                "traffic_assigned_at_trigger": traffic_assigned,
                "traffic_assignment_basis": (
                    f"active_interval={interval['start']:g}..{interval['end'] if interval['end'] is not None else 'open'}; "
                    f"traffic_state={traffic_state}; pair_position={association['time_distance_position']}"
                ),
                "causal_status": status,
                "causal_code": code,
                "conclusion": conclusion,
                "probe_failure_count_total": len(probe_refs),
                "probe_failure_count_before_alert": len(prior_failures),
                "prior_probe_failure_refs": prior_failures,
                "after_alert_probe_failure_refs": after_failures,
                "confidence_score": None,
                "confidence_components": None,
            }
        )

    for index, chain in enumerate(chains, start=1):
        chain["causal_sequence"] = index
        chain["chain_id"] = f"CHAIN-{index:05d}"
    return chains


def _build_decisions(
    batch_attribution: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    causal_chains: list[dict[str, Any]],
    service_id: str,
) -> list[dict[str, Any]]:
    causal_by_pair = {chain["pair_id"]: chain for chain in causal_chains}
    decisions: list[dict[str, Any]] = []

    for batch in batch_attribution:
        batch_key = (batch["release_id"], batch["batch_id"])
        batch_pairs = [
            pair for pair in associations
            if (pair["release_id"], pair["batch_id"]) == batch_key
        ]
        batch_chains = [causal_by_pair[pair["pair_id"]] for pair in batch_pairs if pair["pair_id"] in causal_by_pair]
        alert_ids = sorted({pair["alert_id"] for pair in batch_pairs})
        cross_alert_ids = sorted({
            pair["alert_id"] for pair in batch_pairs if pair.get("cross_batch_simultaneous")
        })
        established_chains = [chain for chain in batch_chains if chain["causal_status"] == "established"]
        established_alert_ids = sorted({chain["alert_id"] for chain in established_chains})

        probe_refs = sorted(
            (
                ref
                for instance in batch["instances"]
                for ref in instance["probe_failure_events"]
            ),
            key=lambda ref: ref["sequence"],
        )
        probe_sequences = [ref["sequence"] for ref in probe_refs]
        conflict_codes = sorted({code for conflict in batch["conflicts"] for code in conflict["codes"]})

        readiness_states = [instance["last_readiness_state"] for instance in batch["instances"]]
        if any(state == "not_ready" for state in readiness_states):
            gate_status = "failed"
        elif any(instance["probe_failure_count"] > 0 for instance in batch["instances"]):
            gate_status = "degraded"
        elif readiness_states and all(state == "ready" for state in readiness_states):
            gate_status = "passed"
        else:
            gate_status = "unknown"

        rule_trace: list[str] = []
        reasons: list[str] = []
        if established_chains:
            decision = "rollback"
            decision_code = "ESTABLISHED_GATE_FAILURE_CAUSAL_CHAIN"
            rule_trace.append("R1: 存在 established 因果链 -> rollback")
            reasons.append(
                f"批次 {batch['batch_id']} 存在 {len(established_chains)} 条成立的门控失败因果链，"
                f"涉及告警 {', '.join(established_alert_ids)}；按风险优先原则建议回滚。"
            )
            reasons.append(
                "因果链依据：告警前探测失败序号 "
                + ", ".join(str(chain["latest_prior_probe_failure_sequence"]) for chain in established_chains)
                + "，置信度分别为 "
                + ", ".join(str(chain["confidence_score"]) for chain in established_chains)
                + "。"
            )
        elif cross_alert_ids:
            decision = "hold"
            decision_code = "CROSS_BATCH_SIMULTANEOUS_ALERT"
            rule_trace.append("R2: 无成立因果链但存在跨批次同时告警 -> hold")
            reasons.append(
                f"批次 {batch['batch_id']} 的告警 {', '.join(cross_alert_ids)} 同时关联多个批次，"
                "现有记录不能把影响唯一归因到本批门控，保持观察并核对共享端点流量。"
            )
        elif batch_pairs:
            decision = "hold"
            decision_code = "ASSOCIATED_ALERT_WITHOUT_ESTABLISHED_CAUSALITY"
            rule_trace.append("R3: 有关联告警但因果不成立 -> hold")
            failed_chain_codes = sorted({chain["causal_code"] for chain in batch_chains if chain["causal_status"] != "established"})
            reasons.append(
                f"批次 {batch['batch_id']} 有关联告警 {', '.join(alert_ids)}，"
                f"但因果判定未成立（{', '.join(failed_chain_codes) or '无因果证据'}），需要继续观察时序与探针记录。"
            )
        elif conflict_codes:
            decision = "hold"
            decision_code = "ATTRIBUTION_CONFLICT_REQUIRES_REVIEW"
            rule_trace.append("R4: 存在归属冲突且无关联告警 -> hold")
            reasons.append(
                f"批次 {batch['batch_id']} 存在归属冲突 {', '.join(conflict_codes)}，"
                "异常实例已排除出关联；在归属核对完成前不应自动推进。"
            )
        elif gate_status == "passed":
            decision = "proceed"
            decision_code = "NO_ASSOCIATION_ALL_READY_PASSED"
            rule_trace.append("R5: 无任何关联告警且管辖实例全部就绪 -> proceed")
            reasons.append(
                f"批次 {batch['batch_id']} 的 {batch['governed_instance_count']} 个管辖实例均有就绪记录，"
                "且没有告警落入活跃区间或判定余量，允许继续推进。"
            )
        else:
            decision = "hold"
            decision_code = "GATE_NOT_PASSED_WITHOUT_ALERT_CORRELATION"
            rule_trace.append("R6: 无关联但门控未全部通过 -> hold")
            reasons.append(
                f"批次 {batch['batch_id']} 没有关联告警，但就绪门控状态为 {gate_status}，"
                "存在未就绪或探测失败实例，保持观察。"
            )

        if probe_sequences:
            reasons.append(
                "本批参与判定的探测失败事件序号：" + ", ".join(map(str, probe_sequences))
                + "；事件标识：" + ", ".join(ref["event_id"] for ref in probe_refs) + "。"
            )
        if alert_ids:
            reasons.append("本批参与判定的告警标识：" + ", ".join(alert_ids) + "。")

        decisions.append(
            {
                "decision_id": f"DEC-{batch['release_id']}-{batch['batch_id']}",
                "decision_sequence": None,
                "service_id": service_id,
                "release_id": batch["release_id"],
                "batch_id": batch["batch_id"],
                "batch_seq": batch["batch_seq"],
                "decision": decision,
                "decision_label_zh": DECISION_LABELS[decision],
                "decision_code": decision_code,
                "gate_status": gate_status,
                "summary": reasons[0],
                "reasons": reasons,
                "rule_trace": rule_trace,
                "evidence": {
                    "alert_ids": alert_ids,
                    "association_pair_ids": sorted(pair["pair_id"] for pair in batch_pairs),
                    "cross_batch_alert_ids": cross_alert_ids,
                    "established_chain_ids": sorted(chain["chain_id"] for chain in established_chains),
                    "established_alert_ids": established_alert_ids,
                    "probe_failure_sequences": probe_sequences,
                    "probe_failure_event_ids": [ref["event_id"] for ref in probe_refs],
                    "probe_failure_event_refs": probe_refs,
                    "attribution_conflict_codes": conflict_codes,
                    "governed_instance_ids": batch["governed_instance_ids"],
                    "excluded_instance_ids": batch["excluded_instance_ids"],
                },
            }
        )

    decisions.sort(
        key=lambda decision: (
            decision["release_id"],
            decision["batch_seq"] is None,
            decision["batch_seq"] if decision["batch_seq"] is not None else 10**18,
            decision["batch_id"],
        )
    )
    for index, decision in enumerate(decisions, start=1):
        decision["decision_sequence"] = index
    return decisions


def analyze_dataset(load_result: LoadResult, options: AnalysisOptions | None = None) -> dict[str, Any]:
    options = options or AnalysisOptions()
    events, alerts, mappings = _filter_release(load_result, options)
    service_id = options.service_id or load_result.manifest.get("service_id") or "dns-resolution"

    batch_attribution, instance_records, governed_by_batch, conflicts = _build_attribution(
        events, mappings
    )
    associations, unassociated_alerts = _build_associations(
        alerts, mappings, instance_records, governed_by_batch, options
    )
    causal_chains = _build_causal_chains(associations, alerts, instance_records, options)
    decisions = _build_decisions(batch_attribution, associations, causal_chains, service_id)
    consistency = build_consistency(decisions, associations, causal_chains)

    established_count = sum(1 for chain in causal_chains if chain["causal_status"] == "established")
    not_established_count = len(causal_chains) - established_count
    return {
        "schema_version": "dns-rollout-analysis/1",
        "service_id": service_id,
        "parameters": {
            "grace_seconds": options.grace_seconds,
            "causal_window_seconds": options.causal_window_seconds,
            "release_filter": list(options.release_filter),
        },
        "counts": {
            "valid_batch_events": len(events),
            "valid_alerts": len(alerts),
            "mappings": len(mappings),
            "load_errors": len(load_result.errors),
            "batches": len(batch_attribution),
            "governed_instances": len(instance_records),
            "attribution_conflicts": len(conflicts),
            "association_pairs": len(associations),
            "causal_chains": len(causal_chains),
            "established_causal_chains": established_count,
            "not_established_causal_assessments": not_established_count,
            "decisions": len(decisions),
            "unassociated_alerts": len(unassociated_alerts),
        },
        "load_errors": load_result.errors,
        "batch_attribution": {"batches": batch_attribution, "conflicts": conflicts},
        "associations": associations,
        "causal_chains": causal_chains,
        "batch_decisions": decisions,
        "consistency": consistency,
        "unassociated_alerts": unassociated_alerts,
    }


def write_analysis_outputs(result: dict[str, Any], output_dir: str | Path) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        "load_errors": write_jsonl(output / "load_errors.jsonl", result["load_errors"]),
        "batch_attribution": write_json(
            output / "batch_attribution.json", result["batch_attribution"]
        ),
        "attribution_conflicts": write_jsonl(
            output / "attribution_conflicts.jsonl", result["batch_attribution"]["conflicts"]
        ),
        "associations": write_jsonl(output / "associations.jsonl", result["associations"]),
        "causal_chains": write_jsonl(output / "causal_chains.jsonl", result["causal_chains"]),
        "batch_decisions": write_json(output / "batch_decisions.json", result["batch_decisions"]),
        "consistency": write_json(output / "consistency.json", result["consistency"]),
        "unassociated_alerts": write_jsonl(
            output / "unassociated_alerts.jsonl", result["unassociated_alerts"]
        ),
    }
    return paths
