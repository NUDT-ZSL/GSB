"""Per-slot network statistics and minimum-buffer estimation."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import MeetingConfig
from .models import NetworkSlotStats, StreamSlotStats


def slot_count(config: MeetingConfig) -> int:
    return int(math.ceil(config.duration_s / config.slot_s - 1e-12))


def _slot_index(value_ms: float, config: MeetingConfig) -> int:
    return min(
        slot_count(config) - 1,
        max(0, int(value_ms / (config.slot_s * 1000.0))),
    )


def _weighted_jitter(
    packets: list[dict[str, Any]], nominal_interval_ms: float
) -> tuple[float, float, int]:
    if len(packets) < 2:
        return 0.0, 0.0, 0
    ordered = sorted(
        (packet for packet in packets if not packet["lost"]),
        key=lambda packet: (packet["arrival_ms"], packet["seq"]),
    )
    deviations: list[float] = []
    weights: list[float] = []
    for left, right in zip(ordered, ordered[1:]):
        if right["seq"] != left["seq"] + 1:
            continue
        interval_ms = right["arrival_ms"] - left["arrival_ms"]
        deviations.append(abs(interval_ms - nominal_interval_ms))
        weights.append(1.0)
    if not deviations:
        return 0.0, 0.0, 0
    count = len(deviations)
    for index in range(count):
        weights[index] = 1.0 + index / max(count - 1, 1)
    values = np.asarray(deviations, dtype=float)
    weight_values = np.asarray(weights, dtype=float)
    weighted = float(np.sum(values * weight_values) / np.sum(weight_values))
    p95 = float(np.percentile(values, 95))
    return weighted, p95, count


def _max_loss_run(packets: list[dict[str, Any]]) -> int:
    max_run = 0
    current = 0
    for packet in sorted(packets, key=lambda item: item["seq"]):
        if packet["lost"]:
            current += 1
            max_run = max(max_run, current)
        else:
            current = 0
    return max_run


def stream_slot_stats(
    packets: Iterable[dict[str, Any]],
    stream: str,
    start_ms: float,
    end_ms: float,
    nominal_interval_ms: float,
) -> StreamSlotStats:
    in_slot = [
        packet
        for packet in packets
        if start_ms <= packet["sent_ms"] < end_ms
    ]
    sent = len(in_slot)
    lost = sum(1 for packet in in_slot if packet["lost"])
    received = sent - lost
    weighted_jitter, p95, interval_count = _weighted_jitter(
        in_slot, nominal_interval_ms
    )
    received_packets = [packet for packet in in_slot if not packet["lost"]]
    mean_delay = (
        float(np.mean([packet["one_way_delay_ms"] for packet in received_packets]))
        if received_packets
        else 0.0
    )
    return StreamSlotStats(
        stream=stream,
        sent_packets=sent,
        received_packets=received,
        lost_packets=lost,
        loss_rate=lost / sent if sent else 0.0,
        max_loss_run=_max_loss_run(in_slot),
        weighted_jitter_ms=weighted_jitter,
        jitter_p95_ms=p95,
        mean_arrival_delay_ms=mean_delay,
        interval_samples=interval_count,
    )


def minimum_buffer_ms(
    config: MeetingConfig,
    audio_stats: StreamSlotStats,
) -> tuple[float, float]:
    packet_gap_count = max(
        config.loss_packet_guard_packets, audio_stats.max_loss_run
    )
    loss_guard_ms = (
        packet_gap_count * config.nominal_audio_interval_ms
        + config.loss_rate_guard_ms * audio_stats.loss_rate
    )
    required_ms = (
        config.min_buffer_base_ms
        + config.jitter_buffer_factor * audio_stats.weighted_jitter_ms
        + loss_guard_ms
    )
    return required_ms, loss_guard_ms


def build_slot_network_stats(
    scenario: dict[str, Any], config: MeetingConfig
) -> list[NetworkSlotStats]:
    stats: list[NetworkSlotStats] = []
    for index in range(slot_count(config)):
        start_ms = index * config.slot_s * 1000.0
        end_ms = min(config.duration_s * 1000.0, start_ms + config.slot_s * 1000.0)
        audio = stream_slot_stats(
            scenario["audio_packets"],
            "audio",
            start_ms,
            end_ms,
            config.nominal_audio_interval_ms,
        )
        video = stream_slot_stats(
            scenario["video_packets"],
            "video",
            start_ms,
            end_ms,
            config.nominal_video_interval_ms,
        )
        required_ms, loss_guard_ms = minimum_buffer_ms(config, audio)
        stats.append(
            NetworkSlotStats(
                slot_index=index,
                start_ms=round(start_ms, 6),
                end_ms=round(end_ms, 6),
                audio=audio,
                video=video,
                minimum_buffer_ms=round(required_ms, 6),
                loss_guard_ms=round(loss_guard_ms, 6),
            )
        )
    return stats


def find_slot_index(value_ms: float, config: MeetingConfig) -> int:
    return _slot_index(value_ms, config)
