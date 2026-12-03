"""Business operations for building, traversing and reconciling snapshots."""

from __future__ import annotations

import json
import uuid
from typing import Any

from .cursor import decode_token, sign_payload, token_hash
from .database import CatalogDB, StoredEntry
from .errors import CursorError, InputError, RebuildRequired
from .model import (
    Scope,
    build_index_entries,
)
from .source import CatalogSource, SnapshotSpec


class CatalogService:
    def __init__(self, db: CatalogDB, source: CatalogSource):
        self.db = db
        self.source = source

    # ------------------------------------------------------------------
    # Build and publish
    # ------------------------------------------------------------------
    def build_base(self) -> dict[str, Any]:
        base = self.source.base
        records = self.source.base_records()
        entries, select_rejections = build_index_entries(records.records, base.logical_time)
        rejections = records.rejections + select_rejections
        generation = self.db.next_generation()
        snapshot = self.db.create_snapshot(
            snapshot_id=base.snapshot_id,
            parent_snapshot_id=None,
            logical_time=base.logical_time,
            entries=entries,
            rejections=rejections,
            index_generation=generation,
            source_pages_path=str(self.source.pages_path),
            source_events_path=str(self.source.events_path),
            object_store_path=str(self.source.object_store_path),
        )
        return {
            "ok": True,
            "snapshot": self._snapshot_public(snapshot),
            "entries": len(entries),
            "rejected_count": len(rejections),
            "rejected": [item.public() for item in rejections],
        }

    def publish(self, target_snapshot: str) -> dict[str, Any]:
        chain = self.source.event_chain_through(target_snapshot)
        created: list[dict[str, Any]] = []
        skipped: list[str] = []
        for spec in chain:
            if self.db.snapshot(spec.snapshot_id) is not None:
                skipped.append(spec.snapshot_id)
                continue
            parent = self.source.parent_snapshot_id(spec.snapshot_id)
            if parent is not None and self.db.snapshot(parent) is None:
                raise InputError(
                    "parent snapshot has not been published",
                    {"snapshot_id": spec.snapshot_id, "parent_snapshot": parent},
                )
            created.append(self.publish_one(spec))
        if not created and target_snapshot not in skipped:
            raise InputError("target snapshot could not be published", {"snapshot_id": target_snapshot})
        current = self.db.current_snapshot()
        return {
            "ok": True,
            "target_snapshot": target_snapshot,
            "created": created,
            "skipped_existing": skipped,
            "current_snapshot": current,
        }

    def publish_one(self, spec: SnapshotSpec) -> dict[str, Any]:
        records = self.source.records_through(spec.snapshot_id)
        entries, select_rejections = build_index_entries(records.records, spec.logical_time)
        rejections = records.rejections + select_rejections
        generation = self.db.next_generation()
        snapshot = self.db.create_snapshot(
            snapshot_id=spec.snapshot_id,
            parent_snapshot_id=self.source.parent_snapshot_id(spec.snapshot_id),
            logical_time=spec.logical_time,
            entries=entries,
            rejections=rejections,
            index_generation=generation,
            source_pages_path=str(self.source.pages_path),
            source_events_path=str(self.source.events_path),
            object_store_path=str(self.source.object_store_path),
        )
        return {
            "snapshot": self._snapshot_public(snapshot),
            "entries": len(entries),
            "rejected_count": len(rejections),
            "rejected": [item.public() for item in rejections],
        }

    def _snapshot_public(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        return {
            "snapshot_id": snapshot["snapshot_id"],
            "parent_snapshot_id": snapshot["parent_snapshot_id"],
            "logical_time": snapshot["logical_time"],
            "entry_count": snapshot["entry_count"],
            "digest": snapshot["digest"],
            "index_generation": snapshot["index_generation"],
            "created_at": snapshot["created_at"],
        }

    # ------------------------------------------------------------------
    # Traversal
    # ------------------------------------------------------------------
    def page(
        self,
        *,
        snapshot_id: str | None,
        prefix: str | None,
        page_size: int | None,
        cursor_token: str | None = None,
        existing_session_id: str | None = None,
    ) -> dict[str, Any]:
        if page_size is not None:
            self._validate_page_size(page_size)

        if cursor_token is not None:
            return self._continue_with_cursor(
                cursor_token=cursor_token,
                requested_snapshot=snapshot_id,
                requested_prefix=prefix,
                requested_page_size=page_size,
            )

        snapshot_id = snapshot_id or self.db.current_snapshot()
        if snapshot_id is None:
            raise InputError("no current snapshot; build the catalog first")
        snapshot = self.db.require_snapshot(snapshot_id)
        try:
            scope = Scope.parse(prefix)
        except ValueError as exc:
            raise InputError(str(exc), {"prefix": prefix}) from exc
        if page_size is None:
            raise InputError("page_size is required for the first page")
        self._validate_page_size(page_size)
        return self._emit_page(
            snapshot=snapshot,
            scope=scope,
            page_size=page_size,
            after_position=None,
            cursor_row=None,
            session_id=existing_session_id,
        )

    def _continue_with_cursor(
        self,
        *,
        cursor_token: str,
        requested_snapshot: str | None,
        requested_prefix: str | None,
        requested_page_size: int | None,
    ) -> dict[str, Any]:
        secret = self.db.cursor_secret()
        payload = decode_token(cursor_token, secret)
        cursor_digest = token_hash(cursor_token)
        cursor_row = self.db.cursor_by_hash(cursor_digest)
        if cursor_row is None:
            raise CursorError("cursor was not issued by this catalog", {"reason": "unknown_cursor"})
        if str(payload["cid"]) != str(cursor_row["cursor_id"]):
            raise CursorError("cursor identifier payload is inconsistent")
        if cursor_row["status"] != "active":
            raise CursorError(
                "cursor has already been consumed",
                {"reason": "cursor_not_active", "status": cursor_row["status"]},
            )
        snapshot_id = str(payload["sid"])
        session_id = str(payload["sess"])
        if requested_snapshot is not None and requested_snapshot != snapshot_id:
            raise CursorError(
                "cursor snapshot does not match the requested snapshot",
                {"cursor_snapshot": snapshot_id, "requested_snapshot": requested_snapshot},
            )
        if cursor_row["snapshot_id"] != snapshot_id:
            raise CursorError("cursor snapshot binding is inconsistent")
        try:
            snapshot = self.db.require_snapshot(snapshot_id)
        except InputError as exc:
            raise CursorError(
                "cursor snapshot no longer exists",
                {"reason": "cursor_snapshot_missing", "snapshot_id": snapshot_id},
            ) from exc
        try:
            session = self.db.require_session(session_id)
        except InputError as exc:
            raise CursorError(
                "cursor session no longer exists",
                {"reason": "cursor_session_missing", "session_id": session_id},
            ) from exc
        if session["snapshot_id"] != snapshot_id:
            raise CursorError("cursor session and snapshot bindings differ")
        if session["status"] != "active":
            raise CursorError(
                "session is not active",
                {"reason": "session_not_active", "status": session["status"]},
            )
        if session["current_cursor_id"] != cursor_row["cursor_id"]:
            raise CursorError(
                "cursor is no longer the active cursor for this session",
                {"reason": "cursor_skipped_or_replayed"},
            )
        cursor_page_size = int(payload["ps"])
        if cursor_page_size != int(cursor_row["page_size"]):
            raise CursorError("cursor page size binding is inconsistent")
        if cursor_page_size != int(session["page_size"]):
            raise CursorError(
                "cursor page size differs from the persisted session",
                {"cursor_page_size": cursor_page_size, "session_page_size": session["page_size"]},
            )
        if requested_page_size is not None and requested_page_size != cursor_page_size:
            raise CursorError(
                "page_size differs from the page size bound into the cursor",
                {"cursor_page_size": cursor_page_size, "requested_page_size": requested_page_size},
            )
        self._validate_page_size(cursor_page_size)
        try:
            cursor_scope = self._scope_from_cursor(payload, cursor_row)
        except ValueError as exc:
            raise CursorError(str(exc), {"reason": "invalid_cursor_scope"}) from exc
        if requested_prefix is not None:
            try:
                requested_scope = Scope.parse(requested_prefix)
            except ValueError as exc:
                raise InputError(str(exc), {"prefix": requested_prefix}) from exc
            if requested_scope.digest != cursor_scope.digest:
                raise CursorError(
                    "cursor scope does not match the requested prefix",
                    {"reason": "scope_mismatch"},
                )
        if int(payload["p"]) != int(cursor_row["after_position"]):
            raise CursorError("cursor position payload is inconsistent")
        if str(payload["k"]) != str(cursor_row["after_key"]):
            raise CursorError("cursor key payload is inconsistent")
        last_entry = self.db.get_entry(snapshot_id, int(cursor_row["after_position"]))
        if last_entry is None or last_entry.index_key != cursor_row["after_key"]:
            raise CursorError(
                "cursor does not point at an existing entry in its snapshot",
                {"reason": "cursor_position_missing"},
            )
        return self._emit_page(
            snapshot=snapshot,
            scope=cursor_scope,
            page_size=cursor_page_size,
            after_position=int(cursor_row["after_position"]),
            cursor_row=cursor_row,
            session_id=session_id,
        )

    def _scope_from_cursor(self, payload: dict[str, Any], cursor_row: dict[str, Any]) -> Scope:
        scope_digest = str(payload["sc"])
        if scope_digest != cursor_row["scope_digest"]:
            raise ValueError("cursor scope digest is inconsistent")
        session = self.db.require_session(str(payload["sess"]))
        scope_json = json.loads(session["scope_json"])
        if not isinstance(scope_json, list) or len(scope_json) != 3:
            raise ValueError("session scope is invalid")
        prefix = str(session["scope_prefix"])
        scope = Scope.parse(prefix)
        if scope.digest != scope_digest:
            raise ValueError("session scope digest is inconsistent")
        return scope

    def _emit_page(
        self,
        *,
        snapshot: dict[str, Any],
        scope: Scope,
        page_size: int,
        after_position: int | None,
        cursor_row: dict[str, Any] | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        snapshot_id = str(snapshot["snapshot_id"])
        entries = self.db.list_entries(
            snapshot_id,
            scope,
            after_position=after_position,
            limit=page_size + 1,
        )
        has_more = len(entries) > page_size
        page_entries = entries[:page_size]
        completed = not has_more
        operation_id = str(uuid.uuid4())
        items, hits, misses, reads, payloads = self._resolve_entries(
            snapshot_id,
            page_entries,
            operation_id=operation_id,
            session_id=session_id,
        )

        if session_id is None:
            session_id = self.db.create_session(
                snapshot_id=snapshot_id,
                scope=scope,
                page_size=page_size,
                index_generation=int(snapshot["index_generation"]),
                snapshot_digest_value=str(snapshot["digest"]),
            )

        new_cursor_id: str | None = None
        new_cursor_token: str | None = None
        new_cursor_hash: str | None = None
        new_after_position: int | None = None
        new_after_key: str | None = None
        if has_more and page_entries:
            last = page_entries[-1]
            new_after_position = last.position
            new_after_key = last.index_key
            new_cursor_id = str(uuid.uuid4())
            payload = {
                "v": 1,
                "sid": snapshot_id,
                "cid": new_cursor_id,
                "sess": session_id,
                "p": new_after_position,
                "k": new_after_key,
                "ps": page_size,
                "sc": scope.digest,
            }
            new_cursor_token = sign_payload(payload, self.db.cursor_secret())
            new_cursor_hash = token_hash(new_cursor_token)

        from_position = page_entries[0].position if page_entries else None
        committed = self.db.commit_page(
            operation_id=operation_id,
            session_id=session_id,
            snapshot_id=snapshot_id,
            scope=scope,
            page_size=page_size,
            from_position=from_position,
            items=items,
            new_cursor_id=new_cursor_id,
            new_cursor_token=new_cursor_token,
            new_cursor_hash=new_cursor_hash,
            after_position=new_after_position,
            after_key=new_after_key,
            completed=completed,
            cache_hits=hits,
            cache_misses=misses,
            source_reads=reads,
            cache_payloads=payloads,
            expected_old_cursor_id=str(cursor_row["cursor_id"]) if cursor_row is not None else None,
        )
        stats = self.db.stats(operation_id)
        return {
            "ok": True,
            "snapshot": self._snapshot_public(snapshot),
            "scope": scope.public(),
            "session_id": session_id,
            "page_no": committed["page_no"],
            "page_size": page_size,
            "items": items,
            "item_count": len(items),
            "has_more": has_more,
            "next_cursor": new_cursor_token,
            "status": committed["status"],
            "operation_id": operation_id,
            "stats": stats,
            "session_stats": self.db.session_stats(session_id),
        }

    def _resolve_entries(
        self,
        snapshot_id: str,
        entries: list[StoredEntry],
        *,
        operation_id: str,
        session_id: str | None,
    ) -> tuple[
        list[dict[str, Any]],
        list[tuple[str, str]],
        list[tuple[str, str]],
        list[tuple[str, str, str, int]],
        list[tuple[str, str, str, int, str]],
    ]:
        items: list[dict[str, Any]] = []
        hits: list[tuple[str, str]] = []
        misses: list[tuple[str, str]] = []
        reads: list[tuple[str, str, str, int]] = []
        payloads: list[tuple[str, str, str, int, str]] = []
        for entry in entries:
            cached = self.db.cache_lookup(snapshot_id, entry.index_key)
            if cached is not None:
                hits.append((entry.branch, entry.index_key))
                payload = cached["payload"]
            else:
                misses.append((entry.branch, entry.index_key))
                payload = self.source.fetch_object(entry.shard, entry.object_id, entry.version)
                reads.append((entry.branch, entry.shard, entry.object_id, entry.version))
                payloads.append(
                    (
                        snapshot_id,
                        entry.index_key,
                        entry.object_id,
                        entry.version,
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    )
                )
            item = entry.public()
            item["object"] = payload
            items.append(item)
        return items, hits, misses, reads, payloads

    @staticmethod
    def _validate_page_size(page_size: int) -> None:
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size <= 0:
            raise InputError("page_size must be a positive integer", {"page_size": page_size})
        if page_size > 1000:
            raise InputError("page_size must not exceed 1000", {"page_size": page_size})

    def scan(self, *, snapshot_id: str | None, prefix: str | None) -> dict[str, Any]:
        snapshot_id = snapshot_id or self.db.current_snapshot()
        if snapshot_id is None:
            raise InputError("no current snapshot; build the catalog first")
        snapshot = self.db.require_snapshot(snapshot_id)
        try:
            scope = Scope.parse(prefix)
        except ValueError as exc:
            raise InputError(str(exc), {"prefix": prefix}) from exc
        entries = self.db.list_entries(snapshot_id, scope)
        operation_id = str(uuid.uuid4())
        items, hits, misses, reads, payloads = self._resolve_entries(
            snapshot_id,
            entries,
            operation_id=operation_id,
            session_id=None,
        )
        self.db.commit_standalone_operation(
            operation_id=operation_id,
            snapshot_id=snapshot_id,
            cache_hits=hits,
            cache_misses=misses,
            source_reads=reads,
            cache_payloads=payloads,
        )
        return {
            "ok": True,
            "snapshot": self._snapshot_public(snapshot),
            "scope": scope.public(),
            "items": items,
            "item_count": len(items),
            "operation_id": operation_id,
            "stats": self.db.stats(operation_id),
        }

    # ------------------------------------------------------------------
    # Snapshot differences and reconciliation
    # ------------------------------------------------------------------
    def diff(
        self,
        *,
        from_snapshot: str,
        to_snapshot: str,
        prefix: str | None = None,
        cursor_token: str | None = None,
    ) -> dict[str, Any]:
        old = self.db.require_snapshot(from_snapshot)
        new = self.db.require_snapshot(to_snapshot)
        try:
            scope = Scope.parse(prefix)
        except ValueError as exc:
            raise InputError(str(exc), {"prefix": prefix}) from exc
        old_entries = self.db.list_entries(from_snapshot, scope)
        new_entries = self.db.list_entries(to_snapshot, scope)
        old_by_page = {self._page_key(entry): entry for entry in old_entries}
        new_by_page = {self._page_key(entry): entry for entry in new_entries}
        old_positions = {entry.index_key: entry.position for entry in old_entries}
        new_positions = {entry.index_key: entry.position for entry in new_entries}
        cursor_payload: dict[str, Any] | None = None
        if cursor_token is not None:
            cursor_payload = decode_token(cursor_token, self.db.cursor_secret())
            if str(cursor_payload["sid"]) != from_snapshot:
                raise CursorError(
                    "diff cursor must belong to the from_snapshot",
                    {"cursor_snapshot": cursor_payload["sid"], "from_snapshot": from_snapshot},
                )
        cursor_key = str(cursor_payload["k"]) if cursor_payload is not None else None
        cursor_scope_digest = str(cursor_payload["sc"]) if cursor_payload is not None else None

        differences: list[dict[str, Any]] = []
        for key in sorted(set(old_by_page) | set(new_by_page)):
            old_entry = old_by_page.get(key)
            new_entry = new_by_page.get(key)
            if old_entry is None:
                item = self._diff_item("added_page", None, new_entry)
            elif new_entry is None:
                item = self._diff_item("removed_page", old_entry, None)
            elif (
                old_entry.object_id != new_entry.object_id
                or old_entry.version != new_entry.version
                or old_entry.shard != new_entry.shard
            ):
                item = self._diff_item("version_replaced", old_entry, new_entry)
            else:
                continue
            item["affected"] = True
            item["after_cursor"] = self._is_after_cursor(
                item,
                cursor_key=cursor_key,
                cursor_scope_digest=cursor_scope_digest,
                scope=scope,
                old_positions=old_positions,
                new_positions=new_positions,
            )
            differences.append(item)

        branch_summary: dict[str, dict[str, Any]] = {}
        for item in differences:
            branch = str(item["branch"])
            summary = branch_summary.setdefault(
                branch,
                {
                    "added_pages": 0,
                    "removed_pages": 0,
                    "version_replaced": 0,
                    "affected_pages": 0,
                    "affected_after_cursor": 0,
                    "lineages": {},
                },
            )
            summary["affected_pages"] += 1
            if item["type"] == "added_page":
                summary["added_pages"] += 1
            elif item["type"] == "removed_page":
                summary["removed_pages"] += 1
            else:
                summary["version_replaced"] += 1
            if item["after_cursor"]:
                summary["affected_after_cursor"] += 1
            lineage = str(item["lineage"])
            summary["lineages"].setdefault(lineage, 0)
            summary["lineages"][lineage] += 1
        for summary in branch_summary.values():
            summary["lineages"] = dict(sorted(summary["lineages"].items()))
        return {
            "ok": True,
            "from_snapshot": self._snapshot_public(old),
            "to_snapshot": self._snapshot_public(new),
            "scope": scope.public(),
            "branch_diff": dict(sorted(branch_summary.items())),
            "affected_branches": sorted(branch_summary),
            "affected_page_count": len(differences),
            "differences": differences,
            "cursor_marker": {
                "used": cursor_payload is not None,
                "after_key": cursor_key,
            },
        }

    def _diff_item(
        self,
        kind: str,
        old_entry: StoredEntry | None,
        new_entry: StoredEntry | None,
    ) -> dict[str, Any]:
        entry = new_entry or old_entry
        assert entry is not None
        return {
            "type": kind,
            "branch": entry.branch,
            "lineage": entry.lineage,
            "page_id": entry.page_id,
            "index_key": entry.index_key,
            "old": None if old_entry is None else old_entry.public(),
            "new": None if new_entry is None else new_entry.public(),
        }

    def _is_after_cursor(
        self,
        item: dict[str, Any],
        *,
        cursor_key: str | None,
        cursor_scope_digest: str | None,
        scope: Scope,
        old_positions: dict[str, int],
        new_positions: dict[str, int],
    ) -> bool:
        if cursor_key is None:
            return False
        if cursor_scope_digest is not None and cursor_scope_digest != scope.digest:
            return False
        cursor_old_position = old_positions.get(cursor_key)
        if cursor_old_position is None:
            return False
        new_cursor_position = new_positions.get(cursor_key)
        if new_cursor_position is None:
            new_item = item.get("new")
            if new_item is None:
                old_item = item.get("old")
                return old_item is not None and int(old_item["position"]) > cursor_old_position
            return str(item["index_key"]) > cursor_key
        new_item = item.get("new")
        if new_item is None:
            return False
        return int(new_item["position"]) > new_cursor_position

    @staticmethod
    def _page_key(entry: StoredEntry) -> tuple[str, str, str]:
        return (entry.branch, entry.lineage, entry.page_id)

    def reconcile(
        self,
        *,
        snapshot_id: str | None,
        prefix: str | None = None,
    ) -> dict[str, Any]:
        snapshot_id = snapshot_id or self.db.current_snapshot()
        if snapshot_id is None:
            raise InputError("no current snapshot; build the catalog first")
        snapshot = self.db.require_snapshot(snapshot_id)
        try:
            scope = Scope.parse(prefix)
        except ValueError as exc:
            raise InputError(str(exc), {"prefix": prefix}) from exc
        branch_filter = scope.branch
        expected_records, direct_rejections = self.source.expected_entries(
            snapshot_id,
            branch=branch_filter,
        )
        expected_records = [record for record in expected_records if scope.matches(record)]
        indexed_entries = self.db.list_entries(snapshot_id, scope)

        def expected_identity(record: Any) -> tuple[str, str, str, str, int]:
            return (
                record.branch,
                record.lineage,
                record.page_id,
                record.object_id,
                record.version,
            )

        def indexed_identity(entry: StoredEntry) -> tuple[str, str, str, str, int]:
            return (
                entry.branch,
                entry.lineage,
                entry.page_id,
                entry.object_id,
                entry.version,
            )

        expected_map = {expected_identity(record): record for record in expected_records}
        indexed_map = {indexed_identity(entry): entry for entry in indexed_entries}
        missing_keys = sorted(set(expected_map) - set(indexed_map))
        stale_keys = sorted(set(indexed_map) - set(expected_map))
        differences: list[dict[str, Any]] = []
        for key in missing_keys:
            record = expected_map[key]
            differences.append(
                {
                    "type": "INDEX_MISSING_PAGE",
                    "branch": record.branch,
                    "lineage": record.lineage,
                    "page_id": record.page_id,
                    "object_id": record.object_id,
                    "version": record.version,
                    "index_key": record.index_key,
                }
            )
        for key in stale_keys:
            entry = indexed_map[key]
            differences.append(
                {
                    "type": "INDEX_STALE_PAGE",
                    "branch": entry.branch,
                    "lineage": entry.lineage,
                    "page_id": entry.page_id,
                    "object_id": entry.object_id,
                    "version": entry.version,
                    "index_key": entry.index_key,
                }
            )
        affected: dict[str, dict[str, list[str]]] = {}
        for item in differences:
            branch_map = affected.setdefault(str(item["branch"]), {"lineages": []})
            lineage = str(item["lineage"])
            if lineage not in branch_map["lineages"]:
                branch_map["lineages"].append(lineage)
        for branch_map in affected.values():
            branch_map["lineages"] = sorted(branch_map["lineages"])
        return {
            "ok": True,
            "snapshot": self._snapshot_public(snapshot),
            "scope": scope.public(),
            "version_consistent": not differences,
            "conclusion": "CONSISTENT" if not differences else "INCONSISTENT",
            "expected_count": len(expected_records),
            "indexed_count": len(indexed_entries),
            "difference_count": len(differences),
            "categories": {
                "INDEX_MISSING_PAGE": len(missing_keys),
                "INDEX_STALE_PAGE": len(stale_keys),
            },
            "affected": dict(sorted(affected.items())),
            "differences": differences,
            "direct_source_rejections": [item.public() for item in direct_rejections],
        }

    # ------------------------------------------------------------------
    # Recovery
    # ------------------------------------------------------------------
    def resume(
        self,
        *,
        session_id: str,
        check_full_integrity: bool = True,
    ) -> dict[str, Any]:
        session = self.db.require_session(session_id)
        if session["status"] == "completed":
            return {
                "ok": True,
                "resumed": True,
                "completed": True,
                "session_id": session_id,
                "page_no": session["page_no"],
                "seen_count": session["seen_count"],
                "message": "session already completed",
            }
        if session["status"] == "rebuild_required":
            raise RebuildRequired(
                "session is marked rebuild_required; start a fresh traversal",
                {"session_id": session_id},
            )
        snapshot_id = str(session["snapshot_id"])
        snapshot = self.db.require_snapshot(snapshot_id)
        rebuild_info = self._ensure_session_snapshot(session, full_integrity=check_full_integrity)
        session = self.db.require_session(session_id)
        snapshot = self.db.require_snapshot(snapshot_id)
        if session["current_cursor_id"] is not None:
            cursor_row = self.db.cursor(str(session["current_cursor_id"]))
            if cursor_row is None:
                raise InputError(
                    "active session cursor is missing",
                    {"session_id": session_id, "cursor_id": session["current_cursor_id"]},
                )
            result = self._continue_with_cursor(
                cursor_token=str(cursor_row["token"]),
                requested_snapshot=snapshot_id,
                requested_prefix=None,
                requested_page_size=None,
            )
        else:
            if int(session["page_no"]) > 0 and int(session["seen_count"]) > 0:
                raise RebuildRequired(
                    "active session has committed pages but no resumable cursor",
                    {
                        "session_id": session_id,
                        "page_no": session["page_no"],
                        "seen_count": session["seen_count"],
                    },
                )
            scope = Scope.parse(str(session["scope_prefix"]))
            result = self._emit_page(
                snapshot=snapshot,
                scope=scope,
                page_size=int(session["page_size"]),
                after_position=None,
                cursor_row=None,
                session_id=session_id,
            )
        result["resumed"] = True
        result["rebuild"] = rebuild_info
        return result

    def _ensure_session_snapshot(self, session: dict[str, Any], *, full_integrity: bool) -> dict[str, Any] | None:
        snapshot_id = str(session["snapshot_id"])
        snapshot = self.db.require_snapshot(snapshot_id)
        reasons: list[str] = []
        if int(session["index_generation"]) != int(snapshot["index_generation"]):
            reasons.append(
                f"index_generation mismatch: session={session['index_generation']} snapshot={snapshot['index_generation']}"
            )
        if str(session["snapshot_digest"]) != str(snapshot["digest"]):
            reasons.append("session snapshot_digest does not match snapshot metadata")
        if full_integrity:
            valid, stored, computed = self.db.validate_snapshot_integrity(snapshot_id)
            if not valid:
                reasons.append(
                    f"snapshot digest mismatch: stored={stored} computed={computed}"
                )
        if not reasons:
            return None
        reason = "; ".join(reasons)
        try:
            records = self.source.records_through(snapshot_id)
            logical_time = self.source.snapshot_logical_time(snapshot_id)
        except InputError as exc:
            raise RebuildRequired(
                "persisted snapshot version mismatch and source cannot rebuild it",
                {"snapshot_id": snapshot_id, "reason": reason, "source_error": str(exc)},
            ) from exc
        entries, select_rejections = build_index_entries(records.records, logical_time)
        rejections = records.rejections + select_rejections
        generation = self.db.next_generation()
        old_digest, new_digest = self.db.replace_snapshot(
            snapshot_id=snapshot_id,
            entries=entries,
            rejections=rejections,
            index_generation=generation,
            reason=reason,
        )
        if new_digest != str(session["snapshot_digest"]):
            rebuild_reason = (
                f"{reason}; rebuilt digest {new_digest} differs from session snapshot digest "
                f"{session['snapshot_digest']}; cursor cannot be safely reused"
            )
            self.db.mark_session_rebuild_required(str(session["session_id"]), rebuild_reason)
            raise RebuildRequired(
                "snapshot was rebuilt but its contents no longer match the persisted cursor",
                {
                    "snapshot_id": snapshot_id,
                    "reason": reason,
                    "old_digest": old_digest,
                    "new_digest": new_digest,
                    "session_snapshot_digest": session["snapshot_digest"],
                },
            )
        self.db.finish_rebuild_for_session(
            session_id=str(session["session_id"]),
            snapshot_digest_value=new_digest,
            index_generation=generation,
        )
        return {
            "rebuilt": True,
            "reason": reason,
            "old_digest": old_digest,
            "new_digest": new_digest,
            "index_generation": generation,
        }

    def status(self) -> dict[str, Any]:
        snapshots = []
        for snapshot_id in self.db.snapshot_ids():
            snapshots.append(self._snapshot_public(self.db.require_snapshot(snapshot_id)))
        return {
            "ok": True,
            "database": str(self.db.path),
            "current_snapshot": self.db.current_snapshot(),
            "snapshots": snapshots,
            "sessions": [
                {
                    "session_id": row["session_id"],
                    "snapshot_id": row["snapshot_id"],
                    "scope_prefix": row["scope_prefix"],
                    "page_size": row["page_size"],
                    "status": row["status"],
                    "page_no": row["page_no"],
                    "seen_count": row["seen_count"],
                    "current_cursor_id": row["current_cursor_id"],
                }
                for row in self.db.sessions()
            ],
            "cache": self.db.cache_status(),
            "rebuilds": self.db.rebuild_logs(),
        }
