"""韵律预测模块。

依据语义标点（逗号/分号/冒号/感叹号/句号）与告警级别关键词生成：
- 停顿位置与停顿帧数（受班次 pause_scale 影响）；
- 重音音节（级别关键词命中）；
- 语速系数；
- 音素帧预算分配（停顿时长变化时重新分配，总帧数误差 <= 配置容差）。

所有计算均为确定性纯函数，同输入同输出。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LevelProfile:
    rate: float
    pause_scale: float
    keywords: tuple[str, ...]


class ProsodyPredictor:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.levels = {
            name: LevelProfile(cfg["rate"], cfg["pause_scale"], tuple(cfg["keywords"]))
            for name, cfg in config["levels"].items()
        }
        self.pause_base = config["pause_base_frames"]
        self.base_frames = config["base_phoneme_frames"]
        self.tolerance = config["duration_tolerance_frames"]

    # ------------------------------------------------------------------
    def predict(self, normalized: dict[str, Any], level: str) -> dict[str, Any]:
        profile = self.levels[level]
        sentences = normalized["sentences"]

        marks: list[dict[str, Any]] = []
        stress_indices: list[int] = []
        global_syllable = 0
        for sentence in sentences:
            hanzi = sentence["hanzi"]
            joined = "".join(hanzi)
            local_stress = self._find_stress(joined, profile.keywords)
            for local in local_stress:
                stress_indices.append(global_syllable + local)
            for index, (glyph, pinyin, tone) in enumerate(
                zip(hanzi, sentence["pinyin"], sentence["tones"])
            ):
                marks.append({
                    "kind": "syllable",
                    "global_index": global_syllable + index,
                    "sentence_index": sentence["index"],
                    "hanzi": glyph,
                    "pinyin": pinyin,
                    "tone": tone,
                    "stress": (global_syllable + index) in
                    set(stress_indices),
                    "rate": profile.rate,
                })
            # 句内标点停顿（不含句末终止符，句末终止符合并到最后一个停顿）
            for punct in sentence["punctuation"]:
                pause_type = self._punct_type(punct["mark"])
                if pause_type is None:
                    continue
                base = self.pause_base[pause_type]
                scaled = max(1, int(round(base * profile.pause_scale)))
                marks.append({
                    "kind": "pause",
                    "after_index": global_syllable + punct["after_token"],
                    "punct": punct["mark"],
                    "pause_type": pause_type,
                    "base_frames": base,
                    "frames": scaled,
                })
            global_syllable += len(hanzi)

        # 重新排序：按 after_index/global_index 交织，停顿排在对应音节之后
        marks.sort(key=lambda item: (
            item["after_index"] if item["kind"] == "pause" else item["global_index"],
            0 if item["kind"] == "syllable" else 1,
        ))

        pause_frames = sum(item["frames"] for item in marks if item["kind"] == "pause")
        target_frames, phoneme_schedule = self._allocate_phonemes(
            sentences, profile, set(stress_indices), pause_frames,
        )
        total_frames = (
            sum(item["frames"] for item in phoneme_schedule) + pause_frames
        )
        duration_error = abs(total_frames - target_frames)
        assert duration_error <= self.tolerance, (
            f"韵律帧预算超差: {duration_error} > {self.tolerance}"
        )
        sample_rate = self.config["sample_rate"]
        frame_shift = self.config["frame_shift"]
        return {
            "marks": marks,
            "rate": profile.rate,
            "pause_scale": profile.pause_scale,
            "stress_indices": sorted(stress_indices),
            "target_frames": target_frames,
            "total_frames": total_frames,
            "duration_error_ratio": round(duration_error / max(1, target_frames), 6),
            "duration_ms": int(round(total_frames * frame_shift / sample_rate * 1000)),
        }, phoneme_schedule

    # ------------------------------------------------------------------
    def _find_stress(self, joined: str, keywords: tuple[str, ...]) -> list[int]:
        positions: list[int] = []
        for keyword in keywords:
            start = 0
            while True:
                hit = joined.find(keyword, start)
                if hit < 0:
                    break
                positions.extend(range(hit, hit + len(keyword)))
                start = hit + len(keyword)
        return sorted(set(positions))

    @staticmethod
    def _punct_type(mark: str) -> str | None:
        return {
            "，": "comma", ",": "comma",
            "；": "semicolon", ";": "semicolon",
            "：": "colon", ":": "colon",
            "！": "exclaim", "!": "exclaim",
            "。": "period", "？": "period", "?": "period",
        }.get(mark)

    # ------------------------------------------------------------------
    def _allocate_phonemes(self, sentences: list[dict[str, Any]],
                           profile: LevelProfile, stress: set[int],
                           pause_frames: int) -> tuple[int, list[dict[str, Any]]]:
        """把目标时长预算分配到音素；停顿变化时按比例重新分配，保证总误差 <= 容差。"""
        # 1) 构造音素清单与基准帧数
        raw: list[dict[str, Any]] = []
        syllable_index = 0
        for sentence in sentences:
            for hanzi, pinyin, tone in zip(
                sentence["hanzi"], sentence["pinyin"], sentence["tones"]
            ):
                initial, final = split_pinyin(pinyin)
                is_stress = syllable_index in stress
                if initial == "zero":
                    raw.append({
                        "syllable_index": syllable_index, "hanzi": hanzi,
                        "pinyin": pinyin, "tone": tone, "initial": initial,
                        "final": final, "is_initial": True, "stress": is_stress,
                        "base": self.base_frames["zero_initial"],
                    })
                else:
                    raw.append({
                        "syllable_index": syllable_index, "hanzi": hanzi,
                        "pinyin": pinyin, "tone": tone, "initial": initial,
                        "final": final, "is_initial": True, "stress": is_stress,
                        "base": self.base_frames["initial"] + (1 if is_stress else 0),
                    })
                    raw.append({
                        "syllable_index": syllable_index, "hanzi": hanzi,
                        "pinyin": pinyin, "tone": tone, "initial": initial,
                        "final": final, "is_initial": False, "stress": is_stress,
                        "base": self.base_frames["final"] + (1 if is_stress else 0),
                    })
                syllable_index += 1

        # 2) 语速系数决定音素预算：rate 越快帧数越少
        base_total = sum(item["base"] for item in raw)
        scaled_total = base_total / profile.rate
        # 目标总帧数取整后，扣除停顿得到音素预算
        target_total = int(round(scaled_total + pause_frames))
        phoneme_budget = target_total - pause_frames

        # 3) 最大余数法按基准权重分配，保证总和精确等于预算
        weights = [item["base"] for item in raw]
        frames = largest_remainder(weights, phoneme_budget)

        schedule: list[dict[str, Any]] = []
        cursor = 0
        for phoneme_index, (item, frame_count) in enumerate(zip(raw, frames)):
            schedule.append({
                "phoneme_index": phoneme_index,
                "syllable_index": item["syllable_index"],
                "hanzi": item["hanzi"],
                "pinyin": item["pinyin"],
                "tone": item["tone"],
                "initial": item["initial"],
                "final": item["final"],
                "is_initial": item["is_initial"],
                "stress": item["stress"],
                "frames": frame_count,
                "start_frame": cursor,
            })
            cursor += frame_count
        return target_total, schedule


def largest_remainder(weights: list[int], total: int) -> list[int]:
    """最大余数法整数分配，保证 sum(result) == total（total >= 非零权重数）。"""
    weight_sum = sum(weights)
    if weight_sum == 0:
        return [0] * len(weights)
    quotas = [total * weight / weight_sum for weight in weights]
    floors = [int(math.floor(quota)) for quota in quotas]
    remainder = total - sum(floors)
    order = sorted(
        range(len(weights)),
        key=lambda idx: (quotas[idx] - floors[idx], weights[idx]),
        reverse=True,
    )
    for idx in order[:remainder]:
        floors[idx] += 1
    return floors


_INITIALS = (
    "zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k",
    "h", "j", "q", "x", "r", "z", "c", "s", "y", "w",
)
_ZERO_INITIAL_FINALS = {
    "a", "o", "e", "ai", "ei", "ao", "ou", "an", "en", "ang", "eng",
    "er", "yi", "wu", "yu", "ye", "yue", "yuan", "yin", "yun", "ying",
}


def split_pinyin(pinyin: str) -> tuple[str, str]:
    """把带调拼音拆成 (声母, 韵母)；零声母返回 ('zero', 韵母)。"""
    body = pinyin[:-1]
    for initial in _INITIALS:
        if body.startswith(initial):
            return initial, body[len(initial):]
    return "zero", body
