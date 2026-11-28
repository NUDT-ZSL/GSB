"""Content-addressed local geometry cache for deterministic incremental runs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .util import canonical_json, clean_value, write_json

CACHE_VERSION = 1


class GeometryCache:
    def __init__(
        self,
        root: str | Path,
        sources: Iterable[str | Path] = (),
    ) -> None:
        self.root = Path(root)
        self.roots = [self.root] + [
            Path(source) for source in sources if Path(source) != self.root
        ]
        self.root.mkdir(parents=True, exist_ok=True)
        self.reused: dict[str, str] = {}
        self.computed: dict[str, str] = {}
        self.hits = 0
        self.misses = 0

    def key(self, namespace: str, payload: Any) -> str:
        # Cache identity must be finer than the 8-decimal display precision.
        # Otherwise two numerically different computations can collide and a
        # reused ring differs from a clean recomputation in the last digit.
        encoded = canonical_json(
            {"namespace": namespace, "payload": payload},
            ndigits=15,
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        for root in self.roots:
            path = root / f"{key}.json"
            if not path.is_file():
                continue
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if document.get("cache_version") != CACHE_VERSION:
                continue
            payload = document.get("payload")
            self.reused[key] = document.get("namespace", "unknown")
            self.hits += 1
            if root != self.root:
                write_json(
                    self.root / f"{key}.json",
                    {
                        "cache_version": CACHE_VERSION,
                        "namespace": document.get("namespace", "unknown"),
                        "payload": payload,
                    },
                )
            return clean_value(payload)
        self.misses += 1
        return None

    def put(self, key: str, namespace: str, payload: Any) -> Any:
        cleaned = clean_value(payload)
        write_json(
            self.root / f"{key}.json",
            {
                "cache_version": CACHE_VERSION,
                "namespace": namespace,
                "payload": cleaned,
            },
        )
        self.computed[key] = namespace
        return cleaned

    def note_reuse(self, key: str, namespace: str) -> None:
        self.reused[key] = namespace

    def stats(self) -> dict[str, Any]:
        return {
            "cache_version": CACHE_VERSION,
            "hits": self.hits,
            "misses": self.misses,
            "reused_entries": len(self.reused),
            "computed_entries": len(self.computed),
            "reused_by_namespace": _count_namespaces(self.reused.values()),
            "computed_by_namespace": _count_namespaces(self.computed.values()),
        }


def _count_namespaces(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))
