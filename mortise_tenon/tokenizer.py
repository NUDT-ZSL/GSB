"""Deterministic Chinese tokenizer and sentence splitter using only stdlib."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional


SENTENCE_END_RE = re.compile(r"[^。！？!?]*[。！？!?]+|[^。！？!?]+")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]+")


CHAR_POS_FALLBACK = {
    "截": "动词",
    "分": "动词",
    "修": "动词",
    "陈": "名词",
    "禾": "名词",
    "周": "名词",
    "岩": "名词",
    "要": "助动词",
    "还": "副词",
}


@dataclass(frozen=True)
class Token:
    id: int
    text: str
    start: int
    end: int
    pos: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "pos": self.pos,
        }


@dataclass(frozen=True)
class Sentence:
    index: int
    text: str
    global_start: int
    line_number: int


def is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
    )


def build_lexicon(base_lexicon: Dict[str, str], resources: dict) -> Dict[str, str]:
    """Merge hand-written POS lexicon with domain words from fixture data."""
    lexicon: Dict[str, str] = dict(base_lexicon)

    for process in resources.get("tools", {}).get("processes", []):
        lexicon.setdefault(process["process_name"], "名词")
        for tool in process.get("tools", []):
            names = [tool["name"], *tool.get("aliases", [])]
            for name in names:
                lexicon.setdefault(name, "名词")

    for work in resources.get("works", {}).get("works", []):
        for component in work.get("components", []):
            names = [component["name"], *component.get("aliases", [])]
            for name in names:
                lexicon.setdefault(name, "名词")

    for term in resources.get("terminology", {}).get("terms", []):
        for sense in term.get("senses", []):
            for object_term in sense.get("object_terms", []):
                lexicon.setdefault(object_term, "名词")

    # Candidate action forms are added last so an already-listed tool noun
    # such as 墨斗 keeps its noun POS.
    for term in resources.get("terminology", {}).get("terms", []):
        for form in term.get("candidate_forms", []):
            lexicon.setdefault(form, "动词")

    return lexicon


def split_sentences(text: str) -> List[Sentence]:
    """Split on sentence-final punctuation and line boundaries.

    Newlines are boundaries but are not included in sentence text. Terminal
    punctuation is retained so token offsets stay aligned with the sentence.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    sentences: List[Sentence] = []
    line_start = 0
    for line_number, line in enumerate(normalized.split("\n"), start=1):
        if line.strip():
            for match in SENTENCE_END_RE.finditer(line):
                segment = match.group(0)
                if segment.strip():
                    sentences.append(
                        Sentence(
                            index=len(sentences),
                            text=segment,
                            global_start=line_start + match.start(),
                            line_number=line_number,
                        )
                    )
        line_start += len(line) + 1
    return sentences


def tokenize_sentence(text: str, lexicon: Dict[str, str]) -> List[Token]:
    tokens: List[Token] = []
    index = 0
    length = len(text)

    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
            continue

        if is_cjk_char(char):
            matched_word: Optional[str] = None
            matched_pos: Optional[str] = None
            max_length = min(12, length - index)
            for word_length in range(max_length, 0, -1):
                word = text[index : index + word_length]
                if word in lexicon:
                    matched_word = word
                    matched_pos = lexicon[word]
                    break

            if matched_word is not None and matched_pos is not None:
                tokens.append(
                    Token(
                        id=len(tokens),
                        text=matched_word,
                        start=index,
                        end=index + len(matched_word),
                        pos=matched_pos,
                    )
                )
                index += len(matched_word)
            else:
                tokens.append(
                    Token(
                        id=len(tokens),
                        text=char,
                        start=index,
                        end=index + 1,
                        pos=CHAR_POS_FALLBACK.get(char, "未知"),
                    )
                )
                index += 1
            continue

        ascii_match = ASCII_WORD_RE.match(text, index)
        if ascii_match is not None and ascii_match.start() == index:
            word = ascii_match.group(0)
            pos = "数词" if word.isdigit() else "名词"
            tokens.append(
                Token(id=len(tokens), text=word, start=index, end=index + len(word), pos=pos)
            )
            index = ascii_match.end()
            continue

        tokens.append(
            Token(id=len(tokens), text=char, start=index, end=index + 1, pos="标点")
        )
        index += 1

    return tokens


def tokenize_record(text: str, lexicon: Dict[str, str]) -> List[dict]:
    result = []
    for sentence in split_sentences(text):
        tokens = tokenize_sentence(sentence.text, lexicon)
        result.append(
            {
                "sentence_index": sentence.index,
                "line_number": sentence.line_number,
                "global_start": sentence.global_start,
                "text": sentence.text,
                "tokens": [token.to_dict() for token in tokens],
            }
        )
    return result


def find_token_at(tokens: Iterable[dict], offset: int) -> Optional[dict]:
    for token in tokens:
        if token["start"] <= offset < token["end"]:
            return token
    return None
