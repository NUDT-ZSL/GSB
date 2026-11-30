"""端到端离线质检管线。

- 短通话：一次性载入并完成 VAD、嵌入聚类、转写、意图、槽位、摘要。
- 长通话：按块流式读取，VAD 状态跨块延续，聚类质心在首个块确定后冻结，
  后续块只做最近质心分配，保证说话人标签跨分段一致。
"""

from __future__ import annotations

import numpy as np

from .config import (
    LONG_CALL_SECONDS,
    ROLE_AGENT,
    ROLE_CUSTOMER,
    SAMPLE_RATE,
    STREAM_CHUNK_SECONDS,
    frame_len,
)
from .intent import classify_intent, load_intent_definitions
from .slots import extract_slots, load_slot_definitions
from .speaker import ClusterResult, cluster_speakers, extract_embedding
from .summary import build_summary
from .transcribe import (
    TokenEvent,
    TranscribedSegment,
    decode_segment_tokens,
    transcribe,
)
from .vad import VadSegment, run_vad
from .wavio import StreamingWavReader, read_wav


def _merge_border_segments(
    segments: list[VadSegment], max_gap_seconds: float = 0.12
) -> list[VadSegment]:
    """合并流式块边界处被拆开的同一语音段。"""
    if not segments:
        return segments
    merged = [segments[0]]
    for segment in segments[1:]:
        previous = merged[-1]
        if (
            segment.start - previous.end <= max_gap_seconds
            and segment.start_sample <= previous.end_sample + frame_len()
        ):
            previous.end = segment.end
            previous.end_sample = segment.end_sample
        else:
            merged.append(segment)
    return merged


def run_offline_pipeline(
    wav_path: str,
    slot_definition_path: str,
    intent_definition_path: str,
) -> dict:
    samples, sample_rate = read_wav(wav_path)
    if sample_rate != SAMPLE_RATE:
        raise ValueError(f"采样率必须为 {SAMPLE_RATE}Hz，实际为 {sample_rate}")

    duration = samples.shape[0] / sample_rate
    streaming = duration > LONG_CALL_SECONDS

    if not streaming:
        segments, _, _ = run_vad(samples)
        embeddings = (
            np.stack(
                [
                    extract_embedding(
                        samples[seg.start_sample : seg.end_sample]
                    )
                    for seg in segments
                ]
            )
            if segments
            else np.zeros((0, 1))
        )
        cluster = (
            cluster_speakers(embeddings)
            if segments
            else ClusterResult(
                labels=np.zeros(0, np.int32),
                centroids=np.zeros((2, 1)),
                similarities=np.zeros(0),
                cluster_to_role={0: ROLE_AGENT, 1: ROLE_CUSTOMER},
            )
        )
        transcribed, all_events = transcribe(samples, segments, cluster)
    else:
        transcribed, all_events, cluster = _run_streaming(wav_path)
        segments = [
            VadSegment(
                start=item.start,
                end=item.end,
                start_sample=int(item.start * SAMPLE_RATE),
                end_sample=int(item.end * SAMPLE_RATE),
            )
            for item in transcribed
        ]

    intent_definition = load_intent_definitions(intent_definition_path)
    slot_definition = load_slot_definitions(slot_definition_path)
    intent = classify_intent(transcribed, intent_definition)
    slot_results = extract_slots(all_events, slot_definition)
    summary = build_summary(transcribed, slot_results, intent_definition_path)

    return {
        "audio": wav_path,
        "duration_seconds": round(duration, 3),
        "processing_mode": "streaming" if streaming else "offline",
        "speaker_roles": cluster.cluster_to_role,
        "speaker_similarities": [float(value) for value in cluster.similarities],
        "segments": [item.to_dict() for item in transcribed],
        "overlap_events": [event.to_dict() for event in all_events if event.overlap],
        "intent": intent.to_dict(),
        "slots": [item.to_dict() for item in slot_results],
        "summary": summary,
    }


def _run_streaming(
    wav_path: str,
) -> tuple[list[TranscribedSegment], list[TokenEvent], ClusterResult]:
    """长通话流式处理。

    每次只保留一个音频块及其段缓存，不把整通音频载入内存；
    聚类质心在首个含语音的块确定后即冻结，后续块按最近质心分配，
    因此同一说话人在跨分段时标签保持一致。
    """
    reader = StreamingWavReader(
        wav_path,
        chunk_seconds=STREAM_CHUNK_SECONDS,
        overlap_samples=frame_len(),
    )
    frozen_centroids: np.ndarray | None = None
    frozen_roles: dict[int, str] = {0: ROLE_AGENT, 1: ROLE_CUSTOMER}
    raw_segments: list[VadSegment] = []
    raw_embeddings: list[np.ndarray] = []
    audio_cache: list[tuple[int, int, np.ndarray]] = []

    try:
        for block, block_start in reader:
            local_segments, _, _ = run_vad(block)
            for segment in local_segments:
                local_start = segment.start_sample
                local_end = segment.end_sample
                local_audio = block[local_start:local_end].copy()

                segment.start_sample += block_start
                segment.end_sample += block_start
                segment.start = segment.start_sample / SAMPLE_RATE
                segment.end = segment.end_sample / SAMPLE_RATE

                audio_cache.append(
                    (segment.start_sample, segment.end_sample, local_audio)
                )
                raw_embeddings.append(extract_embedding(local_audio))
            raw_segments.extend(local_segments)

            # 首块确定质心并冻结；后续块直接复用，保证跨段标签一致
            if frozen_centroids is None and raw_embeddings:
                probe = cluster_speakers(np.stack(raw_embeddings))
                frozen_centroids = probe.centroids
                frozen_roles = probe.cluster_to_role
    finally:
        reader.close()

    merged_segments = _merge_border_segments(raw_segments)
    merged_embeddings = _rebuild_embeddings(
        merged_segments, raw_segments, raw_embeddings
    )
    cluster = cluster_speakers(
        merged_embeddings, existing_centroids=frozen_centroids
    )
    cluster.cluster_to_role = frozen_roles

    role_by_speaker_index = {0: ROLE_AGENT, 1: ROLE_CUSTOMER}
    transcribed: list[TranscribedSegment] = []
    all_events: list[TokenEvent] = []
    for index, segment in enumerate(merged_segments):
        audio = _collect_segment_audio(segment, audio_cache)
        local_segment = VadSegment(
            start=0.0,
            end=audio.shape[0] / SAMPLE_RATE,
            start_sample=0,
            end_sample=audio.shape[0],
        )
        events = decode_segment_tokens(
            audio, local_segment, role_by_speaker_index
        )
        for event in events:
            event.start += segment.start
            event.end += segment.start
        cluster_id = int(cluster.labels[index])
        dominant = cluster.cluster_to_role[cluster_id]
        dominant_events = [
            event for event in events if event.speaker == dominant
        ]
        dominant_events.sort(key=lambda event: event.start)
        transcribed.append(
            TranscribedSegment(
                index=index,
                speaker=dominant,
                start=segment.start,
                end=segment.end,
                tokens=dominant_events,
            )
        )
        all_events.extend(events)
    all_events.sort(key=lambda event: (event.start, event.speaker))
    return transcribed, all_events, cluster


def _rebuild_embeddings(
    merged_segments: list[VadSegment],
    raw_segments: list[VadSegment],
    raw_embeddings: list[np.ndarray],
) -> np.ndarray:
    """边界合并时把被拆分段的嵌入按长度加权平均后重新归一化。"""
    rebuilt: list[np.ndarray] = []
    for segment in merged_segments:
        matched = [
            idx
            for idx, old in enumerate(raw_segments)
            if old.start_sample >= segment.start_sample - 1
            and old.end_sample <= segment.end_sample + 1
        ]
        if not matched:
            rebuilt.append(np.zeros_like(raw_embeddings[0]))
            continue
        vectors = np.stack([raw_embeddings[idx] for idx in matched])
        lengths = np.array(
            [
                max(
                    raw_segments[idx].end_sample
                    - raw_segments[idx].start_sample,
                    1,
                )
                for idx in matched
            ],
            dtype=np.float64,
        )
        combined = (vectors * lengths[:, None]).sum(axis=0) / lengths.sum()
        rebuilt.append(combined / (np.linalg.norm(combined) + 1e-12))
    return np.stack(rebuilt)


def _collect_segment_audio(
    segment: VadSegment,
    audio_cache: list[tuple[int, int, np.ndarray]],
) -> np.ndarray:
    pieces = [
        (start_sample, audio)
        for start_sample, end_sample, audio in audio_cache
        if end_sample > segment.start_sample
        and start_sample < segment.end_sample
    ]
    pieces.sort(key=lambda item: item[0])
    if not pieces:
        return np.zeros(frame_len(), dtype=np.float32)
    return np.concatenate([audio for _, audio in pieces])
