"""把人工编写的双人通话脚本合成为单声道 WAV，并生成真值标注。

脚本中的每个话轮由受控词表中的词组成：
- 词 -> 特征频率（携带"说的是什么"）
- 角色基频谐波载波（携带"是谁在说"）
支持 overlap=true 的插话：插话话轮与上一话轮时间重叠，模拟双人同时说话；
短确认由脚本中的短话轮自然体现。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np

from .config import (
    AGENT_F0,
    CARRIER_AMPLITUDE,
    CUSTOMER_F0,
    F0_STEP,
    ROLE_AGENT,
    ROLE_CUSTOMER,
    SAMPLE_RATE,
    TOKEN_AMPLITUDE,
    TOKEN_DURATION,
    TOKEN_GAP,
    TURN_GAP,
)
from .vocab import WORD_TO_ID, word_id, token_frequency
from .wavio import write_wav

ROLE_TO_SPEAKER_INDEX = {ROLE_AGENT: 0, ROLE_CUSTOMER: 1}
ROLE_TO_F0 = {ROLE_AGENT: AGENT_F0, ROLE_CUSTOMER: CUSTOMER_F0}


@dataclass
class GroundTruthToken:
    word: str
    speaker: str
    start: float
    end: float
    overlap: bool


def _carrier(role: str, sample_count: int, offset: int) -> np.ndarray:
    """低基频 + 二次谐波构成的说话人载波，决定嵌入聚类可分性。"""
    time_axis = (np.arange(sample_count) + offset) / SAMPLE_RATE
    f0 = ROLE_TO_F0[role]
    wave = np.sin(2 * np.pi * f0 * time_axis)
    wave += 0.5 * np.sin(2 * np.pi * (f0 + F0_STEP) * time_axis)
    return CARRIER_AMPLITUDE * wave


def _render_token(role: str, word: str, offset: int) -> np.ndarray:
    sample_count = int(TOKEN_DURATION * SAMPLE_RATE)
    time_axis = (np.arange(sample_count) + offset) / SAMPLE_RATE
    speaker_index = ROLE_TO_SPEAKER_INDEX[role]
    frequency = token_frequency(word_id(word), speaker_index)
    tone = TOKEN_AMPLITUDE * np.sin(2 * np.pi * frequency * time_axis)
    # 淡入淡出避免爆音
    fade = int(0.01 * SAMPLE_RATE)
    envelope = np.ones(sample_count)
    envelope[:fade] = np.linspace(0, 1, fade)
    envelope[-fade:] = np.linspace(1, 0, fade)
    return (tone + _carrier(role, sample_count, offset)) * envelope


def _render_turn(role: str, words: list[str], offset: int) -> np.ndarray:
    pieces: list[np.ndarray] = []
    gap_samples = int(TOKEN_GAP * SAMPLE_RATE)
    for index, word in enumerate(words):
        if word not in WORD_TO_ID:
            raise KeyError(f"脚本包含受控词表外的词: {word}")
        pieces.append(_render_token(role, word, offset))
        offset += pieces[-1].shape[0]
        if index < len(words) - 1:
            pieces.append(np.zeros(gap_samples, dtype=np.float32))
            offset += gap_samples
    return np.concatenate(pieces).astype(np.float32)


def synthesize_call(script: dict, wav_path: str, ground_truth_path: str) -> dict:
    """根据脚本合成 WAV 与逐词真值标注。"""
    turns = script["turns"]
    # 先计算每个话轮的采样长度与起止时间
    rendered_turns: list[tuple[np.ndarray, float, bool, str, list[str]]] = []
    cursor = 0
    boundaries: list[dict] = []
    overlap_cursor = 0.0

    for turn in turns:
        role = turn["speaker"]
        words = turn["words"]
        audio = _render_turn(role, words, cursor)
        is_overlap = bool(turn.get("overlap", False))
        start_time = cursor / SAMPLE_RATE
        if is_overlap and rendered_turns:
            # 插话从上一话轮的后 35% 处开始，保证重叠但仍可被 VAD 切成独立能量段
            previous = rendered_turns[-1]
            previous_start = previous[1]
            previous_duration = previous[0].shape[0] / SAMPLE_RATE
            start_time = previous_start + previous_duration * 0.65
            cursor = int(start_time * SAMPLE_RATE)
        else:
            if rendered_turns:
                cursor += int(TURN_GAP * SAMPLE_RATE)
                start_time = cursor / SAMPLE_RATE
        rendered_turns.append((audio, start_time, is_overlap, role, words))
        boundaries.append(
            {
                "speaker": role,
                "start": round(start_time, 4),
                "end": round(start_time + audio.shape[0] / SAMPLE_RATE, 4),
                "overlap": is_overlap,
                "words": words,
            }
        )
        cursor += audio.shape[0]
        overlap_cursor = max(overlap_cursor, start_time + audio.shape[0] / SAMPLE_RATE)

    total_samples = int(overlap_cursor * SAMPLE_RATE) + int(0.3 * SAMPLE_RATE)
    mix = np.zeros(total_samples, dtype=np.float32)
    token_truth: list[GroundTruthToken] = []

    for audio, start_time, is_overlap, role, words in rendered_turns:
        offset = int(start_time * SAMPLE_RATE)
        end = min(offset + audio.shape[0], total_samples)
        mix[offset:end] += audio[: end - offset]
        # 逐词真值
        token_cursor = offset
        token_samples = int(TOKEN_DURATION * SAMPLE_RATE)
        gap_samples = int(TOKEN_GAP * SAMPLE_RATE)
        for index, word in enumerate(words):
            token_start = token_cursor / SAMPLE_RATE
            token_end = (token_cursor + token_samples) / SAMPLE_RATE
            token_truth.append(
                GroundTruthToken(
                    word=word,
                    speaker=role,
                    start=token_start,
                    end=token_end,
                    overlap=is_overlap,
                )
            )
            token_cursor += token_samples
            if index < len(words) - 1:
                token_cursor += gap_samples

    # 轻微确定性背景噪声，模拟真实录音底噪
    rng = np.random.default_rng(seed=script.get("seed", 42))
    noise = rng.normal(0, 0.004, size=mix.shape).astype(np.float32)
    mix = mix + noise
    mix = mix / max(np.max(np.abs(mix)), 1.0)
    write_wav(wav_path, mix)

    ground_truth = {
        "call_id": script["call_id"],
        "sample_rate": SAMPLE_RATE,
        "duration": round(total_samples / SAMPLE_RATE, 3),
        "turns": boundaries,
        "tokens": [
            {
                "word": item.word,
                "speaker": item.speaker,
                "start": round(item.start, 4),
                "end": round(item.end, 4),
                "overlap": item.overlap,
            }
            for item in token_truth
        ],
        "expected_intent": script["expected_intent"],
        "expected_slots": script["expected_slots"],
    }
    with open(ground_truth_path, "w", encoding="utf-8") as handle:
        json.dump(ground_truth, handle, ensure_ascii=False, indent=2)
    return ground_truth
