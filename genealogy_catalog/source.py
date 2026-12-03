"""Read-only access to the local manifest and object shards."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .errors import InputError, SourceError
from .model import PageRecord, Rejection, normalize_page, select_visible


def load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise InputError("input file does not exist", {"path": str(path)}) from exc
    except json.JSONDecodeError as exc:
        raise InputError(
            "input file is not valid JSON",
            {"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc


@dataclass(frozen=True)
class SnapshotSpec:
    snapshot_id: str
    logical_time: int
    parent_snapshot_id: str | None
    events: list[dict[str, Any]]
    ordinal: int


@dataclass(frozen=True)
class BaseSpec:
    snapshot_id: str
    logical_time: int
    pages: list[dict[str, Any]]
    seed: Any = None


@dataclass(frozen=True)
class ValidatedSource:
    records: list[PageRecord]
    rejections: list[Rejection]


class CatalogSource:
    """Repository file backed source. No network/object-store service is used."""

    def __init__(self, pages_path: str | Path, events_path: str | Path, object_store_path: str | Path):
        self.pages_path = Path(pages_path).resolve()
        self.events_path = Path(events_path).resolve()
        self.object_store_path = Path(object_store_path).resolve()
        pages_doc = load_json(self.pages_path)
        events_doc = load_json(self.events_path)
        self.base = self._parse_base(pages_doc)
        self.event_snapshots = self._parse_events(events_doc)

    def _parse_base(self, doc: Any) -> BaseSpec:
        if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
            raise InputError("pages manifest must contain a pages array", {"path": str(self.pages_path)})
        base = doc.get("base_snapshot")
        if not isinstance(base, dict):
            base = {"snapshot_id": doc.get("snapshot_id", "snap-0001"), "logical_time": 0}
        snapshot_id = base.get("snapshot_id")
        logical_time = base.get("logical_time", 0)
        if not isinstance(snapshot_id, str) or not snapshot_id.strip():
            raise InputError("base snapshot_id must be a non-empty string")
        if isinstance(logical_time, bool) or not isinstance(logical_time, int):
            raise InputError("base logical_time must be an integer")
        return BaseSpec(snapshot_id.strip(), logical_time, list(doc["pages"]), doc.get("seed"))

    def _parse_events(self, doc: Any) -> list[SnapshotSpec]:
        if not isinstance(doc, dict) or not isinstance(doc.get("snapshots"), list):
            raise InputError("events manifest must contain a snapshots array", {"path": str(self.events_path)})
        parsed: list[SnapshotSpec] = []
        seen: set[str] = set()
        for ordinal, raw in enumerate(doc["snapshots"]):
            path = f"snapshots[{ordinal}]"
            if not isinstance(raw, dict):
                raise InputError("snapshot event entry must be an object", {"field_path": path})
            snapshot_id = raw.get("snapshot_id")
            logical_time = raw.get("logical_time")
            parent = raw.get("parent_snapshot")
            events = raw.get("events")
            if not isinstance(snapshot_id, str) or not snapshot_id.strip():
                raise InputError("snapshot_id must be a non-empty string", {"field_path": f"{path}.snapshot_id"})
            if isinstance(logical_time, bool) or not isinstance(logical_time, int):
                raise InputError("logical_time must be an integer", {"field_path": f"{path}.logical_time"})
            if parent is not None and not isinstance(parent, str):
                raise InputError("parent_snapshot must be a string", {"field_path": f"{path}.parent_snapshot"})
            if not isinstance(events, list):
                raise InputError("events must be an array", {"field_path": f"{path}.events"})
            snapshot_id = snapshot_id.strip()
            if snapshot_id in seen:
                raise InputError("duplicate snapshot_id in events manifest", {"snapshot_id": snapshot_id})
            seen.add(snapshot_id)
            parsed.append(
                SnapshotSpec(
                    snapshot_id=snapshot_id,
                    logical_time=logical_time,
                    parent_snapshot_id=parent.strip() if isinstance(parent, str) else None,
                    events=events,
                    ordinal=ordinal,
                )
            )
        parsed.sort(key=lambda spec: (spec.logical_time, spec.ordinal))
        return parsed

    @property
    def base_snapshot_id(self) -> str:
        return self.base.snapshot_id

    def event_snapshot(self, snapshot_id: str) -> SnapshotSpec:
        for spec in self.event_snapshots:
            if spec.snapshot_id == snapshot_id:
                return spec
        raise InputError("snapshot is not present in the events manifest", {"snapshot_id": snapshot_id})

    def event_chain_through(self, snapshot_id: str) -> list[SnapshotSpec]:
        self.event_snapshot(snapshot_id)
        chain: list[SnapshotSpec] = []
        for spec in self.event_snapshots:
            chain.append(spec)
            if spec.snapshot_id == snapshot_id:
                break
        if not chain or chain[-1].snapshot_id != snapshot_id:
            raise InputError("snapshot is not present in the events manifest", {"snapshot_id": snapshot_id})
        self._validate_chain(chain)
        return chain

    def all_event_snapshots(self) -> list[SnapshotSpec]:
        self._validate_chain(self.event_snapshots)
        return list(self.event_snapshots)

    def _validate_chain(self, chain: list[SnapshotSpec]) -> None:
        expected_parent = self.base.snapshot_id
        for spec in chain:
            parent = spec.parent_snapshot_id or expected_parent
            if parent != expected_parent:
                raise InputError(
                    "event snapshot parent chain is inconsistent",
                    {
                        "snapshot_id": spec.snapshot_id,
                        "expected_parent": expected_parent,
                        "actual_parent": parent,
                    },
                )
            expected_parent = spec.snapshot_id

    def base_records(self) -> ValidatedSource:
        records: list[PageRecord] = []
        rejections: list[Rejection] = []
        for index, raw in enumerate(self.base.pages):
            record, rejection = normalize_page(
                raw,
                source_path=f"pages[{index}]",
                source_order=index,
                default_effective_at=0,
            )
            if record is not None:
                records.append(record)
            if rejection is not None:
                rejections.append(rejection)
        return ValidatedSource(records, rejections)

    def event_records(self, chain: list[SnapshotSpec]) -> ValidatedSource:
        records: list[PageRecord] = []
        rejections: list[Rejection] = []
        order = len(self.base.pages)
        for spec in chain:
            for index, event in enumerate(spec.events):
                path = f"snapshots[{spec.ordinal}].events[{index}]"
                if not isinstance(event, dict):
                    from .model import Rejection as RejectionType

                    rejections.append(
                        RejectionType(
                            code="E_INDEX",
                            field_path=path,
                            message="event must be an object",
                            object_id=None,
                            source_path=path,
                            reason="invalid_event",
                        )
                    )
                    order += 1
                    continue
                event_type = event.get("op", "add")
                if event_type not in ("add", "replace"):
                    rejections.append(
                        Rejection(
                            code="E_INDEX",
                            field_path=f"{path}.op",
                            message="op must be add or replace",
                            object_id=None,
                            source_path=path,
                            reason="unsupported_event",
                        )
                    )
                    order += 1
                    continue
                page = event.get("page")
                record, rejection = normalize_page(
                    page,
                    source_path=f"{path}.page",
                    source_order=order,
                    default_effective_at=spec.logical_time,
                )
                if record is not None:
                    records.append(record)
                if rejection is not None:
                    rejections.append(rejection)
                order += 1
        return ValidatedSource(records, rejections)

    def records_through(self, snapshot_id: str) -> ValidatedSource:
        base = self.base_records()
        if snapshot_id == self.base.snapshot_id:
            return base
        chain = self.event_chain_through(snapshot_id)
        events = self.event_records(chain)
        return ValidatedSource(base.records + events.records, base.rejections + events.rejections)

    def snapshot_logical_time(self, snapshot_id: str) -> int:
        if snapshot_id == self.base.snapshot_id:
            return self.base.logical_time
        return self.event_snapshot(snapshot_id).logical_time

    def parent_snapshot_id(self, snapshot_id: str) -> str | None:
        if snapshot_id == self.base.snapshot_id:
            return None
        spec = self.event_snapshot(snapshot_id)
        return spec.parent_snapshot_id or self.base.snapshot_id

    def iter_shard_documents(self) -> Iterator[tuple[Path, list[Any]]]:
        if not self.object_store_path.exists():
            raise SourceError(
                "object store directory does not exist",
                {"path": str(self.object_store_path)},
            )
        paths = sorted(self.object_store_path.glob("*.json"))
        if not paths:
            raise SourceError(
                "object store contains no shard manifests",
                {"path": str(self.object_store_path)},
            )
        for path in paths:
            try:
                doc = load_json(path)
            except InputError as exc:
                raise SourceError(
                    "object shard could not be read",
                    {"path": str(path), "source_error": str(exc)},
                ) from exc
            if isinstance(doc, dict):
                records = doc.get("records")
            else:
                records = doc
            if not isinstance(records, list):
                raise SourceError(
                    "object shard must contain a records array",
                    {"path": str(path)},
                )
            yield path, records

    def direct_records(self, branch: str | None = None) -> ValidatedSource:
        records: list[PageRecord] = []
        rejections: list[Rejection] = []
        order = 0
        for path, raw_records in self.iter_shard_documents():
            for index, raw in enumerate(raw_records):
                record, rejection = normalize_page(
                    raw,
                    source_path=f"{path.name}.records[{index}]",
                    source_order=order,
                    default_effective_at=0,
                )
                order += 1
                if record is not None:
                    if branch is None or record.branch == branch:
                        records.append(record)
                if rejection is not None:
                    rejections.append(rejection)
        return ValidatedSource(records, rejections)

    def fetch_object(self, shard: str, object_id: str, version: int) -> dict[str, Any]:
        safe_name = shard if shard.endswith(".json") else f"{shard}.json"
        path = self.object_store_path / safe_name
        try:
            doc = load_json(path)
        except InputError as exc:
            raise SourceError(
                "object shard could not be read",
                {"path": str(path), "object_id": object_id, "version": version},
            ) from exc
        raw_records = doc.get("records") if isinstance(doc, dict) else doc
        if not isinstance(raw_records, list):
            raise SourceError("object shard must contain a records array", {"path": str(path)})
        for raw in raw_records:
            if not isinstance(raw, dict):
                continue
            if raw.get("object_id") == object_id and raw.get("version") == version:
                return dict(raw)
        raise SourceError(
            "object revision was not found in its shard",
            {"path": str(path), "object_id": object_id, "version": version, "shard": shard},
        )

    def expected_entries(self, snapshot_id: str, branch: str | None = None) -> tuple[list[PageRecord], list[Rejection]]:
        direct = self.direct_records(branch=branch)
        logical_time = self.snapshot_logical_time(snapshot_id)
        selected, select_rejections = select_visible(direct.records, logical_time)
        return selected, direct.rejections + select_rejections
