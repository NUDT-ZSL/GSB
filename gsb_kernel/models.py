"""Domain models and configuration defaults."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

HEALTHY = "healthy"
DEGRADED = "degraded"
DOWN = "down"
LEGAL_HEALTH = (HEALTHY, DEGRADED, DOWN)

HEALTH_ALIASES: dict[str, str] = {
    "healthy": HEALTHY,
    "ok": HEALTHY,
    "up": HEALTHY,
    "normal": HEALTHY,
    "good": HEALTHY,
    "degraded": DEGRADED,
    "warning": DEGRADED,
    "warn": DEGRADED,
    "weak": DEGRADED,
    "down": DOWN,
    "fault": DOWN,
    "failed": DOWN,
    "failure": DOWN,
    "outage": DOWN,
    "offline": DOWN,
}

PRIORITY_HIGH = 1
PRIORITY_MEDIUM = 2
PRIORITY_LOW = 3
PRIORITY_NAMES = {1: "high", 2: "medium", 3: "low"}
PRIORITY_ALIASES: dict[str, int] = {
    "1": 1,
    "p1": 1,
    "high": 1,
    "h": 1,
    "critical": 1,
    "2": 2,
    "p2": 2,
    "medium": 2,
    "mid": 2,
    "normal": 2,
    "m": 2,
    "3": 3,
    "p3": 3,
    "low": 3,
    "l": 3,
    "best_effort": 3,
}

FAULT_TYPE_FAULT = "fault"
FAULT_TYPE_RECOVER = "recover"
FAULT_TYPE_ALIASES: dict[str, str] = {
    "fault": FAULT_TYPE_FAULT,
    "fault_event": FAULT_TYPE_FAULT,
    "down": FAULT_TYPE_FAULT,
    "outage": FAULT_TYPE_FAULT,
    "failure": FAULT_TYPE_FAULT,
    "failed": FAULT_TYPE_FAULT,
    "trip": FAULT_TYPE_FAULT,
    "recover": FAULT_TYPE_RECOVER,
    "recovery": FAULT_TYPE_RECOVER,
    "recovered": FAULT_TYPE_RECOVER,
    "restore": FAULT_TYPE_RECOVER,
    "restored": FAULT_TYPE_RECOVER,
    "up": FAULT_TYPE_RECOVER,
    "resume": FAULT_TYPE_RECOVER,
}

# 1 Mbps = 1,000,000 bit/s = 125,000 bytes/s (decimal units used everywhere).
BYTES_PER_MBPS = 125_000


DEFAULT_CONFIG: dict[str, Any] = {
    "schema": "gsb-kernel-config/v1",
    "hash_seed": 20261205,
    "hash_algorithm": "fnv1a64-gsb-v1",
    "weight_fixed_scale": 1000,
    "overload_threshold": 0.85,
    "utilization_epsilon": 1e-9,
    "health_legal": list(LEGAL_HEALTH),
    "health_weight_factor": {HEALTHY: 1.0, DEGRADED: 0.5, DOWN: 0.0},
    "priority_levels": {str(PRIORITY_HIGH): "high", "2": "medium", "3": "low"},
    "shaping": {
        "period_s": 0.1,
        "periods": 90,
        "substeps": 10,
        "burst_cycle_periods": 10,
        "protected_share_high": 0.4,
        "queue_limit_bytes": 16_777_216,
        "loss_cap": {"1": 0.01, "2": 0.05, "3": 0.15},
        "token_rate_mbps": {"1": None, "2": None, "3": None},
        "bucket_capacity_bytes": {"1": None, "2": None, "3": None},
    },
    "acceptance": {"high_loss_max": 0.01},
}


@dataclass
class Stream:
    """One receiving task flow identified by its five-tuple."""

    stream_id: str
    src_ip: str
    src_port: int
    dst_ip: str
    dst_port: int
    protocol: str
    priority: int
    bandwidth_mbps: float
    frame_size_bytes: int
    burst_frames: int
    raw: dict[str, Any] = field(default_factory=dict)

    def burst_bytes(self) -> int:
        return self.frame_size_bytes * self.burst_frames

    def hash_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for ``hashcore.hash_fields`` (seed passed separately)."""
        return {
            "protocol": self.protocol,
            "src_ip": self.src_ip,
            "src_port": self.src_port,
            "dst_ip": self.dst_ip,
            "dst_port": self.dst_port,
        }

    def five_tuple_json(self) -> dict[str, Any]:
        return {
            "src_ip": self.src_ip,
            "src_port": self.src_port,
            "dst_ip": self.dst_ip,
            "dst_port": self.dst_port,
            "protocol": self.protocol,
        }

    def to_normalized(self) -> dict[str, Any]:
        return {
            "stream_id": self.stream_id,
            "five_tuple": self.five_tuple_json(),
            "protocol": self.protocol,
            "priority": self.priority,
            "priority_name": PRIORITY_NAMES[self.priority],
            "bandwidth_mbps": self.bandwidth_mbps,
            "burst": {
                "frame_size_bytes": self.frame_size_bytes,
                "burst_frames": self.burst_frames,
                "burst_bytes": self.burst_bytes(),
            },
        }


@dataclass
class Member:
    """One aggregation group member link."""

    link_id: str
    capacity_mbps: float
    observed_util: float
    health: str
    weight: float
    raw: dict[str, Any] = field(default_factory=dict)

    def to_normalized(self) -> dict[str, Any]:
        return {
            "link_id": self.link_id,
            "capacity_mbps": self.capacity_mbps,
            "current_utilization": self.observed_util,
            "health": self.health,
            "weight": self.weight,
        }


@dataclass
class FaultEvent:
    event_id: str
    link_id: str
    event_type: str  # "fault" | "recover"
    ts: str
    reason: str
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "link_id": self.link_id,
            "type": self.event_type,
            "ts": self.ts,
            "reason": self.reason,
        }


class AppConfig:
    """Typed-ish access over the merged configuration dictionary."""

    def __init__(self, data: dict[str, Any] | None = None):
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        if data:
            self._merge(self.data, data)

    @staticmethod
    def _merge(base: dict[str, Any], override: dict[str, Any]) -> None:
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                AppConfig._merge(base[key], value)
            else:
                base[key] = copy.deepcopy(value)

    @property
    def seed(self) -> int:
        return int(self.data["hash_seed"])

    @property
    def threshold(self) -> float:
        return float(self.data["overload_threshold"])

    @property
    def epsilon(self) -> float:
        return float(self.data.get("utilization_epsilon", 1e-9))

    @property
    def health_factor(self) -> dict[str, float]:
        return {k: float(v) for k, v in self.data["health_weight_factor"].items()}

    @property
    def shaping(self) -> dict[str, Any]:
        return self.data["shaping"]

    @property
    def high_loss_cap(self) -> float:
        acceptance = self.data.get("acceptance", {})
        if "high_loss_max" in acceptance:
            return float(acceptance["high_loss_max"])
        return float(self.data["shaping"]["loss_cap"]["1"])

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)
