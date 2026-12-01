from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


Number = int | float


@dataclass(frozen=True)
class TerminalSeed:
    terminal_id: str
    name: str
    online: bool


@dataclass(frozen=True)
class Stage:
    no: int
    code: str
    name: str

    def to_dict(self) -> dict[str, Any]:
        return {"no": self.no, "code": self.code, "name": self.name}


@dataclass(frozen=True)
class Config:
    seed: int
    start_time: Number
    timeout_ticks: Number
    terminals: dict[str, TerminalSeed]
    stages: tuple[Stage, ...]

    def stage(self, stage_no: int) -> Stage:
        return self.stages[stage_no - 1]

    @property
    def initial_online(self) -> tuple[str, ...]:
        return tuple(
            terminal.terminal_id
            for terminal in sorted(self.terminals.values(), key=lambda item: item.terminal_id)
            if terminal.online
        )


@dataclass(frozen=True)
class Event:
    index: int
    event_id: str
    logical_time: Number
    seq: int
    type: str
    terminal_id: str
    payload: dict[str, Any]
    source_index: int

    def fingerprint_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "event_id": self.event_id,
            "logical_time": self.logical_time,
            "seq": self.seq,
            "type": self.type,
            "terminal_id": self.terminal_id,
            "payload": self.payload,
        }


@dataclass
class GenerationMember:
    terminal_id: str
    status: str = "pending"
    joined_at: Number | None = None
    join_event_id: str | None = None
    arrived_at: Number | None = None
    ack_event_id: str | None = None
    exited_at: Number | None = None
    exit_event_id: str | None = None
    exit_reason: str | None = None
    last_seen_at: Number | None = None
    join_history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "status": self.status,
            "joined_at": self.joined_at,
            "join_event_id": self.join_event_id,
            "arrived_at": self.arrived_at,
            "ack_event_id": self.ack_event_id,
            "exited_at": self.exited_at,
            "exit_event_id": self.exit_event_id,
            "exit_reason": self.exit_reason,
            "last_seen_at": self.last_seen_at,
            "join_history": list(self.join_history),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GenerationMember":
        return cls(
            terminal_id=data["terminal_id"],
            status=data["status"],
            joined_at=data.get("joined_at"),
            join_event_id=data.get("join_event_id"),
            arrived_at=data.get("arrived_at"),
            ack_event_id=data.get("ack_event_id"),
            exited_at=data.get("exited_at"),
            exit_event_id=data.get("exit_event_id"),
            exit_reason=data.get("exit_reason"),
            last_seen_at=data.get("last_seen_at"),
            join_history=list(data.get("join_history", [])),
        )


@dataclass
class Generation:
    generation_id: str
    stage_no: int
    stage_code: str
    stage_name: str
    gen_seq: int
    status: str
    opened_at: Number
    deadline_at: Number | None
    members: dict[str, GenerationMember] = field(default_factory=dict)
    release_at: Number | None = None
    trigger: str | None = None
    release_basis: str | None = None
    release_event_id: str | None = None
    release_snapshot: dict[str, Any] | None = None
    ack_history: list[dict[str, Any]] = field(default_factory=list)
    duplicate_acks: list[dict[str, Any]] = field(default_factory=list)
    next_generation_id: str | None = None

    @property
    def participants(self) -> list[str]:
        return sorted(
            terminal_id
            for terminal_id, member in self.members.items()
            if member.status in {"pending", "arrived"}
        )

    @property
    def arrived(self) -> list[str]:
        return sorted(
            terminal_id
            for terminal_id, member in self.members.items()
            if member.status == "arrived"
        )

    @property
    def laggards(self) -> list[str]:
        return sorted(
            terminal_id
            for terminal_id, member in self.members.items()
            if member.status == "pending"
        )

    @property
    def exited(self) -> list[str]:
        return sorted(
            terminal_id
            for terminal_id, member in self.members.items()
            if member.status == "exited"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "generation_id": self.generation_id,
            "stage_no": self.stage_no,
            "stage_code": self.stage_code,
            "stage_name": self.stage_name,
            "gen_seq": self.gen_seq,
            "status": self.status,
            "opened_at": self.opened_at,
            "deadline_at": self.deadline_at,
            "release_at": self.release_at,
            "trigger": self.trigger,
            "release_basis": self.release_basis,
            "release_event_id": self.release_event_id,
            "release_snapshot": self.release_snapshot,
            "ack_history": list(self.ack_history),
            "duplicate_acks": list(self.duplicate_acks),
            "next_generation_id": self.next_generation_id,
            "members": {
                terminal_id: member.to_dict()
                for terminal_id, member in sorted(self.members.items())
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Generation":
        return cls(
            generation_id=data["generation_id"],
            stage_no=data["stage_no"],
            stage_code=data.get("stage_code", ""),
            stage_name=data.get("stage_name", ""),
            gen_seq=data["gen_seq"],
            status=data["status"],
            opened_at=data["opened_at"],
            deadline_at=data.get("deadline_at"),
            members={
                terminal_id: GenerationMember.from_dict(member)
                for terminal_id, member in data.get("members", {}).items()
            },
            release_at=data.get("release_at"),
            trigger=data.get("trigger"),
            release_basis=data.get("release_basis"),
            release_event_id=data.get("release_event_id"),
            release_snapshot=data.get("release_snapshot"),
            ack_history=list(data.get("ack_history", [])),
            duplicate_acks=list(data.get("duplicate_acks", [])),
            next_generation_id=data.get("next_generation_id"),
        )
