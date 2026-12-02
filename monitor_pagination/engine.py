"""Snapshot visibility resolution and stable-key pagination."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import BusinessError, bad_request
from .models import (
    EventRecord,
    EventResolution,
    ResolvedRow,
    SortKey,
    VersionAssessment,
    VersionRecord,
)
from .storage import SCHEMA


MAX_PAGE_SIZE = 100


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


@dataclass
class SessionState:
    session_id: str
    station_id: str
    accepted_pages: int = 0
    last_snapshot_tick: int | None = None
    scan_key: SortKey | None = None
    last_output_key: SortKey | None = None
    last_request_id: str | None = None
    request_ids: list[str] = field(default_factory=list)
    emitted: set[tuple[str, int]] = field(default_factory=set)
    emitted_order: list[tuple[str, int]] = field(default_factory=list)
    pages: list[dict[str, Any]] = field(default_factory=list)


class PaginationEngine:
    """Resolve immutable-ish version chains against per-page logical snapshots."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(self.db_path)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        self.events = self._load_events()
        self.versions_by_event = self._load_versions()
        self.station_ids = {event.station_id for event in self.events.values()}

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "PaginationEngine":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_events(self) -> dict[str, EventRecord]:
        rows = self.connection.execute("SELECT * FROM events ORDER BY event_id").fetchall()
        result: dict[str, EventRecord] = {}
        for row in rows:
            event = EventRecord(
                event_id=row["event_id"],
                station_id=row["station_id"],
                pollutant=row["pollutant"],
                sampled_at=row["sampled_at"],
                concentration=float(row["concentration"]),
                validation_status=row["validation_status"],
                commit_tick=int(row["commit_tick"]),
                committed=bool(row["committed"]),
            )
            result[event.event_id] = event
        return result

    def _load_versions(self) -> dict[str, list[VersionRecord]]:
        rows = self.connection.execute(
            """
            SELECT event_id, version_no, kind, commit_tick, committed,
                   target_version, source_id, reason, payload_json
            FROM row_versions
            ORDER BY event_id, version_no
            """
        ).fetchall()
        result: dict[str, list[VersionRecord]] = {}
        for row in rows:
            record = VersionRecord(
                event_id=row["event_id"],
                version_no=int(row["version_no"]),
                kind=row["kind"],
                commit_tick=int(row["commit_tick"]),
                committed=bool(row["committed"]),
                target_version=(
                    None if row["target_version"] is None else int(row["target_version"])
                ),
                source_id=row["source_id"],
                reason=row["reason"],
                payload=json.loads(row["payload_json"]),
            )
            result.setdefault(record.event_id, []).append(record)
        for chain in result.values():
            chain.sort(key=lambda version: version.version_no)
        return result

    def resolve_snapshot(
        self,
        snapshot_tick: int,
        *,
        station_id: str | None = None,
    ) -> list[EventResolution]:
        """Resolve every event's effective version at one logical snapshot."""

        resolutions: list[EventResolution] = []
        for event in self.events.values():
            if station_id is not None and event.station_id != station_id:
                continue
            chain = self.versions_by_event.get(event.event_id, [])

            applicable_revokes: dict[int, list[VersionRecord]] = {}
            for version in chain:
                if (
                    version.kind == "revoke"
                    and version.committed
                    and version.commit_tick <= snapshot_tick
                    and version.target_version is not None
                ):
                    applicable_revokes.setdefault(version.target_version, []).append(version)

            potential: list[VersionRecord] = []
            preliminary: dict[int, tuple[str, str]] = {}
            for version in chain:
                if version.kind == "revoke":
                    if not version.committed:
                        preliminary[version.version_no] = (
                            "CONTROL_UNCOMMITTED",
                            "撤销操作尚未提交，不参与快照裁决",
                        )
                    elif version.commit_tick > snapshot_tick:
                        preliminary[version.version_no] = (
                            "CONTROL_AFTER_SNAPSHOT",
                            (
                                f"撤销操作提交时刻 {version.commit_tick} 晚于"
                                f"快照 {snapshot_tick}"
                            ),
                        )
                    else:
                        preliminary[version.version_no] = (
                            "CONTROL_COMMITTED",
                            (
                                f"已提交撤销操作，否决版本 {version.target_version}"
                            ),
                        )
                    continue

                if not version.committed:
                    preliminary[version.version_no] = (
                        "UNCOMMITTED",
                        "版本尚未提交，不可见",
                    )
                elif version.commit_tick > snapshot_tick:
                    preliminary[version.version_no] = (
                        "AFTER_SNAPSHOT",
                        (
                            f"版本提交时刻 {version.commit_tick} 晚于"
                            f"快照 {snapshot_tick}"
                        ),
                    )
                elif version.version_no in applicable_revokes:
                    revoke_versions = applicable_revokes[version.version_no]
                    source_ids = ", ".join(
                        sorted(
                            f"{revoke.source_id}(v{revoke.version_no})"
                            for revoke in revoke_versions
                        )
                    )
                    preliminary[version.version_no] = (
                        "REVOKED_BY_VERSION",
                        f"被撤销操作 {source_ids} 否决，按版本号回退",
                    )
                else:
                    potential.append(version)

            active = max(potential, key=lambda version: version.version_no) if potential else None
            assessments: list[VersionAssessment] = []
            for version in chain:
                if version.version_no == (active.version_no if active else -1):
                    visible = True
                    reason_code = "VISIBLE_AT_SNAPSHOT"
                    reason = (
                        f"版本提交时刻 {version.commit_tick} 不晚于快照"
                        f" {snapshot_tick}，且未被撤销或取代"
                    )
                elif version.kind != "revoke" and version.version_no in preliminary:
                    visible = False
                    reason_code, reason = preliminary[version.version_no]
                elif version.kind != "revoke" and active is not None:
                    visible = False
                    reason_code = "SUPERSEDED_BY_VERSION"
                    reason = f"被更高版本 v{active.version_no} 取代"
                else:
                    visible = False
                    reason_code, reason = preliminary.get(
                        version.version_no,
                        ("CONTROL_UNCOMMITTED", "控制操作不参与数据版本输出"),
                    )
                assessments.append(
                    VersionAssessment(
                        version_no=version.version_no,
                        kind=version.kind,
                        commit_tick=version.commit_tick,
                        committed=version.committed,
                        target_version=version.target_version,
                        source_id=version.source_id,
                        visible=visible,
                        reason_code=reason_code,
                        reason=reason,
                        payload=version.payload,
                    )
                )

            visible_row: ResolvedRow | None = None
            if active is not None:
                payload = active.payload
                concentration = payload.get("concentration", event.concentration)
                validation_status = payload.get(
                    "validation_status", event.validation_status
                )
                visible_row = ResolvedRow(
                    event_id=event.event_id,
                    station_id=event.station_id,
                    pollutant=event.pollutant,
                    sampled_at=event.sampled_at,
                    concentration=float(concentration),
                    validation_status=str(validation_status),
                    version_no=active.version_no,
                    commit_tick=active.commit_tick,
                    sort_key=SortKey(
                        sampled_at=event.sampled_at,
                        version_no=active.version_no,
                        event_id=event.event_id,
                    ),
                    assessments=tuple(assessments),
                )
            resolutions.append(
                EventResolution(
                    event_id=event.event_id,
                    station_id=event.station_id,
                    pollutant=event.pollutant,
                    sampled_at=event.sampled_at,
                    commit_tick=event.commit_tick,
                    assessments=tuple(assessments),
                    visible_row=visible_row,
                )
            )
        resolutions.sort(key=lambda item: item.event_id)
        return resolutions

    def visible_rows(
        self, snapshot_tick: int, *, station_id: str
    ) -> list[ResolvedRow]:
        rows = [
            resolution.visible_row
            for resolution in self.resolve_snapshot(snapshot_tick, station_id=station_id)
            if resolution.visible_row is not None
        ]
        return sorted(rows, key=lambda row: row.sort_key)

    def version_structures(
        self, snapshot_tick: int, *, station_id: str | None = None
    ) -> list[dict[str, Any]]:
        structures: list[dict[str, Any]] = []
        for resolution in self.resolve_snapshot(snapshot_tick, station_id=station_id):
            versions = [
                assessment.as_dict(snapshot_tick)
                for assessment in resolution.assessments
            ]
            rejected = [
                {
                    "version_no": assessment.version_no,
                    "reason_code": assessment.reason_code,
                    "reason": assessment.reason,
                }
                for assessment in resolution.assessments
                if assessment.kind != "revoke" and not assessment.visible
            ]
            structures.append(
                {
                    "event_id": resolution.event_id,
                    "station_id": resolution.station_id,
                    "pollutant": resolution.pollutant,
                    "sampled_at": resolution.sampled_at,
                    "baseline_commit_tick": resolution.commit_tick,
                    "snapshot_tick": snapshot_tick,
                    "visible_version": (
                        None
                        if resolution.visible_row is None
                        else resolution.visible_row.version_no
                    ),
                    "versions": versions,
                    "rejected_versions": rejected,
                }
            )
        return structures

    def _validate_request(
        self,
        request: dict[str, Any],
        *,
        request_index: int,
        line_no: int | None,
        sessions: dict[str, SessionState],
    ) -> tuple[
        SessionState | None,
        str,
        str,
        str,
        int,
        int,
        int,
        dict[str, Any],
        int | None,
    ]:
        request_id_value = request.get("request_id")
        request_id = request_id_value if isinstance(request_id_value, str) else None
        session_value = request.get("session_id")
        session_id = session_value if isinstance(session_value, str) else None

        def reject(message: str, field: str, state: SessionState | None = None) -> None:
            raise bad_request(
                message,
                request_id=request_id,
                request_index=request_index,
                line_no=line_no,
                field=field,
                previous_request_id=None if state is None else state.last_request_id,
            )

        if request_id is None or not request_id:
            reject("request_id 必须是非空字符串", "request_id")
        if session_id is None or not session_id:
            reject("session_id 必须是非空字符串", "session_id")

        state = sessions.get(session_id)  # type: ignore[arg-type]
        if state is not None and request_id in state.request_ids:
            reject("request_id 在会话内重复", "request_id", state)

        page_no = request.get("page_no")
        if isinstance(page_no, bool) or not isinstance(page_no, int):
            reject("page_no 必须是整数", "page_no", state)
        expected_page_no = 1 if state is None else state.accepted_pages + 1
        if page_no != expected_page_no:
            reject(
                f"请求页序不单调：期望第 {expected_page_no} 页，收到第 {page_no} 页",
                "page_no",
                state,
            )

        station_id = request.get("station_id")
        if not isinstance(station_id, str) or not station_id:
            reject("station_id 必须是非空字符串", "station_id", state)
        if station_id not in self.station_ids:
            reject(f"未知站点 {station_id}", "station_id", state)
        if state is not None and station_id != state.station_id:
            reject(
                f"会话站点不可切换：原站点 {state.station_id}，收到 {station_id}",
                "station_id",
                state,
            )

        page_size = request.get("page_size")
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or page_size < 1
            or page_size > MAX_PAGE_SIZE
        ):
            reject(
                f"page_size 必须是 1 到 {MAX_PAGE_SIZE} 的整数",
                "page_size",
                state,
            )

        snapshot_tick = request.get("snapshot_tick")
        if (
            isinstance(snapshot_tick, bool)
            or not isinstance(snapshot_tick, int)
            or snapshot_tick < 0
        ):
            reject("snapshot_tick 必须是非负整数", "snapshot_tick", state)
        if state is not None and state.last_snapshot_tick is not None:
            if snapshot_tick < state.last_snapshot_tick:
                reject(
                    (
                        "逻辑快照时刻乱序："
                        f"收到 {snapshot_tick}，上一已接受页快照为"
                        f" {state.last_snapshot_tick}"
                    ),
                    "snapshot_tick",
                    state,
                )

        cursor = request.get("cursor", {"after_request_id": None, "scan_key": None})
        if not isinstance(cursor, dict):
            reject("cursor 必须是对象", "cursor", state)
        after_request_id = cursor.get("after_request_id")
        expected_after = None if state is None else state.last_request_id
        if after_request_id != expected_after:
            reject(
                (
                "游标请求序列不单调："
                f"after_request_id 应为 {expected_after!r}，"
                f"收到 {after_request_id!r}"
                ),
                "cursor.after_request_id",
                state,
            )
        scan_value = cursor.get("scan_key")
        try:
            request_scan_key = (
                None if scan_value is None else SortKey.from_mapping(scan_value)
            )
        except ValueError as exc:
            reject(f"scan_key 非法：{exc}", "cursor.scan_key", state)
        expected_scan_key = None if state is None else state.scan_key
        if request_scan_key != expected_scan_key:
            reject(
                (
                    "游标推进位置不单调："
                    f"scan_key 应为 {expected_scan_key.as_dict() if expected_scan_key else None}，"
                    f"收到 {request_scan_key.as_dict() if request_scan_key else None}"
                ),
                "cursor.scan_key",
                state,
            )

        target_row_no = request.get("target_row_no")
        if target_row_no is not None:
            if (
                isinstance(target_row_no, bool)
                or not isinstance(target_row_no, int)
                or target_row_no < 1
            ):
                reject("target_row_no 必须是正整数或省略", "target_row_no", state)
            visible_count = len(
                self.visible_rows(snapshot_tick, station_id=station_id)
            )
            if target_row_no > visible_count:
                reject(
                    (
                    "目标行号越界："
                    f"target_row_no={target_row_no}，"
                    f"快照内共 {visible_count} 行"
                    ),
                    "target_row_no",
                    state,
                )

        return (
            state,
            request_id,
            session_id,
            station_id,
            page_no,
            page_size,
            snapshot_tick,
            cursor,
            target_row_no,
        )

    def _visibility_details(
        self,
        resolutions: list[EventResolution],
        *,
        emitted_before: set[tuple[str, int]],
        emitted_this_page: set[tuple[str, int]],
        scan_key_in: SortKey | None,
        station_id: str,
        snapshot_tick: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        details: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for resolution in resolutions:
            for assessment in resolution.assessments:
                key = (resolution.event_id, assessment.version_no)
                active_key = SortKey(
                    sampled_at=resolution.sampled_at,
                    version_no=assessment.version_no,
                    event_id=resolution.event_id,
                )
                previously_emitted = key in emitted_before
                if assessment.kind == "revoke":
                    decision = "CONTROL_NOT_EMITTED"
                    decision_reason = "撤销操作是控制版本，不作为监测事件行输出"
                elif not assessment.visible:
                    decision = "SKIPPED"
                    decision_reason = assessment.reason
                elif key in emitted_this_page:
                    decision = "EMITTED"
                    decision_reason = "该版本在快照内可见，本页输出"
                elif previously_emitted:
                    decision = "ALREADY_EMITTED_SKIPPED"
                    decision_reason = "同一行版本已在先前页输出，按版本键去重"
                elif scan_key_in is not None and active_key <= scan_key_in:
                    decision = "SUPPLEMENTAL_DEFERRED"
                    decision_reason = "游标后的新可见版本超出本页容量，留待下一页补出"
                else:
                    decision = "CURSOR_DEFERRED"
                    decision_reason = "稳定排序键在本页游标之后但本页容量不足"

                detail = {
                    "event_id": resolution.event_id,
                    "station_id": station_id,
                    "sampled_at": resolution.sampled_at,
                    "version_no": assessment.version_no,
                    "kind": assessment.kind,
                    "commit_tick": assessment.commit_tick,
                    "committed": assessment.committed,
                    "target_version": assessment.target_version,
                    "source_id": assessment.source_id,
                    "snapshot_tick": snapshot_tick,
                    "visible_at_snapshot": assessment.visible,
                    "assessment_reason_code": assessment.reason_code,
                    "assessment_reason": assessment.reason,
                    "previously_emitted": previously_emitted,
                    "decision": decision,
                    "decision_reason": decision_reason,
                }
                details.append(detail)
                if decision != "EMITTED":
                    skipped.append(detail)
        return details, skipped

    def _page_process(
        self,
        state: SessionState | None,
        *,
        request_id: str,
        session_id: str,
        station_id: str,
        page_no: int,
        page_size: int,
        snapshot_tick: int,
        cursor: dict[str, Any],
        target_row_no: int | None,
        request_index: int,
        line_no: int | None,
    ) -> tuple[SessionState, dict[str, Any]]:
        if state is None:
            state = SessionState(session_id=session_id, station_id=station_id)
        resolutions = self.resolve_snapshot(snapshot_tick, station_id=station_id)
        visible_rows = [
            resolution.visible_row
            for resolution in resolutions
            if resolution.visible_row is not None
        ]
        visible_rows.sort(key=lambda row: row.sort_key)

        emitted_before = set(state.emitted)
        scan_in = state.scan_key
        supplements = [
            row
            for row in visible_rows
            if row.version_key() not in emitted_before
            and scan_in is not None
            and row.sort_key <= scan_in
        ]
        supplements.sort(key=lambda row: row.sort_key)
        normal = [
            row
            for row in visible_rows
            if row.version_key() not in emitted_before
            and (scan_in is None or row.sort_key > scan_in)
        ]
        normal.sort(key=lambda row: row.sort_key)

        selected_supplements = supplements[:page_size]
        remaining = page_size - len(selected_supplements)
        selected_normal = normal[:remaining]
        selected_rows = selected_supplements + selected_normal

        page_emitted = {row.version_key() for row in selected_rows}
        details, skipped = self._visibility_details(
            resolutions,
            emitted_before=emitted_before,
            emitted_this_page=page_emitted,
            scan_key_in=scan_in,
            station_id=station_id,
            snapshot_tick=snapshot_tick,
        )

        scan_out = scan_in
        if selected_normal:
            scan_out = selected_normal[-1].sort_key
        last_output_key = selected_rows[-1].sort_key if selected_rows else state.last_output_key

        state.emitted.update(page_emitted)
        state.emitted_order.extend(row.version_key() for row in selected_rows)
        state.accepted_pages = page_no
        state.last_snapshot_tick = snapshot_tick
        state.scan_key = scan_out
        state.last_output_key = last_output_key
        state.last_request_id = request_id
        state.request_ids.append(request_id)

        page_rows: list[dict[str, Any]] = []
        supplement_keys = {row.version_key() for row in selected_supplements}
        for row in selected_rows:
            segment = "supplemental" if row.version_key() in supplement_keys else "normal"
            row_dict = row.as_dict(snapshot_tick, decision="EMITTED")
            row_dict["page_segment"] = segment
            row_dict["visibility_basis"] = (
                "快照内新成为可见的旧排序键，越过扫描游标后补出"
                if segment == "supplemental"
                else "稳定排序键位于本页扫描游标之后"
            )
            page_rows.append(row_dict)

        emitted_after = set(state.emitted)
        has_more = any(
            row.version_key() not in emitted_after for row in visible_rows
        )

        cursor_out = {
            "after_request_id": request_id,
            "scan_key": None if scan_out is None else scan_out.as_dict(),
            "last_output_key": (
                None if last_output_key is None else last_output_key.as_dict()
            ),
            "emitted_count": len(state.emitted),
            "page_no": page_no,
            "snapshot_tick": snapshot_tick,
        }
        page = {
            "session_id": session_id,
            "station_id": station_id,
            "request_id": request_id,
            "request_index": request_index,
            "line_no": line_no,
            "page_no": page_no,
            "page_size": page_size,
            "snapshot_tick": snapshot_tick,
            "target_row_no": target_row_no,
            "cursor_in": cursor,
            "cursor_out": cursor_out,
            "cursor_advance": {
                "scan_key_in": None if scan_in is None else scan_in.as_dict(),
                "scan_key_out": None if scan_out is None else scan_out.as_dict(),
                "advanced": scan_in != scan_out,
            },
            "rows": page_rows,
            "visibility_details": details,
            "skipped_versions": skipped,
            "summary": {
                "row_count": len(page_rows),
                "supplemental_count": len(selected_supplements),
                "normal_count": len(selected_normal),
                "deferred_count": len(supplements) + len(normal) - len(selected_rows),
                "duplicate_count": 0,
                "has_more": has_more,
            },
            "has_more": has_more,
        }
        state.pages.append(page)
        self._write_page_audit(page)
        return state, page

    def _write_page_audit(self, page: dict[str, Any]) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO page_audit(
                    session_id, page_no, request_id, request_index, line_no,
                    snapshot_tick, station_id, cursor_in_json, cursor_out_json,
                    emitted_versions_json, visibility_details_json, rows_json,
                    has_more
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    page["session_id"],
                    page["page_no"],
                    page["request_id"],
                    page["request_index"],
                    page["line_no"],
                    page["snapshot_tick"],
                    page["station_id"],
                    json.dumps(page["cursor_in"], ensure_ascii=False, sort_keys=True),
                    json.dumps(page["cursor_out"], ensure_ascii=False, sort_keys=True),
                    json.dumps(
                        [
                            [row["event_id"], row["version_no"]]
                            for row in page["rows"]
                        ],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    json.dumps(
                        page["visibility_details"],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    json.dumps(page["rows"], ensure_ascii=False, sort_keys=True),
                    int(page["has_more"]),
                ),
            )

    def _write_rejected_audit(
        self,
        *,
        session_id: str | None,
        request_id: str | None,
        request_index: int,
        line_no: int | None,
        request: Any,
        error: BusinessError,
    ) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO rejected_request_audit(
                    session_id, request_id, request_index, line_no,
                    request_json, error_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    request_id,
                    request_index,
                    line_no,
                    json.dumps(request, ensure_ascii=False, sort_keys=True, default=str),
                    json.dumps(error.as_dict(), ensure_ascii=False, sort_keys=True),
                ),
            )

    def run_requests(
        self,
        request_records: Iterable[dict[str, Any]],
        *,
        output_dir: str | Path | None = None,
        seed: int | None = None,
        reset_audit: bool = True,
    ) -> dict[str, Any]:
        records = list(request_records)
        if reset_audit:
            with self.connection:
                self.connection.execute("DELETE FROM page_audit")
                self.connection.execute("DELETE FROM rejected_request_audit")

        sessions: dict[str, SessionState] = {}
        pages: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        max_snapshot = 0

        for request_index, raw in enumerate(records, start=1):
            line_no = raw.get("__line_no") if isinstance(raw, dict) else None
            try:
                if not isinstance(raw, dict):
                    raise bad_request(
                        "请求记录必须是 JSON 对象",
                        request_id=None,
                        request_index=request_index,
                        line_no=line_no,
                        field="request",
                    )
                (
                    state,
                    request_id,
                    session_id,
                    station_id,
                    page_no,
                    page_size,
                    snapshot_tick,
                    cursor,
                    target_row_no,
                ) = self._validate_request(
                    raw,
                    request_index=request_index,
                    line_no=line_no,
                    sessions=sessions,
                )
                new_state, page = self._page_process(
                    state,
                    request_id=request_id,
                    session_id=session_id,
                    station_id=station_id,
                    page_no=page_no,
                    page_size=page_size,
                    snapshot_tick=snapshot_tick,
                    cursor=cursor,
                    target_row_no=target_row_no,
                    request_index=request_index,
                    line_no=line_no,
                )
                sessions[session_id] = new_state
                pages.append(page)
                max_snapshot = max(max_snapshot, snapshot_tick)
            except BusinessError as error:
                session_id = (
                    raw.get("session_id")
                    if isinstance(raw, dict)
                    and isinstance(raw.get("session_id"), str)
                    else None
                )
                request_id = (
                    raw.get("request_id")
                    if isinstance(raw, dict)
                    and isinstance(raw.get("request_id"), str)
                    else None
                )
                error_entry = {
                    "request_index": request_index,
                    "line_no": line_no,
                    "session_id": session_id,
                    "request_id": request_id,
                    "accepted": False,
                    **error.as_dict(),
                }
                errors.append(error_entry)
                self._write_rejected_audit(
                    session_id=session_id,
                    request_id=request_id,
                    request_index=request_index,
                    line_no=line_no,
                    request=raw,
                    error=error,
                )

        session_reports: dict[str, Any] = {}
        for session_id, state in sessions.items():
            emitted_pairs = [[event_id, version_no] for event_id, version_no in state.emitted_order]
            seen: set[tuple[str, int]] = set()
            duplicates: list[list[Any]] = []
            for event_id, version_no in state.emitted_order:
                pair = (event_id, version_no)
                if pair in seen:
                    duplicates.append([event_id, version_no])
                seen.add(pair)
            final_snapshot = state.last_snapshot_tick or 0
            final_rows = self.visible_rows(final_snapshot, station_id=state.station_id)
            missing_at_final_snapshot = [
                [row.event_id, row.version_no]
                for row in final_rows
                if row.version_key() not in state.emitted
            ]
            session_reports[session_id] = {
                "station_id": state.station_id,
                "accepted_pages": state.accepted_pages,
                "last_snapshot_tick": state.last_snapshot_tick,
                "scan_key": None if state.scan_key is None else state.scan_key.as_dict(),
                "emitted_versions": emitted_pairs,
                "unique_emitted_versions": len(seen),
                "duplicate_occurrences": duplicates,
                "missing_at_final_snapshot": missing_at_final_snapshot,
                "pages": [
                    {
                        "page_no": page["page_no"],
                        "request_id": page["request_id"],
                        "snapshot_tick": page["snapshot_tick"],
                        "rows": [
                            [row["event_id"], row["version_no"]]
                            for row in page["rows"]
                        ],
                        "supplemental": [
                            [row["event_id"], row["version_no"]]
                            for row in page["rows"]
                            if row["page_segment"] == "supplemental"
                        ],
                    }
                    for page in state.pages
                ],
                "conclusion": (
                    "PASS"
                    if not duplicates and not missing_at_final_snapshot
                    else "FAIL"
                ),
            }

        result = {
            "seed": seed,
            "db_path": str(self.db_path),
            "pages": pages,
            "errors": errors,
            "sessions": session_reports,
            "version_structures": self.version_structures(max_snapshot),
            "summary": {
                "request_count": len(records),
                "accepted_pages": len(pages),
                "rejected_requests": len(errors),
                "overall": "PASS"
                if all(
                    report["conclusion"] == "PASS"
                    for report in session_reports.values()
                )
                else "FAIL",
            },
        }
        if output_dir is not None:
            output_path = Path(output_dir)
            _write_json(output_path / "pages.json", pages)
            _write_json(output_path / "errors.json", errors)
            _write_json(output_path / "version_structures.json", result["version_structures"])
            _write_json(
                output_path / "reconciliation.json",
                {
                    "seed": seed,
                    "sessions": session_reports,
                    "summary": result["summary"],
                },
            )
            _write_json(output_path / "run_result.json", result)
        return result

    def read_page_audit(
        self, session_id: str, page_no: int
    ) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT * FROM page_audit
            WHERE session_id = ? AND page_no = ?
            """,
            (session_id, page_no),
        ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "page_no": row["page_no"],
            "request_id": row["request_id"],
            "request_index": row["request_index"],
            "line_no": row["line_no"],
            "snapshot_tick": row["snapshot_tick"],
            "station_id": row["station_id"],
            "cursor_in": json.loads(row["cursor_in_json"]),
            "cursor_out": json.loads(row["cursor_out_json"]),
            "emitted_versions": json.loads(row["emitted_versions_json"]),
            "visibility_details": json.loads(row["visibility_details_json"]),
            "rows": json.loads(row["rows_json"]),
            "has_more": bool(row["has_more"]),
        }


def verify_expected_pages(
    actual_run: dict[str, Any],
    expected: dict[str, Any],
) -> dict[str, Any]:
    """Compare every page against manually derived version-key sets."""

    actual_pages = actual_run.get("pages", [])
    actual_errors = actual_run.get("errors", [])
    pages_by_session: dict[str, list[dict[str, Any]]] = {}
    for page in actual_pages:
        pages_by_session.setdefault(page["session_id"], []).append(page)

    report_sessions: dict[str, Any] = {}
    overall = True
    for session_id, session_expectation in expected.get("sessions", {}).items():
        actual_session_pages = pages_by_session.get(session_id, [])
        expected_pages = session_expectation.get("pages", [])
        comparisons: list[dict[str, Any]] = []
        expected_union: set[tuple[str, int]] = set()
        actual_union: set[tuple[str, int]] = set()
        duplicate_occurrences: list[list[Any]] = []
        seen_actual: set[tuple[str, int]] = set()

        for index, expected_page in enumerate(expected_pages):
            actual_page = (
                actual_session_pages[index]
                if index < len(actual_session_pages)
                else None
            )
            expected_keys = [
                (str(item[0]), int(item[1])) for item in expected_page.get("rows", [])
            ]
            expected_union.update(expected_keys)
            if actual_page is None:
                actual_keys: list[tuple[str, int]] = []
                request_match = False
            else:
                actual_keys = [
                    (row["event_id"], row["version_no"])
                    for row in actual_page.get("rows", [])
                ]
                request_match = actual_page["request_id"] == expected_page.get(
                    "request_id"
                )
            for key in actual_keys:
                if key in seen_actual:
                    duplicate_occurrences.append([key[0], key[1]])
                seen_actual.add(key)
                actual_union.add(key)
            missing_in_page = [
                [key[0], key[1]] for key in expected_keys if key not in actual_keys
            ]
            extra_in_page = [
                [key[0], key[1]] for key in actual_keys if key not in expected_keys
            ]
            page_pass = (
                request_match
                and actual_keys == expected_keys
                and actual_page is not None
                and actual_page.get("snapshot_tick") == expected_page.get("snapshot_tick")
            )
            overall = overall and page_pass
            comparisons.append(
                {
                    "request_id": expected_page.get("request_id"),
                    "snapshot_tick": expected_page.get("snapshot_tick"),
                    "expected_rows": [[key[0], key[1]] for key in expected_keys],
                    "actual_rows": [[key[0], key[1]] for key in actual_keys],
                    "missing_in_page": missing_in_page,
                    "extra_in_page": extra_in_page,
                    "request_and_snapshot_match": request_match,
                    "conclusion": "PASS" if page_pass else "FAIL",
                }
            )

        if len(actual_session_pages) != len(expected_pages):
            overall = False
        missing_union = [
            [key[0], key[1]] for key in expected_union if key not in actual_union
        ]
        extra_union = [
            [key[0], key[1]] for key in actual_union if key not in expected_union
        ]
        session_pass = (
            all(page["conclusion"] == "PASS" for page in comparisons)
            and not duplicate_occurrences
            and not missing_union
            and not extra_union
            and len(actual_session_pages) == len(expected_pages)
        )
        overall = overall and session_pass
        report_sessions[session_id] = {
            "page_comparisons": comparisons,
            "expected_unique_versions": len(expected_union),
            "actual_unique_versions": len(actual_union),
            "duplicate_occurrences": duplicate_occurrences,
            "missing_expected_versions": missing_union,
            "extra_actual_versions": extra_union,
            "conclusion": "PASS" if session_pass else "FAIL",
        }

    expected_errors = expected.get("expected_errors", [])
    actual_errors_by_request = {
        error.get("request_id"): error for error in actual_errors
    }
    error_checks: list[dict[str, Any]] = []
    for expected_error in expected_errors:
        request_id = expected_error.get("request_id")
        actual_error = actual_errors_by_request.get(request_id)
        actual_field = None
        if actual_error is not None:
            actual_field = (
                actual_error.get("conflict", {})
                .get("position", {})
                .get("field")
            )
        passed = (
            actual_error is not None
            and actual_error.get("error_code") == expected_error.get("error_code")
            and actual_field == expected_error.get("field")
        )
        overall = overall and passed
        error_checks.append(
            {
                "request_id": request_id,
                "expected_error_code": expected_error.get("error_code"),
                "actual_error_code": (
                    None if actual_error is None else actual_error.get("error_code")
                ),
                "expected_field": expected_error.get("field"),
                "actual_field": actual_field,
                "conclusion": "PASS" if passed else "FAIL",
            }
        )

    report = {
        "seed": expected.get("seed"),
        "overall": "PASS" if overall else "FAIL",
        "sessions": report_sessions,
        "error_checks": error_checks,
        "summary": {
            "expected_pages": sum(
                len(session.get("pages", []))
                for session in expected.get("sessions", {}).values()
            ),
            "actual_pages": len(actual_pages),
            "expected_errors": len(expected_errors),
            "actual_errors": len(actual_errors),
        },
    }
    return report
