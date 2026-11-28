from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from .bidi import BidiResult, resolve_bidi
from .font import Face, FontBook
from .model import Style


_FORM_PATTERN = re.compile(
    r"^ARABIC LETTER (.+) (ISOLATED|FINAL|INITIAL|MEDIAL) FORM$"
)


@lru_cache(maxsize=1)
def _arabic_form_table() -> dict[str, dict[str, str]]:
    """Build contextual-form tables from the Unicode presentation blocks."""

    forms: dict[str, dict[str, str]] = {}
    for start, end in ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF)):
        for codepoint in range(start, end + 1):
            character = chr(codepoint)
            name = unicodedata.name(character, "")
            match = _FORM_PATTERN.match(name)
            if not match:
                continue
            base_name, form_name = match.groups()
            base = "ARABIC LETTER " + base_name
            forms.setdefault(base, {})[form_name.lower()] = character
    return forms


@lru_cache(maxsize=1)
def _base_name_to_character() -> dict[str, str]:
    result: dict[str, str] = {}
    ranges = (
        (0x0600, 0x06FF),
        (0x0750, 0x077F),
        (0x0870, 0x08FF),
        (0xFB50, 0xFDFF),
        (0xFE70, 0xFEFF),
    )
    for start, end in ranges:
        for codepoint in range(start, end + 1):
            character = chr(codepoint)
            name = unicodedata.name(character, "")
            if name.startswith("ARABIC LETTER "):
                result[name] = character
    return result


@lru_cache(maxsize=1)
def _base_to_forms() -> dict[str, dict[str, str]]:
    by_name = _arabic_form_table()
    result: dict[str, dict[str, str]] = {}
    for base_name, character in _base_name_to_character().items():
        if base_name in by_name:
            result[character] = by_name[base_name]
    return result


_RIGHT_JOINING = {
    0x0622,
    0x0623,
    0x0624,
    0x0625,
    0x0627,
    0x0629,
    0x062F,
    0x0630,
    0x0631,
    0x0632,
    0x0648,
    0x0671,
    0x0672,
    0x0673,
    0x0675,
    0x0676,
    0x0677,
    0x0688,
    0x0689,
    0x068A,
    0x068B,
    0x068C,
    0x068D,
    0x068E,
    0x068F,
    0x0690,
    0x0691,
    0x0692,
    0x0693,
    0x0694,
    0x0695,
    0x0696,
    0x0697,
    0x0698,
    0x0699,
    0x06C0,
    0x06C3,
    0x06C4,
    0x06C5,
    0x06C6,
    0x06C7,
    0x06C8,
    0x06C9,
    0x06CA,
    0x06CB,
    0x06CD,
    0x06CF,
    0x06D2,
    0x06D3,
    0x06D5,
    0x06EE,
    0x06EF,
    0x0710,
    0x0712,
    0x0713,
    0x0714,
    0x0715,
    0x0716,
    0x0717,
    0x0718,
    0x0719,
    0x071A,
    0x071B,
    0x071C,
    0x071D,
    0x071E,
    0x071F,
    0x0720,
    0x0721,
    0x0722,
    0x0723,
    0x0724,
    0x0725,
    0x0726,
    0x0727,
    0x0728,
    0x0729,
    0x072A,
    0x072B,
    0x072C,
    0x072D,
    0x072E,
    0x072F,
    0x074D,
    0x074E,
    0x074F,
}


def _is_arabic_letter(character: str) -> bool:
    name = unicodedata.name(character, "")
    return name.startswith("ARABIC LETTER ") or name.startswith("ARABIC LIGATURE ")


def joining_type(character: str) -> str:
    """Return the Arabic joining type: D, R, L, C, U or T."""

    codepoint = ord(character)
    category = unicodedata.category(character)
    if character in {"\u200d"}:
        return "C"
    if character in {"\u200c"}:
        return "U"
    if character == "\u0640":
        return "C"
    if category in {"Mn", "Me"}:
        return "T"
    if not _is_arabic_letter(character):
        return "U"
    if codepoint in {0x0621, 0x0674}:
        return "U"
    if codepoint in _RIGHT_JOINING:
        return "R"
    return "D"


def _joins_previous(form_type: str) -> bool:
    return form_type in {"D", "R", "C"}


def _joins_next(form_type: str) -> bool:
    return form_type in {"D", "L", "C"}


def break_inside_joining(first: str, second: str) -> bool:
    """Whether a line break between two characters cuts a joining context."""

    first_type = joining_type(first)
    second_type = joining_type(second)
    if first_type == "T" or second_type == "T":
        return False
    return _joins_next(first_type) and _joins_previous(second_type)


@dataclass
class ShapedGlyph:
    logical_index: int
    char: str
    shaped_char: str
    render_char: str
    form: str
    joining_type: str
    cluster: int
    advance: float
    level: int
    resolved_type: str
    missing: bool = False
    fallback: bool = False
    mirrored: bool = False

    def signature(self) -> tuple[Any, ...]:
        return (
            self.logical_index,
            self.char,
            self.shaped_char,
            self.render_char,
            self.form,
            round(self.advance, 4),
            self.level,
            self.missing,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_index": self.logical_index,
            "char": self.char,
            "codepoint": f"U+{ord(self.char):04X}",
            "shaped_char": self.shaped_char,
            "render_char": self.render_char,
            "form": self.form,
            "joining_type": self.joining_type,
            "cluster": self.cluster,
            "advance": round(self.advance, 4),
            "level": self.level,
            "resolved_type": self.resolved_type,
            "missing": self.missing,
            "fallback": self.fallback,
            "mirrored": self.mirrored,
        }


@dataclass
class ShapeResult:
    text: str
    glyphs: list[ShapedGlyph]
    bidi: BidiResult
    missing_count: int = 0
    form_counts: dict[str, int] = field(default_factory=dict)

    def glyph_sequence(self) -> list[tuple[Any, ...]]:
        return [glyph.signature() for glyph in self.glyphs]

    def to_dict(self, include_bidi_chars: bool = False) -> dict[str, Any]:
        return {
            "text": self.text,
            "paragraph_level": self.bidi.paragraph_level,
            "paragraph_direction": self.bidi.paragraph_direction,
            "visual_text": self.bidi.visual_text,
            "glyph_count": len(self.glyphs),
            "missing_count": self.missing_count,
            "form_counts": dict(sorted(self.form_counts.items())),
            "glyphs": [glyph.to_dict() for glyph in self.glyphs],
            "bidi": self.bidi.to_dict(include_chars=include_bidi_chars),
        }


def _select_form(
    character: str,
    form_type: str,
    previous_type: str | None,
    next_type: str | None,
) -> tuple[str, str]:
    if form_type not in {"D", "R", "L", "C"}:
        return character, "isolated"

    previous_connected = bool(
        previous_type
        and _joins_next(previous_type)
        and _joins_previous(form_type)
    )
    next_connected = bool(
        next_type
        and _joins_previous(next_type)
        and _joins_next(form_type)
    )
    if previous_connected and next_connected:
        if form_type in {"D", "C"}:
            name = "medial"
        elif form_type == "R":
            name = "final"
        else:
            name = "initial"
    elif previous_connected:
        name = "final"
    elif next_connected:
        name = "initial"
    else:
        name = "isolated"

    forms = _base_to_forms().get(character, {})
    if name in forms:
        return forms[name], name
    if "isolated" in forms:
        return forms["isolated"], "isolated"
    return character, "isolated"


def _default_font_book() -> FontBook:
    global _FONT_BOOK
    try:
        return _FONT_BOOK
    except NameError:
        _FONT_BOOK = FontBook()
        return _FONT_BOOK


def shape_text(
    text: str,
    style: Style,
    font_book: FontBook | None = None,
    paragraph_direction: str | None = None,
    bidi_result: BidiResult | None = None,
) -> ShapeResult:
    """Shape Arabic and preserve other scripts for deterministic layout."""

    book = font_book or _default_font_book()
    face: Face = book.face(style)
    direction = paragraph_direction or style.direction
    resolved = bidi_result or resolve_bidi(text, direction)

    visible = [character for character in resolved.chars if not character.removed]
    join_types = {
        index: joining_type(character) for index, character in enumerate(text)
    }
    ordered_indices = [character.index for character in visible]
    previous_nontransparent: dict[int, int | None] = {}
    next_nontransparent: dict[int, int | None] = {}
    previous: int | None = None
    for index in range(len(text)):
        previous_nontransparent[index] = previous
        if join_types[index] != "T":
            previous = index
    following: int | None = None
    for index in range(len(text) - 1, -1, -1):
        next_nontransparent[index] = following
        if join_types[index] != "T":
            following = index

    glyphs: list[ShapedGlyph] = []
    missing_count = 0
    form_counts: dict[str, int] = {}
    current_cluster = ordered_indices[0] if ordered_indices else 0
    for index in ordered_indices:
        bidi_char = resolved.chars[index]
        character = bidi_char.char
        form_type = join_types[index]
        if character in {"\u200c", "\u200d"}:
            current_cluster = index
            shaped_char = character
            form = "format"
            advance = 0.0
            glyph = ShapedGlyph(
                logical_index=index,
                char=character,
                shaped_char=shaped_char,
                render_char=character,
                form=form,
                joining_type=form_type,
                cluster=current_cluster,
                advance=advance,
                level=bidi_char.level,
                resolved_type=bidi_char.resolved_type,
                missing=False,
                fallback=False,
                mirrored=False,
            )
            glyphs.append(glyph)
            form_counts[form] = form_counts.get(form, 0) + 1
            continue
        if form_type in {"D", "R", "L", "C"}:
            current_cluster = index
            previous_index = previous_nontransparent[index]
            next_index = next_nontransparent[index]
            previous_type = join_types.get(previous_index) if previous_index is not None else None
            next_type = join_types.get(next_index) if next_index is not None else None
            shaped_char, form = _select_form(
                character, form_type, previous_type, next_type
            )
            if ord(shaped_char) != ord(character) and not face.has_glyph(shaped_char):
                shaped_char = character
                form = "isolated"
        else:
            if form_type != "T":
                current_cluster = index
            shaped_char = character
            form = "transparent" if form_type == "T" else "isolated"

        fallback = False
        missing = not face.has_glyph(shaped_char)
        if missing and not face.has_glyph(character):
            render_char = "\u25a1"
            missing = True
            missing_count += 1
        else:
            render_char = shaped_char
            missing = False
        if bidi_char.mirrored and not missing:
            mirrored = bidi_char.display
            if face.has_glyph(mirrored):
                render_char = mirrored
                fallback = mirrored != shaped_char

        advance = face.advance(render_char)
        if form_type == "T":
            advance = 0.0
        glyph = ShapedGlyph(
            logical_index=index,
            char=character,
            shaped_char=shaped_char,
            render_char=render_char,
            form=form,
            joining_type=form_type,
            cluster=current_cluster,
            advance=advance,
            level=bidi_char.level,
            resolved_type=bidi_char.resolved_type,
            missing=missing,
            fallback=fallback,
            mirrored=bidi_char.mirrored,
        )
        glyphs.append(glyph)
        form_counts[form] = form_counts.get(form, 0) + 1

    return ShapeResult(
        text=text,
        glyphs=glyphs,
        bidi=resolved,
        missing_count=missing_count,
        form_counts=form_counts,
    )
