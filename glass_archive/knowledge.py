from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Sequence, Set, Tuple

from .models import CatalogEntry, DictionaryEntry
from .textutil import normalize_surface


_SEPARATOR_RE = r"[\s\u3000\-_/‐‑‒–—―﹣－﹘]*"


def search_variants(text: str, surface: str) -> List[Tuple[int, int, str]]:
    """Find a surface spelling while tolerating separator and case variants."""
    if not surface:
        return []
    normalized = normalize_surface(surface)
    if not normalized:
        return []

    latin = bool(re.search(r"[A-Za-z]", normalized))
    if latin:
        pieces = re.split(r"[-_/]+", normalized)
        expression = _SEPARATOR_RE.join(re.escape(piece) for piece in pieces if piece)
        expression = r"(?<![A-Za-z0-9])" + expression + r"(?![A-Za-z0-9])"
        flags = re.IGNORECASE
    else:
        expression = re.escape(surface)
        flags = 0
    if not expression:
        return []

    pattern = re.compile(expression, flags)
    results: List[Tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        if match.start() == match.end():
            continue
        results.append((match.start(), match.end(), text[match.start() : match.end()]))
    return results


@dataclass
class KnownSurface:
    kind: str
    surface: str
    normalized: str
    dictionary_entry: DictionaryEntry | None = None
    catalog_entry: CatalogEntry | None = None


class Knowledge:
    def __init__(
        self,
        dictionary_entries: Sequence[DictionaryEntry],
        catalog_entries: Sequence[CatalogEntry],
    ) -> None:
        self.dictionary_entries = list(dictionary_entries)
        self.catalog_entries = list(catalog_entries)
        self.surfaces: List[KnownSurface] = []
        self.terms: Set[str] = set()
        self.term_sources: Dict[str, Dict[str, List[str]]] = {}
        self.dictionary_by_norm: Dict[str, List[DictionaryEntry]] = {}
        self.catalog_by_id: Dict[str, CatalogEntry] = {}
        self._build()

    def _build(self) -> None:
        surface_seen: Set[Tuple[str, str, str]] = set()
        for entry in self.dictionary_entries:
            normalized = normalize_surface(entry.abbreviation)
            self.dictionary_by_norm.setdefault(normalized, []).append(entry)
            for surface in entry.all_surfaces:
                key = ("abbreviation", normalize_surface(surface), entry.entry_id)
                if key in surface_seen:
                    continue
                surface_seen.add(key)
                self.surfaces.append(
                    KnownSurface(
                        kind="abbreviation",
                        surface=surface,
                        normalized=normalized,
                        dictionary_entry=entry,
                    )
                )
            for sense in entry.senses:
                self._add_term(sense.expansion, entry.entry_id, None)
                for term in sense.context_terms:
                    self._add_term(term, entry.entry_id, None)

        for entry in self.catalog_entries:
            self.catalog_by_id[entry.entry_id] = entry
            for surface in entry.all_surfaces:
                catalog_kind = "catalog_code" if surface != entry.canonical_name else "craft_term"
                key = ("catalog", normalize_surface(surface), entry.entry_id)
                if key in surface_seen:
                    continue
                surface_seen.add(key)
                self.surfaces.append(
                    KnownSurface(
                        kind=catalog_kind,
                        surface=surface,
                        normalized=normalize_surface(surface),
                        catalog_entry=entry,
                    )
                )
            self._add_term(entry.canonical_name, None, entry.entry_id)
            for term in entry.terms:
                self._add_term(term, None, entry.entry_id)

        self.surfaces.sort(key=lambda item: (-len(item.surface), item.surface))

    def _add_term(self, term: str, dict_id: str | None, catalog_id: str | None) -> None:
        term = term.strip()
        if len(term) < 2:
            return
        self.terms.add(term)
        sources = self.term_sources.setdefault(
            term, {"dictionary_entry_ids": [], "catalog_entry_ids": []}
        )
        if dict_id and dict_id not in sources["dictionary_entry_ids"]:
            sources["dictionary_entry_ids"].append(dict_id)
        if catalog_id and catalog_id not in sources["catalog_entry_ids"]:
            sources["catalog_entry_ids"].append(catalog_id)

    def find_surface_matches(self, text: str) -> List[Dict[str, object]]:
        raw_matches: List[Dict[str, object]] = []
        for known in self.surfaces:
            for start, end, actual in search_variants(text, known.surface):
                raw_matches.append(
                    {
                        "start": start,
                        "end": end,
                        "surface": actual,
                        "kind": known.kind,
                        "normalized": known.normalized,
                        "dictionary_entry": known.dictionary_entry,
                        "catalog_entry": known.catalog_entry,
                        "configured_surface": known.surface,
                    }
                )

        raw_matches.sort(
            key=lambda item: (
                int(item["start"]),
                -(int(item["end"]) - int(item["start"])),
                0 if item["kind"] == "abbreviation" else 1,
            )
        )
        accepted: List[Dict[str, object]] = []
        for match in raw_matches:
            start = int(match["start"])
            end = int(match["end"])
            overlapping = [
                existing
                for existing in accepted
                if start < int(existing["end"]) and end > int(existing["start"])
            ]
            if overlapping:
                same_span = [
                    existing
                    for existing in overlapping
                    if start == int(existing["start"]) and end == int(existing["end"])
                ]
                if same_span:
                    existing = same_span[0]
                    if match["dictionary_entry"] is not None and existing["dictionary_entry"] is None:
                        existing["kind"] = "abbreviation"
                        existing["normalized"] = match["normalized"]
                    continue
                contained = all(
                    int(existing["start"]) <= start and end <= int(existing["end"])
                    for existing in overlapping
                )
                if contained:
                    continue
                if all(
                    start <= int(existing["start"]) and int(existing["end"]) <= end
                    for existing in overlapping
                ):
                    accepted = [existing for existing in accepted if existing not in overlapping]
                else:
                    continue
            accepted.append(match)
        accepted.sort(key=lambda item: (int(item["start"]), int(item["end"])))
        return accepted

    def find_term_matches(
        self, text: str, exclude_spans: Sequence[Tuple[int, int]]
    ) -> List[Dict[str, object]]:
        result: List[Dict[str, object]] = []
        seen_spans: Set[Tuple[int, int]] = set()
        for term in sorted(self.terms, key=len, reverse=True):
            for start, end, actual in search_variants(text, term):
                span = (start, end)
                if span in seen_spans:
                    continue
                if any(start < ex_end and end > ex_start for ex_start, ex_end in exclude_spans):
                    continue
                seen_spans.add(span)
                sources = self.term_sources.get(term, {})
                result.append(
                    {
                        "term": actual,
                        "configured_term": term,
                        "start": start,
                        "end": end,
                        "dictionary_entry_ids": list(
                            sources.get("dictionary_entry_ids", [])
                        ),
                        "catalog_entry_ids": list(sources.get("catalog_entry_ids", [])),
                    }
                )
        result.sort(
            key=lambda item: (
                int(item["start"]),
                -(int(item["end"]) - int(item["start"])),
            )
        )
        return result

    def context_entries(
        self,
        record_id: str,
        text: str,
        window_start: int,
        window_end: int,
    ) -> List[CatalogEntry]:
        result: List[CatalogEntry] = []
        snippet = text[window_start:window_end]
        for entry in self.catalog_entries:
            matched = record_id in entry.record_ids
            if not matched:
                matched = any(
                    term and search_variants(snippet, term)
                    for term in (entry.canonical_name, entry.code, *entry.aliases)
                )
            if matched:
                result.append(entry)
        return result


def domain_key(value: str) -> str:
    raw = normalize_surface(value)
    aliases = {
        "釉料": "glaze",
        "釉料配方": "glaze",
        "釉": "glaze",
        "釉色": "glaze",
        "助熔": "glaze",
        "glass": "glass_body",
        "玻璃": "glass_body",
        "玻璃基体": "glass_body",
        "基体": "glass_body",
        "玻璃成分": "glass_body",
        "焊边": "soldering",
        "焊接": "soldering",
        "粘接": "soldering",
        "焊料": "soldering",
        "solder": "soldering",
        "图样": "drawing",
        "图样说明": "drawing",
        "图注": "drawing",
        "drawing": "drawing",
        "came": "drawing",
        "金属条": "drawing",
        "嵌条": "drawing",
        "色片目录": "catalog",
        "catalog": "catalog",
        "color_chip": "catalog",
    }
    return aliases.get(raw, raw)
