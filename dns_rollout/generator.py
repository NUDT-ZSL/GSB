"""Deterministic curated sample generator.

The default sample contains two rolling publications for the same DNS service.
Release R1 embeds the three required causal truths:

* probe failure before a DNS resolution alert -> established causal chain and
  rollback;
* an alert before readiness and before a later probe failure -> rejected
  timing causality and observation;
* one shared endpoint alert attached to two batches -> cross-batch simultaneous
  alert and observation on both batches.

Release R2 contains aligned variants used by the batch-level consistency
check.  Generation is deterministic: the same seed and parameters produce
byte-for-byte identical files.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .io_utils import write_json, write_jsonl

GENERATOR_VERSION = "1.0.0"
DEFAULT_SEED = 20261207
SERVICE_ID = "dns-resolution"


def _event(
    event_id: str,
    release_id: str,
    batch_id: str,
    batch_seq: int,
    instance_id: str,
    event_type: str,
    logical_time: int,
    *,
    scenario_key: str | None = None,
    instance_role: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "event_id": event_id,
        "release_id": release_id,
        "batch_id": batch_id,
        "batch_seq": batch_seq,
        "instance_id": instance_id,
        "event_type": event_type,
        "logical_time": int(logical_time),
    }
    if scenario_key:
        record["scenario_key"] = scenario_key
    if instance_role:
        record["instance_role"] = instance_role
    if details:
        record["details"] = details
    return record


def _alert(
    alert_id: str,
    release_id: str,
    endpoint: str,
    trigger_time: int,
    recover_time: int,
    severity: str,
    alert_type: str,
    *,
    category: str = "resolution_error",
    scenario_key: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "alert_id": alert_id,
        "release_id": release_id,
        "endpoint": endpoint,
        "severity": severity,
        "alert_type": alert_type,
        "category": category,
        "trigger_time": int(trigger_time),
        "recover_time": int(recover_time),
    }
    if scenario_key:
        record["scenario_key"] = scenario_key
    if title:
        record["title"] = title
    return record


def _mapping(
    mapping_id: str,
    release_id: str,
    batch_id: str,
    batch_seq: int,
    instance_id: str,
    endpoint: str,
    *,
    scenario_key: str | None = None,
    instance_role: str | None = None,
    traffic_state: str = "active",
) -> dict[str, Any]:
    record = {
        "mapping_id": mapping_id,
        "release_id": release_id,
        "batch_id": batch_id,
        "batch_seq": batch_seq,
        "instance_id": instance_id,
        "endpoint": endpoint,
        "traffic_state": traffic_state,
    }
    if scenario_key:
        record["scenario_key"] = scenario_key
    if instance_role:
        record["instance_role"] = instance_role
    return record


def _build_release(
    release_index: int,
    clock_base: int,
    *,
    include_consistency_variant: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    release_id = f"R{release_index + 1}"
    rel_base = clock_base + release_index * 20_000
    end_time = rel_base + 6_000

    def at(batch_seq: int, local_time: int) -> int:
        return rel_base + (batch_seq - 1) * 1_000 + local_time

    events: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    mappings: list[dict[str, Any]] = []
    truth_fragments: list[dict[str, Any]] = []

    if release_index == 0 or not include_consistency_variant:
        # Release R1: canonical causal truth, timing truth and cross-batch truth.
        cause_instance = f"{release_id.lower()}-b01-cause"
        cause_endpoint = "10.20.1.11:53"
        mappings.append(
            _mapping(
                f"MAP-{release_id}-B01-CAUSE", release_id, "B01", 1,
                cause_instance, cause_endpoint,
                scenario_key="cause_failure", instance_role="cause",
            )
        )
        mappings.append(
            _mapping(
                f"MAP-{release_id}-B01-HEALTHY", release_id, "B01", 1,
                f"{release_id.lower()}-b01-healthy", "10.20.1.12:53",
                scenario_key="clean_ready", instance_role="healthy",
            )
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B01-CAUSE-CREATED", release_id, "B01", 1,
                       cause_instance, "created", at(1, 0),
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-CAUSE-PF-01", release_id, "B01", 1,
                       cause_instance, "probe_failed", at(1, 8),
                       scenario_key="cause_failure", instance_role="cause",
                       details={"probe": "dns-tcp", "reason": "readiness timeout", "probe_code": "DNS_PROBE_TIMEOUT"}),
                _event(f"BE-{release_id}-B01-CAUSE-PF-02", release_id, "B01", 1,
                       cause_instance, "probe_failed", at(1, 12),
                       scenario_key="cause_failure", instance_role="cause",
                       details={"probe": "dns-udp", "reason": "SERVFAIL", "probe_code": "DNS_SERVFAIL"}),
                _event(f"BE-{release_id}-B01-CAUSE-TERMINATED", release_id, "B01", 1,
                       cause_instance, "terminated", end_time,
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-HEALTHY-CREATED", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "created", at(1, 0),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B01-HEALTHY-READY", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "ready", at(1, 25),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B01-HEALTHY-TERMINATED", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "terminated", end_time,
                       scenario_key="clean_ready", instance_role="healthy"),
            ]
        )
        alerts.append(
            _alert(
                f"AL-{release_id}-CAUSE", release_id, cause_endpoint,
                at(1, 15), at(1, 45), "critical", "dns_resolution_error",
                scenario_key="cause_failure",
                title="DNS 解析错误率超过阈值",
            )
        )
        truth_fragments.append(
            {
                "truth_id": "TRUTH-CAUSE-PROBE-FAILURE-LEADS-ALERT",
                "kind": "probe_failure_causes_alert",
                "release_id": release_id,
                "batch_id": "B01",
                "batch_seq": 1,
                "alert_id": f"AL-{release_id}-CAUSE",
                "instance_id": cause_instance,
                "expected_associated": True,
                "expected_causal_status": "established",
                "expected_decision": "rollback",
                "expected_min_confidence": 90.0,
                "expected_probe_failure_count_before_alert": 2,
            }
        )

        # Timing truth: alert at t+5, probe failure at t+12, ready at t+20.
        timing_instance = f"{release_id.lower()}-b02-timing"
        timing_endpoint = "10.20.2.11:53"
        mappings.append(
            _mapping(
                f"MAP-{release_id}-B02-TIMING", release_id, "B02", 2,
                timing_instance, timing_endpoint,
                scenario_key="alert_before_readiness", instance_role="timing",
            )
        )
        mappings.append(
            _mapping(
                f"MAP-{release_id}-B02-HEALTHY", release_id, "B02", 2,
                f"{release_id.lower()}-b02-healthy", "10.20.2.12:53",
                scenario_key="clean_ready", instance_role="healthy",
            )
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B02-TIMING-CREATED", release_id, "B02", 2,
                       timing_instance, "created", at(2, 0),
                       scenario_key="alert_before_readiness", instance_role="timing"),
                _event(f"BE-{release_id}-B02-TIMING-PF-AFTER-ALERT", release_id, "B02", 2,
                       timing_instance, "probe_failed", at(2, 12),
                       scenario_key="alert_before_readiness", instance_role="timing"),
                _event(f"BE-{release_id}-B02-TIMING-READY-AFTER-ALERT", release_id, "B02", 2,
                       timing_instance, "ready", at(2, 20),
                       scenario_key="alert_before_readiness", instance_role="timing"),
                _event(f"BE-{release_id}-B02-TIMING-TERMINATED", release_id, "B02", 2,
                       timing_instance, "terminated", end_time,
                       scenario_key="alert_before_readiness", instance_role="timing"),
                _event(f"BE-{release_id}-B02-HEALTHY-CREATED", release_id, "B02", 2,
                       f"{release_id.lower()}-b02-healthy", "created", at(2, 0),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B02-HEALTHY-READY", release_id, "B02", 2,
                       f"{release_id.lower()}-b02-healthy", "ready", at(2, 18),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B02-HEALTHY-TERMINATED", release_id, "B02", 2,
                       f"{release_id.lower()}-b02-healthy", "terminated", end_time,
                       scenario_key="clean_ready", instance_role="healthy"),
            ]
        )
        alerts.append(
            _alert(
                f"AL-{release_id}-TIMING", release_id, timing_endpoint,
                at(2, 5), at(2, 35), "high", "dns_resolution_error",
                scenario_key="alert_before_readiness",
                title="告警早于就绪与探测失败",
            )
        )
        truth_fragments.append(
            {
                "truth_id": "TRUTH-ALERT-BEFORE-READY-AND-FAILURE",
                "kind": "alert_before_ready",
                "release_id": release_id,
                "batch_id": "B02",
                "batch_seq": 2,
                "alert_id": f"AL-{release_id}-TIMING",
                "instance_id": timing_instance,
                "expected_associated": True,
                "expected_causal_status": "not_established",
                "expected_reason_code": "PROBE_FAILURE_AFTER_ALERT",
                "expected_decision": "hold",
            }
        )

        # Cross-batch truth: one shared service endpoint backed by B03 and B04.
        cross_endpoint = "dns.shared.internal:53"
        cross_a = f"{release_id.lower()}-b03-cross-a"
        cross_b = f"{release_id.lower()}-b04-cross-b"
        mappings.extend(
            [
                _mapping(f"MAP-{release_id}-B03-CROSS-A", release_id, "B03", 3,
                         cross_a, cross_endpoint,
                         scenario_key="cross_batch_simultaneous", instance_role="cross-a"),
                _mapping(f"MAP-{release_id}-B04-CROSS-B", release_id, "B04", 4,
                         cross_b, cross_endpoint,
                         scenario_key="cross_batch_simultaneous", instance_role="cross-b"),
            ]
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B03-CROSS-A-CREATED", release_id, "B03", 3,
                       cross_a, "created", at(3, 0),
                       scenario_key="cross_batch_simultaneous", instance_role="cross-a"),
                _event(f"BE-{release_id}-B03-CROSS-A-READY", release_id, "B03", 3,
                       cross_a, "ready", at(3, 20),
                       scenario_key="cross_batch_simultaneous", instance_role="cross-a"),
                _event(f"BE-{release_id}-B03-CROSS-A-TERMINATED", release_id, "B03", 3,
                       cross_a, "terminated", end_time,
                       scenario_key="cross_batch_simultaneous", instance_role="cross-a"),
                _event(f"BE-{release_id}-B04-CROSS-B-CREATED", release_id, "B04", 4,
                       cross_b, "created", at(4, 0),
                       scenario_key="cross_batch_simultaneous", instance_role="cross-b"),
                _event(f"BE-{release_id}-B04-CROSS-B-READY", release_id, "B04", 4,
                       cross_b, "ready", at(4, 20),
                       scenario_key="cross_batch_simultaneous", instance_role="cross-b"),
                _event(f"BE-{release_id}-B04-CROSS-B-TERMINATED", release_id, "B04", 4,
                       cross_b, "terminated", end_time,
                       scenario_key="cross_batch_simultaneous", instance_role="cross-b"),
            ]
        )
        alerts.append(
            _alert(
                f"AL-{release_id}-CROSS", release_id, cross_endpoint,
                at(4, 30), at(4, 70), "warning", "dns_resolution_error",
                scenario_key="cross_batch_simultaneous",
                title="跨批次共享端点同时告警",
            )
        )
        truth_fragments.append(
            {
                "truth_id": "TRUTH-CROSS-BATCH-SIMULTANEOUS",
                "kind": "cross_batch_simultaneous_alert",
                "release_id": release_id,
                "alert_id": f"AL-{release_id}-CROSS",
                "endpoint": cross_endpoint,
                "batch_ids": ["B03", "B04"],
                "instance_ids": [cross_a, cross_b],
                "expected_cross_batch": True,
                "expected_pair_count": 2,
                "expected_causal_status": "not_established",
                "expected_decisions": {"B03": "hold", "B04": "hold"},
            }
        )

        # Clean batch: every governed instance passes readiness and no alert.
        clean_instance = f"{release_id.lower()}-b05-clean"
        mappings.append(
            _mapping(f"MAP-{release_id}-B05-CLEAN", release_id, "B05", 5,
                     clean_instance, "10.20.5.11:53",
                     scenario_key="clean_ready", instance_role="clean")
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B05-CLEAN-CREATED", release_id, "B05", 5,
                       clean_instance, "created", at(5, 0),
                       scenario_key="clean_ready", instance_role="clean"),
                _event(f"BE-{release_id}-B05-CLEAN-READY", release_id, "B05", 5,
                       clean_instance, "ready", at(5, 15),
                       scenario_key="clean_ready", instance_role="clean"),
                _event(f"BE-{release_id}-B05-CLEAN-TERMINATED", release_id, "B05", 5,
                       clean_instance, "terminated", end_time,
                       scenario_key="clean_ready", instance_role="clean"),
            ]
        )
        truth_fragments.append(
            {
                "truth_id": "TRUTH-CLEAN-ALL-READY-PROCEED",
                "kind": "clean_all_ready_proceed",
                "release_id": release_id,
                "batch_id": "B05",
                "batch_seq": 5,
                "expected_decision": "proceed",
                "expected_association_count": 0,
            }
        )

        # Attribution conflicts requested by requirement 2.
        no_create = f"{release_id.lower()}-conflict-no-create"
        term_early = f"{release_id.lower()}-conflict-term-early"
        cross_ready = f"{release_id.lower()}-conflict-cross-ready"
        mappings.extend(
            [
                _mapping(f"MAP-{release_id}-B06-NO-CREATE", release_id, "B06", 6,
                         no_create, "10.20.6.91:53",
                         scenario_key="attribution_conflict", instance_role="no_create"),
                _mapping(f"MAP-{release_id}-B06-TERM-EARLY", release_id, "B06", 6,
                         term_early, "10.20.6.92:53",
                         scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _mapping(f"MAP-{release_id}-B01-CROSS-READY-CONFLICT", release_id, "B01", 1,
                         cross_ready, "10.20.9.91:53",
                         scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
            ]
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B06-NO-CREATE-PF", release_id, "B06", 6,
                       no_create, "probe_failed", at(6, 5),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-NO-CREATE-READY", release_id, "B06", 6,
                       no_create, "ready", at(6, 10),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-NO-CREATE-TERMINATED", release_id, "B06", 6,
                       no_create, "terminated", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-CREATED", release_id, "B06", 6,
                       term_early, "created", at(6, 0),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-PF", release_id, "B06", 6,
                       term_early, "probe_failed", at(6, 4),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-TERMINATED", release_id, "B06", 6,
                       term_early, "terminated", at(6, 8),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-READY-LATE", release_id, "B06", 6,
                       term_early, "ready", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-CREATED", release_id, "B01", 1,
                       cross_ready, "created", at(1, 0),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-READY-1", release_id, "B01", 1,
                       cross_ready, "ready", at(1, 20),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B06-CROSS-READY-READY-2", release_id, "B06", 6,
                       cross_ready, "ready", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-TERMINATED", release_id, "B01", 1,
                       cross_ready, "terminated", end_time,
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
            ]
        )

        # Deliberate ingestion violations used to exercise requirement 1.
        events.append(
            _event(f"BE-{release_id}-INVALID-EMPTY-BATCH", release_id, "   ", 1,
                  f"{release_id.lower()}-invalid-empty-batch", "created", at(1, 5))
        )
        events.append(
            _event(f"BE-{release_id}-INVALID-EVENT-TYPE", release_id, "B01", 1,
                  f"{release_id.lower()}-invalid-event-type", "readiness_unknown", at(1, 6))
        )
        events.append(
            {
                "event_id": f"BE-{release_id}-INVALID-MISSING-TIME",
                "release_id": release_id,
                "batch_id": "B01",
                "batch_seq": 1,
                "instance_id": f"{release_id.lower()}-invalid-missing-time",
                "event_type": "created",
            }
        )
        mappings.append(
            {
                "mapping_id": f"MAP-{release_id}-INVALID-EMPTY-ENDPOINT",
                "release_id": release_id,
                "batch_id": "B01",
                "batch_seq": 1,
                "instance_id": f"{release_id.lower()}-invalid-mapping-endpoint",
                "endpoint": "",
                "traffic_state": "active",
            }
        )
        alerts.extend(
            [
                _alert(
                    f"AL-{release_id}-BAD-ENDPOINT", release_id,
                    "dns.unknown.example:53", at(1, 30), at(1, 60),
                    "high", "dns_resolution_error",
                    title="端点不在归属映射中",
                ),
                _alert(
                    f"AL-{release_id}-BAD-SEVERITY", release_id,
                    "10.20.1.12:53", at(1, 35), at(1, 65),
                    "urgent", "dns_resolution_error",
                    title="非法严重级别",
                ),
            ]
        )

    else:
        # Release R2: aligned consistency variants.  B01 flips the causal
        # ordering; B02-B04 remove R1 associations; B05 adds an unrelated alert.
        flip_instance = f"{release_id.lower()}-b01-cause-flip"
        flip_endpoint = "10.20.1.21:53"
        mappings.extend(
            [
                _mapping(f"MAP-{release_id}-B01-FLIP", release_id, "B01", 1,
                         flip_instance, flip_endpoint,
                         scenario_key="cause_failure", instance_role="cause"),
                _mapping(f"MAP-{release_id}-B01-HEALTHY", release_id, "B01", 1,
                         f"{release_id.lower()}-b01-healthy", "10.20.1.22:53",
                         scenario_key="clean_ready", instance_role="healthy"),
                _mapping(f"MAP-{release_id}-B02-CLEAN", release_id, "B02", 2,
                         f"{release_id.lower()}-b02-clean", "10.20.2.21:53",
                         scenario_key="clean_ready", instance_role="clean"),
                _mapping(f"MAP-{release_id}-B03-CLEAN", release_id, "B03", 3,
                         f"{release_id.lower()}-b03-clean", "10.20.3.21:53",
                         scenario_key="clean_ready", instance_role="clean"),
                _mapping(f"MAP-{release_id}-B04-CLEAN", release_id, "B04", 4,
                         f"{release_id.lower()}-b04-clean", "10.20.4.21:53",
                         scenario_key="clean_ready", instance_role="clean"),
                _mapping(f"MAP-{release_id}-B05-ADDED", release_id, "B05", 5,
                         f"{release_id.lower()}-b05-added", "10.20.5.21:53",
                         scenario_key="unrelated_alert_added", instance_role="added"),
            ]
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B01-FLIP-CREATED", release_id, "B01", 1,
                       flip_instance, "created", at(1, 0),
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-FLIP-PF-AFTER-ALERT-1", release_id, "B01", 1,
                       flip_instance, "probe_failed", at(1, 18),
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-FLIP-PF-AFTER-ALERT-2", release_id, "B01", 1,
                       flip_instance, "probe_failed", at(1, 22),
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-FLIP-READY", release_id, "B01", 1,
                       flip_instance, "ready", at(1, 30),
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-FLIP-TERMINATED", release_id, "B01", 1,
                       flip_instance, "terminated", end_time,
                       scenario_key="cause_failure", instance_role="cause"),
                _event(f"BE-{release_id}-B01-HEALTHY-CREATED", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "created", at(1, 0),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B01-HEALTHY-READY", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "ready", at(1, 24),
                       scenario_key="clean_ready", instance_role="healthy"),
                _event(f"BE-{release_id}-B01-HEALTHY-TERMINATED", release_id, "B01", 1,
                       f"{release_id.lower()}-b01-healthy", "terminated", end_time,
                       scenario_key="clean_ready", instance_role="healthy"),
            ]
        )
        alerts.append(
            _alert(
                f"AL-{release_id}-CAUSE-FLIP", release_id, flip_endpoint,
                at(1, 15), at(1, 50), "critical", "dns_resolution_error",
                scenario_key="cause_failure",
                title="同一语义场景在第二次发布中时序翻转",
            )
        )
        for seq, instance_suffix, endpoint in (
            (2, "b02-clean", "10.20.2.21:53"),
            (3, "b03-clean", "10.20.3.21:53"),
            (4, "b04-clean", "10.20.4.21:53"),
        ):
            instance_id = f"{release_id.lower()}-{instance_suffix}"
            events.extend(
                [
                    _event(f"BE-{release_id}-B0{seq}-CLEAN-CREATED", release_id, f"B0{seq}", seq,
                           instance_id, "created", at(seq, 0),
                           scenario_key="clean_ready", instance_role="clean"),
                    _event(f"BE-{release_id}-B0{seq}-CLEAN-READY", release_id, f"B0{seq}", seq,
                           instance_id, "ready", at(seq, 18),
                           scenario_key="clean_ready", instance_role="clean"),
                    _event(f"BE-{release_id}-B0{seq}-CLEAN-TERMINATED", release_id, f"B0{seq}", seq,
                           instance_id, "terminated", end_time,
                           scenario_key="clean_ready", instance_role="clean"),
                ]
            )
        added_instance = f"{release_id.lower()}-b05-added"
        events.extend(
            [
                _event(f"BE-{release_id}-B05-ADDED-CREATED", release_id, "B05", 5,
                       added_instance, "created", at(5, 0),
                       scenario_key="unrelated_alert_added", instance_role="added"),
                _event(f"BE-{release_id}-B05-ADDED-READY", release_id, "B05", 5,
                       added_instance, "ready", at(5, 25),
                       scenario_key="unrelated_alert_added", instance_role="added"),
                _event(f"BE-{release_id}-B05-ADDED-TERMINATED", release_id, "B05", 5,
                       added_instance, "terminated", end_time,
                       scenario_key="unrelated_alert_added", instance_role="added"),
            ]
        )
        alerts.append(
            _alert(
                f"AL-{release_id}-ADDED-NONRES", release_id, "10.20.5.21:53",
                at(5, 10), at(5, 40), "warning", "cpu_high",
                category="resource", scenario_key="unrelated_alert_added",
                title="第二次发布新增非解析类告警",
            )
        )

        # Repeat attribution conflict cases so B06 is aligned in both releases.
        no_create = f"{release_id.lower()}-conflict-no-create"
        term_early = f"{release_id.lower()}-conflict-term-early"
        cross_ready = f"{release_id.lower()}-conflict-cross-ready"
        mappings.extend(
            [
                _mapping(f"MAP-{release_id}-B06-NO-CREATE", release_id, "B06", 6,
                         no_create, "10.20.6.91:53",
                         scenario_key="attribution_conflict", instance_role="no_create"),
                _mapping(f"MAP-{release_id}-B06-TERM-EARLY", release_id, "B06", 6,
                         term_early, "10.20.6.92:53",
                         scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _mapping(f"MAP-{release_id}-B01-CROSS-READY-CONFLICT", release_id, "B01", 1,
                         cross_ready, "10.20.9.91:53",
                         scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
            ]
        )
        events.extend(
            [
                _event(f"BE-{release_id}-B06-NO-CREATE-PF", release_id, "B06", 6,
                       no_create, "probe_failed", at(6, 5),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-NO-CREATE-READY", release_id, "B06", 6,
                       no_create, "ready", at(6, 10),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-NO-CREATE-TERMINATED", release_id, "B06", 6,
                       no_create, "terminated", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="no_create"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-CREATED", release_id, "B06", 6,
                       term_early, "created", at(6, 0),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-PF", release_id, "B06", 6,
                       term_early, "probe_failed", at(6, 4),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-TERMINATED", release_id, "B06", 6,
                       term_early, "terminated", at(6, 8),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B06-TERM-EARLY-READY-LATE", release_id, "B06", 6,
                       term_early, "ready", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="terminated_before_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-CREATED", release_id, "B01", 1,
                       cross_ready, "created", at(1, 0),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-READY-1", release_id, "B01", 1,
                       cross_ready, "ready", at(1, 20),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B06-CROSS-READY-READY-2", release_id, "B06", 6,
                       cross_ready, "ready", at(6, 20),
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
                _event(f"BE-{release_id}-B01-CROSS-READY-TERMINATED", release_id, "B01", 1,
                       cross_ready, "terminated", end_time,
                       scenario_key="attribution_conflict", instance_role="cross_batch_ready"),
            ]
        )

    return events, alerts, mappings, truth_fragments


def build_dataset(seed: int = DEFAULT_SEED, releases: int = 2, grace_seconds: int = 30) -> dict[str, Any]:
    if releases not in (1, 2):
        raise ValueError("内置确定性样本仅支持 releases=1 或 releases=2")
    rng = random.Random(seed)
    clock_base = 1_700_000_000 + rng.randint(0, 86_399)

    all_events: list[dict[str, Any]] = []
    all_alerts: list[dict[str, Any]] = []
    all_mappings: list[dict[str, Any]] = []
    truths: list[dict[str, Any]] = []

    for release_index in range(releases):
        events, alerts, mappings, fragments = _build_release(
            release_index,
            clock_base,
            include_consistency_variant=releases == 2,
        )
        all_events.extend(events)
        all_alerts.extend(alerts)
        all_mappings.extend(mappings)
        truths.extend(fragments)

    truth: dict[str, Any] = {
        "schema": "dns-rollout-truth/1",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "parameters": {"releases": releases, "grace_seconds": grace_seconds},
        "service_id": SERVICE_ID,
        "truths": truths,
        "expected_load_error_codes": [
            "BATCH_ID_EMPTY",
            "EVENT_TYPE_NOT_ALLOWED",
            "LOGICAL_TIME_INVALID",
            "MAPPING_ENDPOINT_EMPTY",
            "ALERT_ENDPOINT_NOT_IN_MAPPING",
            "SEVERITY_NOT_ALLOWED",
        ],
        "expected_attribution_conflict_codes": [
            "INSTANCE_CREATION_NOT_FOUND",
            "TERMINATED_BEFORE_READY",
            "CROSS_BATCH_DUPLICATE_READY",
        ],
    }
    if releases == 2:
        truth["expected_first_consistency_difference"] = {
            "batch_seq": 1,
            "batch_id": "B01",
            "release_pair": ["R1", "R2"],
            "difference_sources": ["causal_flip", "decision_change", "gate_result_change"],
            "gate_failure_alert_difference": True,
        }

    manifest = {
        "schema": "dns-rollout-sample/1",
        "generator": "dns_rollout.generator",
        "generator_version": GENERATOR_VERSION,
        "service_id": SERVICE_ID,
        "seed": seed,
        "parameters": {"releases": releases, "grace_seconds": grace_seconds},
        "clock_base": clock_base,
        "files": {
            "batch_events": "batch_events.jsonl",
            "alerts": "alerts.jsonl",
            "instance_mapping": "instance_mapping.jsonl",
            "truth": "truth.json",
            "manifest": "manifest.json",
        },
        "counts": {
            "batch_events": len(all_events),
            "alerts": len(all_alerts),
            "instance_mappings": len(all_mappings),
            "truths": len(truths),
        },
        "determinism": "Same seed and parameters produce byte-identical JSONL/JSON files.",
    }
    return {
        "manifest": manifest,
        "truth": truth,
        "batch_events": all_events,
        "alerts": all_alerts,
        "instance_mapping": all_mappings,
    }


def write_dataset(out_dir: str | Path, dataset: dict[str, Any]) -> dict[str, Path]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        "batch_events": write_jsonl(output / "batch_events.jsonl", dataset["batch_events"]),
        "alerts": write_jsonl(output / "alerts.jsonl", dataset["alerts"]),
        "instance_mapping": write_jsonl(
            output / "instance_mapping.jsonl", dataset["instance_mapping"]
        ),
        "truth": write_json(output / "truth.json", dataset["truth"]),
        "manifest": write_json(output / "manifest.json", dataset["manifest"]),
    }
    return paths


def generate_sample(
    out_dir: str | Path,
    seed: int = DEFAULT_SEED,
    releases: int = 2,
    grace_seconds: int = 30,
) -> dict[str, Any]:
    dataset = build_dataset(seed=seed, releases=releases, grace_seconds=grace_seconds)
    paths = write_dataset(out_dir, dataset)
    return {"dataset": dataset, "paths": paths}
