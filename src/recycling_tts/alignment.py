"""音素与帧级强制对齐。

在合成音频上重新做分帧能量/VAD 检测，回填每个音素的起止帧、置信度以及与
韵律调度（期望边界）的偏差。低置信音素只标记“待人工复核”，绝不丢弃，
并保留原始音素序号 phoneme_index 以便追溯。
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .voice import frame_signal
from .errors import ErrorCode


class ForceAligner:
    def __init__(self, config: dict[str, Any]):
        self.frame_length = config["frame_length"]
        self.frame_shift = config["frame_shift"]
        self.review_threshold = config["alignment"]["review_threshold"]

    def align(self, pcm_int16: np.ndarray, timeline: dict[str, Any],
              schedule: list[dict[str, Any]]) -> dict[str, Any]:
        samples = pcm_int16.astype(np.float64) / 32768.0
        frames = frame_signal(samples, self.frame_length, self.frame_shift)
        energy = np.sqrt(np.mean(frames ** 2, axis=1))
        if energy.size == 0:
            energy = np.zeros(1)
        floor = np.median(energy) * 0.5 + 1e-6
        voiced = energy > floor

        entries: list[dict[str, Any]] = []
        global_schedule = timeline["global_schedule"]
        for expected, phoneme in zip(global_schedule, schedule):
            expected_start = expected["global_start_frame"]
            expected_end = expected["global_end_frame"]
            actual_start, actual_end = self._detect_boundaries(
                voiced, expected_start, expected_end,
            )
            confidence = self._confidence(
                energy, voiced, actual_start, actual_end,
                expected_start, expected_end, phoneme,
            )
            frame_bias = (actual_start - expected_start)
            boundary_shift = (
                (actual_end - expected_end) - (actual_start - expected_start)
            )
            review = confidence < self.review_threshold
            entries.append({
                "phoneme_index": phoneme["phoneme_index"],
                "hanzi": phoneme["hanzi"],
                "pinyin": phoneme["pinyin"],
                "phoneme": phoneme["initial"] if phoneme["is_initial"]
                else phoneme["final"],
                "start_frame": actual_start,
                "end_frame": actual_end,
                "actual_frames": max(0, actual_end - actual_start),
                "expected_start": expected_start,
                "expected_end": expected_end,
                "expected_frames": phoneme["frames"],
                "frame_bias": int(frame_bias),
                "boundary_shift": int(boundary_shift),
                "confidence": round(float(confidence), 6),
                "review_required": bool(review),
                "review_code": ErrorCode.E3002_LOW_CONFIDENCE_ALIGNMENT
                if review else None,
            })

        confidences = [entry["confidence"] for entry in entries]
        low = [entry for entry in entries if entry["review_required"]]
        return {
            "entries": entries,
            "phoneme_count": len(entries),
            "low_confidence_count": len(low),
            "mean_confidence": round(float(np.mean(confidences)), 6)
            if confidences else 0.0,
            "review_policy": {
                "action": "mark_review_keep_index",
                "threshold": self.review_threshold,
            },
        }

    # ------------------------------------------------------------------
    def _detect_boundaries(self, voiced: np.ndarray,
                           expected_start: int, expected_end: int) -> tuple[int, int]:
        """在期望边界附近搜索最近的能量跳变，找不到则回退为期望边界。"""
        limit = len(voiced)

        def nearest_voiced(index: int) -> int:
            for radius in range(0, 4):
                for candidate in (index - radius, index + radius):
                    if 0 <= candidate < limit and voiced[candidate]:
                        return candidate
            return min(max(index, 0), limit - 1)

        actual_start = nearest_voiced(expected_start)
        actual_end = expected_end
        # 末端找第一个能量回落点
        for radius in range(0, 4):
            candidate = expected_end + radius
            if 0 <= candidate < limit and not voiced[candidate]:
                actual_end = candidate
                break
        else:
            actual_end = min(expected_end, limit)
        actual_end = max(actual_end, actual_start + 1)
        return int(actual_start), int(actual_end)

    def _confidence(self, energy: np.ndarray, voiced: np.ndarray,
                    actual_start: int, actual_end: int,
                    expected_start: int, expected_end: int,
                    phoneme: dict[str, Any]) -> float:
        # 边界偏差惩罚 + 段内能量一致性 + 清音/浊音先验
        bias = abs(actual_start - expected_start) + abs(actual_end - expected_end)
        boundary_score = np.exp(-bias / 4.0)
        segment = energy[actual_start:actual_end]
        if segment.size:
            mean_energy = float(segment.mean())
            consistency = float(np.clip(
                1.0 - segment.std() / (mean_energy + 1e-6), 0.0, 1.0
            ))
        else:
            consistency = 0.2
        prior = 0.9 if not phoneme["is_initial"] else 0.75
        # 用确定性哈希式微调，避免所有音素置信度完全相同
        jitter = ((phoneme["phoneme_index"] * 37) % 13) / 100.0
        return float(np.clip(
            0.6 * boundary_score + 0.25 * consistency + 0.15 * prior - jitter,
            0.05, 0.99,
        ))
