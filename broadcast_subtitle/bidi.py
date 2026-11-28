from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable


_ISOLATE_INITIATORS = {"LRI", "RLI", "FSI"}
_EXPLICIT_FORMATTING = {"LRE", "RLE", "LRO", "RLO", "PDF"}
_STRONG = {"L", "R", "AL"}
_WEAK = {"EN", "ES", "ET", "AN", "CS", "NSM"}
_NEUTRAL = {"B", "S", "WS", "ON"}
_MAX_LEVEL = 125

_MIRROR = {
    "(": ")",
    ")": "(",
    "[": "]",
    "]": "[",
    "{": "}",
    "}": "{",
    "⟨": "⟩",
    "⟩": "⟨",
    "«": "»",
    "»": "«",
    "‹": "›",
    "›": "‹",
    "<": ">",
    ">": "<",
    "≤": "≥",
    "≥": "≤",
}

_OPEN_TO_CLOSE = {
    "(": ")",
    "[": "]",
    "{": "}",
    "⟨": "⟩",
    "«": "»",
    "‹": "›",
    "<": ">",
}
_CLOSE_TO_OPEN = {close: opening for opening, close in _OPEN_TO_CLOSE.items()}


def _bidi_class(character: str) -> str:
    value = unicodedata.bidirectional(character)
    if value:
        return value
    # Unassigned code points in the Arabic/Hebrew presentation blocks still
    # need a deterministic class for diagnostics and missing-glyph handling.
    codepoint = ord(character)
    if 0x0590 <= codepoint <= 0x05FF:
        return "R"
    if 0x0600 <= codepoint <= 0x08FF or 0xFB50 <= codepoint <= 0xFEFF:
        return "AL"
    return "L"


def _category(bidi_type: str) -> str:
    if bidi_type in _STRONG:
        return "strong"
    if bidi_type in _WEAK:
        return "weak"
    if bidi_type in _NEUTRAL:
        return "neutral"
    if bidi_type in _ISOLATE_INITIATORS or bidi_type in _EXPLICIT_FORMATTING:
        return "format"
    return "neutral"


def _least_greater_odd(level: int) -> int:
    return (level + 1) | 1


def _least_greater_even(level: int) -> int:
    return (level + 2) & ~1


def _strong_direction(bidi_type: str) -> str | None:
    if bidi_type == "L":
        return "L"
    if bidi_type in {"R", "AL"}:
        return "R"
    return None


@dataclass
class BidiChar:
    index: int
    char: str
    codepoint: int
    original_type: str
    resolved_type: str
    level: int
    removed: bool = False
    visual_index: int | None = None
    display_char: str | None = None
    mirrored: bool = False

    @property
    def category(self) -> str:
        return _category(self.original_type)

    @property
    def display(self) -> str:
        return self.display_char if self.display_char is not None else self.char

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "char": self.char,
            "codepoint": f"U+{self.codepoint:04X}",
            "original_type": self.original_type,
            "resolved_type": self.resolved_type,
            "category": self.category,
            "level": self.level,
            "removed": self.removed,
            "visual_index": self.visual_index,
            "display_char": self.display,
            "mirrored": self.mirrored,
        }


@dataclass
class BracketPair:
    opening_index: int
    closing_index: int
    opening: str
    closing: str
    level: int
    direction: str
    consistent: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "opening_index": self.opening_index,
            "closing_index": self.closing_index,
            "opening": self.opening,
            "closing": self.closing,
            "level": self.level,
            "direction": self.direction,
            "consistent": self.consistent,
        }


@dataclass
class BidiAnomaly:
    category: str
    char_index: int
    message: str
    related_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "category": self.category,
            "char_index": self.char_index,
            "message": self.message,
        }
        if self.related_index is not None:
            result["related_index"] = self.related_index
        return result


@dataclass
class BidiResult:
    text: str
    paragraph_level: int
    paragraph_direction: str
    chars: list[BidiChar]
    logical_to_visual: list[int | None]
    visual_to_logical: list[int]
    visual_text: str
    bracket_pairs: list[BracketPair] = field(default_factory=list)
    anomalies: list[BidiAnomaly] = field(default_factory=list)

    @property
    def levels(self) -> list[int]:
        return [character.level for character in self.chars if not character.removed]

    @property
    def max_level(self) -> int:
        return max(self.levels, default=self.paragraph_level)

    @property
    def visual_order(self) -> list[int]:
        return list(self.visual_to_logical)

    def char_at(self, logical_index: int) -> BidiChar:
        return self.chars[logical_index]

    def to_dict(self, include_chars: bool = True) -> dict[str, Any]:
        result: dict[str, Any] = {
            "paragraph_level": self.paragraph_level,
            "paragraph_direction": self.paragraph_direction,
            "logical_to_visual": self.logical_to_visual,
            "visual_order": self.visual_to_logical,
            "visual_to_logical": self.visual_to_logical,
            "visual_text": self.visual_text,
            "max_level": self.max_level,
            "bracket_pairs": [pair.to_dict() for pair in self.bracket_pairs],
            "anomalies": [anomaly.to_dict() for anomaly in self.anomalies],
        }
        if include_chars:
            result["chars"] = [character.to_dict() for character in self.chars]
        return result


def _matching_pdi(types: list[str], start: int) -> int | None:
    depth = 0
    for index in range(start + 1, len(types)):
        current = types[index]
        if current in _ISOLATE_INITIATORS:
            depth += 1
        elif current == "PDI":
            if depth == 0:
                return index
            depth -= 1
    return None


def _first_strong_in_isolate(types: list[str], start: int) -> str | None:
    depth = 0
    for index in range(start + 1, len(types)):
        current = types[index]
        if current in _ISOLATE_INITIATORS:
            depth += 1
            continue
        if current == "PDI":
            if depth == 0:
                return None
            depth -= 1
            continue
        if depth == 0:
            direction = _strong_direction(current)
            if direction is not None:
                return direction
    return None


def _paragraph_level(types: list[str], direction: str) -> int:
    if direction == "ltr":
        return 0
    if direction == "rtl":
        return 1
    depth = 0
    for bidi_type in types:
        if bidi_type in _ISOLATE_INITIATORS:
            depth += 1
            continue
        if bidi_type == "PDI":
            if depth:
                depth -= 1
            continue
        if depth:
            continue
        if bidi_type in {"L", "R", "AL"}:
            return 0 if bidi_type == "L" else 1
    return 0


def _resolve_explicit(text: str, types: list[str], base_level: int) -> list[BidiChar]:
    fsi_directions: dict[int, str] = {}
    for index, bidi_type in enumerate(types):
        if bidi_type == "FSI":
            inspected = _first_strong_in_isolate(types, index)
            fsi_directions[index] = inspected or ("R" if base_level % 2 else "L")

    chars: list[BidiChar] = []
    stack: list[dict[str, Any]] = [
        {"level": base_level, "override": None, "isolate": False, "index": -1}
    ]
    for index, character in enumerate(text):
        bidi_type = types[index]
        entry = stack[-1]
        current_level = int(entry["level"])
        override = entry["override"]

        if bidi_type == "B":
            chars.append(
                BidiChar(index, character, ord(character), bidi_type, "B", base_level)
            )
            stack = [{"level": base_level, "override": None, "isolate": False, "index": -1}]
            continue

        if bidi_type in _EXPLICIT_FORMATTING:
            chars.append(
                BidiChar(
                    index,
                    character,
                    ord(character),
                    bidi_type,
                    bidi_type,
                    current_level,
                    removed=True,
                )
            )
            if bidi_type == "PDF":
                if len(stack) > 1 and not stack[-1]["isolate"]:
                    stack.pop()
                continue
            if bidi_type == "RLE":
                new_level = _least_greater_odd(current_level)
            elif bidi_type == "LRE":
                new_level = _least_greater_even(current_level)
            elif bidi_type == "RLO":
                new_level = _least_greater_odd(current_level)
            else:
                new_level = _least_greater_even(current_level)
            if new_level <= _MAX_LEVEL:
                stack.append(
                    {
                        "level": new_level,
                        "override": (
                            "R" if bidi_type == "RLO" else "L" if bidi_type == "LRO" else None
                        ),
                        "isolate": False,
                        "index": index,
                    }
                )
            continue

        if bidi_type in _ISOLATE_INITIATORS:
            chars.append(
                BidiChar(
                    index,
                    character,
                    ord(character),
                    bidi_type,
                    "ON",
                    current_level,
                )
            )
            if bidi_type == "RLI":
                new_level = _least_greater_odd(current_level)
            elif bidi_type == "LRI":
                new_level = _least_greater_even(current_level)
            else:
                fsi_direction = fsi_directions.get(index, "L")
                new_level = (
                    _least_greater_odd(current_level)
                    if fsi_direction == "R"
                    else _least_greater_even(current_level)
                )
            if new_level <= _MAX_LEVEL:
                stack.append(
                    {
                        "level": new_level,
                        "override": None,
                        "isolate": True,
                        "index": index,
                    }
                )
            continue

        if bidi_type == "PDI":
            if len(stack) > 1 and stack[-1]["isolate"]:
                stack.pop()
            current_level = int(stack[-1]["level"])
            chars.append(
                BidiChar(
                    index, character, ord(character), bidi_type, "ON", current_level
                )
            )
            continue

        if bidi_type == "BN":
            chars.append(
                BidiChar(
                    index,
                    character,
                    ord(character),
                    bidi_type,
                    "BN",
                    current_level,
                    removed=True,
                )
            )
            continue

        resolved = override if override is not None else bidi_type
        chars.append(
            BidiChar(
                index,
                character,
                ord(character),
                bidi_type,
                resolved,
                current_level,
            )
        )
    return chars


def _level_runs(chars: list[BidiChar]) -> list[list[int]]:
    visible = [character.index for character in chars if not character.removed]
    if not visible:
        return []
    runs: list[list[int]] = [[visible[0]]]
    for index in visible[1:]:
        if chars[index].level == chars[runs[-1][-1]].level:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


def _isolating_run_sequences(chars: list[BidiChar]) -> list[list[int]]:
    runs = _level_runs(chars)
    if not runs:
        return []
    run_start = {run[0]: number for number, run in enumerate(runs)}
    matching: dict[int, int] = {}
    for index, character in enumerate(chars):
        if character.original_type in _ISOLATE_INITIATORS:
            pdi = _matching_pdi([item.original_type for item in chars], index)
            if pdi is not None:
                matching[index] = pdi

    linked: set[int] = set()
    sequences: list[list[int]] = []
    for number, run in enumerate(runs):
        if number in linked:
            continue
        sequence = list(run)
        linked.add(number)
        while True:
            last = sequence[-1]
            if chars[last].original_type not in _ISOLATE_INITIATORS:
                break
            pdi = matching.get(last)
            if pdi is None or pdi not in run_start:
                break
            next_run_number = run_start[pdi]
            if next_run_number in linked:
                break
            next_run = runs[next_run_number]
            if not next_run or next_run[0] != pdi:
                break
            sequence.extend(next_run)
            linked.add(next_run_number)
        sequences.append(sequence)
    return sequences


def _boundary_type(level_a: int, level_b: int) -> str:
    return "R" if max(level_a, level_b) % 2 else "L"


def _sequence_boundaries(
    chars: list[BidiChar], sequence: list[int], base_level: int
) -> tuple[str, str]:
    first_level = chars[sequence[0]].level
    last_level = chars[sequence[-1]].level
    first_position = sequence[0]
    last_position = sequence[-1]
    previous_level = base_level
    for index in range(first_position - 1, -1, -1):
        if not chars[index].removed:
            previous_level = chars[index].level
            break
    next_level = base_level
    for index in range(last_position + 1, len(chars)):
        if not chars[index].removed:
            next_level = chars[index].level
            break
    return _boundary_type(first_level, previous_level), _boundary_type(last_level, next_level)


def _resolve_weak(
    chars: list[BidiChar],
    sequence: list[int],
    sos: str,
    eos: str,
) -> None:
    types = {
        index: (
            "ON"
            if chars[index].original_type in _ISOLATE_INITIATORS
            or chars[index].original_type == "PDI"
            else chars[index].resolved_type
        )
        for index in sequence
    }
    order = list(sequence)

    previous = sos
    for index in order:
        if types[index] == "NSM":
            types[index] = previous
        previous = types[index]

    previous_strong = sos
    for index in order:
        current = types[index]
        if current == "EN" and previous_strong == "AL":
            types[index] = "AN"
        if current in {"R", "L", "AL"}:
            previous_strong = current
    for index in order:
        if types[index] == "AL":
            types[index] = "R"

    for position in range(1, len(order) - 1):
        previous_index, index, next_index = (
            order[position - 1],
            order[position],
            order[position + 1],
        )
        current = types[index]
        if current == "ES" and types[previous_index] == types[next_index] == "EN":
            types[index] = "EN"
        elif current == "CS" and types[previous_index] == types[next_index]:
            if types[previous_index] in {"EN", "AN"}:
                types[index] = types[previous_index]

    position = 0
    while position < len(order):
        if types[order[position]] != "ET":
            position += 1
            continue
        end = position
        while end + 1 < len(order) and types[order[end + 1]] == "ET":
            end += 1
        before = types[order[position - 1]] if position > 0 else sos
        after = types[order[end + 1]] if end + 1 < len(order) else eos
        if before == "EN" or after == "EN":
            for offset in range(position, end + 1):
                types[order[offset]] = "EN"
        position = end + 1

    for index in order:
        if types[index] in {"ES", "ET", "CS"}:
            types[index] = "ON"

    previous_strong = sos
    for index in order:
        current = types[index]
        if current == "EN" and previous_strong == "L":
            types[index] = "L"
        if current in {"L", "R"}:
            previous_strong = current

    for index in order:
        chars[index].resolved_type = types[index]


def _resolve_brackets(
    chars: list[BidiChar],
    sequence: list[int],
    sos: str,
) -> tuple[list[BracketPair], list[BidiAnomaly]]:
    pairs: list[BracketPair] = []
    anomalies: list[BidiAnomaly] = []
    types = {index: chars[index].resolved_type for index in sequence}
    stack: list[int] = []
    matched_closers: set[int] = set()

    for index in sequence:
        character = chars[index].char
        if character in _OPEN_TO_CLOSE:
            if len(stack) < 63:
                stack.append(index)
            else:
                anomalies.append(
                    BidiAnomaly(
                        "bidi_bracket_depth",
                        index,
                        "bracket nesting exceeds the UBA limit of 63",
                    )
                )
            continue
        if character not in _CLOSE_TO_OPEN:
            continue

        expected_open = _CLOSE_TO_OPEN[character]
        found_at = None
        for offset in range(len(stack) - 1, -1, -1):
            candidate = stack[offset]
            if (
                chars[candidate].char == expected_open
                and chars[candidate].level == chars[index].level
            ):
                found_at = offset
                break
        if found_at is None:
            different_level = None
            for offset in range(len(stack) - 1, -1, -1):
                candidate = stack[offset]
                if chars[candidate].char == expected_open:
                    different_level = candidate
                    break
            if different_level is not None:
                anomalies.append(
                    BidiAnomaly(
                        "bidi_bracket_level_mismatch",
                        index,
                        f"closing bracket {character!r} matches an opening bracket at "
                        f"level {chars[different_level].level}, not its current level "
                        f"{chars[index].level}",
                        different_level,
                    )
                )
                del stack[list(stack).index(different_level) :]
                continue
            anomalies.append(
                BidiAnomaly(
                    "bidi_bracket_unmatched",
                    index,
                    f"closing bracket {character!r} has no matching opening bracket at "
                    f"embedding level {chars[index].level}",
                )
            )
            continue
        if found_at < len(stack) - 1:
            for inner in stack[found_at + 1 :]:
                anomalies.append(
                    BidiAnomaly(
                        "bidi_bracket_crossing",
                        inner,
                        "opening bracket is crossed by a closer at the same level",
                        index,
                    )
                )
        opening_index = stack[found_at]
        del stack[found_at:]
        matched_closers.add(index)
        level = chars[opening_index].level
        embedding = "R" if level % 2 else "L"
        enclosed: set[str] = set()
        for inner in sequence:
            if opening_index < inner < index:
                inner_type = types[inner]
                if inner_type == "L":
                    enclosed.add("L")
                elif inner_type in {"R", "AL", "EN", "AN"}:
                    enclosed.add("R")
        if embedding in enclosed:
            direction = embedding
        elif enclosed:
            direction = next(iter(enclosed))
        else:
            direction = "ON"
        if direction != "ON":
            types[opening_index] = direction
            types[index] = direction
        consistent = chars[opening_index].level == chars[index].level
        pair = BracketPair(
            opening_index=opening_index,
            closing_index=index,
            opening=chars[opening_index].char,
            closing=chars[index].char,
            level=level,
            direction=direction,
            consistent=consistent,
        )
        pairs.append(pair)
        if not consistent:
            anomalies.append(
                BidiAnomaly(
                    "bidi_bracket_level_mismatch",
                    index,
                    "paired brackets resolve at different embedding levels",
                    opening_index,
                )
            )

    for index in stack:
        anomalies.append(
            BidiAnomaly(
                "bidi_bracket_unmatched",
                index,
                f"opening bracket {chars[index].char!r} has no matching closing bracket",
            )
        )
    for index in sequence:
        chars[index].resolved_type = types[index]
    pairs.sort(key=lambda pair: (pair.opening_index, pair.closing_index))
    return pairs, anomalies


def _resolve_neutrals(
    chars: list[BidiChar],
    sequence: list[int],
    sos: str,
    eos: str,
) -> None:
    neutral_types = {"B", "S", "WS", "ON"}
    position = 0
    while position < len(sequence):
        index = sequence[position]
        if chars[index].resolved_type not in neutral_types:
            position += 1
            continue
        end = position
        while (
            end + 1 < len(sequence)
            and chars[sequence[end + 1]].resolved_type in neutral_types
        ):
            end += 1
        before = chars[sequence[position - 1]].resolved_type if position > 0 else sos
        after = chars[sequence[end + 1]].resolved_type if end + 1 < len(sequence) else eos
        if before in {"R", "AL", "EN", "AN"}:
            before_dir = "R"
        elif before == "L":
            before_dir = "L"
        else:
            before_dir = sos
        if after in {"R", "AL", "EN", "AN"}:
            after_dir = "R"
        elif after == "L":
            after_dir = "L"
        else:
            after_dir = eos
        resolved = before_dir if before_dir == after_dir else (
            "R" if chars[index].level % 2 else "L"
        )
        for offset in range(position, end + 1):
            chars[sequence[offset]].resolved_type = resolved
        position = end + 1


def _resolve_implicit(chars: list[BidiChar], sequence: Iterable[int]) -> None:
    for index in sequence:
        character = chars[index]
        if character.level % 2 == 0:
            if character.resolved_type == "R":
                character.level += 1
            elif character.resolved_type in {"EN", "AN"}:
                character.level += 2
        else:
            if character.resolved_type == "L":
                character.level += 1
            elif character.resolved_type in {"EN", "AN"}:
                character.level += 1


def _apply_l1(chars: list[BidiChar], base_level: int) -> None:
    for index, character in enumerate(chars):
        if character.original_type in {"B", "S"}:
            character.level = base_level
            previous = index - 1
            while previous >= 0 and chars[previous].original_type == "WS":
                chars[previous].level = base_level
                previous -= 1
    for character in reversed(chars):
        if character.original_type in {"WS", *sorted(_ISOLATE_INITIATORS)}:
            character.level = base_level
        else:
            break


def _diagnose_cross_level_brackets(chars: list[BidiChar]) -> list[BidiAnomaly]:
    anomalies: list[BidiAnomaly] = []
    stack: list[int] = []
    for index, character in enumerate(chars):
        if character.removed:
            continue
        if character.char in _OPEN_TO_CLOSE:
            stack.append(index)
            continue
        if character.char not in _CLOSE_TO_OPEN:
            continue
        expected = _CLOSE_TO_OPEN[character.char]
        found = None
        for offset in range(len(stack) - 1, -1, -1):
            candidate = stack[offset]
            if chars[candidate].char == expected:
                found = offset
                break
        if found is None:
            continue
        opening = stack[found]
        del stack[found:]
        if chars[opening].level != chars[index].level:
            anomalies.append(
                BidiAnomaly(
                    "bidi_bracket_level_mismatch",
                    index,
                    f"bracket pair resolves at levels {chars[opening].level} and "
                    f"{chars[index].level}; pairing direction is ambiguous",
                    opening,
                )
            )
    return anomalies


def _reorder(chars: list[BidiChar]) -> list[int]:
    visible = [character.index for character in chars if not character.removed]
    if not visible:
        return []
    order = list(range(len(visible)))
    levels = [chars[index].level for index in visible]
    maximum = max(levels, default=0)
    minimum_odd = min((level for level in levels if level % 2), default=maximum + 1)
    for level in range(maximum, minimum_odd - 1, -1):
        start = 0
        while start < len(order):
            if levels[order[start]] < level:
                start += 1
                continue
            end = start
            while end + 1 < len(order) and levels[order[end + 1]] >= level:
                end += 1
            order[start : end + 1] = reversed(order[start : end + 1])
            start = end + 1
    return [visible[position] for position in order]


def resolve_bidi(text: str, paragraph_direction: str = "auto") -> BidiResult:
    """Resolve a single paragraph with the Unicode Bidirectional Algorithm.

    The implementation covers P2/P3, X1-X10, W1-W7, N0-N2, I1-I2, L1 and L2.
    Directional formatting characters are retained in ``chars`` but removed from
    the visual order, matching X9.  ``display_char`` applies Bidi_Mirroring for
    rendering without changing the logical character sequence.
    """

    if paragraph_direction not in {"auto", "ltr", "rtl", "start", "end"}:
        raise ValueError(f"unsupported paragraph direction: {paragraph_direction}")
    if paragraph_direction in {"start", "end"}:
        paragraph_direction = "auto"

    types = [_bidi_class(character) for character in text]
    base_level = _paragraph_level(types, paragraph_direction)
    chars = _resolve_explicit(text, types, base_level)

    anomalies: list[BidiAnomaly] = []
    all_pairs: list[BracketPair] = []
    for sequence in _isolating_run_sequences(chars):
        sos, eos = _sequence_boundaries(chars, sequence, base_level)
        _resolve_weak(chars, sequence, sos, eos)
        pairs, bracket_anomalies = _resolve_brackets(chars, sequence, sos)
        all_pairs.extend(pairs)
        anomalies.extend(bracket_anomalies)
        _resolve_neutrals(chars, sequence, sos, eos)
        for pair in pairs:
            if pair.direction == "ON":
                opening_type = chars[pair.opening_index].resolved_type
                closing_type = chars[pair.closing_index].resolved_type
                if opening_type == closing_type and opening_type in {"L", "R"}:
                    pair.direction = opening_type
        _resolve_implicit(chars, sequence)

    anomalies.extend(_diagnose_cross_level_brackets(chars))
    _apply_l1(chars, base_level)
    for character in chars:
        # Isolate controls and default-ignorable directional marks affect the
        # algorithm but are not visible glyphs.
        if character.original_type in {*_ISOLATE_INITIATORS, "PDI"}:
            character.removed = True
        elif (
            unicodedata.category(character.char) == "Cf"
            and character.char not in {"\u200c", "\u200d"}
        ):
            character.removed = True
    visual_indices = _reorder(chars)
    for visual_position, logical_index in enumerate(visual_indices):
        character = chars[logical_index]
        character.visual_index = visual_position
        if character.level % 2:
            mirrored = _MIRROR.get(character.char)
            if mirrored is not None:
                character.display_char = mirrored
                character.mirrored = True
            else:
                character.display_char = character.char
        else:
            character.display_char = character.char

    logical_to_visual: list[int | None] = [None] * len(chars)
    for visual_position, logical_index in enumerate(visual_indices):
        logical_to_visual[logical_index] = visual_position
    unique_anomalies: dict[tuple[str, int, int | None], BidiAnomaly] = {}
    for anomaly in anomalies:
        unique_anomalies[
            (anomaly.category, anomaly.char_index, anomaly.related_index)
        ] = anomaly
    level_mismatch_endpoints: set[int] = set()
    for anomaly in unique_anomalies.values():
        if anomaly.category == "bidi_bracket_level_mismatch":
            level_mismatch_endpoints.add(anomaly.char_index)
            if anomaly.related_index is not None:
                level_mismatch_endpoints.add(anomaly.related_index)
    filtered_anomalies = [
        anomaly
        for anomaly in unique_anomalies.values()
        if not (
            anomaly.category == "bidi_bracket_unmatched"
            and anomaly.char_index in level_mismatch_endpoints
        )
    ]
    visual_text = "".join(chars[index].display for index in visual_indices)
    return BidiResult(
        text=text,
        paragraph_level=base_level,
        paragraph_direction="rtl" if base_level % 2 else "ltr",
        chars=chars,
        logical_to_visual=logical_to_visual,
        visual_to_logical=visual_indices,
        visual_text=visual_text,
        bracket_pairs=sorted(
            all_pairs, key=lambda pair: (pair.opening_index, pair.closing_index)
        ),
        anomalies=sorted(
            filtered_anomalies,
            key=lambda item: (item.char_index, item.category),
        ),
    )
