"""基于客服侧转写文本的规则式意图分类。

对客服每个话轮按意图定义中的关键词计分，整通电话取加权后得分最高的意图。
客服话术缺失或所有意图得分都很弱时输出低置信标签，供人工复核。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from .config import LOW_CONFIDENCE, ROLE_AGENT
from .transcribe import TranscribedSegment


@dataclass
class IntentResult:
    label: str
    confidence: float
    scores: dict[str, float]
    low_confidence: bool
    reason: str

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "scores": {key: round(value, 4) for key, value in self.scores.items()},
            "low_confidence": self.low_confidence,
            "reason": self.reason,
        }


def load_intent_definitions(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def classify_intent(
    segments: list[TranscribedSegment], intent_definition: dict
) -> IntentResult:
    categories = intent_definition["intents"]
    fallback_label = intent_definition.get("fallback", "未知意图")
    agent_segments = [seg for seg in segments if seg.speaker == ROLE_AGENT]

    if not agent_segments or all(not seg.text for seg in agent_segments):
        return IntentResult(
            label=fallback_label,
            confidence=0.0,
            scores={category["label"]: 0.0 for category in categories},
            low_confidence=True,
            reason="未检测到客服话术，无法自动判定意图",
        )

    scores: dict[str, float] = {category["label"]: 0.0 for category in categories}
    total_agent_tokens = 0
    for segment in agent_segments:
        words = [token.word for token in segment.tokens]
        total_agent_tokens += len(words)
        for category in categories:
            weight_sum = 0.0
            for keyword in category["keywords"]:
                weight = category.get("keyword_weights", {}).get(keyword, 1.0)
                weight_sum += words.count(keyword) * weight
            if weight_sum:
                # 归一化到话轮长度，避免长话轮天然占优
                scores[category["label"]] += weight_sum / max(len(words), 1)

    if total_agent_tokens == 0:
        return IntentResult(
            label=fallback_label,
            confidence=0.0,
            scores=scores,
            low_confidence=True,
            reason="客服话轮无有效词事件",
        )

    best_label = max(scores, key=scores.get)
    best_score = scores[best_label]
    total_score = sum(scores.values())
    # 置信度 = 头部意图占比 * 头部强度的饱和函数
    share = best_score / total_score if total_score > 0 else 0.0
    strength = best_score / (1.0 + best_score)
    confidence = round(0.6 * share + 0.4 * strength, 4)
    low = confidence < LOW_CONFIDENCE
    reason = (
        "客服关键词证据充分"
        if not low
        else f"最高意图置信度 {confidence} 低于阈值 {LOW_CONFIDENCE}，需人工复核"
    )
    return IntentResult(
        label=best_label if best_score > 0 else fallback_label,
        confidence=confidence if best_score > 0 else 0.0,
        scores=scores,
        low_confidence=low,
        reason=reason,
    )
