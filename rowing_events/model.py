from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Token:
    index: int
    form: str
    pos: str
    start: int
    end: int
    lemma: str = ""
    head: int = -1
    dep: str = ""
    kind: str = "word"
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self, text: str | None = None) -> dict[str, Any]:
        out = {
            "id": self.index + 1,
            "form": self.form,
            "lemma": self.lemma or self.form,
            "pos": self.pos,
            "start": self.start,
            "end": self.end,
            "head": self.head + 1 if self.head >= 0 else 0,
            "dep": self.dep or "dep",
            "kind": self.kind,
        }
        if text is not None:
            out["text"] = text[self.start : self.end]
        if self.meta:
            safe_meta: dict[str, Any] = {}
            for key, value in self.meta.items():
                if key == "entries":
                    safe_meta[key] = [
                        {
                            "athlete_id": getattr(item, "athlete_id", None),
                            "athlete_name": getattr(item, "athlete_name", None),
                            "seat": getattr(item, "seat", None),
                            "seat_id": getattr(item, "seat_id", None),
                            "alias": getattr(item, "alias", None),
                        }
                        for item in value
                    ]
                elif hasattr(value, "code"):
                    safe_meta[key] = {
                        "code": getattr(value, "code", None),
                        "surface": getattr(value, "surface", None),
                    }
                elif isinstance(value, (str, int, float, bool, dict, list, type(None))):
                    safe_meta[key] = value
                else:
                    safe_meta[key] = str(value)
            out["meta"] = safe_meta
        return out


@dataclass
class TimeMention:
    start: int
    end: int
    surface: str
    key: str
    label: str
    token_ids: list[int] = field(default_factory=list)


@dataclass
class RateMention:
    start: int
    end: int
    surface: str
    value: int | None
    state: str = "numeric"
    token_ids: list[int] = field(default_factory=list)


@dataclass
class AthleteMention:
    start: int
    end: int
    surface: str
    athlete_id: str | None
    athlete_name: str | None
    seat: str | None
    seat_id: str | None
    token_ids: list[int] = field(default_factory=list)
    unknown: bool = False
    ambiguous: bool = False
    matched_alias: str = ""


@dataclass
class ActionMatch:
    code: str
    start: int
    end: int
    surface: str
    anchor_start: int
    anchor_end: int
    anchor: str
    token_ids: list[int] = field(default_factory=list)


@dataclass
class SpeedMention:
    start: int
    end: int
    surface: str
    direction: str
    token_ids: list[int] = field(default_factory=list)


@dataclass
class Athlete:
    athlete_id: str
    name: str
    seat: str | None = None
    seat_id: str | None = None
    aliases: list[str] = field(default_factory=list)
    seat_aliases: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Record:
    record_id: str
    text: str
    sequence_id: str
    date: str
    mode: str
    order: int
    athlete_hint: str = ""
    seat_hint: str = ""
    time_hint: str = ""
    rate_hint: str = ""
    speed_hint: str = ""
    content_id: str = ""
    speaker: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class AnnotationEvent:
    annotation_id: str
    record_id: str
    action_type: str = ""
    athlete: str = ""
    seat: str = ""
    rate_level: str = ""
    time_window: str = ""
    span_start: int | None = None
    span_end: int | None = None
    predicate_start: int | None = None
    predicate_end: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

