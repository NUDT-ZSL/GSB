from __future__ import annotations

import math
import time
from collections import Counter, defaultdict
from typing import Any

from .config import AppConfig
from .util import utc_now


REQUIRED_CHAIN_FIELDS = ("stress_id", "batch_id", "request_seq")


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, math.ceil((percentile / 100.0) * len(ordered)) - 1)
    return round(ordered[rank], 3)


def assess_dye_chain(
    config: AppConfig,
    batch_id: str,
    instance_id: str,
) -> dict[str, Any]:
    expected_chain = config.chain_from_entry()
    events = [
        event
        for event in config.ledger_events()
        if event.get("batch_id") == batch_id
        and event.get("instance_id") == instance_id
        and event.get("event_type") in {"node_trace", "alert"}
    ]
    node_events = [event for event in events if event.get("event_type") == "node_trace"]
    alerts = [event for event in events if event.get("event_type") == "alert"]
    by_service: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in node_events:
        by_service[str(event.get("service"))].append(event)

    nodes: list[dict[str, Any]] = []
    broken_nodes: list[str] = []
    affected_nodes: list[str] = []
    break_origin: str | None = None
    for position, service in enumerate(expected_chain):
        service_events = by_service.get(service, [])
        event = service_events[-1] if service_events else None
        terminal = position == len(expected_chain) - 1
        if event is None:
            broken_nodes.append(service)
            nodes.append(
                {
                    "service": service,
                    "received": False,
                    "emitted": False,
                    "forwarded_to_downstream": False,
                    "terminal": terminal,
                    "missing_fields_received": list(REQUIRED_CHAIN_FIELDS),
                    "missing_fields_emitted": list(REQUIRED_CHAIN_FIELDS),
                }
            )
            continue
        received = event.get("received", {})
        emitted = event.get("emitted", {})
        received_missing = list(event.get("missing_fields_received", []))
        emitted_missing = list(event.get("missing_fields_emitted", []))
        received_valid = bool(received.get("id_valid")) and bool(received.get("stress_id"))
        emitted_valid = bool(emitted.get("id_valid")) and bool(emitted.get("stress_id"))
        if received_missing or not received_valid:
            affected_nodes.append(service)
        if not terminal and (emitted_missing or not emitted_valid):
            broken_nodes.append(service)
            if break_origin is None and received_valid and not emitted_valid:
                break_origin = service
        nodes.append(
            {
                "service": service,
                "received": bool(received.get("stress_id")),
                "emitted": bool(emitted.get("stress_id")),
                "received_valid": received_valid,
                "emitted_valid": emitted_valid,
                "forwarded_to_downstream": bool(event.get("forwarded_to")),
                "terminal": terminal,
                "upstream": event.get("upstream"),
                "path": event.get("path"),
                "received_dye": received,
                "emitted_dye": emitted,
                "missing_fields_received": received_missing,
                "missing_fields_emitted": emitted_missing,
                "recorded_at": event.get("recorded_at"),
            }
        )
    broken_nodes = list(dict.fromkeys(broken_nodes))
    if break_origin is None and broken_nodes:
        break_origin = broken_nodes[0]
    return {
        "complete": not broken_nodes and not alerts,
        "broken_nodes": broken_nodes,
        "break_origin": break_origin,
        "affected_nodes": list(dict.fromkeys(affected_nodes)),
        "nodes": nodes,
        "alerts": alerts,
    }


def exclusion_reason_for(
    config: AppConfig,
    batch_id: str,
    instance_id: str,
    trace: dict[str, Any],
) -> str | None:
    is_stress = bool(trace.get("is_stress"))
    expected = bool(trace.get("stress_expected"))
    admission_reason = trace.get("admission_pending_reason")
    if not is_stress:
        if expected:
            if admission_reason in {
                "malformed_stress_id",
                "stress_signature_mismatch",
                "stress_batch_mismatch",
                "stress_seq_mismatch",
                "invalid_batch_id",
            }:
                return "invalid_stress_id"
            return "missing_stress_id"
        if admission_reason:
            return "invalid_stress_id"
        return "production_traffic"
    chain = assess_dye_chain(config, batch_id, instance_id)
    if not chain["complete"]:
        return "incomplete_dye_chain"
    return None


def record_metric_sample(
    config: AppConfig,
    *,
    batch_id: str,
    instance_id: str,
    trace: dict[str, Any],
    ok: bool,
    errors: list[str],
    received_at_ns: int | None,
) -> dict[str, Any]:
    completed_at_ns = time.time_ns()
    started_at_ns = int(trace.get("started_at_ns") or received_at_ns or completed_at_ns)
    if trace.get("stress_expected"):
        chain = assess_dye_chain(config, batch_id, instance_id)
    else:
        chain = {"complete": True, "broken_nodes": []}
    reason = exclusion_reason_for(config, batch_id, instance_id, trace)
    sample = {
        "batch_id": batch_id,
        "instance_id": instance_id,
        "request_seq": trace.get("request_seq"),
        "business_request_id": trace.get("business_request_id"),
        "stress_id": trace.get("stress_id"),
        "stress_expected": bool(trace.get("stress_expected")),
        "is_stress": bool(trace.get("is_stress")),
        "started_at_ns": started_at_ns,
        "completed_at_ns": completed_at_ns,
        "latency_ms": round(max(0, completed_at_ns - started_at_ns) / 1_000_000, 3),
        "ok": bool(ok),
        "errors": errors,
        "trace_complete": chain["complete"],
        "broken_nodes": chain["broken_nodes"],
        "break_origin": chain.get("break_origin"),
        "exclusion_reason": reason,
        "included_in_stress_metrics": reason is None,
    }
    config.ledger.append("metric_sample", **sample)
    return sample


def summarize(config: AppConfig, batch_id: str) -> dict[str, Any]:
    events = config.ledger_events()
    raw_samples = [
        event
        for event in events
        if event.get("event_type") == "metric_sample"
    ]
    latest_by_instance: dict[tuple[str, str], dict[str, Any]] = {}
    untagged_samples: list[dict[str, Any]] = []
    for sample in raw_samples:
        instance_id = sample.get("instance_id")
        if instance_id:
            latest_by_instance[(str(sample.get("batch_id")), str(instance_id))] = sample
        else:
            untagged_samples.append(sample)
    all_samples = list(latest_by_instance.values()) + untagged_samples
    batch_samples = [sample for sample in all_samples if sample.get("batch_id") == batch_id]
    if batch_samples:
        window_start = min(int(sample["started_at_ns"]) for sample in batch_samples)
        window_end = max(int(sample["completed_at_ns"]) for sample in batch_samples)
        samples = [
            sample
            for sample in all_samples
            if sample.get("batch_id") == batch_id
            or (
                sample.get("batch_id") in {None, "UNSPECIFIED"}
                and window_start <= int(sample["started_at_ns"]) <= window_end
            )
        ]
    else:
        samples = []
    qualified = [sample for sample in samples if sample.get("included_in_stress_metrics")]
    excluded = [sample for sample in samples if not sample.get("included_in_stress_metrics")]
    reasons = Counter(str(sample.get("exclusion_reason")) for sample in excluded)
    durations = [float(sample["latency_ms"]) for sample in qualified]
    errors = sum(1 for sample in qualified if not sample.get("ok"))
    if qualified:
        start_ns = min(int(sample["started_at_ns"]) for sample in qualified)
        end_ns = max(int(sample["completed_at_ns"]) for sample in qualified)
        duration_seconds = max((end_ns - start_ns) / 1_000_000_000, 0.001)
        throughput = round(len(qualified) / duration_seconds, 3)
    else:
        start_ns = None
        end_ns = None
        duration_seconds = 0.0
        throughput = 0.0

    node_traces = [
        event for event in events if event.get("event_type") == "node_trace" and event.get("batch_id") == batch_id
    ]
    stress_instances = {
        str(event.get("instance_id"))
        for event in node_traces
        if event.get("instance_id")
        and (
            bool(event.get("received", {}).get("stress_expected"))
            or bool(event.get("received", {}).get("is_stress"))
        )
    }
    instances = sorted(stress_instances)
    chain_list: list[dict[str, Any]] = []
    for instance_id in instances:
        chain = assess_dye_chain(config, batch_id, instance_id)
        reference = next(
            (event for event in node_traces if event.get("instance_id") == instance_id),
            {},
        )
        chain_list.append(
            {
                "instance_id": instance_id,
                "request_seq": reference.get("request_seq"),
                "business_request_id": reference.get("business_request_id"),
                "stress_id": reference.get("stress_id"),
                "complete": chain["complete"],
                "broken_nodes": chain["broken_nodes"],
                "break_origin": chain.get("break_origin"),
                "affected_nodes": chain["affected_nodes"],
                "nodes": chain["nodes"],
                "alerts": chain["alerts"],
            }
        )

    alerts_by_occurrence: dict[tuple[Any, ...], dict[str, Any]] = {}
    for event in events:
        if event.get("event_type") != "alert" or event.get("batch_id") != batch_id:
            continue
        key = (
            event.get("instance_id"),
            event.get("service"),
            tuple(event.get("missing_fields", [])),
            event.get("invalid_reason"),
        )
        alerts_by_occurrence[key] = event
    alerts = list(alerts_by_occurrence.values())
    alerts.sort(key=lambda event: (str(event.get("recorded_at")), int(event.get("request_seq") or 0)))
    pending_by_instance: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.get("event_type") != "pending_review" or event.get("batch_id") != batch_id:
            continue
        instance_id = str(event.get("instance_id") or event.get("recorded_at"))
        pending_by_instance[instance_id] = event
    pending = list(pending_by_instance.values())

    return {
        "batch_id": batch_id,
        "generated_at": utc_now(),
        "sample_policy": {
            "included": "请求携带有效染色标识，四个主链路节点均原样收到并传出，且无染色缺失告警",
            "excluded": "未染色生产流量、缺失/非法染色字段、链路透传不完整请求",
        },
        "stress_metrics": {
            "request_count": len(qualified),
            "throughput_requests_per_second": throughput,
            "window_seconds": round(duration_seconds, 3),
            "latency_ms": {
                "p50": _percentile(durations, 50),
                "p95": _percentile(durations, 95),
                "p99": _percentile(durations, 99),
                "min": round(min(durations), 3) if durations else None,
                "max": round(max(durations), 3) if durations else None,
            },
            "error_count": errors,
            "error_rate": round(errors / len(qualified), 6) if qualified else 0.0,
        },
        "all_samples": len(samples),
        "excluded": {
            "count": len(excluded),
            "production_traffic": reasons.get("production_traffic", 0),
            "missing_stress_id": reasons.get("missing_stress_id", 0),
            "invalid_stress_id": reasons.get("invalid_stress_id", 0),
            "incomplete_dye_chain": reasons.get("incomplete_dye_chain", 0),
            "reason_distribution": dict(sorted(reasons.items())),
            "samples": [
                {
                    "instance_id": sample.get("instance_id"),
                    "request_seq": sample.get("request_seq"),
                    "business_request_id": sample.get("business_request_id"),
                    "reason": sample.get("exclusion_reason"),
                    "stress_expected": sample.get("stress_expected"),
                    "is_stress": sample.get("is_stress"),
                    "broken_nodes": sample.get("broken_nodes", []),
                }
                for sample in excluded
            ],
        },
        "pending_review_count": len(pending),
        "alert_count": len(alerts),
        "alerts": alerts,
        "dye_chain": chain_list,
        "confidence": {
            "stress_metrics_contains_production_traffic": any(
                not sample.get("stress_expected") and sample.get("included_in_stress_metrics")
                for sample in samples
            ),
            "excluded_ratio": round(len(excluded) / len(samples), 6) if samples else 0.0,
            "trace_complete_ratio": round(
                sum(1 for chain in chain_list if chain["complete"]) / len(chain_list), 6
            )
            if chain_list
            else 0.0,
        },
    }


def chain_evidence(config: AppConfig, batch_id: str, request_seq: int | None = None) -> dict[str, Any]:
    traces = [
        event
        for event in config.ledger_events()
        if event.get("event_type") == "node_trace"
        and event.get("batch_id") == batch_id
        and (request_seq is None or event.get("request_seq") == request_seq)
    ]
    alerts = [
        event
        for event in config.ledger_events()
        if event.get("event_type") == "alert"
        and event.get("batch_id") == batch_id
        and (request_seq is None or event.get("request_seq") == request_seq)
    ]
    traces.sort(key=lambda event: (int(event.get("request_seq") or 0), str(event.get("recorded_at"))))
    alerts.sort(key=lambda event: (int(event.get("request_seq") or 0), str(event.get("recorded_at"))))
    return {
        "batch_id": batch_id,
        "request_seq": request_seq,
        "node_traces": traces,
        "alerts": alerts,
    }
