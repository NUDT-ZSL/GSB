"""Text parsing: keyword/numeric mapping, char offsets (line/column), unknown terms."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_LEXICON_PATH = Path(__file__).resolve().parent.parent / "data" / "keyword_lexicon.json"


@dataclass
class Hit:
    rule_id: str
    matched: str
    start_char: int
    end_char: int
    category: str
    maps_to: str
    weight: int
    source: str
    region: str | None = None
    numeric_kind: str | None = None
    value: float | None = None
    unit: str | None = None
    value_hint: dict[str, Any] = field(default_factory=dict)
    defect: str | None = None
    text: str = field(default="", repr=False)

    def to_dict(self) -> dict[str, Any]:
        before = self.text[: self.start_char]
        line = before.count("\n") + 1
        column = self.start_char - before.rfind("\n")
        return {
            "rule_id": self.rule_id,
            "matched": self.matched,
            "start_char": self.start_char,
            "end_char": self.end_char,
            "line": line,
            "column": column,
            "category": self.category,
            "maps_to": self.maps_to,
            "weight": self.weight,
            "source": self.source,
            "region": self.region,
            "numeric_kind": self.numeric_kind,
            "value": self.value,
            "unit": self.unit,
            "value_hint": self.value_hint,
            "defect": self.defect,
        }


@dataclass
class UnknownTerm:
    text: str
    start_char: int
    end_char: int
    text_full: str = field(default="", repr=False)

    def to_dict(self) -> dict[str, Any]:
        before = self.text_full[: self.start_char]
        line = before.count("\n") + 1
        column = self.start_char - before.rfind("\n")
        return {
            "text": self.text,
            "start_char": self.start_char,
            "end_char": self.end_char,
            "line": line,
            "column": column,
        }


class Lexicon:
    def __init__(self, path: str | Path | None = None, data: dict[str, Any] | None = None):
        if data is None:
            data = json.loads(Path(path or DEFAULT_LEXICON_PATH).read_text(encoding="utf-8"))
        self.data = data
        self.rules = data["rules"]
        self.discourse = list(data.get("discourse_phrases", []))
        self.punctuation = data.get("punctuation", "")
        self.noise_vocabulary = list(data.get("noise_vocabulary", []))
        self._literal_index: list[tuple[str, dict[str, Any]]] = []
        for rule in self.rules:
            for pat in rule.get("patterns", []):
                if pat:
                    self._literal_index.append((pat, rule))
        self._literal_index.sort(key=lambda item: len(item[0]), reverse=True)
        self._numeric_regexes = []
        for rule in self.rules:
            if rule.get("regex"):
                self._numeric_regexes.append((re.compile(rule["regex"]), rule))
        self._discourse_sorted = sorted(self.discourse, key=len, reverse=True)


def parse_text(text: str, lexicon: Lexicon | None = None) -> dict[str, Any]:
    """Parse one description string into hits and unknown terms with offsets."""
    lex = lexicon or Lexicon()
    n = len(text)
    covered = bytearray(n)
    hits: list[Hit] = []

    def mark(start: int, end: int) -> None:
        for i in range(start, min(end, n)):
            covered[i] = 1

    numeric_spans: list[tuple[int, int]] = []
    generic_num: tuple[re.Match[str], dict[str, Any]] | None = None
    for regex, rule in lex._numeric_regexes:
        for m in regex.finditer(text):
            kind = rule.get("numeric_kind")
            if kind == "top_thickness_mm":
                generic_num = (m, rule)
                continue
            hit = Hit(
                rule_id=rule["id"], matched=m.group(0), start_char=m.start(), end_char=m.end(),
                category=rule["category"], maps_to=rule["maps_to"], weight=rule.get("weight", 1),
                source=rule.get("source", "luthier_note"), region=rule.get("region"),
                numeric_kind=kind, value=float(m.group("num")), unit=m.group("unit"),
                value_hint=rule.get("value_hint", {}), defect=rule.get("defect"), text=text,
            )
            hits.append(hit)
            mark(m.start(), m.end())
            numeric_spans.append((m.start(), m.end()))

    if generic_num is not None:
        m, rule = generic_num
        overlaps = any(not (m.end() <= s or m.start() >= e) for s, e in numeric_spans)
        if not overlaps:
            hit = Hit(
                rule_id=rule["id"], matched=m.group(0), start_char=m.start(), end_char=m.end(),
                category=rule["category"], maps_to=rule["maps_to"], weight=rule.get("weight", 1),
                source=rule.get("source", "luthier_note"), region=rule.get("region"),
                numeric_kind="top_thickness_mm", value=float(m.group("num")), unit=m.group("unit"),
                value_hint=rule.get("value_hint", {}), text=text,
            )
            hits.append(hit)
            mark(m.start(), m.end())

    pos = 0
    while pos < n:
        if covered[pos]:
            pos += 1
            continue
        matched_here: tuple[str, dict[str, Any]] | None = None
        for pat, rule in lex._literal_index:
            if text.startswith(pat, pos):
                matched_here = (pat, rule)
                break
        if matched_here is None:
            pos += 1
            continue
        pat, rule = matched_here
        end = pos + len(pat)
        hit = Hit(
            rule_id=rule["id"], matched=pat, start_char=pos, end_char=end,
            category=rule["category"], maps_to=rule["maps_to"], weight=rule.get("weight", 1),
            source=rule.get("source", "luthier_note"), region=rule.get("region"),
            numeric_kind=rule.get("numeric_kind"), value=None, unit=None,
            value_hint=rule.get("value_hint", {}), defect=rule.get("defect"), text=text,
        )
        hits.append(hit)
        mark(pos, end)
        pos = end

    hits.sort(key=lambda h: (h.start_char, h.end_char))

    cue_positions = [(h.start_char, h.region) for h in hits if h.category == "region" and h.region]
    for hit in hits:
        if hit.region is not None or hit.category == "region":
            continue
        inherited = None
        for cue_pos, cue_region in cue_positions:
            if cue_pos <= hit.start_char:
                inherited = cue_region
            else:
                break
        if inherited:
            hit.region = inherited

    residual_spans: list[tuple[int, int]] = []
    i = 0
    residual_start = 0
    in_residual = False
    while i < n:
        if covered[i]:
            if in_residual:
                residual_spans.append((residual_start, i))
                in_residual = False
            i += 1
            continue
        if not in_residual:
            residual_start = i
            in_residual = True
        i += 1
    if in_residual:
        residual_spans.append((residual_start, n))

    unknowns: list[UnknownTerm] = []
    punct_set = set(lex.punctuation)
    for rs, re_ in residual_spans:
        segment = text[rs:re_]
        cleaned = segment
        for phrase in lex._discourse_sorted:
            if phrase in cleaned:
                cleaned = cleaned.replace(phrase, " " * len(phrase))
        run_start = None
        scan = cleaned + " "
        for offset, ch in enumerate(scan):
            is_word = ch not in punct_set and not ch.isspace()
            if is_word and run_start is None:
                run_start = offset
            elif not is_word and run_start is not None:
                a = rs + run_start
                b = rs + offset
                word = text[a:b]
                if word.strip():
                    ut = UnknownTerm(text=word, start_char=a, end_char=b, text_full=text)
                    unknowns.append(ut)
                run_start = None

    seen: set[tuple[int, int, str]] = set()
    uniq_unknowns: list[UnknownTerm] = []
    for u in sorted(unknowns, key=lambda u: (u.start_char, u.end_char)):
        key = (u.start_char, u.end_char, u.text)
        if key in seen:
            continue
        seen.add(key)
        uniq_unknowns.append(u)

    return {
        "text": text,
        "length_chars": n,
        "hits": [h.to_dict() for h in hits],
        "unknowns": [u.to_dict() for u in uniq_unknowns],
        "unknown_terms": [u.text for u in uniq_unknowns],
        "rule_ids": [h.rule_id for h in hits],
    }


def parse_file(path: str | Path, lexicon: Lexicon | None = None) -> dict[str, Any]:
    return parse_text(Path(path).read_text(encoding="utf-8"), lexicon)
