"""切句、分词、法律术语归一与引用缩写锚点抽取。"""

from __future__ import annotations

import re

from .config import (
    CONNECTIVE_FORMS,
    FUNCTION_WORDS,
    REFERENCE_PATTERNS,
    REVISION_MARKS,
    SENTENCE_DELIMITERS,
)
from .errors import TermNotFoundError
from .io_utils import validate_anchor_range
from .models import Anchor, Sentence, Token

ITEM_IN_SENT_ID = re.compile(r"(?:item|t|条)(\d+)|(\d+)")
WORD_RUN = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+")


def cn_to_int(text: str) -> int | None:
    """把阿拉伯或中文小写数字转为整数（支持到百位）。"""

    if text.isdigit():
        return int(text)
    total = 0
    if "百" in text:
        head, _, rest = text.partition("百")
        from .config import CN_DIGITS

        total += (CN_DIGITS.get(head, 1) if head else 1) * 100
        text = rest
    if "十" in text:
        head, _, rest = text.partition("十")
        from .config import CN_DIGITS

        total += (CN_DIGITS.get(head, 1) if head else 1) * 10
        text = rest
        if text:
            total += CN_DIGITS.get(text, 0)
        return total
    from .config import CN_DIGITS

    value = 0
    for char in text:
        if char not in CN_DIGITS:
            return None
        value = value * 10 + CN_DIGITS[char]
    return value


def strip_revision_mark(text: str) -> tuple[str, str | None]:
    for mark in REVISION_MARKS:
        if mark in text:
            return text.replace(mark, "").strip(), mark
    return text.strip(), None


def split_sentences(text: str) -> list[str]:
    """按句末/分号标点切句，保留有实际内容的片段。"""

    chunks: list[str] = []
    buffer = ""
    for char in text:
        buffer += char
        if char in SENTENCE_DELIMITERS:
            cleaned = buffer.strip()
            if cleaned:
                chunks.append(cleaned)
            buffer = ""
    tail = buffer.strip()
    if tail:
        chunks.append(tail)
    return chunks


def parse_item_no(fragment: dict) -> tuple[int | None, bool]:
    raw = fragment.get("item_no")
    if raw is not None:
        return int(raw), False
    match = ITEM_IN_SENT_ID.search(str(fragment.get("sent_id", "")))
    if match:
        number = match.group(1) or match.group(2)
        return int(number), False
    return None, True


def find_reference_spans(text: str) -> list[tuple[int, int, str, str, int | None]]:
    """返回 (起点, 终点, 类型, 表面形式, 项次提示)。"""

    spans: list[tuple[int, int, str, str, int | None]] = []
    for kind, pattern in REFERENCE_PATTERNS:
        for match in re.finditer(pattern, text):
            hint = None
            if kind == "self_item" and match.groups():
                hint = cn_to_int(match.group(1))
            spans.append((match.start(), match.end(), kind, match.group(0), hint))
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    deduped: list[tuple[int, int, str, str, int | None]] = []
    occupied: list[tuple[int, int]] = []
    for span in spans:
        start, end = span[0], span[1]
        if any(start < prev_end and end > prev_start for prev_start, prev_end in occupied):
            continue
        occupied.append((start, end))
        deduped.append(span)
    return deduped


def tokenize(
    text: str,
    surface_index: dict[str, str],
    ref_spans: list[tuple[int, int, str, str, int | None]],
) -> tuple[list[Token], list[str]]:
    """最长匹配分词；返回词形序列与未登录词列表。"""

    tokens: list[Token] = []
    oov: list[str] = []
    ref_positions = {(start, end) for start, end, *_ in ref_spans}
    position = 0
    length = len(text)
    all_surfaces = sorted(surface_index, key=len, reverse=True)
    connective_surfaces = sorted(CONNECTIVE_FORMS, key=len, reverse=True)
    function_surfaces = sorted(FUNCTION_WORDS, key=len, reverse=True)
    while position < length:
        if text[position].isspace() or not WORD_RUN.match(text[position]):
            position += 1
            continue
        if any(start == position for start, end in ref_positions):
            end = next(end for start, end in ref_positions if start == position)
            tokens.append(Token(surface=text[position:end], term=None, is_oov=False))
            position = end
            continue
        matched = False
        for surface in all_surfaces:
            if text.startswith(surface, position):
                tokens.append(
                    Token(surface=surface, term=surface_index[surface], is_oov=False)
                )
                position += len(surface)
                matched = True
                break
        if matched:
            continue
        for surface in connective_surfaces:
            if text.startswith(surface, position):
                tokens.append(Token(surface=surface, term=None, is_oov=False))
                position += len(surface)
                matched = True
                break
        if matched:
            continue
        for surface in function_surfaces:
            if text.startswith(surface, position):
                tokens.append(Token(surface=surface, term=None, is_oov=False))
                position += len(surface)
                matched = True
                break
        if matched:
            continue
        run_match = WORD_RUN.match(text, position)
        run = run_match.group(0) if run_match else text[position]
        is_cjk = bool(re.fullmatch(r"[\u4e00-\u9fff]+", run))
        if is_cjk:
            position = _emit_cjk_run(run, position, surface_index, tokens, oov)
        else:
            tokens.append(Token(surface=run, term=None, is_oov=False))
            position += len(run)
    return tokens, oov


def _emit_cjk_run(
    run: str,
    base: int,
    surface_index: dict[str, str],
    tokens: list[Token],
    oov: list[str],
) -> int:
    """对 CJK 词串做内部术语扫描，未登录的子串打 OOV 标记。"""

    all_surfaces = sorted(surface_index, key=len, reverse=True)
    connective_surfaces = sorted(CONNECTIVE_FORMS, key=len, reverse=True)
    function_surfaces = sorted(FUNCTION_WORDS, key=len, reverse=True)
    cursor = 0
    length = len(run)
    while cursor < length:
        matched = False
        for table, is_term in (
            (all_surfaces, True),
            (connective_surfaces, False),
            (function_surfaces, False),
        ):
            for surface in table:
                if run.startswith(surface, cursor):
                    tokens.append(
                        Token(
                            surface=surface,
                            term=surface_index.get(surface) if is_term else None,
                            is_oov=False,
                        )
                    )
                    cursor += len(surface)
                    matched = True
                    break
            if matched:
                break
        if matched:
            continue
        next_cursor = cursor + 1
        for surface in all_surfaces + connective_surfaces + function_surfaces:
            found = run.find(surface, cursor + 1)
            if found != -1:
                next_cursor = min(next_cursor, found)
        unknown = run[cursor:next_cursor]
        if len(unknown) >= 2:
            tokens.append(Token(surface=unknown, term=None, is_oov=True))
            oov.append(unknown)
        else:
            tokens.append(Token(surface=unknown, term=None, is_oov=False))
        cursor = next_cursor
    return base + length


def build_sentences(
    fragment_data: dict,
    surface_index: dict[str, str],
    *,
    strict_terms: bool = False,
) -> list[Sentence]:
    """片段文件 -> 归一化句子表示列表。"""

    fragments = fragment_data["fragments"]
    parsed = [parse_item_no(fragment) for fragment in fragments]
    present_items = {item for item, _ in parsed if item is not None}
    sentences: list[Sentence] = []
    global_oov: set[str] = set()
    for original_index, (fragment, (item_no, missing_item)) in enumerate(
        zip(fragments, parsed)
    ):
        raw_text = fragment["text"]
        clean_text, revision_mark = strip_revision_mark(raw_text)
        pieces = split_sentences(clean_text)
        for piece_index, piece in enumerate(pieces):
            sent_id = str(fragment["sent_id"])
            if len(pieces) > 1:
                sent_id = f"{sent_id}-{piece_index + 1}"
            ref_spans = find_reference_spans(piece)
            tokens, oov = tokenize(piece, surface_index, ref_spans)
            global_oov.update(oov)
            anchors: list[Anchor] = []
            for idx, (_, _, kind, surface, hint) in enumerate(ref_spans, start=1):
                target_item = _initial_target_item(kind, hint, item_no)
                validate_anchor_range(target_item, present_items, surface)
                anchors.append(
                    Anchor(
                        anchor_id=f"{sent_id}#A{idx}",
                        surface=surface,
                        kind=kind,
                        item_hint=hint,
                        target_item=target_item,
                        resolved_sentence=None,
                        reliable=False,
                    )
                )
            terms = list(
                dict.fromkeys(token.term for token in tokens if token.term)
            )
            sentences.append(
                Sentence(
                    sent_id=sent_id,
                    item_no=item_no,
                    text=piece,
                    raw_text=raw_text,
                    tokens=tokens,
                    anchors=anchors,
                    terms=terms,
                    missing_item=missing_item,
                    oov_terms=oov,
                    revision_mark=revision_mark,
                    original_index=original_index,
                )
            )
    matched_terms = {
        term
        for sentence in sentences
        for term in sentence.terms
    }
    if strict_terms and (global_oov or not surface_index or not matched_terms):
        raise TermNotFoundError(
            "严格术语校验发现未登录词或术语表未命中："
            + "、".join(sorted(global_oov))
            + ("（术语表为空或无任何命中）" if not matched_terms else ""),
            hint="补全术语表后重试，或去掉 --strict-terms 以按句标注方式保留",
        )
    return sentences


def _initial_target_item(
    kind: str, hint: int | None, item_no: int | None
) -> int | None:
    if kind == "prev_item":
        return item_no - 1 if item_no is not None else None
    if kind == "self_item":
        return item_no
    if kind == "self_item_general":
        return item_no
    if kind in ("demonstrative_item", "demonstrative_para"):
        # 指示回指（该款/前述条款）不携带显式条项号，
        # 目标条项留空，由窗口内最近同条项先行语解析
        return None
    return None
