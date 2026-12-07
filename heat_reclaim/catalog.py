"""需求 1：按会话标识 + 分片编号归一分片目录。

同一会话内同一分片编号重复上报时，以逻辑时刻最晚（同时刻以文件中靠后出现
者为准）的一次为赢家，覆盖次数 = 上报行数 - 1。输出每个会话的分片索引、
分片字节数与最后活动逻辑时刻汇总。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .io_utils import InputError
from .timeutil import canonical_shard_id, format_time, parse_time


@dataclass
class ShardRecord:
    shard_id: str
    session_id: str
    station_id: str | None
    shard_index: int
    bytes: int
    last_active_at: Any  # aware datetime
    winner_report_id: str | None
    report_count: int
    overwrite_count: int
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "shard_id": self.shard_id,
            "session_id": self.session_id,
            "station_id": self.station_id,
            "shard_index": self.shard_index,
            "bytes": self.bytes,
            "last_active_at": format_time(self.last_active_at),
            "winner_report_id": self.winner_report_id,
            "report_count": self.report_count,
            "overwrite_count": self.overwrite_count,
            "report_history": [
                {
                    "report_id": h.get("report_id"),
                    "bytes": h["bytes"],
                    "logical_time": h["logical_time"],
                }
                for h in self.history
            ],
        }


@dataclass
class SessionCatalog:
    session_id: str
    station_id: str | None
    shards: dict[str, ShardRecord]
    raw_report_count: int
    total_overwrite_count: int

    @property
    def shard_count(self) -> int:
        return len(self.shards)

    @property
    def total_bytes(self) -> int:
        return sum(shard.bytes for shard in self.shards.values())

    @property
    def last_active_at(self) -> Any:
        return max(shard.last_active_at for shard in self.shards.values())

    @property
    def first_active_at(self) -> Any:
        return min(shard.last_active_at for shard in self.shards.values())

    def ordered_shards(self) -> list[ShardRecord]:
        return sorted(
            self.shards.values(),
            key=lambda s: (s.shard_index, s.shard_id),
        )

    def to_dict(self) -> dict[str, Any]:
        ordered = self.ordered_shards()
        return {
            "session_id": self.session_id,
            "station_id": self.station_id,
            "shard_count": self.shard_count,
            "raw_report_count": self.raw_report_count,
            "total_overwrite_count": self.total_overwrite_count,
            "total_bytes": self.total_bytes,
            "first_active_at": format_time(self.first_active_at),
            "last_active_at": format_time(self.last_active_at),
            "shards": [shard.to_dict() for shard in ordered],
        }


@dataclass
class Catalog:
    sessions: dict[str, SessionCatalog]
    shards: dict[str, ShardRecord]

    def session_of(self, shard_id: str) -> SessionCatalog:
        return self.sessions[self.shards[shard_id].session_id]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "heat-reclaim/shard-catalog/v1",
            "session_count": len(self.sessions),
            "shard_count": len(self.shards),
            "total_bytes": sum(s.bytes for s in self.shards.values()),
            "sessions": [
                self.sessions[sid].to_dict()
                for sid in sorted(self.sessions)
            ],
        }


def _as_int(value: Any, field_name: str, context: str) -> int:
    if isinstance(value, bool):
        raise InputError(f"{context} 的 {field_name} 不能是布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    raise InputError(f"{context} 的 {field_name} 必须是整数，实际为 {value!r}")


def normalize_catalog(reports: list[dict[str, Any]]) -> Catalog:
    """把扁平上报行归一为终态分片目录。"""
    # group key: (session_id, shard_index) -> list of (sequence, parsed row)
    groups: dict[tuple[str, int], list[tuple[int, dict[str, Any], Any]]] = {}
    session_station: dict[str, str | None] = {}
    session_raw_count: dict[str, int] = {}

    for seq, row in enumerate(reports):
        session_id = row.get("session_id")
        if not session_id or not isinstance(session_id, str):
            raise InputError(f"第 {seq + 1} 条上报缺少合法 session_id: {row!r}")
        shard_index = _as_int(row.get("shard_index"), "shard_index", f"会话 {session_id}")
        if shard_index < 0:
            raise InputError(f"会话 {session_id} 的分片编号不能为负: {shard_index}")
        size = _as_int(row.get("bytes"), "bytes", f"会话 {session_id} 分片 {shard_index}")
        if size < 0:
            raise InputError(f"会话 {session_id} 分片 {shard_index} 的字节数不能为负")
        try:
            moment = parse_time(row.get("logical_time"))
        except ValueError as exc:
            raise InputError(f"会话 {session_id} 分片 {shard_index}: {exc}") from exc

        station_id = row.get("station_id")
        if station_id is not None and not isinstance(station_id, str):
            station_id = str(station_id)
        if station_id and session_id not in session_station:
            session_station[session_id] = station_id
        elif station_id and session_station.get(session_id) is None:
            session_station[session_id] = station_id

        session_raw_count[session_id] = session_raw_count.get(session_id, 0) + 1
        groups.setdefault((session_id, shard_index), []).append((seq, row, moment))

    shards: dict[str, ShardRecord] = {}
    sessions: dict[str, SessionCatalog] = {}

    for (session_id, shard_index), entries in groups.items():
        # 最晚逻辑时刻胜出；同时刻保留文件中最后出现的一条（seq 更大）。
        entries.sort(key=lambda item: (item[2], item[0]))
        _seq, winner_row, winner_time = entries[-1]
        explicit_id = winner_row.get("shard_id")
        shard_id = (
            str(explicit_id)
            if explicit_id
            else canonical_shard_id(session_id, shard_index)
        )
        if shard_id in shards:
            raise InputError(
                f"分片标识 {shard_id} 同时出现在不同 (session_id, shard_index) 分组中，"
                "请保证 shard_id 与会话-分片编号一致"
            )
        history = [
            {
                "report_id": entry[1].get("report_id"),
                "bytes": _as_int(entry[1].get("bytes"), "bytes", "history"),
                "logical_time": format_time(entry[2]),
                "sequence": entry[0],
            }
            for entry in entries
        ]
        shard = ShardRecord(
            shard_id=shard_id,
            session_id=session_id,
            station_id=session_station.get(session_id)
            or winner_row.get("station_id"),
            shard_index=shard_index,
            bytes=_as_int(winner_row.get("bytes"), "bytes", "winner"),
            last_active_at=winner_time,
            winner_report_id=winner_row.get("report_id"),
            report_count=len(entries),
            overwrite_count=len(entries) - 1,
            history=history,
        )
        shards[shard_id] = shard

    for session_id in session_raw_count:
        session_shards = {
            sid: shard for sid, shard in shards.items() if shard.session_id == session_id
        }
        sessions[session_id] = SessionCatalog(
            session_id=session_id,
            station_id=session_station.get(session_id),
            shards=session_shards,
            raw_report_count=session_raw_count[session_id],
            total_overwrite_count=sum(s.overwrite_count for s in session_shards.values()),
        )

    return Catalog(sessions=sessions, shards=shards)
