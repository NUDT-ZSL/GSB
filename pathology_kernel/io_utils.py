"""Small JSON and JSONL helpers; no third-party dependencies."""

from __future__ import annotations

import json
from pathlib import Path

from .model import Dataset


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def write_json(path: str | Path, payload: object) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    return target


def read_json(path: str | Path) -> dict:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: str | Path, rows: list[dict]) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False))
            handle.write("\n")
    return target


def read_jsonl(path: str | Path, source_name: str | None = None) -> list[dict]:
    """Read JSONL records and assign stable one-based event sequence numbers."""
    target = Path(path)
    records: list[dict] = []
    with target.open("r", encoding="utf-8") as handle:
        for physical_line, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            event = json.loads(line)
            records.append(
                {
                    "source_seq": len(records) + 1,
                    "source_line": physical_line,
                    "source_file": source_name or target.name,
                    "event": event,
                }
            )
    return records


def load_dataset(input_dir: str | Path) -> Dataset:
    """Load the four required local input files."""
    input_path = Path(input_dir)
    shards_document = read_json(input_path / "shards.json")
    jobs_document = read_json(input_path / "jobs.json")
    nodes_document = read_json(input_path / "nodes.json")
    events = read_jsonl(input_path / "events.jsonl", source_name="events.jsonl")

    shards = {str(item["shard_id"]): item for item in shards_document.get("shards", [])}
    jobs = {str(item["job_id"]): item for item in jobs_document.get("jobs", [])}
    nodes = {str(item["node_id"]): item for item in nodes_document.get("nodes", [])}
    seed = shards_document.get("seed") or jobs_document.get("seed") or nodes_document.get("seed")
    return Dataset(
        events=events,
        shards=shards,
        jobs=jobs,
        nodes=nodes,
        data_dir=input_path.parent,
        seed=seed,
    )
