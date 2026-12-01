from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Entry:
    entry_id: str
    title: str
    abstract: str
    raw_skills: tuple[str, ...]
    outcome_types: tuple[str, ...]
    skill_families: tuple[str, ...]
    title_fragments: tuple[str, ...]
    source: str = ""
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def title_fragment_set(self) -> frozenset[str]:
        return frozenset(self.title_fragments)

    @property
    def skill_family_set(self) -> frozenset[str]:
        return frozenset(self.skill_families)

    @property
    def outcome_type_set(self) -> frozenset[str]:
        return frozenset(self.outcome_types)
