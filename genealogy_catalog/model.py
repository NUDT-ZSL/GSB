"""Source validation, snapshot materialisation and prefix scopes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable


def _escape_key_segment(value: str) -> str:
    return value.replace("%", "%25").replace("/", "%2F")


@dataclass(frozen=True)
class PageRecord:
    object_id: str
    page_id: str
    branch: str
    lineage: str
    version: int
    shard: str
    effective_at: int
    source_path: str
    source_order: int
    payload: dict[str, Any] = field(compare=False, repr=False)

    @property
    def page_key(self) -> tuple[str, str, str]:
        return (self.branch, self.lineage, self.page_id)

    @property
    def object_key(self) -> tuple[str, str, str]:
        return (self.branch, self.lineage, self.object_id)

    @property
    def index_key(self) -> str:
        return "/".join(
            _escape_key_segment(part) for part in (self.branch, self.lineage, self.page_id)
        )

    def public(self) -> dict[str, Any]:
        return {
            "index_key": self.index_key,
            "path": [self.branch, self.lineage, self.page_id],
            "branch": self.branch,
            "lineage": self.lineage,
            "page_id": self.page_id,
            "object_id": self.object_id,
            "version": self.version,
            "shard": self.shard,
        }


@dataclass(frozen=True)
class Rejection:
    code: str
    field_path: str
    message: str
    object_id: str | None
    source_path: str
    reason: str

    def public(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "field_path": self.field_path,
            "message": self.message,
            "object_id": self.object_id,
            "source_path": self.source_path,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class IndexEntry:
    position: int
    page: PageRecord

    def public(self) -> dict[str, Any]:
        item = self.page.public()
        item["position"] = self.position
        return item


@dataclass(frozen=True)
class Scope:
    prefix: str
    branch: str | None = None
    lineage: str | None = None
    page_id: str | None = None

    @classmethod
    def parse(cls, prefix: str | None) -> "Scope":
        raw = "" if prefix is None else str(prefix)
        if raw.strip() in ("", "*"):
            return cls(prefix="")
        trimmed = raw.strip()
        if trimmed.startswith("["):
            try:
                parts = json.loads(trimmed)
            except json.JSONDecodeError as exc:
                raise ValueError("prefix JSON array is invalid") from exc
            if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
                raise ValueError("prefix JSON must be an array of strings")
        else:
            parts = trimmed.split("/") if "/" in trimmed else [trimmed]
        if len(parts) > 3:
            raise ValueError("prefix supports at most branch/lineage/page_id")
        if any(not part.strip() for part in parts):
            raise ValueError("prefix path components must not be empty")
        values = [part.strip() for part in parts]
        while len(values) < 3:
            values.append(None)
        return cls(
            prefix=raw,
            branch=values[0],
            lineage=values[1],
            page_id=values[2],
        )

    @property
    def canonical(self) -> list[str | None]:
        return [self.branch, self.lineage, self.page_id]

    @property
    def digest(self) -> str:
        raw = json.dumps(self.canonical, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def matches(self, record: PageRecord | dict[str, Any]) -> bool:
        def value(name: str) -> Any:
            if isinstance(record, PageRecord):
                return getattr(record, name)
            return record.get(name)

        if self.branch is not None and value("branch") != self.branch:
            return False
        if self.lineage is not None and value("lineage") != self.lineage:
            return False
        if self.page_id is not None and value("page_id") != self.page_id:
            return False
        return True

    def public(self) -> dict[str, Any]:
        return {
            "prefix": self.prefix,
            "components": {
                "branch": self.branch,
                "lineage": self.lineage,
                "page_id": self.page_id,
            },
        }


def _make_rejection(
    *,
    field_path: str,
    message: str,
    source_path: str,
    reason: str,
    object_id: str | None = None,
) -> Rejection:
    return Rejection(
        code="E_INDEX",
        field_path=field_path,
        message=message,
        object_id=object_id,
        source_path=source_path,
        reason=reason,
    )


def normalize_page(
    raw: Any,
    *,
    source_path: str,
    source_order: int,
    default_effective_at: int = 0,
) -> tuple[PageRecord | None, Rejection | None]:
    if not isinstance(raw, dict):
        return None, _make_rejection(
            field_path=source_path,
            message="page object must be an object",
            source_path=source_path,
            reason="invalid_object",
        )

    object_id_raw = raw.get("object_id")
    object_id = object_id_raw.strip() if isinstance(object_id_raw, str) else ""
    if not object_id:
        return None, _make_rejection(
            field_path=f"{source_path}.object_id",
            message="object_id must be a non-empty string",
            source_path=source_path,
            reason="empty_object_id",
        )

    branch_raw = raw.get("branch")
    branch = branch_raw.strip() if isinstance(branch_raw, str) else ""
    if not branch:
        return None, _make_rejection(
            field_path=f"{source_path}.branch",
            message="branch must be a non-empty string",
            source_path=source_path,
            object_id=object_id,
            reason="empty_branch",
        )

    lineage_raw = raw.get("lineage")
    lineage = lineage_raw.strip() if isinstance(lineage_raw, str) else ""
    if not lineage:
        return None, _make_rejection(
            field_path=f"{source_path}.lineage",
            message="lineage must be a non-empty string",
            source_path=source_path,
            object_id=object_id,
            reason="empty_lineage",
        )

    page_id_raw = raw.get("page_id", object_id)
    page_id = page_id_raw.strip() if isinstance(page_id_raw, str) else ""
    if not page_id:
        return None, _make_rejection(
            field_path=f"{source_path}.page_id",
            message="page_id must be a non-empty string",
            source_path=source_path,
            object_id=object_id,
            reason="empty_page_id",
        )

    version = raw.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version <= 0:
        return None, _make_rejection(
            field_path=f"{source_path}.version",
            message="version must be a positive integer",
            source_path=source_path,
            object_id=object_id,
            reason="invalid_version",
        )

    effective_at = raw.get("effective_at", default_effective_at)
    if isinstance(effective_at, bool) or not isinstance(effective_at, int):
        return None, _make_rejection(
            field_path=f"{source_path}.effective_at",
            message="effective_at must be an integer logical time",
            source_path=source_path,
            object_id=object_id,
            reason="invalid_effective_at",
        )

    shard_raw = raw.get("shard")
    shard = shard_raw.strip() if isinstance(shard_raw, str) else ""
    if not shard:
        return None, _make_rejection(
            field_path=f"{source_path}.shard",
            message="shard must be a non-empty string",
            source_path=source_path,
            object_id=object_id,
            reason="empty_shard",
        )

    payload = dict(raw)
    payload["object_id"] = object_id
    payload["page_id"] = page_id
    payload["branch"] = branch
    payload["lineage"] = lineage
    payload["version"] = version
    payload["shard"] = shard
    payload["effective_at"] = effective_at
    record = PageRecord(
        object_id=object_id,
        page_id=page_id,
        branch=branch,
        lineage=lineage,
        version=version,
        shard=shard,
        effective_at=effective_at,
        source_path=source_path,
        source_order=source_order,
        payload=payload,
    )
    return record, None


def select_visible(
    records: Iterable[PageRecord],
    logical_time: int,
) -> tuple[list[PageRecord], list[Rejection]]:
    """Select one visible revision per logical page and reject conflicts.

    Lower versions are superseded by the latest effective revision. If two
    records claim the same visible version for one logical page, or two
    different logical pages expose the same object id in one lineage, later
    source records are rejected with E_INDEX.
    """

    rejections: list[Rejection] = []
    by_page: dict[tuple[str, str, str], list[PageRecord]] = {}
    for record in records:
        if record.effective_at <= logical_time:
            by_page.setdefault(record.page_key, []).append(record)

    selected: list[PageRecord] = []
    for page_key, candidates in by_page.items():
        highest = max(record.version for record in candidates)
        top = [record for record in candidates if record.version == highest]
        top.sort(key=lambda record: record.source_order)
        selected.append(top[0])
        for duplicate in top[1:]:
            field = "object_id" if duplicate.object_id == top[0].object_id else "version"
            rejections.append(
                _make_rejection(
                    field_path=f"{duplicate.source_path}.{field}",
                    message=(
                        "duplicate visible object_id in one lineage"
                        if field == "object_id"
                        else "multiple visible records claim the same page version"
                    ),
                    source_path=duplicate.source_path,
                    object_id=duplicate.object_id,
                    reason="duplicate_object_id" if field == "object_id" else "duplicate_page_version",
                )
            )

    selected.sort(key=lambda record: record.source_order)
    object_seen: dict[tuple[str, str, str], PageRecord] = {}
    accepted: list[PageRecord] = []
    for record in selected:
        prior = object_seen.get(record.object_key)
        if prior is not None:
            rejections.append(
                _make_rejection(
                    field_path=f"{record.source_path}.object_id",
                    message=(
                        "duplicate object_id in the same branch and lineage; "
                        f"first seen at {prior.source_path}"
                    ),
                    source_path=record.source_path,
                    object_id=record.object_id,
                    reason="duplicate_object_id",
                )
            )
            continue
        object_seen[record.object_key] = record
        accepted.append(record)

    accepted.sort(key=lambda record: (record.branch, record.lineage, record.page_id))
    rejections.sort(key=lambda item: (item.source_path, item.field_path, item.reason))
    return accepted, rejections


def build_index_entries(records: Iterable[PageRecord], logical_time: int) -> tuple[list[IndexEntry], list[Rejection]]:
    selected, rejections = select_visible(records, logical_time)
    entries = [IndexEntry(position=position, page=page) for position, page in enumerate(selected)]
    return entries, rejections


def snapshot_digest(entries: Iterable[IndexEntry]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        payload = {
            "position": entry.position,
            "index_key": entry.page.index_key,
            "object_id": entry.page.object_id,
            "version": entry.page.version,
            "shard": entry.page.shard,
        }
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()
