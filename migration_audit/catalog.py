"""Loading and indexing generated dictionary/partition metadata."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_logical_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


class Catalog:
    def __init__(self, storage_root: str | Path = "storage"):
        self.root = Path(storage_root)
        self.dictionary_doc = load_json(self.root / "dictionary_versions.json")
        self.partitions_doc = load_json(self.root / "partitions.json")
        self.events_doc = load_json(self.root / "events.json")
        self.sessions_doc = load_json(self.root / "sessions.json")
        self.queries_doc = load_json(self.root / "queries.json")
        self.truth = load_json(self.root / "ground_truth.json")

        self.seed = self.dictionary_doc.get("seed")
        self.versions: list[dict[str, Any]] = sorted(
            self.dictionary_doc["versions"], key=lambda item: item["version"]
        )
        self.versions_by_number = {version["version"]: version for version in self.versions}

        self.column_index: dict[int, dict[str, dict[str, Any]]] = {
            version["version"]: {
                column["name"]: column for column in version.get("columns", [])
            }
            for version in self.versions
        }

        self.partitions: list[dict[str, Any]] = sorted(
            self.partitions_doc["partitions"], key=lambda item: item["partition_id"]
        )
        self.partitions_by_id = {
            partition["partition_id"]: partition for partition in self.partitions
        }
        self.events = sorted(
            self.events_doc["events"],
            key=lambda event: (event["occurred_at"], event["event_id"]),
        )
        self.events_by_id = {event["event_id"]: event for event in self.events}
        self.sessions = sorted(
            self.sessions_doc["sessions"], key=lambda session: session["session_id"]
        )
        self.sessions_by_id = {session["session_id"]: session for session in self.sessions}
        self.queries = self.queries_doc["queries"]
        self.queries_by_id = {query["query_id"]: query for query in self.queries}
        self.cases = self.queries_doc["cases"]
        self.cases_by_id = {case["case_id"]: case for case in self.cases}
        self.comparisons = self.queries_doc.get("comparisons", [])
        self.comparisons_by_id = {
            comparison["comparison_id"]: comparison for comparison in self.comparisons
        }

        self.facts_by_partition: dict[str, list[dict[str, Any]]] = {
            partition["partition_id"]: [] for partition in self.partitions
        }
        self._load_partition_samples()

    def _load_partition_samples(self) -> None:
        samples_dir = self.root / "partition_samples"
        for path in sorted(samples_dir.glob("*.jsonl")):
            partition_id = path.stem
            rows: list[dict[str, Any]] = []
            with path.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    row = json.loads(line)
                    if row.get("partition_id") != partition_id:
                        raise ValueError(
                            f"样本文件 {path} 第 {line_number} 行 partition_id 不一致"
                        )
                    rows.append(row)
            self.facts_by_partition.setdefault(partition_id, []).extend(rows)

    def domain(self, version_number: int, domain_name: str) -> dict[str, Any]:
        version = self.versions_by_number[version_number]
        return version["code_domains"][domain_name]

    def column(self, version_number: int, column_name: str) -> dict[str, Any]:
        return self.column_index[version_number][column_name]

    def semantic_code_map(self, version_number: int, column_name: str) -> dict[str, str]:
        column = self.column_index[version_number].get(column_name)
        if not column or not column.get("code_domain"):
            return {}
        domain = self.domain(version_number, column["code_domain"])
        return {
            str(entry["code"]): str(entry.get("canonical", entry["code"]))
            for entry in domain.get("entries", [])
        }
