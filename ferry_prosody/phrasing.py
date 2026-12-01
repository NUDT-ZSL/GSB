from __future__ import annotations

from dataclasses import dataclass, field

from .errors import ErrorCode, Severity, diagnostic
from .models import Diagnostic, Phrase, Token


PHRASE_STATEMENT = "陈述"
PHRASE_WARNING = "警示"
PHRASE_TIME = "时间列举"
PHRASE_BOARDING = "登船指示"

PRIMARY_BREAK_PUNCTUATION = set("，,、；;：:")
PRIMARY_CUES = {
    "请",
    "同时",
    "另外",
    "但是",
    "但",
    "预计",
    "原定",
    "改由",
    "改为",
    "因",
    "由于",
    "受",
    "注意",
    "并",
    "且",
    "以及",
    "或",
}
WARNING_CUES = {
    "因",
    "由于",
    "受",
    "影响",
    "延误",
    "暂停",
    "停止",
    "禁止",
    "取消",
    "关闭",
    "上涨",
    "下降",
    "警戒",
    "注意",
    "请勿",
    "留意",
    "变更",
    "调整",
    "潮位",
}
SECONDARY_WARNING_CUES = {
    "暂停",
    "停止",
    "禁止",
    "取消",
    "关闭",
    "注意",
    "请勿",
    "留意",
}
BOARDING_CUES = {
    "登船",
    "泊位",
    "登船口",
    "前往",
    "改由",
    "改为",
    "由",
    "号",
}
TIME_CUES = {
    "预计",
    "原定",
    "目前",
    "现在",
    "当前",
    "今天",
    "明天",
    "上午",
    "下午",
    "晚上",
    "点",
    "分",
    "时",
    "分钟",
}
OPEN_PARENTHESES = set("（(【[")
CLOSE_PARENTHESES = set("）)】]")


@dataclass(slots=True)
class PhraseResult:
    phrases: list[Phrase]
    diagnostics: list[Diagnostic] = field(default_factory=list)


def build_phrases(
    *,
    sentence_id: str,
    sentence_text: str,
    tokens: list[Token],
) -> PhraseResult:
    diagnostics: list[Diagnostic] = []
    primary_spans = _primary_token_spans(tokens)
    if not primary_spans:
        diagnostics.append(
            diagnostic(
                ErrorCode.EMPTY_TEXT,
                Severity.WARNING,
                "句子中没有可形成韵律短语的音节。",
                action="检查输入文本或词典。",
                sentence_id=sentence_id,
            )
        )
        return PhraseResult(phrases=[], diagnostics=diagnostics)

    phrases: list[Phrase] = []
    for span_index, (start_token, end_token) in enumerate(primary_spans, start=1):
        start_syllable = _first_syllable(tokens, start_token, end_token)
        end_syllable = _last_syllable(tokens, start_token, end_token)
        if start_syllable is None or end_syllable is None:
            continue
        phrase_type = _infer_type(tokens, start_token, end_token)
        phrase_id = f"{sentence_id}-P{span_index:02d}"
        parent = Phrase(
            phrase_id=phrase_id,
            sentence_id=sentence_id,
            parent_id=None,
            level=0,
            phrase_type=phrase_type,
            is_leaf=True,
            start_syllable=start_syllable,
            end_syllable=end_syllable,
            start_token=start_token,
            end_token=end_token,
            text=_token_text(sentence_text, tokens, start_token, end_token),
        )
        children = _secondary_phrases(parent, tokens, sentence_text)
        if children:
            parent.is_leaf = False
            phrases.append(parent)
            phrases.extend(children)
        else:
            phrases.append(parent)

    ambiguity_diagnostics = _validate_leaf_partition(sentence_id, phrases)
    diagnostics.extend(ambiguity_diagnostics)
    return PhraseResult(phrases=phrases, diagnostics=diagnostics)


def _primary_token_spans(tokens: list[Token]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    current_start: int | None = None
    current_end: int | None = None
    parenthesis_depth = 0

    def close_current() -> None:
        nonlocal current_start, current_end
        if current_start is not None and current_end is not None:
            if _span_has_syllables(tokens, current_start, current_end):
                spans.append((current_start, current_end))
        current_start = None
        current_end = None

    for index, token in enumerate(tokens):
        if token.text in OPEN_PARENTHESES:
            parenthesis_depth += 1
            continue
        if token.text in CLOSE_PARENTHESES:
            parenthesis_depth = max(0, parenthesis_depth - 1)
            continue
        if (
            token.is_punctuation
            and token.text in PRIMARY_BREAK_PUNCTUATION
            and parenthesis_depth == 0
        ):
            close_current()
            continue
        if not token.syllables:
            continue
        if current_start is None:
            current_start = index
            current_end = index
            continue
        if parenthesis_depth == 0 and _should_cut_before(
            tokens, current_start, index
        ):
            previous_end = _previous_syllable_token(tokens, index - 1)
            if previous_end is not None and previous_end >= current_start:
                spans.append((current_start, previous_end))
            current_start = index
        current_end = index
    close_current()
    return spans


def _should_cut_before(tokens: list[Token], start_token: int, index: int) -> bool:
    token = tokens[index]
    if index <= start_token:
        return False
    if token.text in PRIMARY_CUES:
        return True
    if token.text == "由":
        return any(
            prior.kind == "time"
            for prior in tokens[start_token:index]
        )
    if token.kind == "time":
        return False
    if token.text in {"暂停", "停止", "禁止", "取消", "关闭"}:
        return False
    return False


def _infer_type(tokens: list[Token], start_token: int, end_token: int) -> str:
    span = tokens[start_token : end_token + 1]
    texts = {token.text for token in span}
    kinds = {token.kind for token in span}
    if texts.intersection(WARNING_CUES):
        return PHRASE_WARNING
    if texts.intersection(BOARDING_CUES):
        return PHRASE_BOARDING
    if "time" in kinds or texts.intersection(TIME_CUES):
        return PHRASE_TIME
    if any(token.kind == "number" for token in span):
        return PHRASE_TIME
    return PHRASE_STATEMENT


def _secondary_phrases(
    parent: Phrase,
    tokens: list[Token],
    sentence_text: str,
) -> list[Phrase]:
    boundaries: set[int] = set()
    warning_cue_count = sum(
        1
        for token in tokens[parent.start_token : parent.end_token + 1]
        if token.text in WARNING_CUES
    )
    parenthetical_ranges = _parenthetical_token_ranges(tokens, parent)

    if parent.phrase_type == PHRASE_WARNING and warning_cue_count >= 2:
        for token in tokens[parent.start_token : parent.end_token + 1]:
            if (
                token.text in SECONDARY_WARNING_CUES
                and token.syllables
                and token.syllable_start is not None
                and token.syllable_start > parent.start_syllable
                and not any(
                    open_index < token.index < close_index
                    for open_index, close_index in parenthetical_ranges
                )
            ):
                boundaries.add(token.syllable_start)

    boundaries.update(
        _parenthesis_boundaries(parent, tokens)
    )
    boundaries = {
        value
        for value in boundaries
        if parent.start_syllable < value <= parent.end_syllable
    }
    if not boundaries:
        return []

    starts = sorted(boundaries)
    child_ranges: list[tuple[int, int]] = []
    current_start = parent.start_syllable
    for boundary in starts:
        if boundary > current_start:
            child_ranges.append((current_start, boundary - 1))
        current_start = boundary
    if current_start <= parent.end_syllable:
        child_ranges.append((current_start, parent.end_syllable))
    if len(child_ranges) <= 1:
        return []

    children: list[Phrase] = []
    for index, (start_syllable, end_syllable) in enumerate(child_ranges, start=1):
        start_token = _token_for_syllable(tokens, start_syllable)
        end_token = _token_for_syllable(tokens, end_syllable)
        if start_token is None or end_token is None:
            continue
        child_type = _infer_type(tokens, start_token, end_token)
        if parent.phrase_type == PHRASE_WARNING and child_type == PHRASE_STATEMENT:
            child_type = PHRASE_WARNING
        children.append(
            Phrase(
                phrase_id=f"{parent.phrase_id}-C{index:02d}",
                sentence_id=parent.sentence_id,
                parent_id=parent.phrase_id,
                level=parent.level + 1,
                phrase_type=child_type,
                is_leaf=True,
                start_syllable=start_syllable,
                end_syllable=end_syllable,
                start_token=start_token,
                end_token=end_token,
                text=_token_text(
                    sentence_text, tokens, start_token, end_token
                ),
            )
        )
    return children


def _parenthesis_boundaries(parent: Phrase, tokens: list[Token]) -> set[int]:
    boundaries: set[int] = set()
    stack: list[int] = []
    for token_index in range(parent.start_token, parent.end_token + 1):
        token = tokens[token_index]
        if token.text in OPEN_PARENTHESES:
            stack.append(token_index)
        elif token.text in CLOSE_PARENTHESES and stack:
            open_index = stack.pop()
            after_open = _next_syllable_token(tokens, open_index + 1)
            after_close = _next_syllable_token(tokens, token_index + 1)
            if after_open is not None:
                syllable = tokens[after_open].syllable_start
                if syllable is not None:
                    boundaries.add(syllable)
            if after_close is not None:
                syllable = tokens[after_close].syllable_start
                if syllable is not None:
                    boundaries.add(syllable)
    return boundaries


def _parenthetical_token_ranges(
    tokens: list[Token], parent: Phrase
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    stack: list[int] = []
    for token_index in range(parent.start_token, parent.end_token + 1):
        token = tokens[token_index]
        if token.text in OPEN_PARENTHESES:
            stack.append(token_index)
        elif token.text in CLOSE_PARENTHESES and stack:
            ranges.append((stack.pop(), token_index))
    return ranges


def _validate_leaf_partition(
    sentence_id: str, phrases: list[Phrase]
) -> list[Diagnostic]:
    leaves = sorted(
        (phrase for phrase in phrases if phrase.is_leaf),
        key=lambda item: item.start_syllable,
    )
    diagnostics: list[Diagnostic] = []
    previous_end: int | None = None
    for leaf in leaves:
        if previous_end is not None and leaf.start_syllable <= previous_end:
            diagnostics.append(
                diagnostic(
                    ErrorCode.PHRASE_BOUNDARY_AMBIGUITY,
                    Severity.ERROR,
                    f"短语 {leaf.phrase_id} 与前一个叶短语重叠。",
                    recoverable=False,
                    action="调整短语切分规则。",
                    sentence_id=sentence_id,
                )
            )
        if previous_end is not None and leaf.start_syllable > previous_end + 1:
            diagnostics.append(
                diagnostic(
                    ErrorCode.PHRASE_BOUNDARY_AMBIGUITY,
                    Severity.ERROR,
                    f"音节 {previous_end + 1} 到 {leaf.start_syllable - 1} 未归入叶短语。",
                    recoverable=False,
                    action="补齐短语边界。",
                    sentence_id=sentence_id,
                )
            )
        previous_end = leaf.end_syllable
    return diagnostics


def _span_has_syllables(tokens: list[Token], start: int, end: int) -> bool:
    return any(token.syllables for token in tokens[start : end + 1])


def _first_syllable(
    tokens: list[Token], start: int, end: int
) -> int | None:
    for token in tokens[start : end + 1]:
        if token.syllables:
            return token.syllables[0].index
    return None


def _last_syllable(
    tokens: list[Token], start: int, end: int
) -> int | None:
    for token in reversed(tokens[start : end + 1]):
        if token.syllables:
            return token.syllables[-1].index
    return None


def _previous_syllable_token(tokens: list[Token], index: int) -> int | None:
    while index >= 0:
        if tokens[index].syllables:
            return index
        index -= 1
    return None


def _next_syllable_token(tokens: list[Token], index: int) -> int | None:
    while index < len(tokens):
        if tokens[index].syllables:
            return index
        index += 1
    return None


def _token_for_syllable(tokens: list[Token], syllable_index: int) -> int | None:
    for token in tokens:
        if (
            token.syllable_start is not None
            and token.syllable_end is not None
            and token.syllable_start <= syllable_index <= token.syllable_end
        ):
            return token.index
    return None


def _token_text(
    sentence_text: str,
    tokens: list[Token],
    start_token: int,
    end_token: int,
) -> str:
    if not tokens:
        return ""
    start_char = tokens[start_token].start_char
    end_char = tokens[end_token].end_char
    sentence_start = tokens[0].start_char
    local_start = max(0, start_char - sentence_start)
    local_end = max(local_start, end_char - sentence_start)
    return sentence_text[local_start:local_end].strip()
