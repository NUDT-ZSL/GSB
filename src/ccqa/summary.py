"""结构化会话摘要：按时间顺序列出关键交互片段。"""

from __future__ import annotations

from .intent import load_intent_definitions
from .slots import SlotResult
from .transcribe import TranscribedSegment

# 开场寒暄与信息采集话术本身不承载解决方案意图，不计入低置信复核
NON_SOLUTION_TURNS = {
    "您好",
    "客服",
    "热线",
    "请问",
    "请",
    "提供",
    "地址",
    "号楼",
    "单元",
    "联系电话",
    "编号",
    "预约",
    "时间",
    "明天",
    "上午",
    "下午",
    "谢谢",
    "再见",
    "好的",
    "明白",
    "收到",
    "确认",
    "需要",
    "什么",
    "服务",
    "麻烦",
    "可以",
}


def _segment_intent(
    text_words: list[str], categories: list[dict]
) -> tuple[str, float]:
    best_label = ""
    best_score = 0.0
    for category in categories:
        score = sum(text_words.count(keyword) for keyword in category["keywords"])
        if score > best_score:
            best_score = score
            best_label = category["label"]
    return best_label, float(best_score)


def build_summary(
    segments: list[TranscribedSegment],
    slot_results: list[SlotResult],
    intent_definition_path: str,
) -> list[dict]:
    intent_definition = load_intent_definitions(intent_definition_path)
    categories = intent_definition["intents"]

    # 建立时间区间 -> 该区间内出现的槽位值索引
    fragments: list[dict] = []
    for segment in segments:
        if not segment.tokens:
            continue
        words = [token.word for token in segment.tokens]
        local_intent, intent_score = _segment_intent(words, categories)
        filled_slots: list[dict] = []
        for slot in slot_results:
            hits = [
                occurrence.to_dict()
                for occurrence in slot.occurrences
                if occurrence.start >= segment.start - 0.05
                and occurrence.end <= segment.end + 0.05
            ]
            if hits:
                filled_slots.append({"slot": slot.name, "values": hits})

        overlap = any(token.overlap for token in segment.tokens)
        is_short_confirm = len(segment.tokens) <= 2
        own_words = [
            token.word
            for token in segment.tokens
            if token.speaker == segment.speaker
        ]
        is_agent_turn = segment.speaker == "客服"
        solution_words = [
            word for word in own_words if word not in NON_SOLUTION_TURNS
        ]
        fragments.append(
            {
                "index": segment.index,
                "speaker": segment.speaker,
                "start": round(segment.start, 3),
                "end": round(segment.end, 3),
                "excerpt": segment.text,
                "segment_intent": local_intent or "未命中意图关键词",
                "intent_keyword_hits": intent_score,
                "filled_slots": filled_slots,
                "contains_overlap": overlap,
                "is_short_confirm": is_short_confirm,
                "needs_review": is_agent_turn
                and intent_score == 0
                and not is_short_confirm
                and bool(solution_words),
            }
        )
    return fragments
