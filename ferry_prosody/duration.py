from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .context import ContextConfig
from .errors import ErrorCode, Severity, diagnostic
from .models import Diagnostic, Phrase, SentencePrediction, Syllable, WindowResult
from .phrasing import (
    PHRASE_BOARDING,
    PHRASE_TIME,
    PHRASE_WARNING,
)


MIN_SYLLABLE_MS = 1
MAX_SYLLABLE_MS = 2000
CONTENT_POS = {"N", "V", "A", "CD", "TIME", "FLIGHT", "NT"}
STRESSED_POS = {"N", "V", "A", "CD", "TIME", "FLIGHT", "NT"}


@dataclass(slots=True)
class DurationResult:
    window: WindowResult
    diagnostics: list[Diagnostic] = field(default_factory=list)


def predict_sentence_durations(
    sentence: SentencePrediction,
    context: ContextConfig,
) -> DurationResult:
    diagnostics: list[Diagnostic] = []
    syllables = sentence.syllables
    leaves = [phrase for phrase in sentence.phrases if phrase.is_leaf]
    if not syllables:
        window = WindowResult(
            min_ms=context.window_min_ms,
            max_ms=context.window_max_ms,
            scope=context.window_scope,
            before_total_ms=0,
            after_total_ms=0,
            trigger="empty",
            reachable_min_ms=0,
            reachable_max_ms=0,
            clipped=False,
        )
        return DurationResult(window=window, diagnostics=diagnostics)

    _attach_leaf_phrases(syllables, leaves)
    _assign_stress(syllables, leaves)
    _predict_baseline_durations(syllables, context)

    for phrase in leaves:
        phrase_syllables = _phrase_syllables(syllables, phrase)
        if not phrase_syllables:
            continue
        target = sum(
            _baseline_float(syllable, phrase, context)
            for syllable in phrase_syllables
        )
        target = max(len(phrase_syllables), int(round(target)))
        weights = np.asarray(
            [
                _stress_weight(syllable, phrase)
                for syllable in phrase_syllables
            ],
            dtype=np.float64,
        )
        durations = _allocate_integer(
            weights,
            target,
            [MIN_SYLLABLE_MS] * len(phrase_syllables),
        )
        for syllable, duration in zip(phrase_syllables, durations):
            syllable.duration_before_ms = duration
            syllable.duration_ms = duration
        phrase.target_before_ms = sum(durations)

    for phrase in sentence.phrases:
        if phrase.is_leaf:
            continue
        children = [
            child
            for child in sentence.phrases
            if child.parent_id == phrase.phrase_id
        ]
        phrase.target_before_ms = sum(
            child.target_before_ms for child in children
        )

    before_total = sum(syllable.duration_ms for syllable in syllables)
    low, high, scope = _window_parameters(sentence, context)
    desired_total, trigger, clipped = _desired_total(
        before_total,
        low,
        high,
        len(syllables),
        sentence.sentence_id,
        diagnostics,
    )

    if trigger == "none":
        for phrase in leaves:
            phrase.target_after_ms = phrase.target_before_ms
    else:
        phrase_targets = _allocate_phrase_targets(
            leaves,
            syllables,
            desired_total,
            trigger,
        )
        for phrase, phrase_target in zip(leaves, phrase_targets):
            phrase.target_after_ms = phrase_target
            phrase_syllables = _phrase_syllables(syllables, phrase)
            if trigger == "compressed":
                weights = np.asarray(
                    [
                        max(syllable.duration_before_ms, 1)
                        * _elasticity(syllable, phrase)
                        for syllable in phrase_syllables
                    ],
                    dtype=np.float64,
                )
            else:
                weights = np.asarray(
                    [
                        max(syllable.duration_before_ms, 1)
                        * _stretch_weight(syllable, phrase)
                        for syllable in phrase_syllables
                    ],
                    dtype=np.float64,
                )
            durations = _allocate_integer(
                weights,
                phrase_target,
                [MIN_SYLLABLE_MS] * len(phrase_syllables),
            )
            for syllable, duration in zip(phrase_syllables, durations):
                syllable.duration_ms = duration

    for phrase in sentence.phrases:
        if phrase.is_leaf:
            continue
        children = [
            child
            for child in sentence.phrases
            if child.parent_id == phrase.phrase_id
        ]
        phrase.target_after_ms = sum(
            child.target_after_ms for child in children
        )

    after_total = sum(syllable.duration_ms for syllable in syllables)
    closure_diagnostics = _check_phrase_closure(
        sentence, syllables, leaves, context.closure_tolerance_ms
    )
    diagnostics.extend(closure_diagnostics)

    for syllable in syllables:
        _set_confidence_interval(syllable)

    window = WindowResult(
        min_ms=low,
        max_ms=high,
        scope=scope,
        before_total_ms=before_total,
        after_total_ms=after_total,
        trigger=trigger,
        reachable_min_ms=len(syllables) * MIN_SYLLABLE_MS,
        reachable_max_ms=len(syllables) * MAX_SYLLABLE_MS,
        clipped=clipped,
    )
    return DurationResult(window=window, diagnostics=diagnostics)


def _attach_leaf_phrases(syllables: list[Syllable], leaves: list[Phrase]) -> None:
    for phrase in leaves:
        for syllable in syllables:
            if phrase.start_syllable <= syllable.index <= phrase.end_syllable:
                syllable.phrase_id = phrase.phrase_id
                syllable.phrase_type = phrase.phrase_type


def _assign_stress(syllables: list[Syllable], leaves: list[Phrase]) -> None:
    for phrase in leaves:
        phrase_syllables = _phrase_syllables(syllables, phrase)
        for syllable in phrase_syllables:
            if phrase.phrase_type == PHRASE_WARNING:
                syllable.stress = syllable.pos in STRESSED_POS
            elif phrase.phrase_type == PHRASE_TIME:
                syllable.stress = syllable.pos in {"CD", "TIME", "FLIGHT", "NT"}
            elif phrase.phrase_type == PHRASE_BOARDING:
                syllable.stress = syllable.pos in {"N", "V", "CD", "TIME"}
            else:
                syllable.stress = syllable.pos in STRESSED_POS
        if phrase_syllables and not any(item.stress for item in phrase_syllables):
            content = [
                item for item in phrase_syllables if item.pos in CONTENT_POS
            ]
            target = content[-1] if content else phrase_syllables[-1]
            target.stress = True


def _predict_baseline_durations(
    syllables: list[Syllable],
    context: ContextConfig,
) -> None:
    coefficients = context.coefficients
    for syllable in syllables:
        tone = syllable.phonemes[-1] if syllable.phonemes else "5"
        features = context.feature_vector(
            pos=syllable.pos,
            phrase_type=syllable.phrase_type,
            tone=tone,
            stress=syllable.stress,
        )
        value = float(np.dot(features, coefficients))
        if syllable.low_confidence:
            value *= 0.96
        syllable.baseline_ms = max(35.0, min(420.0, value))


def _baseline_float(
    syllable: Syllable,
    phrase: Phrase,
    context: ContextConfig,
) -> float:
    value = syllable.baseline_ms or 120.0
    if phrase.phrase_type in {PHRASE_WARNING, PHRASE_TIME}:
        value += _phrase_context_boost(phrase, context)
    return value


def _phrase_context_boost(phrase: Phrase, context: ContextConfig) -> float:
    tide = abs(context.tide_change)
    if context.tide_baseline:
        tide /= max(abs(context.tide_baseline), 0.1)
    tide = min(tide, 3.0)
    delay = 1.0 if context.delayed else 0.0
    berth = 1.0 if context.berth_changed else 0.0
    if phrase.phrase_type == PHRASE_WARNING:
        return 5.0 + 10.0 * tide + 12.0 * delay + 4.0 * berth
    if phrase.phrase_type == PHRASE_TIME:
        return 2.0 + 2.0 * tide + 9.0 * delay + 8.0 * berth
    return 0.0


def _stress_weight(syllable: Syllable, phrase: Phrase) -> float:
    if phrase.phrase_type == PHRASE_WARNING:
        return 1.28 if syllable.stress else 0.86
    if phrase.phrase_type == PHRASE_TIME:
        return 1.24 if syllable.stress else 0.90
    return 1.22 if syllable.stress else 0.91


def _elasticity(syllable: Syllable, phrase: Phrase) -> float:
    value = 1.0
    if not syllable.stress:
        value += 0.35
    if phrase.phrase_type == PHRASE_WARNING:
        value -= 0.18
    elif phrase.phrase_type == PHRASE_TIME:
        value -= 0.10
    elif phrase.phrase_type == "陈述":
        value += 0.12
    if syllable.low_confidence:
        value += 0.05
    return max(0.55, value)


def _stretch_weight(syllable: Syllable, phrase: Phrase) -> float:
    if phrase.phrase_type == PHRASE_WARNING:
        value = 3.2
    elif phrase.phrase_type == PHRASE_TIME:
        value = 2.4
    elif phrase.phrase_type == PHRASE_BOARDING:
        value = 1.2
    else:
        value = 0.55
    if syllable.stress:
        value *= 1.15
    return value


def _phrase_priority(phrase: Phrase) -> float:
    if phrase.phrase_type == PHRASE_WARNING:
        return 4.0
    if phrase.phrase_type == PHRASE_TIME:
        return 3.0
    if phrase.phrase_type == PHRASE_BOARDING:
        return 1.2
    return 0.55


def _window_parameters(
    sentence: SentencePrediction,
    context: ContextConfig,
) -> tuple[int, int, str]:
    low, high, scope = context.window_for(sentence.sentence_id)
    return max(1, int(low)), max(1, int(high)), scope


def _desired_total(
    before_total: int,
    low: int,
    high: int,
    syllable_count: int,
    sentence_id: str,
    diagnostics: list[Diagnostic],
) -> tuple[int, str, bool]:
    reachable_min = max(1, syllable_count * MIN_SYLLABLE_MS)
    reachable_max = max(reachable_min, syllable_count * MAX_SYLLABLE_MS)
    clipped = False
    effective_low = low
    effective_high = high
    if low > high:
        diagnostics.append(
            diagnostic(
                ErrorCode.INVALID_WINDOW,
                Severity.ERROR,
                f"播报窗口下界 {low}ms 大于上界 {high}ms。",
                action="已交换上下界继续生成，请调度员复核窗口配置。",
                sentence_id=sentence_id,
            )
        )
        effective_low, effective_high = high, low
        clipped = True

    if effective_high < reachable_min or effective_low > reachable_max:
        diagnostics.append(
            diagnostic(
                ErrorCode.WINDOW_UNREACHABLE,
                Severity.ERROR,
                (
                    f"窗口 [{effective_low}, {effective_high}]ms 与可达范围 "
                    f"[{reachable_min}, {reachable_max}]ms 无交集。"
                ),
                action="已将整句时长贴靠最近可达边界，请调整窗口或文本长度。",
                sentence_id=sentence_id,
            )
        )
        desired = min(max(before_total, reachable_min), reachable_max)
        if effective_high < reachable_min:
            desired = reachable_min
        elif effective_low > reachable_max:
            desired = reachable_max
        return max(1, desired), "clipped", True

    desired_low = max(effective_low, reachable_min)
    desired_high = min(effective_high, reachable_max)
    if before_total > desired_high:
        return desired_high, "compressed", clipped
    if before_total < desired_low:
        return desired_low, "stretched", clipped
    return before_total, "none", clipped


def _allocate_phrase_targets(
    leaves: list[Phrase],
    syllables: list[Syllable],
    desired_total: int,
    trigger: str,
) -> list[int]:
    minima = [len(_phrase_syllables(syllables, phrase)) for phrase in leaves]
    minimum_total = sum(max(1, item) for item in minima)
    total = max(desired_total, minimum_total)
    if not leaves:
        return []
    before_total = sum(max(phrase.target_before_ms, 1) for phrase in leaves)
    if trigger == "compressed":
        ratio = total / max(before_total, 1)
        weights = np.asarray(
            [max(phrase.target_before_ms, 1) * ratio for phrase in leaves],
            dtype=np.float64,
        )
    elif trigger == "stretched":
        extra = max(0, total - before_total)
        priorities = np.asarray(
            [
                max(phrase.target_before_ms, 1) * _phrase_priority(phrase)
                for phrase in leaves
            ],
            dtype=np.float64,
        )
        if priorities.sum() <= 0:
            priorities = np.ones(len(leaves), dtype=np.float64)
        increments = extra * priorities / priorities.sum()
        weights = np.asarray(
            [
                max(phrase.target_before_ms, 1) + increment
                for phrase, increment in zip(leaves, increments)
            ],
            dtype=np.float64,
        )
    else:
        weights = np.asarray(
            [max(phrase.target_before_ms, 1) for phrase in leaves],
            dtype=np.float64,
        )
    return _allocate_integer(weights, total, [max(1, item) for item in minima])


def _allocate_integer(
    weights: np.ndarray,
    total: int,
    minima: list[int],
) -> list[int]:
    count = len(minima)
    if count == 0:
        return []
    clean = np.where(np.isfinite(weights) & (weights > 0), weights, 1.0)
    minimum_total = sum(max(1, int(item)) for item in minima)
    target = max(int(total), minimum_total)
    raw = clean / clean.sum() * target
    floors = [
        max(int(minimum), int(math.floor(float(value))))
        for value, minimum in zip(raw, minima)
    ]
    current = sum(floors)
    if current > target:
        excess = current - target
        reducible = [
            index
            for index, value in enumerate(floors)
            if value > max(1, minima[index])
        ]
        while excess > 0 and reducible:
            share = max(1, math.ceil(excess / len(reducible)))
            for index in list(reducible):
                reduction = min(
                    share,
                    floors[index] - max(1, minima[index]),
                )
                floors[index] -= reduction
                excess -= reduction
                if excess <= 0:
                    break
                if floors[index] <= max(1, minima[index]):
                    reducible.remove(index)
    elif current < target:
        fractions = [
            (float(raw[index] - math.floor(raw[index])), index)
            for index in range(count)
        ]
        fractions.sort(reverse=True)
        remainder = target - current
        cursor = 0
        while remainder > 0:
            floors[fractions[cursor % count][1]] += 1
            remainder -= 1
            cursor += 1
    return floors


def _check_phrase_closure(
    sentence: SentencePrediction,
    syllables: list[Syllable],
    leaves: list[Phrase],
    tolerance_ms: float,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for phrase in leaves:
        phrase_syllables = _phrase_syllables(syllables, phrase)
        actual = sum(max(0, item.duration_ms) for item in phrase_syllables)
        target = phrase.target_after_ms or phrase.target_before_ms
        residual = actual - target
        if abs(residual) > tolerance_ms + 1e-9:
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    (
                        f"短语 {phrase.phrase_id} 闭合残差 {residual:+.2f}ms "
                        f"超过容差 {tolerance_ms:.2f}ms。"
                    ),
                    action="已保留当前标注并输出诊断，请检查时长分配器。",
                    sentence_id=sentence.sentence_id,
                )
            )
        if any(item.duration_ms < 0 for item in phrase_syllables):
            diagnostics.append(
                diagnostic(
                    ErrorCode.DURATION_CLOSURE_EXCEEDED,
                    Severity.ERROR,
                    f"短语 {phrase.phrase_id} 出现负时长。",
                    recoverable=False,
                    action="修正时长回归与量化逻辑。",
                    sentence_id=sentence.sentence_id,
                )
            )
    return diagnostics


def _set_confidence_interval(syllable: Syllable) -> None:
    ratio = 0.18 if syllable.low_confidence else 0.09
    margin = max(3, int(round(syllable.duration_ms * ratio)))
    if syllable.stress:
        margin = max(2, int(round(margin * 0.88)))
    syllable.ci_low_ms = max(1, syllable.duration_ms - margin)
    syllable.ci_high_ms = syllable.duration_ms + margin


def _phrase_syllables(
    syllables: list[Syllable], phrase: Phrase
) -> list[Syllable]:
    return [
        syllable
        for syllable in syllables
        if phrase.start_syllable <= syllable.index <= phrase.end_syllable
    ]
