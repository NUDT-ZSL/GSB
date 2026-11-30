"""逐段转写解码器。

合成音频把受控词表中的每个词编码为特征频率，且两个说话人使用固定频率偏移。
解码器在每个语音段内滑动分析窗，通过局部频率能量判定：
1) 当前时间点说了哪个词；2) 词属于哪个说话人；3) 是否双方重叠（插话）。
输出保留词级时间边界，且文本严格归属到对应说话人段，不跨边界混入。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import (
    SAMPLE_RATE,
    TOKEN_DURATION,
    TOKEN_GAP,
    frame_len,
    hop_len,
)
from .speaker import ClusterResult
from .vad import VadSegment
from .vocab import DIGIT_IDS, ID_TO_WORD, token_frequency

DIGIT_TO_CHAR = {
    "零": "0",
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}


@dataclass
class TokenEvent:
    word: str
    word_id: int
    speaker: str
    start: float
    end: float
    overlap: bool = False

    def to_dict(self) -> dict:
        return {
            "word": self.word,
            "speaker": self.speaker,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "overlap": self.overlap,
        }


@dataclass
class TranscribedSegment:
    index: int
    speaker: str
    start: float
    end: float
    tokens: list[TokenEvent] = field(default_factory=list)

    @property
    def text(self) -> str:
        # 段文本只取主导说话人的词，杜绝跨说话人文本混入
        own_tokens = [
            token for token in self.tokens if token.speaker == self.speaker
        ]
        return _tokens_to_text(own_tokens)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "speaker": self.speaker,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "token_boundaries": [
                {
                    "word": event.word,
                    "speaker": event.speaker,
                    "start": round(event.start, 3),
                    "end": round(event.end, 3),
                    "overlap": event.overlap,
                }
                for event in self.tokens
            ],
        }


def _tokens_to_text(tokens: list[TokenEvent]) -> str:
    """把词事件还原为文本，相邻数字合并为连续号码，其余词保持分词边界。"""
    parts: list[str] = []
    digit_buffer: list[str] = []

    def flush_digits() -> None:
        if digit_buffer:
            parts.append("".join(DIGIT_TO_CHAR[word] for word in digit_buffer))
            digit_buffer.clear()

    for event in tokens:
        if event.word_id in DIGIT_IDS:
            digit_buffer.append(event.word)
        else:
            flush_digits()
            parts.append(event.word)
    flush_digits()
    return " ".join(parts)


def _bin_magnitude(spectrum: np.ndarray, freqs: np.ndarray, target: float) -> float:
    """候选频率均为频率分辨率整数倍，直接取对应 bin 的精确幅度。"""
    idx = int(round(target / freqs[1]))
    return float(spectrum[idx])


def _local_sidelobe(
    spectrum: np.ndarray, freqs: np.ndarray, target: float
) -> float:
    """目标 bin 两侧旁瓣水平（取邻域中位数），用于主瓣/旁瓣判别。"""
    idx = int(round(target / freqs[1]))
    neighbors = np.concatenate(
        [spectrum[max(0, idx - 4) : idx - 1], spectrum[idx + 2 : idx + 5]]
    )
    return float(np.median(neighbors)) if neighbors.size else 0.0


def _intersection(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def decode_segment_tokens(
    samples: np.ndarray,
    segment: VadSegment,
    role_by_speaker_index: dict[int, str],
) -> list[TokenEvent]:
    """时间槽网格解码。

    合成语音每个词固定占用 TOKEN_DURATION、词间隔 TOKEN_GAP，因此按
    TOKEN_DURATION + TOKEN_GAP 划分时间槽：
    - 每个时间槽取最强词峰作为该槽的词，旁瓣天然弱于主瓣，不会胜出；
    - 角色由该词两个候选 bin 的能量占优方决定；
    - 槽内存在两个能量接近的不同词峰时，判为双人重叠说话。
    """
    chunk = samples[segment.start_sample : segment.end_sample]
    win = frame_len()
    hop = hop_len()
    if chunk.shape[0] < win:
        return []
    freqs = np.fft.rfftfreq(win, d=1.0 / SAMPLE_RATE)
    window = np.hamming(win)
    starts = np.arange(0, chunk.shape[0] - win + 1, hop)

    vocabulary_size = len(ID_TO_WORD)
    candidate_bins = sorted(
        {
            int(round(token_frequency(word_id, speaker_index) / freqs[1]))
            for word_id in range(vocabulary_size)
            for speaker_index in (0, 1)
        }
    )
    slot_period = int((TOKEN_DURATION + TOKEN_GAP) * SAMPLE_RATE)
    # 先逐窗收集 (中心时刻, 词能量矩阵)，再做相位对齐
    frame_records: list[tuple[int, np.ndarray]] = []
    for start in starts:
        frame = chunk[start : start + win] * window
        spectrum = np.abs(np.fft.rfft(frame, n=win)) / win
        candidate_magnitudes = spectrum[candidate_bins]
        # 静默区候选 bin 幅度普遍 < 0.003，真实词峰约 0.04-0.16
        threshold = max(
            0.012, float(np.median(candidate_magnitudes)) * 8.0
        )
        energy_row = np.zeros((vocabulary_size, 2), dtype=np.float64)
        for word_id in range(vocabulary_size):
            mag_agent = _bin_magnitude(
                spectrum, freqs, token_frequency(word_id, 0)
            )
            mag_customer = _bin_magnitude(
                spectrum, freqs, token_frequency(word_id, 1)
            )
            peak = max(mag_agent, mag_customer)
            if peak <= threshold:
                continue
            energy_row[word_id, 0] = mag_agent
            energy_row[word_id, 1] = mag_customer
        frame_records.append((start + win // 2, energy_row))

    # 相位对齐：在 0..slot_period 范围内扫描偏移，使各槽主峰能量最集中
    def build_slots(offset: int) -> tuple[np.ndarray, np.ndarray]:
        count = int(np.ceil((chunk.shape[0] + slot_period) / slot_period))
        energy = np.zeros((count, vocabulary_size, 2), dtype=np.float64)
        frames = np.zeros(count, dtype=np.int32)
        for center, row in frame_records:
            slot_index = int((center + offset) // slot_period)
            energy[slot_index] += row
            frames[slot_index] += 1
        return energy, frames

    best_offset = 0
    best_concentration = -1.0
    for offset in range(0, slot_period, hop):
        energy, frames = build_slots(offset)
        peak_per_slot = energy.max(axis=(1, 2))
        occupied = peak_per_slot[peak_per_slot > 0]
        # 集中度 = 有词槽的主峰均值，相位对齐时同一词能量不被拆分
        concentration = float(occupied.mean()) if occupied.size else 0.0
        if concentration > best_concentration:
            best_concentration = concentration
            best_offset = offset
    slot_energy, slot_frames = build_slots(best_offset)
    slot_count = slot_energy.shape[0]

    events: list[TokenEvent] = []
    token_samples = int(TOKEN_DURATION * SAMPLE_RATE)
    for slot_index in range(slot_count):
        if slot_frames[slot_index] < 2:
            continue
        word_peaks = slot_energy[slot_index].max(axis=1)
        if word_peaks.max() <= 0:
            continue
        ordered = np.argsort(word_peaks)[::-1]
        primary = int(ordered[0])
        primary_energy = word_peaks[primary]
        slot_start = slot_index * slot_period

        chosen: list[tuple[int, int]] = []
        speaker_index = int(
            np.argmax(slot_energy[slot_index, primary])
        )
        chosen.append((primary, speaker_index))

        # 重叠检测：次强词峰能量达到主峰 0.6 以上且为不同词，判为插话
        for candidate in ordered[1:]:
            candidate = int(candidate)
            if word_peaks[candidate] < primary_energy * 0.6:
                break
            other_speaker = int(
                np.argmax(slot_energy[slot_index, candidate])
            )
            if other_speaker != speaker_index:
                chosen.append((candidate, other_speaker))
            break

        for word_id, role_index in chosen:
            events.append(
                TokenEvent(
                    word=ID_TO_WORD[word_id],
                    word_id=word_id,
                    speaker=role_by_speaker_index[role_index],
                    start=segment.start + slot_start / SAMPLE_RATE,
                    end=segment.start
                    + (slot_start + token_samples) / SAMPLE_RATE,
                )
            )

    # 时间重叠的两个不同说话人词事件互相标记 overlap
    events.sort(key=lambda event: (event.start, event.speaker))
    for i, event in enumerate(events):
        for other in events[i + 1 :]:
            if other.start > event.end:
                break
            if other.speaker != event.speaker and other.word_id != event.word_id:
                event.overlap = True
                other.overlap = True

    # 时间槽解码天然一词一事件，无需再做合并；相邻重复词（如两个"五"）
    # 占据不同时间槽，必须保留为独立事件
    events.sort(key=lambda event: (event.start, event.speaker))
    return events


def transcribe(
    samples: np.ndarray,
    segments: list[VadSegment],
    cluster: ClusterResult,
) -> tuple[list[TranscribedSegment], list[TokenEvent]]:
    """对全部语音段执行转写，返回逐段结果与全局词事件时间线。"""
    transcribed: list[TranscribedSegment] = []
    all_events: list[TokenEvent] = []
    # 特征频率偏移绑定固定角色：客服使用 speaker_index=0，客户使用 1
    role_by_speaker_index = {
        0: next(
            role for role in cluster.cluster_to_role.values() if role == "客服"
        ),
        1: next(
            role for role in cluster.cluster_to_role.values() if role == "客户"
        ),
    }
    for index, segment in enumerate(segments):
        cluster_id = int(cluster.labels[index])
        dominant = cluster.cluster_to_role[cluster_id]
        events = decode_segment_tokens(samples, segment, role_by_speaker_index)
        # 段保留全部词事件，文本归属由每个事件的 speaker 字段区分；
        # text 属性只拼接主导说话人，保证不跨说话人混入
        events.sort(key=lambda event: event.start)
        transcribed.append(
            TranscribedSegment(
                index=index,
                speaker=dominant,
                start=segment.start,
                end=segment.end,
                tokens=events,
            )
        )
        all_events.extend(events)
    all_events.sort(key=lambda event: (event.start, event.speaker))
    return transcribed, all_events
