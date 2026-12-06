from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class LoadError:
    code: str
    record_type: str
    record_index: int
    version_id: str | None
    field_path: str
    message: str
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "record_type": self.record_type,
            "record_index": self.record_index,
            "version_id": self.version_id,
            "field_path": self.field_path,
            "message": self.message,
            "value": self.value,
        }


@dataclass(frozen=True, slots=True)
class VersionMetadata:
    version_id: str
    topic_tags: tuple[str, ...]
    manuscript_year: int
    page_count: int
    input_index: int


@dataclass(frozen=True, slots=True)
class EditEvent:
    event_id: str
    session_id: str
    version_id: str
    action_type: str
    timestamp: float
    timestamp_text: str
    search_term: str
    topic: str
    input_index: int


@dataclass(frozen=True, slots=True)
class SessionConfig:
    session_id: str
    initial_weights: dict[str, float]
    half_life_seconds: float
    topic_half_lives: dict[str, float]
    started_at: float | None
    started_at_text: str | None
    compare_to_session_id: str | None = None
    batch_index: int | None = None
    truth: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class KernelConfig:
    action_weights: dict[str, float]
    increment_tau_seconds: float
    recommendation_interest_weight: float
    recommendation_similarity_weight: float
    tie_threshold: float
    top_n: int
    active_interest_threshold: float
    retained_topic_threshold: float


@dataclass(slots=True)
class LoadedDataset:
    versions: dict[str, VersionMetadata]
    version_order: list[str]
    canonical_topics: list[str]
    topic_aliases: dict[str, str]
    events_by_session: dict[str, list[EditEvent]]
    sessions: dict[str, SessionConfig]
    config: KernelConfig
    errors: list[LoadError]

    def sorted_events(self) -> list[EditEvent]:
        result: list[EditEvent] = []
        for session_id in self.sessions:
            result.extend(self.events_by_session.get(session_id, []))
        return result
