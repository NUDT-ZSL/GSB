"""Extraction of channel, direction, polarity and modifier scope claims."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .lexicon import (
    CHANNEL_ALIASES,
    CHANNEL_RE,
    DOWN_PATTERN,
    HISTORY_RE,
    MILD_MODIFIER_RE,
    NEGATION_RE,
    PREDICATE_RE,
    SEGMENT_RE,
    SPECULATIVE_RE,
    STEADY_PATTERN,
    STRONG_MODIFIER_RE,
    SUSTAINED_MODIFIER_RE,
    UP_PATTERN,
)
from .models import BusinessError, Statement


@dataclass(frozen=True)
class _Segment:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class _Predicate:
    start: int
    end: int
    text: str
    direction: str


def _segments(text: str) -> list[_Segment]:
    """Split clauses while retaining absolute character offsets."""
    result: list[_Segment] = []
    cursor = 0
    for match in SEGMENT_RE.finditer(text):
        if match.start() > cursor:
            raw = text[cursor : match.start()]
            left_pad = len(raw) - len(raw.lstrip())
            right_pad = len(raw) - len(raw.rstrip())
            if raw.strip():
                result.append(
                    _Segment(
                        cursor + left_pad,
                        match.start() - right_pad,
                        raw.strip(),
                    )
                )
        cursor = match.end()
    if cursor < len(text):
        raw = text[cursor:]
        left_pad = len(raw) - len(raw.lstrip())
        right_pad = len(raw) - len(raw.rstrip())
        if raw.strip():
            result.append(
                _Segment(cursor + left_pad, len(text) - right_pad, raw.strip())
            )
    return result


def _direction(term: str) -> str:
    if STEADY_PATTERN.fullmatch(term):
        return "steady"
    if UP_PATTERN.fullmatch(term):
        return "up"
    if DOWN_PATTERN.fullmatch(term):
        return "down"
    return "unknown"


def _predicates(segment: _Segment) -> list[_Predicate]:
    found: list[_Predicate] = []
    for match in PREDICATE_RE.finditer(segment.text):
        found.append(
            _Predicate(
                segment.start + match.start(),
                segment.start + match.end(),
                match.group(0),
                _direction(match.group(0)),
            )
        )
    return found


def _channel_mentions(
    segment: _Segment,
) -> list[tuple[int, int, str, tuple[str, ...]]]:
    found: list[tuple[int, int, str, tuple[str, ...]]] = []
    for match in CHANNEL_RE.finditer(segment.text):
        aliases = CHANNEL_ALIASES[match.group(0)]
        found.append(
            (
                segment.start + match.start(),
                segment.start + match.end(),
                match.group(0),
                aliases,
            )
        )
    return found


def _distance(mention: tuple[int, int, str, tuple[str, ...]], pred: _Predicate) -> int:
    start, end = mention[0], mention[1]
    if pred.start >= end:
        return pred.start - end
    if start >= pred.end:
        return start - pred.end
    return 0


def _nearest_predicate(
    mention: tuple[int, int, str, tuple[str, ...]],
    predicates: Iterable[_Predicate],
) -> _Predicate | None:
    choices = list(predicates)
    if not choices:
        return None
    return min(choices, key=lambda pred: (_distance(mention, pred), pred.start))


def _find_modifiers(
    text: str, segment_start: int, pred: _Predicate
) -> tuple[list[str], str, str, bool]:
    window_start = max(segment_start, pred.start - 9)
    window = text[window_start : pred.end]
    mild: tuple[int, int, str] | None = None
    strong: tuple[int, int, str] | None = None
    sustained_matches: list[tuple[int, int, str]] = []

    for match in MILD_MODIFIER_RE.finditer(window):
        candidate = (match.start(), match.end(), match.group(0))
        if mild is None or candidate[0] >= mild[0]:
            mild = candidate
    for match in STRONG_MODIFIER_RE.finditer(window):
        candidate = (match.start(), match.end(), match.group(0))
        if strong is None or candidate[0] >= strong[0]:
            strong = candidate
    for match in SUSTAINED_MODIFIER_RE.finditer(window):
        sustained_matches.append((match.start(), match.end(), match.group(0)))

    # A strength modifier embedded at the beginning of a predicate still counts.
    if strong is not None:
        magnitude = "strong"
    elif mild is not None:
        magnitude = "mild"
    else:
        magnitude = "none"

    anchors = [
        item
        for item in (mild, strong, *sustained_matches)
        if item is not None
    ]
    anchors.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    modifiers: list[str] = []
    for _start, _end, modifier in anchors:
        if modifier not in modifiers:
            modifiers.append(modifier)
    modifier_scope = None
    if anchors:
        scope_start = window_start + min(item[0] for item in anchors)
        modifier_scope = text[scope_start : pred.end]
    return modifiers, magnitude, modifier_scope or "", bool(sustained_matches)


def _negation(
    text: str, segment_start: int, pred: _Predicate
) -> tuple[bool, str | None]:
    if pred.text in {"不稳定", "不正常", "不平稳", "失稳"}:
        return False, None
    prefix_start = max(segment_start, pred.start - 8)
    prefix = text[prefix_start : pred.start]
    matches = list(NEGATION_RE.finditer(prefix))
    if not matches:
        return False, None
    last = matches[-1]
    return True, text[prefix_start + last.start() : pred.end]


def extract_statements(text: str) -> list[Statement]:
    """Extract all channel claims from a sentence."""
    if not text or not text.strip():
        raise BusinessError("E_EMPTY_SENTENCE", "句子为空，无法抽取测值陈述")

    statements: list[Statement] = []
    for segment in _segments(text):
        mentions = _channel_mentions(segment)
        predicates = _predicates(segment)
        if not mentions or not predicates:
            continue

        seen_channels: set[str] = set()
        for mention in mentions:
            pred = _nearest_predicate(mention, predicates)
            if pred is None:
                continue
            channel_aliases = mention[3]
            for channel in channel_aliases:
                if channel in seen_channels:
                    continue
                seen_channels.add(channel)
                modifiers, magnitude, modifier_scope, sustained = _find_modifiers(
                    text, segment.start, pred
                )
                negated, negation_scope = _negation(text, segment.start, pred)
                speculative = bool(SPECULATIVE_RE.search(segment.text))
                needs_history = bool(HISTORY_RE.search(segment.text))

                span_start = min(mention[0], pred.start)
                if modifier_scope:
                    modifier_start = text.find(modifier_scope, max(0, pred.start - 9))
                    if modifier_start >= 0:
                        span_start = min(span_start, modifier_start)
                if negation_scope:
                    negation_start = text.find(
                        negation_scope, max(0, pred.start - 9)
                    )
                    if negation_start >= 0:
                        span_start = min(span_start, negation_start)
                span_end = max(mention[1], pred.end)
                snippet = text[span_start:span_end]

                statements.append(
                    Statement(
                        channel=channel,
                        direction=pred.direction,
                        magnitude=magnitude,
                        negated=negated,
                        sustained=sustained,
                        speculative=speculative,
                        needs_history=needs_history,
                        has_magnitude_modifier=(
                            magnitude != "none" or sustained
                        ),
                        span_start=span_start,
                        span_end=span_end,
                        snippet=snippet,
                        channel_mention=mention[2],
                        trigger=pred.text,
                        modifiers=modifiers,
                        modifier_scope=modifier_scope or None,
                        negation_scope=negation_scope,
                        polarity="negative" if negated else "positive",
                    )
                )
    return statements
