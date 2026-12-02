"""Deterministic meeting scenario generation."""

from __future__ import annotations

import hashlib
import json
import random
from typing import Any

from .config import MeetingConfig
from .models import DoubleTalkEvent, PacketRecord, SpeechEvent


def _stable_seed(seed: int, stream: str) -> int:
    digest = hashlib.sha256(f"{seed}:{stream}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _round_ms(value: float) -> float:
    return round(float(value), 6)


def _jitter_amplitude_ms(config: MeetingConfig, sent_s: float) -> float:
    amplitude = config.base_jitter_ms
    for burst in config.jitter_bursts:
        if burst.start_s <= sent_s < burst.end_s:
            amplitude = max(amplitude, burst.amplitude_ms)
    return amplitude


def _loss_probability(config: MeetingConfig, sent_s: float) -> float:
    probability = 0.0
    for burst in config.loss_bursts:
        if burst.start_s <= sent_s < burst.end_s:
            probability = max(probability, burst.probability)
    return probability


def _generate_packets(
    config: MeetingConfig,
    stream: str,
    nominal_interval_ms: float,
    rng: random.Random,
) -> list[PacketRecord]:
    packet_count = int(config.duration_s * 1000.0 / nominal_interval_ms)
    records: list[PacketRecord] = []
    for seq in range(packet_count):
        sent_ms = seq * nominal_interval_ms
        sent_s = sent_ms / 1000.0
        amplitude_ms = _jitter_amplitude_ms(config, sent_s)
        loss_probability = _loss_probability(config, sent_s)
        lost = rng.random() < loss_probability
        jitter_offset_ms = rng.uniform(-amplitude_ms, amplitude_ms)
        arrival_ms = sent_ms + config.base_network_delay_ms + jitter_offset_ms
        if lost:
            arrival_ms = None
            one_way_delay_ms = None
        else:
            arrival_ms = _round_ms(arrival_ms)
            one_way_delay_ms = _round_ms(arrival_ms - sent_ms)
        records.append(
            PacketRecord(
                stream=stream,
                seq=seq,
                sent_ms=_round_ms(sent_ms),
                arrival_ms=arrival_ms,
                one_way_delay_ms=one_way_delay_ms,
                lost=lost,
                jitter_burst=amplitude_ms > config.base_jitter_ms + 1e-9,
                loss_burst=loss_probability > 0.0,
            )
        )
    return records


def _build_speech_events(config: MeetingConfig) -> list[SpeechEvent]:
    return [
        SpeechEvent(
            id=item.id,
            speaker=item.speaker,
            start_ms=_round_ms(item.start_s * 1000.0),
            end_ms=_round_ms(item.end_s * 1000.0),
        )
        for item in sorted(config.speech_events, key=lambda event: (event.start_s, event.id))
    ]


def _build_double_talk_events(speech_events: list[SpeechEvent]) -> list[DoubleTalkEvent]:
    overlaps: list[tuple[float, float, SpeechEvent, SpeechEvent]] = []
    for left_index, left in enumerate(speech_events):
        for right in speech_events[left_index + 1 :]:
            start_ms = max(left.start_ms, right.start_ms)
            end_ms = min(left.end_ms, right.end_ms)
            if end_ms > start_ms:
                overlaps.append((start_ms, end_ms, left, right))
    overlaps.sort(key=lambda item: (item[0], item[1], item[2].id, item[3].id))
    events: list[DoubleTalkEvent] = []
    for index, (start_ms, end_ms, left, right) in enumerate(overlaps, start=1):
        ordered = sorted((left, right), key=lambda event: event.id)
        events.append(
            DoubleTalkEvent(
                id=f"DT{index:03d}",
                speakers=sorted({left.speaker, right.speaker}),
                speech_ids=[event.id for event in ordered],
                start_ms=_round_ms(start_ms),
                end_ms=_round_ms(end_ms),
            )
        )
    return events


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def generate_scenario(config: MeetingConfig) -> dict[str, Any]:
    audio_rng = random.Random(_stable_seed(config.seed, "audio-arrivals"))
    video_rng = random.Random(_stable_seed(config.seed, "video-arrivals"))
    audio_packets = _generate_packets(
        config, "audio", config.nominal_audio_interval_ms, audio_rng
    )
    video_packets = _generate_packets(
        config, "video", config.nominal_video_interval_ms, video_rng
    )
    speech_events = _build_speech_events(config)
    double_talk_events = _build_double_talk_events(speech_events)

    event_timeline = {
        "speech_events": [event.to_dict() for event in speech_events],
        "double_talk_events": [event.to_dict() for event in double_talk_events],
    }
    event_signature = stable_hash(event_timeline)

    def stream_summary(records: list[PacketRecord]) -> dict[str, Any]:
        lost = sum(record.lost for record in records)
        return {
            "packets": len(records),
            "received_packets": len(records) - lost,
            "lost_packets": lost,
            "loss_rate": round(lost / len(records), 6) if records else 0.0,
        }

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "seed": config.seed,
        "duration_s": config.duration_s,
        "slot_s": config.slot_s,
        "configuration": config.to_dict(),
        "event_timeline": event_timeline,
        "event_signature": event_signature,
        "audio_packets": [record.to_dict() for record in audio_packets],
        "video_packets": [record.to_dict() for record in video_packets],
        "network_summary": {
            "audio": stream_summary(audio_packets),
            "video": stream_summary(video_packets),
            "jitter_bursts": [burst.__dict__ for burst in config.jitter_bursts],
            "loss_bursts": [burst.__dict__ for burst in config.loss_bursts],
        },
        "summary": {
            "audio_packet_count": len(audio_packets),
            "video_packet_count": len(video_packets),
            "audio_loss_rate": stream_summary(audio_packets)["loss_rate"],
            "video_loss_rate": stream_summary(video_packets)["loss_rate"],
            "speech_event_count": len(speech_events),
            "double_talk_event_count": len(double_talk_events),
            "total_double_talk_ms": round(
                sum(event.duration_ms for event in double_talk_events), 3
            ),
            "event_signature": event_signature,
        },
    }
    payload["fingerprint"] = stable_hash(payload)
    return payload


def scenario_packets_csv_rows(scenario: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in ("audio_packets", "video_packets"):
        rows.extend(scenario[key])
    return rows
