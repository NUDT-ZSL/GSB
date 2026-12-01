"""In-memory input dataset shared by the processing stages."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Dataset:
    events: list[dict]
    shards: dict[str, dict]
    jobs: dict[str, dict]
    nodes: dict[str, dict]
    data_dir: Path | None = None
    seed: int | None = None
