"""注入配置默认值、读取与业务校验。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import ConfigError
from .serialize import read_json

REQUIRED_CONFIG_KEYS = (
    "seed",
    "device_count",
    "events_per_device",
    "send_interval_ms",
    "payload_min_bytes",
    "payload_max_bytes",
    "base_latency_ms",
    "latency_jitter_ms",
    "loss_rate",
    "reorder_depth",
    "ack_loss_rate",
    "reorder_window",
    "rto_initial_ms",
    "rto_min_ms",
    "rto_max_ms",
    "backoff_factor",
    "fast_retransmit_threshold",
    "max_retransmissions",
)


def default_config_overrides() -> dict[str, Any]:
    return {
        "seed": 20261205,
        "device_count": 5,
        "events_per_device": 12,
        "send_interval_ms": 4,
        "filler_start_ms": 1200,
        "filler_interval_ms": 25,
        "payload_min_bytes": 64,
        "payload_max_bytes": 512,
        "base_latency_ms": 8,
        "latency_jitter_ms": 4,
        "loss_rate": 0.12,
        "reorder_depth": 4,
        "ack_loss_rate": 0.10,
        "reorder_window": 4,
        "rto_initial_ms": 24,
        "rto_min_ms": 20,
        "rto_max_ms": 2000,
        "backoff_factor": 2.0,
        "fast_retransmit_threshold": 3,
        "max_retransmissions": 4,
        "time_unit": "ms",
    }


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ConfigError("注入配置根节点必须是 JSON 对象")

    missing = [key for key in REQUIRED_CONFIG_KEYS if key not in config]
    if missing:
        raise ConfigError("缺少必填配置项：" + ", ".join(missing))

    for key in ("device_count", "events_per_device", "send_interval_ms",
                "payload_min_bytes", "payload_max_bytes", "base_latency_ms",
                "latency_jitter_ms", "reorder_depth", "reorder_window",
                "rto_initial_ms", "rto_min_ms", "rto_max_ms",
                "fast_retransmit_threshold", "max_retransmissions"):
        value = config[key]
        if not isinstance(value, int) or isinstance(value, bool):
            raise ConfigError(f"配置项 {key} 必须是整数，当前为 {value!r}")

    for key in ("loss_rate", "ack_loss_rate", "backoff_factor"):
        if not _is_real_number(config[key]):
            raise ConfigError(f"配置项 {key} 必须是数值，当前为 {config[key]!r}")

    if config["device_count"] < 1:
        raise ConfigError("device_count 必须 >= 1")
    if config["events_per_device"] < 1:
        raise ConfigError("events_per_device 必须 >= 1")
    if config["send_interval_ms"] < 1:
        raise ConfigError("send_interval_ms 必须 >= 1")
    if config["payload_min_bytes"] < 1 or config["payload_max_bytes"] < config["payload_min_bytes"]:
        raise ConfigError("payload 字节范围倒置或非法：要求 1 <= min <= max")
    if config["base_latency_ms"] < 0 or config["latency_jitter_ms"] < 0:
        raise ConfigError("链路时延参数不能为负")
    if not 0.0 <= float(config["loss_rate"]) <= 1.0:
        raise ConfigError("loss_rate 必须位于 [0, 1]")
    if not 0.0 <= float(config["ack_loss_rate"]) <= 1.0:
        raise ConfigError("ack_loss_rate 必须位于 [0, 1]")
    if config["reorder_depth"] < 0:
        raise ConfigError("reorder_depth 必须 >= 0")
    if config["reorder_window"] < 1:
        raise ConfigError("reorder_window 必须 >= 1")
    if config["rto_min_ms"] <= 0 or config["rto_max_ms"] <= 0 or config["rto_initial_ms"] <= 0:
        raise ConfigError("RTO 初值与界限必须为正数")
    if config["rto_min_ms"] > config["rto_max_ms"]:
        raise ConfigError(
            f"RTO 界限倒置：rto_min_ms={config['rto_min_ms']} > rto_max_ms={config['rto_max_ms']}"
        )
    if not config["rto_min_ms"] <= config["rto_initial_ms"] <= config["rto_max_ms"]:
        raise ConfigError(
            "RTO 初值必须位于最小/最大界限内："
            f"min={config['rto_min_ms']}, initial={config['rto_initial_ms']}, max={config['rto_max_ms']}"
        )
    if float(config["backoff_factor"]) < 1.0:
        raise ConfigError("backoff_factor 必须 >= 1，否则超时后无法上调 RTO")
    if config["fast_retransmit_threshold"] < 1:
        raise ConfigError("fast_retransmit_threshold 必须 >= 1")
    if config["max_retransmissions"] < 0:
        raise ConfigError("max_retransmissions 必须 >= 0")

    segments = config.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ConfigError("配置缺少非空 segments 链路段归属列表")
    segment_ids: set[str] = set()
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict) or not segment.get("segment_id"):
            raise ConfigError(f"segments[{index}] 缺少 segment_id")
        segment_id = str(segment["segment_id"])
        if segment_id in segment_ids:
            raise ConfigError(f"链路段编号重复：{segment_id}")
        segment_ids.add(segment_id)
        device_ids = segment.get("device_ids")
        if not isinstance(device_ids, list) or not device_ids:
            raise ConfigError(f"链路段 {segment_id} 缺少 device_ids")
    return config


def load_config(case_dir: Path | str) -> dict[str, Any]:
    path = Path(case_dir) / "injection_config.json"
    config = read_json(path)
    return validate_config(config)
