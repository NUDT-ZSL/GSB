"""Hand-built acceptance project with faults, degradation and first-hop overlap."""

from __future__ import annotations

from typing import Any


def _samples(
    base_latency: float,
    base_loss: float,
    base_bandwidth: float,
    *,
    degraded_at: int | None = None,
    duplicate_at: int | None = None,
) -> list[dict[str, Any]]:
    result = []
    for time_value in range(8):
        latency = base_latency
        loss = base_loss
        bandwidth = base_bandwidth
        if degraded_at is not None and time_value == degraded_at:
            latency = 70.0
            loss = 1.0
            bandwidth = 20.0
        result.append(
            {
                "time": time_value,
                "latency_ms": latency,
                "loss_pct": loss,
                "available_bandwidth_mbps": bandwidth,
                "sample_id": f"{base_latency:g}-{time_value}-A",
            }
        )
        if duplicate_at is not None and time_value == duplicate_at:
            result.append(
                {
                    "time": time_value,
                    "latency_ms": latency + 1.0,
                    "loss_pct": loss + 0.1,
                    "available_bandwidth_mbps": bandwidth - 1.0,
                    "sample_id": f"{base_latency:g}-{time_value}-B",
                }
            )
    return result


def build_acceptance_project() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "meta": {"name": "人工验收样本：中断/降级/争用/首跳重叠"},
        "supply_offices": [
            {"id": "SO-1", "name": "第一供电所"},
            {"id": "SO-2", "name": "第二供电所"},
        ],
        "operators": [
            {"id": "OP-A", "name": "专线A"},
            {"id": "OP-B", "name": "专线B"},
            {"id": "OP-C", "name": "无线C"},
        ],
        "stations": [
            {
                "id": "MASTER",
                "name": "计量主站",
                "kind": "master",
                "supply_office_id": "SO-1",
                "devices": [
                    {
                        "id": "MASTER-MT",
                        "name": "主站计量终端",
                        "device_type": "metering_terminal",
                    }
                ],
            },
            {
                "id": "ST-1",
                "name": "一号变电站",
                "supply_office_id": "SO-1",
                "devices": [
                    {
                        "id": "ST1-SM1",
                        "name": "一号智能电表",
                        "device_type": "smart_meter",
                    },
                    {
                        "id": "ST1-MT1",
                        "name": "一号计量终端",
                        "device_type": "metering_terminal",
                    },
                ],
            },
            {
                "id": "ST-2",
                "name": "二号变电站",
                "supply_office_id": "SO-2",
                "devices": [
                    {
                        "id": "ST2-SM1",
                        "name": "二号智能电表",
                        "device_type": "smart_meter",
                    },
                    {
                        "id": "ST2-MT1",
                        "name": "二号计量终端",
                        "device_type": "metering_terminal",
                    },
                ],
            },
        ],
        "paths": [
            {
                "id": "P1",
                "endpoints": {
                    "source_station_id": "ST-1",
                    "destination_station_id": "MASTER",
                },
                "operator": "OP-A",
                "first_hop": "FH-A",
                "access_type": "fiber",
                "capacity_mbps": 20,
                "health_thresholds": {
                    "max_latency_ms": 60,
                    "max_loss_pct": 2,
                    "min_bandwidth_mbps": 5,
                    "degraded_latency_ms": 90,
                    "degraded_loss_pct": 4,
                    "degraded_min_bandwidth_mbps": 2,
                },
                "samples": _samples(10, 0.2, 20, duplicate_at=0),
            },
            {
                "id": "P2",
                "endpoints": {
                    "source_station_id": "ST-1",
                    "destination_station_id": "MASTER",
                },
                "operator": "OP-B",
                "first_hop": "FH-B",
                "access_type": "fiber",
                "capacity_mbps": 30,
                "health_thresholds": {
                    "max_latency_ms": 60,
                    "max_loss_pct": 2,
                    "min_bandwidth_mbps": 5,
                    "degraded_latency_ms": 90,
                    "degraded_loss_pct": 4,
                    "degraded_min_bandwidth_mbps": 2,
                },
                "samples": _samples(18, 0.4, 30),
            },
            {
                "id": "P3",
                "endpoints": {
                    "source_station_id": "ST-1",
                    "destination_station_id": "MASTER",
                },
                "operator": "OP-C",
                "first_hop": "FH-B",
                "access_type": "wireless",
                "capacity_mbps": 24,
                "health_thresholds": {
                    "max_latency_ms": 60,
                    "max_loss_pct": 2,
                    "min_bandwidth_mbps": 5,
                    "degraded_latency_ms": 90,
                    "degraded_loss_pct": 4,
                    "degraded_min_bandwidth_mbps": 2,
                },
                "samples": _samples(22, 0.6, 24, degraded_at=5),
            },
            {
                "id": "P4",
                "endpoints": {
                    "source_station_id": "ST-2",
                    "destination_station_id": "MASTER",
                },
                "operator": "OP-A",
                "first_hop": "FH-C",
                "access_type": "fiber",
                "capacity_mbps": 30,
                "health_thresholds": {
                    "max_latency_ms": 60,
                    "max_loss_pct": 2,
                    "min_bandwidth_mbps": 5,
                    "degraded_latency_ms": 90,
                    "degraded_loss_pct": 4,
                    "degraded_min_bandwidth_mbps": 2,
                },
                "samples": _samples(15, 0.3, 30),
            },
            {
                "id": "P5",
                "endpoints": {
                    "source_station_id": "ST-2",
                    "destination_station_id": "MASTER",
                },
                "operator": "OP-B",
                "first_hop": "FH-D",
                "access_type": "fiber",
                "capacity_mbps": 50,
                "health_thresholds": {
                    "max_latency_ms": 60,
                    "max_loss_pct": 2,
                    "min_bandwidth_mbps": 5,
                    "degraded_latency_ms": 90,
                    "degraded_loss_pct": 4,
                    "degraded_min_bandwidth_mbps": 2,
                },
                "samples": _samples(24, 0.5, 50),
            },
        ],
        "business_flows": [
            {
                "id": "F1",
                "five_tuple": {
                    "source_station_id": "ST-1",
                    "source_device_id": "ST1-MT1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "remote_control",
                },
                "flow_type": "control_command",
                "priority": 1,
                "bandwidth_mbps": 8,
                "max_latency_ms": 60,
                "start_time": 0,
                "end_time": 7,
                "candidate_path_ids": ["P1", "P2", "P3"],
            },
            {
                "id": "F2",
                "five_tuple": {
                    "source_station_id": "ST-1",
                    "source_device_id": "ST1-SM1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "metering_data",
                },
                "flow_type": "metering_uplink",
                "priority": 2,
                "bandwidth_mbps": 14,
                "max_latency_ms": 90,
                "start_time": 0,
                "end_time": 7,
                "candidate_path_ids": ["P1", "P2", "P3"],
            },
            {
                "id": "F3",
                "five_tuple": {
                    "source_station_id": "ST-1",
                    "source_device_id": "ST1-MT1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "firmware_upgrade",
                },
                "flow_type": "firmware_upgrade",
                "priority": 3,
                "bandwidth_mbps": 16,
                "max_latency_ms": 160,
                "start_time": 1,
                "end_time": 7,
                "candidate_path_ids": ["P1", "P2", "P3"],
            },
            {
                "id": "F4",
                "five_tuple": {
                    "source_station_id": "ST-2",
                    "source_device_id": "ST2-MT1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "remote_control",
                },
                "flow_type": "control_command",
                "priority": 1,
                "bandwidth_mbps": 10,
                "max_latency_ms": 60,
                "start_time": 0,
                "end_time": 7,
                "candidate_path_ids": ["P4", "P5"],
            },
            {
                "id": "F5",
                "five_tuple": {
                    "source_station_id": "ST-2",
                    "source_device_id": "ST2-SM1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "metering_data",
                },
                "flow_type": "metering_uplink",
                "priority": 2,
                "bandwidth_mbps": 20,
                "max_latency_ms": 100,
                "start_time": 0,
                "end_time": 7,
                "candidate_path_ids": ["P4", "P5"],
            },
            {
                "id": "F6",
                "five_tuple": {
                    "source_station_id": "ST-2",
                    "source_device_id": "ST2-MT1",
                    "destination_station_id": "MASTER",
                    "destination_device_id": "MASTER-MT",
                    "service": "firmware_upgrade",
                },
                "flow_type": "firmware_upgrade",
                "priority": 3,
                "bandwidth_mbps": 12,
                "max_latency_ms": 180,
                "start_time": 1,
                "end_time": 7,
                "candidate_path_ids": ["P4", "P5"],
            },
        ],
        "events": [
            {"id": "E1", "time": 2, "type": "fault", "path_id": "P1", "reason": "P1中断"},
            {
                "id": "E2",
                "time": 4,
                "type": "recovery",
                "path_id": "P1",
                "reason": "P1恢复",
            },
            {"id": "E3", "time": 3, "type": "fault", "path_id": "P4", "reason": "P4中断"},
            {
                "id": "E4",
                "time": 5,
                "type": "recovery",
                "path_id": "P4",
                "reason": "P4恢复",
            },
            {"id": "E5", "time": 6, "type": "fault", "path_id": "P2", "reason": "P2中断"},
            {
                "id": "E6",
                "time": 7,
                "type": "recovery",
                "path_id": "P2",
                "reason": "P2恢复",
            },
        ],
        "policy": {
            "score_weights": {"latency": 0.50, "loss": 0.30, "bandwidth": 0.20},
            "backup_rule": {"mode": "strict", "require_first_hop_disjoint": True},
            "stability_window": 3,
            "flap_switch_threshold": 2,
            "failback_enabled": True,
            "failback_stable_ticks": 1,
            "balance_weight": 0.08,
            "sla_tick_seconds": 1,
        },
        "simulation": {"times": list(range(8))},
    }
