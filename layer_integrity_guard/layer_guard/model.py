from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


FINGERPRINT_PATTERN = r"^sha256:([0-9a-fA-F]{64})$"


@dataclass(frozen=True)
class LayerSpec:
    layer_id: str
    length: int
    fingerprint: str
    depends_on: tuple[str, ...] = ()
    manifest_index: int = 0
    name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "length": self.length,
            "fingerprint": self.fingerprint,
            "depends_on": list(self.depends_on),
            "manifest_index": self.manifest_index,
            "name": self.name,
        }


@dataclass(frozen=True)
class Manifest:
    path: Path
    artifact: str
    target_version: str
    version_sequence: int
    fingerprint_algorithm: str
    layers: tuple[LayerSpec, ...]
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def layer_ids(self) -> list[str]:
        return [layer.layer_id for layer in self.layers]

    def layer_by_id(self, layer_id: str) -> LayerSpec | None:
        for layer in self.layers:
            if layer.layer_id == layer_id:
                return layer
        return None


@dataclass
class CacheEntry:
    layer_id: str
    length: int | None
    fingerprint: str | None
    path: str | None = None
    source_version: str | None = None
    present: bool = True
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class CacheState:
    path: Path
    terminal_id: str
    terminal_name: str | None
    entries: list[CacheEntry]
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def by_layer(self) -> dict[str, list[CacheEntry]]:
        result: dict[str, list[CacheEntry]] = {}
        for entry in self.entries:
            result.setdefault(entry.layer_id, []).append(entry)
        return result


@dataclass(frozen=True)
class HistoryVersion:
    version: str
    sequence: int
    released_at: str | None
    complete: bool
    layers: tuple[LayerSpec, ...]
    missing_layer_ids: tuple[str, ...] = ()
    note: str | None = None

    @property
    def layer_ids(self) -> list[str]:
        return [layer.layer_id for layer in self.layers]


@dataclass(frozen=True)
class History:
    path: Path
    versions: tuple[HistoryVersion, ...]
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class ClassroomEvent:
    path: Path
    event_id: str | None
    expected_version: str
    expected_sequence: int | None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)
