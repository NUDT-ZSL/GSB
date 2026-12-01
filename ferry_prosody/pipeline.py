from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from .context import ContextConfig
from .dictionary import PhonemeDictionary
from .duration import predict_sentence_durations
from .errors import ErrorCode, Severity, diagnostic
from .models import (
    Diagnostic,
    DocumentPrediction,
    Phrase,
    SentencePrediction,
    Syllable,
    Token,
)
from .phrasing import build_phrases
from .tokenizer import ChineseTokenizer, SentenceSlice, split_sentences


def sentence_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def predict_document(
    text: str,
    dictionary: PhonemeDictionary,
    context: ContextConfig,
    *,
    previous: DocumentPrediction | None = None,
    verify_full: bool = False,
    dictionary_diagnostics: list[Diagnostic] | None = None,
) -> DocumentPrediction:
    tokenizer = ChineseTokenizer(dictionary)
    slices = split_sentences(text)
    diagnostics: list[Diagnostic] = []
    diagnostics.extend(context.diagnostics)
    if dictionary_diagnostics:
        diagnostics.extend(dictionary_diagnostics)
    if not text.strip():
        diagnostics.append(
            diagnostic(
                ErrorCode.EMPTY_TEXT,
                Severity.ERROR,
                "输入播报文本为空，未生成任何音节标注。",
                action="请提供至少一个可朗读句子。",
            )
        )
        return DocumentPrediction(
            text=text,
            context_fingerprint=context.fingerprint(),
            sentences=[],
            diagnostics=diagnostics,
            generated_at=_now(),
            incremental_report={
                "mode": "full",
                "recomputed_sentences": [],
                "reused_sentences": [],
                "recomputed_pause_nodes": [],
                "reused_pause_nodes": [],
                "full_equivalence": True,
            },
        )
    if not slices:
        diagnostics.append(
            diagnostic(
                ErrorCode.EMPTY_TEXT,
                Severity.ERROR,
                "文本不含可处理的句子。",
                action="检查标点和文本内容。",
            )
        )

    if previous is not None and context.window_scope == "document":
        diagnostics.append(
            diagnostic(
                ErrorCode.INCREMENTAL_SCOPE_FALLBACK,
                Severity.WARNING,
                "文档级窗口会使未修改句也随全局缩放变化，增量模式已回退为整稿重算。",
                action="若需严格局部增量，请将 window.scope 设为 sentence。",
            )
        )
        previous = None

    previous_sentences: dict[str, SentencePrediction] = {}
    context_changed = False
    if previous is not None:
        context_changed = previous.context_fingerprint != context.fingerprint()
        if not context_changed:
            previous_sentences = {
                item.sentence_id: item for item in previous.sentences
            }

    output_sentences: list[SentencePrediction] = []
    recomputed: list[str] = []
    reused: list[str] = []
    reused_sentence_diagnostics: list[Diagnostic] = []
    cursor = 0

    for index, sentence_slice in enumerate(slices, start=1):
        sentence_id = f"S{index:03d}"
        previous_sentence = previous_sentences.get(sentence_id)
        current_hash = sentence_hash(sentence_slice.text)
        can_reuse = (
            previous_sentence is not None
            and not context_changed
            and previous_sentence.text_hash == current_hash
            and previous_sentence.text == sentence_slice.text
        )
        if can_reuse and previous_sentence is not None:
            sentence = _clone_sentence_with_shift(previous_sentence, cursor)
            output_sentences.append(sentence)
            reused.append(sentence_id)
            cursor = sentence.end_syllable + 1
            if previous is not None:
                reused_sentence_diagnostics.extend(
                    item
                    for item in previous.diagnostics
                    if item.sentence_id == sentence_id
                )
            continue

        try:
            sentence, sentence_diagnostics = _build_sentence(
                sentence_slice=sentence_slice,
                sentence_id=sentence_id,
                tokenizer=tokenizer,
                context=context,
                start_syllable=cursor,
            )
        except Exception as exc:  # pragma: no cover - defensive isolation
            diagnostics.append(
                diagnostic(
                    ErrorCode.INTERNAL_SENTENCE_ERROR,
                    Severity.ERROR,
                    f"句子 {sentence_id} 处理失败：{exc}",
                    action="该句未写入标注，其余句子继续生成。",
                    sentence_id=sentence_id,
                )
            )
            recomputed.append(sentence_id)
            continue

        output_sentences.append(sentence)
        recomputed.append(sentence_id)
        diagnostics.extend(sentence_diagnostics)
        cursor = sentence.end_syllable + 1

    diagnostics.extend(reused_sentence_diagnostics)
    recomputed_pause_nodes, reused_pause_nodes = _refresh_pause_nodes(
        output_sentences, recomputed
    )

    mode = "full" if previous is None else "incremental"
    report: dict[str, Any] = {
        "mode": mode,
        "context_changed": context_changed,
        "recomputed_sentences": recomputed,
        "reused_sentences": reused,
        "recomputed_pause_nodes": recomputed_pause_nodes,
        "reused_pause_nodes": reused_pause_nodes,
        "full_equivalence": None,
    }
    result = DocumentPrediction(
        text=text,
        context_fingerprint=context.fingerprint(),
        sentences=output_sentences,
        diagnostics=diagnostics,
        generated_at=_now(),
        incremental_report=report,
    )

    if verify_full:
        full = predict_document(
            text,
            dictionary,
            context,
            previous=None,
            verify_full=False,
            dictionary_diagnostics=dictionary_diagnostics,
        )
        equivalent, differences = compare_predictions(result, full)
        report["full_equivalence"] = equivalent
        report["differences"] = differences
        if not equivalent:
            result.diagnostics.append(
                diagnostic(
                    ErrorCode.INCREMENTAL_FULL_MISMATCH,
                    Severity.ERROR,
                    "增量预测与关闭增量后的整稿全量预测不一致。",
                    action="请复核缓存或回退为全量预测。",
                )
            )
    return result


def _build_sentence(
    *,
    sentence_slice: SentenceSlice,
    sentence_id: str,
    tokenizer: ChineseTokenizer,
    context: ContextConfig,
    start_syllable: int,
) -> tuple[SentencePrediction, list[Diagnostic]]:
    token_result = tokenizer.tokenize_sentence(sentence_slice, sentence_id)
    diagnostics = list(token_result.diagnostics)
    syllable_index = start_syllable
    for token in token_result.tokens:
        for syllable in token.syllables:
            syllable.index = syllable_index
            syllable_index += 1

    phrase_result = build_phrases(
        sentence_id=sentence_id,
        sentence_text=sentence_slice.text,
        tokens=token_result.tokens,
    )
    diagnostics.extend(phrase_result.diagnostics)
    sentence = SentencePrediction(
        sentence_id=sentence_id,
        text=sentence_slice.text,
        start_char=sentence_slice.start_char,
        end_char=sentence_slice.end_char,
        text_hash=sentence_hash(sentence_slice.text),
        tokens=token_result.tokens,
        phrases=phrase_result.phrases,
        window=_empty_window(context, sentence_id),
        start_syllable=start_syllable,
        end_syllable=syllable_index - 1,
    )
    duration_result = predict_sentence_durations(sentence, context)
    sentence.window = duration_result.window
    diagnostics.extend(duration_result.diagnostics)
    sentence.pause_after_ms, sentence.pause_kind = _pause_for_sentence(sentence)
    return sentence, diagnostics


def _empty_window(context: ContextConfig, sentence_id: str):
    from .models import WindowResult

    low, high, scope = context.window_for(sentence_id)
    return WindowResult(
        min_ms=low,
        max_ms=high,
        scope=scope,
        before_total_ms=0,
        after_total_ms=0,
        trigger="pending",
        reachable_min_ms=0,
        reachable_max_ms=0,
    )


def _clone_sentence_with_shift(
    sentence: SentencePrediction,
    new_start: int,
) -> SentencePrediction:
    clone = SentencePrediction.from_dict(sentence.to_dict())
    delta = new_start - clone.start_syllable
    if delta:
        for token in clone.tokens:
            for syllable in token.syllables:
                syllable.index += delta
        for phrase in clone.phrases:
            phrase.start_syllable += delta
            phrase.end_syllable += delta
        clone.start_syllable += delta
        clone.end_syllable += delta
    return clone


def _pause_for_sentence(sentence: SentencePrediction) -> tuple[int, str]:
    stripped = sentence.text.rstrip()
    terminal = stripped[-1] if stripped else ""
    base = 180
    kind = "plain"
    if terminal in {"。", "."}:
        base, kind = 340, "sentence"
    elif terminal in {"！", "!"}:
        base, kind = 390, "exclamation"
    elif terminal in {"？", "?"}:
        base, kind = 360, "question"
    elif terminal in {"；", ";"}:
        base, kind = 245, "semicolon"
    elif terminal in {"，", ","}:
        base, kind = 120, "comma"
    leaves = [phrase for phrase in sentence.phrases if phrase.is_leaf]
    if leaves and leaves[-1].phrase_type == "警示":
        base += 35
        kind += "+warning"
    return base, kind


def _refresh_pause_nodes(
    sentences: list[SentencePrediction],
    recomputed_sentence_ids: list[str],
) -> tuple[list[str], list[str]]:
    changed_positions = {
        position
        for position, sentence in enumerate(sentences)
        if sentence.sentence_id in recomputed_sentence_ids
    }
    adjacent_positions: set[int] = set()
    for position in changed_positions:
        for candidate in (position - 1, position):
            if 0 <= candidate < len(sentences):
                adjacent_positions.add(candidate)
    recomputed: list[str] = []
    reused: list[str] = []
    for position, sentence in enumerate(sentences):
        pause_id = f"B{position + 1:03d}"
        if position in adjacent_positions:
            sentence.pause_after_ms, sentence.pause_kind = _pause_for_sentence(
                sentence
            )
            recomputed.append(f"{pause_id}:{sentence.sentence_id}")
        else:
            reused.append(f"{pause_id}:{sentence.sentence_id}")
    return recomputed, reused


def compare_predictions(
    left: DocumentPrediction,
    right: DocumentPrediction,
) -> tuple[bool, list[str]]:
    differences: list[str] = []
    left_sentences = {item.sentence_id: item for item in left.sentences}
    right_sentences = {item.sentence_id: item for item in right.sentences}
    if set(left_sentences) != set(right_sentences):
        differences.append(
            "句子集合不同："
            f"left={sorted(left_sentences)} right={sorted(right_sentences)}"
        )
        return False, differences
    for sentence_id in sorted(left_sentences):
        left_sentence = left_sentences[sentence_id]
        right_sentence = right_sentences[sentence_id]
        if left_sentence.text != right_sentence.text:
            differences.append(f"{sentence_id}: 文本不一致")
        if left_sentence.start_syllable != right_sentence.start_syllable:
            differences.append(f"{sentence_id}: 起始音节不一致")
        if left_sentence.end_syllable != right_sentence.end_syllable:
            differences.append(f"{sentence_id}: 结束音节不一致")
        if left_sentence.window.to_dict() != right_sentence.window.to_dict():
            differences.append(f"{sentence_id}: 窗口调整结果不一致")
        if left_sentence.pause_after_ms != right_sentence.pause_after_ms:
            differences.append(f"{sentence_id}: 停顿节点不一致")
        left_phrases = {
            item.phrase_id: item.to_dict() for item in left_sentence.phrases
        }
        right_phrases = {
            item.phrase_id: item.to_dict() for item in right_sentence.phrases
        }
        if left_phrases != right_phrases:
            differences.append(f"{sentence_id}: 韵律短语不一致")
        left_syllables = {item.index: item for item in left_sentence.syllables}
        right_syllables = {item.index: item for item in right_sentence.syllables}
        if set(left_syllables) != set(right_syllables):
            differences.append(f"{sentence_id}: 音节集合不一致")
            continue
        for syllable_index in sorted(left_syllables):
            left_syllable = left_syllables[syllable_index]
            right_syllable = right_syllables[syllable_index]
            if left_syllable.to_dict() != right_syllable.to_dict():
                differences.append(
                    f"{sentence_id}: 音节 {syllable_index} 的时长/音素不一致"
                )
    return not differences, differences


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
